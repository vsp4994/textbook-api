# Textbook API — build and understand it one file at a time

Originally prepared on 15 September 2026. Updated on 28 November 2026 against frontend `fdb97e4a25a1563026e06a81af687560f1395148` and backend `21cacb104b8a3a3ea20eedfb3095210666ebc77d`. This reviewed copy restores missing setup files and fixes OAuth scope parsing and the current frontend document contract. It has not been pushed or deployed by the reviewer.

## 1. What this backend does

- Signs the user into Google through an authorization-code flow with PKCE, state and nonce.
- Keeps encrypted Google credentials in PostgreSQL and renews Google access tokens automatically.
- Gives the browser an opaque **HttpOnly session cookie**, never a Google refresh token.
- Reads/writes the existing `textbook-data.json` inside Google Drive's hidden `appDataFolder`.
- Rejects stale writes so the frontend can repeat its existing three-way merge.
- Stores notification subscriptions and sends a daily morning reminder for starred, unfinished tasks.
- Preserves the current frontend's saved category preference, `collapsed` (`false` means Keep open), and task `description`. Ordinary fold/unfold state stays in React. Older backend `keepOpen` fields are migrated only when `collapsed` is absent.

Google Cloud Console is where you configure OAuth and enable Drive API. Your notebook continues to live in **Google Drive**, not Google Cloud Storage. You do not need Firebase or a storage bucket for this implementation.

## 2. Architecture and responsibilities

```mermaid
flowchart TD
  UI["React PWA"] --> IDB["IndexedDB: local notebook and sync base"]
  UI --> API["FastAPI routes"]
  API --> Auth["Google authentication"]
  API --> Sync["Drive snapshot service"]
  Auth --> DB["PostgreSQL: credentials and sessions"]
  Sync --> Drive["Google Drive: notebook JSON"]
  Cron["Scheduled reminder process"] --> DB
  Cron --> Drive
  Cron --> Push["Browser push service"]
  Push --> SW["PWA service worker"]
```

This is a **modular monolith**: one repository, one database, clear feature boundaries. FastAPI and the reminder job run as separate processes from the same source. You can add features without introducing microservices.

| Location | Responsibility | Frontend analogy |
| --- | --- | --- |
| `app/main.py` | Compose the application, routers, middleware and error handlers | `main.tsx` |
| `app/core/config.py` | Typed environment configuration and validation | Central environment configuration |
| `app/core/security.py` | Credential encryption and session hashing | Security infrastructure; never frontend code |
| `app/core/errors.py` | Consistent error codes | Shared API error type |
| `app/core/middleware.py` | Request body limit before parsing | HTTP boundary |
| `app/db/models.py` | Table definitions | Persistent entity types, not API response types |
| `app/db/session.py` | Database connection/session lifetime and user locks | Storage adapter |
| `app/db/types.py` | UTC datetime normalization | Date boundary normalization |
| `app/auth/router.py` | Login, callback, session lookup, logout | Auth entry points |
| `app/auth/google.py` | Google OAuth and access-token renewal | Replaces browser token handling |
| `app/auth/dependencies.py` | Verify session and allowed request origin | Server-enforced auth guard |
| `app/drive/schemas.py` | Validate notebook JSON and migration defaults | Runtime validation + TS types |
| `app/drive/client.py` | Fixed Google Drive HTTP operations | Existing `googleDriveSync.ts` transport |
| `app/drive/service.py` | Snapshot validation and stale-write protection | Application sync rules |
| `app/drive/router.py` | Drive HTTP endpoints | Controller |
| `app/notifications/schemas.py` | Validate push endpoints, keys and timezones | Input validation |
| `app/notifications/router.py` | Register/remove notification devices | Notification settings API |
| `app/notifications/service.py` | Select tasks and send Web Push | Business logic + external transport |
| `app/notifications/worker.py` | Execute due reminders and retry failed delivery | Scheduled job |
| `alembic/` | Versioned database schema changes | IndexedDB upgrade versions, with a migration history |
| `tests/` | Behavior and failure-path checks | Your frontend tests |

`router → service → external client/database` is the main dependency direction. A router knows HTTP status codes and request fields; a service decides the operation; a client handles the external protocol. Do not make services import routers.

