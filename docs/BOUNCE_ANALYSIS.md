# Bounce investigation and table controls

Click Bounce reported in a campaign chart or metric, or open the Bounces tab.
Search and category filters apply before pagination. Each report exposes its
message ID, recipient, sender, step, reported status and diagnostic when retained.

New matched delivery-status reports retain bounded plain-text evidence. Historical
bounce flags have no recoverable diagnostic; the UI explicitly shows this gap.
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
