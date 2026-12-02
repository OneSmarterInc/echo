# Echo security review

2026-12-02. Defensive source/configuration review plus controlled local tests. No live scanning, exploit deployment, real email, production access or production data mutation. This is not a penetration-test certificate or legal compliance assessment.

**Local follow-up:** The original evidence below is historical. SEC-001 through SEC-005 now have local fixes; 82 backend tests pass, including eight new security-boundary methods. See the [current verification and remaining gates](../SECURITY_REVIEW_FOLLOWUP_2026-12-02.md). Production/policy acceptance remains separate.

## Threat model and assets

Echo is a shared small-team workspace with owner-scoped campaigns, groups and templates, administrator-controlled mailboxes and global suppression. Assets include SMTP/IMAP passwords and encryption key, authenticated sessions, contact lists and correspondence, sender reputation/quotas, unsubscribe capabilities, administrator authority, database history and recovery backups.

Attackers considered: unauthenticated internet caller; low-privilege or compromised user; malicious template author whose template an admin reviews; hostile external email sender; log reader; compromised dependency or infrastructure identity. A trusted administrator/provider-host allowlist is assumed by current design; that trust is not proof of public egress safety. Multi-tenant isolation is not an implemented product claim.

### Trust boundaries and entry points

| Boundary | Entry / protection / limitation |
|---|---|
| Browser → proxy → API | `/api/session/`, login, logout, state and mutate; session/CSRF, ownership checks; production proxy/cookie chain pending |
| User → another owner's records | `owned()` and explicit campaign/group/template/enrollment checks; global suppression exception documented below |
| Admin → mailbox provider | Saved encrypted password, admin-only connection test, fixed TLS ports, allowlisted public-resolving hosts, verified certificates; resolver check and actual connect are separate |
| Worker → SMTP | DB mailbox reservation before network; outcomes accepted/failed/uncertain; revocation race SEC-003 |
| Provider inbox → application | MIME parsing, ≤5 MB fetch limit, reference/address/mailbox correlation; correlation does not authenticate sender or DSN provenance |
| Email recipient → unsubscribe API | Unpredictable UUID capability; GET confirmation, POST global suppression; no session CSRF requirement for token operation |
| HTML/CSS → browser/email/export | Sandboxed preview and server Bleach/inliner; raw export is a different boundary (SEC-004) |
| Host/cloud/logs/backups | Environment secrets, non-root backend container, no public DB/Redis Compose ports; deployed IAM/firewall, encryption at rest and log policy Not verified |
| Supply chain → build | Pinned Python dependencies and npm lockfile; moving image tags/latest devDependency ranges and no vulnerability gate require maintenance |

At the audit baseline there were nine route patterns; the current `backend/config/urls.py` also includes paginated read/export, audience preview and operations endpoints, with additional authorization tests; sensitive write commands are multiplexed in `/api/mutate/`. Browser CSV parsing converts files to JSON contacts; there is no server file-storage/upload endpoint. Unrelated attachments are not imported from IMAP.

## Confirmed protections worth preserving

- Django password hashing/authentication and configured password validators; minimum 12 characters; no production demo login path found. Interactive admin command does not print passwords.
- Default DRF IsAuthenticated, explicit admin gates, owner scoping, final-active-admin safeguard and encrypted credentials omitted from snapshot. Account passwords never serialized by the API.
- Session cookies HttpOnly/Lax and secure outside debug/test; explicit login CSRF decorator and session-authenticated write CSRF checks; CSRF regression passes.
- SMTP TLS/STARTTLS with verified certificates and approved ports, IMAP TLS, allowlist plus public-address check. Do not replace these with certificate bypasses.
- HTML send sanitization/CSS inlining with network/local external-file fetch disabled; preview sandbox/CSP; text rendered normally by React rather than raw DOM HTML.
- ORM parameterized operations; the inspected health SQL is a constant `SELECT 1`. No unsafe dynamic raw SQL or pickle/eval path was found in searched app source.
- Unique constraints for group contacts, enrollments, outbound steps/Message-ID and incoming identity. Mailbox reservation commits before SMTP; ambiguous acceptance is held, not retried automatically.
- Opt-out GET has no write side effect; POST works using token capability. Existing tests verify suppression and queue cancellation.

