# Critical journey fixes — 2026-12-02

Later local follow-up: [ARCH-002 edit concurrency](ARCH002_EDIT_CONCURRENCY.md)
adds token-aware cross-client conflict protection and lifecycle safeguards;
the original verification and limitations below describe the earlier patch.

## Implemented

- SEC-001: Login attempt counters apply to authenticated and anonymous callers, with atomic shared-cache budgets for both normalized target account and remote peer address. Spoofed forwarding headers cannot reset the budget.
- SEC-002: Only administrators can manually add global suppressions. Normal users see only suppressions matching their owned contacts or campaign recipients, with a generic reason. Recipient opt-outs and internal global enforcement remain active.
- SEC-003: After SMTP connection, reload account activity, administrator role and mailbox assignment before submission. Revoked jobs are cancelled. There remains an unavoidable interval between the final check and SMTP submission; already submitted mail cannot be recalled.
- SEC-004: Downloaded HTML now uses the same sanitized document and restrictive CSP as the sandboxed preview. Export intentionally omits active links and remote images. Actual outbound email still uses server sanitization/inlining for email-client compatibility.
- ARCH-001: Select eligible campaigns before scanning the queue; paused, archived and outside-window jobs cannot hide active jobs after a 100-row prefix. Preserve per-mailbox locks, pacing, daily limits and held uncertain outcomes.
- Save/recovery: Serialize refresh/operations with writes and merge edits made during requests. Failed writes preserve input, with Retry saving, explicit Discard changes, and a browser unload warning. Secrets are never persisted to browser storage. These fixes cover a single tab; simultaneous editing in independent tabs still lacks revision-conflict detection.
- Imports: Validate nested input before writes and bulk-upsert normalized, deduplicated contacts in batches. Enforce the cumulative 50,000-contact group cap. Imports remain synchronous.
- Groups: Owner/admin deletion endpoint and UI preserve enrolled campaign history and global suppressions. Repeated deletion is idempotent.
- Delivery reports: A matched Message-ID and recipient are correlation, not proof of origin. Unauthenticated delivery/bounce reports are now marked for review in the queue, never counted as confirmed and never used alone to globally suppress an address. A matched bounce report holds follow-ups in that conversation pending review without blocking other campaigns globally. Existing historical confirmed/bounced values are not rewritten by this release.
- Inbox polling: Failed metadata retrieval no longer silently advances the cursor; oversized messages remain bounded and generate a metadata-only warning.
- Visibility/accessibility: Keep server-authorized drafts visible even with no assigned sender; name shared dialogs programmatically.

## Verification

- PostgreSQL backend suite: 32 tests passed, including simultaneous workers, atomic throttle contention, connection-window deactivation/demotion/unassignment, backlog eligibility, group deletion, input validation and secure-cookie login/logout.
- Frontend: 11 tests passed, including actual React delayed refresh, failed-save retry and edit-during-operation cases, plus inert HTML export assertions.
- TypeScript/Vite production build and Docker builds passed.
- Local Edge smoke check: real login, all primary screens and administrator Access opened without runtime errors. A hostile HTML export neither executed a script nor made an external request. Restarted Celery worker responded to ping.
- No database migration required. No real provider mail sent during tests.

## Remaining release gates and scope

Actual IONOS/PrivateEmail connection, live reply/bounce handling, and the final Vercel/AWS HTTPS/cookie/proxy chain require configured deployment/provider access and an authorized test recipient. The local cookie test simulates a trusted HTTPS proxy; it does not certify a future deployed chain. Login IP budgets currently use the direct peer: behind a proxy this may group clients. Configure trusted edge rate limits before public deployment; do not blindly trust client forwarding headers.

No SMTP/IMAP design can universally establish inbox placement. Reports requiring manual review are a deliberate security tradeoff until provider authenticity can be established.

The wider audit's pagination/asynchronous import redesign, inbound synchronization leases/quarantine, token-log redaction across deployed sinks, retention/restore drills and cross-tab record revisions remain separate work. This patch does not certify every item in that wider audit as closed. Existing source audit documents are retained unchanged.
