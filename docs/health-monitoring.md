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
