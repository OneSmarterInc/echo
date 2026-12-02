# Echo risk-based QA test plan

2026-12-02. Companion to [audit](WEBSITE_PROJECT_AUDIT.md) and [implementation tasks](IMPLEMENTATION_PLAN.md). Cases below describe desired behavior after fixes unless explicitly labelled existing behavior. **Planned is not passed.**

## Scope, environments and evidence rules

Cover both checkouts, authenticated workspace APIs, sender setup, recipient import, template rendering/export, campaign lifecycle, sending reservation/retries, IMAP correlation, unsubscribe, permissions, persistence, accessibility and deployment recovery. Exclude unauthorized real-provider sends, public penetration tests, load tests on shared/live systems, destructive migrations and real contact data.

Use isolated PostgreSQL 17 and Redis 7 for concurrency/integration, Python 3.12 with repository requirements, and the frontend lockfile with Node 24 as CI specifies. SQLite is acceptable for unit and request-validation checks but **cannot validate select_for_update/skip_locked behavior**. Disable external SMTP/IMAP at the test boundary using mocks/fake servers; use deterministic time and generated test-only encryption/session keys. Do not source production `.env`. Treat broker/database outage tests as local-only.

Fixtures: Admin A, Admin B, User A, User B, inactive User C; two Ready senders with disjoint assignments, one Paused and one Not connected sender; owner-scoped groups with valid/invalid/duplicate/suppressed/recent contacts; text and hostile HTML templates; Draft, Scheduled, Running, Paused, Archived, Completed campaigns; queued/sending/accepted/failed/uncertain jobs; matched and unrelated incoming messages. All emails use reserved example domains. Generate fresh IDs per run.

For scale checks use 1,000/10,000/50,000 synthetic contacts, bounded history and known payload sizes; this is a proposed local benchmark, not an executed load test. Record commit pair, DB engine/version, test command, counts, wall time, pass/fail, fixture scale and sanitized artifacts. Never record mailbox secrets or unsubscribe tokens in screenshots/logs intended for distribution.

## Role and permission matrix

| Action | Anonymous | User A | User B | Admin |
|---|---|---|---|---|
| Read workspace | Deny | A-owned records + assigned senders | B-owned records + assigned senders | All owner-scoped records |
| Change A campaign/group/template | Deny | Allow | Deny | Allow |
| Change/test sender, manage accounts | Deny | Deny | Deny | Allow |
| Reply to A enrollment | Deny | Allow only with assignment, Ready sender, matching incoming and no suppression | Deny | Allow with Ready sender and no suppression |
| Delete/demote last active admin | Deny | Deny | Deny | Deny |
| Unsubscribe token GET | Confirmation only | Same | Same | Same |
| Unsubscribe token POST | Suppress token's recipient | Same | Same | Same |
| Global suppression read/manual write | Deny | Current code allows; desired policy pending SEC-002 | Same | Allow under approved policy |

For unauthorized object requests assert no object data or existence detail beyond the agreed error contract. Missing UUID and invalid UUID differ: malformed identifier should return 400/route 404 appropriately; no 500.

## Risk-based test matrix

