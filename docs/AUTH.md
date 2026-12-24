# Authentication and authorization

How the Product Catalog API knows **who** is calling, and decides **what** they may do: user registration, password hashing, JWT access tokens, two roles, protected routes, error handling and tests.

The aim was not to add JWT because it's common, but to understand each piece: why passwords are hashed and not encrypted, what a token actually proves, and where each authorization decision is made.

## The task's requirements, and where each one lives

| Requirement | Where | Section |
| --- | --- | --- |
| Registration and login | `POST /api/auth/register`, `POST /api/auth/login` in `app/main.py` | [4](#4-the-flow-end-to-end) |
| Passwords stored securely | argon2id through `pwdlib`, in `app/security.py` | [2](#2-passwords-hashing-not-encryption) |
| JWT-based authentication | `create_access_token` / `decode_access_token` in `app/security.py`; `get_current_user` in `app/auth.py` | [3](#3-tokens-what-a-jwt-proves) |
| Protect selected endpoints | Router-level dependency on every `/api/products` route | [5](#5-how-authorization-decisions-are-made) |
| Admin and User roles | `user_role` enum column; `require_admin` dependency | [5](#5-how-authorization-decisions-are-made) |
| Only admins create, update, delete | `dependencies=[Depends(require_admin)]` on `POST`, `PATCH`, `DELETE` | [5](#5-how-authorization-decisions-are-made) |
| Invalid credentials, expired tokens, unauthorized access | `APIError` with a stable `code`; 401 vs 403 | [6](#6-error-handling) |
| Database schema changes | Migration `005_create_users.sql` | [7](#7-database-schema-changes) |
| Tests | `tests/test_auth.py`, 29 tests | [10](#10-testing) |
| API testing examples | curl in the README; [`docs/auth.http`](auth.http) for VS Code REST Client | [README](../README.md#authentication) |

---

## 1. Authentication vs authorization

| | Authentication | Authorization |
| --- | --- | --- |
| Question | **Who are you?** | **Are you allowed to do this?** |
| Evidence | A password (once, at login), then a token (every request) | The user's role and status, read from the database |
| Failure | **401 Unauthorized** | **403 Forbidden** |
| Order | Always checked **first** | Only checked once the caller is known |

An expired token is a **401**, not a 403: the server can no longer confirm who the caller is. A 403 means "I know exactly who you are, and the answer is no."

---

## 2. Passwords: hashing, not encryption

| | Encryption | Hashing |
| --- | --- | --- |
| Direction | Two-way: with the key, the original comes back | One-way: there is no way back |
| If the database leaks | Whoever also gets the key reads every password | The attacker must guess passwords one at a time |
| Used here | No | Yes |

The server never needs the original password again. At login it hashes what the user typed and compares the result with the stored hash.

**Salt.** Before hashing, a random value (the salt) is added, different for every user, and stored inside the hash string. Two users with the same password get different hashes, so a precomputed table of common-password hashes (a *rainbow table*) is useless, and an attacker can't tell that two users share a password. Verified: `twin1` and `twin2`, registered with the same password, have different hashes (also covered by `test_same_password_gets_different_hashes`).

**Slow on purpose.** Fast hashes such as SHA-256 allow billions of guesses per second on a GPU. Password hashes are deliberately expensive.

**argon2id was chosen over bcrypt.** Both are sound. argon2id is also **memory-hard**: each guess needs 64 MiB of memory, which makes GPU and custom-hardware cracking far more expensive. bcrypt also silently ignores everything after **72 bytes**, which conflicts with the chosen 128-character maximum.

A stored hash, from the database:

```
$argon2id$v=19$m=65536,t=3,p=4$<salt>$<hash>
   │        │      │      │   │
      │        │      │      │   └─ 4 lanes (parallelism)
         │        │      │      └─ 3 passes over memory (time cost)
            │        │      └─ 65,536 KiB = 64 MiB of memory per hash
               │        └─ argon2 version 1.3
                  └─ algorithm
                  ```

                  Everything needed to verify a password, including the salt and the settings, is inside the string. Stronger settings can be adopted later without breaking existing hashes.

                  **Measured cost:** a registration took about **115 ms**, against **4-20 ms** for a product `GET`. That ~100 ms is the hash, paid once per login, and it's what makes guessing slow.

                  **Password rules:** 8 to 128 characters, no composition rules (no "must contain a symbol"), following current NIST guidance: length helps more than complexity, and composition rules push people toward predictable patterns. The maximum stops someone sending a multi-megabyte "password" to make the server hash it.

                  ---

                  ## 3. Tokens: what a JWT proves

                  After a successful login, the server issues a **JSON Web Token**. The client sends it on every later request:

                  ```
                  Authorization: Bearer eyJhbGciOiJIUzI1NiIs...
                  ```

                  A JWT has three base64url parts, separated by dots: **header.payload.signature**.

                  ```json
                  // header
                  {"alg": "HS256", "typ": "JWT"}

                  // payload (this project's tokens carry only these three claims)
                  {"sub": "8acfea46-03ad-42bc-aa5e-f033511d45d4", "iat": 1797500000, "exp": 1797543200}
                  ```

                  | Claim | Meaning |
                  | --- | --- |
                  | `sub` | Subject: the user's id (a UUID) |
                  | `iat` | Issued at (seconds since 1970) |
                  | `exp` | Expires at: `iat` + 12 hours by default (`ACCESS_TOKEN_EXPIRE_MINUTES=720`) |

                  **Signed, not encrypted.** Anyone holding the token can decode the payload and read it. That's why it contains no email, no role and nothing secret. What nobody can do without the server's secret is **change** it: the signature is an HMAC-SHA256 of the header and payload, computed with `JWT_SECRET`. Changing one character of the payload makes the signature wrong.

                  **How the server verifies a token** (`decode_access_token`, using PyJWT):

                  1. Recompute the signature with `JWT_SECRET` and compare. A token signed with any other key fails.
                  2. Accept **only HS256** (`algorithms=["HS256"]`). This blocks the classic `"alg": "none"` attack, where a token declares that it needs no signature, and algorithm-switching tricks.
                  3. Require `sub`, `iat` and `exp` to be present.
                  4. Reject the token if `exp` is in the past.

                  **Why the role is not in the token.** The token proves only identity. On every request, `get_current_user` loads the user's row and reads the **current** `role` and `is_active` from the database. Demoting or disabling a user takes effect on their very next request. With the role inside the token, a demoted admin would have kept admin rights for up to 12 hours. The cost is one small primary-key lookup per request.

                  **Stateless, so no server-side logout.** The server stores no list of tokens; any validly signed, unexpired token is accepted. "Log out" in the frontend deletes the browser's copy only. A copy taken earlier keeps working until it expires or the account is disabled. This was demonstrated: after logging out, the same token still returned 200 from curl.

                  **The secret.** `JWT_SECRET` lives in `.env` (never committed) and is passed to the API by Compose. The API refuses to start if it is shorter than 32 characters. Generate one with:

                  ```bash
                  python3 -c "import secrets; print(secrets.token_urlsafe(48))"
                  ```

                  Changing the secret instantly invalidates every token, which is the emergency "log everyone out" switch.

                  ---

                  ## 4. The flow, end to end

                  ```mermaid
                  sequenceDiagram
                      autonumber
                          participant C as Client (browser, curl)
                              participant A as FastAPI
                                  participant D as PostgreSQL

                                      Note over C,D: Registration
                                          C->>A: POST /api/auth/register {email, password}
                                              A->>A: Validate (EmailStr, 8-128 chars), lowercase email
                                                  A->>A: argon2id hash with a random salt
                                                      A->>D: INSERT INTO users (email, password_hash)
                                                          D-->>A: new row, or unique violation
                                                              A-->>C: 201 user (no password fields), or 409 email_taken

                                                                  Note over C,D: Login
                                                                      C->>A: POST /api/auth/login (form: username, password)
                                                                          A->>D: SELECT id, password_hash, is_active WHERE lower(email) = ...
                                                                              D-->>A: row, or nothing
                                                                                  A->>A: verify password (against a dummy hash if no row)
                                                                                      A-->>C: 200 {access_token, token_type, expires_in}, or 401 invalid_credentials

                                                                                          Note over C,D: Every protected request
                                                                                              C->>A: GET /api/products, Authorization: Bearer token
                                                                                                  A->>A: verify signature, algorithm, required claims, exp
                                                                                                      A->>D: SELECT user by id (role, is_active)
                                                                                                          D-->>A: current row
                                                                                                              A->>A: route needs admin? compare role
                                                                                                                  A-->>C: 200, or 401 / 403 with a code
                                                                                                                  ```

                                                                                                                  nginx sits in front of all of this and passes the `Authorization` header through unchanged.

                                                                                                                  **Login uses a form, not JSON.** `/api/auth/login` follows the OAuth2 "password" convention (`username` and `password` as form fields), which is what Swagger UI's **Authorize** button sends. The `username` field holds the email.

                                                                                                                  ---

                                                                                                                  ## 5. How authorization decisions are made

                                                                                                                  Every product route depends on `get_current_user`, set once on the router. The three write routes add `require_admin`, which itself depends on `get_current_user`. FastAPI resolves the chain in order and runs `get_current_user` only once per request, even though two dependencies need it.

                                                                                                                  ```mermaid
                                                                                                                  flowchart TD
                                                                                                                      R["Request to /api/products..."] --> T{"Bearer token present?"}
                                                                                                                          T -->|no| E1["401 not_authenticated"]
                                                                                                                              T -->|yes| V{"Signature valid, HS256, claims present?"}
                                                                                                                                  V -->|"expired"| E2["401 token_expired"]
                                                                                                                                      V -->|"anything else wrong"| E3["401 invalid_token"]
                                                                                                                                          V -->|yes| U{"User row exists?"}
                                                                                                                                              U -->|no| E3
                                                                                                                                                  U -->|yes| ACT{"is_active?"}
                                                                                                                                                      ACT -->|no| E4["403 account_disabled"]
                                                                                                                                                          ACT -->|yes| W{"POST, PATCH or DELETE?"}
                                                                                                                                                              W -->|no| OK["Route runs"]
                                                                                                                                                                  W -->|yes| ADM{"role = admin?"}
                                                                                                                                                                      ADM -->|no| E5["403 admin_required"]
                                                                                                                                                                          ADM -->|yes| OK
                                                                                                                                                                          ```

                                                                                                                                                                          | Route | Who |
                                                                                                                                                                          | --- | --- |
                                                                                                                                                                          | `POST /api/auth/register`, `POST /api/auth/login` | Anyone |
                                                                                                                                                                          | `GET /api/auth/me` | Any logged-in, active user |
                                                                                                                                                                          | `GET /api/products`, `GET /api/products/{id}` | Any logged-in, active user |
                                                                                                                                                                          | `POST`, `PATCH`, `DELETE` on products | Admins only |
                                                                                                                                                                          | `/health`, `/api/docs` | Anyone (`/health` isn't reachable through nginx) |

                                                                                                                                                                          **All checks happen before the route runs.** That has two effects worth noticing:

                                                                                                                                                                          - An anonymous or non-admin request is rejected **before** the product is looked up, so it can't learn whether a product exists. `DELETE /api/products/999999` as a regular user gives **403**, not 404.
                                                                                                                                                                          - A cached product list is still protected: the auth dependency runs before the cache is consulted. Verified: a product that was in the cache returned 401 without a token.

                                                                                                                                                                          **The role comes from the database, live.** Verified with one unchanged token: as a `user`, `PATCH` gave 403; after promoting the account with `create_admin`, the same token gave 200; after demoting it in `psql`, 403 again.

                                                                                                                                                                          ---

                                                                                                                                                                          ## 6. Error handling

                                                                                                                                                                          Every auth error has a human-readable `detail` and a stable, machine-readable `code`. Clients branch on `code`, so messages can be reworded without breaking them.

                                                                                                                                                                          ```json
                                                                                                                                                                          {"detail": "Token has expired", "code": "token_expired"}
                                                                                                                                                                          ```

                                                                                                                                                                          | Situation | Status | `code` | Notes |
                                                                                                                                                                          | --- | --- | --- | --- |
                                                                                                                                                                          | No token | 401 | `not_authenticated` | `WWW-Authenticate: Bearer` |
                                                                                                                                                                          | Expired token | 401 | `token_expired` | `WWW-Authenticate: Bearer` |
                                                                                                                                                                          | Forged, malformed, `alg: none`, or user deleted | 401 | `invalid_token` | One code for all of them; an attacker learns nothing about which check failed |
                                                                                                                                                                          | Wrong password **or** unknown email | 401 | `invalid_credentials` | Identical response for both |
                                                                                                                                                                          | Disabled account | 403 | `account_disabled` | At login, only after a **correct** password |
                                                                                                                                                                          | Regular user tries to write | 403 | `admin_required` | |
                                                                                                                                                                          | Email already registered | 409 | `email_taken` | |
                                                                                                                                                                          | Invalid request body | 422 | `validation_error` | The submitted values are never echoed back |

                                                                                                                                                                          **Every 401 carries `WWW-Authenticate: Bearer`**, as HTTP requires: it tells the client which kind of credentials to send.

                                                                                                                                                                          **Login doesn't reveal which emails exist.** Wrong password and unknown email give the same status, body and headers. Timing could still leak it: verifying a real hash takes ~70 ms, while returning immediately for a missing user would take ~1 ms. So for an unknown email the server verifies the password against a **dummy hash** anyway. Measured after warm-up, both cases took about 70-80 ms. (The first measurement showed 263 ms vs 70 ms; repeated, alternating requests showed that was a cold-start effect.)

                                                                                                                                                                          **Registration does reveal it.** A duplicate email gets a 409. That's an accepted trade-off: a registration form has to tell a real user their email is taken. Production systems avoid this with email verification ("we've sent you a link"), which this project doesn't have.

                                                                                                                                                                          **A disabled account is only reported after a correct password.** Otherwise anyone could find out which accounts are disabled by trying them with a wrong password.

                                                                                                                                                                          **Validation errors don't echo the input.** FastAPI's default 422 includes each invalid value under `input`, which for registration meant the password, ending up in responses, browser devtools and logs. A custom handler removes `input` from every validation error and keeps `type`, `loc`, `msg` and `ctx`, so the error is still useful.

                                                                                                                                                                          **`APIError` subclasses `HTTPException`.** If its handler were ever missing, FastAPI would still return the right 401 or 403 (only without `code`), instead of a 500.

                                                                                                                                                                          **Brute force:** login is covered by the existing rate limiter, 10 requests per minute per IP, shared with all other API routes.

                                                                                                                                                                          ---

                                                                                                                                                                          ## 7. Database schema changes

                                                                                                                                                                          One new migration, `app/migrations/005_create_users.sql`:

                                                                                                                                                                          ```sql
                                                                                                                                                                          CREATE TYPE user_role AS ENUM ('user', 'admin');

                                                                                                                                                                          CREATE TABLE users (
                                                                                                                                                                              id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                                                                                                                                                                                  email         VARCHAR(254) NOT NULL,
                                                                                                                                                                                      password_hash TEXT NOT NULL,
                                                                                                                                                                                          role          user_role NOT NULL DEFAULT 'user',
                                                                                                                                                                                              is_active     BOOLEAN NOT NULL DEFAULT true,
                                                                                                                                                                                                  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
                                                                                                                                                                                                  );

                                                                                                                                                                                                  CREATE UNIQUE INDEX idx_users_email_lower ON users (lower(email));
                                                                                                                                                                                                  ```

                                                                                                                                                                                                  ```mermaid
                                                                                                                                                                                                  erDiagram
                                                                                                                                                                                                      users {
                                                                                                                                                                                                              uuid id PK "gen_random_uuid()"
                                                                                                                                                                                                                      varchar email "not null, max 254, unique on lower(email)"
                                                                                                                                                                                                                              text password_hash "not null, argon2id string"
                                                                                                                                                                                                                                      user_role role "enum user or admin, default user"
                                                                                                                                                                                                                                              boolean is_active "not null, default true"
                                                                                                                                                                                                                                                      timestamptz created_at "default now()"
                                                                                                                                                                                                                                                          }
                                                                                                                                                                                                                                                          ```

                                                                                                                                                                                                                                                          | Decision | Why |
                                                                                                                                                                                                                                                          | --- | --- |
                                                                                                                                                                                                                                                          | **UUID primary key** | User ids appear in tokens, which anyone can read. Sequential ids would reveal how many users exist and invite guessing; random UUIDs don't. Products keep integer ids. |
                                                                                                                                                                                                                                                          | **`user_role` ENUM** | The database itself refuses any value other than `user` or `admin` (tested: `'superuser'` is rejected). Adding a role later is a new migration. |
                                                                                                                                                                                                                                                          | **Unique index on `lower(email)`** | `Hemesh@Example.com` and `hemesh@example.com` can't both register. The API also lowercases emails before storing and looking them up, so queries use `WHERE lower(email) = %s` and the index serves them. |
                                                                                                                                                                                                                                                          | **`VARCHAR(254)`** | The maximum length of an email address in practice. |
                                                                                                                                                                                                                                                          | **`password_hash TEXT`** | Argon2 strings vary in length with the settings. |
                                                                                                                                                                                                                                                          | **`is_active`** | Lets an admin disable an account without deleting it; checked on every request. |
                                                                                                                                                                                                                                                          | **No foreign keys to products** | Products don't record who created them. That would be a separate change (a `created_by` column). |

                                                                                                                                                                                                                                                          Verified in `psql` before writing any Python: a valid insert filled in the defaults; a duplicate email in different case violated `idx_users_email_lower`; an invalid role and a missing hash were rejected.

                                                                                                                                                                                                                                                          ---

                                                                                                                                                                                                                                                          ## 8. Creating the first admin

                                                                                                                                                                                                                                                          Registration always creates a `user`; the API has no way to create an admin, by design. The first admin comes from a command-line script:

                                                                                                                                                                                                                                                          ```bash
                                                                                                                                                                                                                                                          docker compose exec api python -m app.create_admin admin@example.com
                                                                                                                                                                                                                                                          ```

                                                                                                                                                                                                                                                          - If the email already exists, that user is **promoted** and keeps their password.
                                                                                                                                                                                                                                                          - Otherwise, the script asks for a password **twice, without showing it** (`getpass`), validates it with the same rules as registration, and creates the account with `role = admin`.
                                                                                                                                                                                                                                                          - The email is an argument, but the password is never on the command line, because commands are saved in shell history and visible to other users in the process list.

                                                                                                                                                                                                                                                          ---

                                                                                                                                                                                                                                                          ## 9. Frontend

                                                                                                                                                                                                                                                          - A login form; the token is stored in **`sessionStorage`**. It survives a page refresh but not closing the tab, and isn't shared between tabs.
                                                                                                                                                                                                                                                          - Every API call sends `Authorization: Bearer <token>`. On load, the page calls `/api/auth/me` to check the stored token and shows "Logged in as … (role)".
                                                                                                                                                                                                                                                          - When a session ends, the login form explains why, based on `code`: "Your session has expired" (`token_expired`), "Your account has been disabled" (`account_disabled`), or a general "Please log in again". `admin_required` does **not** log the user out: the session is fine, only that action isn't allowed.
                                                                                                                                                                                                                                                          - All text from the API is inserted with `textContent`. That matters more now: any script injected into the page could read the token from `sessionStorage`.

                                                                                                                                                                                                                                                          ---

                                                                                                                                                                                                                                                          ## 10. Testing

                                                                                                                                                                                                                                                          `tests/test_auth.py`, 29 tests, run with the rest of the suite:

                                                                                                                                                                                                                                                          ```bash
                                                                                                                                                                                                                                                          docker compose run --rm --build test
                                                                                                                                                                                                                                                          ```

                                                                                                                                                                                                                                                          | Area | What's proved |
                                                                                                                                                                                                                                                          | --- | --- |
                                                                                                                                                                                                                                                          | Registration | 201 without password fields; email stored lowercase; duplicate in another case → 409; short password → 422 without echoing it; `role` in the body → 422 and no user created |
                                                                                                                                                                                                                                                          | Password storage | Stored as `$argon2id$...`, not the password; same password → different hashes |
                                                                                                                                                                                                                                                          | Login | Token contains only `sub`, `iat`, `exp`, with the configured lifetime; wrong password and unknown email give identical responses; email is case-insensitive; disabled account → 403 only with the right password |
                                                                                                                                                                                                                                                          | Tokens | Missing, expired, wrong secret, `alg: none` and garbage tokens → 401 with the right code and `WWW-Authenticate`; a deleted user's token → 401 |
                                                                                                                                                                                                                                                          | Authorization | Users can read; users get 403 on create, update and delete; anonymous writes get 401, not 403; admins pass the admin check |
                                                                                                                                                                                                                                                          | Live role and status | Promote then demote with one token: 403 → 404 → 403; disabling an account stops its token immediately |
                                                                                                                                                                                                                                                          | Public route | `/health` needs no token |

                                                                                                                                                                                                                                                          **How the tests switch identity.** One test client; each request picks its identity with a header (`headers=bearer(user_token)`). A fixture removes the client's default admin header to act as an anonymous caller.

                                                                                                                                                                                                                                                          **Bad tokens are built directly**, not by waiting: an expired token is signed with `exp` an hour in the past; the `alg: none` token is assembled by hand, so the test doesn't depend on whether the JWT library is willing to create one.

                                                                                                                                                                                                                                                          **"Did it get past the admin check?"** is tested with a `PATCH` to a product that doesn't exist: **403** means stopped by the admin check, **404** means it got through and then the product wasn't found. No test depends on seed data.

                                                                                                                                                                                                                                                          **What the tests caught.** The first run had 4 failures: `register` and `login` still raised plain `HTTPException`, so their errors had no `code`. Manual checks had looked only at status codes and messages, which were correct. The tests check the full contract.

                                                                                                                                                                                                                                                          **Not unit-tested:** login timing. Timing tests are unreliable on shared machines; it was measured by hand instead (section 6).

                                                                                                                                                                                                                                                          **The existing product tests** run as an admin, since they test product behaviour, not permissions.

                                                                                                                                                                                                                                                          ---

                                                                                                                                                                                                                                                          ## 11. Decisions

                                                                                                                                                                                                                                                          | Area | Chosen | Alternatives considered | Why |
                                                                                                                                                                                                                                                          | --- | --- | --- | --- |
                                                                                                                                                                                                                                                          | Session mechanism | **JWT** (required by the task) | Server-side sessions | Stateless verification; trade-off: no server-side revocation |
                                                                                                                                                                                                                                                          | Password hash | **argon2id** via `pwdlib`, library defaults | bcrypt | Memory-hard; no 72-byte limit |
                                                                                                                                                                                                                                                          | Password rules | **8-128 characters, no composition rules** | Complexity rules | NIST guidance; the maximum limits hashing cost |
                                                                                                                                                                                                                                                          | Email | **`EmailStr`**, lowercased, unique on `lower(email)` | Case-sensitive emails | One account per address however it's typed |
                                                                                                                                                                                                                                                          | Duplicate email | **409 `email_taken`** | A generic success message | Honest for real users; no email verification to hide behind |
                                                                                                                                                                                                                                                          | User id | **UUID** | Integer identity | Ids appear in tokens; don't reveal counts |
                                                                                                                                                                                                                                                          | Roles | **PostgreSQL ENUM** `user`/`admin` | Text + `CHECK`, a roles table | Enforced by the database; two fixed roles |
                                                                                                                                                                                                                                                          | Disabling users | **`is_active`** column | Deleting the row | Reversible; keeps the record |
                                                                                                                                                                                                                                                          | Login format | **OAuth2 password form** | JSON body | Works with Swagger's Authorize button |
                                                                                                                                                                                                                                                          | Token lifetime | **12 hours**, configurable; no refresh tokens | 15 min + refresh tokens | Simple; the window is limited by the live `is_active` check |
                                                                                                                                                                                                                                                          | Token contents | **`sub`, `iat`, `exp` only** | Role and email in the token | Readable by anyone; role must stay live |
                                                                                                                                                                                                                                                          | Role and status | **Read from the database on every request** | Trust the token | Demote and disable take effect immediately |
                                                                                                                                                                                                                                                          | Signing | **HS256**, secret in `.env`, ≥ 32 characters enforced at startup; only HS256 accepted | RS256 key pair | One service signs and verifies; no key distribution needed |
                                                                                                                                                                                                                                                          | JWT library | **PyJWT** | python-jose | Maintained, small |
                                                                                                                                                                                                                                                          | Wrong credentials | **One 401 message + dummy hash** | Separate "unknown email" / "wrong password" | No account enumeration, by content or timing |
                                                                                                                                                                                                                                                          | Disabled account at login | **403, after the password check** | Before it | Doesn't reveal disabled accounts to strangers |
                                                                                                                                                                                                                                                          | What's protected | **All product routes need login; writes need admin** | Public reads | Task: "protect selected endpoints"; reads now need an account |
                                                                                                                                                                                                                                                          | Frontend token storage | **`sessionStorage`** | `localStorage`, an HttpOnly cookie | Survives refresh, not the tab; cookies would need CSRF protection |
                                                                                                                                                                                                                                                          | First admin | **`create_admin` script**, hidden password prompt | SQL by hand, an environment variable, "first user is admin" | Repeatable; reuses validation; no password in history |
                                                                                                                                                                                                                                                          | Error format | **`detail` + stable `code`** | `detail` only | Clients branch on codes, not text |
                                                                                                                                                                                                                                                          | Validation errors | **Strip `input` everywhere** | Strip only password fields | One rule; secrets never echoed |
                                                                                                                                                                                                                                                          | Test identities | **One client + per-request headers** | One client fixture per role | Shared setup; can change role mid-test |

                                                                                                                                                                                                                                                          ---

                                                                                                                                                                                                                                                          ## 12. Limitations, and what production would add

                                                                                                                                                                                                                                                          | Limitation | Production approach |
                                                                                                                                                                                                                                                          | --- | --- |
                                                                                                                                                                                                                                                          | No server-side logout or token revocation | Short-lived access tokens plus revocable refresh tokens, or a token deny-list |
                                                                                                                                                                                                                                                          | A stolen token works for up to 12 hours | Shorter lifetimes with refresh tokens; HttpOnly cookies to keep tokens away from page scripts |
                                                                                                                                                                                                                                                          | Registration reveals existing emails (409) | Email verification with a neutral "check your inbox" response |
                                                                                                                                                                                                                                                          | No password reset or change | Time-limited reset links sent by email |
                                                                                                                                                                                                                                                          | No per-account lockout | Exponential back-off per account, on top of the per-IP rate limit |
                                                                                                                                                                                                                                                          | One shared HS256 secret; rotating it logs everyone out | Key ids (`kid`) with several active keys, or RS256 with published public keys |
                                                                                                                                                                                                                                                          | No admin UI for roles | Admin-only endpoints to list, promote and disable users |
                                                                                                                                                                                                                                                          | Products don't record who changed them | A `created_by` / `updated_by` column, or an audit log table |