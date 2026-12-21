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

## Explicit mapping and preview helper

The optional `tools/normalize_carrier_cdr.py` converts a bounded source
export to the exact reconciliation CSV format using an operator-reviewed
JSON mapping. For Voxtelesys, the [provider portal call-record export guide](https://voxtelesys.com/tutorial/voxtelesys-portal-view-call-records)
describes obtaining a CSV for a selected date range and trunk group.
Do not assume any source header, billing meaning or data format from this
guide: a real provider export must be reviewed and mapped locally. The
helper is offline and does not retrieve the export or authenticate to a
provider.

Use separate approved maps for the PBX and carrier exports. The following
example is **synthetic**, not an assertion of Voxtelesys column names:

```json
{
  "kind": "carrier",
  "header": ["record", "started", "called", "connected_ms", "amount", "direction", "trunk", "result", "currency"],
  "columns": {
    "id": "record",
    "start_utc": "started",
    "destination": "called",
    "answered_seconds": "connected_ms",
    "charge_usd": "amount"
  },
  "selectors": {
    "direction": {"column": "direction", "value": "OUT"},
    "trunk": {"column": "trunk", "value": "approved-test-trunk"},
    "disposition": {"column": "result", "value": "CONNECTED"},
    "currency": {"column": "currency", "value": "USD"}
  },
  "time_format": "offset-rfc3339",
  "duration_format": "milliseconds-exact",
  "number_format": "international-digits",
  "start_utc": "2026-12-20T00:00:00Z",
  "end_utc": "2026-12-21T00:00:00Z",
  "currency": "USD"
}
```

Copy **every** source header exactly in order, including unused columns.
Map each output field to a distinct source column. Select exact documented
outbound, approved trunk and answered status values using three separate
source columns. A carrier map explicitly declares USD and may additionally
select a USD currency column; omit the currency selector only if the
original export is known to contain exclusively USD per-call charges. A PBX
map uses `"kind": "pbx"`, `"currency": null`, and omits the
`charge_usd` field and any currency selector. If your export does not
contain enough information to validate these selections, use the existing
manually reviewed normalized format instead.

Allowed conversions:

- `offset-rfc3339`: whole-second ISO timestamp with explicit Z or numeric
  offset; converted to UTC. `declared-utc-space` accepts
  YYYY-MM-DD HH:MM:SS **only** when the source is independently documented
  to be UTC. No local timezone or DST inference.
- `seconds`, `milliseconds-exact`, `hh:mm:ss`: exact connected seconds.
  Nonintegral milliseconds are rejected; never map billed units or rounded
  minutes as connected duration.
- `e164` or `international-digits`: the latter merely prefixes + to a
  known complete country-code-inclusive number. Never use it to guess the
  country of a national/local number.
- Nonnegative USD per-call decimals remain exact. No exchange rates, credits,
  fees, taxes or charge estimation.

Preview, inspecting the selected and excluded row counts against the source
and the exact half-open UTC interval (up to 31 days):

```powershell
python .\tools\normalize_carrier_cdr.py --source C:\Protected\carrier-original.csv --mapping C:\Protected\carrier-map.json
```

The command outputs only counts and a SHA-256 preview digest. No output file
is created. If the mapping scope and counts are correct, supply the actual
digest from that preview:

```powershell
python .\tools\normalize_carrier_cdr.py --source C:\Protected\carrier-original.csv --mapping C:\Protected\carrier-map.json --output C:\Protected\carrier-normalized.csv --expected-digest $reviewedPreviewDigest
```

Any source byte or mapping byte change invalidates the digest, even if
unselected metadata changes. The exact source header, selected interval,
unique IDs and validated normalized rows are checked again, and the output
is created exclusively (never overwritten). No selected data or customer
identity is printed to stdout. As before, retain originals independently and
review discrepancies through the comparison tool; protect all CSVs and maps
with restricted local ACLs. The helper does not certify that a mapped field
really represents the claimed accounting concept. Real Voxtelesys schema,
completeness, charge and multi-leg acceptance still require operator review.

Synthetic tests cover exact filtering, offset-to-UTC conversion, strict
duration and number formats, mapped PBX and carrier output through the
existing comparison parser, duplicate/empty/out-of-period refusal, changed
preview refusal and non-overwriting output.
