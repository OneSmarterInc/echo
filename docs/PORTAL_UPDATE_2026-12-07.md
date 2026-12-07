# Echo portal update — 7 December 2026

## Changes

- Sending queue: dedicated bounded API, full-result search by recipient/campaign/sender, status filtering, column sorting, 25/50/100 rows, local time zone, clearer statuses. Scheduled time is an eligibility time, not a promise that all rows send simultaneously.
- Page navigation uses a read path, without flushing changes or showing a save indicator. Concurrent saves and stale responses remain reconciled. Groups retain visible rows while refreshing and no longer reload for unrelated save-state changes.
- New frontend workspace projection avoids queue and dashboard analytics on every poll/save. Legacy clients retain their old response. Hidden tabs stop background workspace/dashboard polling; overlapping dashboard reads are prevented.
- Already-paused campaigns open directly. Status-only pause requests no longer rebuild recipients. Capacity-only edits skip outbound-content rebuilds. Content, audience, and schedule changes retain safe transactional replanning.
- Existing follow-ups can be removed. Their internal step positions and sent records remain immutable; unsent jobs are cancelled, and removed steps are skipped. Original sender identity for launched recipients remains protected. Completed sends are never rewritten or resent by an edit.
- Campaign step 3 owns presets, daily allowances, and automatic pacing. New campaigns use automatic pacing; existing campaigns keep their previous behavior until enabled. Daily allowances remain per sender, per campaign, per step, on a rolling 24-hour basis. Example: 100 messages over 09:00–17:00 gives 288 seconds between messages of each step. Different steps/campaigns still share the physical mailbox and its short safety spacing. Custom-day windows use that day's combined window duration.
- Step 4 tests sends each active step once to up to five comma-separated addresses through one selected ready mailbox. A separate durable database ledger keeps progress, errors, and uncertain submissions. A failed or uncertain item stops the batch. No automatic retry of ambiguous SMTP submissions. Test jobs are processed sequentially by periodic Celery dispatch; beat and worker must be running.
- Preview sends use the original campaign subjects without a test prefix, sender signatures are included, missing personalization fields stay blank, image tracking is omitted. A small Unsubscribe link opens the same confirmation page in preview mode; its POST never changes preferences or creates a suppression. Tests do not create campaign recipients, reservations, or analytics. SMTP providers still count real traffic under their own limits.
- Email preview expands toward the left and collapses back.

## Local performance evidence

Disposable PostgreSQL 17 dataset; three samples per measurement, not AWS or production timings. The same post-change run compared compatible full-workspace reads with the new frontend projection:

| Historical messages and contacts | Compatible response p95 | Frontend projection p95 |
| --- | ---: | ---: |
| 1,000 | 146.85 ms | 29.78 ms |
| 10,000 | 120.89 ms | 55.08 ms |
| 50,000 | 491.66 ms | 217.19 ms |

Query count: 35 versus 29. At 50,000 messages this is about 56% less request time. The previous baseline run measured 526.52 ms. These small synthetic samples demonstrate local improvement, not an SLA. Actual AWS latency, database load, network path, and provider response times still require deployment observation.

## Validation

218 backend tests; 67 frontend unit tests; 15 browser contract tests; two live-API browser tests; three production-header/security browser tests. Production build, lint, migration consistency and formatting checks pass locally. SMTP calls in tests are mocked.

## AWS update

Keep the existing PostgreSQL 17 cluster, data and keys. Take your normal database backup first. Backend checkout: `/var/www/echo`; assume its virtualenv is activated. Deploy backend before the new frontend. Migration 0015 adds the separate test-batch table. No new environment variables are required. Restart all three application services so Celery registers the test task.

```bash
set -euo pipefail
cd /var/www/echo
set -a
source .env
set +a

touch /var/www/echo/.maintenance
sudo systemctl stop echo-beat.service echo-worker.service echo-api.service

git pull --ff-only origin main
python -m pip install -r backend/requirements.txt
python -m pip check
python backend/manage.py migrate --noinput
python backend/manage.py check --deploy --fail-level WARNING

sudo systemctl start echo-api.service echo-worker.service echo-beat.service
curl --fail --silent --show-error \
  --retry 10 --retry-all-errors --retry-delay 3 --max-time 10 \
  -H 'Host: backend.echo.onesmarter.com' \
  -H 'X-Forwarded-Proto: https' \
  http://127.0.0.1:18423/api/health/
rm -f /var/www/echo/.maintenance
curl --fail --silent --show-error https://backend.echo.onesmarter.com/api/health/
sudo systemctl --no-pager status echo-api.service echo-worker.service echo-beat.service
```

If a command fails before health passes, keep maintenance enabled and inspect the error. Do not reset the database or rotate credentials. Verify one controlled sequence test after deployment; local tests use mocked SMTP and never send real messages.

## Scheduling shortcut and unsubscribe preview

The Start time field has a repeatable button that fills the current wall-clock date and time in the selected campaign time zone. It uses the device clock and handles daylight saving and date rollover.

Preview unsubscribe links use separately signed tokens and a read-only GET/POST route. Real unsubscribe links continue to suppress the address across the portal, stop enrollments, and cancel queued/preparing/prepared jobs. Preview sends recheck suppression before SMTP submission. Already submitted messages cannot be recalled. No new migration or environment variable is required.

## Automatic pacing summary correction

Campaign details now use automatic spacing when autoSpacing is enabled, rather than displaying the retained manual interval. A 09:00–17:00 window with 100 emails per sender per step gives approximately 288 seconds. Custom windows with different daily durations show a range. Manual and randomized pacing remain unchanged when automatic spacing is disabled. Backend regression coverage confirms a stale 600-second manual value does not override automatic step pacing. No backend runtime, migration, or environment change is required for this display correction.

## Faster paused-campaign saves and individual test sends

Text/design edits update only pending jobs for affected steps, retaining their IDs and due dates; HTML rendering uses the existing background preparation worker. Renames and capacity-only changes avoid rewriting active jobs. New audience members are selected by SQL exclusion rather than materializing all existing addresses. Identity updates use bounded bulk writes, while already-started conversations retain their saved identities. Structural sequence or schedule edits still recalculate eligible jobs synchronously; this is not a claim that every possible edit is constant-time.

An unchanged historical start time is accepted by audience preview only for an authorized existing campaign with enrollments. A newly selected past start remains invalid. Save buttons show a local busy state and prevent repeated submissions while saving.

Test screen now includes Send first email only and a button for each active follow-up. Single tests retain original sequence labels, sender identity, suppression checks, safe unsubscribe previews, and stay outside campaign quotas/analytics. The dedicated /api/campaign-tests/single/ route prevents a frontend deployed ahead of the backend from accidentally sending all steps. Existing full-sequence behavior is unchanged. Backend must be deployed before using the new controls.

Local synthetic PostgreSQL 17 check: a content edit for 1,257 recipients used 23 queries and took 0.787 seconds. This excludes HTTP/network latency and is not an AWS performance measurement. No new migrations or environment variables.

Validation for campaign-save/individual-test update: 244 backend tests, 79 frontend unit tests, 17 existing browser tests plus the new mobile individual-send regression passed. Frontend build and lint passed. SMTP is mocked in these tests; no production recipients were contacted.