A Python `class` here primarily defines a Pydantic schema, SQLAlchemy entity, or external-client wrapper. Feature orchestration uses ordinary functions. There is no generic base repository or service framework to learn first.

### Two different meanings of “session”

- A **SQLAlchemy Session** is a short-lived unit of database work. It is closed after a request.
- A **LoginSession row** remembers a browser login. Its raw random token is only in the cookie; the database stores a SHA-256 hash.

Refresh tokens must be recoverable to send them to Google, so they are **encrypted**. Browser session tokens only need to be compared, so they are **hashed**. These are deliberately different operations.

### Why regular `def`, not `async def`, in most routes?

The Google OAuth library and this project's SQLAlchemy/HTTP clients are synchronous. FastAPI executes synchronous route handlers in its thread pool. Using `async def` around blocking calls would block the event loop. Change the entire I/O path together if you later adopt async SQLAlchemy and async HTTP clients.

## 3. Read and paste in this order

1. Project configuration: `pyproject.toml`, `.gitignore`, `.env.example`, `compose.yaml`.
2. `core/config.py`, `core/security.py`, `core/errors.py`, `core/generate_keys.py`.
3. `db/types.py`, `db/models.py`, `db/session.py`.
4. `auth/google.py`, `auth/dependencies.py`, `auth/router.py`.
5. `drive/schemas.py`, `drive/client.py`, `drive/service.py`, `drive/router.py`.
6. `notifications/schemas.py`, `service.py`, `router.py`, `worker.py`.
7. `core/middleware.py`, `main.py`, then the Alembic files.
8. Tests, Docker files and GitHub Actions workflow.

Every package directory has an `__init__.py`; it declares a Python package. The workbook includes the complete files in this order. `requirements.lock` is machine-generated: copy it as a file rather than typing dependency pins. Your learning time is better spent on application code.

## 4. First local setup on your Mac

