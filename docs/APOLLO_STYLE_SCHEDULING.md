# Sending and delivery reporting

- New mailbox defaults: 50 attempts per rolling 24 hours, 6 per rolling hour, 600-second minimum gap. Existing daily caps are preserved; new hourly/gap defaults apply to existing mailboxes. Use the sender preset to set all three explicitly.
- Reservations are committed under the mailbox lock before network I/O. All campaigns, replies, and retries share the budget. Failed attempts conservatively consume capacity; uncertain submissions are never automatically resent. Historical last-attempt timestamps seed the migration ledger; older individual retry attempts cannot be reconstructed.
- Campaign spacing can be longer than the mailbox minimum; the stricter setting wins. Randomized pauses remain optional. No timing policy guarantees avoidance of provider blocks.
- Custom weekly time blocks override the simple weekday/window controls. Windows cannot overlap or cross midnight; use separate blocks on adjacent days. Times use the campaign timezone. Follow-up and repeat delays count selected sending days. Already queued follow-up due timestamps are preserved; newly scheduled follow-ups use the new rule.
- Queue next eligibility is an estimate, not a reserved appointment. Other work, provider errors, pauses, and account changes can delay it. It shows mailbox limits and the next selected sending window. Custom-window completion duration is not guessed from the simple window.
- Delivered — estimated means accepted messages minus reported bounces, including legacy bounced records. Late bounces reduce this number. Positive reports, replies, optional read receipts, and image loads remain separate evidence. Image loads do not prove human reading or inbox placement.
- Tracking from external recipients requires a public HTTPS tracking URL. Localhost supports only local checks. No MX changes are required.
- Sending history is preserved. Editing does not reset completed message slots. No automatic data retention cleanup is enabled.