| Case | Priority | Level | Finding/task | Execution status in this audit |
|---|---|---|---|---|
| QA-01 Queue fairness/reservations | P1 | Unit + PostgreSQL integration | ARCH-001 / P1-001 | Follow-up: 12 blocked-prefix combinations, bounded traversal and concurrent-worker test passed on PostgreSQL; broader planned scenarios remain separate |
| QA-02 Async state durability | P1 | Unit + component + browser | ARCH-002 / P1-002 | Follow-up: React request-order/retry/logout/recovery tests and concurrent PostgreSQL edit preconditions pass; actual two-browser-tab verification pending |
| QA-03 Login abuse controls | P1 | API + Redis + proxy | SEC-001 / P1-003 | Authenticated throttle bypass reproduced; fixed behavior pending |
| QA-04 Suppression scope | P2 | API + integration | SEC-002 / P2-001 | Current global behavior reproduced; policy pending |
| QA-05 Revocation during send | P1 | Unit + PostgreSQL | SEC-003 / P1-004 | Deactivation race reproduced with mock SMTP |
| QA-06 Safe HTML export/render | P2 | Contract + browser | SEC-004 / P2-002 | Source review only; send sanitizer existing test passes |
| QA-07 Secret-safe request logging | P2 | Integration + staging | SEC-005 / P2-003 | Configuration review only |
| QA-08 Nested schema validation | P2 | API | QA-001 / P2-004 | 8 nested-validation methods pass on PostgreSQL; see follow-up evidence |
| QA-09 CI regression gates | P2 | CI | QA-002 / P2-005 | 46 PostgreSQL, 22 frontend, 3 browser tests pass locally; hosted CI pending |
| QA-10 Bounded data work | P2 | Query/benchmark/integration | PERF-001 / P2-006 | Source review; no scale measurement |
| QA-11 Audience/time parity | P2 | Service + API + browser | PROD-001 / P2-007 | Missing lastContact reproduced; full parity pending |
| QA-12 Retention/recovery/audit | P2 | Management command + integration | PROD-002 / P2-008 | Policy and implementation pending |
| QA-13 Draft visibility | P2 | Component + API | UX-001 / P2-009 | Source review only |
| QA-14 A11y/responsive | P2 | Browser + manual | UX-002 / P2-010 | Markup reviewed; browser timed out |
| QA-15 IMAP bounded progress | P2 | Fake service + PostgreSQL | OPS-001 / P2-011 | Source review and existing consume_message tests only |
| QA-16 Deployment/recovery acceptance | P1 | Staging end-to-end | OPS-002 / P1-005 | Synthetic deploy check passes; staging pending |

## Reproducible functional and security cases

### QA-01 — Fair selection and exactly-once reservation

**Preconditions:** Ready assigned sender; 100 earlier due queued jobs in paused campaign; one later eligible active job and one manual reply. Fake SMTP records attempts; clock inside active window.

**Steps:** Run one dispatcher iteration; repeat with 101 blocked jobs, Archived and out-of-window campaigns. Run two PostgreSQL workers concurrently against the same sender. Test same due_at values, daily cap, suppressed recipient, stopped enrollment, inactive owner and next_send_at in future. Interrupt worker before and after SMTP acceptance.

**Expected:** Eligible work progresses within agreed bounded iterations; no simultaneous duplicate send; cap and spacing apply across campaigns/replies. Paused outreach remains paused; archive handling matches policy. Ambiguous post-submission interruption becomes uncertain and never auto-retries. Run next day across UTC cap reset. Existing probe currently demonstrates starvation, not success.

### QA-02 — Edits survive slow and failed requests

**Preconditions:** Logged-in browser with saved draft and controllable GET/POST completion.

**Steps:** Start refresh, type an edit, complete old GET. Start save, type more, complete earlier POST. Delay a sender-test/reply operation while changing a draft. Return 500, network timeout, 403 expired session, malformed JSON and 429. Retry; use two tabs to update same record; close/navigate during pending save; sign out while save is in flight.

**Expected:** Newer edits remain; only acknowledged changes clear. Failed data remains recoverable with retry/discard; no false Connected/Saved indicator. Session expiration provides sign-in recovery; secrets never enter durable browser storage. Conflicting revision returns actionable conflict rather than silently overwriting. A delayed response after logout cannot restore authenticated workspace state.

### QA-03 — Login and session security

**Preconditions:** Fresh shared Redis cache; valid CSRF token; anonymous client and authenticated ordinary-user session.

**Steps:** Make 11 wrong-password attempts within a minute from each context; vary target account, case/whitespace in email, forwarded headers and originating IP through the intended proxy. Repeat concurrently; interrupt Redis. Attempt login/logout/mutate without CSRF, with foreign Origin and expired session. Change password, deactivate user and retry existing session.

**Expected:** Login limit applies regardless of prior session; target budgets and trusted-IP policy cannot be trivially reset; consistent error avoids account enumeration. Cross-site unsafe requests fail. Password/session invalidation and activity checks follow Django behavior; logout clears authentication. Cache outage policy is documented and observable. No password in logs. Current authenticated bypass probe is expected to fail once converted to desired behavior.

### QA-04 — Ownership and shared suppression

