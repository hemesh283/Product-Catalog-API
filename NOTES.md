# Notes

Key decisions, and anything that broke and how it was fixed.

## Step 1: Project setup

**Decisions**
- Plain `venv` in `.venv`; four top-level pinned dependencies (`fastapi`, `uvicorn[standard]`, `httpx`, `pytest`).
- `httpx` is needed by FastAPI's `TestClient`; it is not related to caching.
- `uvicorn[standard]` adds `watchfiles`, which makes `--reload` work.
- Python 3.13+ creates its own `.gitignore` inside `.venv`. I kept `.venv/` in the root `.gitignore` anyway, for people on older Python.
- `.env` is ignored even though there are no secrets yet: `.gitignore` rules are preventive.

**Broke / fixed**
- `.gitignore` rule `pytest_cache/` didn't match the real folder `.pytest_cache/`. Fixed by adding the dot.

## Step 2: Basic endpoints

**Decisions**
- Added `app/models.py` (not in the original plan) to keep the `Product` schema separate from the data.
- Money is stored as `price_paise: int`, because floats can't represent money exactly (0.1 + 0.2 != 0.3).
- `PRODUCTS` is built from a list with `{product.id: product ...}`, so a key can never mismatch its id.
- Products are stored as `Product` instances, so bad data fails at startup (fail fast).

**Broke / fixed**
- Duplicate ids silently overwrite each other in the dict (count dropped from 7 to 6). Added a startup guard that raises `ValueError`.
- Corrected understanding: a non-integer id returns 422 (validation), not 401 (authentication).
- Swagger UI validates on the client side and blocks bad requests before they're sent. To test server validation, bypass it with the browser address bar or curl.

## Step 3: Caching

**Decisions**
- Boundary rule: an entry is expired only when `now > expires_at`, so it's a HIT at exactly 30 seconds.
- Cache key = path + query string, without the host, so `localhost` and `127.0.0.1` don't split the cache.
- 404s aren't cached, and no `X-Cache` header is sent on them. This falls out of the compute -> set -> header order.
- The cache lives in the Uvicorn process's RAM: it's lost on restart and not shared between workers.

**Broke / fixed**
- Manual cache test: a typo in the key (`/prodcuts`) made every `get` miss silently, and the expired entry stayed in memory because lazy expiry never ran on it. Lesson: cache keys must come from the code, never be typed by hand.

## Step 4: Rate limiting

**Decisions**
- Window id = `int(now // 60)` (floor division).
- Storage = `client -> (window_id, count)`: one entry per client, overwritten when a new window starts.
- `check()` returns a frozen dataclass `RateLimitResult(allowed, retry_after)`.
- `retry_after` is rounded up with `math.ceil`.
- Exempt paths: `/health` (required, for load balancers) and the docs routes (convenience).
- The rate limit is per client IP across all routes, not per endpoint.
- Middleware returns `JSONResponse(429)` directly, because an `HTTPException` raised in middleware isn't handled by FastAPI and becomes a 500.
- Considered `X-RateLimit-*` headers; skipped them to stay within the assignment's scope.

**Broke / fixed**
- My first window formula (divide, subtract 1, round up) gave wrong windows at exact multiples of 60. Replaced with floor division.
- The Windows VS Code terminal is Command Prompt, so use `cmd` syntax (`for /L`), not PowerShell's `1..11`.
- Windows started at `:07` past the minute: `time.monotonic()` counts from an arbitrary origin. Every window is still exactly 60 s, so behaviour is correct.
- Known leak: an entry for a client who never returns stays in `_clients` forever (seen in the manual test).

## Step 5: Tests

**Decisions**
- Inject the fake clock with `monkeypatch` (swap whole objects) rather than refactoring into an app factory.
- `FakeClock` class with `advance()`, shared through `tests/conftest.py`.
- `pytest.ini` sets `pythonpath = .` to fix `ModuleNotFoundError` for `app`.
- Test isolation: `monkeypatch` swaps `main.cache` and `main.rate_limiter` for fresh instances per test and restores them afterwards. Import `main` as a module, not the names inside it, or the patch won't reach them.

