import base64
import json
import time

import jwt
import pytest

from app import repository, security
from app.db import pool

PASSWORD = "test-password-123"
PASSWORD_HASH = security.hash_password(PASSWORD)
MISSING_PRODUCT = "/api/products/999999"
NEW_PRODUCT = {
    "name": "Auth test product",
    "category_id": 1,
    "description": "x",
    "price_paise": 100,
    "image_url": "/images/earbuds.webp",
}


# ---------- Helpers ----------

def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def run_sql(query: str, params: tuple) -> None:
    with pool.connection() as conn:
        conn.execute(query, params)


def register(client, email, password=PASSWORD, **extra):
    return client.post("/api/auth/register", json={"email": email, "password": password, **extra})


def login(client, email, password):
    return client.post("/api/auth/login", data={"username": email, "password": password})


def b64url(data: dict) -> str:
    raw = json.dumps(data, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


# ---------- Fixtures ----------

@pytest.fixture
def user(db):
    return repository.create_user("user@example.com", PASSWORD_HASH)


@pytest.fixture
def user_token(user):
    return security.create_access_token(user.id)


@pytest.fixture
def anonymous(client):
    client.headers.pop("Authorization", None)
    return client


# ---------- Registration ----------

def test_register_returns_201_without_password_fields(anonymous):
    response = register(anonymous, "new@example.com")
    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "new@example.com"
    assert body["role"] == "user"
    assert body["is_active"] is True
    assert "password" not in body
    assert "password_hash" not in body


def test_register_stores_email_lowercase(anonymous):
    response = register(anonymous, "Mixed.Case@Example.COM")
    assert response.json()["email"] == "mixed.case@example.com"


def test_duplicate_email_in_any_case_returns_409(anonymous):
    register(anonymous, "taken@example.com")
    response = register(anonymous, "TAKEN@example.com")
    assert response.status_code == 409
    assert response.json()["code"] == "email_taken"


def test_short_password_is_rejected_without_echoing_it(anonymous):
    response = register(anonymous, "tiny@example.com", password="tiny1")
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_error"
    assert all("input" not in error for error in body["detail"])
    assert "tiny1" not in response.text


def test_cannot_register_as_admin(anonymous):
    response = register(anonymous, "sneaky@example.com", role="admin")
    assert response.status_code == 422
    assert repository.get_user_for_login("sneaky@example.com") is None


# ---------- Password storage ----------

def test_password_is_stored_as_argon2id_hash(anonymous):
    register(anonymous, "hashed@example.com")
    stored = repository.get_user_for_login("hashed@example.com")["password_hash"]
    assert stored.startswith("$argon2id$")
    assert PASSWORD not in stored


def test_same_password_gets_different_hashes(anonymous):
    register(anonymous, "twin1@example.com")
    register(anonymous, "twin2@example.com")
    first = repository.get_user_for_login("twin1@example.com")["password_hash"]
    second = repository.get_user_for_login("twin2@example.com")["password_hash"]
    assert first != second


# ---------- Login ----------

def test_login_returns_token_with_identity_only(anonymous, user):
    response = login(anonymous, "user@example.com", PASSWORD)
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == security.ACCESS_TOKEN_EXPIRE_MINUTES * 60

    payload = security.decode_access_token(body["access_token"])
    assert set(payload) == {"sub", "iat", "exp"}
    assert payload["sub"] == str(user.id)
    assert payload["exp"] - payload["iat"] == body["expires_in"]


def test_wrong_password_and_unknown_email_look_the_same(anonymous, user):
    wrong_password = login(anonymous, "user@example.com", "not-the-password")
    unknown_email = login(anonymous, "nobody@example.com", PASSWORD)
    for response in (wrong_password, unknown_email):
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
    assert wrong_password.json() == unknown_email.json() == {
        "detail": "Invalid email or password",
        "code": "invalid_credentials",
    }


def test_login_email_is_case_insensitive(anonymous, user):
    assert login(anonymous, "USER@Example.com", PASSWORD).status_code == 200


def test_disabled_account_cannot_log_in(anonymous, user):
    run_sql("UPDATE users SET is_active = false WHERE id = %s", (user.id,))
    response = login(anonymous, "user@example.com", PASSWORD)
    assert response.status_code == 403
    assert response.json()["code"] == "account_disabled"


def test_disabled_account_with_wrong_password_gets_401(anonymous, user):
    run_sql("UPDATE users SET is_active = false WHERE id = %s", (user.id,))
    response = login(anonymous, "user@example.com", "not-the-password")
    assert response.status_code == 401
    assert response.json()["code"] == "invalid_credentials"


# ---------- Tokens ----------

def expired_token(user):
    now = int(time.time())
    payload = {"sub": str(user.id), "iat": now - 7200, "exp": now - 3600}
    return jwt.encode(payload, security.JWT_SECRET, algorithm="HS256")


def wrong_secret_token(user):
    now = int(time.time())
    payload = {"sub": str(user.id), "iat": now, "exp": now + 3600}
    return jwt.encode(payload, "an-attacker-secret-that-is-long-enough!!", algorithm="HS256")


def unsigned_token(user):
    now = int(time.time())
    header = b64url({"alg": "none", "typ": "JWT"})
    payload = b64url({"sub": str(user.id), "iat": now, "exp": now + 3600})
    return f"{header}.{payload}."


def garbage_token(user):
    return "not.a.token"


def test_missing_token_returns_401(anonymous):
    response = anonymous.get("/api/products")
    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    ("make_token", "code"),
    [
        (expired_token, "token_expired"),
        (wrong_secret_token, "invalid_token"),
        (unsigned_token, "invalid_token"),
        (garbage_token, "invalid_token"),
    ],
    ids=["expired", "wrong-secret", "alg-none", "garbage"],
)
def test_bad_tokens_are_rejected(anonymous, user, make_token, code):
    response = anonymous.get("/api/products", headers=bearer(make_token(user)))
    assert response.status_code == 401
    assert response.json()["code"] == code
    assert response.headers["www-authenticate"] == "Bearer"


