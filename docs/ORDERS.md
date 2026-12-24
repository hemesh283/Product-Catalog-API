# Orders, transactions and concurrency

How the Product Catalog API sells products without ever selling the same unit twice: the order tables, the transaction that places an order, the race conditions found and fixed, and the tests that prove it.

## What happens when several people buy the last unit at the same moment?

**Exactly one gets it. The others get a clear `409 insufficient_stock`.** The stock check and the deduction are one SQL statement, so there is no gap between them for another buyer to slip into:

```sql
UPDATE products
SET stock = stock - 1
WHERE id = 3 AND deleted_at IS NULL AND stock >= 1
RETURNING id, name, price_paise;
```

| Moment | Buyer A | Buyer B | Stock |
| --- | --- | --- | --- |
| 1 | `UPDATE` locks the row, sets stock to 0 | | 1 (A has not committed) |
| 2 | | `UPDATE` waits for A's lock | 1 |
| 3 | Creates the order, commits, releases the lock | | 0 |
| 4 | | PostgreSQL re-checks `stock >= 1` on the new row: false, no row updated | 0 |
| 5 | 201 Created | 409 Conflict | 0 |

## The task's requirements, and where each one lives

| Requirement | Where |
| --- | --- |
| `orders` and `order_items` tables | Migration `006_create_orders.sql`, [section 2](#2-the-schema) |
| Authenticated users place orders | `POST /api/orders` |
| Order history and details | `GET /api/orders`, `GET /api/orders/{id}`, [section 5](#5-who-can-see-what) |
| Admins view all orders and update statuses | `/api/admin/orders`, [section 6](#6-order-status-and-cancellation) |
| Validate availability and stock | Conditional `UPDATE` in `place_order`, [section 3](#3-placing-an-order) |
| Deduct stock and create the order in one transaction | `conn.transaction()` in `place_order`, [section 3](#3-placing-an-order) |
| Roll back everything if anything fails | Two rollback tests, [section 3](#3-placing-an-order) |
| Two users can't buy the same remaining stock | [Section 4](#4-concurrency-what-went-wrong-and-the-fix) |
| Tests | 71 order tests, [section 8](#8-testing) |

---

## 1. The concepts

A **transaction** groups SQL statements so that either all of them take effect or none do.

| ACID | For an order |
| --- | --- |
| **Atomicity** | Stock is deducted **and** the order exists, or neither |
| **Consistency** | Constraints always hold: no negative stock, no order line without a real product |
| **Isolation** | Two orders at the same moment don't corrupt each other. The hard part, and the focus here |
| **Durability** | Once committed, the order survives a crash |

A **race condition** is a result that depends on timing. The classic form is **check, then act**: read the stock, decide there is enough, then write. Someone else can change the stock between the read and the write.

**A transaction alone does not prevent this.** It guarantees all-or-nothing, but at PostgreSQL's default isolation level two transactions can still both read `1` before either writes.

These were reproduced by hand in two `psql` sessions before any code was written:

| Experiment | Result | Lesson |
| --- | --- | --- |
| Both read 1, both run `SET stock = 0` | Both succeed, stock 0, no error | Overselling is silent (a **lost update**) |
| Both run `SET stock = stock - 1` | The second fails `CHECK (stock >= 0)` | The second `UPDATE` waits, then uses the newest value |
| Same as the first, at `REPEATABLE READ` | The second fails: `could not serialize access` | Safe, but the application must retry the whole transaction |

---

## 2. The schema

```mermaid
erDiagram
    users ||--o{ orders : places
        order_statuses ||--o{ orders : "is in"
            orders ||--|{ order_items : contains
                products ||--o{ order_items : "is sold in"
                    orders {
                            uuid id PK "gen_random_uuid()"
                                    uuid user_id FK "not null, indexed"
                                            text status FK "default pending"
                                                    timestamptz created_at "default now()"
                                                            timestamptz updated_at "default now()"
                                                                }
                                                                    order_items {
                                                                            uuid order_id PK, FK "references orders"
                                                                                    integer product_id PK, FK "references products"
                                                                                            varchar product_name "copied at purchase"
                                                                                                    integer unit_price_paise "copied at purchase, >= 0"
                                                                                                            integer quantity "> 0"
                                                                                                                }
                                                                                                                    order_statuses {
                                                                                                                            text code PK "pending, confirmed, shipped, delivered, cancelled"
                                                                                                                                }
                                                                                                                                ```

                                                                                                                                **Why the price and name are copied into `order_items`.** An order records what happened at one moment. If it only pointed at `products`, every price change would rewrite old orders. Verified: after changing a price from 249900 to 100, four existing orders still said 249900 and a new one said 100.

                                                                                                                                **Why the total is not stored.** It is calculated from the lines when read, so it can never disagree with them. The sum uses `bigint`, because an `integer` overflows at about ₹2.1 crore.

                                                                                                                                ---

                                                                                                                                ## 3. Placing an order

                                                                                                                                `POST /api/orders` with `{"items": [{"product_id": 1, "quantity": 2}]}`. A client can't send a price: unknown fields are rejected with a 422, and the price comes from the database.

                                                                                                                                ```mermaid
                                                                                                                                sequenceDiagram
                                                                                                                                    autonumber
                                                                                                                                        participant C as Customer
                                                                                                                                            participant A as FastAPI
                                                                                                                                                participant D as PostgreSQL
                                                                                                                                                    C->>A: POST /api/orders (bearer token)
                                                                                                                                                        A->>A: Check token, validate, merge duplicates, sort by product_id
                                                                                                                                                            A->>D: BEGIN
                                                                                                                                                                loop each product
                                                                                                                                                                        A->>D: UPDATE stock WHERE stock >= quantity RETURNING name, price
                                                                                                                                                                            end
                                                                                                                                                                                alt every product had enough stock
                                                                                                                                                                                        A->>D: INSERT order, INSERT order_items
                                                                                                                                                                                                A->>D: COMMIT
                                                                                                                                                                                                        A->>A: Clear the product cache
                                                                                                                                                                                                                A-->>C: 201 Created, Location, full order
                                                                                                                                                                                                                    else a product is missing or short
                                                                                                                                                                                                                            A->>D: ROLLBACK (earlier deductions are undone)
                                                                                                                                                                                                                                    A-->>C: 422 product_not_found or 409 insufficient_stock
                                                                                                                                                                                                                                        end
                                                                                                                                                                                                                                        ```

                                                                                                                                                                                                                                        **Rollback.** The connection pool runs in autocommit mode, so without `with conn.transaction():` each `UPDATE` would be saved immediately. An order for product 1 (in stock) and product 3 (short) would then lose a unit of product 1 with no order to show for it. Inside the block, any exception undoes everything. Two tests prove it: one where stock runs out on the second product, and one where the database itself rejects the order after the stock was deducted.

                                                                                                                                                                                                                                        **Reading the price safely.** `RETURNING price_paise` comes from the row the `UPDATE` has just locked, so the price can't change between reading it and using it.

                                                                                                                                                                                                                                        **Clearing the cache: after the commit.** Before the commit, the cached stock is still correct, so clearing it achieves nothing, and another request would simply store it again. A failed order changes nothing and clears nothing.

                                                                                                                                                                                                                                        ---

                                                                                                                                                                                                                                        ## 4. Concurrency: what went wrong, and the fix

                                                                                                                                                                                                                                        The first version was deliberately naive: read the stock, check it in Python, write the new value. A test with five buyers and one unit showed the result:

                                                                                                                                                                                                                                        ```
                                                                                                                                                                                                                                        [201, 201, 201, 201, 201]    five orders for one unit, stock 0, no error
                                                                                                                                                                                                                                        ```

                                                                                                                                                                                                                                        It oversold in 4 of 5 rounds. `CHECK (stock >= 0)` didn't help, because every buyer wrote `1 - 1 = 0`, a valid value.

                                                                                                                                                                                                                                        ### Choosing the fix

                                                                                                                                                                                                                                        | Option | How | Verdict |
                                                                                                                                                                                                                                        | --- | --- | --- |
                                                                                                                                                                                                                                        | **Conditional `UPDATE`** | Check and write in one statement | **Chosen.** No gap, no retries, shortest lock. Costs a second query to explain a failure |
                                                                                                                                                                                                                                        | `SELECT ... FOR UPDATE` | Lock the row while reading it | Also passed the tests. Holds the lock longer |
                                                                                                                                                                                                                                        | Optimistic locking (`version` column) | Write only if nothing changed since reading | Losers must retry, and popular products have many losers. Not tested |
                                                                                                                                                                                                                                        | `REPEATABLE READ` | The database refuses conflicting writes | Turns conflicts into errors that need retry code |

                                                                                                                                                                                                                                        The isolation level stays at PostgreSQL's default, **read committed**, where the conditional `UPDATE` is safe.

                                                                                                                                                                                                                                        ### Deadlocks

                                                                                                                                                                                                                                        One order wants products 1 then 2, another wants 2 then 1. Each locks its first product and waits for the other's, forever. PostgreSQL detects this after about a second and cancels one of them (`deadlock detected`).

                                                                                                                                                                                                                                        **Fix: every order locks products in `product_id` order.** A deadlock needs a circle of waiting, and if everyone takes locks in the same order, no circle can form. Stopping overselling doesn't solve this by itself: with the conditional `UPDATE` but no sorting, 98 of 100 opposite pairs deadlocked. With sorting, none did.

                                                                                                                                                                                                                                        ---

                                                                                                                                                                                                                                        ## 5. Who can see what

                                                                                                                                                                                                                                        | Route | Who | Result |
                                                                                                                                                                                                                                        | --- | --- | --- |
                                                                                                                                                                                                                                        | `POST /api/orders` | Any logged-in user, admins included | 201, 409 `insufficient_stock`, 422 |
                                                                                                                                                                                                                                        | `GET /api/orders?limit=20&offset=0` | Any logged-in user | Their own orders, newest first |
                                                                                                                                                                                                                                        | `GET /api/orders/{id}` | The owner | 200, or 404 `order_not_found` |
                                                                                                                                                                                                                                        | `GET /api/admin/orders?status=pending` | Admins | Everyone's orders, with the customer's email |
                                                                                                                                                                                                                                        | `GET /api/admin/orders/{id}` | Admins | Any order |
                                                                                                                                                                                                                                        | `PATCH /api/admin/orders/{id}` | Admins | 200, or 409 `invalid_status_transition` |

                                                                                                                                                                                                                                        **Someone else's order is a 404, not a 403.** A 403 would confirm that the order exists. The check is in the SQL (`WHERE id = %s AND user_id = %s`), so "not yours" and "doesn't exist" give the same response. Order ids are random UUIDs, but a hard-to-guess id is not a permission check, because ids leak through logs and shared links.

                                                                                                                                                                                                                                        **Orders are never cached.** The cache key is only the URL, so one customer's history would be served to the next.

                                                                                                                                                                                                                                        ---

                                                                                                                                                                                                                                        ## 6. Order status and cancellation

                                                                                                                                                                                                                                        ```mermaid
                                                                                                                                                                                                                                        stateDiagram-v2
                                                                                                                                                                                                                                            [*] --> pending
                                                                                                                                                                                                                                                pending --> confirmed
                                                                                                                                                                                                                                                    pending --> cancelled
                                                                                                                                                                                                                                                        confirmed --> shipped
                                                                                                                                                                                                                                                            confirmed --> cancelled
                                                                                                                                                                                                                                                                shipped --> delivered
                                                                                                                                                                                                                                                                    delivered --> [*]
                                                                                                                                                                                                                                                                        cancelled --> [*]
                                                                                                                                                                                                                                                                        ```

                                                                                                                                                                                                                                                                        Any other change returns `409 invalid_status_transition` with the allowed ones. The rules are in `app/order_rules.py`.

                                                                                                                                                                                                                                                                        **Cancelling returns the stock** in the same transaction as the status change. Cancellation is only possible before shipping, so the goods are always still there.

                                                                                                                                                                                                                                                                        **Cancelling has a race too.** If two admins cancel the same order together, both could read `pending` and both could return the stock. `SELECT ... FOR UPDATE` on the order makes the second admin wait, then read `cancelled` and get a 409. Without the lock, both cancellations succeeded in 25 of 30 test rounds.

                                                                                                                                                                                                                                                                        **Why a different tool from stock?** Stock needs one yes-or-no condition, so one statement is enough. Here, several steps depend on the current status: checking the rules, returning stock, and explaining a refusal. Locking the row keeps that value fixed for all of them.

                                                                                                                                                                                                                                                                        ---

                                                                                                                                                                                                                                                                        ## 7. Decisions

                                                                                                                                                                                                                                                                        | Area | Chosen | Why |
                                                                                                                                                                                                                                                                        | --- | --- | --- |
                                                                                                                                                                                                                                                                        | Status storage | Lookup table with the word as its key | Typos are rejected, and reading needs no join |
                                                                                                                                                                                                                                                                        | Purchase-time copies | Unit price and product name | An order is a record, not a live view |
                                                                                                                                                                                                                                                                        | Order total | Calculated when read | Can't disagree with the lines |
                                                                                                                                                                                                                                                                        | Order lines | `PRIMARY KEY (order_id, product_id)` | One line per product |
                                                                                                                                                                                                                                                                        | Order id | UUID | Not guessable, and reveals no order count |
                                                                                                                                                                                                                                                                        | Deleting | Restricted | A product or user with orders can't be removed |
                                                                                                                                                                                                                                                                        | Request limits | 1-100 per product, 1-50 products | Stops absurd requests and huge transactions |
                                                                                                                                                                                                                                                                        | Duplicate products | Merged | Easier for clients |
                                                                                                                                                                                                                                                                        | When stock is deducted | When the order is placed | Holds the goods immediately |
                                                                                                                                                                                                                                                                        | Short stock | 409 with requested and available | The request is valid, but conflicts with the current stock |
                                                                                                                                                                                                                                                                        | Unknown or deleted product | 422 | Same rule as an unknown `category_id` |
                                                                                                                                                                                                                                                                        | Overselling | Conditional `UPDATE` | One statement, no gap |
                                                                                                                                                                                                                                                                        | Deadlocks | Lock in `product_id` order | No circle of waiting |
                                                                                                                                                                                                                                                                        | Cache | Cleared after commit; orders never cached | See sections 3 and 5 |
                                                                                                                                                                                                                                                                        | Someone else's order | 404 | Doesn't reveal that it exists |
                                                                                                                                                                                                                                                                        | Admin routes | Separate `/api/admin` router | One rule, applied to every admin route |
                                                                                                                                                                                                                                                                        | History | Summaries, `limit` and `offset` | One query, bounded size |
                                                                                                                                                                                                                                                                        | Cancellation | Admins only, before shipping, stock returned | Matches the task |

                                                                                                                                                                                                                                                                        ---

                                                                                                                                                                                                                                                                        ## 8. Testing

                                                                                                                                                                                                                                                                        ```bash
                                                                                                                                                                                                                                                                        docker compose run --rm --build test
                                                                                                                                                                                                                                                                        ```

                                                                                                                                                                                                                                                                        155 tests in total. These cover orders:

                                                                                                                                                                                                                                                                        | File | Tests | Covers |
                                                                                                                                                                                                                                                                        | --- | --- | --- |
                                                                                                                                                                                                                                                                        | `tests/test_orders.py` | 55 | Success, price copy, insufficient stock, invalid requests, rollback, cache, ownership, authorization, all 25 status combinations, stock return |
                                                                                                                                                                                                                                                                        | `tests/test_orders_concurrency.py` | 16 | Five buyers for one unit, 20 buyers for five units, opposite product orders, two admins cancelling at once |

                                                                                                                                                                                                                                                                        - **Real PostgreSQL, real threads.** Row locks and the re-check after waiting are PostgreSQL's behaviour. A fake repository would only prove that the fake works.
                                                                                                                                                                                                                                                                        - **A `Barrier` starts all requests together**, and most races run five rounds, because a race can pass once by luck.
                                                                                                                                                                                                                                                                        - **The rate limiter would interfere.** All test requests share one address, so the 11th would get a 429. Its limit is raised for the 20-buyer test only.
                                                                                                                                                                                                                                                                        - **The tests were checked by breaking the code.** Removing the transaction, the ownership check, the admin check or the cache clearing, or allowing `shipped` to `cancelled`, made at least one test fail each time.

                                                                                                                                                                                                                                                                        ---

                                                                                                                                                                                                                                                                        ## 9. Limitations, and what production would add

                                                                                                                                                                                                                                                                        | Limitation | Production approach |
                                                                                                                                                                                                                                                                        | --- | --- |
                                                                                                                                                                                                                                                                        | Sending the same request twice creates two orders | An idempotency key, so a retry returns the first order |
                                                                                                                                                                                                                                                                        | No payment step, so stock is held as soon as an order is placed | Reserve stock with a time limit, and release it if payment fails |
                                                                                                                                                                                                                                                                        | Customers can't cancel their own orders | A customer cancel route while the order is `pending` |
                                                                                                                                                                                                                                                                        | Product pages can briefly show old stock: a request that read just before a commit can store its result just after the cache is cleared. Orders are unaffected, because they always check the database | Shorter TTL for stock, or versioned cache keys |
                                                                                                                                                                                                                                                                        | Status changes keep no history | An `order_events` table with who changed what, and when |
                                                                                                                                                                                                                                                                        | Status rules live in Python, so a manual change in `psql` can bypass them | A database trigger |
                                                                                                                                                                                                                                                                        | `offset` paging can repeat an order if a new one arrives | Cursor-based paging |
                                                                                                                                                                                                                                                                        