Install Python 3.12 and Docker Desktop if missing. On a Mac with Homebrew, use the commands below from your `textbook-api` folder. If Homebrew is missing, install it using [its official instructions](https://brew.sh/). Restore `.env.example` from the reviewed fixes bundle before copying it.

```bash
brew install python@3.12
"$(brew --prefix python@3.12)/bin/python3.12" -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.lock
python -m pip install -e '.[dev]'
cp -n .env.example .env
python -m app.core.generate_keys
docker compose up -d
```

Copy the three generated key values into `.env`, then add your Google OAuth credentials. The key-generation command intentionally prints secrets for this one-time local setup. Never run it in a public CI log. Do not regenerate these keys on every deployment: losing the encryption key prevents decryption of stored Google credentials; changing the VAPID key requires resubscribing devices.

```bash
alembic upgrade head
uvicorn app.main:app --reload --port 8000 --no-access-log
```

Open `http://localhost:8000/health` and `http://localhost:8000/docs`. Health needs the database. Swagger documents the API, but protected calls require the frontend origin and session; use the PWA for OAuth testing, not a pasted access token.

Keep the frontend at `http://localhost:5173/textbook/`. **The current frontend still calls Google directly.** It must be migrated to the backend API before `VITE_API_BASE_URL=http://localhost:8000/api/v1` has any effect. Until then, its existing login continues to use `VITE_GOOGLE_CLIENT_ID`. Use `localhost` consistently; mixing `127.0.0.1` and `localhost` changes cookie/origin behavior.

In another terminal, after subscribing and syncing a starred task:

```bash
source .venv/bin/activate
python -m app.notifications.worker
```

The worker sends only when the configured device time is due. To test, set the notification time to a minute just ahead and run the worker then. Enabling notifications and granting browser permission initially require a user gesture.

## 5. Google configuration

Use the **existing Textbook Google Cloud project**, enable Google Drive API, and configure a **Web application** OAuth client. Prefer extending the existing web client if appropriate so app-data continuity is easy to verify. Do not silently switch to a new Google Cloud project and assume it can see the old appData files.

Register the exact development redirect URI:

```text
http://localhost:8000/api/v1/auth/callback
```

Add your exact HTTPS production API callback when deploying. The client secret belongs only in backend hosting secrets. This backend requests `openid`, `userinfo.email`, and `drive.appdata`; it does not request access to every Drive file. The frontend no longer needs the Google Identity Services token script or `VITE_GOOGLE_CLIENT_ID`.

The first backend login asks for offline consent. Afterwards access-token expiry is handled on the server. Google can revoke or expire refresh tokens; apps left in External/Testing mode can receive seven-day refresh tokens for these scopes. Move the consent configuration to the appropriate production status and complete any requirements shown for your app. No implementation can guarantee sign-in will never be required again. [Google OAuth flow](https://developers.google.com/identity/protocols/oauth2/web-server), [token expiration](https://developers.google.com/identity/protocols/oauth2#expiration).

Before switching production, confirm the backend snapshot finds your existing notebook and uses the same Drive `permissionId` as the frontend. Google appData is application-specific and hidden from ordinary Drive browsing. [Drive app data](https://developers.google.com/workspace/drive/api/guides/appdata).

## 6. Hosting arrangement that supports reliable sessions

**Recommended production topology:**

| Service | Example |
| --- | --- |
| GitHub Pages frontend with a custom domain | `https://app.yourdomain.com/textbook/` |
| FastAPI backend with a matching custom domain | `https://api.yourdomain.com` |
| Database | Persistent managed PostgreSQL |
| Scheduler | Cron process using this same backend repository |

These two HTTPS domains are same-site, despite being different origins. CORS allows only the exact frontend origin. Cookies are host-only, `Secure`, `HttpOnly`, `SameSite=Lax`, with no broad `Domain` attribute. Keep `FRONTEND_URL` and the manifest's `/textbook/` path consistent.

Your current `vsp4994.github.io` frontend and an unrelated `onrender.com` API are **cross-site**. This implementation deliberately uses Lax cookies, so that combination will not authenticate background fetches. Merely setting CORS or `credentials: 'include'` does not solve it. Switching to `SameSite=None` still depends on third-party-cookie policies. Use matching custom domains, or serve/proxy the frontend and API from one origin if you want to avoid buying a domain. Same-origin static hosting/proxy configuration is a deployment alternative, not an included frontend hosting service. [Cookie behavior](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Cookies).

**Origin migration matters:** a custom frontend domain gets a new IndexedDB database, service worker, storage and push subscription. Export/back up the notebook from the old origin before switching. Confirm cloud sync there, keep the old installation until verification, and import any unsynced data into the new origin. Never clear old browser storage as a troubleshooting shortcut.

### Render example

Create three resources manually: a Python web service, persistent PostgreSQL, and a cron job. The web service and cron must share the same database and encryption/VAPID credentials.

Web-service settings:

```text
Build command: pip install -r requirements.lock && pip install --no-deps .
Pre-deploy command: alembic upgrade head
Start command: uvicorn app.main:app --host 0.0.0.0 --port $PORT --no-access-log
Health path: /health
```

Set `ENVIRONMENT=production` and the production URLs/secrets in both services. Use `postgresql+psycopg://...` for SQLAlchemy's database URL. If your hosting plan lacks a pre-deploy command, run the migration once through a controlled deployment step before bringing up the new API version; do not run it independently inside every API worker.

Cron settings:

```text
Schedule: * * * * *
Build command: pip install -r requirements.lock && pip install --no-deps .
Command: python -m app.notifications.worker
```

The cron is evaluated in UTC; the Python job interprets each subscription's local timezone. At 08:00 Europe/Paris it automatically follows summer/winter offsets. Cron and persistent service/database plans may cost money; this is not a promise of free always-on hosting. Render documents cron billing and its single-run behavior. [Render cron jobs](https://render.com/docs/cronjobs).

Do not create a ChatGPT reminder or automation for this: the scheduler belongs to your deployed application.

## 7. HTTP contract

Prefix: `/api/v1`. Authenticated fetches use `credentials: 'include'` and `X-Textbook-Request: 1`. Drive calls additionally send `X-Textbook-User: <Drive permissionId>` to detect another tab changing accounts. Never accept a client-provided ID as authentication.

| Method + path | Body / result |
| --- | --- |
| `GET /auth/login` | Browser navigation to Google; not an AJAX request |
| `GET /auth/callback` | Google redirects here; code is exchanged server-side |
| `GET /auth/me` | `{user: {id, displayName, emailAddress}, googleReauthRequired}` |
| `POST /auth/logout` | 204; revokes this browser session and removes its registered subscriptions |
| `GET /drive/snapshot` | `{revision, documents: [{fileId, document}], needsWrite}` |
| `PUT /drive/snapshot` | `{expectedRevision, document}` → `{revision, document}` |
| `GET /notifications/public-key` | `{publicKey}`; VAPID public key is browser-safe |
| `PUT /notifications/subscription` | `{subscription: {endpoint, keys, expirationTime?}, timezone, hour, minute}` → `{id}` |
| `DELETE /notifications/subscription/{id}` | 204; removes this session's owned subscription |

A first empty snapshot still has a revision hash. Send it as `expectedRevision` when creating the first notebook. A `409 revision_conflict` means GET again, re-merge with the unchanged sync base, and retry. Do not retry a stale PUT blindly.

Errors are `{code, message}`. The frontend should retry network errors and 503 using backoff; stop automatic authentication attempts on `session_required` or `google_reauth_required`; retain local data for every error. `account_changed` must stop syncing the current workspace immediately. Validation failures (422) and permission failures (403) are not connectivity errors.

## 8. Consistency and notification guarantees

The PostgreSQL user-row lock serializes backend snapshot writes and Google refreshes across API processes. A revision hash detects changes since a client's read. Existing frontend three-way merging remains the conflict policy: independent changes are combined; edits to the same field still use its existing time-based preference. This is not a CRDT and device clock skew can influence conflicting-field winners.

**Retire old frontend clients that write directly to Google Drive before multi-device rollout.** A Google version GET followed by PATCH is not an atomic compare-and-swap against independent legacy writers. Our lock protects writes made through this backend, not external clients bypassing it. A DB transaction also cannot atomically commit a Google Drive upload: after a crash/timeout, re-read and merge; never claim the PUT definitely failed.

Duplicate files are retained as recovery copies. Once merged successfully, their versions are recorded so unchanged duplicates no longer resurrect deletions. A modified duplicate becomes visible again. During migration, reminders use the canonical notebook after the first successful sync; they do not attempt a second, incompatible merge algorithm in Python.

The reminder job retries transient failures up to six attempts with backoff, drops expired subscriptions on HTTP 404/410, and deduplicates normal reruns per subscription/date. A crash after the push provider accepts a message but before DB commit can produce another delivery attempt. The notification `tag` coalesces repeats on the device; delivery is **not exactly once**.

Reminders are based on the last notebook that reached Drive. An offline, unsynced star or completion cannot yet be known to the server. Push activates a service worker, not the React window. The OS/browser controls delivery timing, battery restrictions and background execution. A powered-off/offline device may receive a delayed message within its TTL. Background Sync is browser-dependent; foreground retry on open/resume/online remains required. [Push API](https://developer.mozilla.org/en-US/docs/Web/API/Push_API), [Background Sync](https://developer.mozilla.org/en-US/docs/Web/API/Background_Synchronization_API).

## 9. Scaling without making learning harder

Start with these boundaries. The current worker is intentionally sequential and holds locks while handling one subscription. At larger scale, add a queue/outbox and dedicated push workers, group same-user reminder reads, and index precomputed next-due times. Retain per-user write serialization and date/subscription deduplication. Do not add Redis/Celery simply to run one daily reminder initially.

When adding a feature, give it its own `schemas.py`, `router.py`, and service/client only where responsibilities require them. Add its table changes as a new Alembic migration. Never edit an already-applied migration to alter production tables.

```bash
alembic revision --autogenerate -m 'describe the schema change'
# Review the generated migration before running it.
alembic upgrade head
```

Operational requirements before a public launch: database backups and restore testing, protected secrets, HTTPS, edge rate limits for `/auth/login` and API requests, bounded connection/request timeouts, and logging that excludes cookie headers and OAuth callback query strings. Disable proxy-level callback query logging too; disabling Uvicorn access logs alone does not control hosting ingress logs. The included app is a learning-oriented implementation with tested core paths, not an independently security-audited service.

## 10. Verification

```bash
ruff check .
ruff format --check .
pytest -q
```

Local tests use SQLite for fast behavioral checks with Google and Web Push mocked. The included GitHub Actions workflow uses disposable PostgreSQL. Set `TEST_DATABASE_URL` only to a disposable database named `textbook_test`; the fixtures drop its tables.

Live Google consent, real Android Web Push, production cookies, and PostgreSQL multi-worker concurrency require integration verification in your own environment. The final test result and scope are recorded in `VALIDATION.md`.
