from uuid import UUID, uuid4

import pytest
from psycopg.errors import ForeignKeyViolation

from app import repository
from app.db import pool
from app.models import OrderItemCreate
from app.security import create_access_token

EARBUDS, KEYBOARD, MONITOR = 1, 2, 3
MISSING_ORDER = "00000000-0000-0000-0000-000000000000"
STATUSES = ["pending", "confirmed", "shipped", "delivered", "cancelled"]
# Written out again on purpose: importing the app's rules would make the test agree with any bug.
ALLOWED = {
    ("pending", "confirmed"),
    ("pending", "cancelled"),
    ("confirmed", "shipped"),
    ("confirmed", "cancelled"),
    ("shipped", "delivered"),
}


# ---------- Helpers and fixtures ----------

def run_sql(query: str, params: tuple = ()) -> None:
    with pool.connection() as conn:
        conn.execute(query, params)


def set_stock(product_id: int, stock: int) -> None:
    run_sql("UPDATE products SET stock = %s WHERE id = %s", (stock, product_id))


def stock_of(product_id: int) -> int:
    return repository.get_product(product_id).stock


def count_orders() -> int:
    with pool.connection() as conn:
        return conn.execute("SELECT count(*) AS n FROM orders").fetchone()["n"]


def items(*pairs: tuple[int, int]) -> dict:
    return {"items": [{"product_id": p, "quantity": q} for p, q in pairs]}


def customer_headers(email: str) -> dict[str, str]:
    user = repository.create_user(email, "not-a-real-hash")
    return {"Authorization": f"Bearer {create_access_token(user.id)}"}


@pytest.fixture
def alice(db):
    return customer_headers("alice@example.com")


@pytest.fixture
def bob(db):
    return customer_headers("bob@example.com")


@pytest.fixture
def place(client, alice):
    """Place an order as Alice. The client itself is logged in as an admin."""

    def _place(*pairs, headers=alice):
        return client.post("/api/orders", json=items(*pairs), headers=headers)

    return _place


# ---------- Placing an order ----------

def test_order_is_created_and_stock_is_deducted(place):
    earbuds, keyboard = stock_of(EARBUDS), stock_of(KEYBOARD)
    response = place((EARBUDS, 2), (KEYBOARD, 1))

    assert response.status_code == 201
    order = response.json()
    assert response.headers["location"] == f"/api/orders/{order['id']}"
    assert order["status"] == "pending"
    assert [(i["product_id"], i["quantity"], i["line_total_paise"]) for i in order["items"]] == [
        (EARBUDS, 2, 499800),
        (KEYBOARD, 1, 499900),
    ]
    assert order["total_paise"] == 999700
    assert stock_of(EARBUDS) == earbuds - 2
    assert stock_of(KEYBOARD) == keyboard - 1


def test_duplicate_products_are_merged(place):
    lines = place((EARBUDS, 1), (EARBUDS, 2)).json()["items"]
    assert [(line["product_id"], line["quantity"]) for line in lines] == [(EARBUDS, 3)]


def test_old_order_keeps_its_price(client, alice, place):
    order = place((EARBUDS, 1)).json()
    client.patch(f"/api/products/{EARBUDS}", json={"price_paise": 100})

    old = client.get(f"/api/orders/{order['id']}", headers=alice).json()
    assert old["items"][0]["unit_price_paise"] == 249900
    assert place((EARBUDS, 1)).json()["items"][0]["unit_price_paise"] == 100


def test_last_units_can_be_bought(place):
    set_stock(MONITOR, 3)
    assert place((MONITOR, 3)).status_code == 201
    assert stock_of(MONITOR) == 0


def test_insufficient_stock_returns_409_with_amounts(place):
    set_stock(MONITOR, 2)
    response = place((MONITOR, 3))
    assert response.status_code == 409
    assert response.json() == {
        "detail": f"Not enough stock for product {MONITOR}",
        "code": "insufficient_stock",
        "product_id": MONITOR,
        "requested": 3,
        "available": 2,
    }
    assert stock_of(MONITOR) == 2


def test_unknown_product_returns_422(place):
    response = place((999999, 1))
    assert response.status_code == 422
    assert response.json()["code"] == "product_not_found"


def test_deleted_product_cannot_be_ordered(client, place):
    client.delete(f"/api/products/{EARBUDS}")
    response = place((EARBUDS, 1))
    assert response.status_code == 422
    assert response.json()["code"] == "product_not_found"


@pytest.mark.parametrize(
    "body",
    [
        {"items": []},
        items((EARBUDS, 0)),
        items((EARBUDS, 101)),
        items((EARBUDS, 60), (EARBUDS, 60)),
        {"items": [{"product_id": EARBUDS, "quantity": 1, "price_paise": 1}]},
    ],
    ids=["no-items", "quantity-0", "quantity-101", "merged-over-100", "client-price"],
)
def test_invalid_orders_are_rejected(client, alice, body):
    response = client.post("/api/orders", json=body, headers=alice)
    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert count_orders() == 0


# ---------- Rollback ----------

def test_failed_line_rolls_back_the_whole_order(place):
    set_stock(MONITOR, 5)
    earbuds = stock_of(EARBUDS)

    assert place((EARBUDS, 1), (MONITOR, 6)).status_code == 409
    assert stock_of(EARBUDS) == earbuds
    assert stock_of(MONITOR) == 5
    assert count_orders() == 0


