Current behavior: all state/write responses are compact, including clients without the header. See `HARDENING_RESULTS_2026-12-05.md` for current measurements and `OPERATIONS_SETUP.md` for operational deployment requirements. Older measurements below are historical baselines.

Current behavior: all state/write responses are compact, including clients without the header. See `HARDENING_RESULTS_2026-12-05.md` for current measurements and `OPERATIONS_SETUP.md` for operational deployment requirements. The older measurements below are historical baselines.

# Performance, retention, and recovery

## Implemented boundaries

The current frontend requests bounded workspace pages (50 records per collection), SQL totals, paged contact/message details, and streaming recipient exports. The legacy full snapshot remains available for older clients; it is unsuitable for large workspaces. Search in collection headers filters the current page; recipient detail search runs on the server.

Audience preview and launch share eligibility rules: group ownership, deduplication, suppression, and the preceding 30 days of submissions. Preview does not reserve recipients; launch rechecks. Schedule interpretation uses the selected IANA time zone. Nonexistent or ambiguous local DST times require correction or an explicit offset.

Launch inserts enrollments and jobs in batches. HTML rendering runs in leased batches of 100; no HTML campaign job is released until preparation completes. Failed preparation remains held for review, rather than sending a partially prepared campaign. Plain text launch and contact imports still run synchronously within bounded transactions.

Mailbox polling is a separate task per sender, with a 180-second lease and at most 100 UIDs per run. Network waits do not hold database transactions. Successfully handled earlier UIDs remain committed when a later fetch fails. Missing metadata/body is retried; malformed or oversized messages create metadata-only quarantine records. Quarantine requires operator review and is not silently treated as a reply.

## Synthetic PostgreSQL measurements, 2026-12-02

Local Docker, 20 measured reads per size; one separate Python allocation sample. Each case contains the stated contact count and the same number of historical messages. SMTP/IMAP are not exercised. Results are not a production capacity guarantee.

| Contacts/history | Legacy p95 | Compact p95 | Legacy payload | Compact payload | Import | Plain-text launch |
|---|---:|---:|---:|---:|---:|---:|
| 1,000 | 147 ms | 46 ms | 239,057 B | 3,788 B | 130 ms | 140 ms |
| 10,000 | 1,320 ms | 114 ms | 2,381,113 B | 3,847 B | 1,142 ms | 1,471 ms |
| 50,000 | 6,341 ms | 305 ms | 11,981,166 B | 3,900 B | 4,905 ms | 7,568 ms |

At 50,000 records the measured Python allocation peak fell from 453 MB to 143 KB. Query count increased from 18 to 35 bounded/aggregate queries; SQL aggregates still perform work proportional to history. These results cover one synthetic group/campaign and do not establish concurrency performance or hundreds-of-campaign behavior.

Reproduce on a disposable test database only:

```sh
docker compose run --rm -e ECHO_TEST_DATABASE=test_echo_benchmark -e REDIS_URL=redis://redis:6379/14 api python manage.py benchmark_workspace --samples 20
```

The command creates and destroys its test database. Never point the test database setting at production. The test user must have database creation permission. Large imports/launches remain synchronous; evaluate a background import workflow if production latency or concurrent workloads exceed the service budget.

## Retention: keep data, review reports first

This is the owner's selected policy. No automatic correspondence, contact, suppression, or audit deletion is enabled. The only scheduled cleanup removes expired Django sessions. Review candidate counts with:

```sh
docker compose exec api python manage.py retention_report --older-than-days 365
docker compose exec api python manage.py check_operations
```

The report is read-only. Suppression records remain intact. Any future destructive cleanup needs a reviewed scope, recoverable backup, and an explicit approved policy. Health reports distinguish dispatcher heartbeats, stale mailbox sync, uncertain submissions, quarantines, and failed preparation. A healthy dispatcher alone does not prove successful mail delivery; monitor the additional counts and oldest due time.

## Backup and recovery procedure

1. Pause campaigns and stop worker/beat before a coordinated backup or restore. Keep the API read-only during the consistency window. Record the deployed backend/frontend commit and applied migrations.
2. Create an encrypted off-host PostgreSQL backup using the deployment's approved backup tooling. Keep a separate protected copy of configuration and `ECHO_CREDENTIAL_KEY`; a database backup alone cannot decrypt mailbox credentials. Never store either artifact in Git.
3. Restore first into an isolated database with no outbound network and no worker/beat. Do not replace the live database during a rehearsal. Verify migrations, row counts, ownership, login, suppression records, representative message history, and credential decryption without sending mail.
4. Compare the restored checkpoint with provider Sent folders and live submission records. A restore can rewind an already accepted message to queued: do not resume sending blindly. Reconcile uncertain and post-checkpoint submissions before enabling workers.
5. Keep campaigns paused while switching the API to the verified database. Bring up worker/beat only after reconciliation, then resume selected campaigns and monitor errors and queue age. Keep the original database/backup until recovery is accepted.

A restore drill has not been verified by these unit tests. Record backup age, restore duration, reconciliation results, and approved recovery objectives during the production rehearsal. Never run `docker compose down -v` as an upgrade or recovery step.

## Production gates still open

- Configure actual Vercel frontend and AWS API domains, cookie/CSRF/CORS settings, and a trusted proxy boundary; verify sign-in/out through those real origins.
- Test IONOS and PrivateMail SMTP/IMAP using authorized test accounts: reply correlation, portal replies, bounce/DSN handling, reconnect, rate limits, and failure recovery. SMTP acceptance is not universal delivery confirmation.
- Verify shared cache/broker, worker and beat monitoring, TLS, secrets management, backup storage, and a successful isolated restore drill.
- Run concurrent import/launch/poll workloads on the intended AWS instance and database. Set operational latency/queue-age targets before enabling production campaigns.

Local builds, synthetic benchmarks, and a Git push do not close these deployment gates.

## Final local verification

The combined working tree passed 82 PostgreSQL backend tests, 25 frontend tests, nine Playwright browser contract tests, frontend build/lint/format checks, and backend Ruff checks. Both additive migrations applied locally. The rebuilt local Docker stack passed a real login and navigation smoke test across every main screen and administrator Access, with no browser runtime errors. Contract tests use mocked API responses; the smoke test uses the real local API. This is local evidence, not a live-provider or cloud deployment check.
