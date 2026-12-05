# Campaign editing and send counts

Open a running, scheduled or paused campaign and select **Edit campaign**. Completed and archived campaigns cannot be resumed or edited; duplicate them as a new draft when new outreach is intended. Echo pauses the campaign before opening its sequence. Save changes, review the schedule, then resume separately. Existing recipients and sender assignments remain fixed after launch. Existing steps retain their position; new follow-ups can be appended.

The scheduling screen lists each email with **Times per recipient**, default 1 (range 1–10). The number is the total for that step over the campaign lifetime, not an additional count on every edit. A first email at 1 plus a follow-up at 1 means two messages per recipient. Without a follow-up, the default is one message. Repeats require a 1–90 day delay and still obey sending windows and mailbox limits.

Submitted messages retain their original content and unique recipient/step/occurrence identity. Edits only revise remaining work. Reducing a count cancels unsent occurrences; increasing it schedules the remaining difference. Reply, unsubscribe, bounce, and suppression handling continue to stop applicable recipients. An uncertain SMTP outcome is held rather than automatically resent. This prevents application-level duplicate scheduling; SMTP itself cannot guarantee exactly-once delivery after an ambiguous connection failure.

Campaigns complete once no queued, preparing, in-flight, or uncertain work remains. Completion does not mean every email was delivered: failed or stopped recipients retain their outcome.

Deployment requires migration 0004 before updated API/worker processes start. Existing sends become occurrence 1. Stop old workers during the schema upgrade. No recipient or correspondence deletion is required.

## Reusing recipients across campaigns

The former 30-day recent-contact exclusion has been removed. New campaigns can immediately reuse the same recipient groups and sending mailboxes, including recipients who replied to a previous campaign. Suppressed addresses remain excluded. Once-per-step/occurrence history remains scoped to each campaign; creating a new campaign does not reset or resend the old one. Legacy `excludeRecent` values are ignored for eligibility and normalized to false on save.

Duplicating a campaign creates a new draft ID, retains its audience, senders and message configuration, and clears the previous start time, revision and sending statistics. A new launch is still an explicit action.
