# Production operations setup — not activated locally

## Alert ownership and configuration

Responsible person: Ammar. Confirmed fallback: **ammar@onesmarter.com**. Set `ECHO_ALERT_RECIPIENTS=ammar@onesmarter.com` in the application environment. Active administrators with **Receive operational alerts** checked also receive email. Demoted/inactive users are excluded. No campaign sender is borrowed for alerts.

Configure `ECHO_ALERT_SMTP_HOST`, `ECHO_ALERT_SMTP_PORT`, `ECHO_ALERT_SMTP_USER`, `ECHO_ALERT_SMTP_PASSWORD`, and `ECHO_ALERT_FROM` through deployment secrets. Port 587 uses STARTTLS; for implicit TLS set `ECHO_ALERT_SMTP_SSL=1` and port 465. This is a separate operational mailbox configuration. Test delivery to the configured recipients after deployment. The monitor emails each failing five-minute check; persistent faults can produce repeated alerts.

## Health, startup, and host timers

Compose has API, worker, and beat heartbeat health checks. The proxy waits for a healthy API. API/worker/beat wait for the one-shot migration service to finish. Database constraints abort on unknown status data; inspect and correct it deliberately, never silently coerce it.

Install the repository at `/opt/echo`, or adjust the unit paths. Copy `deploy/operations.env.example` to `/etc/echo/operations.env` with root ownership and mode 0600. Fill actual values. Install the `deploy/echo-*.service` and `.timer` files under `/etc/systemd/system`; run `systemctl daemon-reload`, then enable/start `echo-monitor.timer` and `echo-backup.timer` only after acceptance checks. Monitor runs every five minutes independent of beat. If a container is stopped/unhealthy it invokes the operational alert command through a one-shot API container. A backup failure triggers the backup-alert unit. Check failures in the host journal. Docker health does not itself restart unhealthy containers.

A lost host, Docker outage, or alert SMTP outage still needs an **external** monitor; a host cannot reliably report its own total loss. Configure AWS/host monitoring after the deployment target is known.

## Backups and release acceptance

Daily backup creates a private temporary PostgreSQL dump, encrypts it locally with age, and uploads the encrypted artifact over TLS to S3 with additional SSE-KMS. Temporary files are removed on exit. Install age and AWS CLI; set `ECHO_BACKUP_S3_URI`, `ECHO_BACKUP_KMS_KEY`, and `ECHO_BACKUP_AGE_RECIPIENT` (public recipient only). Keep the separate age private identity in the recovery secret store, never reuse the mailbox credential key. Provision encrypted host storage for temporary dump files. Retention remains review-only: no lifecycle deletion is enabled until the owner approves a period. Use an instance IAM role with the required S3/KMS permissions. Configure bucket versioning, retention, public-access blocking, and restricted restore access. No backup destination or IAM policy has been provisioned by this change.

For every release, run `scripts/qa_recovery.sh` for the isolated synthetic restore/Redis recovery drill. Before production sign-off, restore the latest **actual off-host** backup into a separate empty database, verify correspondence/suppressions/counts, and record the S3 object version and result. Never restore over the live database for a drill.

Stop beat in staging and verify an email reaches the owner within ten minutes. Stop the worker for ten minutes, restart it, and inspect discarded expired scheduler tasks versus executed tasks. These real-duration/provider acceptance checks remain deployment gates; unit tests check task expiry configuration and alert routing only.

## Key rotation

`ECHO_CREDENTIAL_KEY` accepts comma-separated Fernet keys, newest first. Stage `B,A` on every API/worker/management process; keep both keys available during rollout. Run `python manage.py rotate_credentials --dry-run`, then `python manage.py rotate_credentials`. Rotation is transactional and rolls back on an unreadable credential. Verify decrypting with B only in a controlled check before removing A everywhere. Keep old backup recovery keys in a secure recovery store; old backups may still require A. Never put key values on a command line or in logs.

## Compatibility

All state and write responses are compact even without `X-Echo-Compact`. Current frontend `src/api.ts` supplies that header and uses paginated contact/message reads. Old scripts expecting embedded contact history must use the paginated detail/export endpoints. The default path cannot opt back into a full snapshot. Optional account/sender update fields preserve omitted values; explicit empty values remain intentional edits. New accounts require role/password; creation requirements differ deliberately from updates.
