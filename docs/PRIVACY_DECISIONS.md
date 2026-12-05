# Tracking and read-receipt decision

Date: 2026-12-05. Accountable owner: Ammar.

Owner instruction: **Keep data pending review.** Both image tracking and read-receipt requests remain off by default. Existing per-recipient timestamps are retained. No retention period or automatic deletion has been approved.

Legal basis, recipient countries, notice/consent requirements and a retention period remain **pending owner legal review**. This record does not establish a legal basis or assert compliance. The owner must obtain advice for the actual recipient jurisdictions and record the approved basis and period here before policy closure.

`python manage.py retention_report --older-than-days 365` reports both `imageLoadTimestamps` and `readReceiptTimestamps`. The number is a review cutoff, not a deletion policy. The command makes no changes.

See [the original decision record](TRACKING_DECISION.md). P2-011 engineering documentation is complete; its legal-review and approved-period dependencies remain open.
