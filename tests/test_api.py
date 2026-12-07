from datetime import datetime

import psycopg
import pytest

from app.db import pool

NEW_PRODUCT = {
    "name": "HD Webcam",
    "category_id": 2,
    "description": "1080p webcam with dual microphones.",
    "price_paise": 219900,
    "stock": 15,
    "image_url": "/images/keyboard.webp",
}


def test_health_returns_ok(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_list_products_returns_all_products(client):
    response = client.get("/api/products")
    assert response.status_code == 200
    assert len(response.json()) == 7


def test_get_product_returns_matching_product(client):
    response = client.get("/api/products/3")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == 3
    assert body["name"] == "27-inch Monitor"


def test_get_missing_product_returns_404(client):
    response = client.get("/api/products/999")
    assert response.status_code == 404
    assert response.json() == {"detail": "Product 999 not found"}


def test_invalid_product_id_returns_422(client):
    response = client.get("/api/products/abc")
    assert response.status_code == 422

# ---------- Caching ----------

def test_first_request_is_miss_then_hit(client):
    first = client.get("/api/products/3")
    second = client.get("/api/products/3")
    assert first.headers["X-Cache"] == "MISS"
    assert second.headers["X-Cache"] == "HIT"
    assert first.json() == second.json()


def test_product_list_is_cached(client):
    assert client.get("/api/products").headers["X-Cache"] == "MISS"
    assert client.get("/api/products").headers["X-Cache"] == "HIT"


def test_cache_still_hits_at_exactly_ttl(client, clock):
    client.get("/api/products/3")
    clock.advance(30)
    assert client.get("/api/products/3").headers["X-Cache"] == "HIT"


def test_cache_expires_after_ttl(client, clock):
    client.get("/api/products/3")
    clock.advance(31)
    assert client.get("/api/products/3").headers["X-Cache"] == "MISS"


def test_cache_is_separate_per_path(client):
    client.get("/api/products/3")
    assert client.get("/api/products/4").headers["X-Cache"] == "MISS"


def test_missing_product_is_not_cached(client):
    client.get("/api/products/999")
    second = client.get("/api/products/999")
    assert second.status_code == 404
    assert "X-Cache" not in second.headers


def test_health_is_not_cached(client):
    assert "X-Cache" not in client.get("/health").headers


# ---------- Rate limiting ----------

def test_eleventh_request_is_rate_limited(client):
    for _ in range(10):
        assert client.get("/api/products").status_code == 200

    response = client.get("/api/products")
    assert response.status_code == 429
    body = response.json()
    assert body["detail"] == "Rate limit exceeded. Try again later."
    assert body["limit"] == 10
    assert body["window_seconds"] == 60
    assert body["retry_after"] == 60
    assert response.headers["Retry-After"] == "60"


def test_retry_after_is_rounded_up(client, clock):
    clock.advance(15.5)
    for _ in range(10):
        client.get("/api/products")
    assert client.get("/api/products").json()["retry_after"] == 45


def test_rate_limit_resets_in_next_window(client, clock):
    for _ in range(11):
        client.get("/api/products")
    clock.advance(60)
    assert client.get("/api/products").status_code == 200


def test_rate_limit_is_shared_across_endpoints(client):
    for _ in range(10):
        client.get("/api/products")
    assert client.get("/api/products/3").status_code == 429


def test_health_is_not_rate_limited(client):
    for _ in range(10):
        client.get("/api/products")
    assert client.get("/health").status_code == 200


def test_health_requests_do_not_count_towards_limit(client):
    for _ in range(20):
        client.get("/health")
    assert client.get("/api/products").status_code == 200

def test_unprefixed_product_path_is_gone(client):
    assert client.get("/products").status_code == 404

# ---------- Create ----------

def test_create_product_returns_201_and_location(client):
    response = client.post("/api/products", json=NEW_PRODUCT)
    assert response.status_code == 201
    body = response.json()
    assert body["id"] == 8
    assert body["category"] == {"id": 2, "name": "Peripherals"}
    assert body["stock"] == 15
    assert response.headers["Location"] == "/api/products/8"


def test_created_product_appears_in_list(client):
    client.post("/api/products", json=NEW_PRODUCT)
    products = client.get("/api/products").json()
    assert len(products) == 8
    assert client.get("/api/products/8").status_code == 200


def test_create_with_unknown_category_returns_422(client):
    response = client.post("/api/products", json={**NEW_PRODUCT, "category_id": 99})
    assert response.status_code == 422
    assert response.json() == {"detail": "Category 99 does not exist"}


@pytest.mark.parametrize(
    "changes",
    [
        {"price_paise": -1},
        {"stock": -1},
        {"name": ""},
        {"name": "x" * 201},
        {"colour": "black"},
    ],
)
def test_create_rejects_invalid_body(client, changes):
    response = client.post("/api/products", json={**NEW_PRODUCT, **changes})
    assert response.status_code == 422
    assert len(client.get("/api/products").json()) == 7


def test_create_clears_cache(client):
    client.get("/api/products")
    assert client.get("/api/products").headers["X-Cache"] == "HIT"
    client.post("/api/products", json=NEW_PRODUCT)
    response = client.get("/api/products")
    assert response.headers["X-Cache"] == "MISS"
    assert len(response.json()) == 8


# ---------- Update price ----------

def test_update_price_changes_price_and_updated_at(client):
    response = client.patch("/api/products/3", json={"price_paise": 1499900})
    assert response.status_code == 200
    body = response.json()
    assert body["price_paise"] == 1499900
    assert datetime.fromisoformat(body["updated_at"]) > datetime.fromisoformat(body["created_at"])


def test_update_missing_product_returns_404(client):
    response = client.patch("/api/products/999", json={"price_paise": 100})
    assert response.status_code == 404


def test_update_rejects_fields_other_than_price(client):
    response = client.patch("/api/products/3", json={"price_paise": 100, "stock": 5})
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "extra_forbidden"


def test_update_clears_cache(client):
    client.get("/api/products/3")
    assert client.get("/api/products/3").headers["X-Cache"] == "HIT"
    client.patch("/api/products/3", json={"price_paise": 1499900})
    response = client.get("/api/products/3")
    assert response.headers["X-Cache"] == "MISS"
    assert response.json()["price_paise"] == 1499900


# ---------- Soft delete ----------

def test_delete_returns_204_then_product_is_gone(client):
    response = client.delete("/api/products/3")
    assert response.status_code == 204
    assert response.content == b""
    assert client.get("/api/products/3").status_code == 404


def test_delete_twice_returns_404(client):
    client.delete("/api/products/3")
    assert client.delete("/api/products/3").status_code == 404


def test_deleted_product_is_hidden_from_list(client):
    client.delete("/api/products/3")
    ids = [product["id"] for product in client.get("/api/products").json()]
    assert ids == [1, 2, 4, 5, 6, 7]


def test_delete_is_soft(client):
    client.delete("/api/products/3")
    with pool.connection() as conn:
        row = conn.execute("SELECT deleted_at FROM products WHERE id = 3").fetchone()
    assert row is not None
    assert row["deleted_at"] is not None


def test_cannot_update_deleted_product(client):
    client.delete("/api/products/3")
    response = client.patch("/api/products/3", json={"price_paise": 100})
    assert response.status_code == 404


# ---------- Category filter ----------

def test_filter_by_category(client):
    products = client.get("/api/products?category_id=1").json()
    assert [product["id"] for product in products] == [1, 7]
    assert all(product["category"]["name"] == "Audio" for product in products)


def test_filter_unknown_category_returns_empty_list(client):
    response = client.get("/api/products?category_id=99")
    assert response.status_code == 200
    assert response.json() == []


def test_filter_invalid_category_returns_422(client):
    assert client.get("/api/products?category_id=abc").status_code == 422


def test_filtered_lists_are_cached_separately(client):
    assert client.get("/api/products?category_id=1").headers["X-Cache"] == "MISS"
    assert client.get("/api/products?category_id=2").headers["X-Cache"] == "MISS"
    assert client.get("/api/products?category_id=1").headers["X-Cache"] == "HIT"


# ---------- Database constraints (defence in depth) ----------

def test_database_rejects_negative_price_without_the_api(db):
    with pool.connection() as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("UPDATE products SET price_paise = -1 WHERE id = 1")