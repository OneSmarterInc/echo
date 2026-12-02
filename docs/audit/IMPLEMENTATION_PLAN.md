# Echo implementation plan

2026-12-02. Based on [verified audit](WEBSITE_PROJECT_AUDIT.md); validation details are in [QA plan](QA_TEST_PLAN.md). This is a plan, not an implementation claim. Existing paths below were verified in the two local repositories. Any new module name is explicitly a candidate.

## Sequence and definition of done

Phase 0: preserve evidence and reproduce defects. Phase 1: fix P1 queue, authentication and persistence defects; verify PostgreSQL behavior. Phase 2: improve schema/contracts, privacy, operations and UI. Phase 3: optional product improvements after usage evidence.

Each PR must include a failing-before/passing-after regression, compatibility notes, no secrets/real recipients, reviewed migration if needed, and relevant existing test suites. Backend and frontend commits must be tracked separately. A passing local test is not production verification. Changes involving sending must retain uncertain-outcome holds and never automatically resend ambiguous jobs. Use QA IDs below as acceptance gates; current audit probes assert defective behavior and must be inverted/reworked for fixes.

## P0 — Immediate

No confirmed P0 incident or emergency change. Do not initiate production containment or migrate data based solely on this audit. Escalate only if investigation establishes active critical exposure or data loss.

## P1 — Before next release

### [P1-001] Prevent ineligible queue prefixes from blocking a mailbox

**Follow-up status:** Implemented and verified locally: 33 backend tests passed
on PostgreSQL, including concurrency and expanded queue regressions. See
[implementation evidence](../ARCH001_QUEUE_FAIRNESS.md). Deployment unverified.

- **Problem:** ARCH-001; first 100 queued rows can all belong to paused/out-of-window campaigns.
- **Goal:** Eligible outreach and manual replies make progress fairly without duplicate submission.
- **Likely files:** `backend/mailroom/tasks.py`, `backend/mailroom/tests.py`; `models.py` and a new migration only if measured query needs justify them.
- **Implementation steps:** 1. Specify archive cancellation policy. 2. Exclude static ineligible states in SQL. 3. Introduce bounded cursor scanning/round-robin selection for time-window eligibility. 4. Preserve sender locks, reservations, caps and reply exemptions. 5. Record queue-age metrics.
- **Security/data considerations:** No cancellation of submitted/uncertain rows; keep suppressions and ownership checks authoritative.
- **Acceptance criteria:** Active job after 100/101 paused/archived/out-of-window rows sends; no duplicate with two workers; manual replies cannot remain behind indefinitely blocked outreach.
- **Tests:** QA-01 on PostgreSQL, existing pacing/uncertain/cap tests, equal-due-time ordering.
- **Dependencies/blockers:** Archive semantics; isolated PostgreSQL runner.
- **Rollout:** Pause dispatcher for deployment if selection semantics change; resume against existing queue. Roll back code without resetting statuses or reservations.
- **Estimate:** M; concurrency edge cases drive uncertainty.

### [P1-002] Preserve edits across asynchronous responses

**Follow-up status:** Implemented locally using content preconditions rather than
revision columns, so no migration is needed. 38 PostgreSQL backend tests and 22
frontend tests passed. Legacy callers may still omit preconditions during rollout.
See [implementation evidence](../ARCH002_EDIT_CONCURRENCY.md).

- **Problem:** ARCH-002; stale GET/operation responses overwrite changes, and save errors discard input.
- **Goal:** Pending edits survive delayed responses and can be retried or explicitly discarded.
- **Likely files:** `frontend/src/Production.tsx`, `frontend/src/api.ts`, `frontend/src/App.tsx`; new `Production.test.tsx` candidate; backend `api.py`/`models.py` for a follow-up revision PR.
- **Implementation steps:** 1. Add edit/request generations. 2. Reconcile every response against edits made since request start. 3. Serialize commands with pending mutations. 4. Retain failed patches and display retry/discard state. 5. Add additive per-record revision checks in a separate PR for competing clients.
- **Security/data considerations:** Do not persist account/mailbox passwords to browser storage; keep login recovery distinct from ordinary network errors.
- **Acceptance criteria:** QA-02 interleavings preserve latest user text; expired session prompts reauthentication without silently losing nonsensitive draft data; successful saves clear only acknowledged changes.
- **Tests:** Controlled promise ordering, failed writes, double click, edit-during-reply/test-sender, two-tab conflict, pending logout and navigation.
- **Dependencies/blockers:** None for generation fix; serializer contract for server revisions.
- **Rollout:** Frontend generation fix first. Add server revision fields compatibly, then require preconditions after client rollout. Roll back client without removing additive columns.
- **Estimate:** M, revision phase M separately.