**Broke / fixed**
- All tests ERRORed with "fixture 'clock' not found": `FakeClock` and the `clock` fixture were lost through a placeholder comment in a partial snippet. Fixed by replacing the whole `conftest.py`. ERROR means setup failed; FAILED means an assertion failed.
- Mutation testing: `<=` -> `<` makes the limit effectively 9. Only the test asserting all of requests 1-10 return 200 caught it.
- pytest warns that Starlette's `TestClient` is moving from `httpx` to `httpx2`. Harmless with pinned versions; revisit later.

## Parked

- Step 6 (evidence), Step 8 (mock review), and rewriting `TTLCache` and `FixedWindowRateLimiter` myself. Containerization was started first.

## Phase 1: Docker

**Decisions**
- `python:3.14-slim` base: smaller pulls and a smaller attack surface than the full image.
- Dependencies installed before code is copied, so code changes reuse the cached dependency layer.
- Split requirements: `requirements.txt` (runtime) and `requirements-dev.txt` (`-r requirements.txt` + `httpx`, `pytest`).
- Multi-stage Dockerfile: `base`, `test` (runs pytest), `runtime` (ships). Tests never enter the runtime image.
- Runtime copies only `app/` (allow-list), runs as non-root `appuser`, and has a Python-based `HEALTHCHECK` (slim has no `curl`).
- `--host 0.0.0.0`: `127.0.0.1` inside a container is unreachable through `-p`.
- One Uvicorn worker: each worker would have its own counters, loosening the limit to up to 40 per minute.
- `.dockerignore` keeps `.git`, `.venv`, `.env` out of the build context. `**/` is needed to match `__pycache__` in subfolders.
- Published `hemesh283/product-catalog-api:1.0.0` and `latest`; git tags `v1.0-assignment` (submission) and `v1.0.0` (release), merged through a pull request.

**Broke / fixed**
- Tag typo (`cataog-api-test`) made `docker run catalog-api:test` try to pull from Docker Hub ("pull access denied"). Image names must match exactly; fixed with `docker tag` and `docker rmi` (which only untags).
- `python:3.14-slim` floats to the latest patch (3.14.10 in the image vs 3.14.7 locally). Pin a full tag or a digest for exact reproducibility.
- Behind Docker's port mapping, every outside client appeared as `172.17.0.1`, so the rate limiter treated all users as one client.

## Phase 2: Frontend, nginx and Compose

**Decisions**
- Product routes moved under `/api` with an `APIRouter` (breaking change, so the release is 2.0.0). Swagger moved to `/api/docs`. A test checks that the old `/products` path returns 404.
- `/health` stays at the root as an infrastructure endpoint and is not routed through nginx.
- The API port is not published; nginx is the only entry point.
- nginx overwrites `X-Forwarded-For` with `$remote_addr` (edge proxy). Uvicorn trusts forwarded headers from any IP (`*`), which is safe only because the API is unreachable except through nginx.
- `proxy_pass http://api:8000;` has no trailing slash, so the `/api` prefix is passed through unchanged.
- `server_tokens off` hides the nginx version.
- Compose: `web` waits for `api` to be healthy; images named `...:${TAG:-dev}` for release builds.
- `compose.override.yaml` adds read-only bind mounts of `frontend/` and `default.conf` for development; `-f compose.yaml` runs production mode with only the copied files.
- nginx pinned to `1.30.6-alpine`.
- Images AI-generated, renamed to lowercase without spaces, converted to 600 px WebP inside a throwaway Alpine container (15 MB -> 160 KB). Originals kept outside the repo.
- Frontend: plain HTML/CSS/JS, `textContent` for API data (XSS safety), hash routing with real links (Back button works), `X-Cache` badge (readable because same origin), `RateLimitError` with a `Retry-After` countdown, sequential 11-request demo.

