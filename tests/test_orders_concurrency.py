from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app import repository
from app.db import pool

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