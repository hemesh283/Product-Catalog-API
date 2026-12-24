# Mini Product Catalog API

A small product catalog built to learn backend and DevOps fundamentals end to end: a FastAPI service backed by **PostgreSQL**, with **JWT authentication** and **admin/user roles**, a hand-built **TTL cache** and **fixed-window rate limiter**, a plain HTML/JS **frontend**, an **nginx reverse proxy**, and **Docker Compose** to run it all.

- **Authentication and authorization**: registration, login, argon2id password hashing, JWT access tokens, `user` and `admin` roles; reading needs a login, writing needs an admin
- **Orders**: placed in one database transaction, with stock deducted safely even when many people buy the last unit at once; order history for customers, status management for admins
- **PostgreSQL storage** with migrations, foreign keys, constraints, soft delete and an index on `category_id`
- **CRUD API**: create, list (optionally by category), read, update price, delete
- **In-memory cache** with a 30-second TTL (`X-Cache: HIT` / `MISS`), cleared on every write
- **Fixed-window rate limiter**: 10 requests per minute per client IP, returning `429 Too Many Requests` with a JSON body and a `Retry-After` header
- **Frontend** that makes caching and rate limiting visible: cache badges, response times, a rate-limit countdown and a live "fire 11 requests" demo
- **nginx** in front: serves the frontend, proxies `/api/...` to FastAPI, and passes the real client IP to the rate limiter
- **Apache** as an optional, alternative reverse proxy on port 8081, for comparing the two side by side
- **155 pytest tests**: unit tests plus API, auth, order and concurrency tests against a real PostgreSQL test database, with an injectable fake clock

The goal is not complexity. It is to implement each concept correctly, understand every line, and prove the behaviour with tests.

**Orders, transactions and concurrency are written up in [`docs/ORDERS.md`](docs/ORDERS.md). Authentication and authorization are in [`docs/AUTH.md`](docs/AUTH.md). Database design and the indexing experiment are in [`docs/DATABASE.md`](docs/DATABASE.md).**

---

## Features

| Area | Details |
| --- | --- |
| API | `GET/POST /api/products`, `GET/PATCH/DELETE /api/products/{id}`, `?category_id=` filter; `POST /api/auth/register`, `POST /api/auth/login`, `GET /api/auth/me`; `/api/orders` and `/api/admin/orders`; `GET /health` for infrastructure only |
| Auth | argon2id password hashes, HS256 JWT access tokens (12 h), `user`/`admin` roles read from the database on every request, errors with stable `code`s |
| Orders | One transaction per order, conditional `UPDATE` against overselling, fixed lock order against deadlocks, price copied at purchase, strict status rules, stock returned on cancellation |
| Database | PostgreSQL 19, `categories` + `products` with a foreign key, `users` with a role enum and a case-insensitive unique email, `CHECK` and `NOT NULL` constraints, identity primary keys, soft delete, index on `category_id` |
| Migrations | Numbered SQL files applied once each at startup by a small runner, recorded in `schema_migrations` |
| Validation | Pydantic request and response models; unknown request fields rejected; database constraints as a second line of defence |
| Caching | 30 s TTL in front of the database, keyed by path + query string, whole cache cleared on any successful write |
| Rate limiting | Fixed 60 s window, 10 requests per client IP, `429` + `Retry-After` |
| Frontend | Login form, product grid, detail view (hash routing), cache badge with response time, rate-limit countdown, live demo button |
| Reverse proxy | nginx (default, port 8080) or Apache (optional profile, port 8081) serves static files and forwards `/api/...`; neither the API nor the database port is published |
| Containers | Multi-stage API image (test and runtime targets), nginx image, PostgreSQL with a named volume, Compose with health-based startup order |
| Tests | 155 tests, run inside a container against a separate `catalog_test` database |

---

## Architecture

```mermaid
flowchart LR
    Browser["Browser"] -->|"localhost:8080"| Nginx

    subgraph Compose["Docker Compose network (private)"]
        Nginx["web: nginx"]
        API["api: FastAPI"]
        DB[("db: PostgreSQL")]
        Nginx -->|"/api/... (proxy_pass, X-Forwarded-For)"| API
        API -->|"SQL over db:5432 (connection pool)"| DB
    end

    Nginx -->|"/, /app.js, /styles.css, /images/*"| Static["Frontend files"]
    DB --- Volume[["named volume db-data"]]
```

