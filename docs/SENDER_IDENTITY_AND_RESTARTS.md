# Campaign From addresses and safe service restarts

## From address

Each selected mailbox has an optional From email input in campaign step 1. Blank uses the mailbox email. Only valid addresses on the same domain are accepted. SMTP credentials, envelope sender/bounce handling, and quotas continue to use the original mailbox. Replies explicitly route to that mailbox through Reply-To, so Echo can correlate and display them. The optional Sender name overrides the visible display name; blank uses the SMTP account name. Both fields show SMTP values as placeholders. The signature remains that of the selected mailbox. Email clients can expose Reply-To or authentication details; this does not conceal the underlying transport account.

IONOS Mail Basic/Business documents same-domain alternate sender support: https://www.ionos.com/help/email/general-topics/important-change-for-sending-emails-with-different-sender-addresses/ . IONOS Exchange is excluded. Other providers may require a configured alias or send-as permission. Use an address you are authorized to use and verify one controlled test after deployment; automated tests mock SMTP.

Migration 0016 adds Enrollment.from_email; migration 0017 adds Enrollment.from_name. Newly enrolled recipients snapshot the campaign identity. A paused edit can update recipients who have never had an accepted or uncertain submission. Existing conversations preserve their identity for follow-ups and inbox replies. Already sent messages are never changed. Sequence tests use the selected From address too. No new environment variables or credentials are needed.

## Restart behavior

Running and Scheduled campaign statuses are not changed by service shutdown. Queued jobs, due dates, sent history and capacity reservations are in PostgreSQL. When beat and worker return, dispatch re-discovers queued jobs, respecting sending windows, quotas, suppressions and existing mailbox health. Missed sending windows wait for the next allowed window. Manually Paused campaigns remain paused.

Acceptance and scheduling of the next follow-up commit atomically. A normal SIGTERM lets Celery finish its current task. The supplied systemd drop-in signals the parent first and gives it five minutes to drain before forced termination. Stop beat first, then worker, then API during deployment.

A power failure or forced kill during SMTP submission is inherently ambiguous. After five minutes an abandoned sending job becomes uncertain and is not automatically retried. That conversation requires the queue resolution action after checking provider records; other queued recipients can continue. Restart does not automatically repair invalid credentials, paused mailboxes or failed template preparation. No duplicate-delivery guarantee is possible across an external SMTP server and a local database without provider idempotency.

## AWS commands

Assume the virtualenv is already activated. Back up the database using the existing procedure first. Preserve PostgreSQL 17, data, keys and .env.

```bash
set -euo pipefail
cd /var/www/echo
set -a
source .env
set +a

# Install graceful shutdown policy before stopping the current worker.
sudo mkdir -p /etc/systemd/system/echo-worker.service.d
sudo tee /etc/systemd/system/echo-worker.service.d/graceful.conf >/dev/null <<'EOF'
[Service]
KillSignal=SIGTERM
KillMode=mixed
TimeoutStopSec=300
EOF
sudo systemctl daemon-reload

touch .maintenance
sudo systemctl stop echo-beat.service
sudo systemctl stop echo-worker.service
sudo systemctl stop echo-api.service

git pull --ff-only origin main
python -m pip install -r backend/requirements.txt
python -m pip check
python backend/manage.py migrate --noinput
python backend/manage.py check --deploy --fail-level WARNING

sudo systemctl start echo-api.service echo-worker.service
curl --fail --silent --show-error --retry 10 --retry-all-errors --retry-delay 3 --max-time 15   -H 'Host: backend.echo.onesmarter.com' -H 'X-Forwarded-Proto: https'   http://127.0.0.1:18423/api/health/
sudo systemctl start echo-beat.service
rm -f .maintenance
curl --fail --silent --show-error https://backend.echo.onesmarter.com/api/health/
sudo systemctl --no-pager status echo-api.service echo-worker.service echo-beat.service
```

If a step fails, leave maintenance in place and inspect the error. Do not clear the queue, reset campaign statuses or flush Redis. Frontend deploys separately through Vercel. Verify one controlled alias test and inspect Sending Queue after the backend update.
