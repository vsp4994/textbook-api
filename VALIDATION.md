# Validation record

Date: 15 September 2026.

## Executed locally

- Python 3.12 virtual environment; project and dependencies installed successfully.
- `ruff check textbook-api`: passed.
- `ruff format --check textbook-api`: passed.
- `pytest textbook-api/tests -q`: **21 passed**.
- Alembic initial migration upgrade/downgrade tested against a disposable SQLite database.
- Backend package compiles and imports through the test application.

Behavioral coverage includes cookie/Origin authentication, PKCE generation, browser-bound state, callback replay rejection, successful new-user callback, encrypted token storage and refresh, terminal vs transient Google refresh failures, logout invalidation, account mismatch rejection, body limits, remote corruption, stale snapshot conflicts, duplicate version absorption, legacy starred defaults, collapsed removal/keepOpen defaults, push endpoint validation, Paris DST scheduling, completed-task exclusion, repeated subscription registration, logout subscription cascade, reminder deduplication and retry scheduling.

Google and push calls are mocked in tests: no real account credentials were used and no real notification was sent. Two dependency deprecation warnings remain in the FastAPI/Starlette test-client integration; they do not fail the test suite.

## Not executed here

- Real Google OAuth consent, refresh, existing appData discovery or Drive multipart upload.
- Real browser HttpOnly cookie behavior across deployment domains.
- Actual Android/iOS push delivery and OS background scheduling.
- PostgreSQL locking/concurrent-worker behavior: no PostgreSQL server was available locally. The included CI workflow runs the behavioral suite against PostgreSQL, but that workflow has not been pushed or run.
- Docker build and a live hosting deployment.
- Frontend guide code integration, TypeScript compilation, frontend tests, or a production PWA build. The guide is an implementation document, not an applied patch.

The dependency lock was produced by the package resolver from pyproject.toml. Application package tests used those resolved runtime versions. Review and update dependency pins intentionally, then rerun tests before deployment.
