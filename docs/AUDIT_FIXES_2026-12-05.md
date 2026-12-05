# OPS-101 and QA-101 through QA-104

- CI runs formatting after tests and deployment checks, even when a previous check fails (unless cancelled). Formatting still fails the job. Ruff remains pinned to 0.17.6.
- Campaign state transitions live in `mailroom/campaign_states.py`. An unlaunched campaign may only be Draft, Running, or Scheduled; the latter two must pass launch validation and create enrollment/jobs. Legacy empty Paused/Archived records cannot bypass launch. Existing submitted history is unchanged.
- For existing accounts and senders, omitted optional fields retain their stored values. Explicit false, empty signature strings, and empty assignment arrays still apply. New accounts require a role and password; new assignments default to empty. Last-active-admin protection remains enforced when removing an active administrator.
- Contact names and companies normalize control characters and whitespace on import. Historical contact names use the same safe first-name helper for launch, preparation, and edits.
- MIME construction and serialization happen before SMTP connection. Construction failures are permanent with a specific error; they do not retry or open SMTP. Permission/suppression checks after connecting remain intact.
- Verification uses isolated PostgreSQL/Redis and synthetic mail transport. No real messages are sent by the regression suite. Hosted CI requires a separate push and observation.
