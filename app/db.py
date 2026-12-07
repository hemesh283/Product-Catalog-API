import logging
import os
from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

logger = logging.getLogger("uvicorn.error")

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

pool = ConnectionPool(
    conninfo=os.environ.get("DATABASE_URL", ""),
    min_size=1,
    max_size=5,
    kwargs={"autocommit": True, "row_factory": dict_row},
    open=False,
)


def run_migrations() -> None:
    with pool.connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version    VARCHAR(255) PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
        done = {row["version"] for row in rows}

        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            if path.name in done:
                continue
            with conn.transaction():
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute(
                    "INSERT INTO schema_migrations (version) VALUES (%s)",
                    (path.name,),
                )
            logger.info("Applied migration %s", path.name)

    logger.info("Database schema is up to date")