**Broke / fixed / learned**
- `nginx -t` in a standalone container failed with `host not found in upstream "api"`: nginx resolves `proxy_pass` hosts at startup. This is why `depends_on: service_healthy` matters.
- Proxy headers verified: the API logs the gateway IP `172.18.0.1`, not nginx's container IP `172.18.0.3`. The `:0` port appears because `X-Forwarded-For` carries no port.
- Only requests that reach the API count toward the rate limit; static files and nginx 404s don't.
- `earbuds.png.png`: Windows Explorer hides extensions. Turned on "File name extensions".
- `nginx -v` in WSL said "not found": nginx lives inside the image, not on the laptop. Use `docker compose exec web nginx -v`.
- `docker compose config` without `-f` always shows the merged files, even while production mode is running.
- The API has no bind mount, so Python changes need `docker compose up -d --build`.
- MISS was 15-20 ms slower than HIT mostly because MISSes follow idle pauses (cold CPU and network), not because of the cache work, which is a microsecond dict lookup.
- The badge's time stops when headers arrive; DevTools' "Time" includes the body download, so they differ slightly.
- 11 requests passed before a 429 once while clicking slowly: a window boundary passed mid-sequence (the fixed-window edge effect).
- Forgot the WSL password; reset it with `wsl -u root` then `passwd hemesh`.

## Phase 3: PostgreSQL (task: integrate a database)

The task text said "Go"; the project is in FastAPI, so the database work was done in Python. The SQL, schema, indexing and `EXPLAIN` parts are the same in any language.

**Decisions**
- PostgreSQL 19 as a `db` Compose service (`postgres:19.0-alpine`), major version pinned because data files aren't compatible across major versions.
- Data in a **named volume** (`db-data`), not a bind mount: PostgreSQL needs Linux file permissions and fast disk, which `/mnt/d` doesn't give. `down` keeps it; `down -v` deletes it.
- Credentials in `.env` (ignored by Git and Docker); `.env.example` committed with placeholders. `DATABASE_URL` is built in `compose.yaml` from the same values.
- Database port not published in production; `127.0.0.1:5433` in the override for local tools (5433 because a Windows PostgreSQL already uses 5432). The API always uses `db:5432`.
- Schema: `categories` table + foreign key (normalised); `id ... GENERATED ALWAYS AS IDENTITY`; `price_paise INTEGER` kept; `VARCHAR(200)` names matched by Pydantic `max_length`; every column `NOT NULL` except `deleted_at`; `CHECK` on price and stock; `TIMESTAMPTZ` timestamps.
- psycopg 3 with plain SQL (no ORM), so every query is visible. `psycopg[binary]` + `psycopg-pool`.
- Own migration runner (no Alembic): numbered SQL files, `schema_migrations` record, each file and its record in one transaction, run in FastAPI `lifespan` at startup.
- Repository layer (`app/repository.py`) holds all SQL; `data.py` deleted (the database primary key replaces the duplicate-id guard).
- Category returned nested: `{"id": 1, "name": "Audio"}`; `stock`, `created_at`, `updated_at` included.
- Create by `category_id`; unknown category → **422** (the URL exists; a value in the body is wrong), detected from the database's `ForeignKeyViolation` rather than a separate check.
- `PATCH /api/products/{id}` for price only; `extra="forbid"` on request models so unknown fields are a 422 instead of being silently ignored.
- **Soft delete** with `deleted_at`; the filter lives in the shared `PRODUCT_SELECT`, so no read can forget it.
- Cache invalidation: clear the whole cache after any successful write.
- Category filter `?category_id=`; unknown category → `[]`, not 404.
- Index `idx_products_category_id` via migration 004.
- Tests: real PostgreSQL (`catalog_test`), truncate + re-seed before each test (not transaction rollback), run in the `test` image via a Compose `profiles: ["test"]` service. `_test` name guard.
- Persistence check as a bash script; indexing experiment as a reproducible SQL script that drops its table.