### [P1-003] Apply login protection to authenticated and anonymous requests

- **Problem:** SEC-001; AnonRateThrottle skips authenticated callers.
- **Goal:** Existing session never bypasses password-attempt protection.
- **Likely files:** `backend/mailroom/api.py`, `backend/config/settings.py`, `backend/mailroom/tests.py`; `deploy/Caddyfile` and `frontend/deploy/nginx.conf` for proxy policy if applicable.
- **Implementation steps:** 1. Use a login-specific throttle independent of request-user authentication. 2. Add normalized target-account and trusted-IP budgets. 3. Validate forwarded-header handling through selected deployment chain. 4. Record bounded, redacted authentication-failure events. 5. Add operational recovery/backoff guidance.
- **Security/data considerations:** Avoid account enumeration, raw email/password logging and permanent attacker-triggered lockouts. Redis outage policy must be explicit.
- **Acceptance criteria:** QA-03 caps authenticated and anonymous attempts; changing untrusted headers does not reset effective limits.
- **Tests:** Existing CSRF test plus target-account switching, multiple IPs, concurrency and cache failure.
- **Dependencies/blockers:** Proxy count/trust for staging; local throttle logic is independent.
- **Rollout:** Deploy backend/cache configuration together; monitor legitimate lockout rate. Rollback must retain a functioning protection rather than silently restoring bypass.
- **Estimate:** S/M.

### [P1-004] Revalidate send permission immediately before submission

- **Problem:** SEC-003; revocation during SMTP connection is missed.
- **Goal:** Deactivation or assignment revocation before final authorization check cancels the job.
- **Likely files:** `backend/mailroom/tasks.py`, `backend/mailroom/tests.py`; `models.py` if an authorization-version field is selected.
- **Implementation steps:** 1. Define the final authorization boundary. 2. Reload owner activity/role/assignment after connection. 3. Cancel unauthorized job with structured reason. 4. Specify version semantics if stronger synchronization is required. 5. Document already-submitted exception.
- **Security/data considerations:** Never promise recall or hold long user-wide locks during SMTP. Manual replies use campaign owner semantics today; decide whether to retain or distinguish initiating actor.
- **Acceptance criteria:** QA-05 blocks each revocation variant during mocked connection and preserves authorized sends.
- **Tests:** Race hook before SMTP submission, admin demotion, assignment loss, account deactivation, suppression and pause races.
- **Dependencies/blockers:** Product's revocation boundary; P1-001 review to keep selection and final checks consistent.
- **Rollout:** Stop/restart workers using normal deployment runbook; retain uncertain jobs. Additive schema only if needed; code rollback must preserve permission checks.
- **Estimate:** S/M.

### [P1-005] Complete split-host deployment and recovery acceptance

