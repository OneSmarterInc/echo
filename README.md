# OneSmarter Echo backend

This repository contains the Django REST Framework API, PostgreSQL models, Redis/Celery workers, and backend deployment configuration for Echo.

The React/TypeScript frontend has moved to https://github.com/ammar-1109/echo_frontend. Frontend deployment to Vercel and backend deployment to AWS are planned later; this repository split does not deploy either service. It uses your existing SMTP/IMAP mailboxes. No MX change is required. Production starts empty: there are no demo accounts, fake conversations, or browser-persisted workspaces.

## Backend capabilities

- Session login with CSRF protection, password validation, login throttling, admin/user roles, and server-enforced ownership/mailbox access.
- Sender management, encrypted credentials, TLS SMTP/IMAP connection tests, per-sender limits, HTML/CSS signatures, and pause/reconnect.
- Recipient groups, manual/CSV import, deduplication, suppression, and export.
- Three-step campaigns with immutable launched content, scheduled starts, time zones, working hours, weekday rules, balanced mailbox assignment, and follow-ups.
- PostgreSQL outbound queue, shared mailbox pacing, bounded retries, and explicit uncertain-submission holds.
- IMAP reply matching using Message-ID references and sender/recipient identity; only campaign conversations appear in the inbox. Portal replies are queued through the original mailbox.
- Template storage and campaign snapshots, with server-side HTML sanitization and CSS inlining before sending. The visual editor lives in the frontend repository.
- Recorded activity, delivery evidence, queue state, and account-control APIs.

## Backend deployment on Ubuntu with Docker Compose

Prerequisites: Docker Engine with Compose, a domain pointing to the host, ports 80/443 open, and outbound access to your mail provider's TLS SMTP/IMAP ports. PostgreSQL and Redis have no public ports.

```bash
git clone https://github.com/OneSmarterInc/echo.git
cd echo
python3 deploy/generate_env.py
```

Edit `.env` locally. Set `ECHO_DOMAIN`, `PUBLIC_URL`, and `ALLOWED_HOSTS` to your real HTTPS domain. Add the exact provider SMTP/IMAP hosts to `MAIL_HOST_ALLOWLIST`. PrivateMail and Namecheap Private Email are different services; confirm your account's server names. Keep generated secrets private and back up the encryption key separately from the database.

```bash
docker compose build
docker compose up -d db redis
docker compose run --rm api python manage.py migrate
docker compose run --rm api python manage.py create_echo_admin
docker compose run --rm api python manage.py check --deploy --fail-level WARNING
docker compose up -d
docker compose ps
```

Caddy obtains HTTPS certificates and proxies directly to the API. This base Compose file has no frontend service. The API uses Gunicorn. Run exactly one beat scheduler; multiple workers are supported through database mailbox reservations. Do not use `runserver` in production. Do not set `ECHO_TESTING=1` in production; that option is exclusively for local isolated tests.

Sign in with the administrator created above. Add a sender and save its credentials, reopen Manage, and run **Test saved connection**. Both SMTP and IMAP must pass before a campaign can launch. Configure the actual daily cap allowed by your provider. Create a small internal-recipient campaign first and validate accepted mail, incoming replies, unsubscribe, bounce handling, and worker restart behavior before wider use.

## Safe delivery semantics

Accepted means the sending SMTP server accepted responsibility, not that the recipient inbox received the message. Echo requests DSNs when the server advertises support and matches delivery reports to the portal Message-ID and recipient. Unsupported/missing reports remain unconfirmed. Replies overlap delivery counts. No open-pixel success claims are made.

Mailbox faults retain queued messages and pause the mailbox after repeated failures; see `docs/SMTP_RECOVERY.md`. Ambiguous submissions remain held until an owner/admin reviews provider records in Sending Queue, records a note, and marks the message sent (with the provider timestamp) or not sent (eligible for retry). No automatic uncertain retry occurs. Sender defaults apply independently to every campaign email step, with optional campaign overrides. Budgets use rolling hourly/24-hour windows and shared mailbox pacing; these do not guarantee inbox placement.

Settings includes a current-password-verified password change that keeps this session and invalidates other sessions. Email-based reset remains pending a system mailbox. Group owners/admins can remove individual contacts without changing existing campaign enrollment. Administrators can remove mistaken suppressions with an audit reason; unsubscribe entries remain protected. Suppression removal never restarts historical failed or cancelled messages.

