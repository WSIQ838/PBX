# Read-only Windows monitoring

The repository's `health.ps1` reports the readiness of the expected local Compose services, deployment status (generated and running startup revisions) and active channel/call counts. It makes no calls, sends no messages, performs no restarts and never changes routes, firewall, Docker state or the PBX database.

On the approved Windows Docker host, run from the repository:

```powershell
.\health.ps1
```

For a deployment with a known optional Compose overlay, specify its exact files and any additional expected services:

```powershell
.\health.ps1 -ComposeFile @('compose.yaml','compose.inbox.yaml') -AdditionalService inbox
```

Use the same project name and env file as the deployment (defaults `pbx` and `.env`). Check the selected overlay's actual service names before choosing the additional expected list. Both core services must be running and healthy; extra services must be running and, where a health check exists, healthy. A missing or duplicate expected service is treated as unready. The default also requires an exact matching generated startup revision. `-AllowPendingDraft` tolerates only an intentionally saved but not generated/applied draft when the running snapshot still matches the generated snapshot; never tolerates restart-required, network-changed or missing status.

The probe prints one JSON object, without raw Compose configuration, passwords, carrier registrations, contacts, caller numbers, IP addresses or raw logs. Exit codes:

| Code | Meaning |
| --- | --- |
| 0 | Selected readiness checks healthy. |
| 1 | Degraded: unexpected service, deployment or count status. Review issues. |
| 2 | Monitoring unavailable: Docker or Compose status could not be obtained. |

A healthy result is not evidence that phones registered, that two-way audio works, that a carrier route is available, or that emergency calling is safe. It is an advisory local readiness result; active calls are counted, never interrupted. Use an independent monitoring agent or Windows Task Scheduler under an approved Docker-access identity to run the script periodically, with a bounded execution timeout and alert thresholds chosen by the operator. No monitoring task, email relay or notification channel is automatically configured. Never schedule automatic restart or failover using this probe alone. Actual host acceptance and alert delivery require a later controlled deployment.

## Independent metrics collection (optional local export)

The offline `tools/health_metrics.py` adapter converts the sanitized health-probe JSON to one atomically replaced Prometheus textfile. It validates the schema, bounded labels, consistent service readiness and a fresh UTC timestamp; raw issue text, endpoint or carrier details are never exported. It emits presence/health gauges, selected service readiness, deployment state/revisions and active channel/call counts only when known. Unknown metrics are not fabricated as zero. No collector, network listener, external notification or remediation is configured by this project.

Create a protected local directory that your independently administered textfile collector can read. Use the exact project/Compose options for the deployment. For example on a trusted Windows host with Python 3.12+:

```powershell
$probe = & .\health.ps1
$probeExit = $LASTEXITCODE
$probe | python .\tools\health_metrics.py C:\ProtectedMetrics\pbx.prom
$publishExit = $LASTEXITCODE
# Track both codes in the independent monitoring task.
```

Use a distinct output filename per PBX project. The adapter returns 0 for successful publication of **any valid** probe (including degraded/unavailable), 1 for a refused input or output failure. Invalid input leaves the last valid file intact. A previous file can become stale: an external monitoring system must alert on missing series, age of `pbx_probe_timestamp_seconds`, and any `pbx_probe_status{status="degraded"}` or `pbx_probe_status{status="unavailable"}` equal to 1. For a probe scheduled every minute, a three-minute freshness threshold is an initial example, not a production SLA. Also alert when the external collector itself is unreachable; a healthy readiness gauge is not telephony availability or emergency readiness. Configure retention/permissions, independent scheduling timeout and escalation with the administrator. No live exporter, webhook, SMTP, Windows scheduled task or notification destination was installed or tested here.

## Optional one-shot Windows metrics publisher

Use `publish-health.ps1` to combine the local readiness probe and metrics
adapter in one audited-by-the-scheduler invocation. Select an existing
protected local directory and a distinct absolute `.prom` output path per
project. Install Python 3.12+ under the approved monitoring identity and
ensure Docker access is appropriate. The publisher validates that the
snapshot has the requested project and agrees with the probe exit before
atomically publishing; malformed, stale, mismatched or failed publication
leaves the previous file untouched.

```powershell
.\publish-health.ps1 -OutputFile C:\ProtectedMetrics\pbx.prom -ProjectName pbx
```

For an optional overlay, pass the same `-ComposeFile`, `-EnvFile`,
`-AdditionalService` and, if intentionally desired, `-AllowPendingDraft`
options as the original probe. `-PythonExe` selects an installed Python
executable. The command emits only one result JSON object with project,
publication boolean, probe exit, wrapper exit and fixed stage category; it does not print raw
probe contents or Docker errors.

| Exit | Meaning |
| --- | --- |
| 0 | Healthy snapshot published. |
| 1 | Degraded snapshot published. |
| 2 | Unavailable snapshot published. |
| 3 | No publication; inspect the monitoring task and output permissions. |

Configure the independent Windows scheduler with the exact selected
project and protected output path, an execution time limit, a no-overlap
policy and a low-privilege identity with approved Docker access. No task,
collector, notification, firewall change or remediation is automatically
installed. Confirm collection and delivered alerts on the real host.
The Windows CI fixture exercises the publisher with synthetic health
inputs and the actual Python adapter, not the user's Docker engine.

## Optional exact-target alert rules