- **Problem:** OPS-002; current repository evidence cannot certify production.
- **Goal:** Staging proves authentication, unsubscribe reachability, queue health and recovery before enabling real outreach.
- **Likely files:** `frontend/vercel.json`, both READMEs, `compose.yaml`, `deploy/Caddyfile`, `backend/config/settings.py`; new operations runbook under `docs/` candidate.
- **Implementation steps:** 1. Inventory domain/proxy/secret ownership. 2. Add same-origin API rewrite with no caching. 3. Configure allowed hosts, public URL and exact CSRF origins. 4. Add readiness plus worker/beat/sync freshness monitoring. 5. Exercise DB/key restore and compatible rollback in isolated staging. 6. Obtain separate authorization for internal-recipient provider tests.
- **Security/data considerations:** Separate staging credentials and recipients; enforce HTTPS, protected logs and least-privilege database/network access. Never reuse test-mode settings.
- **Acceptance criteria:** QA-16 signed evidence for cookies/CSRF/login/logout/unsubscribe, provider acceptance/reply/bounce semantics, backup recovery and agreed RPO/RTO; no placeholder rewrite target.
- **Tests:** Staging smoke/browser suite, worker restart, Redis outage, database readiness and restore.
- **Dependencies/blockers:** Domain/provider/deployment-owner decisions; P1-001–004 complete; authorized external actions.
- **Rollout:** Deploy backend compatible contract, then frontend; enable sending only after gates. Roll back compatible code or verified snapshot with an explicit mail-reconciliation plan.
- **Estimate:** M/L; infrastructure access and provider timing unknown.

## P2 — Near-term

### [P2-001] Define and enforce suppression permissions

- **Problem:** SEC-002; shared email/reason disclosure and arbitrary global manual blocks.
- **Goal:** Preserve global opt-out enforcement while limiting data/actions to agreed roles.
- **Likely files:** `backend/mailroom/api.py`, `models.py`, `tests.py`; `frontend/src/App.tsx`, `Forms.tsx`.
- **Implementation steps:** Decide shared-workspace policy; separate suppression read/manual-write from internal delivery lookup; add permission checks and scoped summaries; keep token unsubscribe independent; document behavior.
- **Security/data considerations:** Never remove existing suppressions to satisfy visibility policy; avoid revealing whether an unrelated email exists.
- **Acceptance criteria:** QA-04 role matrix passes and queued sends remain suppressed globally.
- **Tests:** Nonowner/admin/token access and cross-owner sends.
- **Dependencies/blockers:** Data-owner authorization decision.
- **Rollout:** Backend enforcement first, client controls second; retain suppressed data through rollback.
- **Estimate:** M.

### [P2-002] Make template exports inert

- **Problem:** SEC-004; raw downloaded HTML bypasses sanitizer.
- **Goal:** Safe rendered export or clearly distinguished source text export.
- **Likely files:** `frontend/src/TemplateStudio.tsx`, `EmailPreview.tsx`, `backend/mailroom/transport.py`, `api.py`, `config/urls.py`, tests; render endpoint is new candidate.
- **Implementation steps:** Choose export contract; reuse sanitized server rendering; add restrictive export CSP; preserve allowed email markup; document external-image behavior.
- **Security/data considerations:** Export must respect template ownership; CSS/style-breakout and event handlers are untrusted input.
- **Acceptance criteria:** QA-06 active content stays inert and legitimate template output remains usable.
- **Tests:** Render fixtures, browser export opening in isolated context, no unexpected network requests.
- **Dependencies/blockers:** P2-004 validation; export contract.
- **Rollout:** Add endpoint then update UI. Safe fallback is source text, not raw executable HTML.
- **Estimate:** M.

### [P2-003] Redact unsubscribe capabilities from request telemetry

- **Problem:** SEC-005; token-bearing request paths enter default logs.
- **Goal:** Operational diagnostics without reusable recipient tokens.
- **Likely files:** `backend/Dockerfile`, `backend/config/settings.py`, `deploy/Caddyfile`, `frontend/deploy/nginx.conf`; new logging helper candidate.
- **Implementation steps:** Inventory each deployed request-log source; redact token path segments; attach route/status/request ID; set retention/access policy; scan synthetic logs for leakage.
- **Security/data considerations:** Preserve enough evidence for incidents without emails, bodies, credentials or tokens.
- **Acceptance criteria:** QA-07 synthetic token never appears in any configured logging sink.
- **Tests:** Application/proxy logging fixtures and staging trace checks.
- **Dependencies/blockers:** Actual hosting telemetry pipeline from P1-005.
- **Rollout:** Ship masking before external unsubscribe traffic; restricted remediation of historical logs requires separate retention authorization.
- **Estimate:** S/M.

### [P2-004] Validate nested API contracts before mutation