Unsubscribe GET displays a confirmation page; POST suppresses the address globally and cancels queued outreach. A valid reply stops follow-ups. An already-submitted message cannot be recalled. IMAP scans INBOX; if your provider routes replies or delivery reports to another folder, configure routing to INBOX before relying on detection. Messages over 5 MB are skipped by the synchronizer. Attachments are not imported. Replies without matching reference headers are not auto-associated.

## Security and operations

- Credentials use Fernet authenticated encryption; the key is supplied through the deployment environment, never returned by the API. Losing the key makes stored mailbox passwords unrecoverable. Key rotation supports comma-separated keys (newest first) and the transactional `rotate_credentials` command; see `docs/OPERATIONS_SETUP.md`.
- Mail server connections are restricted to an administrator-maintained host allowlist and public IP resolution. TLS certificates are verified. The allowlist must contain trusted provider hosts only.
- HTML preview runs in a sandboxed iframe with restrictive CSP. Script, form, navigation, and remote resource access are blocked. Browser preview is not an email-client compatibility guarantee.
- Role changes and deactivations are server enforced. Final-admin protection prevents lockout. Recipient groups and templates belong to their creator; admins can see all. Suppression is workspace-wide.
- No secrets are stored in localStorage. Do not export workspace data while sharing your screen or commit exported contact records.
- The UI refreshes server state every 15 seconds; campaign drafts save after a short debounce. Wait for “Connected” before closing. Failed writes show a visible error and revert to server state.
- Current release loads a workspace snapshot into the UI; it targets personal/small-team use. Large contact volumes need paginated APIs before scaling. Queue view shows the first 500 nonterminal/failed jobs.

Useful commands:

```bash
docker compose logs --tail=100 api worker beat
docker compose exec api python manage.py clearsessions
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > echo-backup.sql
```

Store backups encrypted off-host and test restoration. Keep a separate protected copy of `.env`, especially `ECHO_CREDENTIAL_KEY`. For an update, pause campaigns, stop worker/beat, back up the database, pull reviewed code, rebuild, run migrations, then restart. Rolling back code is safe only when compatible with the current schema; restore a verified backup when schema rollback is necessary. Never delete Docker volumes to perform an update.

## Validation

```bash
python -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
# With test/CI environment variables configured:
.venv/bin/python backend/manage.py test mailroom
.venv/bin/python backend/manage.py makemigrations --check --dry-run
```

Backend CI runs tests against PostgreSQL 17 and Redis 7 on Python 3.12, plus backend container build/startup checks. Frontend CI runs separately in its repository. The local Windows check uses an explicitly isolated SQLite test database; it does not verify PostgreSQL locking semantics. Local real-API browser checks cover login, recipient/template persistence, encrypted sender metadata, account creation, and logout. Mail transport tests use controlled mocks and do not contact IONOS/PrivateMail.

Production host, domain, real provider credentials, backups, and live delivery verification are deployment prerequisites. A successful build or Git push does not mean the live service has been deployed or its mail deliverability verified.


## Full local stack with separate repositories

Clone the frontend into an ignored nested checkout (not a submodule):

```bash
git clone https://github.com/ammar-1109/echo_frontend.git frontend
docker compose -p echo -f compose.yaml -f compose.local.yaml up -d --build
```

Generate `.env` and migrate/create the administrator as described above on first setup. `compose.local.yaml` builds the frontend from `./frontend`, disables the production Caddy proxy, and exposes only `http://localhost:8088`. PostgreSQL data volumes are preserved. The frontend directory has its own Git repository and is not tracked here.

On this Windows/Ubuntu-24.04 WSL setup:

```powershell
./deploy/local.ps1 start
./deploy/local.ps1 status
./deploy/local.ps1 stop
```

Production uses **https://echo.onesmarter.com** on Vercel and **https://backend.echo.onesmarter.com** on AWS. The browser calls AWS directly; do not add a Vercel API rewrite. See [production domain setup](docs/PRODUCTION_DOMAINS.md) for the exact environment, DNS, cookies, and deployment checks.


## Operational hardening

