# Echo operations runbook

Target assumption: Ubuntu with Docker Compose at `/opt/echo`, AWS S3/KMS for off-host backups. Adapt paths and topology before enabling services. These procedures have not been executed on a production host.

## Start and stop

From `/opt/echo`, run `docker compose up -d --build`. The migration service completes before API, worker and beat start; the proxy waits for API health. Check `docker compose ps` and `docker compose logs --tail=100 api worker beat`. Health checks report health; Docker does not automatically restart an unhealthy process.

For planned maintenance, stop the host monitor timer, pause campaigns, let in-flight SMTP jobs finish, then run `docker compose stop`. Never use `down -v` on production. Stopping mid-submission can leave uncertain jobs. Start the monitor timer again after startup verification. Keep the backup timer enabled unless maintenance prevents a consistent backup.

## Update and rollback

1. Record both repository commits and current image IDs. Run `docker compose exec -T api python manage.py check_campaign_states`; review every non-draft/no-enrollment row. The command never changes data.
2. Create and verify a backup with `/bin/bash deploy/backup.sh` using the protected operations environment, and preserve the matching credential keys separately.
3. Pause sending and stop worker/beat after in-flight sends settle. Build the reviewed release, run migrations, then start API/worker/beat/proxy. Inspect logs, health, login, queue and SMTP configuration without launching real campaigns automatically.
4. Roll back to recorded images only if compatible with applied migrations. Never reverse a migration or overwrite live data blindly. An incompatible schema rollback requires a reviewed restore and reconciliation of mail submitted since the backup.

## Monitoring and daily backup setup

See [operations setup](OPERATIONS_SETUP.md) for host systemd timers, SMTP settings, admin alert preferences and IAM. Alerts go to **ammar@onesmarter.com** plus active opted-in administrators. The monitor runs every five minutes independently of beat and checks container state, then the application report. Use the host timer instead of also installing duplicate cron jobs.

The backup timer runs daily at 02:00 UTC. Install `age` and AWS CLI. Store the age private recovery identity separately from `ECHO_CREDENTIAL_KEY`; only its public recipient is needed on the backup host. Local dumps need encrypted host storage and sufficient temporary disk. The script uploads only after a successful dump and encryption, and cleans temporary files on failure/success. S3 objects are age-encrypted plus SSE-KMS. Keep backups pending review; an N-day expiry is not configured because the owner has not authorized deletion. KMS, age and credential keys must remain recoverable for every retained backup.

## Restore into an isolated empty database

1. Record the scheduled backup's exact S3 key/version, date, release and expected counts. Download that version using AWS CLI and the restore IAM role. Do not run this drill against production.
2. Decrypt using `age --decrypt -i /secure/recovery/echo-backup.agekey -o /secure/drill/database.dump /secure/drill/database.dump.age`. Use a protected temporary directory on encrypted storage; remove both temporary files after verification.
3. Create an isolated PostgreSQL instance with no API/worker/beat, no mail-provider connectivity and no production ports. Restore with `pg_restore --exit-on-error --no-owner --no-acl -d <empty-drill-database> /secure/drill/database.dump` using protected connection configuration.
4. Verify schema, users, groups, correspondence, suppressions and relevant row counts against the backup-time inventory. Verify credential decryptability using the recovery keys without printing credentials or connecting to providers. Check the restored release's migration compatibility.
5. Record the object/version, restore duration, counts, reviewer and result in the release evidence. Destroy only the explicitly isolated drill environment after review.

The CI synthetic restore drill remains `scripts/qa_recovery.sh`. It does not substitute for restoring the actual scheduled off-host artifact.

## Lost key

If the mailbox encryption key is lost, database backups cannot decrypt mailbox passwords: recover the original key from the secret store or reconnect each mailbox. Do not claim rotation can recover an unknown key. If the age private key or KMS decrypt access is lost, restore that key/access before attempting recovery. Preserve old credential keys for old backups. See the rotation procedure in operations setup.

## Mailbox paused or disconnected

Review the safe error code and provider account/quota status. Correct the credentials or provider restriction, save and test both SMTP and IMAP in Sender accounts. Successful connection testing clears the breaker. The queued recipients are retained; do not clone the campaign to retry them. A genuine recipient address failure is separate from a mailbox fault.

## Uncertain message

Open Queue and review the uncertain item against the provider's submission logs. Only the owner/admin can resolve it. If sent, record the confirmed submission time and evidence note; Echo schedules the next eligible step. If not sent, record evidence and choose retry. Retrying without proof can send a duplicate. Suppressed/stopped recipients and archived/completed campaigns cannot be restarted by this action. A second resolution is rejected.

## Staging acceptance record

Stop beat in staging and record stop time and received alert time (must be within ten minutes); restore beat immediately after the drill. Repeat for worker failure. Check alerts arrive at the configured fallback and opted-in admins. Test alert-SMTP failure visibility in host logs. A total host/Docker/SMTP outage requires an external monitor.

Record a successful restore from the latest scheduled S3 object as described above. Neither live alert delivery nor this off-host restore is verified locally. Deployment needs host access, domain/proxy topology, dedicated alert SMTP secrets, S3 bucket/prefix, KMS/IAM policy, age recovery key custody and the approved backup retention decision.
