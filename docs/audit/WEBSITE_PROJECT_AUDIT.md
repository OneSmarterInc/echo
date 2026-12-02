# Echo website project audit

Audit date: 2026-12-02 (Asia/Calcutta). Review-only: no application behavior changed, no deployment, provider calls, production migrations, or live scans.

Follow-up: ARCH-001 has since been remediated in the local code. The original
evidence below describes the audited revision, not the current queue selector.
See [queue fairness follow-up](../ARCH001_QUEUE_FAIRNESS.md) for changes and
current verification; this does not change other findings or certify deployment.

ARCH-002 follow-up: single-tab lifecycle fixes and token-aware cross-client
preconditions are now implemented locally; see [edit concurrency evidence](../ARCH002_EDIT_CONCURRENCY.md).
Legacy clients without preconditions remain unprotected; deployment is unverified.

## 1. Executive summary

**Release assessment: hold the next production release pending P1 fixes and deployment verification.** Echo is a functioning small-team outreach application, not just a UI prototype. Its Django/PostgreSQL/Celery architecture is appropriate. Preserve it and repair the specific defects below.

The existing 22 backend tests and 7 frontend tests pass locally; the TypeScript/Vite build passes. Six additional isolated backend probes and one JavaScript probe reproduce behavior missing from those suites. In particular, 100 earlier paused jobs can block an active job on the same mailbox; a delayed workspace refresh overwrites a newer unsaved edit; an authenticated account bypasses the login-specific throttle; and account deactivation during SMTP connection does not prevent submission. These are reproducible local findings, not evidence of exploitation or production incidents.

No P0 incident was established. Production availability, SMTP/IMAP behavior, PostgreSQL concurrency, browser accessibility, disaster recovery, and dependency vulnerability clearance across the entire stack are **Not verified**. Browser navigation to the isolated preview timed out; no visual pass is claimed.

Related documents: [Implementation plan](IMPLEMENTATION_PLAN.md), [QA plan](QA_TEST_PLAN.md), [Security review](SECURITY_REVIEW.md).

## 2. Product and repository overview

Echo lets administrators connect existing mailboxes and assign them to users. Users import recipients, create templates and timed campaigns, inspect sending evidence, receive matched campaign replies, and respond through the original mailbox. Recipients can unsubscribe without signing in. This is a single shared workspace with per-owner records, not a verified multi-tenant SaaS.

| Component | Verified implementation |
|---|---|
| Backend checkout | `4849ac7dec9340ffe9bdd491fca78d433122a52d`; initially clean |
| Nested frontend checkout | `frontend/`, independent ignored Git repository, `f0810b80631ccac328c78934cb51b9a923a19ee8`; initially clean |
| Frontend | React 19.3.1, strict TypeScript, Vite 8.4.0 and Vitest 5.1.2 observed in install/build; CSS, Geist fonts, Lucide, Papa Parse; no router or state library |
| Backend | Python 3.12 container, Django 5.2.19, DRF 3.18.3, Celery 5.7.0; pinned requirements installed successfully |
| Data | PostgreSQL 17 Compose image; Django ORM; one initial migration; SQLite only under `ECHO_TESTING=1` |
| Cache/queue | Redis 7 image: shared throttle cache and Celery broker; durable outbound business state in PostgreSQL |
| Mail | SMTP TLS 465 / STARTTLS 587, IMAP TLS 993; provider allowlist, public-address check, verified TLS; Fernet encrypted passwords |
| UI entry | `frontend/src/main.tsx` → `Production.tsx` → `App.tsx`; demo `seed()` exists for tests, production entry does not invoke it |
| APIs | `backend/config/urls.py` → `mailroom/api.py`; session cookies and CSRF; no JWT, OAuth, public registration, or password-reset endpoint |
| Deployment | Compose + Caddy/Gunicorn; frontend Nginx for local integration; Vercel build config only, AWS/Vercel wiring explicitly deferred |
| Tooling | Django tests, Vitest helpers, strict `tsc`; Prettier installed but no lint script; GitHub Actions in each checkout |
| Integrations absent | No payment, analytics SDK, object store, search service, AI/LLM, uploaded server files, or SMS implementation found |
| Documentation | Backend and frontend READMEs, `.env.example`, deployment scripts; no existing audit directory, ADR, PRODUCT.md, DESIGN.md, or extra local AGENTS.md found |

All source/configuration references below are relative to the backend workspace root. Frontend references require retaining the separate checkout at `frontend/`.

## 3. Verified architecture and data flow

```mermaid
flowchart LR
    Browser[React browser UI] --> Web[Nginx local frontend]
    Web --> API[Django REST API]
    Caddy[Caddy backend HTTPS proxy] --> API
    API --> DB[(PostgreSQL)]
    API --> Redis[(Redis)]
    Beat[Celery beat] --> Redis
    Redis --> Worker[Celery worker]
    Worker --> DB
    API --> Provider[SMTP and IMAP provider]
    Worker --> Provider
    Recipient[Email recipient] --> API
```

The Nginx path is the local Compose override; Caddy is the backend base configuration. They are not claimed to be a single deployed public frontend. Vercel/AWS are planned and therefore excluded from the verified diagram.

