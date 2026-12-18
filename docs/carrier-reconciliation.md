# Offline carrier usage comparison

The local utility `tools/reconcile_carrier.py` compares two independent, operator-normalized exports of answered outbound calls. It does not log in to Voxtelesys, import provider credentials, alter routes, query a carrier API, place calls, pay invoices or enforce a monetary budget. Production carrier billing and spend limits remain provider-dependent. The utility is deliberately a review aid rather than a legal/accounting ledger.

## Prepare input locally

Export call data for the same UTC period and one trunk/account from each system. Use the PBX CDR view/archive and the approved provider export. Carefully select comparable **answered outbound call legs**, excluding internal calls, inbound calls, transfers/duplicate legs, bundled fees and unrelated charges. Retain the original exports separately under restricted access. The current PBX historical export is bounded and may not cover the entire period. Do not interpret missing rows as proof that calls were not billed.

Prepare CSVs with the exact headers below. The vendor export format varies; this tool intentionally does not infer fields, trunk identity, destination normalization, timestamps, charge units or billing rules. Normalize to the actual destination (not an extension or local dial alias), UTC timestamp for call start, connected seconds (not rounded billable minutes), and the carrier's per-call nonnegative USD amount. Preserve a unique stable source-row identifier, not a customer name. Use UTC with `Z`; no local timestamps or fractional seconds.

Synthetic PBX example:

```csv
id,start_utc,destination,answered_seconds
pbx-1,2026-12-17T19:00:00Z,+12025550101,31
```

Synthetic carrier example:

```csv
id,start_utc,destination,answered_seconds,charge_usd
carrier-1,2026-12-17T19:00:02Z,+12025550101,31,0.012345
```

Use a protected directory outside the source repository. Run with Python 3.12+ on the trusted admin workstation, with no network required:

```powershell
python tools/reconcile_carrier.py C:\Protected\pbx-normalized.csv C:\Protected\carrier-normalized.csv C:\Protected\comparison.json
```

Optionally add `--start-tolerance 5 --duration-tolerance 2`. Both are bounded 0–60 seconds. The tool checks equal normalized destinations and UTC start proximity, and only pairs rows if each has exactly one candidate in the other input. It does not guess among collisions, including repeated calls to the same number. Connected-duration differences beyond the tolerance flag a paired record for review; provider billable seconds may differ from connected seconds.

## Review output

The new JSON report contains exact decimal charge totals, uniquely paired charges, unpaired charges, matched record IDs, start/duration deltas and lists of ambiguous/unmatched IDs. It omits phone numbers and actual timestamps, but the IDs and usage totals remain sensitive. The output is never overwritten. On POSIX it is created with owner-only mode; on Windows use a directory with restricted ACLs. Use the original exports to investigate discrepancies. A pair is only a plausible candidate, not a confirmed provider ID match or invoice approval.

- Exit 0: both inputs nonempty, all rows uniquely paired within configured tolerances, no discrepancies flagged. This is not proof of complete or correct billing.
- Exit 2: report created; missing, ambiguous, empty or duration-difference entries require review.
- Exit 1: rejected input or filesystem error; no existing report overwritten.

Each input is limited to 8 MiB and 20,000 data rows. IDs must be unique in their source, phone numbers international format, duration 0–604800 seconds, USD amounts nonnegative plain decimal up to six fractional digits. Credits, taxes, recurring fees, other currencies, billing increments, multi-leg reconciliation and real Voxtelesys interoperability are explicitly out of scope. No records are uploaded, and the report never places calls.
