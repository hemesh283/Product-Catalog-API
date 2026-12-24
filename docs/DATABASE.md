# Database design and indexing

What I learned integrating PostgreSQL into the Product Catalog API: how the app talks to the database, how the data is laid out, why primary keys and constraints matter, how CRUD maps onto SQL, and what an index actually changes.

## The task's questions, answered briefly

| Question | Short answer |
| --- | --- |
| How does the app connect to PostgreSQL? | Through the **psycopg 3** driver, using a **connection pool** opened once at startup. Each request borrows a connection, sends SQL with parameters, and gets rows back as Python dicts. |
| How is data stored? | In **tables** with fixed, typed columns. Each product is a **row**. Products point at categories by number through a **foreign key**. Everything lives in a Docker **named volume**, so it survives restarts. |
| What are primary keys, and why are they needed? | A column the database guarantees is **unique and never empty**, so every row can be found and referred to unambiguously. PostgreSQL also builds an index on it automatically. |
| How do CRUD operations work? | Each HTTP method maps to one SQL statement: `POST` → `INSERT`, `GET` → `SELECT`, `PATCH` → `UPDATE`, `DELETE` → `UPDATE ... SET deleted_at` (soft delete). |
| What does an index do, and when is it useful? | It's a sorted lookup structure (a B-tree) that lets PostgreSQL jump to matching rows instead of reading the whole table. It helps when a query matches a **small part** of a **large** table. |

---

## 1. How the API talks to PostgreSQL

```
route (main.py) ──► cache ──► repository.py ──► psycopg + pool ──► db:5432 (PostgreSQL)
                                                ◄── rows as dicts ◄──
```

| Piece | Where | What it does |
| --- | --- | --- |
| **Driver** | `psycopg[binary]` | Speaks PostgreSQL's network protocol; turns rows into Python values. Like a JDBC driver. |
| **Connection string** | `DATABASE_URL` in `compose.yaml` | `postgresql://user:password@db:5432/catalog`, built from `.env`, so the password lives in one uncommitted file. |
| **Connection pool** | `app/db.py` | 1-5 open connections, created once and lent to requests. Opening a connection is slow (network handshake + password check), so they're reused. |
| **Lifespan** | `app/main.py` | Opens the pool and runs migrations once at startup, before any request is accepted. If the database is unreachable, the API fails at startup rather than on the first user request. |
| **Repository** | `app/repository.py` | The only code that contains SQL. Routes call functions like `get_product(3)` and never see a query. |

**Parameterised queries.** Values are never pasted into SQL text. The query contains a placeholder (`WHERE p.id = %s`), and the value is sent separately, so a value can never be interpreted as SQL. This prevents **SQL injection**. Placeholders work only for values; names of tables or databases use `psycopg.sql.Identifier`.

**Startup order.** The `api` service has `depends_on: db: condition: service_healthy`, and the `db` service's healthcheck runs `pg_isready`, so the API only starts once PostgreSQL accepts connections.

---

## 2. How the data is stored

```mermaid
erDiagram
    categories ||--o{ products : "has"
    categories {
        integer id PK "generated always as identity"
        varchar name "unique, not null"
    }
    products {
        integer id PK "generated always as identity"
        varchar name "not null, max 200"
        integer category_id FK "references categories(id)"
        text description "not null"
        integer price_paise "not null, >= 0"
        integer stock "not null, default 0, >= 0"
        varchar image_url "not null, max 500"
        timestamptz created_at "default now()"
        timestamptz updated_at "default now()"
        timestamptz deleted_at "null = not deleted"
    }
```

| Design decision | Why |
| --- | --- |
| **Separate `categories` table + foreign key** (normalisation) | Each category name is stored once; renaming it changes one row. The database refuses a product whose category doesn't exist, and refuses to delete a category that still has products (**referential integrity**). |
| **`price_paise INTEGER`** | Money as whole paise is exact; floating-point numbers can't represent 0.1 + 0.2 exactly. |
| **`VARCHAR(200)` / `VARCHAR(500)`** | The database enforces length, and the Pydantic models use the same limits, so users get a clean 422 rather than a database error. |
| **Everything `NOT NULL`** except `deleted_at` | `NULL` means "unknown". It's only allowed where unknown has a meaning: `deleted_at IS NULL` means "not deleted". |
| **`TIMESTAMPTZ`** | Stores one absolute moment; displayed in UTC inside the container (`+00`) and convertible to IST anywhere. |
| **Named volume `db-data`** | Data lives in Docker-managed storage, outside any container, and survives `docker compose down`. Only `down -v` deletes it. |

### Constraints: defence in depth

