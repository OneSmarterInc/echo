# Bounce investigation and table controls

Click Bounce reported in a campaign chart or metric, or open the Bounces tab.
Search and category filters apply before pagination. Each report exposes its
message ID, recipient, sender, step, reported status and diagnostic when retained.

New matched delivery-status reports retain bounded plain-text evidence. Historical
bounce flags initially have no retained diagnostic. Recover report searches the sender INBOX for the original message ID and requires a matching final recipient. It inspects at most 20 matching messages, up to 5 MB each, without changing the sync cursor or marking mail read. Archived or deleted reports require a provider trace.
Classification is guidance based on reported status and text, not independent
proof of authentication failure or inbox placement. Submission failures remain
separate in Sending Queue.

Mark reviewed is owner-scoped, audited and idempotent. It does not retry a send,
resume a held enrollment, remove a suppression, or modify DNS. Settings actions
open sender configuration; provider diagnostics can be copied for investigation.

Tables use accessible sort buttons. Campaigns, senders, suppression, accounts,
recipients, groups, queue and bounce reports query before pagination. Test result
sorting and filtering are local because the entire bounded batch is loaded.
Actions columns are intentionally not sortable. Recipient delivery sorts by the
maximum stored delivery-state key across that recipient's messages.

Deployment: backend migration 0018_bounce_evidence must run before restarting API
and workers. Deploy backend before the frontend because new tables send the
X-Echo-Queries header; its CORS allowlist is included. No SMTP or DNS changes are
required. Existing campaign statuses and opt-outs are preserved.

Recovery runs on the Celery worker; restart API and worker for this update. No additional migration beyond 0018 is required. Recovery time is recorded separately from the original report receipt time, which remains unknown for older flags.


Update: migration 0019_bounce_recovery adds a durable recovery queue. The mailbox dispatcher automatically queues missing bounce diagnostics (including older flags), at most one active recovery per sender and ten sender dispatches per minute. Failed/not-found attempts stop until manually retried with Recover all or Recover report. Lost worker tasks surface a timeout after five minutes instead of retrying indefinitely. API and worker must both be updated and beat must run. No SMTP sends are performed by recovery.

Each investigation includes confirmed evidence, limits, cause-specific next steps and a copyable provider trace request. Exchange TRANSPORT.RULES.RejectMessage has a specific organization-rule explanation rather than a generic spam diagnosis. Recover all applies to the entire campaign, independent of table search and pagination.

Body fallback update: when Diagnostic-Code is absent, examine bounded report prose for explicit failure lines, excluding returned original messages, attachments, quoted sections, and ambiguous multi-recipient prose. Display the body source separately. Previously recovered status-only reports receive one automatic body-check pass. No new migration beyond 0019.
