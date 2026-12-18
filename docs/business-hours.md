# Business hours and closure calendars

Use **Business hours** to create an extension-sized service number and select its open and closed routing destinations (phone, group, queue, conference or menu). Schedule evaluation uses the selected valid IANA timezone.

**Standard** mode preserves the original weekly opening and closing times with one weekday range. **Custom** mode uses separate shifts, with up to 28 rows of weekday selections and local start/end times. Enter one row per shift, for example:

```text
mon,tue,wed,thu,fri 09:00-12:00
mon,tue,wed,thu,fri 13:00-17:00
sat 10:00-14:00
sun 22:00-06:00
```

Use the three-letter weekdays mon, tue, wed, thu, fri, sat, sun, separated by commas. An overnight shift belongs to its starting weekday, so the Sunday example runs through Monday 06:00 local time. Opening and closing minutes are included. Overlapping shifts form a union: the schedule is open if any window matches. Equal opening and closing times are rejected. A custom schedule with no shift rows is deliberately closed every day. Standard mode ignores any saved custom shifts.

Specify exact holiday/closure dates as YYYY-MM-DD, and fixed annual closure dates as MM-DD. These types and the recurring weekday rules below override all standard/custom open windows on that local calendar date, including the morning continuation of a previous day's overnight shift. A fixed annual 02-29 closure occurs in leap years only. Add recurring weekday closures in the format `MM weekday occurrence`, one per line, where occurrence is 1–4 or last:

```text
01 mon 3
05 mon last
11 thu 4
02 sun last
```

A rule repeats every year without needing a new snapshot; the final February weekday accounts for non-leap, leap and century years. The operator chooses all rules. **Optional US federal observed calendar:** select `us-federal-observed` to include the current standard nationwide Monday–Friday federal-office holiday pattern. Weekday fixed-date holidays are closed on the date; Saturday fixed-date holidays close the preceding Friday and Sunday fixed-date holidays close the following Monday. This includes observed New Year's Day on December 31 when the next January 1 is Saturday. The six weekday-based closures follow their recurring weekday rules. These are local calendar-day closures in the schedule's timezone, not UTC or the caller's timezone. The setting is off by default; it does not close the actual weekend date separately, add regional Inauguration Day, one-off federal/state/local holidays, faith observances, or imply any employment requirement. Add those exact dates yourself when appropriate. The implementation is a fixed current calendar policy, not a live holiday feed; review future rule changes. Source: [OPM federal holiday schedules](https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/).

Save, generate, and apply during a maintenance window. Schedule behavior is implemented in the generated Asterisk dialplan and must be verified against actual calls before use. Test open/closed behavior, a lunch closure, overnight rollover, fixed, recurring and exact closure precedence, empty custom mode and DST transitions. Inbound routes remain opt-in and provider validation is deferred.

Reference: [GotoIfTime](https://docs.asterisk.org/Asterisk_24_Documentation/API_Documentation/Dialplan_Applications/GotoIfTime/) and [STRFTIME](https://docs.asterisk.org/Asterisk_21_Documentation/API_Documentation/Dialplan_Functions/STRFTIME/).

## Import regional closure dates (offline)

The operator can download the official [GOV.UK Bank Holidays JSON](https://www.gov.uk/bank-holidays.json) to a local file and select England and Wales, Scotland or Northern Ireland in the business-hours editor. The public API and region coverage are described in the [GOV.UK API catalogue](https://www.api.gov.uk/gds/bank-holidays/). This is a file-format importer, not a direct government data integration.

For any region or organizational calendar, prepare a UTF-8 CSV with exactly
one column, `date`, and ISO dates:

```csv
date
2027-02-03
2027-07-15
```

The CSV example uses synthetic dates, not an official holiday calendar.
Choose a range of one to five years (2000–2099), select a local file no
larger than 200 KB, then **Preview dates**. The importer rejects invalid
dates, unexpected CSV columns, duplicate JSON fields and missing selected
regional years. Duplicate dates merge; generic CSV previews report any
years with no dates. It returns dates only, not third-party event titles
or notes. It does not authenticate the file or infer completeness. Check
the preview against the approved organization calendar. If appropriate,
select **Merge preview into exact dates**, review the form and save. Existing
dates are preserved; the schedule's total exact-date limit is 100. Dates
take effect only after the usual reviewed generation and restart. Review
and import new dates as calendar years change; there is no live download,
automatic refresh, legal/employment determination, or modification of a
running PBX. No third-party calendar dataset is bundled.