def test_database_error_rolls_back_the_stock(db):
    earbuds = stock_of(EARBUDS)
    # Stock is deducted first; then inserting the order fails because the user doesn't exist.
    with pytest.raises(ForeignKeyViolation):
        repository.place_order(uuid4(), [OrderItemCreate(product_id=EARBUDS, quantity=1)])

    assert stock_of(EARBUDS) == earbuds
    assert count_orders() == 0


# ---------- Cache ----------

def test_product_stock_is_fresh_after_order_and_cancellation(client, place):
    url = f"/api/products/{EARBUDS}"
    before = client.get(url).json()["stock"]

    order = place((EARBUDS, 2)).json()
    assert client.get(url).json()["stock"] == before - 2

    client.patch(f"/api/admin/orders/{order['id']}", json={"status": "cancelled"})
    assert client.get(url).json()["stock"] == before


# ---------- Order history and ownership ----------

def test_history_shows_only_my_orders_newest_first(client, alice, bob, place):
    first = place((EARBUDS, 1)).json()["id"]
    second = place((EARBUDS, 2), (KEYBOARD, 1)).json()["id"]
    place((EARBUDS, 1), headers=bob)

    history = client.get("/api/orders", headers=alice).json()
    assert [order["id"] for order in history] == [second, first]
    assert history[0]["item_count"] == 3
    assert history[0]["total_paise"] == 999700

    page = client.get("/api/orders?limit=1&offset=1", headers=alice).json()
    assert [order["id"] for order in page] == [first]


def test_someone_elses_order_looks_like_a_missing_one(client, alice, bob, place):
    order_id = place((EARBUDS, 1)).json()["id"]
    assert client.get(f"/api/orders/{order_id}", headers=alice).status_code == 200

    not_mine = client.get(f"/api/orders/{order_id}", headers=bob)
    missing = client.get(f"/api/orders/{MISSING_ORDER}", headers=bob)
    assert not_mine.status_code == missing.status_code == 404
    assert not_mine.json() == missing.json()


# ---------- Authorization ----------

@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("POST", "/api/orders"),
        ("GET", "/api/orders"),
        ("GET", f"/api/orders/{MISSING_ORDER}"),
        ("GET", "/api/admin/orders"),
        ("PATCH", f"/api/admin/orders/{MISSING_ORDER}"),
    ],
)
def test_order_routes_need_a_token(client, method, url):
    del client.headers["Authorization"]
    response = client.request(method, url)
    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


@pytest.mark.parametrize(
    ("method", "url", "body"),
    [
        ("GET", "/api/admin/orders", None),
        ("GET", f"/api/admin/orders/{MISSING_ORDER}", None),
        ("PATCH", f"/api/admin/orders/{MISSING_ORDER}", {"status": "confirmed"}),
    ],
    ids=["list", "details", "update"],
)
def test_customers_cannot_use_admin_routes(client, alice, method, url, body):
    response = client.request(method, url, json=body, headers=alice)
    assert response.status_code == 403
    assert response.json()["code"] == "admin_required"


# ---------- Admin ----------

def test_admin_sees_and_filters_all_orders(client, bob, place):
    alices = place((EARBUDS, 1)).json()["id"]
    bobs = place((EARBUDS, 1), headers=bob).json()["id"]
    client.patch(f"/api/admin/orders/{bobs}", json={"status": "confirmed"})

    everyone = client.get("/api/admin/orders").json()
    assert {order["customer_email"] for order in everyone} == {"alice@example.com", "bob@example.com"}
    pending = client.get("/api/admin/orders?status=pending").json()
    assert [order["id"] for order in pending] == [alices]
    assert client.get(f"/api/admin/orders/{alices}").status_code == 200


def test_order_can_go_all_the_way_to_delivered(client, place):
    order_id = place((EARBUDS, 2)).json()["id"]
    earbuds = stock_of(EARBUDS)
    for status in ("confirmed", "shipped", "delivered"):
        response = client.patch(f"/api/admin/orders/{order_id}", json={"status": status})
        assert response.status_code == 200
        assert response.json()["status"] == status
    assert stock_of(EARBUDS) == earbuds


@pytest.mark.parametrize("new", STATUSES)
@pytest.mark.parametrize("current", STATUSES)
def test_status_rules(client, place, current, new):
    order_id = place((EARBUDS, 1)).json()["id"]
    run_sql("UPDATE orders SET status = %s WHERE id = %s", (current, order_id))

    response = client.patch(f"/api/admin/orders/{order_id}", json={"status": new})
    saved = repository.get_order(UUID(order_id)).status
    if (current, new) in ALLOWED:
        assert response.status_code == 200
        assert saved == new
    else:
        assert response.status_code == 409
        assert response.json()["code"] == "invalid_status_transition"
        assert saved == current


@pytest.mark.parametrize("current", ["pending", "confirmed"])
def test_cancelling_returns_all_stock(client, place, current):
    before = stock_of(EARBUDS), stock_of(KEYBOARD)
    order_id = place((EARBUDS, 2), (KEYBOARD, 1)).json()["id"]
    run_sql("UPDATE orders SET status = %s WHERE id = %s", (current, order_id))

    client.patch(f"/api/admin/orders/{order_id}", json={"status": "cancelled"})
    assert (stock_of(EARBUDS), stock_of(KEYBOARD)) == before


def test_unknown_order_or_status(client):
    url = f"/api/admin/orders/{MISSING_ORDER}"
    assert client.patch(url, json={"status": "confirmed"}).status_code == 404
    assert client.patch(url, json={"status": "lost"}).status_code == 422