These are verified implementation controls with bounded test evidence, not a claim that every bypass has been ruled out.

## Security findings

### [SEC-001] Authenticated login-throttle bypass

- **Severity:** High
- **Priority:** P1
- **Confidence:** Confirmed
- **Status:** Fixed and verified locally; trusted-proxy/client-IP policy pending.
- **Affected area:** `backend/mailroom/api.py:131`, LoginThrottle/Login; `backend/config/settings.py`.
- **Audit-baseline evidence:** Login uses only AnonRateThrottle, which exempts authenticated users; isolated test permits 15 attempts despite configured 10/min. Default user throttle is replaced on this view.
- **Impact:** A valid low-privilege/compromised session can guess other account passwords without the advertised login limit. No password compromise was attempted.
- **Conditions:** Valid session and CSRF token. Anonymous traffic remains subject to the configured throttle.
- **Recommendation:** Authentication-independent login throttle with normalized account + trusted-IP budgets, shared cache/backoff and redacted alerts; verify proxy trust. DRF documents authenticated exemptions and approximate/non-atomic throttle behavior in its [throttling guide](https://www.django-rest-framework.org/api-guide/throttling/).
- **Verification:** QA-03; regression must cover both caller states and concurrent requests.
- **Dependencies:** P1-003; final proxy topology for client-IP policy.

### [SEC-002] Broad suppression disclosure and global write authority

- **Severity:** Medium
- **Priority:** P2
- **Confidence:** Confirmed behavior; policy requires verification
- **Status:** Scoped disclosure/admin-only manual writes verified locally; product policy approval pending.
- **Affected area:** `backend/mailroom/api.py:119`, snapshot and suppression mutation.
- **Audit-baseline evidence:** Any authenticated user receives every suppressed email/reason and may add an arbitrary address; isolated non-admin probe confirms this.
- **Impact:** Contact disclosure beyond ownership and ability to disrupt colleagues' campaigns. No tenant boundary exists, so this is not labelled a proven tenant escape.
- **Conditions:** An authenticated workspace user whose access is intended to be limited to owned contacts/mailboxes.
- **Recommendation:** Confirm trust policy; restrict list disclosure/manual blocking while retaining internal global enforcement and recipient-token opt-out. Use an explicit permission if workspace-wide manual suppression is desired.
- **Verification:** QA-04 nonowner/admin/recipient tests with no address enumeration and no weakening of opt-outs.
- **Dependencies:** P2-001 and product/data-owner decision.

### [SEC-003] Deactivation during connection does not stop submission

- **Severity:** Medium
- **Priority:** P1
- **Confidence:** Confirmed
- **Status:** Final revocation checks verified locally; post-check/submission race explicitly remains.
- **Affected area:** `backend/mailroom/tasks.py:send_one`.
- **Audit-baseline evidence:** Owner activity/assignment checked during reservation, not reloaded after SMTP connection; mock connection deactivates owner and worker still submits/marks accepted.
- **Impact:** Revocation intended to contain a compromised user can miss an in-flight job not yet submitted.
- **Conditions:** Revocation after reservation, before final SMTP submission. Already submitted messages are outside recall guarantees.
- **Recommendation:** Final fresh permission check and defined authorization/reservation boundary; consider versioned permission state, not network-length locks on all users.
- **Verification:** QA-05 deactivation, assignment removal and role change during connection.
- **Dependencies:** P1-004; document unavoidable post-check/submission race precisely.

### [SEC-004] Downloaded HTML is not inert

- **Severity:** Medium
- **Priority:** P2
- **Confidence:** Confirmed source path; browser execution Not verified
- **Status:** Safe export implemented and locally browser-verified; broader browser/mail-client coverage pending.
- **Affected area:** `frontend/src/TemplateStudio.tsx:208` Export HTML.
- **Audit-baseline evidence:** Raw template HTML/CSS is interpolated into a standalone document; preview sandbox and server sanitizer are not reused.
- **Impact:** Active content can survive into a document a user opens outside the sandbox. This is not demonstrated same-origin XSS; origin/browser behavior depends on how the file is opened.
- **Conditions:** User opens hostile template export, potentially created by another user and visible to admin.
- **Recommendation:** Safe sanitized HTML plus CSP or explicit plain-text source export; shared render contract with ownership checks.
- **Verification:** QA-06 benign execution-marker fixtures and network interception in isolated browser.
- **Dependencies:** P2-002 export contract; P2-004 type validation.

### [SEC-005] Unsubscribe tokens enter default request logs

- **Severity:** Medium
- **Priority:** P2
- **Confidence:** Confirmed configuration; actual production logs uninspected
- **Status:** Repository log redaction locally verified; cloud collectors and retention unverified.
- **Affected area:** `backend/Dockerfile`, Gunicorn access logging; unsubscribe route in `backend/config/urls.py`.
- **Audit-baseline evidence:** Access logging enabled to stdout with default request-path format; URL contains durable UUID capability; no masking configured.
- **Impact:** Log readers can reuse tokens to suppress specific recipients globally; tokens do not permit reading email or logging in.
- **Conditions:** Token route requested and logs retained/accessed.
- **Recommendation:** Mask token segments in all request/trace layers, restrict logs and set retention; keep route/status/request ID. Do not print tokens in audit artifacts.
- **Verification:** QA-07 synthetic token searches across application/proxy/cloud log sinks.
- **Dependencies:** P2-003 and deployed telemetry inventory.

## Other security-relevant findings and uncertain risks

- **QA-001:** Nested input can throw AttributeError (confirmed); add schemas, bounded fields and consistent 400s. No unauthenticated arbitrary-code execution or SQL injection is claimed.
- **PERF-001:** Authenticated imports/snapshots can consume substantial CPU/DB work; row caps and rate limits do not establish cost-aware resource quotas. Measure and bound work before opening to less-trusted users.
- **OPS-001:** Malformed/slow inbox work can block progress. Quarantine/retry semantics and bounded per-sender tasks require tests; do not log email bodies to debug this.
- **PROD-002:** Retention, verified account recovery, session cleanup and administrative audit detail are incomplete. MFA is not implemented; whether required depends on administrator exposure and organization policy.
- **Mail trust:** Message-ID/address matching can be spoofed by someone with message knowledge; DSN correlation alone is not provider authentication. Require a documented trusted inbound-provider policy before treating it as stronger evidence. No forged-message attack against a provider was run.
- **SSRF:** Public-IP validation followed by hostname resolution at connection time leaves a resolution race under hostile DNS/control of an allowlisted host. Trusted fixed provider allowlists reduce exposure. Pin validated connection destinations or enforce egress controls if threat model requires it; not a demonstrated exploit.
- **Proxy trust:** Settings trust X-Forwarded-Proto; local Nginx forwards incoming header and appends forwarded-for; exact public topology is deferred. Test trusted hops/header normalization before claiming effective abuse limits or secure request identification.
- **Account/DB constraints:** Some application fields use ad hoc coercion (e.g. role/active values, provider length). PostgreSQL/API type tests should establish consistent 400 errors. Do not infer database validation from SQLite passing tests.

## Secure configuration checklist

| Control | Current evidence | Release requirement |
|---|---|---|
| Secret keys required | Settings fail if missing; Fernet key format checked | Verify strong secret source, rotation ownership and key backup without printing values |
| Debug/test mode off | Default off; synthetic deploy check passes | Confirm actual API/worker/beat environment does not set ECHO_TESTING or debug |
| Credentials encrypted | Fernet + omission test passes | Restrict key access; document controlled re-encryption/restore |
| HTTPS/cookies/HSTS | Secure settings present | Validate real TLS/headers through final domain chain; assess HSTS subdomain/preload policy |
| CSRF/CORS | Same-origin session design and trusted-origin config; no permissive CORS middleware | Exact domains and unsafe-method tests; do not solve deployment errors with wildcard CORS |
| Login throttling | Authentication-independent account/peer limits and Redis contention tests pass | Verify trusted client identity through final proxy topology |
| Object authorization | Owner/admin checks and selected tests | Negative tests for every patch branch and reply/test endpoints |
| Suppression | Scoped disclosure and admin-only manual writes pass local tests | Approve the product policy; retain global internal opt-out enforcement |
| HTML/CSP | Preview and safe export CSP, plus send sanitizer; hostile export browser test passes | Assess public app CSP and wider client coverage |
| Upload handling | CSV parsed locally, 5 MB UI bound; API memory-size setting | API request/row/type limits at proxy and server; no object-store control to assess |
| Logs/privacy | Django/Gunicorn/Nginx/Caddy token redaction passes local checks | Verify cloud sinks, retention/access control and historical exposure |
| DB/Redis network | No public ports in Compose | Verify actual host/cloud firewall and least-privilege credentials; Compose default DB user is bootstrap superuser unless separately constrained |
| Containers | Backend non-root; tags not digest-pinned; frontend Nginx default base runtime | Scan built images, confirm effective user/capabilities/resources, patch cadence and provenance |
| CI | Read-only repository permissions, tests/build jobs | Vulnerability/dependency triage, lint and concurrency/E2E gates; branch protections unverified |
| Backups/restore | README pg_dump/key-copy guidance | Encrypted off-host backups, key separation, retention and completed restore drill |
| Readiness/alerts | Health queries DB only | Redis/worker/beat/sync freshness signals and queue-age/uncertain-job alerts |
| Retention/recovery | No approved policy supplied | Product/security owner decision before adding destructive jobs or public recovery |

## Dependency and secret-review limits

Pinned Python dependencies installed; `pip check` found no broken requirements. Frontend lockfile installation reported 52 audited packages and zero npm vulnerabilities at execution time. This is not proof that Python, containers, GitHub Actions, transitive code or future versions are vulnerability-free. At the original audit, no Python/container CVE audit had run. Later same-day Python and npm advisory checks returned no known advisories; container CVE scanning remains unperformed. See the follow-up for the time and scope limits.

Current tracked file inventory excludes `.env`, ignored `work/` and the nested frontend directory from the backend repository. Frontend was reviewed independently. Local secret values and credential-bearing helper files were deliberately not read; historical commits, remote branches, build artifacts and logs were not secret-scanned. Test fixtures use explicit synthetic credentials. Secret rotation is recommended only if exposure is established, not inferred from the mere existence of an ignored `.env`.

## Regression and authorized specialist testing

Required regression cases: QA-03 through QA-08 plus ownership portions of QA-01/05/10/11/15. Store safe malicious input fixtures in tests and assert intended behavior, not exploitability claims. Review any new endpoint's authorization independently of UI visibility.

After P1 remediation, separately authorize: deployed reverse-proxy/header/CSRF/cache assessment; authenticated BOLA/role boundary testing with designated accounts; external provider/DSN and egress validation; container/IAM/network review; secret-history and artifact scanning with redacted results; controlled resource-exhaustion testing in staging; backup restore and key-rotation rehearsal. None was executed against live infrastructure during this audit.

## Release position

No confirmed Critical finding or active compromise. SEC-001 and SEC-003 are P1 because they weaken identity/containment around real email sending. ARCH-001/002 also block release for correctness. OPS-002 remains an unverified production gate. Use the [implementation plan](IMPLEMENTATION_PLAN.md) for staged remediation and [QA plan](QA_TEST_PLAN.md) for acceptance; local passing tests alone do not establish safe production operation.

## Current release interpretation

The reproduced SEC-001/SEC-003 paths are fixed and locally verified; the original release-position paragraph describes why they were P1 at audit time. Production acceptance, policy decisions and specialist checks remain open. See the [security follow-up](../SECURITY_REVIEW_FOLLOWUP_2026-12-02.md) for evidence boundaries and commands.