**Update:** Implemented locally with nested DRF serializers and PostgreSQL regression tests. External-client and historical-data inventory remains a rollout check. See [evidence](../QA001_QA002_VALIDATION_AND_GATES.md).

- **Problem:** QA-001; `.strip()` and nested structures assume types not enforced by request validation.
- **Goal:** Every invalid input has a stable 400 field error and no partial write.
- **Likely files:** `backend/mailroom/api.py`, `services.py`, `tests.py`; new `serializers.py` candidate; `frontend/src/api.ts` for structured errors.
- **Implementation steps:** Specify schema per patch variant; implement nested serializers; align length/enum constraints with models; validate before locks; preserve accepted legacy fields or version changes explicitly; validate persisted draft/template responses.
- **Security/data considerations:** No broad catch-all hiding DB faults; bound list/string sizes and reject unsupported fields intentionally.
- **Acceptance criteria:** QA-08 type/boundary matrix returns 400 without traceback or writes; valid existing client fixtures still work.
- **Tests:** Null/scalar/list/object variants, long strings, booleans, duplicate IDs, invalid timezone, malformed JSON and DB constraint errors.
- **Dependencies/blockers:** API compatibility fixture inventory.
- **Rollout:** Server validation first with client-compatible messages; data cleanup in a separately reviewed migration if needed.
- **Estimate:** M.

### [P2-005] Add missing regression and CI gates

**Update:** Both workflow definitions and focused browser tests implemented; local checks pass. Hosted CI, branch protection, and the full staging journey remain unverified. See [evidence](../QA001_QA002_VALIDATION_AND_GATES.md).

- **Problem:** QA-002; existing suites miss state races, queue fairness and PostgreSQL contention.
- **Goal:** Both repositories reject regressions before merge.
- **Likely files:** Both `.github/workflows/ci.yml`, `backend/mailroom/tests.py`, `frontend/src/model.test.ts`, `frontend/package.json`, `frontend/vite.config.ts`; new browser test folder candidate.
- **Implementation steps:** Add desired-behavior tests alongside each fix; add PostgreSQL TransactionTestCase contention scenarios; add isolated API/browser journey suite; configure lint/format/security triage; format Vite config only in its small PR.
- **Security/data considerations:** No provider credentials or real mail in CI; dependency scanners receive package metadata only.
- **Acceptance criteria:** QA-09 plus green test/build/type/format gates; security findings are triaged, not automatically suppressed.
- **Tests:** Run suites in both repositories; failure injection demonstrates gates fail when expected.
- **Dependencies/blockers:** P1 fixes and isolated frontend/backend test fixture setup.
- **Rollout:** Introduce gates after baseline cleanup; branch protection itself is a separate admin action.
- **Estimate:** M/L.

### [P2-006] Bound snapshot and bulk-write work

- **Problem:** PERF-001; full historical snapshot and per-contact synchronous writes.
- **Goal:** Bounded API payloads and predictable import/launch work.
- **Likely files:** `backend/mailroom/api.py`, `services.py`, `models.py`, `config/urls.py`, `frontend/src/api.ts`, `Production.tsx`, `App.tsx`.
- **Implementation steps:** Benchmark synthetic scale; add paginated contacts/campaigns/conversations/queue and aggregate counts; migrate consumers incrementally; replace per-contact upserts with bounded batches; narrow user lock scope; queue large preparation only when measured necessary.
- **Security/data considerations:** Scope every new endpoint before pagination; idempotent import jobs, explicit partial/failure results; DB constraints remain authoritative.
- **Acceptance criteria:** QA-10 measured payload/query/memory budgets approved for target scale; no full snapshot needed on every mutation.
- **Tests:** Pagination consistency, ownership, overlapping imports, queue ordering and record-count integrity.
- **Dependencies/blockers:** P2-004 contracts; agreed target volumes.
- **Rollout:** Add endpoints alongside snapshot; migrate per screen; remove legacy API only after consumer audit. Use online-safe index rollout supported by the actual database.
- **Estimate:** L across several bounded PRs.

### [P2-007] Share authoritative audience eligibility with review UI

