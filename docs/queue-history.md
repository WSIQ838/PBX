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

## Selected-period totals and abandonment wait

The selected-period table and separate **Export period totals CSV** aggregate
all matching validated buckets (up to the existing 9,000-bucket limit), even
when the daily table is truncated at 500. Each queue and separately opted-in
agent has its own row; queue totals already contain all agents, so summing
queue and agent rows together double-counts events. Averages use summed
duration divided by summed valid samples, not the mean of daily averages.
Connected-wait percentages use the summed measured threshold denominator.
The effective inclusive UTC date range is clipped to the current 30-day
retention window, and observed days count distinct dates with retained rows,
not uninterrupted collection or zero-call days. The CSV includes first and
last observed date, selected and observed day counts, freshness and gaps.
Empty/out-of-retention results cannot be exported.

Both the rolling queue report and period/daily history now measure abandoned
call wait from the native [Asterisk queue log event](https://docs.asterisk.org/Operation/Logging/Queue-Logs/).
Only bounded valid waits (0–86,400 seconds) are measured; all recognized
abandonment events still count even if the wait is malformed. Counts over 30
and over 60 seconds use strict greater-than boundaries. The UI and CSV show
measured denominators. Old buckets without these fields remain unknown until
new valid samples arrive, and the result may cover only part of retained
abandonment events. Agent rows do not have abandonment data. Neither these
figures nor the connected-wait thresholds are reconciled unique-call service
levels; no caller identifiers are collected for this reporting feature.

The disposable native queue waiting-audio scenario now requires a genuine
caller BYE while the agent is ringing, then checks matching abandonment
wait samples in rolling and archived period reports. The synthetic full-stack
fixture also checks period CSV and denominators. The [native waiting-audio and abandonment scenario](https://github.com/WSIQ838/PBX/actions/runs/50683946566/job/156395627997) passed with 150 matching synthetic RTP frames and matching actual abandonment wait in both reports. The [full core/secure/browser lab](https://github.com/WSIQ838/PBX/actions/runs/50683946547) also passed.


## Hourly traffic for staffing review

The Queue analytics page now provides a per-queue UTC hourly event view
and audited CSV export for the most recent seven UTC calendar days.
Choose a queue with historical statistics enabled. The same persistent
queue-log cursor feeds daily and hourly aggregation so restarts do not
independently replay the log. Existing daily checkpoints are preserved;
no earlier hourly records are constructed during upgrade. Removed queue
policy drops its retained hourly rows. The data contains queue numbers
and aggregate counts/durations only, no individual callers or agents.

A queue entry at 12:59 and its connection at 13:00 belong to different
event hours. Do not infer arrival-cohort resolution rates, occupancy,
unique calls, or staffing requirements directly from these counts.
Missing hours are unobserved, not zero traffic. Inspect the snapshot
freshness, capture start and detected stream/policy gaps; even reported
hours may be partial. The API exposes exactly one queue and up to 168
hourly buckets. Operators and administrators may view and audit-export
only the current opt-in queue scope; ordinary extensions cannot access
the reports. All exports preserve sample counts and unknown values.

## Matched queue service-level sample

The queue report also contains a separate, rolling service-level sample for queues
with historical statistics enabled in both the applied engine policy and the
current draft. It scans the latest 512 KiB of the current queue log within 24
hours and excludes events at or before its activation or last detected stream
or policy discontinuity. Earlier history is not backfilled. It recomputes the
sample from scratch; raw call identifiers are used only in memory to pair
events for a single queue and never published or retained in snapshot state.

A counted outcome has one observed entry and exactly one subsequent answer
or exit for that queue and identifier (CONNECT, ABANDON, EXITWITHTIMEOUT,
EXITEMPTY or EXITWITHKEY). Multiple entries or conflicting outcomes are treated
as ambiguous; entry without a final outcome remains unresolved; outcome
without observed entry is unmatched. A completion without observed CONNECT
is not inferred as an answer. Malformed identifiers and oversized relevant
records are counted separately when recognizable. Re-entry and cross-queue
movement cannot reliably be reconstructed as a single customer call.

The sample's denominator consists of all matched final outcomes, including
abandonments and other exits. Its 30/60-second numerator counts matched
answers within the respective entry-to-CONNECT event time difference. Pending,
ambiguous and unmatched sessions are **excluded**, not assumed successes or
failures. No matched outcomes means the percentages are unavailable. These are
coarse engine event timestamps, not handset signaling clocks or a contractual
service-level measure. A truncated sample, retention window, outage or undetected
log loss can bias the result; do not treat the sample as complete SLA or billing
evidence. There is no short-abandon exclusion or individual caller export.

Administrators and authorized operations monitors can refresh this panel and
download an audited aggregate CSV. The API accepts an optional exact queue
filter; disabled queues are unavailable. Snapshots include capture/window start,
timestamp, detected gaps and truncation. The reader refuses malformed
snapshots and labels stale ones. The native synthetic queue lab includes one
observed caller hangup as a matched abandoned outcome; production calls,
long-term caller reconciliation and real staffing/SLA acceptance remain open.

## Agent staffing sample

Queues must explicitly enable both historical statistics and agent statistics.
Only currently assigned internal members of those queues are shown. The
worker scans the same bounded current-log sample (last 24 hours, at most
512 KiB) and conservative post-policy/discontinuity boundary as the matched
entry sample. It recognizes explicit per-queue PAUSE, UNPAUSE, ADDMEMBER and
REMOVEMEMBER events for approved PJSIP members; global or unrecognized events
are not guessed. No raw event parameters, free-text pause reasons, channel
or caller identifiers are included in the snapshot.

Only an unambiguous PAUSE followed by UNPAUSE in ordered event time contributes
to completed pause count and seconds. Duplicate pauses, time reversals,
unmatched resumes and membership interruptions are reported separately;
an observed still-open pause is not included in measured duration. No initial
state is inferred at the sample boundary. Login/logout counts refer to
membership changes, not working hours. Do not interpret this sample as total
unavailable time, agent presence, payroll, occupancy, full historical staffing
or use it for disciplinary decisions without independent review.

Administrators and operations monitors can read and export the aggregate
sample. Current policy filters the row set, freshness and truncation are
shown, and an audited CSV preserves scope and timing metadata. Four source
cases exercise pairing, privacy, rotation, scope and export. A synthetic
native supervisor fixture checks that one verified pause followed by resume
produces one matched interval without placing a call. Physical endpoints,
real operations and full long-term staffing reconciliation remain unverified.