**Preconditions:** A/B disjoint ownership and sender access, global suppression of one A contact, a valid unsubscribe token and random nonexistent token.

**Steps:** B lists state and attempts A campaign/group/template/conversation writes; B tries sender/account control and arbitrary suppression. Anonymous GET then POST token; POST repeatedly; suppress while job is queued and during controlled SMTP connection. Request nonexistent IDs.

**Expected:** Ownership checks hold on every mutation. List/manual-suppression outcomes match approved policy; no unrelated address/reason leak. Valid token POST is idempotent and globally stops queued outreach; GET alone has no effect. Invalid token discloses no contact. Already-submitted mail cannot be recalled; race boundary is documented.

### QA-05 — Revocation at send boundary

**Preconditions:** Owner has active account/assignment; job reserved; SMTP connection paused by test hook.

**Steps:** Deactivate owner, remove sender assignment, demote owner/admin, or change sender Ready to Paused before releasing the connection hook. Repeat each independently. Test no revocation and an administrator permitted to send.

**Expected:** Final authorization check cancels unauthorized job with reason, no SMTP submission and no follow-up. Valid unchanged permission sends once. Post-submission revocation cannot recall mail and is not falsely reported as cancellation. Concurrency test records the exact authorization/submission boundary.

### QA-06 — Templates, email and download safety

**Preconditions:** Owner and admin inspecting templates; isolated browser with network interception; malicious fixtures contain harmless marker scripts, event handlers, disallowed URLs and CSS/style boundary markers.

**Steps:** Save, preview, export and open exported output; render through `render_html`; launch against fake SMTP; compare plain/HTML parts, signatures, personalization escaping and unsubscribe footer. Edit source template after launch; try external stylesheets/local file references.

**Expected:** Preview and safe export execute no marker and make no unauthorized requests; rendering fetches no external/local resources. Allowed layout remains usable. Template edits do not mutate launched message content; late-bound signature behavior is documented. Export ownership holds. Test oversized strings at exactly/above configured limits and missing plain-text alternative.

### QA-07 — Logging redaction

**Preconditions:** Synthetic unique token, fake password and secret markers; configured application/proxy logs in isolated environment.

**Steps:** Exercise login failure, sender test failure, unsubscribe GET/POST, malformed mutation and SMTP/IMAP failure. Search all captured request/access/error/trace outputs for markers; confirm route/status/request-ID evidence remains.

**Expected:** No reusable unsubscribe token, password, encrypted credential or correspondence body appears. Route template, status, actor identifier when appropriate and safe failure code remain. Include cloud logging sources during authorized staging review.

### QA-08 — API negative and boundary matrix

**Preconditions:** Authenticated synthetic user and baseline DB counts; use JSON API requests.

**Steps:** For patch, list rows, group contacts, draft, design and sequence fields test missing/null/string/number/list/object types; integer subject reproduces current defect. Test 0/1/20/21 steps, 29/30/86400/86401-second spacing, negative/90/91-day delays, empty/equal/reversed time windows, invalid zone, 998/999 subject characters, newline subject, duplicate/invalid UUIDs, invalid email, 1,000/1,001 patch rows, 50,000/50,001 contacts, oversized request and invalid status transitions. Attempt forged counters, sender Ready and other-owner IDs. Check overlong provider against model max_length.

**Expected:** Stable 400/413/403/404 as contracted, no 500 or traceback, no partial writes, no secret echo; valid boundaries succeed. Unknown fields rejected or documented, never silently widen permissions. Invalid draft/template cannot persist data that crashes the UI. Repeat on PostgreSQL to catch constraints SQLite does not enforce identically.

### QA-09 — Test and CI reproducibility

**Preconditions:** Fresh checkout of both revisions with lockfiles; clean disposable test DB/cache.

**Steps:** Install pins, run unit/API/component tests, migration drift check, PostgreSQL concurrency tests, build/type/lint/format and dependency audits. Introduce a temporary failing fixture in isolated test branch to confirm gates stop merge. Run browser journey: login → group → sender metadata with fake test endpoint → template → draft → fake launch → matched reply → queued response → logout.

