# Campaign editing and send counts

Open a campaign and select **Edit campaign**. Echo pauses the campaign before opening its sequence. Save changes, review the schedule, then resume separately. Existing recipients and sender assignments remain fixed after launch. Existing steps retain their position; new follow-ups can be appended.

The scheduling screen lists each email with **Times per recipient**, default 1 (range 1–10). The number is the total for that step over the campaign lifetime, not an additional count on every edit. A first email at 1 plus a follow-up at 1 means two messages per recipient. Without a follow-up, the default is one message. Repeats require a 1–90 day delay and still obey sending windows and mailbox limits.

Submitted messages retain their original content and unique recipient/step/occurrence identity. Edits only revise remaining work. Reducing a count cancels unsent occurrences; increasing it schedules the remaining difference. Reply, unsubscribe, bounce, and suppression handling continue to stop applicable recipients. An uncertain SMTP outcome is held rather than automatically resent. This prevents application-level duplicate scheduling; SMTP itself cannot guarantee exactly-once delivery after an ambiguous connection failure.

Campaigns complete once no queued, preparing, in-flight, or uncertain work remains. Completion does not mean every email was delivered: failed or stopped recipients retain their outcome.

Deployment requires migration 0004 before updated API/worker processes start. Existing sends become occurrence 1. Stop old workers during the schema upgrade. No recipient or correspondence deletion is required.
