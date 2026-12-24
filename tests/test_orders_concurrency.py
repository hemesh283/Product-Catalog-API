from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app import main, repository
from app.db import pool
from app.rate_limiter import FixedWindowRateLimiter

BUYERS = 5
ROUNDS = 5
PRODUCT_ID = 3


def order_at_the_same_moment(client, bodies):
    barrier = Barrier(len(bodies))

    def buy(body):
        barrier.wait()
        return client.post("/api/orders", json=body)

    with ThreadPoolExecutor(max_workers=len(bodies)) as executor:
        return list(executor.map(buy, bodies))


@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_last_unit_is_sold_only_once(client, round_number):
    with pool.connection() as conn:
        conn.execute("UPDATE products SET stock = 1 WHERE id = %s", (PRODUCT_ID,))

    body = {"items": [{"product_id": PRODUCT_ID, "quantity": 1}]}
    responses = order_at_the_same_moment(client, [body] * BUYERS)

    statuses = sorted(response.status_code for response in responses)
    assert statuses == [201] + [409] * (BUYERS - 1)
    assert repository.get_product(PRODUCT_ID).stock == 0

@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_opposite_product_orders_do_not_deadlock(client, round_number):
    earbuds_first = {"items": [{"product_id": 1, "quantity": 1}, {"product_id": 2, "quantity": 1}]}
    keyboard_first = {"items": [{"product_id": 2, "quantity": 1}, {"product_id": 1, "quantity": 1}]}

    responses = order_at_the_same_moment(client, [earbuds_first, keyboard_first])

    assert [response.status_code for response in responses] == [201, 201]

@pytest.mark.parametrize("round_number", range(ROUNDS))
def test_cancelling_twice_returns_stock_once(client, round_number):
    stock_before = repository.get_product(PRODUCT_ID).stock
    order = client.post(
        "/api/orders", json={"items": [{"product_id": PRODUCT_ID, "quantity": 2}]}
    ).json()
    barrier = Barrier(2)

    def cancel(_):
        barrier.wait()
        return client.patch(f"/api/admin/orders/{order['id']}", json={"status": "cancelled"})

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(cancel, range(2)))

    assert sorted(response.status_code for response in responses) == [200, 409]
    assert repository.get_product(PRODUCT_ID).stock == stock_before

def test_twenty_buyers_for_five_units(client, monkeypatch):
    # 20 requests from one address would hit the limit of 10, so raise it for this test only.
    monkeypatch.setattr(main, "rate_limiter", FixedWindowRateLimiter(limit=100, window_seconds=60))
    with pool.connection() as conn:
        conn.execute("UPDATE products SET stock = 5 WHERE id = %s", (PRODUCT_ID,))

    body = {"items": [{"product_id": PRODUCT_ID, "quantity": 1}]}
    responses = order_at_the_same_moment(client, [body] * 20)

    statuses = [response.status_code for response in responses]
    assert statuses.count(201) == 5
    assert statuses.count(409) == 15
    assert repository.get_product(PRODUCT_ID).stock == 0