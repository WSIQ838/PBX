# Historical call reporting — optional retained archive

The regular **Call history** page remains a read-only view of up to 200 recent CDR records. The optional **Historical reporting** page imports completed CDR entries into a separate SQLite database inside the existing protected admin state volume. No Docker port, external service or live call control is added.

Enable the overlay for a disposable lab using the same project and environment as that lab:

```powershell
docker compose -p pbx-lab --env-file .env.lab -f compose.yaml -f compose.history.yaml up -d --build --wait admin
```

Optional environment values: `PBX_CDR_ARCHIVE_DAYS` (1–365, default 90) and `PBX_CDR_ARCHIVE_MAX_ROWS` (1,000–500,000, default 100,000). Decide the retention policy before enabling. The admin process imports at most 512 KiB per roughly ten-second interval, starts at most 16 MiB back in a large current log, checkpoints offset and file identity, rejects malformed/oversized/future rows, and ignores identical raw CDR records. An incomplete line is not treated as a completed record. A current-file replacement or detected truncation resets the source cursor; the worker does not look for older rotated logs. A rotation can therefore lose entries that were not yet imported. Totals apply only to the retained archive, not an authoritative unique call, SLA or billing ledger.

Administrators and operations monitors can filter by source/destination substring, disposition and UTC date (Asterisk CDR UTC mode), see daily totals and browse pages of 100 records in reverse ingestion order. Export is actor-audited, formula-safe CSV limited to 5,000 matching entries, with explicit truncation feedback. Use narrower dates where necessary. The underlying Asterisk CSV remains unchanged and is not subject to this archive retention; its original log policy and disk management are separate. Deleted archive rows can leave SQLite allocated space for reuse; this does not guarantee secure erasure. Disabling the overlay stops ingestion and pruning but does not delete the stored database. Offline full-volume recovery includes the archive; portable config backup does not.

Synthetic fixture CI verifies archive import, summary and export; real carrier usage, per-call reconciliation, per-agent long-term queue reporting and production retention/storage review remain pending. Do not expose the PBX or exported records publicly.
