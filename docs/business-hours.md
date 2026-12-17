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

A rule repeats every year without needing a new snapshot; the final February weekday accounts for non-leap, leap and century years. The operator chooses all rules. No country-specific holiday policy, weekend-observed date or religious/lunar-calendar date is inferred; add explicit dates for those closures.

Save, generate, and apply during a maintenance window. Schedule behavior is implemented in the generated Asterisk dialplan and must be verified against actual calls before use. Test open/closed behavior, a lunch closure, overnight rollover, fixed, recurring and exact closure precedence, empty custom mode and DST transitions. Inbound routes remain opt-in and provider validation is deferred.

Reference: [GotoIfTime](https://docs.asterisk.org/Asterisk_24_Documentation/API_Documentation/Dialplan_Applications/GotoIfTime/) and [STRFTIME](https://docs.asterisk.org/Asterisk_21_Documentation/API_Documentation/Dialplan_Functions/STRFTIME/).