Inside the API, every request passes through the rate limiter, then authentication and authorization. Product requests then follow this path (orders skip the cache, see [Orders](#orders)):

```mermaid
flowchart TD
    Req["Request from nginx"] --> RL["Rate-limit middleware"]
    RL -->|"/health, /api/docs, /api/openapi.json, /api/redoc"| Routes["Route handlers"]
    RL -->|"over 10 requests in this window"| R429["429 JSON body + Retry-After"]
    RL -->|allowed| Routes
    Routes -->|"/api/products..."| Auth["get_current_user: verify JWT, load user"]
    Auth -->|"no, bad or expired token"| R401["401 + code"]
    Auth -->|"disabled, or write without admin"| R403["403 + code"]
    Auth -->|"GET"| GOC["get_or_compute (cache-aside)"]
    GOC -->|"live entry"| HIT["Cached value, X-Cache: HIT"]
    GOC -->|"missing or expired"| Repo["repository.py: SELECT ... JOIN categories"]
    Repo -->|found| MISS["Store in cache, X-Cache: MISS"]
    Repo -->|"not found"| NF["404, not cached"]
    Auth -->|"POST / PATCH / DELETE, admin"| Write["repository.py: INSERT / UPDATE"]
    Write -->|success| Clear["cache.clear()"]
```

**Why separate services?** nginx is good at being the public entrance and serving files fast; FastAPI holds the application logic; PostgreSQL stores the data safely on disk. The browser only ever talks to nginx. The API and the database are unreachable from outside the Compose network.

---

## Project structure

```
product-catalog-api/
├── app/
│   ├── __init__.py
│   ├── models.py            # Pydantic models: products, plus UserCreate, User, Token
│   ├── db.py                # connection pool + migration runner
│   ├── repository.py        # every SQL query lives here
│   ├── cache.py             # TTLCache
│   ├── rate_limiter.py      # RateLimitResult + FixedWindowRateLimiter
│   ├── main.py              # app, lifespan, routers, error handlers, cache-aside helper, middleware
│   ├── security.py          # password hashing (argon2id) and JWT create/decode
│   ├── auth.py              # get_current_user, require_admin (FastAPI dependencies)
│   ├── errors.py            # APIError: an HTTPException with a stable code
│   ├── order_rules.py       # which order status changes are allowed
│   ├── create_admin.py      # CLI: create or promote an admin
│   └── migrations/
│       ├── 001_create_tables.sql
│       ├── 002_seed_products.sql
│       ├── 003_add_soft_delete.sql
│       ├── 004_add_category_index.sql
│       ├── 005_create_users.sql
│       └── 006_create_orders.sql
├── frontend/
│   ├── index.html
│   ├── styles.css
│   ├── app.js               # login, fetch with bearer token, rendering, hash routing, badges, countdown, demo
│   └── images/              # 7 product images (WebP, ~160 KB total)
├── nginx/
│   ├── default.conf         # static files + /api reverse proxy
│   └── Dockerfile
├── apache/
│   ├── catalog.conf         # the same job in Apache: modules, VirtualHost, ProxyPass
│   └── Dockerfile
├── tests/
│   ├── conftest.py          # FakeClock, test database setup, truncate-and-re-seed, admin client
│   ├── test_api.py          # 42 HTTP-level tests, including CRUD and the category filter
│   ├── test_auth.py         # 29 authentication and authorization tests
│   ├── test_orders.py       # 55 order tests: stock, rollback, ownership, admin, status rules
│   ├── test_orders_concurrency.py # 16 tests with truly simultaneous requests
│   ├── test_cache.py        # 7 TTLCache unit tests
│   └── test_rate_limiter.py # 6 rate limiter unit tests
├── scripts/
│   ├── check_persistence.sh # proves data survives a full stack restart (logs in as admin)
│   └── indexing_lab.sql     # reproducible EXPLAIN before/after experiment
├── docs/
│   ├── AUTH.md              # authentication and authorization write-up
│   ├── auth.http            # API testing examples for VS Code REST Client
│   ├── ORDERS.md            # orders, transactions and concurrency write-up
│   ├── orders.http          # order API examples for VS Code REST Client
│   ├── DATABASE.md          # database design and indexing write-up
│   └── screenshots/
├── Dockerfile               # API image: base, test, runtime stages
├── compose.yaml             # db, api, web; apache (apache profile); test (test profile)
├── compose.override.yaml    # development extras: live frontend, database port on 127.0.0.1:5433
├── .env.example             # database and JWT settings template (copy to .env)
├── .dockerignore
├── .gitattributes           # keeps shell scripts LF on Windows
├── pytest.ini
├── requirements.txt         # runtime dependencies
├── requirements-dev.txt     # runtime + test dependencies
├── AI_USAGE.md
├── NOTES.md
└── README.md
```

---

## Quick start

Requires Docker Desktop (or Docker Engine with the Compose plugin).

```bash
git clone https://github.com/hemesh283/Product-Catalog-API.git
cd Product-Catalog-API
cp .env.example .env          # then set POSTGRES_PASSWORD and JWT_SECRET in .env
docker compose up -d --build
docker compose exec api python -m app.create_admin admin@example.com   # asks for a password
```

- Generate `JWT_SECRET` with `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`. The API refuses to start if it is shorter than 32 characters.
- Open **http://localhost:8080** and log in as the admin, or register a regular user with the API (see [Authentication](#authentication)). Swagger UI is at **http://localhost:8080/api/docs**; use its **Authorize** button to log in.
- On first start, the API creates the tables and seeds 7 products automatically (migrations).
- Use only letters and digits in the password: it is placed inside a URL (`DATABASE_URL`), where characters like `@`, `:` and `/` have special meanings.

```bash
docker compose ps         # db, api and web should all show (healthy)
docker compose logs api   # request log and "Applied migration ..." lines
docker compose down       # stop and remove containers; the data volume is kept
docker compose down -v    # also deletes the database volume: all data is lost
```

### Development vs production mode

| Command | Files used | What's different |
| --- | --- | --- |
| `docker compose up -d` | `compose.yaml` + `compose.override.yaml` (merged automatically) | The frontend is a live, read-only bind mount (edit, save, refresh), and PostgreSQL is reachable on `127.0.0.1:5433` for local tools |
| `docker compose -f compose.yaml up -d` | `compose.yaml` only | Frontend files come from the `web` image; no database port is published |

- After changing Python code: `docker compose up -d --build` (the API has no bind mount).
- After editing `nginx/default.conf` in development mode: `docker compose restart web`.
- `docker compose config` prints the merged configuration Compose will use.

### Talking to the database directly

```bash
docker compose exec db psql -U catalog -d catalog
```

Useful commands inside `psql`: `\dt` (tables), `\d products` (columns, indexes, constraints), `\q` (quit).

### Startup order

`api` waits for `db` to be healthy (`pg_isready`), and `web` waits for `api` to be healthy (`/health`). Without the second rule, nginx fails at startup with `host not found in upstream "api"`.

---

## API reference

All routes live under `/api`, except `/health`. **Every product route needs a bearer token**; writes need an **admin** token. See [Authentication](#authentication).

### Product shape

```json
{
  "id": 3,
  "name": "27-inch Monitor",
  "category": {"id": 3, "name": "Displays"},
  "description": "1440p IPS monitor with 165Hz refresh rate.",
  "price_paise": 1599900,
  "stock": 12,
  "image_url": "/images/monitor.webp",
  "created_at": "2026-12-04T09:10:11.825132Z",
  "updated_at": "2026-12-04T09:10:11.825132Z"
}
```

- Prices are integer **paise** (₹15,999.00 = `1599900`); floating-point numbers can't represent money exactly.
- `image_url` is a relative path served by nginx; the API never sends image bytes.
- Timestamps are UTC (`Z`).

### Endpoints

| Method and path | Who | Body | Success | Errors |
| --- | --- | --- | --- | --- |
| `POST /api/auth/register` | Anyone | JSON `email`, `password` (8-128 chars) | 201, the new user (never the password) | 409 `email_taken`, 422 `validation_error` |
| `POST /api/auth/login` | Anyone | **Form** fields `username` (the email), `password` | 200 `{access_token, token_type, expires_in}` | 401 `invalid_credentials`, 403 `account_disabled` |
| `GET /api/auth/me` | Logged in | | 200, the current user | 401, 403 |
| `GET /api/products` | Logged in | | 200, all products, ordered by id | 401, 403 |
| `GET /api/products?category_id=1` | Logged in | | 200, products in that category (`[]` if none) | 401, 403, 422 if not an integer |
| `GET /api/products/{id}` | Logged in | | 200 | 401, 403, 404, 422 |
| `POST /api/products` | Admin | `name`, `category_id`, `description`, `price_paise`, `stock` (default 0), `image_url` | 201 + `Location: /api/products/{id}` | 401, 403 `admin_required`, 422 invalid body, unknown fields or unknown `category_id` |
| `PATCH /api/products/{id}` | Admin | `{"price_paise": 189900}` | 200, updated product | 401, 403, 404, 422 (only `price_paise` is accepted) |
| `DELETE /api/products/{id}` | Admin | | 204, no body | 401, 403, 404 (also when already deleted) |
| `POST /api/orders` | Logged in | `{"items": [{"product_id": 1, "quantity": 2}]}` | 201 + `Location`, the full order | 401, 403, 409 `insufficient_stock`, 422 `product_not_found` or invalid body |
| `GET /api/orders?limit=20&offset=0` | Logged in | | 200, your own orders, newest first | 401, 403, 422 |
| `GET /api/orders/{id}` | Owner | | 200 | 401, 403, 404 `order_not_found` (also for someone else's order), 422 |
| `GET /api/admin/orders?status=pending` | Admin | | 200, all orders with customer emails | 401, 403, 422 |
| `GET /api/admin/orders/{id}` | Admin | | 200, any order | 401, 403, 404, 422 |
| `PATCH /api/admin/orders/{id}` | Admin | `{"status": "confirmed"}` | 200, the updated order | 401, 403, 404, 409 `invalid_status_transition`, 422 |
| `GET /health` | Anyone | | `{"status": "ok"}` | Not exposed through nginx |

The rate-limit response:

```json
{
  "detail": "Rate limit exceeded. Try again later.",
  "limit": 10,
  "window_seconds": 60,
  "retry_after": 55
}
```

with a `Retry-After: 55` header.

Seeded categories: 1 Audio, 2 Peripherals, 3 Displays, 4 Storage, 5 Wearables.

---

## Authentication

Full write-up, with the flow diagram, every decision and its alternatives, the error table, the schema change and the tests: **[`docs/AUTH.md`](docs/AUTH.md)**.

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API
    participant D as PostgreSQL
    C->>A: POST /api/auth/login (email + password)
    A->>D: find user by lower(email)
    A->>A: verify argon2id hash
    A-->>C: 200 access_token (JWT: sub, iat, exp)
    C->>A: GET /api/products + Authorization: Bearer token
    A->>A: verify signature (HS256) and expiry
    A->>D: load user: role, is_active
    A-->>C: 200, or 401 / 403 with a code
```

| Topic | Summary |
| --- | --- |
| Passwords | Hashed with **argon2id** (random salt per user, 64 MiB per hash, ~100 ms), never stored or returned. 8-128 characters |
| Tokens | **JWT, HS256**, signed with `JWT_SECRET` from `.env`. Payload is only `sub` (user id), `iat`, `exp`. Valid 12 hours (`ACCESS_TOKEN_EXPIRE_MINUTES`) |
| Roles | `user` (default at registration) and `admin` (created with `python -m app.create_admin <email>`) |
| Authorization | Role and `is_active` are read **from the database on every request**, so demoting or disabling a user works immediately, without a new token |
| Logout | Client-side only: the frontend deletes its copy. A token stays valid until it expires or the account is disabled |
| 401 vs 403 | **401**: not logged in, or the token is missing, expired or invalid. **403**: logged in, but disabled or not an admin |

### Errors

Auth errors carry a stable `code` next to the human-readable `detail`:

```json
{"detail": "Token has expired", "code": "token_expired"}
```

| Status | `code` | When |
| --- | --- | --- |
| 401 | `not_authenticated` | No token |
| 401 | `token_expired` | Token past its `exp` |
| 401 | `invalid_token` | Forged, malformed, `alg: none`, or the user no longer exists |
| 401 | `invalid_credentials` | Wrong password **or** unknown email (identical responses) |
| 403 | `account_disabled` | `is_active = false` |
| 403 | `admin_required` | A regular user tried to create, update or delete |
| 409 | `email_taken` | Registering an email that exists, in any letter case |
| 422 | `validation_error` | Invalid body; submitted values (such as passwords) are never echoed back |

Every 401 includes `WWW-Authenticate: Bearer`.

### API testing examples

The same requests are in **[`docs/auth.http`](docs/auth.http)**, runnable one click at a time with VS Code's REST Client extension.

```bash
API=http://localhost:8080/api

# 1. Register a regular user: 201
curl -i -X POST $API/auth/register -H "Content-Type: application/json" \
  -d '{"email": "demo-user@example.com", "password": "correct-horse-battery"}'

# 2. Log in (form fields, not JSON) and keep the token
TOKEN=$(curl -s -X POST $API/auth/login \
  --data-urlencode "username=demo-user@example.com" \
  --data-urlencode "password=correct-horse-battery" \
  | grep -o '"access_token":"[^"]*"' | cut -d'"' -f4)

# 3. Who am I? 200
curl -s $API/auth/me -H "Authorization: Bearer $TOKEN"

# 4. Read products: 200 with a token, 401 without
curl -s -o /dev/null -w "%{http_code}\n" $API/products -H "Authorization: Bearer $TOKEN"
curl -s $API/products

# 5. A regular user tries to write: 403 admin_required
curl -s -X DELETE $API/products/1 -H "Authorization: Bearer $TOKEN"

# 6. Wrong password: 401 invalid_credentials
curl -s -X POST $API/auth/login --data-urlencode "username=demo-user@example.com" --data-urlencode "password=wrong"
```

As an admin (create one first with `docker compose exec api python -m app.create_admin admin@example.com`):

```bash
read -rsp "Admin password: " ADMIN_PASSWORD; echo
ADMIN_TOKEN=$(curl -s -X POST $API/auth/login \
  --data-urlencode "username=admin@example.com" \
  --data-urlencode "password=$ADMIN_PASSWORD" \
  | grep -o '"access_token":"[^"]*"' | cut -d'"' -f4)

# Create: 201 + Location
curl -i -X POST $API/products -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" \
  -d '{"name": "HD Webcam", "category_id": 2, "description": "1080p webcam.", "price_paise": 219900, "stock": 15, "image_url": "/images/keyboard.webp"}'

# Update the price, then delete (use the id from the Location header)
curl -i -X PATCH $API/products/8 -H "Authorization: Bearer $ADMIN_TOKEN" -H "Content-Type: application/json" -d '{"price_paise": 199900}'
curl -i -X DELETE $API/products/8 -H "Authorization: Bearer $ADMIN_TOKEN"
```

`read -rsp` asks for the password without showing it or saving it in shell history.

---

## Orders

Full write-up, with the race conditions found, the alternatives compared and every decision: **[`docs/ORDERS.md`](docs/ORDERS.md)**.

```mermaid
flowchart TD
    R["POST /api/orders"] --> V["Validate, merge duplicates, sort by product_id"]
    V --> B["BEGIN"]
    B --> U["For each product: UPDATE stock WHERE stock >= quantity"]
    U -->|"a product is missing or short"| RB["ROLLBACK: nothing changed"]
    RB --> E["422 product_not_found or 409 insufficient_stock"]
    U -->|"all deducted"| I["INSERT order and order_items, with copied prices"]
    I --> C["COMMIT"]
    C --> CC["Clear the product cache"]
    CC --> OK["201 with the full order"]
```

| Question | Answer |
| --- | --- |
| What if several people buy the last unit at once? | One gets a 201, the rest a 409. The check and the deduction are one statement. A buyer who had to wait is re-checked against the newest stock |
| What if one product in an order is out of stock? | The whole transaction rolls back, including products already deducted |
| What if two orders contain the same products in opposite order? | Every order locks products in `product_id` order, so they can't deadlock |
| What if a price changes later? | Nothing. The price and name are copied into `order_items` at purchase |
| What if an order is cancelled? | Only an admin can, and only before shipping. The stock returns in the same transaction |
| Can I open someone else's order? | No, it returns the same 404 as an order that doesn't exist |

Allowed status changes: `pending` → `confirmed` → `shipped` → `delivered`, and `pending` or `confirmed` → `cancelled`.

### Order examples

The same requests are in **[`docs/orders.http`](docs/orders.http)**. Set `API`, `TOKEN` and `ADMIN_TOKEN` as in the [authentication examples](#api-testing-examples).

```bash
# Place an order: 201 with a Location header
curl -i -X POST $API/orders -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"items": [{"product_id": 1, "quantity": 2}, {"product_id": 2, "quantity": 1}]}'

# My orders, newest first
curl -s "$API/orders?limit=5" -H "Authorization: Bearer $TOKEN"

# Admin: all pending orders, then confirm one (use an id from the list)
curl -s "$API/admin/orders?status=pending" -H "Authorization: Bearer $ADMIN_TOKEN"
curl -s -X PATCH $API/admin/orders/ORDER_ID -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" -d '{"status": "confirmed"}'
```

---

## Database

Full write-up, including the schema diagram and the indexing experiment: **[`docs/DATABASE.md`](docs/DATABASE.md)**.

| Topic | Summary |
| --- | --- |
| Connection | psycopg 3 driver, a connection pool (1-5 connections) opened at startup in FastAPI's `lifespan`; `DATABASE_URL` comes from `.env` through Compose |
| Queries | All SQL is in `app/repository.py`, always with `%s` placeholders (never string formatting), which prevents SQL injection |
| Schema | `categories` and `products` linked by a foreign key; identity primary keys; `CHECK (price_paise >= 0)`, `CHECK (stock >= 0)`, `NOT NULL` everywhere except `deleted_at`. `users` (migration 005): UUID primary key, `user_role` enum, `is_active`, unique index on `lower(email)`. `orders`, `order_items` and `order_statuses` (migration 006): see [`docs/ORDERS.md`](docs/ORDERS.md) |
| Migrations | `app/migrations/NNN_*.sql`, applied in order at startup, each exactly once, each in its own transaction with its record in `schema_migrations` |
| Soft delete | `DELETE` sets `deleted_at`; every read filters `deleted_at IS NULL` through one shared query |
| Index | `idx_products_category_id` (migration 004). On a 200,000-row lab table it turned a full scan of 3,846 pages (20.9 ms) into an index scan of 1,403 pages (2.6 ms) for a rare category |
| Persistence | Data lives in the `db-data` named volume and survives `docker compose down` |

Reproduce the indexing experiment (the lab table is dropped afterwards):

```bash
docker compose exec -T db psql -U catalog -d catalog < scripts/indexing_lab.sql
```

---

## How caching works

### Why cache, and why a TTL

A cache keeps a copy of a result so the next identical request skips the work. Here it sits in front of PostgreSQL: a HIT answers from memory without borrowing a connection or running a query. A **time to live** caps staleness at 30 seconds.

### Design

- **Storage:** a dict mapping `key -> (value, expires_at)`.
- **Clock:** `time.monotonic()`, injectable so tests can use a fake clock.
- **Lazy expiration:** an expired entry is deleted when it is next read.
- **Boundary:** expired only when `now > expires_at`, so a request at exactly 30 s is still a HIT.
- **Key:** path + query string, without the host. `/api/products?category_id=1` and `?category_id=2` are separate entries.
- **No negative caching:** 404s are never stored.

### Invalidation

Every successful product write, order and cancellation calls `cache.clear()` after its commit, because all of them change product data. Writes are rare and reads are frequent, so an occasional cold cache is cheap. Orders themselves are never cached: the key has no user in it, so one customer's history would be served to another. Changes made directly in `psql` bypass this and stay invisible for up to 30 seconds.

### Three cache layers in this project

| Layer | Where it lives | What it caches |
| --- | --- | --- |
| Browser cache | The user's browser | Images, CSS and JS, using the `ETag` and `Last-Modified` headers nginx adds to static files |
| TTL cache | Memory of the API process | `GET /api/products...` responses for 30 s, shared by all users |
| PostgreSQL buffer cache | Memory of the database | Recently read table and index pages (`Buffers: shared hit` in `EXPLAIN`) |

---

## How rate limiting works

Time is cut into fixed 60-second windows, and each client IP gets a counter per window. Requests 1-10 pass; request 11 onward gets `429` until the next window starts. The current window is `int(now // 60)`.

- **Storage:** one entry per client, `client_ip -> (window_id, count)`, overwritten when a new window starts.
- **`Retry-After` is rounded up** (`math.ceil`), so a client that waits exactly that long lands in the next window.
- **Middleware:** runs before every route, so blocked requests never touch the cache or the database. It returns a `JSONResponse(429)` rather than raising, because middleware runs outside FastAPI's exception handlers.
- **Per IP, across all routes and methods:** reads, writes and login attempts share one quota of 10, which also slows down password guessing.
- **Exempt:** `/health` (Docker polls it constantly) and the docs routes (developer convenience).

### Real client IPs

nginx (and Apache, once configured to) overwrites `X-Forwarded-For` with the IP that actually connected, and Uvicorn runs with `--proxy-headers --forwarded-allow-ips "*"`. Trusting every sender is safe only because the API port is never published: nginx is the only thing that can reach it.

---

## Frontend

Plain HTML, CSS and JavaScript, no framework. nginx serves the files; `app.js` fetches data from the API and builds the page.

| Feature | How it works |
| --- | --- |
| Login | A form posts to `/api/auth/login`; the token is kept in `sessionStorage` (survives a refresh, not closing the tab) and sent as `Authorization: Bearer ...` on every request. The header shows the email and role |
| Session ended | On a 401, or a 403 `account_disabled`, the token is cleared and the login form says why ("Your session has expired", "Your account has been disabled"). A 403 `admin_required` doesn't log the user out |
| Product grid | `fetch("/api/products")`, one card per product |
| Detail view | Hash routing (`/#/products/3`): the part after `#` never reaches the server, and a `hashchange` listener redraws the view |
| Cache badge | Reads the `X-Cache` header (possible because page and API share one origin) and shows HIT or MISS with the round-trip time |
| Rate-limit message | Counts down from `Retry-After` and reloads automatically |
| Demo button | Sends 11 requests one after another and shows each status |

API data is inserted with `textContent`, never `innerHTML`, so product text can never run as script. That matters more with a login: an injected script could read the token from `sessionStorage`.

---

## Testing

```bash
docker compose run --rm --build test
```

155 tests, about 6 seconds, inside the `test` image on the Compose network:

| File | Tests | Covers |
| --- | --- | --- |
| `tests/test_api.py` | 42 | Endpoints, 404/422, caching and expiry, rate limiting, create (201, `Location`, invalid bodies, unknown category), update price and `updated_at`, soft delete (hidden, still in the table, can't be updated), category filter, cache invalidation on writes, a database `CHECK` constraint bypassing the API |
| `tests/test_auth.py` | 29 | Registration, password storage (argon2id, unique salts), login (identical failure responses, case-insensitive email, disabled accounts), missing, expired, forged, `alg: none` and garbage tokens, user vs admin vs anonymous on every write, role and `is_active` read live from the database |
| `tests/test_orders.py` | 55 | Placing orders, copied prices, insufficient stock, rollback, cache freshness, ownership, admin routes, all 25 status combinations, stock returned on cancellation |
| `tests/test_orders_concurrency.py` | 16 | Simultaneous requests: five buyers for one unit, 20 buyers for five units, opposite product orders, two admins cancelling at once |
| `tests/test_cache.py` | 7 | `TTLCache` directly |
| `tests/test_rate_limiter.py` | 6 | Limiter directly, including separate counters per client |

- **Separate database:** tests use `catalog_test` on the same server, so they never touch your real data. It is created automatically. A guard refuses to run unless the database name ends in `_test`.
- **Isolation:** before each test, `TRUNCATE order_items, orders, products, categories, users RESTART IDENTITY CASCADE` empties the tables and resets the id counters, then the seed migration runs again. Every test starts with products 1-7, and the next new id is always 8.
- **Fake clock:** the cache and rate limiter are replaced per test with instances using a `FakeClock`, so expiry and windows are tested without waiting.
- **Identities:** the default test client sends an **admin** token, because the product tests check product behaviour, not permissions. The auth tests choose an identity per request (`headers=bearer(user_token)`), or remove the header to act anonymously.
- **Running `pytest` in a local venv** runs the 13 unit tests and skips the 142 database tests, with a message explaining how to run them.

### Persistence check

```bash
bash scripts/check_persistence.sh
```

Asks for the admin password (`ADMIN_EMAIL` defaults to `admin@example.com`), logs in, creates a product through the API, runs `docker compose down`, starts the stack again, and checks the product is still there. Prints `PASS` or `FAIL`, and soft-deletes the test product afterwards. It reuses the **same token** after the restart: the server stores no tokens, so a token only needs the same `JWT_SECRET`.

---

## Apache as an alternative reverse proxy

Apache runs next to nginx, in front of the same API and frontend, so the two can be compared directly. It's in a Compose **profile**, so the default stack is unchanged.

```bash
docker compose --profile apache up -d --build    # nginx on 8080, Apache on 8081
docker compose --profile apache down             # include --profile so Apache is stopped too
```

Open **http://localhost:8081** for the same site through Apache. Naming a service (`up -d apache`) starts only that service and its dependencies, so `web` would not start; use the command above to run both.

### How the config differs

The Apache image's default `httpd.conf` stays as it is. `apache/catalog.conf` adds only what this project needs, and `apache/Dockerfile` appends an `Include` line, because Apache doesn't load extra config files automatically the way nginx loads `conf.d/*.conf`.

| Job | nginx (`nginx/default.conf`) | Apache (`apache/catalog.conf`) |
| --- | --- | --- |
| Enable proxying | Built in | `LoadModule proxy_module` and `proxy_http_module` |
| Listen on port 80 | `listen 80;` | `<VirtualHost *:80>` (the default config has `Listen 80`) |
| Serve the frontend | `root /usr/share/nginx/html;` | `DocumentRoot "/usr/local/apache2/htdocs"` |
| Forward `/api/` unchanged | `proxy_pass http://api:8000;` (no trailing slash) | `ProxyPass "/api/" "http://api:8000/api/"` + `ProxyPassReverse` |
| Keep the browser's `Host` | `proxy_set_header Host $host;` | `ProxyPreserveHost On` |
| Real client IP | `proxy_set_header X-Forwarded-For $remote_addr;` | `ProxyAddHeaders Off` + `RequestHeader set X-Forwarded-For "expr=%{REMOTE_ADDR}"` |
| Hide the version | `server_tokens off;` | `ServerTokens Prod`, `ServerSignature Off` |

### What the comparison showed

| Behaviour | nginx | Apache |
| --- | --- | --- |
| Started without the `api` container | Refuses to start: `host not found in upstream "api"` | Starts and serves the frontend; API requests get `500 Proxy Error: DNS lookup failure for: api` |
| When it looks up `api` | Once, at startup (a recreated API with a new IP gives 502 until nginx restarts) | When a request needs it |
| Default `X-Forwarded-For` | Only what the config sets | **Appends** the real IP after whatever the client sent |
| Backend's `Server` header | Replaced by `Server: nginx` | Passed through if the backend sends one, otherwise `Server: Apache` |
| Header style | Rewrites standard headers in its own capitalisation | Passes backend headers through as they are |
| `/health` from outside | 404 | 404 |

**The security finding.** With Apache's default appending, a client could send `X-Forwarded-For: 10.0.0.5` and the API received `10.0.0.5, <real IP>`. Uvicorn trusts every entry (`--forwarded-allow-ips "*"`), so it took the forged leftmost address. Sending 15 requests, each with a different forged IP, never triggered a 429: **the rate limiter was bypassed**. Through nginx, the 11th request was blocked. The fix makes Apache **overwrite** the header, like nginx, because the proxy that first receives client traffic (the edge) can't trust anything the client wrote. After the fix, the 11th request through Apache gets a 429 and the API logs only the real address.

**The `Server` header.** Apache passed on `Server: uvicorn`, revealing the backend. Uvicorn now runs with `--no-server-header`, which fixes it at the source for every proxy.

---

## Docker images

### API (`Dockerfile`)

| Stage | Contents | Purpose |
| --- | --- | --- |
| `base` | `python:3.14-slim` + runtime dependencies (FastAPI, Uvicorn, psycopg, psycopg-pool, pwdlib[argon2], PyJWT, email-validator, python-multipart) | Shared and cached by both targets |
| `test` | `base` + `httpx`, `pytest`, `tests/` | Runs the test suite (`test` service) |
| `runtime` | `base` + `app/` only (including migrations), non-root user, healthcheck | The image that ships |

- Dependencies are installed before code is copied, so code changes reuse the cached dependency layer.
- Runs as `appuser`; the code is owned by root, so the app cannot modify itself.
- One Uvicorn worker, because the cache and rate-limit counters live in process memory.
- `--no-server-header`, so responses never reveal that the API runs on Uvicorn.

### Web (`nginx/Dockerfile`)

`nginx:1.30.6-alpine` with `default.conf` and the `frontend/` folder copied in.

### Apache (`apache/Dockerfile`)

`httpd:2.4.71-alpine` with `catalog.conf` added and included, and the `frontend/` folder copied in.

### Database

The official `postgres:19.0-alpine` image, unmodified. The major version is pinned because PostgreSQL's data files are not compatible across major versions.

### Published images

| Version | Images |
| --- | --- |
| 1.0.0 | `hemesh283/product-catalog-api:1.0.0` |
| 2.0.0 | `hemesh283/product-catalog-api:2.0.0`, `hemesh283/product-catalog-web:2.0.0` |

Compose names images `...:${TAG:-dev}`, so a release build is `TAG=x.y.z docker compose build`.

---

## Versions

| Version | Changes |
| --- | --- |
| `v1.0-assignment` | Original assignment submission: API, cache, rate limiter, tests, docs |
| `1.0.0` | Containerized API, published to Docker Hub |
| `2.0.0` | **Breaking:** product routes moved to `/api/...`. Added frontend, nginx reverse proxy, Docker Compose, real-client-IP forwarding |
| `2.1.0` | PostgreSQL storage with migrations; create, update price and soft delete endpoints; category filter and index; tests against a real database; persistence check |
| `2.2.0` | Optional Apache reverse proxy (profile `apache`, port 8081) with `X-Forwarded-For` overwriting; Uvicorn no longer sends a `Server` header |
| `2.3.0` | Authentication and authorization: registration, login, argon2id hashing, JWT access tokens, `user`/`admin` roles, `users` table (migration 005), frontend login, error codes, `create_admin` script, 29 auth tests. **Clients must now send a bearer token to read products, and an admin token to write.** New required setting: `JWT_SECRET` |
| `2.4.0` | Orders: `orders`, `order_items` and `order_statuses` tables (migration 006), transactional ordering with overselling and deadlock protection, order history, admin order management, 71 order tests |

---

## Known limitations

| Limitation | Why it happens | Production approach |
| --- | --- | --- |
| No token revocation | JWTs are stateless; logout only deletes the browser's copy, and a copied token works until it expires (12 h) or the account is disabled | Short-lived access tokens with revocable refresh tokens, or a deny-list |
| Registration reveals existing emails | A duplicate email gets 409 | Email verification with a neutral response |
| No password reset | There's no email sending | Time-limited reset links |
| Token readable by page scripts | `sessionStorage` is reachable from JavaScript, so an XSS bug could steal a token | HttpOnly cookies, plus CSRF protection |
| Repeating an order request creates two orders | There is no idempotency key | Accept an `Idempotency-Key` header and return the first order again |
| No payment, and customers can't cancel | Outside the task | Time-limited stock reservations, and a customer cancel route while `pending` |
| Stock on product pages can be briefly stale | A request that read just before a commit can cache its result just after the clear. Orders always check the database, so they are unaffected | Shorter TTL for stock, or versioned cache keys |
| No category endpoints | Categories exist only through the seed migration | Add CRUD for `/api/categories` |
| No pagination | `GET /api/products` returns every product | `?limit=&offset=` or cursor-based pagination |
| Whole-cache invalidation | Any write clears every cached response | Targeted key deletion, or a shared cache with tagging |
| Edits outside the API stay stale | A change made in `psql` isn't seen by the cache for up to 30 s | Invalidate from database events, or shorter TTLs |
| Migrations run on API startup | Several API replicas starting at once could race to apply the same migration | Run migrations as a separate one-off step before starting the API |
| State is per process | Cache and rate-limit counters are dicts in one process; several workers would each keep their own | A shared store such as Redis |
| Burst at window edges | 10 requests at 0:59 and 10 at 1:01 all pass | Sliding window or token bucket |
| Thread safety | Plain `def` routes run in a thread pool, so the cache dict can be touched from several threads | A lock, or an external store with atomic operations |
| nginx caches DNS | nginx resolves `api` once at startup; a new API container IP gives 502 until nginx restarts | The `resolver` directive with a variable in `proxy_pass` |
| Local client IP | Behind Docker Desktop's port mapping, the proxy sees the gateway IP, so all local users share one limit. nginx and Apache reach the API from the same gateway address, so requests through 8080 and 8081 share one counter too | On a real server the proxy receives client connections directly |
| No backups | The only copy of the data is the `db-data` volume | Scheduled `pg_dump` backups stored elsewhere |
| Floating Python base tag | `python:3.14-slim` points to the newest 3.14 patch | Pin a full tag or an image digest |
| No HTTPS | `localhost` has no domain to certify | Terminate TLS at nginx when deployed |

---

## AI usage

Built with AI assistance as a learning exercise. What was asked, what was suggested, and what I changed or verified is documented in [`AI_USAGE.md`](AI_USAGE.md). Design decisions and bugs are recorded in [`NOTES.md`](NOTES.md).