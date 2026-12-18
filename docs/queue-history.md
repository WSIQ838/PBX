# Daily queue and agent aggregate history

In **Call queues**, enable historical statistics on approved queues. Enable the existing agent statistics option separately if daily agent totals are appropriate. Generate and apply the snapshot deliberately; do not restart a production engine to enable this feature. The current 24-hour sample remains available independently.

**Queue analytics → Daily queue and agent history** is available to administrators and operations monitors, never extension users. Filter by queue number and inclusive UTC start/end dates. The report shows at most 500 newest matching buckets, with a visible truncation indication; narrow the date/queue filters as needed. An empty agent value is the whole queue, not an extra agent. Queue totals cover all recognized queue events, including those for agents without separate reporting. Separate agent rows are for explicitly assigned internal agents; no caller names, numbers, unique call or bridge identifiers, recording details or personal audio is stored in the aggregate archive.

## Collection and bounds

- Incrementally consume completed queue-log lines in batches up to 512 KiB. A private atomic checkpoint and daily buckets reside in the engine's persisted Asterisk data volume. Only aggregate counters/sampled durations and status are published to read-only admin telemetry.
- Retain at most 30 UTC calendar days (including today), 50 queues and 250 queue-agent pairs, at most 9,000 daily buckets. Pruning occurs while the engine collector runs; existing backups remain subject to their own retention policy.
- Start at the end of an existing log when the policy first applies. Changes of enabled queues or agent policy skip the existing log and remove disallowed buckets. Turning off a policy in the draft immediately hides its rows from the API; the archive purge happens when the new snapshot runs.
- A detected log rotation/replacement or policy change skips existing data instead of risking double-counting/copied historical data. Detected discontinuities are shown. Loss of the engine volume, changes during downtime, undetected copy-truncate or source events omitted before collection can still cause gaps. This is not a complete or tamper-resistant event ledger. A stale/unavailable report or a missing bucket does not prove zero activity.
- The archive keys are queue and agent extension numbers. Do not repurpose a number as a different user or queue without considering the retained historical aggregates. Disable the relevant history and deliberately apply the new policy to purge data before reusing it. Do not use historical aggregates for billing or authoritative individual performance evaluation without independent reconciliation.
- Durations use the same bounded event-field samples as the rolling report; events are counted on their recorded UTC day, not unique calls. Cross-midnight calls, repeat queue entry, multiple agent rings and incomplete source logs can make totals differ.

The current engine queue log may itself contain caller identifiers under Asterisk's standard logging behavior; this aggregate archive does not change that log or its separate retention. Offline full-volume backups include the private historical data in the Asterisk data volume. Portable configuration-only exports do not include the historical aggregate file.

Automated validation uses synthetic queue-log rows in a disposable Docker engine, not real calls. Actual load, queue interactions, report accuracy and operational retention require lab acceptance.

Historical rows now include fixed 30/60-second connected-wait thresholds
with the measured-sample denominator. Existing retained buckets may not
contain these counters. They remain readable, showing an unavailable value
until new valid CONNECT samples arrive; mixed old/new buckets explicitly show
partial history rather than treating earlier unknown waits as failures.
No attempt is made to replay old raw events or reconstruct individual calls.

## CSV export

Use **Export CSV** with the same queue and UTC date filters. Available to
administrators and operations monitors, this audited export includes the same
validated, current-policy-scoped aggregate rows, explicit queue/agent scope,
raw counts, sampled averages, threshold denominators and percentages, and
the report freshness/timestamp and detected discontinuities on every row.
Unknown and non-applicable values remain blank, not zero. The export refuses
empty, unavailable and truncated results; narrow the filters to at most 500
matching rows. Store the report securely. It contains extension-level agent
metrics, not caller identifiers, and is not a complete event or billing ledger.
