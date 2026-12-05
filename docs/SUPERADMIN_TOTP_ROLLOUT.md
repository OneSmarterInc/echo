# Save recovery, Super Admin and mandatory authenticator rollout

Deploy the matching backend and frontend release together after both GitHub checks pass. The existing account ammar@onesmarter.com is promoted in place: do not run create_echo_admin, replace its password, or recreate the database.

## Changes

- New-account temporary IDs no longer enter integer-ID conflict lookups.
- Incomplete schedules stay in the form with an error until valid. Other records can save.
- Account forms remain open until backend validation succeeds; corrections retain typed values.
- Autosaves use owner-scoped request receipts. Retrying an acknowledged but lost response does not apply a mutation twice. Genuine revision conflicts remain rejected. Unknown network outcomes must be resolved before dependent actions.
- Failed records have targeted discard/retry controls; pending edits remain visible.
- Super Admin manages all account roles. Admin manages User accounts only. Admin cannot edit or deactivate any Admin or Super Admin through Access, including itself. Own-password settings remain available. The last active Super Admin cannot be removed or demoted.
- Password verification creates a five-minute challenge, not workspace access. First login enrolls a time-based authenticator; later logins require its code or a single-use recovery code. Secrets are encrypted, recovery codes are hashed, attempts throttled and accepted codes cannot be replayed.
- Existing sessions without verified TOTP are blocked after deployment. A host reset invalidates existing sessions and pending setup challenges.

## Native Ubuntu/AWS update (no Docker)

Replace every placeholder first. Use the existing service account and the same environment loaded by the systemd services. Keep existing DJANGO_SECRET_KEY and ECHO_CREDENTIAL_KEY: changing them here would disrupt sessions and encrypted data. The environment file must be trusted and shell-compatible for the source command below. If systemd supplies credentials through another mechanism, use that mechanism instead.

Before beginning: verify a current encrypted database backup and the separately protected credential keys; schedule a maintenance window. Frontend and backend must roll out together because old frontend code cannot complete mandatory TOTP. Keep the maintenance page active until Vercel serves the matching release.

```bash
set -euo pipefail
ECHO_REPO=/REPLACE/backend-checkout
ECHO_VENV=/REPLACE/virtualenv
ECHO_ENV=/REPLACE/backend.env
ECHO_API_SERVICE=REPLACE-api.service
ECHO_WORKER_SERVICE=REPLACE-worker.service
ECHO_BEAT_SERVICE=REPLACE-beat.service
cd "$ECHO_REPO"
set -a
source "$ECHO_ENV"
set +a
sudo systemctl stop "$ECHO_BEAT_SERVICE" "$ECHO_WORKER_SERVICE" "$ECHO_API_SERVICE"
git pull --ff-only origin main
"$ECHO_VENV/bin/python" -m pip install -r backend/requirements.txt
"$ECHO_VENV/bin/python" -m pip check
"$ECHO_VENV/bin/python" backend/manage.py migrate --noinput
"$ECHO_VENV/bin/python" backend/manage.py promote_echo_superadmin --email ammar@onesmarter.com
"$ECHO_VENV/bin/python" backend/manage.py check --deploy --fail-level WARNING
sudo systemctl start "$ECHO_API_SERVICE" "$ECHO_WORKER_SERVICE" "$ECHO_BEAT_SERVICE"
sudo systemctl --no-pager --full status "$ECHO_API_SERVICE" "$ECHO_WORKER_SERVICE" "$ECHO_BEAT_SERVICE"
curl --fail --silent --show-error https://backend.echo.onesmarter.com/api/health/
```

If a step fails, leave maintenance enabled and diagnose before restarting. This adds migration 0011; it does not delete existing rows. Do not downgrade to a build that bypasses TOTP as an ordinary rollback. Restore only through the established tested recovery procedure, or forward-fix under maintenance.

After the matching frontend is deployed at https://echo.onesmarter.com, refresh the browser and sign in as Ammar with the existing password. Scan the displayed QR code (generated locally in the browser), or expand the manual setup key and add it to a TOTP authenticator (time-based, six digits, 30-second interval). Submit its code and save the eight recovery codes privately. Each recovery code works once. Keep server and phone clocks synchronized.

## Promotion only

With the existing environment loaded and migration applied, run from the backend repository root:

```bash
/REPLACE/virtualenv/bin/python backend/manage.py promote_echo_superadmin --email ammar@onesmarter.com
```

This command changes privileges on the existing account; it does not change its password, assignments, contacts or campaigns. It also activates the account if inactive.

## Lost authenticator

Prefer a saved recovery code. If none is available, a trusted host operator must verify the account owner's identity before running this command with the production environment loaded:

```bash
/REPLACE/virtualenv/bin/python backend/manage.py reset_echo_totp --email ammar@onesmarter.com --confirm-reset
```

The reset invalidates old verified sessions and pending enrollment, and requires password plus new authenticator setup. It does not reset the password. Ordinary Admins have no portal bypass for TOTP.

## Production acceptance

1. Confirm Ammar's existing account shows Super Admin; no duplicate account appears.
2. Verify password alone cannot read workspace data; finish enrollment and sign out/in with a fresh code.
3. Verify an Admin can edit a User but cannot edit/deactivate another Admin or Super Admin.
4. Submit an invalid new-account password: modal stays open with a field error. Correct it and save successfully.
5. Temporarily clear a schedule field: inline feedback appears, no invalid autosave. Correct it and reload after saving.
6. Verify a failed record does not prevent unrelated valid edits; Retry after a lost response does not duplicate a new account.
7. Check native service logs and browser network requests without logging passwords, setup secrets, recovery codes or session cookies.

## Data and operational tradeoffs

Authenticator secrets use the existing credential key ring; rotate_credentials now also rotates these secrets. Preserve old keys until rotation and verification are complete. A pending five-minute setup session may need to restart after removing an old key. Mutation receipts retain a keyed request digest, not plaintext request bodies or passwords, and follow the existing review-before-deletion policy. These controls have local synthetic verification; AWS/Vercel deployment and real production acceptance remain separate gates.