**Expected:** No external send, reproducible result/artifacts, independent frontend/backend pipeline statuses. Security advisories triaged with affected path/version evidence. Coverage measured only if a coverage tool actually runs; no threshold invented from test count.

### QA-10 — Query, payload and bulk-operation budgets

**Preconditions:** Isolated PostgreSQL fixture at three agreed sizes; synthetic histories; representative mailbox/user count.

**Steps:** Record query count/EXPLAIN, response bytes, memory and p50/p95 for state, paginated lists, mutation, launch, CSV import and dashboard. Run small concurrent unrelated admin mutations during large import. Follow pages while data changes; import duplicate file twice; break job mid-batch and resume.

**Expected:** Bounded page sizes, stable ordering and scoping; no duplicate contacts/enrollments or missing page entries under documented consistency model. Budgets are set from product capacity requirements and measured baseline, then enforced. Report launch preparation separately from SMTP latency. Do not perform production load tests.

### QA-11 — Audience, schedule and recovery parity

**Preconditions:** Overlapping groups, suppressed contact, recently accepted send at 29/30/31 days, no-history contact; browser zone differs from selected campaign zone.

**Steps:** Toggle excludeRecent, reorder chosen groups, compare preview count and actual enrollments; suppress one address between preview and launch. Schedule with datetime-local in selected zone; test weekday/weekend, window boundary, DST ambiguous/nonexistent time and UTC midnight cap. Make preview request fail then retry; launch twice with same ID.

**Expected:** Unchanged data yields identical eligibility; changed data revalidates with clear explanation, no private history leakage. No eligible recipients is explicit. Schedule time is interpreted consistently; edge cases are rejected or resolved by documented policy. Duplicate launch does not duplicate enrollment/send. Estimates remain labelled approximate.

### QA-12 — Data lifecycle and recovery

**Preconditions:** Approved retention/recovery policy, encrypted staging backup and separate protected key backup; synthetic user/contact/history graph.

**Steps:** Run retention dry-run, inspect planned actions, execute only on disposable data; interrupt/restart batch. Export/delete/anonymize per approved scope; restore database and key in fresh environment. Perform lost-admin recovery with identity verification. Review account/mailbox changes in structured audit. Run session cleanup.

**Expected:** No unauthorized cross-owner data, preserved opt-outs, idempotent processing and understandable PROTECT behavior. Restored data/credentials work within approved RPO/RTO. Logs contain actor/target/outcome without secrets; recoveries are attributable. Policy must precede production destructive actions.

### QA-13 — Owned drafts and unavailable senders

**Preconditions:** User-owned Draft with no sender, own Draft with a ready sender, launched campaign with later-revoked assignment; another user's campaign.

**Steps:** Login as ordinary user; visit Campaigns, filter Drafts, reload and resume empty-sender draft; revoke one assignment and refresh; attempt launch/reply against unavailable sender.

**Expected:** Owned work stays visible according to historical-access policy; actionable assignment warning, no unauthorized send. Other-owner work stays hidden. Page/search/selection survives ordinary refresh. No empty detail panel caused by an invisible selected campaign.

### QA-14 — Accessibility, responsive and exploratory UI

**Preconditions:** Working isolated browser with synthetic data; representative supported browsers, screen reader and keyboard.

**Steps:** Inspect widths 360/390/768/1366/1920, 200% and 400% zoom, long Unicode names/emails and many rows. Traverse login, sidebar, wizard, CSV mapping, template editor, sender/account dialogs, inbox reply and queue without mouse. Measure text/focus/control contrast; inspect dialog names, field associations, errors and live regions. Test Escape, focus entry/return, touch targets and reduced motion. Navigate away with unsaved template/form input.

**Expected:** No unreachable controls or accidental data loss; table overflow is usable; keyboard focus visible; dialog has name and appropriate focus return; validation errors are announced and associated. WCAG 2.2 AA assessed criterion-by-criterion; 44px target is a usability goal, not an automatic claim that smaller controls violate AA. No global score until executed evidence supports it.

### QA-15 — IMAP contracts and task failure isolation

**Preconditions:** Fake SMTP/IMAP services, deterministic UIDVALIDITY/UID streams and controlled timeout/parse-failure injection.

