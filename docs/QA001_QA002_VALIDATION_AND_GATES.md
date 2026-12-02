# QA-001 and QA-002: validation and regression gates

## QA-001 — implemented locally

`mailroom/serializers.py` defines the mutation envelope, every supported patch
variant, and nested sequence/design objects. `mutate()` validates the entire
request before its write transaction. `validate_config()` uses the same sequence
contract. Invalid types produce DRF field errors rather than reaching string or
rendering operations. No blanket exception handler was added.

For example, an integer draft subject returns HTTP 400 with an error at
`patch.draft.steps.0.subject`. A later invalid record prevents earlier valid
records from being written. Ownership, lifecycle, record revisions, and checks
that depend on database state remain inside the existing transaction.

Compatibility decisions:

- Snapshot version remains 1. Existing React clients send JSON numbers and
  booleans; strings such as `"30"` and `"false"` are now rejected deliberately.
- Per-record snapshot metadata is ignored; unknown patch categories are rejected.
  Existing optional revision preconditions remain optional during transition.
- Drafts allow unfinished subject/body text and null. Partial draft objects receive
  defaults so their persisted shape is renderable. Campaign configuration and
  saved templates still require complete content.
- Sequence limits are 1–20 steps, 0–90 delay days, and 30–86,400 interval seconds.
  Patch arrays allow at most 1,000 rows; recipient groups allow 50,000 contacts.
  Text, design, identifiers, time zones, times, status enums, and provider lengths
  are validated explicitly.
- No migration or historical JSON repair is included. Unknown external clients
  and previously malformed persisted records need a rollout inventory; testing
  current repository clients does not establish compatibility for external ones.

The serializer behavior follows the installed DRF contracts for
[nested validation](https://www.django-rest-framework.org/api-guide/serializers/)
and [field validation](https://www.django-rest-framework.org/api-guide/fields/).

## QA-002 — gates implemented; hosted execution pending

Backend CI runs correctness lint, formatting of the two new validation modules,
dependency consistency, migration drift, the complete Django suite against
PostgreSQL/Redis, deployment checks, and existing container checks. Formatting is
intentionally scoped to the new modules; this does not claim a repository-wide
Python formatting conversion. Existing PostgreSQL transaction tests exercise
concurrent mailbox workers and competing revision preconditions.

Frontend CI runs ESLint, Prettier, TypeScript, Vitest, the production build, and
Playwright Chromium. Vitest explicitly targets `src`, keeping Playwright tests
out of its discovery. The three real-browser journeys cover form validation and
failed-save recovery through reload/logout, a delayed refresh during draft edits,
and ordinary-user navigation. They intercept a deterministic API fixture: these
are browser/API-contract tests, not browser-to-PostgreSQL integration tests.

Both repositories have separate blocking dependency jobs. Python audits the
fully pinned runtime requirements; npm audits runtime and development packages.
JSON audit artifacts and failed-browser traces/reports are retained for seven
days. Fixtures use synthetic identities; no SMTP/IMAP service or deployment
credentials are used. A finding must be triaged by affected version and execution
path, then upgraded or given a separately reviewed, scoped exception. There are
no advisory suppressions in these workflows. Advisory service failures fail the
job rather than being reported as a clean audit.

### Local results (2026-12-02)

| Check | Result |
| --- | --- |
| PostgreSQL 17, `mailroom.tests mailroom.test_validation` | 46 passed; no skips |
| New nested validation matrix | 8 test methods included in the 46 |
| Vitest unit/component/API tests | 22 passed |
| Playwright Chromium journeys | 3 passed |
| Frontend lint, formatting, types, production build | Passed |
| Ruff correctness lint and scoped formatting | Passed |
| `pip check`, migration drift | Passed; no migration changes |
| Python runtime audit and npm audit | No known advisories returned |

An isolated backend copy with the previous API/services implementation failed
the new malformed-subject test in all five subcases at the pre-transaction
assertion; the current implementation passes. The workspace source was never
reverted for this comparison. This is a demonstrated negative control for the
new validation regression, not a claim that every test was individually run
against an unfixed revision.

Local evidence is under ignored `work/`: `qa-before-validation.log`,
`qa-regression-postgres-tests.log`, `qa-python-audit.json`, and
`qa-npm-audit.json`; browser output is under `frontend/playwright-report/`.
The local PostgreSQL harness uses an isolated temporary cluster and local-memory
cache. It does not establish Redis integration. Windows cannot import the
separately maintained Gunicorn logging tests (`fcntl`); the full `mailroom`
suite, including those tests, remains a Linux CI check.

No GitHub workflow, branch-protection change, container deployment, live mail
delivery, or staging verification was performed. The larger QA-09 journey from
sender setup through replies is still a staging/integration requirement. No
coverage percentage was measured or inferred from test counts.

### Repeat checks

From the backend repository, with disposable PostgreSQL/Redis configuration and
synthetic application keys (see `.github/workflows/ci.yml`):

```sh
python -m pip install -r backend/requirements-dev.txt
ruff check backend
ruff format --check backend/mailroom/serializers.py backend/mailroom/test_validation.py
python -m pip check
python backend/manage.py makemigrations --check --dry-run
python backend/manage.py test mailroom
pip-audit -r backend/requirements.txt --no-deps --disable-pip
```

From the independent frontend repository:

```sh
npm ci
npm run lint
npm run format:check
npm run typecheck
npm test
npm run build
npx playwright install chromium
npm run test:e2e
npm run audit:deps
```
