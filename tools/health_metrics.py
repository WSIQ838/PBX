"""Convert sanitized PBX host probe JSON to a local Prometheus textfile snapshot."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile

MAX_INPUT = 32 * 1024
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
STATUS = {"healthy", "degraded", "unavailable"}
DEPLOYMENT = {"startup-matched", "draft-pending", "restart-required", "startup-unconfirmed",
              "network-changed", "not-generated", "generated-unavailable", "engine-waiting",
              "engine-unavailable", "engine-stale"}
SERVICE_STATES = {"running","exited","restarting","created","paused","dead","removing",
                  "missing","ambiguous","unknown"}
HEALTH_STATES = {"healthy","unhealthy","starting","not-configured","unknown"}


def metric_int(value, optional=False):
    if optional and value is None:
        return None
    if type(value) is not int or not 0 <= value <= 2**53-1:
        raise ValueError("Invalid nonnegative metric integer")
    return value


def unique_object(items):
    result={}
    for key,value in items:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key]=value
    return result


def parse(raw, now=None):
    if not raw or len(raw) > MAX_INPUT:
        raise ValueError("Probe JSON must be nonempty and at most 32 KiB")
    try:
        obj = json.loads(raw.decode("utf-8-sig"),object_pairs_hook=unique_object)
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError("Invalid probe JSON") from None
    if not isinstance(obj,dict) or set(obj) != {"timestamp_utc","project","status","services","deployment","counts","issues"}:
        raise ValueError("Unexpected probe structure")
    project = obj["project"]
    if not isinstance(project,str) or not IDENTIFIER.fullmatch(project):
        raise ValueError("Invalid project name")
    status = obj["status"]
    if not isinstance(status,str) or status not in STATUS:
        raise ValueError("Invalid health status")
    stamp = obj["timestamp_utc"]
    if not isinstance(stamp,str) or len(stamp)>40:
        raise ValueError("Invalid probe timestamp")
    try:
        ts = datetime.fromisoformat(stamp)
    except ValueError:
        raise ValueError("Invalid probe timestamp") from None
    if ts.tzinfo is None or ts.utcoffset().total_seconds()!=0:
        raise ValueError("Probe timestamp must be UTC")
    epoch = int(ts.timestamp())
    current = datetime.now(timezone.utc).timestamp() if now is None else now
    # Refuse stale/replayed input; a stalled collector is detected by evaluating
    # the successfully published probe timestamp externally.
    if epoch < current-300 or epoch > current+30:
        raise ValueError("Probe timestamp is stale or in the future")
    issues = obj["issues"]
    if not isinstance(issues,list) or len(issues)>70 or any(not isinstance(x,str) or len(x)>100 for x in issues):
        raise ValueError("Invalid issue count")
    rows = obj["services"]
    if not isinstance(rows,list) or len(rows)>64:
        raise ValueError("Invalid service count")
    services = {}
    for row in rows:
        if not isinstance(row,dict) or set(row)!={"service","state","health","ready"}:
            raise ValueError("Invalid service structure")
        name = row["service"]
        if not isinstance(name,str) or not IDENTIFIER.fullmatch(name) or name in services or type(row["ready"]) is not bool:
            raise ValueError("Invalid or duplicate service")
        if not isinstance(row["state"],str) or row["state"] not in SERVICE_STATES or not isinstance(row["health"],str) or row["health"] not in HEALTH_STATES:
            raise ValueError("Invalid service state")
        expected_ready = row["state"]=="running" and (row["health"]=="healthy" or (name not in {"admin","asterisk"} and row["health"]=="not-configured"))
        if row["ready"] != expected_ready:
            raise ValueError("Inconsistent service readiness")
        services[name]=row["ready"]
    deployment = obj["deployment"]
    counts = obj["counts"]
    if deployment is not None:
        if not isinstance(deployment,dict) or set(deployment)!={"status","draft_revision","generated_revision","engine_revision"} or not isinstance(deployment["status"],str) or deployment["status"] not in DEPLOYMENT:
            raise ValueError("Invalid deployment structure")
        for field in ("draft_revision","generated_revision","engine_revision"):
            metric_int(deployment[field],True)
    if counts is not None:
        if not isinstance(counts,dict) or set(counts)!={"active_calls","active_channels"}:
            raise ValueError("Invalid channel count structure")
        for field in counts:
            metric_int(counts[field])
    if status=="healthy" and (issues or not services.get("admin") or not services.get("asterisk") or not all(services.values()) or deployment is None or counts is None or deployment["status"] not in {"startup-matched","draft-pending"}):
        raise ValueError("Inconsistent healthy probe result")
    if status!="healthy" and not issues:
        raise ValueError("Unhealthy probe must include an issue")
    return project, status, epoch, len(issues), services, deployment, counts


def render(raw, now=None, *, expected_project=None, expected_status=None):
    project,status,epoch,issues,services,deployment,counts = parse(raw,now)
    if expected_project is not None and project != expected_project:
        raise ValueError("Probe project does not match requested target")
    if expected_status is not None and status != expected_status:
        raise ValueError("Probe status does not match process exit")
    base = f'project="{project}"'
    # Only bounded validated project/service labels, never raw issues or data.
    output = [
        "# HELP pbx_probe_timestamp_seconds UTC epoch of last published host probe.",
        "# TYPE pbx_probe_timestamp_seconds gauge",
        f"pbx_probe_timestamp_seconds{{{base}}} {epoch}",
        "# TYPE pbx_probe_status gauge",
        *[f'pbx_probe_status{{{base},status="{state}"}} {int(status==state)}' for state in sorted(STATUS)],
        "# TYPE pbx_probe_issue_count gauge",
        f"pbx_probe_issue_count{{{base}}} {issues}",
        "# TYPE pbx_service_ready gauge",
        *[f'pbx_service_ready{{{base},service="{name}"}} {int(ready)}' for name,ready in sorted(services.items())],
        "# TYPE pbx_deployment_known gauge",
        f"pbx_deployment_known{{{base}}} {int(deployment is not None)}",
        "# TYPE pbx_call_counts_known gauge",
        f"pbx_call_counts_known{{{base}}} {int(counts is not None)}",
    ]
    if deployment is not None:
        output += ["# TYPE pbx_deployment_revision gauge"]
        for revision in ("draft","generated","engine"):
            value = deployment[revision+"_revision"]
            if value is not None:
                output.append(f'pbx_deployment_revision{{{base},kind="{revision}"}} {value}')
        output += ["# TYPE pbx_deployment_status gauge",
                   f'pbx_deployment_status{{{base},status="{deployment["status"]}"}} 1']
    if counts is not None:
        for kind in ("calls","channels"):
            output += [f"# TYPE pbx_active_{kind} gauge",f"pbx_active_{kind}{{{base}}} {counts['active_'+kind]}"]
    return "\n".join(output)+"\n"


def publish(path,text):
    # The operator selects a protected textfile directory. Consumers see a full
    # snapshot through atomic replace; never touch unrelated files.
    if path.suffix!=".prom" or not path.parent.is_dir() or path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Output must be a regular .prom file in an existing protected directory")
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(mode="w",encoding="ascii",newline="\n",dir=path.parent,prefix=".pbx-probe-",suffix=".tmp",delete=False) as out:
            temporary=Path(out.name)
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary,path)
        temporary=None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path,help="Dedicated local exporter .prom path")
    parser.add_argument("--expected-project", help="Require exact expected project")
    parser.add_argument("--expected-status",choices=sorted(STATUS),help="Require status matching the probe exit")
    args=parser.parse_args(argv)
    try:
        publish(args.output,render(sys.stdin.buffer.read(MAX_INPUT+1),expected_project=args.expected_project,expected_status=args.expected_status))
    except (ValueError,OSError,OverflowError,TypeError):
        print("PBX metrics update refused; investigate probe or destination. Prior snapshot retained.",file=sys.stderr)
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
