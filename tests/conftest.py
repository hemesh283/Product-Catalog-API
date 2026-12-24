import os

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app import main
from app.cache import TTLCache
from app.db import MIGRATIONS_DIR, pool, run_migrations
from app.rate_limiter import FixedWindowRateLimiter
from app import main, repository
from app.security import create_access_token, hash_password

SEED_SQL = (MIGRATIONS_DIR / "002_seed_products.sql").read_text(encoding="utf-8")
TEST_PASSWORD_HASH = hash_password("test-password-123")

class FakeClock:
    """A controllable clock for tests: time only moves when the test says so."""

    def __init__(self, start=0.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def clock():
    return FakeClock()


def _ensure_database_exists(url: str) -> None:
    name = conninfo_to_dict(url)["dbname"]
    admin_url = make_conninfo(url, dbname="postgres")
    with psycopg.connect(admin_url, autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (name,)
        ).fetchone()
        if not exists:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


@pytest.fixture(scope="session")
def database():
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL is not set. Run: docker compose run --rm test")
    if not conninfo_to_dict(url)["dbname"].endswith("_test"):
        raise RuntimeError("Refusing to run tests: DATABASE_URL must point at a *_test database")

    _ensure_database_exists(url)
    pool.open(wait=True)
    run_migrations()
    yield
    pool.close()


@pytest.fixture
def db(database):
    with pool.connection() as conn:
        with conn.transaction():
            conn.execute("TRUNCATE order_items, orders, products, categories, users RESTART IDENTITY CASCADE")
            conn.execute(SEED_SQL)

@pytest.fixture
def admin_token(db):
    user = repository.create_user("admin@example.com", TEST_PASSWORD_HASH, role="admin")
    return create_access_token(user.id)

@pytest.fixture
def client(db, clock, monkeypatch, admin_token):
    monkeypatch.setattr(
        main, "cache", TTLCache(ttl_seconds=main.CACHE_TTL_SECONDS, clock=clock)
    )
    monkeypatch.setattr(
        main,
        "rate_limiter",
        FixedWindowRateLimiter(
            limit=main.RATE_LIMIT,
            window_seconds=main.RATE_LIMIT_WINDOW_SECONDS,
            clock=clock,
        ),
    )
    test_client = TestClient(main.app)
    test_client.headers["Authorization"] = f"Bearer {admin_token}"
    return test_client