For an independent Prometheus server, generate a separately reviewed rules
file for each expected PBX project and its actual collector scrape labels.
The offline generator requires exact project, job and instance values; it
does not discover endpoints, install software, edit Prometheus or send
notifications. Example (replace job/instance with your registered target;
write the resulting JSON-compatible YAML to a temporary review file):

```powershell
python .\tools\health_alert_rules.py --project pbx --job windows --instance collector.example.invalid:9182 --stale-seconds 180 |
    Out-File -Encoding ascii pbx-readiness.rules.yml
```

On the approved monitoring server, validate the file with its own
`promtool check rules pbx-readiness.rules.yml`. Only after review, place it
in the server's existing `rule_files` configuration and follow the
administrator's normal configuration reload and notification-acceptance
procedure. The supplied lab uses synthetic time-series and does not
start a server or deliver notifications. [Native promtool 2.45.3 passed
all six rules and twelve synthetic scenarios](https://github.com/WSIQ838/PBX/actions/runs/50686743137/job/156404444608) at code revision
`4cc1d2ada62273c29b48b00b580c3effe091d918`. Reference: [Prometheus alerting
rules](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/)
and [rule unit tests](https://prometheus.io/docs/prometheus/latest/configuration/unit_testing_rules/).

| Alert | Default persistence | Meaning |
| --- | --- | --- |
| PBXCollectorUnavailable | 1 minute | The exact collector is unreachable or no longer exists in the scrape configuration. |
| PBXProbeMissing | 1 minute | Collector reachable, but expected project timestamp series absent. |
| PBXProbeStale | 1 minute | Collector reachable, but the project timestamp exceeds the chosen age (180 seconds by default) or is over 30 seconds in the future. |
| PBXProbeUnavailable | 1 minute | A fresh probe reports that it could not obtain readiness data. |
| PBXProbeDegraded | 2 minutes | A fresh probe reports degraded readiness. |
| PBXProbeStatusInvalid | 1 minute | A fresh timestamp accompanies missing or inconsistent one-hot status values. |

The last three alerts require a fresh timestamp and reachable collector;
collector failure suppresses the derivative PBX alerts rather than falsely
assigning that failure to the PBX. The stale age is configurable from 60 to
900 seconds; the evaluation/scrape intervals and persistence delays also
affect detection time. The static warning/critical labels are examples for
an operator to route and tune. These rules assume the collector preserves
the emitted `project` label and adds the exact scrape `job` and
`instance` labels. Check for duplicate identities, relabeling and clock
synchronization. Configure an independent heartbeat for the monitoring
server and delivery path itself. No remediation, real telephony health
claim, collector install or notification destination is configured.

## Optional private mutually authenticated metrics exporter

The standalone Python exporter serves only the strictly validated, aggregate
`.prom` snapshot from the existing Windows health publisher. It does not
access Docker, the admin API, database, call data or arbitrary files, and
cannot perform any remediation. It binds **only to 127.0.0.1**, does not
publish a Docker port, and requires both a valid server certificate and a
trusted client certificate. Use a separate, dedicated monitoring client CA
and the existing independently approved private TCP tunnel. Do not expose
this listener publicly or reuse an unrelated broad client CA.

Prepare a protected directory and the expected one-project metrics file.
Provision a server certificate with IP SAN `127.0.0.1`, server-auth usage,
and a matching private key. Separately issue a collector client-auth
certificate trusted by the exporter. Protect the private keys with the
operating system ACLs; the exporter process needs read access only. The
collector retains its own client key and trusts the actual server CA. Do not
disable TLS hostname or certificate checking.

Example on the PBX Windows host, using the same publisher snapshot path:

```powershell
python .\tools\health_exporter.py --project pbx --snapshot 'C:\ProtectedMetrics\pbx.prom' --port 9183 --cert 'C:\PBX-Secrets\metrics-server.pem' --key 'C:\PBX-Secrets\metrics-server-key.pem' --client-ca 'C:\PBX-Secrets\monitor-client-ca.pem'
```

Run under a restricted account, separate from any Docker-access publisher
identity. Establish the private tunnel from the independent collector to this
loopback port. Example Prometheus target on the collector, assuming the
approved tunnel forwards its own local 9183 to the PBX local 9183:

```yaml
scrape_configs:
  - job_name: pbx-private
    scheme: https
    metrics_path: /metrics
    scrape_timeout: 5s
    static_configs:
      - targets: ['127.0.0.1:9183']
    tls_config:
      ca_file: /protected/metrics-server-ca.pem
      cert_file: /protected/monitor-client.pem
      key_file: /protected/monitor-client-key.pem
      server_name: 127.0.0.1
```

Use the exact project, job and instance labels above when generating the
existing alert rules; review/adapt actual labels to the collector's
configuration. The exporter preserves the original timestamp so stale
publications remain detectable. If the snapshot is absent, invalid, too
large, wrong-project or a link, only the `pbx_exporter_snapshot_valid`
gauge (0) is returned and the existing missing-probe alarm can fire. No raw
file bytes, arbitrary comments or invalid metrics are served. Healthy
snapshots return only reconstructed allowlisted aggregate values and a
validity gauge (1). No unrelated HTTP routes are exposed.

The source tests verify real loopback mutual TLS, missing/wrong client
certificate and wrong server CA denial, exact route/refused methods, stale
timestamp preservation and malformed-file suppression. Actual private tunnel,
Windows scheduling/service lifecycle, independent Prometheus scrape and
notification delivery acceptance remain separate real-host tasks. The
exporter deliberately uses a small single-request server for a bounded
private collector, not a public or multi-tenant metrics endpoint.
