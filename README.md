# OneSmarter Echo

Echo is a React/TypeScript email outreach application backed by Django REST Framework, PostgreSQL, Redis, and Celery. It uses your existing SMTP/IMAP mailboxes. No MX change is required. Production starts empty: there are no demo accounts, fake conversations, or browser-persisted workspaces.

## Implemented

- Session login with CSRF protection, password validation, login throttling, admin/user roles, and server-enforced ownership/mailbox access.
- Sender management, encrypted credentials, TLS SMTP/IMAP connection tests, per-sender limits, HTML/CSS signatures, and pause/reconnect.
- Recipient groups, manual/CSV import, deduplication, suppression, and export.
- Three-step campaigns with immutable launched content, scheduled starts, time zones, working hours, weekday rules, balanced mailbox assignment, and follow-ups.
- PostgreSQL outbound queue, shared mailbox pacing, bounded retries, and explicit uncertain-submission holds.
- IMAP reply matching using Message-ID references and sender/recipient identity; only campaign conversations appear in the inbox. Portal replies are queued through the original mailbox.
- HTML/CSS template studio with isolated previews, color controls, content boxes, export, and campaign snapshots. Server-side CSS inlining and sanitization precede sending.
- Actual recorded activity charts, delivery evidence, sending queue, and account controls.

## Deploy on Ubuntu with Docker Compose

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

Caddy obtains HTTPS certificates. The API uses Gunicorn. Run exactly one beat scheduler; multiple workers are supported through database mailbox reservations. Do not use `runserver` in production. Do not set `ECHO_TESTING=1` in production; that option is exclusively for local isolated tests.

Sign in with the administrator created above. Add a sender and save its credentials, reopen Manage, and run **Test saved connection**. Both SMTP and IMAP must pass before a campaign can launch. Configure the actual daily cap allowed by your provider. Create a small internal-recipient campaign first and validate accepted mail, incoming replies, unsubscribe, bounce handling, and worker restart behavior before wider use.

## Safe delivery semantics

Accepted means the sending SMTP server accepted responsibility, not that the recipient inbox received the message. Echo requests DSNs when the server advertises support and matches delivery reports to the portal Message-ID and recipient. Unsupported/missing reports remain unconfirmed. Replies overlap delivery counts. No open-pixel success claims are made.

A failed connection before submission can retry up to three attempts. Explicit temporary SMTP rejection can retry with backoff. If a network interruption makes acceptance ambiguous, the job is held as `uncertain` and is never automatically retried. Review provider records before manually resolving it; no automatic uncertain-message retry UI is provided. Sending limits reset at UTC midnight and include reserved/attempted jobs conservatively. Pacing does not guarantee inbox placement or prevent provider blocks.

Unsubscribe GET displays a confirmation page; POST suppresses the address globally and cancels queued outreach. A valid reply stops follow-ups. An already-submitted message cannot be recalled. IMAP scans INBOX; if your provider routes replies or delivery reports to another folder, configure routing to INBOX before relying on detection. Messages over 5 MB are skipped by the synchronizer. Attachments are not imported. Replies without matching reference headers are not auto-associated.

## Security and operations

- Credentials use Fernet authenticated encryption; the key is supplied through the deployment environment, never returned by the API. Losing the key makes stored mailbox passwords unrecoverable. Key rotation requires re-encryption under a controlled maintenance procedure.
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
npm ci
npm test
npm run build
python -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
# With test/CI environment variables configured:
.venv/bin/python backend/manage.py test mailroom
.venv/bin/python backend/manage.py makemigrations --check --dry-run
```

CI runs frontend checks and backend tests against PostgreSQL 17 and Redis 7 on Python 3.12. The local Windows check uses an explicitly isolated SQLite test database; it does not verify PostgreSQL locking semantics. Local real-API browser checks cover login, recipient/template persistence, encrypted sender metadata, account creation, and logout. Mail transport tests use controlled mocks and do not contact IONOS/PrivateMail.

Production host, domain, real provider credentials, backups, and live delivery verification are deployment prerequisites. A successful build or Git push does not mean the live service has been deployed or its mail deliverability verified.
