# Account integrations and page performance

## Product flow

An existing account owns each integration key. Account creation, roles, membership, mailbox assignment and key issuance/revocation stay in the authenticated portal. The API Keys page lets an authorized operator select the owner, name the integration, choose explicit scopes and set an expiry. The secret is shown once; the server retains a digest, not the usable key.

An integration creates its SMTP sender, tests the connection, creates templates and recipient groups (or supplies a fresh recipient list with each campaign), and saves a draft with the complete follow-up sequence and schedule. It can render a preview, test one step or the entire sequence to specified test recipients, poll the test result, then explicitly launch. It can subsequently pause/edit/resume, inspect recipient/message status, read and answer replies, investigate/recover bounces and manage its account's manual suppressions.

Resource ownership and origin are separate: `ownerId` identifies the account, `createdVia` is `api` or `portal`, and `apiKeyId` identifies the creating integration. Editing a resource does not rewrite its origin. Administrator portal lists retain cross-account visibility and display provenance. Even an administrator-owned API key is restricted to that account; it cannot borrow administrator-wide visibility.

The main dashboard source selector filters campaigns and their delivery metrics to All, API or Portal. API documentation is served at `/api/v1/docs/`; see `backend/INTEGRATION_API.md` for the complete request contracts, limits, scopes and lifecycle details.

## Page loading

Each main section and campaign subtab has its own URL. Group and inbox detail links also survive a reload and browser Back/Forward. The existing React shell remains client-routed; the improvement comes from code splitting and loading only the selected page's data, rather than replacing it with many full-page reloads.

The unauthenticated screen no longer imports the full application eagerly. App, campaign wizard, forms, template studio, bounce investigation, dashboard, groups and API keys load as separate chunks. Template CSS helpers are separate from the template editor so the wizard does not accidentally import the editor bundle.

`X-Echo-Collections` selects the required collections; `loadedCollections` tells the client which caches to update. Missing collections are retained in the client, not erased by empty response placeholders. `X-Echo-Campaign`, `X-Echo-Group` and `X-Echo-Conversation` resolve authorized off-page detail links. Account-only bootstrap does not query campaign, outbound, contact, template, draft or activity tables. Paginated list/detail endpoints continue to bound large datasets.

## Authentication changes

Session authentication reads the authenticator version only, avoiding encrypted secret and recovery-code payloads on every request. Password challenge creation inserts one fresh session rather than cycling it redundantly. Factor verification locks the authenticator row instead of the broader user row, and does not first authenticate a session it is replacing. CSRF, rate limits, password hashing, factor replay checks, recovery-code single use and session invalidation remain enforced.

TOTP responses include a `Server-Timing: mfa;dur=...` processing measurement. Local CPU sampling measured the existing one-million-iteration PBKDF2 password verification at approximately 302 ms median, versus 0.015 ms for a TOTP calculation. These are isolated CPU observations, not production request latency. Database/network time and production contention still need measuring; the password work factor was not reduced.

## Deployment boundaries

Apply the additive integration and account suppression migrations before deploying the new UI. Restart the API, worker and beat so queued API test batches use the current permission checks. Serve frontend route fallback to `index.html`; `frontend/vercel.json` includes the rewrite for direct page URLs. Preserve existing HTTPS, CSRF, trusted proxy, cookie and Redis settings.

Approve real SMTP and IMAP hosts through `MAIL_HOST_ALLOWLIST` before an integration creates a sender. Private/internal network targets remain blocked. Redis is required for shared production throttling and the existing task queue. External writes require an idempotency token; retry with the same token and body after a transport timeout. Test sends remain asynchronous and use the existing delivery ledger. A provider's acceptance is not proof of inbox placement.

Local mocked browser tests do not prove live SMTP delivery, production migration success or production login latency. No live emails were sent by this implementation's verification.


## Local verification (2026-12-11)

- Backend Windows-compatible regression run: 309 tests, successful with 2 existing skips, against isolated SQLite and mocked mail transport. One additional unsupported-method regression passed after the run.
- The Unix-specific Gunicorn logging module could not run on Windows (`fcntl` is unavailable). WSL lacks the Python dependencies and its Docker socket requires separate administrator access. PostgreSQL row-lock concurrency and production transport were not verified in this run.
- Frontend: 87 unit tests and 25 workspace browser tests passed before the documentation-download addition; the 2 final desktop/mobile documentation-download browser checks also passed, verifying attachment name/content and secret exclusion. Build and lint passed.
- Additive migrations: `0020_integrations`, `0021_account_suppression` and `0022_sender_identity_defaults`; migration consistency check passed.
- Backend Ruff and Git whitespace checks passed at the reviewed state.
- Documentation is downloadable from API Keys as `echo-api-v1-guide.md`; the download contains no account-specific credentials. The guide includes a standard-library Python example, explicit launch, follow-up edits, tracking and troubleshooting.

Implementation and local checks do not constitute a GitHub push or a production deployment.

The final API Keys UI was visually reviewed at 390px and 1440px; no page overflow was observed. The Impeccable static scan returned no findings.

## SMTP identity verification

SMTP sender defaults (send-as address, display name and Reply-To) are supported in the portal and integration API. Campaign overrides take precedence. The final focused backend run passed 59 tests; desktop/mobile sender persistence checks passed at 390px and 1440px. Frontend build and lint passed after the preview update. The SMTP form static UI scan reported no findings. These tests use mocked transport; no live messages were sent.
