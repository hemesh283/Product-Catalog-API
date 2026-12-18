from psycopg.errors import ForeignKeyViolation, UniqueViolation

from app.db import pool
from app.models import Category, Product, ProductCreate, User
from uuid import UUID

PRODUCT_SELECT = """
    SELECT p.id, p.name, p.description, p.price_paise, p.stock, p.image_url,
           p.created_at, p.updated_at,
           c.id AS category_id, c.name AS category_name
    FROM products p
    JOIN categories c ON c.id = p.category_id
    WHERE p.deleted_at IS NULL
"""


class CategoryNotFoundError(Exception):
    pass


def _to_product(row: dict) -> Product:
    return Product(
        id=row["id"],
        name=row["name"],
        category=Category(id=row["category_id"], name=row["category_name"]),
        description=row["description"],
        price_paise=row["price_paise"],
        stock=row["stock"],
        image_url=row["image_url"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def list_products(category_id: int | None = None) -> list[Product]:
    query = PRODUCT_SELECT
    params: tuple = ()
    if category_id is not None:
        query += " AND p.category_id = %s"
        params = (category_id,)
    with pool.connection() as conn:
        rows = conn.execute(query + " ORDER BY p.id", params).fetchall()
    return [_to_product(row) for row in rows]


def get_product(product_id: int) -> Product | None:
    with pool.connection() as conn:
        row = conn.execute(PRODUCT_SELECT + " AND p.id = %s", (product_id,)).fetchone()
    return _to_product(row) if row else None


def create_product(data: ProductCreate) -> Product:
    try:
        with pool.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO products (name, category_id, description, price_paise, stock, image_url)
                VALUES (%(name)s, %(category_id)s, %(description)s,
                        %(price_paise)s, %(stock)s, %(image_url)s)
                RETURNING id
                """,
                data.model_dump(),
            ).fetchone()
    except ForeignKeyViolation as error:
        raise CategoryNotFoundError(data.category_id) from error
    return get_product(row["id"])

def update_price(product_id: int, price_paise: int) -> Product | None:
    with pool.connection() as conn:
        row = conn.execute(
            """
            UPDATE products
            SET price_paise = %s, updated_at = now()
            WHERE id = %s AND deleted_at IS NULL
            RETURNING id
            """,
            (price_paise, product_id),
        ).fetchone()
    return get_product(row["id"]) if row else None


def soft_delete_product(product_id: int) -> bool:
    with pool.connection() as conn:
        row = conn.execute(
            """
            UPDATE products
            SET deleted_at = now()
            WHERE id = %s AND deleted_at IS NULL
            RETURNING id
            """,
            (product_id,),
        ).fetchone()
    return row is not None

class EmailAlreadyRegisteredError(Exception):
    pass


def create_user(email: str, password_hash: str, role: str = "user") -> User:
    try:
        with pool.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO users (email, password_hash, role)
                VALUES (%s, %s, %s::user_role)
                RETURNING id, email, role, is_active, created_at
                """,
                (email, password_hash, role),
            ).fetchone()
    except UniqueViolation as error:
        raise EmailAlreadyRegisteredError(email) from error
    return User(**row)

def get_user_for_login(email: str) -> dict | None:
    with pool.connection() as conn:
        return conn.execute(
            """
            SELECT id, password_hash, is_active
            FROM users
            WHERE lower(email) = %s
            """,
            (email.lower(),),
        ).fetchone()

def get_user_by_id(user_id: UUID) -> User | None:
    with pool.connection() as conn:
        row = conn.execute(
            """
            SELECT id, email, role, is_active, created_at
            FROM users
            WHERE id = %s
            """,
            (user_id,),
        ).fetchone()
    return User(**row) if row else None

def promote_to_admin(email: str) -> bool:
    with pool.connection() as conn:
        row = conn.execute(
            """
            UPDATE users SET role = 'admin'
            WHERE lower(email) = %s
            RETURNING id
            """,
            (email.lower(),),
        ).fetchone()
    return row is not None