Pydantic validates requests, and the database enforces the same rules again with `CHECK`, `NOT NULL`, `UNIQUE` and `FOREIGN KEY`. The database layer protects the data from everything, including manual `psql` sessions and future scripts that bypass the API. A test (`test_database_rejects_negative_price_without_the_api`) runs an `UPDATE` directly against the database and proves the `CHECK` constraint still blocks it.

### Migrations

Schema changes are numbered SQL files in `app/migrations/`, applied by a small runner in `app/db.py` at startup:

| File | Change |
| --- | --- |
| `001_create_tables.sql` | `categories` and `products` |
| `002_seed_products.sql` | 5 categories, 7 products (category ids looked up by name, never hard-coded) |
| `003_add_soft_delete.sql` | `deleted_at` column, added to a table that already had data |
| `004_add_category_index.sql` | Index on `products.category_id` |
| `005_create_users.sql` | `user_role` enum, `users` table, unique index on `lower(email)`, for authentication. Explained in [`AUTH.md`](AUTH.md#7-database-schema-changes) |
| `006_create_orders.sql` | `order_statuses`, `orders` and `order_items`, index on `orders.user_id`. Explained in [`ORDERS.md`](ORDERS.md#2-the-schema) |

The runner records each applied file in a `schema_migrations` table, inside the same transaction as the change, so each migration runs **exactly once** on every database. Applied migrations are never edited; a change is a new file.

---

## 3. Primary keys

`id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY`:

- **The database generates the id** from an internal counter (a **sequence**, `products_id_seq`). `ALWAYS` means a client can't supply its own id.
- **Unique and never empty**, so every row can be addressed (`GET /api/products/3`) and referred to by other tables (`category_id`).
- **Automatically indexed** (`products_pkey`), so looking up one product by id is fast at any size.
- **Ids have gaps, by design.** The counter hands out a number *before* the row's rules are checked and never takes one back, even when the insert fails or is rolled back. In this project id 9 was used up by an insert rejected by the foreign key. Ids identify rows; they don't count them.
- **The counter survives restarts.** It's stored in the volume with the rows, so after a restart the next id continues where it left off.

---

## 4. CRUD

| Operation | HTTP | SQL | Success | Errors |
| --- | --- | --- | --- | --- |
| Create | `POST /api/products` | `INSERT ... RETURNING id` | 201 + `Location` header | 422 invalid body or unknown `category_id` |
| Read all | `GET /api/products[?category_id=N]` | `SELECT ... JOIN categories` | 200 (empty list if no match) | 422 non-integer filter |
| Read one | `GET /api/products/{id}` | same, `AND p.id = %s` | 200 | 404 |
| Update price | `PATCH /api/products/{id}` | `UPDATE ... SET price_paise, updated_at = now()` | 200 | 404, 422 unknown fields |
| Delete | `DELETE /api/products/{id}` | `UPDATE ... SET deleted_at = now()` | 204, no body | 404 (also on a second delete) |

- **Soft delete:** rows are marked, never removed. Every read goes through one shared query that contains `WHERE p.deleted_at IS NULL`, so no query can forget to hide deleted products.
- **`updated_at` must be set explicitly.** `DEFAULT now()` only applies on insert.
- **One atomic statement per write.** `UPDATE ... WHERE id = %s AND deleted_at IS NULL RETURNING id` checks existence and changes the row in one step, so nothing can change in between a check and a write.
- **Cache invalidation:** any successful write clears the whole TTL cache. Writes are rare and reads are frequent, so a briefly cold cache is cheap, and filtered lists (`?category_id=...`) can never be left stale. Before this, an edit made in `psql` stayed invisible for up to 30 seconds.

---

## 5. Indexing

### What an index is

Without an index, finding "products in category 5" means reading **every row** and checking each one: a **sequential scan**. Like finding every mention of a word by reading the whole book.

An index is a separate, **sorted** structure (a **B-tree**) mapping each `category_id` value to the rows that have it. Like the index at the back of a book: look the word up, go straight to the pages.

PostgreSQL's **planner** estimates the cost of each possible strategy and picks the cheapest. **`EXPLAIN`** shows the chosen plan; **`EXPLAIN ANALYZE`** also runs the query and reports real timings.

### The experiment

A throwaway table, `products_lab`, with the same columns as `products` and 200,000 rows, built so two cases can be compared in one table:

| Category | Rows | Share | Layout on disk |
| --- | --- | --- | --- |
| 1 ("popular") | 60,000 | 30% | Inserted first, so stored together |
| 5 ("rare") | about 1,400 | 0.7% | Every 100th row, spread across the table |

The table is 30 MB, stored in 3,846 pages of 8 KB.

### Results

| Query | Before: no index | After: index on `category_id` |
| --- | --- | --- |
| **Category 5** (rare, 0.7%) | Parallel Seq Scan (2 workers), **3,846 pages**, 198,600 rows read and discarded, **20.9 ms** | **Index Scan**, **1,403 pages**, nothing discarded, **2.6 ms** (about 8× faster) |
| **Category 1** (popular, 30%) | Seq Scan, **3,846 pages**, 140,000 rows discarded, **32.6 ms** | **Bitmap Heap Scan**, **1,205 pages**, **15.9 ms** (about 2× faster) |

The index costs **1,400 kB**, about 5% of the table's size. Timings are from one run on a laptop and vary; the page counts are the reliable comparison.

![EXPLAIN ANALYZE before the index](screenshots/indexing-before.png)

![EXPLAIN ANALYZE after the index](screenshots/indexing-after.png)

### What changed, and why

- **`Filter` became `Index Cond`.** Before, PostgreSQL read every row and tested `category_id = 5`; `Rows Removed by Filter` showed the wasted work. After, it looked the value up in the B-tree and went straight to the matching rows, and that line disappeared.
- **Rare category: about one page per row.** The 1,400 matches are spread out, roughly one per page, so the index scan read about 1,400 table pages plus 3 index pages. Still far fewer than 3,846.
- **Popular category: a Bitmap Heap Scan.** With 60,000 matches, fetching rows one by one would jump around too much. Instead PostgreSQL used the index to mark which pages contain matches (the bitmap), then read just those pages in physical order. Because category 1's rows were inserted first, they sit together in the first 1,153 pages, and the other 2,693 were skipped.
- **Selectivity and clustering both matter.** An index helps when the matching rows occupy **few pages**. That depends on how many rows match (selectivity) and how spread out they are on disk (clustering, which the planner tracks as *correlation*). If the popular category's rows had been scattered randomly, nearly every page would contain a match and a sequential scan would win, even with the index.

### On the real, tiny table

| Plan for `category_id = 1` on `products` (about 10 rows) | Estimated cost | Pages |
| --- | --- | --- |
| Seq Scan (the planner's choice) | **1.11** | 1 |
| Index Scan (forced with `SET enable_seqscan = off`) | **8.15** | 2 |

The whole table fits on one page, so reading it directly is cheaper than reading the index page and then the table page. The planner ignores the index, correctly. The index is still worth having: it costs almost nothing now and is used automatically once the table grows.

### When an index is useful

| Use one when | Avoid or think twice when |
| --- | --- |
| The column is often used to **filter**, **join** or **sort** | The table is small (a few pages) |
| Queries return a **small fraction** of a **large** table | Queries usually return a large share of the table |
| The column is a **foreign key** (PostgreSQL doesn't index these automatically) | The table is written far more often than it's read |

Every index speeds up some reads but **slows every write** (`INSERT`, `UPDATE`, `DELETE` must update the index too) and **takes disk space**. In production, building an index on a large, busy table uses `CREATE INDEX CONCURRENTLY` to avoid blocking writes; that can't run inside a transaction, which is why this project's migration uses the plain form.

### Reproduce it

With the stack running, from the project root:

```bash
docker compose exec -T db psql -U catalog -d catalog < scripts/indexing_lab.sql
```

- `-T` turns off the interactive terminal so the script can be fed in through `<`.
- The script builds `products_lab`, runs every query above before and after creating the index, shows the plan on the real table, and drops `products_lab` at the end. The real `products` table is never changed.
- Your timings will differ; compare the plan types and page counts (`Buffers`).

---

## 6. Testing and persistence

- **API tests run against a real PostgreSQL database**, `catalog_test`, on the same server but separate from `catalog`. `docker compose run --rm test` runs all 155 tests inside the `test` image.
- **Before each test**, the tables are emptied with `TRUNCATE order_items, orders, products, categories, users RESTART IDENTITY CASCADE` and re-seeded from `002_seed_products.sql`, so every test starts with products 1-7 and the next new id is always 8. A guard refuses to run unless the database name ends in `_test`.
- **Truncate-and-re-seed was chosen over transaction rollback**, because the app borrows its own pooled connections, `now()` doesn't advance inside a single transaction (so `updated_at > created_at` couldn't be tested), and rollback doesn't return used ids.
- **Mutation testing** confirmed the new tests catch removed cache invalidation, a missing `updated_at = now()`, and a missing soft-delete filter.
- **`scripts/check_persistence.sh`** logs in as an admin, creates a product through the API, runs `docker compose down`, starts the stack again, and checks the product is still there. It passed: the row, and the id counter, both survived in the named volume.