def test_token_of_deleted_user_is_rejected(anonymous, user, user_token):
    run_sql("DELETE FROM users WHERE id = %s", (user.id,))
    response = anonymous.get("/api/products", headers=bearer(user_token))
    assert response.status_code == 401
    assert response.json()["code"] == "invalid_token"


# ---------- Authorization ----------

WRITES = [
    ("POST", "/api/products", NEW_PRODUCT),
    ("PATCH", MISSING_PRODUCT, {"price_paise": 100}),
    ("DELETE", MISSING_PRODUCT, None),
]
WRITE_IDS = ["create", "update", "delete"]


def test_user_can_read(anonymous, user_token):
    assert anonymous.get("/api/products", headers=bearer(user_token)).status_code == 200


@pytest.mark.parametrize(("method", "url", "body"), WRITES, ids=WRITE_IDS)
def test_user_cannot_write(anonymous, user_token, method, url, body):
    response = anonymous.request(method, url, json=body, headers=bearer(user_token))
    assert response.status_code == 403
    assert response.json()["code"] == "admin_required"


@pytest.mark.parametrize(("method", "url", "body"), WRITES, ids=WRITE_IDS)
def test_anonymous_write_is_401_not_403(anonymous, method, url, body):
    response = anonymous.request(method, url, json=body)
    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


def test_admin_passes_the_admin_check(client):
    assert client.patch(MISSING_PRODUCT, json={"price_paise": 100}).status_code == 404


# ---------- Option 3: role and status come from the database ----------

def test_role_is_read_from_database_on_every_request(anonymous, user, user_token):
    headers = bearer(user_token)
    body = {"price_paise": 100}

    assert anonymous.patch(MISSING_PRODUCT, json=body, headers=headers).status_code == 403
    repository.promote_to_admin("user@example.com")
    assert anonymous.patch(MISSING_PRODUCT, json=body, headers=headers).status_code == 404
    run_sql("UPDATE users SET role = 'user' WHERE id = %s", (user.id,))
    assert anonymous.patch(MISSING_PRODUCT, json=body, headers=headers).status_code == 403


def test_disabling_an_account_stops_its_token(anonymous, user, user_token):
    headers = bearer(user_token)
    assert anonymous.get("/api/auth/me", headers=headers).status_code == 200

    run_sql("UPDATE users SET is_active = false WHERE id = %s", (user.id,))
    response = anonymous.get("/api/auth/me", headers=headers)
    assert response.status_code == 403
    assert response.json()["code"] == "account_disabled"


# ---------- Public routes ----------

def test_health_needs_no_token(anonymous):
    assert anonymous.get("/health").status_code == 200