`mutate()` applies record patches inside a transaction, locks the caller and all staff user rows, and returns a complete snapshot. `launch()` snapshots audience/content into enrollments and first outbound jobs. Every ten seconds `dispatch()` iterates ready mailboxes; `send_one()` locks a mailbox and candidate jobs, reserves one, commits before SMTP, then saves the outcome and creates its next step. Every sixty seconds `sync_all()` scans mailboxes for reference-matched replies and delivery reports. Uncertain SMTP outcomes are held rather than retried automatically.

## 4. Application and repository map

### Roles and capabilities (code-verified)

| Capability | Anonymous | User | Admin |
|---|---|---|---|
| Session/login/health | Yes | Yes | Yes |
| Unsubscribe | Possession of enrollment token | Same | Same |
| Groups/templates/campaigns | No | Own | All |
| Sender metadata | No | Assigned | All |
| Create/edit/test sender | No | No | Yes |
| Accounts/roles/assignments | No | Own account metadata only | All; final-active-admin guard |
| Inbox/reply | No | Own campaign; reply also requires mailbox access | All; ready sender and no suppression |
| Suppression list/add | No | Entire shared list / arbitrary address | Entire shared list / arbitrary address |
| Draft | No | One per account | Own draft only |
| Audit display | No | Own actor and system entries | Own actor and system entries, not all staff activity |

UI role checks do not replace backend ownership checks. Whether all users should have global suppression visibility/write rights is a decision, not an invented tenant requirement.

### Pages and navigation

All views are in-memory `Page` state at `/`; browser back/deep links do not represent page selection. `App.tsx` implements Overview, Campaigns and campaign detail, Recipient Groups and contact detail, Sender Accounts, Templates, Inbox, Sending Queue, Suppression List, Access, and Settings. `Wizard.tsx` implements audience/senders → sequence → schedule. `Forms.tsx` handles group CSV/manual import, senders, accounts, and suppression. `TemplateStudio.tsx` handles HTML/CSS editing and export; `EmailPreview.tsx` isolates preview in an empty-sandbox iframe. `Charts.tsx` explicitly labels hourly values UTC.

### API contracts and consumers

| Method/path | Consumer and request | Response / boundary |
|---|---|---|
| GET `/api/session/` | Production bootstrap | Authenticated flag + CSRF token; public |
| POST `/api/login/` | Login form; email/password | Rotated CSRF token; explicit CSRF protection |
| POST `/api/logout/` | Sign out | `{ok:true}`; session required |
| GET `/api/state/` | Bootstrap, 15-second refresh | Complete scoped workspace snapshot |
| POST `/api/mutate/` | Debounced `changes()` patch | Snapshot; heterogeneous lists, no version/conflict precondition |
| POST `/api/senders/<uuid>/test/` | Saved sender connection action | Snapshot or generic connection error; admin only |
| POST `/api/conversations/<uuid>/reply/` | Reply form; client UUID/body | Snapshot; repeated outbound UUID avoids duplicate creation |
| GET/POST `/api/unsubscribe/<uuid>/` | Email link/provider | GET confirmation; POST shared suppression and queued cancellation |
| GET `/api/health/` | Startup checks | DB `SELECT 1`; does not test Redis, beat or mail freshness |

APIs are not path-versioned; snapshot has `version:1`. Invalid data normally returns DRF errors, but QA-001 identifies exceptions. Pagination exists in displayed UI tables only, not the snapshot API. Session-authenticated denials can be HTTP 403; clients must not assume only 401 means login is needed.

### Entities and relationships

`User` owns Groups, Templates and Campaigns and has assigned Senders (M2M). Group → Contacts has cascade deletion and unique `(group,email)`. Campaign → Enrollments records a fixed recipient and Sender, unique `(campaign,email)`, with a unique unsubscribe UUID. Enrollment → Outbound has unique `(enrollment,step)` and unique Message-ID; negative step indices are manual replies. Enrollment → Incoming has unique `(enrollment,message_id)`. Suppression is global by unique email. Draft is one-to-one with User. Audit retains action text and nullable actor. Most historical FKs use PROTECT, preserving evidence but preventing ordinary deletion without a retention design.

Indexes exist for contact email, campaign status, outbound due time/status, FKs and unique constraints. There is no measured query-plan justification for new compound indexes yet; measure sender/due/status and attempted-at queries first. Status strings and config JSON have no DB enum/check validation. One initial migration is present; production migration compatibility is untested.

### Critical journeys

| Journey | Evidence and assessment |
|---|---|
| Sign in/out | CSRF login test passes; production cookie/proxy journey Not verified; SEC-001 |
| Connect mailbox | Admin-only code; encrypted secret never serialized; real provider test Not verified |
| Import group | Browser CSV ≤5 MB; normalize/deduplicate; backend upsert ≤50,000 contacts per group; synchronous transaction; no group deletion API |
| Template → campaign | Content copied into steps; server HTML sanitizer/inliner; preview/export boundary differs (SEC-004) |
| Launch/follow-up | Transactional launch, suppressions, ownership and ready senders; mock acceptance schedules follow-up; ARCH-001 |
| Pause/resume/archive | Status transitions in API/UI; no recall after SMTP submission; archived/paused queued jobs can block later jobs |
| Match reply/respond | References + recipient address + mailbox; unmatched/automatic messages excluded; idempotent reply UUID test passes |
| Unsubscribe/bounce | GET safe, POST suppresses; matched DSN can update delivery; forwarding/authenticity of DSNs not proven |
| Account deactivation | Pre-reservation block passes existing test; connection-window revocation fails SEC-003 probe |
| Save and recovery | Debounce merges edits made during a mutation, but refresh race loses them; failure resets baseline and discards input |
| Export | CSV fields neutralize leading formula characters; workspace JSON filters password/credential keys; suppression visibility remains global |

