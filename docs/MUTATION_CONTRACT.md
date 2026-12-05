# Mutation contract

Collections in `/api/mutate/` contain upserts, not replacement snapshots. IDs identify existing rows. Required fields are still validated; optional **omitted** fields preserve existing values. Explicit `false`, empty strings, and permitted empty arrays express intentional edits. Ownership, role checks, transactions, and optimistic `ifMatch` preconditions remain enforced.

- Accounts: email required; new accounts also require role/password. Existing omitted role, active, name, mailbox assignments, and alert preferences are retained. Password blank/omitted means no change. Only active administrators receive alerts even if an old preference remains enabled.
- Senders: creation requires identity, servers, and password. Existing omitted connection/signature/limit/status fields are retained. A credential change requires a connection test; empty password retains the encrypted password.
- Groups: name required; omitted description is retained. Contact arrays are upserts keyed by normalized email, not replacements. Omitted contact names/company are retained on existing contacts. Dedicated removal endpoints perform deletion and audit it.
- Templates: name, subject, and text body required. Omitted optional design fields are retained; explicit empty HTML/CSS clears them.
- Campaigns: omitted fields retain existing values; launch/state rules apply independently. A supplied steps array replaces the sequence design, while sent-message history remains immutable. The removed `excludeRecent` option always normalizes false.
- Conversations: omitted unread/archived flags are retained.
- Draft: a supplied draft is an explicitly complete draft-document replacement, normalized with defaults. `null` clears it. Draft-only saves do not generate generic audit noise. This is not a partial patch of the draft document.

All responses use compact projections. Clients fetch contact/message details through paginated endpoints. Deletion is never inferred from an omitted item or an empty collection.
