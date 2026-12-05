# Tracking data decision — 2026-12-05

Owner: Ammar (workspace owner).
Decision supplied in this chat: **Keep data pending review.** No automatic deletion or retention period is authorized.

Image tracking and read-receipt requests remain off unless a campaign explicitly enables them. Do not enable either option on the owner's behalf. Existing timestamps are retained. `retention_report --older-than-days N` reports old image-load and read-receipt timestamps without changing them.

Legal basis, recipient notice/consent requirements, jurisdiction, and a retention/deletion period are pending owner legal review. This engineering record is not a legal determination and does not assert compliance. An approved retention policy is required before adding a scheduled destructive cleanup.
