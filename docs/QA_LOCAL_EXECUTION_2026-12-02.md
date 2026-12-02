# Local risk-based QA execution — 2026-12-02

The local checks below were executed with synthetic identities and disposable
databases. This is an execution report, not a claim that all sixteen QA cases or
release acceptance are complete. Audience, scheduling, pagination, retention,
and IMAP implementation belong to the other active chat, as requested by the
user. This run preserved that work and tested a frozen copy to avoid moving code
during database tests.

## Results

| Check | Observed result |
| --- | --- |
| Complete Django suite in the frozen snapshot | **62 passed**, 15.182 seconds, PostgreSQL 17.12 / Redis 7.4.12 / Linux |
| Frontend unit/component/API suite | **22 passed** |
| Chromium API-fixture journeys | **9 passed**, 19.3 seconds |
| Two real browser tabs → actual API → PostgreSQL | **1 passed**, 8.7 seconds |
| Gunicorn / Nginx / Caddy token redaction | Passed, including encoded URLs, Referer, and controlled upstream failure |
| Frontend lint / TypeScript / production build | Passed at the recorded check |
| Formatting of this run's test/config additions | Passed |
| Whole frontend formatting | Passed on final recheck after integration-owner cleanup |
| Migration drift in frozen snapshot | Passed, using actual 0002/0003 migrations; no invented test-only schema |
| Coverage percentage / hosted CI / deployment | Not measured / not executed / not performed |

The first Linux snapshot ran 61 tests with two failures: missing IMAP body data
advanced the cursor, and one malformed message blocked later UIDs. After the
other chat restored its polling implementation and preserved the test seams,
both regressions passed. The final suite also includes a new maximum-length
reply-subject regression, hence 62 tests. Later tests added by the other chat are
not included in this count.

## Confirmed defects fixed by this QA run

1. **Reply request types:** the reply endpoint accepted objects as body text and
   failed on non-object payloads. `ReplySerializer` now validates UUID and bounded
   text before the transaction. Invalid requests return 400 without creating a job.
2. **Reply subject length:** prefixing a valid 998-character incoming subject
   produced a 1,002-character outgoing subject. The regression reproduced that
   overflow. The generated reply subject is now capped at the existing 998-character
   database limit; the message body is unchanged.
3. **Login cache outage:** Redis connection errors escaped the login throttle.
   Login now fails closed with a generic 503, retaining the original cache error
   outside the response. The test uses an injected infrastructure marker and
   verifies that it is not disclosed.
4. **Window expiry during SMTP connection:** a job could be reserved inside its
   allowed window and submitted after the window closed. The final pre-submission
   check now returns outreach to queued state. Manual replies retain their existing
   time-window semantics. No provider submission occurs in the regression.
5. **Dialog focus restoration:** Escape removed the modal without returning focus
   to its opening control. Dialog cleanup explicitly restores that focus. The
   regression failed at desktop widths before the fix and passes at all tested widths.

The earlier overlapping IMAP prototype was removed. The integrated lease,
quarantine, and task changes are the other chat's implementation, not a second
competing implementation from this run. No source files were committed or pushed.

## QA matrix: evidence and remaining scope

| Plan case | Local evidence | Remaining scope |
| --- | --- | --- |
| QA-01 Fairness/reservations | PostgreSQL blocked-prefix, spacing/cap, suppression, uncertain-submission, concurrent-worker regressions passed | Actual worker kill/restart and all UTC rollover combinations |
| QA-02 Async durability | Component ordering/retry/logout tests; **real two-tab 409 conflict**, retained second-tab input, discard/reload and logout passed | Hard browser-close recovery and the complete network-error matrix in real browsers |
| QA-03 Login/session | Real Redis counter contention; authenticated/anonymous limits; CSRF/session tests; controlled cache exception returns 503 | Actual proxy IP-budget policy and a live Redis stop/recovery drill |
| QA-04 Ownership/suppression | Current scoped disclosure/write denials and unsubscribe behavior passed | Product approval of suppression/history policy; broader endpoint matrix |
| QA-05 Revocation | Connection-hook deactivation/demotion/unassignment checks; new final-window check passed | Every sender-pause/submission interleaving and process interruption |
| QA-06 HTML/export | Hostile exported HTML executed no marker and attempted no external request; existing rendering tests passed | Mail-client rendering, all signature/template immutability combinations |
| QA-07 Logging | Linux logging tests plus actual Gunicorn/Nginx/Caddy path redaction under upstream failure passed | Cloud collectors, APM, all credential/body failure markers, staging retention |
| QA-08 Schemas | Nested type/boundary matrix plus reply shape/subject-limit tests passed | Exhaustive fuzzing and every proxy request-size boundary |
| QA-09 Gates | Local suites/build/type/lint ran; desired-behavior negative controls reproduced defects | Hosted CI and required-check configuration; complete fake-mail browser journey |
| QA-10 Scale | Measured legacy and compact projections at 1k/10k/50k contacts | Capacity targets, EXPLAIN/launch/import/resume/concurrent-mutation benchmarks and representative history |
| QA-11 Audience/time | Server preview excludes recent contact without exposing timestamp; selected-zone and DST ambiguity/gap tests passed | Full browser launch parity and duplicate-launch/recovery matrix; implementation owned by other chat |
| QA-12 Lifecycle/recovery | No destructive action performed | Approved policy, restore/key recovery, retention execution and lost-admin drill |
| QA-13 Draft visibility | Ordinary user's senderless owned draft remains visible in API | Full browser revocation/history-navigation matrix |
| QA-14 Accessibility | Keyboard focus entry/Escape/return and viewport containment at 360/390/768/1366/1920; 360px screenshot visually inspected | Screen reader, criterion-level contrast, 200/400% zoom, all forms and unsaved-form navigation; no WCAG conformance claim |
| QA-15 IMAP | Missing size/body retry, poison-message progress, 100-UID bound and UIDVALIDITY reset passed in final snapshot | Full MIME/DSN/lease-expiry/slow-mailbox concurrency matrix; implementation owned by other chat |
| QA-16 Release/operations | Isolated database migrations and proxy health/redaction checks | Authorized staging, HTTPS/domain chain, alerts, restore/rollback, scheduler uniqueness and explicitly approved provider mail |