- **Problem:** PROD-001; frontend lacks real recent-send data and estimates a different audience.
- **Goal:** Count and exclusions match launch semantics on unchanged data.
- **Likely files:** `backend/mailroom/services.py`, `api.py`, `config/urls.py`, `tests.py`, `frontend/src/Wizard.tsx`, `model.ts`, `api.ts`.
- **Implementation steps:** Extract eligibility computation; expose scoped preview count/reasons; debounce preview; revalidate at launch; clarify timezone/DST interpretation and nonbinding duration estimate.
- **Security/data considerations:** Do not disclose another owner's send history; globally enforce suppression independent of preview.
- **Acceptance criteria:** QA-11 exact count parity, no-recipient messaging and explicit selected timezone behavior.
- **Tests:** Recent boundary dates, dedup/order, cross-owner recent sends, DST and concurrent new suppression.
- **Dependencies/blockers:** Workspace-wide exclusion decision and P2-004.
- **Rollout:** Add endpoint first; frontend stops treating local estimate as final eligibility. Legacy launch remains protected.
- **Estimate:** M.

### [P2-008] Specify retention, recovery and structured activity records

- **Problem:** PROD-002; retained correspondence and recovery depend on manual practices.
- **Goal:** Documented and testable lifecycle, with attributable administrative changes.
- **Likely files:** `backend/mailroom/models.py`, `api.py`, `management/commands/create_echo_admin.py`, READMEs; new retention command/migration/runbook candidates.
- **Implementation steps:** Agree retention/RPO/RTO and recovery identity verification; define audit event target/outcome fields; implement export/anonymization dry runs; add scheduled session cleanup; drill recovery without exposing secrets.
- **Security/data considerations:** Preserve opt-outs and legally required evidence as decided by data owner; encrypt exported backups and separate credential key recovery.
- **Acceptance criteria:** QA-12 reviewed dry run, restoration and audit records; no destructive job enabled before retention approval.
- **Tests:** Protected foreign keys, batch restart/idempotency, audit redaction, deleted-user attribution and recovery verification.
- **Dependencies/blockers:** Data-owner policy and P1-005 recovery infrastructure.
- **Rollout:** Add metadata and dry-run mode first; explicitly authorized retention activation later. Restore procedure precedes any deletion.
- **Estimate:** M/L depending on policy.

### [P2-009] Keep owned incomplete drafts visible

- **Problem:** UX-001; sender filters hide legitimate server-returned campaigns.
- **Goal:** Users can find owned drafts/history while unauthorized send actions remain blocked.
- **Likely files:** `frontend/src/App.tsx`, `model.test.ts`; new component test candidate.
- **Implementation steps:** Use server scope for visibility; separate capability checks from record filtering; add unavailable-mailbox notice; preserve filter/selection state on refresh.
- **Security/data considerations:** Backend remains authoritative; never add other users' campaigns to compensate for missing UI state.
- **Acceptance criteria:** QA-13 empty-sender draft visible/resumable and revoked sender campaign readable according to agreed policy.
- **Tests:** Admin/user/no-sender/partially-revoked cases and stale record response.
- **Dependencies/blockers:** Historical access policy decision.
- **Rollout:** Compatible frontend change; rollback only affects display.
- **Estimate:** S.

### [P2-010] Name dialogs and verify keyboard/mobile journeys

- **Problem:** UX-002; shared native dialog has no programmatic title association.
- **Goal:** Accessible dialog name and predictable keyboard/focus behavior.
- **Likely files:** `frontend/src/ui.tsx`, `Forms.tsx`, `Wizard.tsx`, `styles.css`; browser checks candidate.
- **Implementation steps:** Associate unique heading and description IDs; verify Escape/focus restoration; run responsive and assistive checks across critical forms; fix only observed layout issues.
- **Security/data considerations:** No role controls should become focusable/usable when disallowed; announce server errors without exposing internals.
- **Acceptance criteria:** QA-14 with named dialogs, labelled fields, visible focus and no lost controls at specified viewports/zoom.
- **Tests:** Accessible-name assertions plus manual keyboard/screen-reader and measured contrast checks.
- **Dependencies/blockers:** Working isolated browser environment; no redesign required.
- **Rollout:** Small frontend PR; rollback independent of data/API.
- **Estimate:** S for name; M for full verification, unknown defects excluded.

