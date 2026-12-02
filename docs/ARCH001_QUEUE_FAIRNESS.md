# ARCH-001 — Queue fairness follow-up

The original audit describes commit `4849ac7`. Commit `5e67afb` already moved
campaign state/time-window eligibility ahead of queue selection and exempted
manual replies from campaign windows. This follow-up preserves that fix and
replaces its unbounded candidate materialization with keyset batches of at most
100 rows, ordered by `(due_at, id)`.

## Behavior and compatibility

- Paused, archived and out-of-window outreach cannot occupy the candidate prefix
  ahead of eligible outreach or manual replies.
- Stopped, suppressed or unauthorized candidates retain their existing
  cancellation rules. The cursor advances past each batch so cancelled prefixes
  do not prevent reaching later eligible work. Equal due times use UUID order.
- Manual replies remain eligible independently of campaign status/time window
  and enrollment stop flag, while sender readiness, authorization, suppression,
  pacing and daily caps still apply.
- Existing sender locking, in-flight reservations, uncertain-outcome holds and
  final pre-submission checks remain unchanged. No migration is required.
- Archive semantics are preserved: archived outreach stays queued but is excluded
  from dispatch. This change does not introduce a new irreversible cancellation
  policy.

Each database page/materialized batch is bounded; the overall transaction can
still visit multiple batches to cancel invalid jobs. This avoids a fixed scan
budget that would recreate starvation, at the cost of longer transactions for
very large invalid prefixes. Campaign eligibility is still computed per mailbox;
this is not a redesign of all queue performance concerns.

## Regression coverage

`test_ineligible_backlog_does_not_starve_active_jobs` covers all 12 combinations:
paused/archived/out-of-window × 100/101 earlier jobs × active outreach/manual
reply. Each earlier job has its own realistic enrollment. It asserts one send
and preservation of blocked outreach.

`test_cancelled_prefix_advances_across_candidate_batches` covers 101 stopped
jobs and one eligible job with the same due time, asserts two LIMIT 100 queries,
101 cancellations and one submission.

The existing PostgreSQL concurrent-worker, daily-cap, pacing, in-flight,
uncertain-submission, authorization and follow-up tests are also retained.

## Verification

- Full backend suite on isolated PostgreSQL 17: **33 passed**, 22.000 seconds,
  including the two-worker reservation test; no skips. Cache was explicitly
  local-memory, so this run does not claim Redis integration verification.
- Focused SQLite run: both queue regression methods passed, including the 12
  eligibility combinations and equal-due-time batch traversal.
- `git diff --check` passed. No schema change.
- [PostgreSQL test output](audit/evidence/arch001-postgres-tests.txt).
- Reproduction: in a disposable PostgreSQL test environment with configured
  Django keys/cache, run `python backend/manage.py test mailroom --noinput
  --verbosity 2`. Do not point tests at production configuration.

The temporary loopback-only cluster was stopped after the suite. Initial test
harness setup encountered Windows Unicode-path and sandbox socket restrictions;
the successful run used a temporary ASCII path and authorized local sockets.
A PowerShell startup wait was corrected to wait for pg_ctl only, not the server
process lifetime. These were test-harness issues, not application failures.

No provider mail, production database changes, deployment or Git push is part of
this follow-up.
