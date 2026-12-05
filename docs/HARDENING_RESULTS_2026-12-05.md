# Local hardening evidence — 2026-12-05

## Measured state responses

Disposable PostgreSQL 17/Redis containers, synthetic contacts and the same number of historical messages; 1% dated today and 99% thirty days ago. Three timing samples per path plus one separate tracemalloc sample. The p95 of only three samples is effectively the maximum. Shared local host load differs between runs; these are not production capacity or concurrency guarantees.

| Contacts/messages | Default before p95 ms | Default after p95 ms | Before bytes | After bytes | Before Python peak MiB | After Python peak MiB |
|---|---:|---:|---:|---:|---:|---:|
| 1,000 | 658.59 | 311.55 | 239,182 | 4,033 | 8.71 | 0.16 |
| 10,000 | 1975.96 | 122.17 | 2,381,238 | 4,095 | 87.02 | 0.16 |
| 50,000 | 11032.49 | 656.55 | 11,981,291 | 4,150 | 434.52 | 0.15 |

Source artifacts: `outputs/history-before.txt` and `outputs/history-after.txt`. Every current path is compact; `default_state` and `compact_header` benchmark labels both exercise bounded output. No legacy benchmark path remains. The checked frontend request wrapper sends `X-Echo-Compact: 1`; deployed artifacts were not inspected, and server behavior no longer trusts header presence.

At 50,000 messages the dated query changed from a sequential scan (~6.284 ms, 49,500 rows discarded) to an index scan (~0.189 ms, 500 rows selected). `sent_at` indexing is justified for those date-filtered reads. The representative all-history accepted-count plan was also captured; full-history totals still grow with history. Existing compact-path p95 was 609.05 ms before and 685.81 ms after under differing host load: no overall compact-path speedup is claimed. The primary improvement is eliminating the unbounded default projection. The removed recent-contact rule no longer scans outbound history.

## Implementation and acceptance boundaries

- PERF-101: compact state/write default; paginated detail/export paths retained. Old callers expecting embedded history must adapt.
- PERF-102: measured at 1k/10k/50k and EXPLAIN ANALYZE captured; date index added. History aggregation is not eliminated.
- OPS-102: draft-only generic audit rows removed; meaningful specific audits remain.
- OPS-103: health probes, migration ordering, host monitor/backup timers, and email routing implemented. Ammar confirmed `ammar@onesmarter.com`; active opted-in administrators also receive alerts. Actual SMTP, AWS target/IAM/KMS, timer activation, ten-minute alert arrival, and latest off-host backup restoration remain deployment gates.
- OPS-104: MultiFernet rotation command, dry run, rollback on failure, new-key-only decrypt tests.
- REL-104: dispatch/sync and mailbox/preparation tasks expire. Ten-minute real worker-outage execution counting has not been performed.
- PRIV-101: owner chose keep data pending review; defaults remain off, review report includes both timestamps. Legal basis and an approved deletion period remain unresolved; no deletion is scheduled.
- ARCH-101: documented omission contract; omitted optional account/sender/group/contact/template/conversation fields retain values. Draft documents and supplied step arrays are explicit replacements.
- ARCH-102: TextChoices, database checks, pre-migration invalid-value guard, and centralized campaign transitions. Production preflight still occurs during deployment.
- UX-101: script-free language/viewport-aware confirmation and success pages with sender name and masked recipient. Automated markup assertions pass; physical phone/screen-reader checks remain outstanding. This does not complete the separately planned campaign-footer and unsubscribe-list feature.

The isolated pg_dump/restore and Redis outage/recovery drill passed (`outputs/hardening-recovery.txt`). No live database restore, production email, Git push, deployment, or automatic deletion was performed.

## Final local validation

161 backend tests and 38 frontend tests passed. Ruff correctness and CI-format checks, frontend lint/format/build, migration-drift checks, production-mode Django checks, Compose configuration validation, and shell syntax checks passed. Existing local database preflight found zero unexpected status/delivery values. New migrations were exercised only in disposable tests; running application containers were not rebuilt/restarted. Hosted CI and cloud deployments were not observed.