### [P2-011] Bound mailbox synchronization and isolate failures

- **Problem:** OPS-001; serial batch tasks and long locks make slow/poison mailboxes affect others.
- **Goal:** Bounded per-mailbox progress with replay-safe cursor updates and observable failures.
- **Likely files:** `backend/mailroom/tasks.py`, `models.py`, `tests.py`, `backend/config/settings.py`, `compose.yaml`.
- **Implementation steps:** Add per-sender task orchestration with lease/overlap guard; move network I/O outside long transactions; process bounded batches; persist cursor only after processed/quarantined outcomes; retain metadata fetch failures for retry; add sync-age and queue-age alerts.
- **Security/data considerations:** No duplicate sends or unrelated inbox import; quarantine metadata without full sensitive body logging; respect 5 MB bound and UIDVALIDITY reset.
- **Acceptance criteria:** QA-15 shows slow sender cannot block others and a bad message does not permanently block or silently skip the inbox.
- **Tests:** Fake IMAP failures, process death/replay, PostgreSQL concurrent sync/send, lease expiry and >100-message batches.
- **Dependencies/blockers:** P1-001 queue semantics and monitoring from P1-005.
- **Rollout:** Stop old beat/worker before task signature switch; deploy compatible lease schema first; one beat only. Rollback retains cursor and quarantine records.
- **Estimate:** M/L.

## P3 — Planned enhancements, separate from release defects

### [P3-001] Add audited uncertain-message resolution

- **Problem:** Operators have no product workflow for held ambiguous submissions.
- **Goal:** Evidence-based resolution with clear duplicate-send risk and attributable actor.
- **Likely files:** `backend/mailroom/models.py`, `api.py`, `tasks.py`, `frontend/src/App.tsx`; new resolution endpoint candidate.
- **Implementation steps:** Interview operator; define provider evidence fields and resolution states; add admin-only idempotent action; expose queue detail; prohibit automatic retry.
- **Security/data considerations:** Require review and preserve original Message-ID/status history; never infer non-delivery from absent DSN.
- **Acceptance criteria:** Each resolution has evidence/actor/time; concurrent clicks yield one transition; tests prevent silent resend.
- **Tests:** API permissions/state transitions/idempotency and operator browser flow.
- **Dependencies/blockers:** P2-008 structured audit and actual provider-reconciliation process.
- **Rollout:** Feature flag disabled initially; disabling feature preserves held jobs and history.
- **Estimate:** M; provider evidence semantics unresolved.

### [P3-002] Persist navigation and filters in URLs

- **Problem:** In-memory pages reset on reload and cannot be shared/bookmarked.
- **Goal:** Restore page/filter selection without exposing private data in URLs.
- **Likely files:** `frontend/src/App.tsx`, `main.tsx`, `api.ts`, `frontend/vercel.json` if route fallback needed.
- **Implementation steps:** Validate repeated-navigation need; define page/record/filter URL schema; implement minimal URL state or router; handle missing/unauthorized records; test back/forward.
- **Security/data considerations:** No tokens, correspondence, recipient addresses or sensitive search text in shareable URLs.
- **Acceptance criteria:** Refresh/back/forward restores approved state; unauthorized IDs disclose nothing.
- **Tests:** Browser navigation, stale/deleted IDs and direct-link authentication recovery.
- **Dependencies/blockers:** P1-002 stable state lifecycle; supported navigation requirements.
- **Rollout:** Backward-compatible `/` default; remove URL behavior independently if needed.
- **Estimate:** S/M.

## Assignment and release tracking

Assign P1-001/004 to backend delivery, P1-002 to frontend state, P1-003 to identity/security, P1-005 to deployment/QA owners. These are suggested ownership domains, not assigned people. Link each PR to finding and QA case. The definition of done includes code review, exact command outcomes, deployment status separately reported, and no unresolved P1 finding without an explicit accountable release decision.
