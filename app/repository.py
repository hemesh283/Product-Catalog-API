from psycopg.errors import ForeignKeyViolation, UniqueViolation

from app.db import pool
from app.models import Category, Product, ProductCreate, User, OrderItem, Order, OrderItemCreate, OrderSummary, AdminOrderSummary
from uuid import UUID
from app.order_rules import ALLOWED_TRANSITIONS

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

class ProductNotFoundError(Exception):
    def __init__(self, product_id: int) -> None:
        super().__init__(product_id)
        self.product_id = product_id


class InsufficientStockError(Exception):
    def __init__(self, product_id: int, requested: int, available: int) -> None:
        super().__init__(product_id)
        self.product_id = product_id
        self.requested = requested
        self.available = available


def place_order(user_id: UUID, items: list[OrderItemCreate]) -> UUID:
    # Every order locks products in the same order, so two orders can't deadlock.
    ordered_items = sorted(items, key=lambda item: item.product_id)

    with pool.connection() as conn:
        with conn.transaction():
            lines = []
            for item in ordered_items:
                product = conn.execute(
                    """
                    UPDATE products
                    SET stock = stock - %(quantity)s, updated_at = now()
                    WHERE id = %(product_id)s
                      AND deleted_at IS NULL
                      AND stock >= %(quantity)s
                    RETURNING id, name, price_paise
                    """,
                    item.model_dump(),
                ).fetchone()
                if product is None:
                    _raise_why_not_deducted(conn, item)
                lines.append((product, item.quantity))

            order = conn.execute(
                "INSERT INTO orders (user_id) VALUES (%s) RETURNING id",
                (user_id,),
            ).fetchone()
            for product, quantity in lines:
                conn.execute(
                    """
                    INSERT INTO order_items
                        (order_id, product_id, product_name, unit_price_paise, quantity)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (order["id"], product["id"], product["name"], product["price_paise"], quantity),
                )
    return order["id"]


def _raise_why_not_deducted(conn, item: OrderItemCreate) -> None:
    row = conn.execute(
        "SELECT stock FROM products WHERE id = %s AND deleted_at IS NULL",
        (item.product_id,),
    ).fetchone()
    if row is None:
        raise ProductNotFoundError(item.product_id)
    raise InsufficientStockError(item.product_id, item.quantity, row["stock"])


def _to_order(order: dict, items: list[dict]) -> Order:
    lines = [
        OrderItem(**item, line_total_paise=item["quantity"] * item["unit_price_paise"])
        for item in items
    ]
    return Order(**order, items=lines, total_paise=sum(line.line_total_paise for line in lines))


def _load_order(conn, order: dict | None) -> Order | None:
    if order is None:
        return None
    items = conn.execute(
        """
        SELECT product_id, product_name, unit_price_paise, quantity
        FROM order_items
        WHERE order_id = %s
        ORDER BY product_id
        """,
        (order["id"],),
    ).fetchall()
    return _to_order(order, items)


def get_order_for_user(order_id: UUID, user_id: UUID) -> Order | None:
    with pool.connection() as conn:
        order = conn.execute(
            """
            SELECT id, user_id, status, created_at, updated_at
            FROM orders
            WHERE id = %s AND user_id = %s
            """,
            (order_id, user_id),
        ).fetchone()
        return _load_order(conn, order)


def list_orders_for_user(user_id: UUID, limit: int, offset: int) -> list[OrderSummary]:
    with pool.connection() as conn:
        rows = conn.execute(
            """
            SELECT o.id, o.status, o.created_at,
                   SUM(oi.quantity) AS item_count,
                   SUM(oi.quantity::bigint * oi.unit_price_paise) AS total_paise
            FROM orders o
            JOIN order_items oi ON oi.order_id = o.id
            WHERE o.user_id = %s
            GROUP BY o.id
            ORDER BY o.created_at DESC, o.id
            LIMIT %s OFFSET %s
            """,
            (user_id, limit, offset),
        ).fetchall()
    return [OrderSummary(**row) for row in rows]

# ---------- Admin orders ----------

class OrderNotFoundError(Exception):
    pass


class InvalidStatusTransitionError(Exception):
    def __init__(self, current: str, requested: str) -> None:
        super().__init__(current, requested)
        self.current = current
        self.requested = requested


def get_order(order_id: UUID) -> Order | None:
    with pool.connection() as conn:
        order = conn.execute(
            "SELECT id, user_id, status, created_at, updated_at FROM orders WHERE id = %s",
            (order_id,),
        ).fetchone()
        return _load_order(conn, order)


def list_all_orders(status: str | None, limit: int, offset: int) -> list[AdminOrderSummary]:
    with pool.connection() as conn:
        rows = conn.execute(
            """
            SELECT o.id, o.status, o.created_at, u.email AS customer_email,
                   SUM(oi.quantity) AS item_count,
                   SUM(oi.quantity::bigint * oi.unit_price_paise) AS total_paise
            FROM orders o
            JOIN users u ON u.id = o.user_id
            JOIN order_items oi ON oi.order_id = o.id
            WHERE %(status)s::text IS NULL OR o.status = %(status)s
            GROUP BY o.id, u.email
            ORDER BY o.created_at DESC, o.id
            LIMIT %(limit)s OFFSET %(offset)s
            """,
            {"status": status, "limit": limit, "offset": offset},
        ).fetchall()
    return [AdminOrderSummary(**row) for row in rows]


def change_order_status(order_id: UUID, new_status: str) -> Order:
    with pool.connection() as conn:
        with conn.transaction():
            # The lock makes a second admin wait here, then read the new status.
            order = conn.execute(
                "SELECT status FROM orders WHERE id = %s FOR UPDATE",
                (order_id,),
            ).fetchone()
            if order is None:
                raise OrderNotFoundError(order_id)
            if new_status not in ALLOWED_TRANSITIONS[order["status"]]:
                raise InvalidStatusTransitionError(order["status"], new_status)

            if new_status == "cancelled":
                _return_stock(conn, order_id)
            updated = conn.execute(
                """
                UPDATE orders SET status = %s, updated_at = now()
                WHERE id = %s
                RETURNING id, user_id, status, created_at, updated_at
                """,
                (new_status, order_id),
            ).fetchone()
            return _load_order(conn, updated)


def _return_stock(conn, order_id: UUID) -> None:
    # Same lock order as place_order, so the two can't deadlock.
    items = conn.execute(
        "SELECT product_id, quantity FROM order_items WHERE order_id = %s ORDER BY product_id",
        (order_id,),
    ).fetchall()
    for item in items:
        conn.execute(
            "UPDATE products SET stock = stock + %s, updated_at = now() WHERE id = %s",
            (item["quantity"], item["product_id"]),
        )