**Steps:** Process matched reference reply, unrelated mail, forged/mismatched sender, Auto-Submitted, repeated Message-ID, HTML-only body, malformed MIME, >5 MB body, missing size metadata, UIDVALIDITY reset and >100 queued UIDs. Match success/failed/delayed DSN to known/unknown recipient and Message-ID. Interrupt task; run sync and dispatch concurrently; delay one of several mailboxes past task budget.

**Expected:** Only eligible matched mail imported, duplicate consumption idempotent, replies stop follow-ups, unknown DSN does not alter jobs. Correlation is not labelled cryptographic sender authentication. Parse errors are quarantined and observable, transient metadata failures retried; size skips explicit. Other mailboxes progress, no long lock blocks admin changes, lease expiry/replay safe. Missing provider evidence stays unconfirmed.

### QA-16 — Release and operations acceptance

**Preconditions:** Authorized staging environment with final proxy chain/domains, isolated DB/cache, monitoring, approved provider test mailbox/internal recipients and backup/key recovery plan.

**Steps:** Verify HTTPS/redirect/host handling; same-origin API rewrite; cookie Secure/HttpOnly/SameSite, trusted CSRF origins, logout and expired-session recovery; unsubscribe from actual mail URL; no cached private responses. Run migrations on restored copy, deploy/restart worker/beat and verify one scheduler. Stop Redis/DB in staging; check readiness and alerts. Restore backup/key and roll back compatible code. Send one explicitly authorized internal test and verify acceptance, reply stop, response, opt-out and bounce evidence where provider supports it.

**Expected:** All P1 findings closed with evidence; secrets least-privileged; sessions and unsubscribe work across actual domains; queue/sync freshness alerts fire; restore meets agreed objectives. SMTP accepted is not labelled inbox delivered; unsupported DSN remains unconfirmed. Deployment is a separate status from tests and pushes.

## Test pyramid and release gates

- Unit: schema boundaries, eligibility/time math, state merge/generation guards, sanitizer/export and outcome classification.
- Integration: real PostgreSQL locking/constraints/transactions, Redis throttle behavior, idempotency, migrations and ownership on every endpoint.
- Contract: fake SMTP/IMAP/DSN fixtures, client request/response schemas, proxy session/cookie semantics.
- End-to-end: minimum admin and ordinary-user critical journeys, network loss, revocation, accessible dialogs and logout.
- Manual/specialist: screen reader, visual/contrast, mail-client rendering, actual provider DSN behavior, recovery drill and separately authorized penetration testing.

Release requires all P1 desired-behavior cases passed, no unresolved high-impact regression, P2 policy decisions documented, migration/backups/rollback validated, and explicit production deployment evidence. Green helper tests alone are insufficient. No test coverage percentage was measured in this audit.

## Tests actually executed

| Execution | Result |
|---|---|
| Django `test mailroom --verbosity 2`, isolated SQLite | 22 passed, 14.603 s |
| Audit backend probes | 6 passed reproducing existing defects/behavior, 3.951 s; initial host-configuration harness error corrected |
| `node docs/audit/evidence/frontend-race.mjs` | Confirmed delayed refresh overwrites newer edit |
| Frontend `npm test` | 7 passed, 1 test file |
| Frontend `npm run build` | tsc + Vite passed |
| Migration drift / compileall / pip check | Passed / passed / no broken requirements |
| Synthetic production `check --deploy --fail-level WARNING` | Passed; live configuration not checked |
| Prettier check | One file fails: `frontend/vite.config.ts` |
| npm install advisory summary | 52 packages audited; zero vulnerabilities reported by npm at that time |
| Local browser preview | Navigation timed out; no visual/a11y pass |
| PostgreSQL concurrency, staging/provider, restore, full E2E | Not executed |

Exact commands and saved reproduction artifacts are linked in the [audit appendix](WEBSITE_PROJECT_AUDIT.md#11-commands-results-and-evidence-appendix).

## QA-08/09 implementation follow-up

See [validation and CI evidence](../QA001_QA002_VALIDATION_AND_GATES.md) for the exact local scope, negative control, compatibility decisions, commands, and remaining integration checks. Historical probes above describe the audit baseline.