## 5. Findings register

Confirmed means observed in the audited source or controlled local reproduction; it does not mean observed in production. Findings remain Open unless a follow-up status is explicitly recorded. Severity and priority are separate: priority considers release dependency and practical impact.

| ID | Severity | Confidence | Priority | Area | Status |
|---|---|---|---|---|---|
| ARCH-001 | High | Confirmed | P1 | Queue starvation | Remediated locally; deployment unverified |
| ARCH-002 | High | Confirmed | P1 | Frontend save concurrency | Remediated locally for token-aware clients; deployment unverified |
| SEC-001 | High | Confirmed | P1 | Login throttle | Open |
| SEC-002 | Medium | Confirmed behavior; policy unresolved | P2 | Global suppression | Open |
| SEC-003 | Medium | Confirmed | P1 | Permission revocation during send | Open |
| SEC-004 | Medium | Confirmed source path | P2 | Unsanitized HTML export | Open |
| SEC-005 | Medium | Confirmed configuration | P2 | Bearer token logging | Open |
| QA-001 | Medium | Confirmed | P2 | Request validation | Fixed locally; rollout inventory pending |
| QA-002 | Medium | Confirmed | P2 | Regression/CI coverage | Gates implemented; hosted CI/integration pending |
| PERF-001 | Medium | Confirmed design; scale impact unmeasured | P2 | Snapshot/import limits | Open |
| PROD-001 | Medium | Confirmed | P2 | Audience estimate mismatch | Open |
| PROD-002 | Medium | Confirmed absence; requirements unresolved | P2 | Retention/recovery | Open |
| UX-001 | Medium | Confirmed source path | P2 | Hidden user drafts | Open |
| UX-002 | Low | Confirmed markup | P2 | Dialog accessible names | Open |
| OPS-001 | Medium | Likely runtime impact | P2 | IMAP locking/task bounds | Open |
| OPS-002 | High | Needs verification | P1 | Deployment acceptance gates | Open |

### [ARCH-001] Earlier ineligible jobs can indefinitely starve eligible sends

- **Severity:** High
- **Priority:** P1
- **Confidence:** Confirmed
- **Status:** Remediated locally; deployment unverified. Historical evidence below retained; see the queue fairness follow-up linked above.
- **Affected area:** `backend/mailroom/tasks.py:31`, `send_one()` candidate query at line 43.
- **Evidence:** The first 100 due queued jobs are selected before checking campaign state and allowed time. Paused/archived/out-of-window jobs are skipped without moving the cursor. `test_probe_starvation` places 100 earlier paused jobs before one active job; SMTP is never invoked and the active job remains queued.
- **Impact:** Another campaign or a manual reply sharing the mailbox can stop indefinitely. This blocks core delivery without a useful failure indication.
- **Conditions:** At least 100 earlier due ineligible jobs on one ready mailbox. No malicious user is needed.
- **Recommendation:** Filter static eligibility in the query, then use bounded keyset scanning/fair scheduling for per-campaign time windows. Cancel archived outreach explicitly where intended. Preserve mailbox reservation, caps and manual-reply semantics.
- **Verification:** QA-01; PostgreSQL concurrent-worker test plus paused, archived and out-of-window prefixes of 100/101 jobs.
- **Dependencies:** Explicit archive/cancellation policy; no database rewrite needed.

### [ARCH-002] Refresh responses overwrite edits made while the request is pending

- **Severity:** High
- **Priority:** P1
- **Confidence:** Confirmed
- **Status:** Remediated locally for token-aware clients; deployment unverified. Original audit evidence retained; see the edit concurrency follow-up above.
- **Affected area:** `frontend/src/Production.tsx:24`, `refresh()`, `operation()`, `flush()`; `frontend/src/api.ts`.
- **Evidence:** `refresh()` checks dirty state only before awaiting GET, then unconditionally calls `accept()`. `evidence/frontend-race.mjs` executes the source refresh body and proves an intervening edit is overwritten. `operation()` also accepts a complete snapshot; failed flush resets to baseline. There is no server record revision check.
- **Impact:** Silent loss of text or draft changes; concurrent clients can overwrite newer data. The confirmed probe is the refresh race; multi-client impact is source-derived and needs integration tests.
- **Conditions:** User edits during a slow refresh or operation. Automatic refresh occurs every 15 seconds.
- **Recommendation:** Track request/edit generations; reconcile responses against current pending changes and reject stale responses. Retain failed input with retry/discard UI. Add per-record revision preconditions for competing clients while keeping the existing API compatible during transition.
- **Verification:** QA-02 with controlled GET/POST response ordering, network loss, two tabs and logout.
- **Dependencies:** Stable mutation result contract; revisions require an additive migration.

### [SEC-001] Authenticated sessions bypass login throttling

