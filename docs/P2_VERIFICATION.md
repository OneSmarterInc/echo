# P2 implementation and verification — 2026-12-05

This records local source changes. It is not a production acceptance certificate. Earlier authorized fixes remain in the working tree; nothing in this pass activates timers, sends real mail, changes live records or deploys either repository.

| Task | Implementation / regression evidence | Remaining release check |
|---|---|---|
| P2-001 | Omitted account/sender fields preserved; explicit empty values intentional; new role required; last-admin result guard. `test_audit_regressions` | Deploy backend |
| P2-002 | Explicit transition matrix; no launch bypass; Completed terminal except self-save/archive. `check_campaign_states` is a read-only preflight; `test_audit_regressions` | Owner review of any legacy invalid rows; deploy matching frontend |
| P2-003–005 | Auth failure preserves attempts/queue; sender rejection pauses mailbox; three failures trip breaker; only enhanced 5.1.x creates a global block. `test_smtp_recovery` | Real IONOS/Namecheap SMTP codes and review of old incorrect suppression rows |
| P2-006 | Contact controls normalized; safe legacy merge; message built before connection; no SMTP for build error. `test_audit_regressions` | Deploy backend |
| P2-007 | Owner/admin queue resolution, evidence note/time, duplicate warning and audit; repeated resolution rejected. `test_maintenance`, frontend Maintenance tests | Provider log review by operator |
| P2-008 | Current-password proof, password validation, per-user atomic throttle, retained current session and invalidated others. `test_maintenance` | HTTPS browser acceptance |
| P2-009 | Compact response unconditional; explicit internal snapshot selections bounded; paged reads in frontend. `test_hardening`, prior history benchmark | Confirm deployed frontend revision before backend rollout |
| P2-010 | API/worker/beat probes, host five-minute monitor, daily encrypted off-host backup script and runbook | Host provisioning; actual alert receipt within ten minutes; restore latest scheduled artifact |
| P2-011 | Owner/date/pending legal basis recorded; two timestamp counters in read-only retention report | Legal advice and approved retention period remain open |
| P2-012 | Coverage pinned; CI XML/HTML artifact; maintained regressions replace defect-asserting runner | Hosted run and uploaded artifact after push |

## Deliberate compatibility and safety details

- Existing resolution route remains `/api/queue/<uuid>/resolve/` with `outcome`, required evidence `note`, and provider-confirmed `sentAt` for sent messages. It is already used by the frontend. This is stricter than the proposed outcome-only endpoint; do not infer provider submission time from an uncertain attempt.
- Password payload keeps `currentPassword` / `newPassword`; the per-user throttle counts every change attempt at five/minute and uses the shared atomic cache helper. It does not reset the login account budget.
- Self-saves and Running/Scheduled transitions remain supported by the existing client. Completed campaigns no longer pause/resume/edit. Legacy non-draft campaigns with no enrollments must be reviewed before repair; the preflight never resets them.
- Bare SMTP codes without a 5.1.x enhanced code never globally suppress an address. This intentionally avoids guessing from provider prose.
- No legacy full-snapshot feature flag is added: it would reintroduce the unbounded response being removed. `snapshot(user, None)` returns compact state for compatibility; explicit selected snapshots are internal only. Old clients expecting full embedded history need the paged frontend first.
- The owner requested keeping data pending review. No tracking or backup lifecycle deletion is enabled. The privacy record explicitly leaves the legal basis and retention period pending.

## Historical probes

`docs/audit/evidence/audit_probes.py` now runs the maintained desired-behavior tests for starvation, invalid nested input, suppression scoping, authenticated throttle and connection-window revocation. Its old defect assertions remain recoverable from Git history. The old recent-history probe is superseded by the approved removal of the recent-contact exclusion and the private paginated-history policy (`test_server_preview_allows_recent_without_exposing_timestamps`). `frontend-race.mjs` delegates to the maintained `Production.test.tsx` React regression suite rather than extracting and executing stale source text. Historical result text files are evidence, not current pass claims.

## Verification commands

- `ruff check backend` and the workflow's named Ruff format check.
- `coverage run backend/manage.py test mailroom`, then `coverage report`, `coverage xml`, `coverage html` (isolated database/cache only). No threshold yet. Coverage includes synchronous task calls exercised by tests, not separate live worker processes.
- Local PostgreSQL/Redis wrapper: `sh scripts/qa_local.sh "$PWD/backend" coverage`, after downloading the pinned Linux coverage wheel to `work/qa-wheels`; reports appear under `work/qa-plan/`.
- `python scripts/qa_backup.py` on Linux verifies success/failure/upload/cleanup flow with fake executables; it does not prove cryptographic recovery or S3 delivery.
- `sh scripts/qa_recovery.sh` validates synthetic PostgreSQL restore and Redis recovery. Production scheduled-artifact acceptance follows [RUNBOOK.md](RUNBOOK.md).

## Local results

Final isolated PostgreSQL/Redis run: **173 tests passed**, migration drift check clean. Coverage reports generated: **85% combined statement/branch coverage** (no threshold). XML and browsable HTML are in `work/qa-plan/coverage.xml` and `work/qa-plan/coverage-html/index.html`; full log: `outputs/p2-coverage-final.txt`.

Frontend: **38 tests passed**, build, lint and format checks passed. Maintained historical-probe runners: **6 backend tests** and **12 frontend tests** passed (these overlap the suites and are not additional unique tests). Four synthetic backup success/failure cases passed. Isolated PostgreSQL restore and actual Redis stop/restart recovery passed (`outputs/p2-recovery.txt`). Ruff lint, required formatter checks, Compose configuration and diff whitespace checks passed.

Hosted CI/artifact upload, target-host monitoring, real SMTP alert receipt, real age/S3 recovery and restoring the latest scheduled backup are not verified. No services restarted, no live database changed, no mail sent, no commit/push/deployment in this P2 pass.
