#!/bin/bash
set -euo pipefail
umask 077
cd "${ECHO_ROOT:?Set ECHO_ROOT}"
: "${ECHO_BACKUP_S3_URI:?Set s3://bucket/prefix}"
: "${ECHO_BACKUP_KMS_KEY:?Set KMS key ARN}"
: "${ECHO_BACKUP_AGE_RECIPIENT:?Set separate age public recipient}"
[[ "$ECHO_BACKUP_S3_URI" == s3://* ]] || exit 2
for tool in docker age aws; do command -v "$tool" >/dev/null; done
# A complete dump is required before uploading. Private temp files are removed on exit.
task_dir=$(mktemp -d "${TMPDIR:-/tmp}/echo-backup.XXXXXXXX")
trap 'rm -f -- "$task_dir/database.dump" "$task_dir/database.dump.age"; rmdir -- "$task_dir"' EXIT
object="${ECHO_BACKUP_S3_URI%/}/echo-$(date -u +%Y%m%dT%H%M%SZ).dump.age"
docker compose exec -T db sh -c 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$task_dir/database.dump"
age -r "$ECHO_BACKUP_AGE_RECIPIENT" -o "$task_dir/database.dump.age" "$task_dir/database.dump"
rm -f -- "$task_dir/database.dump"
aws s3 cp "$task_dir/database.dump.age" "$object" --sse aws:kms --sse-kms-key-id "$ECHO_BACKUP_KMS_KEY" --only-show-errors
printf 'Uploaded encrypted backup: %s\n' "$object"