**Broke / fixed / learned**
- Docker commands failed with `npipe ... dockerDesktopLinuxEngine`: Docker Desktop wasn't running. Then `unix:///var/run/docker.sock: no such file`: WSL integration needed re-enabling plus `wsl --shutdown`.
- Port 5432 was taken by a local PostgreSQL; published as 5433 instead.
- Failed inserts use up ids (the identity sequence never gives numbers back), so ids have gaps: id 9 was lost to a rejected foreign key. Only failures that reach the database use an id; Pydantic rejections don't.
- `updated_at` doesn't change by itself; `DEFAULT now()` applies only on insert, so updates set it explicitly.
- Stale cache demonstrated: after a `psql` UPDATE, the API kept serving the old stock until the TTL expired.
- After deleting `data.py`, the API crash-looped (`ModuleNotFoundError: app.data`) because `main.py` still imported it. `python -c "import app.main"` catches this without Docker.
- Tests failed with `PoolClosed` until the test session opened the pool; `TestClient` without `with` never runs `lifespan`.
- A 422 for a JSON typo (`json_invalid`) is a different failure from an unknown field (`extra_forbidden`); always read the error `type`.
- `\d products` opened psql's pager and swallowed the next pasted commands; `\pset pager off` fixes it.
- `CREATE TABLE ... (LIKE products INCLUDING ALL)` also copies indexes, which would spoil a "before index" measurement.
- With 9 rows, the planner chose a Seq Scan (cost 1.11) over the index (8.15): one page is cheaper to read directly.
- Indexing: the rare category went from a full scan of 3,846 pages (20.9 ms) to an index scan of 1,403 pages (2.6 ms); the popular-but-clustered category used a Bitmap Heap Scan over 1,205 pages (15.9 ms). Selectivity and physical clustering both decide whether an index helps.
- Removing `WHERE p.deleted_at IS NULL` didn't break the SQL: the appended `AND p.id = %s` silently attached to the `JOIN ... ON`. String-built SQL can change meaning without an error.
- Shell scripts need LF line endings; `.gitattributes` enforces `*.sh text eol=lf`.

## Phase 4: Apache as an alternative reverse proxy (mentor's experiment)

**Decisions**
- Apache runs next to nginx as a separate `apache` service on port 8081, in a Compose profile, so the default stack is unchanged and the experiment can be merged.
- Kept the image's default `httpd.conf` and added one small `apache/catalog.conf`, mirroring the nginx setup. Apache needs an explicit `Include` line (appended in the Dockerfile); nginx's main config already includes `conf.d/*.conf`.
- Proxying needs `mod_proxy` and `mod_proxy_http` loaded with `LoadModule`; nginx has it built in.
- `ProxyPass "/api/" "http://api:8000/api/"` keeps the path unchanged, the equivalent of nginx's `proxy_pass` without a trailing slash.
- Apache must overwrite `X-Forwarded-For`: `ProxyAddHeaders Off` + `RequestHeader set X-Forwarded-For "expr=%{REMOTE_ADDR}"` (`mod_headers`, loaded only if not already loaded).
- `Server: uvicorn` leak fixed at the source with Uvicorn's `--no-server-header`, rather than per proxy.
- Pinned `httpd:2.4.71-alpine`.

**Broke / fixed / learned**
- Without `api`, Apache still starts and serves static files; API requests get `500 Proxy Error: DNS lookup failure for: api`. nginx refuses to start. Apache looks hosts up per request; nginx once at startup.
- My prediction was that Apache overwrites `X-Forwarded-For`. It appends. With Uvicorn trusting `*`, the forged leftmost address won, and 15 requests with forged IPs never hit a 429: a full rate-limit bypass. After the fix, request 11 got a 429 and only `172.18.0.1` was logged.
- Appending is correct for a proxy behind another trusted proxy; the edge proxy must overwrite.
- Apache passes the backend's `Server` header through; with no backend header it sends its own `Server: Apache`.
- Apache passes backend headers through in their original lowercase; nginx rewrites them.
- nginx and Apache reach the API from the same gateway IP locally, so they share one rate-limit counter.
- `docker compose --profile apache up -d apache` started only Apache and its dependencies (`api`, `db`), not `web`, so port 8080 refused connections. Naming a service limits `up` to it and its dependencies.
- A rebuild didn't pick up the new `CMD`: the running container's command (`docker inspect ... .Config.Cmd`) lacked the flag although the saved Dockerfile had it. Debugging order: saved file, running config, `ps`, then `curl -i` without `-s`.