All API state and write responses are compact by default. See `docs/MUTATION_CONTRACT.md` for absent-field semantics, `docs/OPERATIONS_SETUP.md` for health/migration dependencies, alert SMTP, admin opt-in, and encrypted off-host backup timers, and `docs/TRACKING_DECISION.md` for the owner-approved review-before-deletion policy. These deployment templates are not proof of live alert delivery or off-host recovery.


## Login proxy trust and campaign opt-out

See `docs/P1_RELEASE_CHECKLIST.md` for trusted proxy rollout, CI acceptance, and the owner-approved campaign-only opt-out. Campaign emails include a small **Unsubscribe.** link and one-click headers; portal replies do not. Public HTTPS `PUBLIC_URL` is required outside development. Existing queued messages receive the footer when built after deployment.

## P2 operations and privacy

See [the operations runbook](docs/RUNBOOK.md), [privacy decisions](docs/PRIVACY_DECISIONS.md), and [P2 verification](docs/P2_VERIFICATION.md). Coverage reports are uploaded by CI without a minimum threshold.

## Super Admin and mandatory authenticator rollout

See [native AWS rollout and promotion commands](docs/SUPERADMIN_TOTP_ROLLOUT.md). Existing accounts enroll TOTP on their next sign-in; promote Ammar in place, without recreating the account.

## Reply priority and CSV personalization

Inbox replies bypass Echo campaign hourly/daily caps, sending windows and pacing, and do not consume campaign reservations. They request immediate worker dispatch after commit and take priority over campaign jobs. A reply still waits for an in-flight mailbox submission, an unavailable worker, its own retry delay or provider restrictions. Mailbox permissions, suppression checks and uncertain-submission protection still apply.

CSV imports preserve up to 100 distinct columns (2,000 characters per cell). Headers become lowercase underscore placeholders, such as `First Name` -> `{{first_name}}`. Email remains required. Campaign Step 2 lists fields from the selected groups and can insert into subject, plain text or HTML. Missing fields render blank; a Name column supplies derived first/last names unless explicit columns override them. Custom values are escaped in HTML and cleaned for email headers. Recipient values are copied at launch and retained for follow-ups. Migration 0012 is required. Previously discarded CSV columns cannot be recovered automatically: reimport those groups. Existing campaign enrollments retain their original data.

## Campaign maintenance

Migration 0013 adds retained-history campaign deletion. Delete removes a campaign from workspace views and cancels pending campaign sends, while preserving sending and unsubscribe evidence; it is not a personal-data erasure operation. Archived campaigns have a Restore action that returns launched campaigns to Paused (never automatically sends). In-flight submissions must finish before deletion/restoration.

Edit campaign pauses the plan and unlocks Audience & Senders group selection. Saving adds currently eligible new addresses from selected groups, including contacts recently added to an existing group, without reenrolling existing addresses or replaying completed steps. Existing enrollments and sending mailboxes remain attached even if a group is deselected. Save remains paused; Resume starts it again, or Schedule resume sets a future date in the campaign time zone. Scheduling applies to campaign messages, not manual inbox replies. Add recipient is available inside each recipient group. Template updates wait for server acceptance and retain editor input if rejected; existing campaigns retain copied template content.


Campaign capacity is configured in Review & Schedule: each sender has a separate daily/hourly allowance for the first email and each follow-up. Limits are not divided among steps. Existing unscoped reservations age out conservatively for up to 24 hours after migration 0014. Provider restrictions and mailbox spacing remain in effect; inbox replies do not consume campaign capacity.

Frontend requests no longer share one global interaction lock. Background reads do not block saves, independent mailbox tests and record actions can overlap, and conflicting actions wait in memory with a visible pending state. Late snapshots preserve successful local commits and unsaved edits; external edit conflicts still require resolution. Pending actions trigger the browser leave-page warning; they are not a durable offline queue.


## Account integration API and page loading

Echo now provides an account-scoped operational API at `/api/v1/`, with expiring scoped keys issued in the authenticated portal. Account administration remains portal-only. See [API contracts and usage](backend/INTEGRATION_API.md) and [integration flow, performance and rollout notes](docs/INTEGRATIONS_AND_PAGE_PERFORMANCE.md). API Keys also offers a Markdown guide download.

Apply migrations `0020_integrations` and `0021_account_suppression` before the updated UI, and restart the API, worker and beat. The frontend now uses individual page/subtab URLs with lazy code and data loading; its hosting must support the included route fallback. No production deployment is implied by these repository changes.
