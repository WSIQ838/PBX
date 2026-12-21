"""Execute generated rule syntax and time-series behavior with native promtool."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from health_alert_rules import rules


def fixture():
    policy = rules("pbx-lab", "windows", "collector:9182")
    names = [row["alert"] for row in policy["groups"][0]["rules"]]
    by_name = {row["alert"]: row for row in policy["groups"][0]["rules"]}
    job = 'job="windows",instance="collector:9182"'
    scope = 'project="pbx-lab",' + job
    up = (f'up{{{job}}}', "1x6")
    stamp = (f'pbx_probe_timestamp_seconds{{{scope}}}', "0+60x6")
    healthy = (f'pbx_probe_status{{{scope},status="healthy"}}', "1x6")
    degraded = (f'pbx_probe_status{{{scope},status="degraded"}}', "0x6")
    unavailable = (f'pbx_probe_status{{{scope},status="unavailable"}}', "0x6")
    samples = []
    def case(inputs, expected=None, when="3m"):
        expected = expected or {}
        tests = []
        for name in names:
            exp = []
            if name in expected:
                row = by_name[name]
                exp = [{"exp_labels": {"job":"windows","instance":"collector:9182", **row["labels"], **expected[name]},
                        "exp_annotations": row["annotations"]}]
            tests.append({"eval_time":when,"alertname":name,"exp_alerts":exp})
        samples.append({"interval":"1m","input_series":[{"series":series,"values":values} for series,values in inputs],
                        "alert_rule_test":tests})
    case([up,stamp,healthy,degraded,unavailable])
    case([(up[0],"0x6"),stamp,healthy,(degraded[0],"1x6")],{"PBXCollectorUnavailable":{}})
    case([stamp,healthy,(unavailable[0],"1x6")],{"PBXCollectorUnavailable":{}})
    case([up,(stamp[0].replace("pbx-lab","other"),stamp[1]),healthy],{"PBXProbeMissing":{}})
    case([up,(stamp[0],"0x6"),healthy,(degraded[0],"1x6")],{"PBXProbeStale":{}},when="5m")
    case([up,(stamp[0],"360x6"),healthy,(degraded[0],"1x6")],{"PBXProbeStale":{}},when="2m")
    case([up,stamp,(healthy[0],"0x6"),(degraded[0],"1x6"),unavailable],{"PBXProbeDegraded":{"status":"degraded"}})
    case([up,stamp,(healthy[0],"0x6"),degraded,(unavailable[0],"1x6")],{"PBXProbeUnavailable":{"status":"unavailable"}})
    case([up,stamp],{"PBXProbeStatusInvalid":{}})
    case([up,stamp,healthy,degraded],{"PBXProbeStatusInvalid":{}})
    case([up,stamp,healthy,degraded,(unavailable[0],"1x6")],{"PBXProbeStatusInvalid":{},"PBXProbeUnavailable":{ "status":"unavailable"}})
    # One-minute transient degradation must not fire the two-minute alert.
    case([up,stamp,healthy,(degraded[0],"0 1 0 0 0 0 0"),unavailable],when="1m")
    return policy,{"rule_files":["rules.yml"],"evaluation_interval":"1m","tests":samples}


if __name__ == "__main__":
    if len(sys.argv)!=2:raise SystemExit("Pass the path of an installed native promtool executable")
    executable = str(Path(sys.argv[1]).resolve())
    with tempfile.TemporaryDirectory() as t:
        root=Path(t)
        policy,tests=fixture()
        (root/"rules.yml").write_text(json.dumps(policy))
        (root/"tests.yml").write_text(json.dumps(tests))
        subprocess.run([executable,"check","rules","rules.yml"],cwd=root,check=True)
        subprocess.run([executable,"test","rules","tests.yml"],cwd=root,check=True)
