# Delivery evidence

Echo keeps SMTP submission acceptance separate from delivery evidence. Campaign and workspace counters expose deliveryReported and bounceReported, without promoting an unauthenticated report into verified delivery. Reports are matched using original Message-ID, recipient address and sender mailbox. Replies remain a separate recipient-level signal.

Campaign > Recipients shows each email step/occurrence, submission timestamp, delivery status and submission error. Refresh status reloads the current evidence. Campaign analytics, charts and CSV reports use the report counters. Provider reports are not proof a human read the message.

On 2026-12-02, a read-only capability check of the configured smtp.ionos.com connection returned DSN support false. No extra message was sent during this check. This connection cannot request success delivery-status notifications. Existing inbox synchronization can still ingest matching reports that arrive. Absence of a bounce is not delivery confirmation. Recipient replies or explicit recipient acknowledgement provide an alternative signal; Echo does not currently implement an acknowledgement link or universal read tracking.

## Optional standard read receipts

Enable **Request read receipt** in Review & Schedule for future campaign sends. Echo adds the RFC 8098 Disposition-Notification-To header, addressed to the sending mailbox. This works independently of SMTP DSN support and needs no new public endpoint or MX record. It does not retroactively change a sent message or resend it. Portal replies do not request receipts automatically.

The worker records the opt-in on each message before SMTP submission. The IMAP parser matches a displayed receipt by original message ID, final recipient, and sender mailbox, and records its first observation time. Duplicate receipts do not increment counts. Unrequested, unknown, wrong-recipient, and non-displayed receipts are ignored. A receipt is a reported observation, not authenticated proof of human reading. It neither changes delivery status nor stops follow-ups. Campaign analytics show Read receipts; Recipients shows the receipt observation time for the individual email.

Recipient apps may decline, suppress, or not implement receipts. There is no guaranteed automatic confirmation with ordinary IONOS SMTP. A recipient-controlled acknowledgement link is a separate possible feature; it is not implemented here.