- **Severity:** High
- **Priority:** P1
- **Confidence:** Confirmed
- **Status:** Open
- **Affected area:** `backend/mailroom/api.py:131`, `LoginThrottle`, `Login`; `backend/config/settings.py`.
- **Evidence:** Login overrides the default throttles with `AnonRateThrottle`. `test_probe_authenticated_login_not_throttled` permits 15 attempts by an authenticated user despite the 10/min configuration. The installed DRF class returns early for authenticated users.
- **Impact:** A compromised or ordinary user account can attempt other account passwords, including administrators, without the advertised application login limit. No account takeover was demonstrated.
- **Conditions:** Valid session and CSRF token; password guessing success is not assumed.
- **Recommendation:** Apply login throttling regardless of existing authentication, with normalized target-account and trusted client-IP keys, shared cache, bounded backoff and alerting. Validate proxy header trust; avoid permanent account lockouts attackers can trigger.
- **Verification:** QA-03, authenticated and anonymous 11th attempts, alternate target accounts and spoofed forwarded headers through the intended proxy.
- **Dependencies:** Final proxy topology for IP policy. DRF itself documents that built-in throttles use non-atomic cache operations and are not a complete brute-force defense: [DRF throttling](https://www.django-rest-framework.org/api-guide/throttling/).

### [SEC-002] Every user can read and write workspace-wide suppression

- **Severity:** Medium
- **Priority:** P2
- **Confidence:** Confirmed behavior; authorization policy requires decision
- **Status:** Open
- **Affected area:** `backend/mailroom/api.py:119`, suppression branch in `mutate()`; `Suppression` model.
- **Evidence:** Snapshot serializes all suppression emails/reasons without ownership filtering; mutation accepts an arbitrary valid address from any authenticated user. The isolated probe confirms both with an unassigned non-admin user.
- **Impact:** Users learn contact addresses/reasons outside their own campaigns and can block colleagues' outreach. This is not a demonstrated cross-tenant breach: no tenant model exists and shared suppression is documented.
- **Conditions:** Authenticated workspace user.
- **Recommendation:** Decide whether trusted shared-workspace behavior is intentional. Preserve global delivery suppression while limiting list disclosure and permitting manual suppression only for authorized contacts or an explicit permission. Keep recipient token unsubscribe available independently.
- **Verification:** QA-04; owner/admin/recipient token cases and no unrelated email enumeration.
- **Dependencies:** Product permission decision and migration/backward-compatibility review.

### [SEC-003] Owner revocation is not rechecked after SMTP connection

- **Severity:** Medium
- **Priority:** P1
- **Confidence:** Confirmed
- **Status:** Open
- **Affected area:** `backend/mailroom/tasks.py`, `send_one()` checks before reservation and after `smtp(sender)`.
- **Evidence:** After connection the worker refreshes campaign, sender and enrollment, but not owner activity or sender membership. The probe deactivates the owner inside a mocked connection; `send_message()` is called and the job becomes accepted.
- **Impact:** A job can be submitted after an administrator has revoked the account. This matters when disabling a compromised sender user.
- **Conditions:** Revocation during connection/login before submission. Already submitted mail is inherently irreversible.
- **Recommendation:** Re-read owner activity, current role and assignment immediately before submission; define a reservation/authorization version boundary for stronger guarantees. Log cancellation reason. Document the unavoidable final race once submission has begun.
- **Verification:** QA-05; revoke activity, role or mailbox assignment during controlled connect and assert no send; preserve admin-authorized behavior.
- **Dependencies:** Agreed revocation semantics; never hold a broad user lock throughout network I/O just to hide the race.

### [SEC-004] HTML export bypasses preview/send sanitization

- **Severity:** Medium
- **Priority:** P2
- **Confidence:** Confirmed source path; browser execution not exercised
- **Status:** Open
- **Affected area:** `frontend/src/TemplateStudio.tsx:208`, Export HTML; `EmailPreview.tsx`; `backend/mailroom/transport.py:render_html`.
- **Evidence:** Export interpolates raw stored HTML/CSS into a downloadable HTML document. Preview strips active elements and uses sandbox/CSP; sending uses Bleach. Neither protection is applied to export.
- **Impact:** An exported template may execute active content when opened as a standalone document. This is a downloaded-content boundary, not a confirmed same-origin application XSS. Admins can see another user's templates.
- **Conditions:** A user opens an export containing hostile HTML from an untrusted author.
- **Recommendation:** Export sanitized, inert HTML with restrictive CSP, or offer source as plain text with an explicit source-code contract. Reuse a server render endpoint for parity rather than three drifting sanitizers.
- **Verification:** QA-06; script/event/style-breakout samples stay inert, legitimate email styles survive, and export makes no unexpected remote requests.
- **Dependencies:** Decide safe rendered export versus developer source export.

### [SEC-005] Default access logs retain unsubscribe bearer tokens

- **Severity:** Medium
- **Priority:** P2
- **Confidence:** Confirmed configuration; live log contents uninspected
- **Status:** Open
- **Affected area:** `backend/Dockerfile` Gunicorn `--access-logfile -`; `backend/config/urls.py` unsubscribe token path.
- **Evidence:** The default Gunicorn access format includes the request path; unsubscribe authorization is a durable UUID embedded in that path. No masking configuration is present.
- **Impact:** Readers of application/request logs can obtain tokens that suppress recipients globally. Tokens do not grant mailbox or workspace access.
- **Conditions:** An unsubscribe URL is requested and access logs are retained/read by another party.
- **Recommendation:** Mask unsubscribe path tokens at every request-log layer; retain route/status/request-ID instead. Restrict log access and define retention. Do not remove unsubscribe functionality or log full bodies for diagnosis.
- **Verification:** QA-07 uses synthetic tokens and checks application/proxy/access/trace outputs for their absence.
- **Dependencies:** Confirm actual AWS/Vercel/proxy log pipeline.

### [QA-001] Nested request types can produce uncaught server errors

- **Severity:** Medium
- **Priority:** P2
- **Confidence:** Confirmed
- **Status:** Fixed locally; nested serializer regressions pass. See [validation evidence](../QA001_QA002_VALIDATION_AND_GATES.md).
- **Affected area:** `backend/mailroom/services.py:12`, `validate_config()`; `api.py:mutate()`.
- **Evidence:** An integer sequence subject reaches `.strip()` and raises AttributeError outside the caught exceptions. The isolated probe reproduces it through `/api/mutate/`. Template content and draft JSON also lack deep schema validation.
- **Impact:** Authenticated malformed requests return server errors rather than actionable 400s; malformed persisted template/draft data may break rendering. The latter is a risk, not a browser reproduction.
- **Conditions:** Invalid nested input; top-level row shape validation alone does not prevent it.
- **Recommendation:** Introduce explicit DRF serializers for patch variants and sequence/design objects, limits and enums; validate before opening long transactions. Return stable field paths; do not simply catch every exception.
- **Verification:** QA-08 fuzzes wrong JSON types and boundaries and asserts 400/no partial writes/no internal exception detail.
- **Dependencies:** Version/compatibility inventory of existing clients.

### [QA-002] Existing CI misses observed regression classes

- **Severity:** Medium
- **Priority:** P2
- **Confidence:** Confirmed
- **Status:** Local gates and focused browser suite implemented; hosted CI and full integration journey pending. See [gate evidence](../QA001_QA002_VALIDATION_AND_GATES.md).
- **Affected area:** Both `.github/workflows/ci.yml` files; `backend/mailroom/tests.py`, `frontend/src/model.test.ts`, `frontend/package.json`.
- **Evidence:** 22 backend TestCase methods use controlled mocks, with no threaded TransactionTestCase worker contention tests. Seven frontend tests cover model helpers, not Production persistence or component journeys. No committed browser suite, lint command or dependency audit gate is present. Prettier reports `frontend/vite.config.ts`.
- **Impact:** Green CI does not establish sending concurrency, recovery or UI integrity; the new probes demonstrate missed defects.
- **Conditions:** Any release relying on the current gates.
- **Recommendation:** Convert the defect probes to desired-behavior regression tests, add PostgreSQL transaction tests and focused browser flows; enforce formatting/type/lint and dependency triage in both repositories. Keep test metadata and synthetic credentials separate from deployment secrets.
- **Verification:** QA-09; demonstrate that each new regression fails before its fix and passes after it. Do not report coverage until measured.
- **Dependencies:** P1 implementations; isolated integration environment.

### [PERF-001] Full snapshots and synchronous writes grow with historical data

- **Severity:** Medium
- **Priority:** P2
- **Confidence:** Confirmed design; latency and capacity unmeasured
- **Status:** Open
- **Affected area:** `backend/mailroom/api.py:56`, `snapshot()` and contact import; `services.py:launch`; `frontend/src/Production.tsx`.
- **Evidence:** Snapshot prefetches every owned campaign/enrollment/outbound/incoming and all contacts; only after materialization is the queue sliced to 500. It is returned after every mutation and polled every 15 seconds. Up to 50,000 contacts per group use individual upserts inside a transaction that also locks all staff users. Launch performs per-recipient writes and HTML rendering synchronously.
- **Impact:** Payload, CPU, memory and transaction contention grow with workspace history; one large import can delay unrelated mutations. Prefetches reduce common N+1 behavior but do not bound total work.
- **Conditions:** Growing contacts/history, multiple users or slow imports. No load test was run.
- **Recommendation:** Add paginated list/detail/queue endpoints and aggregate dashboard queries; keep legacy snapshot during client migration. Batch bounded imports and move large launch preparation to durable jobs only after measuring. Reduce account lock scope without weakening final-admin protection.
- **Verification:** QA-10; measure query counts, payload bytes, memory and p95 latency on synthetic 1k/10k/50k contacts before setting capacity limits.
- **Dependencies:** Typed API schemas and client migration; index changes require EXPLAIN evidence.

### [PROD-001] Audience preview lacks the history used by server exclusion

- **Severity:** Medium
- **Priority:** P2
- **Confidence:** Confirmed
- **Status:** Open
- **Affected area:** `frontend/src/model.ts:eligibleAudience`, `Wizard.tsx`, `backend/mailroom/api.py:snapshot`, `services.py:launch`.
- **Evidence:** Frontend recent-contact exclusion requires `contact.lastContact`; real snapshot contacts never include it. Backend excludes any address sent within 30 days across the workspace. The probe confirms missing history after an accepted send.
- **Impact:** Review screen overstates eligible audience and duration; a launch can fail with no eligible recipients despite a positive preview. Server suppression/exclusion still protects sending.
- **Conditions:** Previously contacted recipients with excludeRecent enabled.
- **Recommendation:** Add an authoritative preview endpoint using launch eligibility logic and return count/exclusion reasons without disclosing unrelated workspace history. Revalidate on launch. Clarify timezone interpretation of datetime-local input and estimates.
- **Verification:** QA-11 with 0/29/30/31-day records, overlaps, suppressions, selected group ordering, browser/selected timezone mismatch and DST boundaries.
- **Dependencies:** Shared eligibility service and intended workspace-wide recent-contact policy.

### [PROD-002] Retention and account recovery are not implemented policies

- **Severity:** Medium
- **Priority:** P2
- **Confidence:** Confirmed repository absence; required policy unresolved
- **Status:** Open
- **Affected area:** `backend/mailroom/models.py`, `api.py`, both READMEs.
- **Evidence:** Historical FKs are protected, there is no retention/export-by-subject/delete workflow, and account recovery is administrator password editing/interactive bootstrap only. Audit is broad action text, not per-target before/after history. No scheduled session cleanup appears in Compose/beat.
- **Impact:** Long-lived personal correspondence/contact data and growing session/history tables; recovery and evidence requests rely on manual administrators. No specific legal obligation is assumed.
- **Conditions:** Ongoing production operation or lost administrator access.
- **Recommendation:** Agree retention, recovery verification, access to exports, log retention and deletion/anonymization rules. Preserve suppression needed to honor opt-outs. Add structured audit targets/outcomes for account changes, mailbox tests and manual resolutions.
- **Verification:** QA-12; approved retention dry run and restore, verified recovery, protected-history behavior and secret-free audit entries.
- **Dependencies:** Product/data-owner decisions and recovery objectives before destructive implementation.

### [UX-001] Non-admin campaign filters hide valid drafts

- **Severity:** Medium
- **Priority:** P2
- **Confidence:** Confirmed source path
- **Status:** Open
- **Affected area:** `frontend/src/App.tsx:185`.
- **Evidence:** Non-admin `scopedCampaigns` requires at least one sender and access to every selected sender. The API legitimately returns an owned Draft with no sender. After later assignment revocation, historical owned campaigns may also disappear from UI while remaining in API state.
- **Impact:** Users cannot discover or resume some saved work and lose visibility into stopped campaigns.
- **Conditions:** Regular user owns an incomplete draft or loses mailbox assignment.
- **Recommendation:** Render server-authorized owned records, including incomplete drafts; gate actions separately and show a permission warning when sending is unavailable.
- **Verification:** QA-13 with empty senderIds, partially revoked assignments and a separate unrelated user's records.
- **Dependencies:** Confirm policy for historical correspondence after mailbox revocation.

### [UX-002] Shared dialog lacks a programmatic name

- **Severity:** Low
- **Priority:** P2
- **Confidence:** Confirmed markup; assistive-technology behavior Not verified
- **Status:** Open
- **Affected area:** `frontend/src/ui.tsx:123`, `Drawer`.
- **Evidence:** Native `<dialog>` uses `showModal()` and a visible h2 but no `aria-labelledby` or `aria-label` association.
- **Impact:** Screen-reader users may enter the shared sender/account/preview dialog without its intended accessible name.
- **Conditions:** Assistive technology using dialog names.
- **Recommendation:** Generate a stable heading ID and connect `aria-labelledby`; connect description when present. Retain native modality and test focus restoration, Escape and errors.
- **Verification:** QA-14; computed accessible name plus keyboard/screen-reader walkthrough.
- **Dependencies:** None; this is not a claim that the full interface fails or passes WCAG 2.2 AA.

### [OPS-001] Whole-workspace mail tasks and long IMAP locks threaten fairness

- **Severity:** Medium
- **Priority:** P2
- **Confidence:** Likely runtime impact; source-confirmed structure
- **Status:** Open
- **Affected area:** `backend/mailroom/tasks.py:dispatch`, `sync_all`, `sync_sender`; `backend/config/settings.py` task time limit.
- **Evidence:** Dispatch and sync iterate all senders serially. A single task has a 120-second hard limit; IMAP holds a Sender row lock over network operations and up to 100 message fetches. A parse failure exits the loop without saving cursor progress, so the same problematic message can repeatedly block later messages. Size metadata failure advances the cursor, potentially skipping a message permanently.
- **Impact:** Slow providers or poison messages can delay replies/follow-ups or starve later mailboxes; lock contention can delay sender administration. No real-provider timing was measured.
- **Conditions:** Slow/large inboxes, malformed messages or repeated network failures.
- **Recommendation:** Dispatch bounded per-sender tasks with explicit lease/overlap protection; perform network I/O outside long DB locks and commit cursor updates safely. Quarantine individual parse failures and retry metadata failures without silent skipping. Alert on sync age, task runtime, queue age and uncertain jobs.
- **Verification:** QA-15; fake IMAP timeouts, failed size fetch, malformed body, UIDVALIDITY reset, >100 messages, task interruption and concurrent sync.
- **Dependencies:** PostgreSQL lock tests and explicit replay/cursor semantics. Celery warns periodic jobs may overlap: [periodic task documentation](https://docs.celeryq.dev/en/stable/userguide/periodic-tasks.html).

### [OPS-002] Production release gates have no current execution evidence

- **Severity:** High
- **Priority:** P1
- **Confidence:** Needs verification
- **Status:** Open
- **Affected area:** `frontend/vercel.json`, `compose.yaml`, deployment READMEs, `deploy/Caddyfile`.
- **Evidence:** Frontend config has build settings without an API rewrite; README intentionally defers AWS/Vercel domains and live cookie checks. Compose has DB/Redis health checks but no application/worker freshness health checks. Backup instructions exist, but no restore drill, configured alerting, RPO/RTO or live delivery result was supplied.
- **Impact:** The shipped configuration is insufficient to certify the planned split-host production authentication, unsubscribe reachability or operational recovery. This is not a claim that a live service is down.
- **Conditions:** Attempting production release without completing documented deployment prerequisites.
- **Recommendation:** Finalize public/proxy domains and trusted origins; configure same-origin rewrite and non-caching API path; validate cookie/CSRF/logout/unsubscribe across actual domains. Prove backup/key restore and rollback; add worker/beat/IMAP freshness alerts before real campaigns.
- **Verification:** QA-16 staging gate, then separately authorized internal-recipient delivery acceptance.
- **Dependencies:** Deployment owner, domains, environment separation, credentials, authorized staging/live checks.

## 6. Architecture decisions and trade-offs

1. **Keep the modular monolith and separate worker.** The code already has models, API, service and transport seams. Move validation into serializers and split command handlers by domain incrementally; keep `/api/mutate/` as an adapter while clients migrate. A rewrite/microservices adds deployment and transaction complexity without an evidenced need. Rollback is ordinary code rollback while legacy contracts remain.
2. **Keep PostgreSQL as the sending source of truth.** Repair eligibility/fairness and add per-sender bounded tasks rather than replacing the durable queue with broker-only delivery. Additive indexes/leases may help after query measurement; migrate/backfill before enabling new readers. More task messages cost broker overhead but isolate slow mailboxes and make retry ownership clearer.
3. **Introduce revisions and targeted reads.** Generation guards fix local races quickly; per-record revision checks then prevent competing-client loss. Paginated endpoints reduce snapshot cost but add cache invalidation and migration work. Preserve legacy snapshot until the frontend release is confirmed; do not adopt a state framework solely for fashion.
4. **Make security boundaries explicit.** Global suppression enforcement can remain global while read access is minimized. Client schema validation improves UX but server serializers remain authoritative. Per-account throttles improve abuse resistance but require careful recovery from false positives; edge controls complement application limits.
5. **Define retention before adding destructive endpoints.** PROTECT is currently safer than accidental deletion. A policy-led anonymization/archive job needs dry-run reports, bounded batches and restore evidence; adding arbitrary delete buttons would create unnecessary data-loss risk.

## 7. UX, accessibility and performance assessment

Code shows a coherent outreach workflow: empty-state actions, labelled fields, native dialogs, search/refresh controls, table paging, status messages, UTC chart labels, desktop/mobile CSS breakpoints and reduced-motion handling. Preview is isolated; no aesthetic replacement is recommended. There is no verified theme-switching requirement.

The Impeccable context launcher could not create its engine cache; its audit reference was read directly. Automated detector and browser/assistive checks did not complete. Accordingly accessibility, responsiveness, theming and visual integrity scores are **Not verified**, with no fabricated total out of 20. Implementation-integrity verdict is **not a release pass** because the confirmed state and audience inconsistencies impede actual task completion. A screenshot already under `outputs/` was not used as current runtime evidence.

Production bundle measurement: JS 326.71 kB (99.32 kB gzip), CSS 73.19 kB (33.89 kB gzip). This is a single main JS bundle; fonts include multiple weights/subsets. No Core Web Vitals, viewport rendering, contrast ratio, memory benchmark, query plan or production latency was measured. Optimize API payload/transaction work before speculative frontend memoization. Consider route-level lazy loading of TemplateStudio only if runtime measurements justify it.

## 8. Requirements gaps, unknowns and decisions

- Confirm shared workspace trust, suppression visibility and mailbox-revocation history access; these are not multi-tenant guarantees.
- Define cap accounting: implementation counts outbound rows with attempted_at, not every retry attempt; decide whether provider quotas count accepted mail, attempts or recipients. UTC reset is documented.
- Decide whether reply authenticity/DSN evidence requires trusted provider headers; Message-ID/address matching correlates messages but does not authenticate an external sender. DNS is checked before a second transport resolution; provider-host trust and egress policy remain relevant. Neither was exploited here.
- Define no-recipient launch behavior, authoritative audience review, selected timezone versus browser timezone, archive semantics, and manual uncertain-message resolution authorization.
- Determine supported browsers, required mobile workflows, accessibility acceptance and realistic contact/mailbox volumes.
- Confirm consent/retention/recovery obligations with the data owner; no legal compliance certification is made.
- Public CSP, request limits, trusted forwarded headers, TLS, least-privilege AWS/network permissions, container patch posture and registry provenance need deployed configuration verification. Native Docker was not available on PATH; the WSL-managed existing stack was not started, stopped or mutated.
- No Git history secret audit or read of `.env`/`work/local-admin.json` values was performed. Current tracked filenames exclude those local files. This is not a secret-clearance claim.
- No unsupported-package/CVE-free claim: npm installation reported zero advisories for its dependency set; pip dependency consistency passed, but no Python/container vulnerability database scan ran. Django 5.2 is an LTS series per [official release announcement](https://www.djangoproject.com/weblog/2025/apr/02/django-52-released/); exact installed versions came from local resolution, not search snippets.

## 9. Product roadmap (separate from defects)

| Category | User problem / capability | Value and success metric | Scope/dependencies | Size/risk | Type |
|---|---|---|---|---|---|
| Must-have | Safe sending and durable edits | No starvation or lost-edit regression in acceptance suite | P1 queue/state/auth work | M; scheduling regression | Correction |
| Must-have | Accurate recipient review | Preview count matches launch on unchanged data | Shared eligibility service | M; privacy of global history | Correction |
| Should-have | Operators cannot safely resolve uncertain mail in UI | Audited provider-evidence resolution without automatic duplicate sends | Queue detail, role permission, runbook and reconciliation state | M; duplicate mail if poorly designed | New capability |
| Should-have | Saved editor work can be lost on navigation/failure | Recoverable pending input, zero lost-draft acceptance cases | ARCH-002; navigation confirmation in TemplateStudio and forms | M; stale draft merge | Correction/enhancement |
| Should-have | Administrators cannot explain who changed what | Targeted account/mailbox audit events and searchable view | PROD-002; retention policy | M; sensitive logs | New capability |
| Could-have | Repeated searches need navigation continuity | Shareable authorized page/filter URLs; measure repeat-task completion time | Router or minimal URL state, server auth unchanged | S/M; stale deep links | New capability |
| Do not build yet | No measured need for distributed services | Avoid extra operating cost | Retain Django/Postgres/Celery | XL avoided | Architecture restraint |
| Do not build yet | No demonstrated AI content/reply requirement | Avoid sending correspondence to a model or adding unverifiable automation | Would require consent, privacy policy, evaluation, cost/latency caps and human approval | L/XL; privacy and hallucination | Speculative feature |

## 10. Release acceptance

P1 fixes must pass desired-behavior regression tests and PostgreSQL integration tests before release. Complete the deployment gates in QA-16 before enabling real mail. P2 permission/retention decisions need an accountable owner and explicit acceptance; unresolved privacy policy cannot silently become an authorization rule. Ship frontend/backend in a compatible order. No push, PR or production rollout was performed by this audit.

## 11. Commands, results and evidence appendix

Commands ran from the repository root unless marked frontend. No `.env` was sourced. Python test configuration uses generated ephemeral keys, `ECHO_TESTING=1`, in-memory test DB and local-memory cache. Production settings check used synthetic HTTPS domain/keys and `ECHO_TESTING=0`, without DB migration or network use.

| Check / command | Actual result |
|---|---|
| `git status --short`; `git -C frontend status --short`; `git rev-parse HEAD` in each checkout | Initially clean; revisions above |
| `rg --files`, targeted `Get-Content`, `git ls-files` in both checkouts | Source/config map above; no extra local AGENTS/PRODUCT/DESIGN files found |
| Default `python -c` import Django | Failed: default Python 3.14.7 had no Django; bundled Python 3.12.14 also initially lacked it |
| Bundled Python `-m venv .venv`; `.venv/Scripts/python.exe -m pip install -r backend/requirements.txt` | First registry request failed sandbox DNS; approved retry installed pins successfully |
| Frontend `npm ci --ignore-scripts` | First attempt ENOTFOUND; approved retry installed successfully, 52 audited packages, zero npm advisories reported |
| `.venv/Scripts/python.exe backend/manage.py test mailroom --verbosity 2` | **22 passed**, 14.603 s; [saved output](evidence/backend-tests.txt) |
| `.venv/Scripts/python.exe backend/manage.py makemigrations --check --dry-run` | No changes detected; SQLite configuration, not production migration validation |
| `.venv/Scripts/python.exe docs/audit/evidence/audit_probes.py` | **6 defect reproductions passed**, 3.951 s; [output](evidence/audit-probes.txt), [source](evidence/audit_probes.py). Initial harness lacked testserver host and failed 3 cases; corrected harness rerun is the recorded final output |
| `node docs/audit/evidence/frontend-race.mjs` | Confirmed delayed refresh overwrites intervening edit; [source](evidence/frontend-race.mjs). Source-function harness, not a browser test |
| `.venv/Scripts/python.exe -m pip check` | No broken requirements |
| `.venv/Scripts/python.exe backend/manage.py check --deploy --fail-level WARNING` | No issues with synthetic production settings; does not certify live proxy/TLS configuration |
| `.venv/Scripts/python.exe -m compileall -q backend` | Passed |
| Frontend `npm test` | **7 tests passed**, one file, 335 ms |
| Frontend `npm run build` | Strict tsc + Vite passed; 1,580 transformed modules; bundle sizes above |
| Frontend `npm exec -- prettier --check src vite.config.ts` | Failed formatting check for `vite.config.ts`; source was not reformatted |
| Targeted TODO/FIXME/HACK/unsafe-pattern search | No matches in searched backend/frontend source; not a vulnerability clearance |
| Impeccable `context --target frontend/src/App.tsx` | Engine unavailable/cache directory permission; direct code/reference review continued |
| Frontend `npm run preview -- --port 5188`; browser open | Server reported localhost ready; browser returned `net::ERR_CONNECTION_TIMED_OUT`; visual checks Not verified |
| Docker/native build, PostgreSQL concurrency, full-browser flows, live provider delivery, cloud security and restore drills | Not executed; see QA plan |
| `.venv/Scripts/python.exe docs/audit/evidence/validate_deliverables.py` | Passed: four documents, 16 unique findings, 18 tasks, 16 QA cases, local links/anchors/source paths and finding-to-task mappings. Mermaid basic structure checked; diagram not visually rendered |

Minor discovery corrections: no `backend/pyproject.toml` exists (requirements.txt is authoritative); PowerShell literal `backend/mailroom/*.py` search failed and was rerun with `-g '*.py'`. The audit scripts assert existing defects deliberately; do not adopt their current assertions as release success criteria after fixes.

The audit-only preview process was stopped after the browser connectivity failure. Application source and the separate frontend Git checkout remain unchanged. New deliverables and evidence are under `docs/audit/`; installed local dependencies/build outputs are ignored artifacts. No commit, push or deployment was made.
