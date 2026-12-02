# Delivery evidence

Echo keeps SMTP submission acceptance separate from delivery evidence. Campaign and workspace counters expose deliveryReported and bounceReported, without promoting an unauthenticated report into verified delivery. Reports are matched using original Message-ID, recipient address and sender mailbox. Replies remain a separate recipient-level signal.

Campaign > Recipients shows each email step/occurrence, submission timestamp, delivery status and submission error. Refresh status reloads the current evidence. Campaign analytics, charts and CSV reports use the report counters. Provider reports are not proof a human read the message.

On 2026-12-02, a read-only capability check of the configured smtp.ionos.com connection returned DSN support false. No extra message was sent during this check. This connection cannot request success delivery-status notifications. Existing inbox synchronization can still ingest matching reports that arrive. Absence of a bounce is not delivery confirmation. Recipient replies or explicit recipient acknowledgement provide an alternative signal; Echo does not currently implement an acknowledgement link or universal read tracking.
