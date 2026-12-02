# ARCH-002 — Preserve pending edits and reject stale writes

## Implemented locally

The original audit describes an older revision. The existing single-tab merge
fix is retained and extended with request-generation guards, explicit failed-save
state, serialized logout, session recovery and per-record content preconditions.

- Refresh, mutation and dedicated-operation responses reconcile against changes
  made during the request. Responses belonging to an invalidated lifecycle cannot
  repopulate the workspace. A conflict does not silently adopt a newer token and
  overwrite the other client's edit.
- Failed writes retain local input in memory. Automatic saves pause after failure;
  Retry saving uses the original preconditions. Explicit Discard changes confirms
  intent and reloads the latest server state rather than an outdated baseline.
- Logout refuses to overlap an existing request; once started it blocks new edits,
  refreshes and commands, flushes pending work, clears refs/timers, and renews the
  CSRF token before showing login. No password or draft is persisted to storage.
- A confirmed expired session returns to sign-in while retaining pending edits.
  Recovery is restricted to the original account; successful reauthentication
  reconciles with current server state and preserves conflicts for review.
- Invalid successful JSON snapshots and non-JSON proxy responses raise a controlled
  error before they can replace the workspace. This is a structural envelope check,
  not comprehensive validation of every nested response field.

## Cross-client contract

Snapshots add `revisions`, an opaque map keyed by `draft` or `field:record-id`
(suppression uses email). Updated frontend mutations send an `ifMatch` entry for
every changed record; `null` means the record did not exist in the baseline.

The server compares preconditions under the existing mutation transaction/user
locks, before any writes, and returns HTTP 409 if the record has changed. An
incomplete precondition map returns 400. The response snapshot is produced while
those locks are still held. A conflicting patch writes nothing, including other
records in the same patch. Existing ownership/admin checks remain authoritative.

Tokens are keyed hashes of editable content from the snapshot, rather than new
integer revision columns. Sender/account token generation also includes secret
versions without exposing password hashes or encrypted credentials. Polling-only
fields such as sent counters, sync time and errors are excluded. Sorting makes
unordered contact and sender-membership lists stable. Different records may be
edited independently. Two concurrent clients editing the same record were tested
against PostgreSQL: one succeeded, one received 409.

### Trade-offs and rollout

- No schema migration is required. Deploy backend first, then frontend. Rollback
  does not require data/schema restoration.
- For backward compatibility, old clients may omit `ifMatch`, and the new client
  works without tokens against an old backend. **Those legacy combinations do not
  receive cross-client conflict protection.** After upgrading all consumers,
  requiring preconditions can be a separately approved breaking API change.
- Content tokens detect changed content, not an audit sequence of every intervening
  edit; a change reverted to identical content has the same token.
- Protected mutation checks currently build a scoped snapshot under existing
  broad mutation locks. This adds work; scoped record queries and pagination remain
  separate performance improvements. No new state framework was introduced.
- The contract protects `/api/mutate/` edits, not arbitrary database/admin scripts
  or every external worker transition. Dedicated reply commands retain their
  existing idempotency/permissions. No distributed/offline collaboration is claimed.
- A conflict intentionally preserves the local edit instead of auto-merging
  competing edits to the same record. The user can copy the text before choosing
  Discard changes/reload. Retry alone cannot force a stale overwrite.

## Verification

- **38 backend tests passed** on isolated PostgreSQL 17, 66.552 seconds, including
  simultaneous-tab preconditions, patch atomicity, unrelated-record edits, legacy
  compatibility, creation collision and hidden secret-version changes.
- Cache in that run was local-memory: no new Redis integration claim.
- **22 frontend tests passed** (Vitest; component tests use jsdom): refresh/edit,
  save/edit, operation/edit, network failure/retry, conflict retention, current-state
  discard, logout serialization, same-account session recovery and invalid responses.
- TypeScript/Vite production build and diff checks passed.
- PostgreSQL output: [test evidence](audit/evidence/arch002-postgres-tests.txt).
- Full browser testing across two actual tabs and the deployed domain/cookie chain
  was not performed in this follow-up. Concurrent server clients and actual React
  component tests are distinct evidence from browser/production verification.

Reproduce with `npm test` and `npm run build` in the frontend repository, and
`python backend/manage.py test mailroom --noinput --verbosity 2` using a disposable
PostgreSQL environment and test-only configuration. Do not source production keys.

The temporary PostgreSQL server was stopped. No provider mail, production data
changes, commit, push or deployment was performed. ARCH-001 working changes were
preserved.
