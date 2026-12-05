# Release gates verified on 2026-12-05

## OPS-101: hosted CI

- Backend `0e8cfb4550077045cd744bc4ec24fcff405bcc9c`: [green run 47496642910](https://github.com/OneSmarterInc/echo/actions/runs/47496642910). Hosted log: 173 tests in 49.786 seconds; combined coverage 85%.
- Frontend `b65b8e4ec59c04d31c6f2b10319847e26fbbb87c`: [green run 47496764112](https://github.com/OneSmarterInc/echo_frontend/actions/runs/47496764112). Hosted log: 38 unit tests and 9 browser tests (12.5 seconds).

Closed for those commits only. The working-tree preset selector and FE-201/FE-202 fixes have not been pushed. Their next release still requires a green hosted run for its exact commit. No push was performed during this verification.

## QA-205: local browser suites

Both requested commands passed against the current frontend working tree:

- `npm run test:e2e`: 9 passed, 24.2 seconds. Log: `outputs/release-contract-browser.txt`.
- `npm run test:e2e:live`: 2 passed, 13.5 seconds. Log: `outputs/release-live-browser.txt`.

The live suite used `scripts/qa_browser.sh`: disposable PostgreSQL/Redis, synthetic accounts and loopback-only API port 8199. It exercised actual login, concurrent-tab conflict recovery, CSV group persistence, template persistence and encrypted sender-setting persistence. It did not contact SMTP providers or modify the existing Echo workspace. Local gate closed for this tested tree; production browser/cookie acceptance remains separate.

## SEC-101: actual target-host address

Still open: no AWS target host or finalized public topology was supplied. Do not count localhost or a unit-test header as public deployment evidence. Leave the production environment unchanged until the controlled proxy hops are identified.

Acceptance: restrict direct API access to its proxy; configure `ECHO_TRUSTED_PROXIES` for that actual immediate peer/subnet; restart the API; make a controlled request through the public endpoint and temporarily capture only peer address, derived throttle address and request ID in restricted logs. Compare with the tester's known public egress address, test a forged X-Forwarded-For header, remove the temporary instrumentation, and record the result. Do not log credentials, tokens or request bodies. Repeat from a second client address to establish separate peer buckets. Account throttling remains shared by normalized account identity.

## SEC-101b: proposed Vercel/AWS topology

Design prepared, not deployed or approved as the final host topology.

Recommended paths (example domains):

- Browser -> `app.example.com` on Vercel for frontend assets.
- Browser -> `api.example.com` on AWS Caddy -> private Django/Gunicorn for every API request.

Both origins must use HTTPS and the same registrable parent domain. There is no Vercel rewrite/function/proxy in the API path. This keeps the immediate public peer seen by Caddy equal to the real client, so Django's existing last-entry rule can work behind the controlled Caddy hop.

Implementation prerequisites before using this design:

1. Add a build-configured, validated HTTPS API origin to the frontend fetch helper; use `credentials: include` for this cross-origin API. The current helper uses relative `/api/` URLs and `same-origin`, so it does **not** yet implement this design.
2. Add exact-origin credentialed CORS on the backend (only the approved frontend origin, no wildcard or reflective arbitrary origin), support required preflight headers, and send `Vary: Origin`. Use a maintained middleware and tests rather than an ad hoc origin reflection.
3. Keep session cookies Secure, HttpOnly and host-only on the API origin. SameSite=Lax is compatible with HTTPS sibling subdomains on the same site; a vercel.app preview is a different site and is not covered by this design. No broadly shared Domain cookie is needed.
4. Add only the approved frontend HTTPS origin to Django CSRF_TRUSTED_ORIGINS. Bootstrap the CSRF token through the existing session JSON endpoint and send X-CSRFToken on unsafe requests. CORS does not replace CSRF protection.
5. Keep Gunicorn private. Trust only Caddy's controlled immediate address/network in Django. Keep Caddy's default rejection of untrusted inbound forwarded headers. Do not trust arbitrary Vercel/cloud IP ranges or take an unverified first header entry.
6. Use the public API HTTPS origin for unsubscribe and tracking routes. Do not force browser/session/CSRF authentication on the provider one-click unsubscribe POST.
7. Verify login/logout, CSRF failure, expired sessions, credentialed preflight, forbidden origins, provider unsubscribe and real derived client address in staging before release.

If AWS ALB/CloudFront or another intermediary is placed ahead of Caddy, this direct-peer assumption no longer holds. Revisit trusted-chain parsing and header normalization before deploying that topology. If same-origin Vercel API proxying is required instead, use an authenticated origin boundary and verified forwarding contract; the existing last-entry algorithm alone does not close that gate.

Sources checked: [Caddy reverse_proxy defaults](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy#defaults) explain its forwarding-header behavior and controlled proxy trust. [Vercel request headers](https://vercel.com/docs/headers/request-headers#x-forwarded-for) describe Vercel-provided client headers. Neither means the AWS origin should trust arbitrary headers from an internet caller.

## PROD-101: real inbox unsubscribe

Still open. No real message was sent. Requires a deployed public HTTPS API origin, a ready sending mailbox, a controlled Gmail/Outlook recipient address and authorization for the test message.

Acceptance: send one campaign message; inspect the received List-Unsubscribe and List-Unsubscribe-Post headers and the small visible Unsubscribe link; verify GET alone is safe; use the provider control if presented; verify POST creates one protected suppression and stops queued campaign mail. Record mailbox, message ID, time and resulting suppression without recording bearer tokens or credentials. Check ordinary portal replies contain neither automatic footer nor unsubscribe headers.

A native Gmail/Outlook unsubscribe control is controlled by that provider and may not be displayed for a new or low-volume sender even when the headers are correct. If absent, record that limitation explicitly; a successful visible-link/endpoint test alone does not prove the requested native-control gate. No email action is needed from the user until a public URL and controlled recipient are ready.