## Snapshot measurements

Single admin and one recipient group, no campaign history. Three sequential
samples per projection; p95 is the nearest-rank maximum of just three samples,
not a statistically robust production latency estimate. Timings include ORM
projection and JSON serialization, excluding HTTP transport. Peak RSS is a
process-wide high-water mark and cannot attribute memory to one projection.

| Contacts | Projection | Bytes | Queries | Median ms | p95 ms |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1,000 | Legacy | 104,357 | 10 | 11.77 | 14.64 |
| 1,000 | Compact | 1,922 | 25 | 23.53 | 29.27 |
| 10,000 | Legacy | 1,040,357 | 10 | 102.23 | 103.09 |
| 10,000 | Compact | 1,923 | 25 | 23.73 | 25.31 |
| 50,000 | Legacy | 5,240,357 | 10 | 505.49 | 542.74 |
| 50,000 | Compact | 1,923 | 25 | 36.12 | 37.85 |

Compact state bounds this fixture's payload at the cost of additional fixed
queries. Legacy compatibility still permits the unbounded response. These
measurements verify the other chat's projection work, not all performance goals.

## Reproduce safely

Use a local Linux Docker engine. The scripts create uniquely named disposable
containers and networks, generate fresh application keys, never source `.env`,
and do not start mail workers. PostgreSQL trusts only the isolated test network;
its port and Redis are never published. Use a dedicated runtime image:

```sh
docker build -t echo-qa-runtime backend
QA_API_IMAGE=echo-qa-runtime sh scripts/qa_local.sh
QA_API_IMAGE=echo-qa-runtime sh scripts/qa_local.sh "$PWD/backend" benchmark
QA_API_IMAGE=echo-qa-runtime sh scripts/qa_proxy.sh
```

For the live browser check, run this fixture in one terminal. It publishes only
the synthetic API at `127.0.0.1:8199`, permits the exact localhost test CSRF
origin, and expires after five minutes. The API also joins Docker's bridge to
enable port publishing; no provider operations run. Then run the browser command
in another terminal from the independent frontend checkout:

```sh
QA_API_IMAGE=echo-qa-runtime sh scripts/qa_browser.sh
```

```sh
npm ci
npx playwright install chromium
npm run test:e2e
npm run test:e2e:live
```

`test:e2e:live` is separate from the fixture-only CI suite because it requires
both checkouts and the isolated backend. Synthetic login credentials exist only
in the QA fixture/test files. Do not point these tests at a deployment. Windows
uses WSL Docker for the scripts and can run Playwright natively.

## Provenance and artifacts

- Backend base: `0f03048c7357093b3dee7e14861fdb57c419716c` plus working changes.
- Frontend base: `88bada674ddeed7310e7882f707a20e6d33c8fcf` plus working changes.
- Native tools: Python 3.12.14, Node 24.19.0. Database integration: Linux container
  runtime, PostgreSQL 17.12 and Redis 7.4.12.
- Runtime image used: `sha256:e6de753a90a585435552fbe3e3698680978428b76bc55bdb17d2799833900ab6`.
- Ignored local evidence: `work/qa-plan/source-manifest.json` records SHA-256 hashes
  of the frozen backend Python files; `work/qa-plan-linux-final.log`,
  `work/qa-plan-proxy.log`, `work/qa-plan-benchmark-final.log`,
  `work/qa-plan-before.log`, and `work/qa-reply-subject-before.log` retain outcomes.
- Browser reports/traces are generated under `frontend/playwright-report/` and
  `frontend/test-results/`. Successful runs may replace earlier failure artifacts.

Concurrent changes can invalidate a prior result. The 62-test result applies to
the recorded frozen source, not an unspecified later working tree. Release
acceptance and production deployment remain separate decisions.