## Phase 5: Authentication and authorization (task)

Started by learning the concepts before any code: authentication vs authorization (401 vs 403), hashing vs encryption, salts, slow hashes, what a JWT contains and how it's verified, expiry, and where role checks happen. Full write-up in `docs/AUTH.md`.

**Decisions**
- JWT access tokens (required by the task), HS256 with `JWT_SECRET` from `.env`; the API refuses to start with a secret under 32 characters. PyJWT, decoding with `algorithms=["HS256"]` and required `sub`, `iat`, `exp`.
- argon2id over bcrypt (memory-hard; bcrypt ignores everything past 72 bytes, which clashes with a 128-character maximum), via `pwdlib` with its default settings.
- Passwords 8-128 characters, no composition rules. `EmailStr` for emails.
- `users` table in migration 005: UUID primary key (ids are visible in tokens), `user_role` ENUM, `is_active`, unique index on `lower(email)`; emails lowercased in Python too.
- Duplicate email at registration → 409 (accepted enumeration trade-off); login uses one 401 message for wrong password and unknown email, plus a dummy hash so timing matches.
- Disabled account → 403, checked only after a correct password.
- OAuth2 password form for login (works with Swagger's Authorize button); 12-hour tokens, configurable, no refresh tokens.
- Token holds only `sub`, `iat`, `exp`. My first idea was to put the role in the token; I chose to read role and `is_active` from the database on every request instead, so demote and disable work immediately.
- All product routes need login (router-level dependency); POST, PATCH, DELETE also need `require_admin`. `/api/auth/me` for any user. Register, login, `/health` and docs are public.
- First admin via `python -m app.create_admin <email>`: promotes an existing user, or creates one with a hidden, repeated password prompt and the registration validation rules.
- Frontend keeps the token in `sessionStorage`.
- Errors: `APIError` (an `HTTPException` with a stable `code`) for every auth error; a custom 422 handler strips `input` from all validation errors; the frontend explains why a session ended, and `admin_required` doesn't log out.
- Tests: one client with per-request bearer headers; expired and forged tokens built directly; "PATCH a missing product" to tell the admin check (403) from getting past it (404). Login timing measured by hand, not unit-tested.
- Version 2.3.0.

**Broke / fixed / learned**
- The Docker build failed reinstalling every package: the floating `python:3.14-slim` tag now pointed at a new image, which invalidated the pip layer, and pip then timed out on a slow network (`from versions: none` meant "couldn't reach the index", not "doesn't exist"). Fixed with `PIP_DEFAULT_TIMEOUT=300` and `PIP_RETRIES=10`, and a better network.
- Typed `\pset` and `UPDATE ...` at the bash prompt instead of inside psql. Backslash commands and SQL only work at the `catalog=#` prompt; from bash use `docker compose exec db psql ... -c "..."`.
- The API crash-looped with `HasherNotAvailable`: I pinned versions from `pip freeze`, which lists `pwdlib` and `argon2-cffi` separately, and lost the `[argon2]` extra. Fixed with `pwdlib[argon2]==...`.
- Migration 005 tested in psql first: a duplicate email in another case, an invalid role and a missing hash were all rejected by the database.
- Same password, two users, two different hashes: the salt at work. Registration took ~115 ms against ~4-20 ms for a product read; that's the hash.
- FastAPI's 422 echoed my password back under `input`.
- Decoding a token gave "Not enough segments": I had copied only the header part. A JWT needs all three parts.
- First login timing test showed 263 ms vs 70 ms; repeated, alternating measurements were both ~70-80 ms. The first number was a cold start.
- A token signed with another key was rejected with 401 (PyJWT also warned that the 23-byte attacker key was too short). An expired token gave `Token has expired`; disabling the account mid-session gave 403 immediately; a cached product still needed a token.
- After logging out in the browser, the copied token still returned 200 from curl. Logout with JWTs is client-side only.
- The frontend showed a blank page after the change: the browser was serving the old `app.js` from its cache. Ctrl+Shift+R reloads the files but keeps `sessionStorage`, so the session survives a hard refresh.
- One unchanged token: 200 after promoting the account, 403 after demoting it. Proof that the role comes from the database.
- `<its id>` in a copied curl command was read by bash as an input redirect, and `...` as a host name. Placeholders must be replaced before running.
- The persistence script reused its token after `docker compose down` and `up`: the server stores no tokens.
- 41 tests showed ERROR, not FAILED: `conftest.py`'s `client` still asked for the removed `user_token` fixture, so setup failed before any test ran.
- `ReferenceError: sessionMessage is not defined` left a blank page: the error was thrown inside a `catch` block, which nothing caught. Error-handling code needs the same care as the code it protects.
- The new tests found 4 real bugs: `register` and `login` still raised plain `HTTPException`, so their errors had no `code`. My manual checks only looked at status and message.
- `/api/health` gave 404 in a test: health lives at `/health`, outside the `/api` prefix.

## Phase 6: Order management (task)

Focus: transactions, race conditions and data consistency. Full write-up in `docs/ORDERS.md`.

**Decisions**
- Statuses in a lookup table with the word as its key; order ids are UUIDs; one line per product per order; everything `RESTRICT`.
- Unit price and product name copied into `order_items`. The total is calculated when read.
- Stock deducted when the order is placed. Duplicate products merged. 1-100 per product, 1-50 products.
- Short stock → 409 with the amounts. Unknown or deleted product → 422.
- Overselling prevented with a conditional `UPDATE ... WHERE stock >= quantity`, chosen over `FOR UPDATE` and optimistic locking. Isolation stays at read committed.
- Deadlocks prevented by locking products in `product_id` order.
- Product cache cleared after commit only. Orders never cached.
- Someone else's order → the same 404 as a missing one, checked in SQL. Separate `/api/admin/orders` routes.
- Strict status changes in a Python dictionary. Cancel only before shipping, admins only, stock returned in the same transaction, `FOR UPDATE` on the order row.
- Rate limit raised for the 20-buyer test only. Version 2.4.0.

**Broke / fixed / learned**
- Oversold the last unit by hand in two psql sessions: both buyers read 1 and wrote 0, with no error. `CHECK (stock >= 0)` can't see that, because 0 is valid.
- At repeatable read, the second buyer got `could not serialize access`. The retry must repeat the read and the check, not only the `UPDATE`.
- psql's prompt shows the state: `=` ready, `-` unfinished statement, `*` open transaction, `!` aborted. `COMMIT` on an aborted transaction answers `ROLLBACK`.
- The first API version was naive on purpose. Five buyers and one unit: oversold in 4 of 5 rounds, up to five orders for one unit.
- Caused a deadlock with two psql sessions updating products 1 and 2 in opposite order. PostgreSQL cancelled one of them.
- I thought sorting by `product_id` locked rows or detected deadlocks. It does neither: it makes everyone ask for locks in the same order, so no circle of waiting can form.
- I thought that without `conn.transaction()` nothing would be deducted. The opposite is true: the pool is in autocommit mode, so the deduction would be saved with no order.
- My first rollback test passed an order for 99 monitors, because an earlier experiment had left the stock high. Set the starting state before a test.
- `curl -s` hides errors too. An unset `$A` looked like an empty response; `-sS` shows the problem.
- Pushed the schema commit straight to `main`. Check `git branch --show-current` before committing.

## To do

- Rewrite `TTLCache` and `FixedWindowRateLimiter` from scratch myself and run the tests against them.
- Study `app.js` line by line.
- Refresh tokens or a token deny-list, so logout can revoke tokens.
- Admin endpoints to list, promote and disable users.