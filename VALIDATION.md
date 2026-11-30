# Validation record — 28 November 2026

Reviewed backend base: `vsp4994/textbook-api@21cacb104b8a3a3ea20eedfb3095210666ebc77d`.
Reviewed frontend: `vsp4994/textbook@fdb97e4a25a1563026e06a81af687560f1395148`.
Results below apply to the corrected files supplied with this record, not to the unchanged GitHub commit.

## Executed

- Installed the existing `requirements.lock` and editable project with dev dependencies in a fresh Python 3.12 environment.
- Baseline tests: **21 passed**. Those tests mocked the complete OAuth exchange and missed a real scope-parsing error.
- Reproduced the error with the installed OAuthlib parser: Google's string scope becomes a Python list; the original `.split()` raises `AttributeError`.
- Added regression coverage for string/list scope representations and refusing missing Drive permission before calling Drive.
- Added current document compatibility coverage: saved collapsed preferences, default folded state, earlier keepOpen migration, markdown/link descriptions through Drive read/write, description defaults and validation, and refusing the UI-only Starred list ID as persisted activeListId.
- Corrected suite: **29 passed**, with two existing dependency deprecation warnings.
- `ruff check .`: passed.
- `ruff format --check .`: passed; 35 Python files checked.
- Initial Alembic upgrade/downgrade tested on disposable SQLite by the existing migration test.

Tests mock Google and Web Push and use SQLite. No real credentials or notifications were used. HTTP client creation is mocked in the OAuth regression test so local proxy environment variables cannot affect it; scope parsing uses the real installed OAuthlib library.

## Not executed

- Live Google consent, ID-token verification, token refresh, existing Drive appData discovery or real uploads.
- PostgreSQL migrations, row locks, simultaneous API writes or concurrent reminder jobs against a live PostgreSQL server here.
- Docker build, deployment or the restored GitHub Actions workflow.
- Frontend build, frontend integration changes, browser cookies or PWA installation.
- Real push subscription/delivery, phone background scheduling or closed-app sync.

The restored CI workflow runs the behavioral tests with PostgreSQL; its migration test remains explicitly SQLite. Concurrency behavior needs separate integration verification. The frontend remains on its direct-Google implementation until its migration is completed.

No GitHub commit or deployment was made during this review. The existing dependency lock was retained without version changes.
