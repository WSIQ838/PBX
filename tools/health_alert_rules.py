"""Generate exact-target Prometheus PBX readiness alerts; no network or installation."""
from __future__ import annotations

import argparse
import json
import re
import sys

from health_metrics import IDENTIFIER

TARGET = re.compile(r"[A-Za-z0-9_\[][A-Za-z0-9_.:\[\]-]{0,127}")


def rules(project: str, job: str, instance: str, stale_seconds: int = 180) -> dict:
    if not isinstance(project, str) or not IDENTIFIER.fullmatch(project):
        raise ValueError("Invalid PBX project")
    if any(not isinstance(v, str) or not TARGET.fullmatch(v) for v in (job, instance)):
        raise ValueError("Use exact collector job and instance labels, not regex or unbounded values")
    if type(stale_seconds) is not int or not 60 <= stale_seconds <= 900:
        raise ValueError("Stale threshold must be between 60 and 900 seconds")
    target = f'job={json.dumps(job)},instance={json.dumps(instance)}'
    scope = f'project={json.dumps(project)},{target}'
    up = f'up{{{target}}}'
    stamp = f'pbx_probe_timestamp_seconds{{{scope}}}'
    online = f'and on(job,instance) ({up} == 1)'
    fresh = f'and on(project,job,instance) ((time() - {stamp} <= {stale_seconds}) and ({stamp} - time() <= 30)) {online}'
    items = []

    def alert(name, expr, duration, severity, summary):
        items.append({"alert": name, "expr": expr, "for": duration,
                      "labels": {"severity": severity, "project": project, "component": "pbx-readiness"},
                      "annotations": {"summary": summary}})

    # The exact up target is independently required, even if stale PBX gauges
    # remain in the Prometheus lookback interval. Suppress derivative PBX alerts
    # while the collector is down, to avoid calling collector failure a PBX fault.
    alert("PBXCollectorUnavailable", f'({up} != 1) or absent({up})', "1m", "critical",
          "PBX readiness collector unreachable or missing")
    alert("PBXProbeMissing", f'absent({stamp}) {online}', "1m", "critical",
          "Expected PBX readiness probe has no series")
    alert("PBXProbeStale", f'((time() - {stamp} > {stale_seconds}) or ({stamp} - time() > 30)) {online}',
          "1m", "critical", "PBX readiness probe timestamp is stale or ahead of the collector")
    alert("PBXProbeUnavailable",
          f'(pbx_probe_status{{{scope},status="unavailable"}} == 1) {fresh}', "1m", "critical",
          "Fresh PBX probe could not obtain readiness data")
    alert("PBXProbeDegraded",
          f'(pbx_probe_status{{{scope},status="degraded"}} == 1) {fresh}', "2m", "warning",
          "Fresh PBX probe reports degraded readiness")
    # A fresh timestamp alone cannot indicate health. Require the three
    # exact status series and a one-hot value, even on a partial exporter.
    status = f'pbx_probe_status{{{scope}}}'
    missing = " or ".join(f'absent(pbx_probe_status{{{scope},status="{state}"}})'
                          for state in ("healthy", "degraded", "unavailable"))
    labels = "by(project,job,instance)"
    invalid = (f'(max {labels} ({missing}) or (count {labels} ({status}) != 3) '
               f'or (sum {labels} ({status}) != 1) '
               f'or max {labels} (({status} != 0) and ({status} != 1)))')
    alert("PBXProbeStatusInvalid", f'{invalid} {fresh}', "1m", "critical",
          "Fresh PBX probe has missing or inconsistent status series")
    return {"groups": [{"name": f"pbx-readiness-{project}-{job}-{instance}", "rules": items}]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="Exact PBX project label")
    parser.add_argument("--job", required=True, help="Exact Prometheus collector job label")
    parser.add_argument("--instance", required=True, help="Exact Prometheus scrape instance label")
    parser.add_argument("--stale-seconds", type=int, default=180)
    args = parser.parse_args(argv)
    try:
        result = rules(args.project, args.job, args.instance, args.stale_seconds)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    # JSON is accepted as a YAML document by Prometheus; no templated user
    # fragments or arbitrary PromQL are accepted.
    print(json.dumps(result, indent=2) + "\n", end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
