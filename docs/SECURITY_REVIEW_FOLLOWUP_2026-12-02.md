# Security review follow-up — 2026-12-02

The supplied review describes the original audit baseline. Its five security
findings now have local implementation fixes. This follow-up verifies their
current boundaries; it does not certify the deployment or close policy decisions.

## Findings and current status

| Finding | Current implementation and evidence | Remaining boundary |
| --- | --- | --- |
| SEC-001 Login throttling | Authentication-independent peer and normalized-account counters. New endpoint tests enforce 10 failed requests then 429 for anonymous and authenticated callers, including changing peer addresses and forged forwarding headers. Redis contention and generic outage-503 regressions pass. | Actual proxy topology/client identity. `REMOTE_ADDR` deliberately ignores supplied forwarding headers; behind a proxy this can group users under one peer budget. Fixed-window budgets permit boundary bursts and are not comprehensive abuse prevention. |
| SEC-002 Suppression | Ordinary users see only known owned-contact/correspondent suppression, with generic reasons. Manual global blocking is admin-only. Cross-owner denial and anonymous recipient-token opt-out tests pass. | Product/data-owner approval of this policy; the workspace is still not an independently isolated multi-tenant service. |
| SEC-003 Revocation | Owner activity/role/assignment and sender readiness are reloaded after connection. Existing revocation tests and the new sender-pause test prevent submission and follow-up. The earlier QA run also fixed an expired sending window at this boundary. | Revocation after the last check can still race SMTP submission. No network-duration user lock or recall guarantee is claimed. |
| SEC-004 Export | Export calls the same `emailDocument()` sanitizing/CSP document builder as preview. The earlier local browser run verified no marker execution or external requests from hostile standalone HTML/CSS. These source files are unchanged in this follow-up. | All mail-client/browser combinations and a complete public application CSP remain unverified. |
| SEC-005 Logging | Repository-controlled Django/Gunicorn redaction and Nginx/Caddy filtering are present. Linux logging regressions pass. The earlier isolated proxy test verified token removal, including encoded paths/Referer and upstream errors. Logging source files are unchanged in this follow-up. | Cloud/WAF/APM logs, historical records, log access and retention. Nginx raw error logging is intentionally disabled, with safe access/backend logs used for diagnosis. |

## New security tests

`backend/mailroom/test_security.py` adds eight test methods:

1. Login limits through the actual endpoint for both authentication states.
2. Normalized account limits across changing peer IP addresses.
3. Client-supplied forwarding headers cannot reset the peer budget.
4. Another user's paginated contacts, exports and conversation messages return
   404 without correspondence content; compact state does not expose their data;
   operations health remains admin-only.
5. All privileged/cross-owner patch categories, sender testing and replies deny
   the ordinary user, even when that user has the sender assigned.
6. A forbidden late patch rolls back an earlier otherwise-valid owned write.
7. Pausing a sender during connection prevents SMTP submission and follow-up.
8. Unsubscribe GET is read-only; token POST is idempotent; unknown tokens reveal
   no recipient address.

The entire captured backend suite passed: **82 tests, 16.845 seconds**, PostgreSQL
17.12 and Redis 7.4.12 in isolated Linux containers. This includes the eight new
tests, existing validation/locking/logging tests and the other chat's tests
present when the snapshot was captured. No provider connections or production
environment files were used. Database name `test_echo` was inside its own fresh
container/network, not a shared development database.

The earlier [local QA report](QA_LOCAL_EXECUTION_2026-12-02.md) records nine
fixture-backed browser journeys, one real two-tab PostgreSQL journey, and proxy
redaction checks. Those outcomes are reused only for unchanged relevant source;
they were not all rerun during this security follow-up.

## Supply-chain and secret-review limits

Earlier same-day audit artifacts report no known advisories for the pinned Python
runtime requirements and the npm dependency graph. They are time-bounded scanner
results, not proof of absence of vulnerabilities. This follow-up did not rerun
those advisory queries, scan container CVEs, inspect Git history for secrets, or
read ignored deployment credentials. No credential rotation is inferred to be
necessary from an ignored `.env` file alone.

## Evidence and repeatability

- `work/security-review-tests.log`: complete captured Linux test result.
- `work/security-review/source-manifest.json`: SHA-256 hashes of the frozen Python
  source, including migrations and tests, used for this run.
- `work/security-review/backend/`: ignored local frozen source. It includes dirty
  workspace changes and is not a new Git revision.
- `docs/audit/evidence/security-followup-2026-12-02.json`: compact result metadata.

With both repositories available and a local Linux Docker engine:

```sh
docker build -t echo-qa-runtime backend
QA_API_IMAGE=echo-qa-runtime sh scripts/qa_local.sh
```

The shared source continues to change in another chat. A later source revision
needs its own test result. No files were committed or pushed in this follow-up.

## Still required before release

- Validate final HTTPS/proxy/header/CSRF/cookie/cache behavior and trusted peer
  identity using designated staging accounts.
- Approve suppression/history-access and retention/recovery policies; run the
  restore/key-recovery and authorized provider acceptance drills.
- Inspect actual telemetry destinations for capability/secret leakage and verify
  retention/access controls.
- Assess egress/DNS trust, container/IAM/network hardening, image advisories and
  hosted CI/branch protections. These are open verification areas, not newly
  demonstrated exploits.

There is no new confirmed Critical finding or evidence of active compromise in
these tests. Local passing tests do not establish production safety or legal
compliance.
