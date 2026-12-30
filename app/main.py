import os
from contextlib import asynccontextmanager
from typing import Annotated, Callable
from uuid import UUID
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response, Query
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordRequestForm
from app.auth import CurrentUser, get_current_user, require_admin

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.errors import APIError
from app.order_rules import ALLOWED_TRANSITIONS

from app import repository
from app.cache import TTLCache
from app.db import pool, run_migrations
from app.models import Product, ProductCreate, ProductUpdate, Token, User, UserCreate, Order, OrderCreate, OrderSummary, AdminOrderSummary, OrderStatus, OrderStatusUpdate
from app.rate_limiter import FixedWindowRateLimiter
from app.security import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    DUMMY_HASH,
    JWT_SECRET,
    create_access_token,
    hash_password,
    verify_password,
)

API_PREFIX = "/api"
CACHE_TTL_SECONDS = 30
RATE_LIMIT = int(os.environ.get("RATE_LIMIT", "10"))
RATE_LIMIT_WINDOW_SECONDS = 60
RATE_LIMIT_EXEMPT_PATHS = {
    "/health",
    f"{API_PREFIX}/docs",
    f"{API_PREFIX}/openapi.json",
    f"{API_PREFIX}/redoc",
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    if len(JWT_SECRET) < 32:
        raise RuntimeError("JWT_SECRET must be set to a random value of at least 32 characters")
    pool.open(wait=True)
    run_migrations()
    yield
    pool.close()


app = FastAPI(
    title="Mini Product Catalog API",
    docs_url=f"{API_PREFIX}/docs",
    redoc_url=f"{API_PREFIX}/redoc",
    openapi_url=f"{API_PREFIX}/openapi.json",
    lifespan=lifespan,
)
@app.exception_handler(APIError)
async def api_error_handler(request: Request, exc: APIError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail, "code": exc.code, **exc.extra},
        headers=exc.headers,
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [
        {key: value for key, value in error.items() if key != "input"}
        for error in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content=jsonable_encoder({"detail": errors, "code": "validation_error"}),
    )

router = APIRouter(prefix=API_PREFIX, dependencies=[Depends(get_current_user)])
auth_router = APIRouter(prefix=f"{API_PREFIX}/auth", tags=["auth"])
admin_router = APIRouter(
    prefix=f"{API_PREFIX}/admin", tags=["admin"], dependencies=[Depends(require_admin)]
)
cache = TTLCache(ttl_seconds=CACHE_TTL_SECONDS)
rate_limiter = FixedWindowRateLimiter(
    limit=RATE_LIMIT, window_seconds=RATE_LIMIT_WINDOW_SECONDS
)


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    if request.url.path in RATE_LIMIT_EXEMPT_PATHS:
        return await call_next(request)

    client_ip = request.client.host if request.client else "unknown"
    result = rate_limiter.check(client_ip)

    if not result.allowed:
        return JSONResponse(
            status_code=429,
            content={
                "detail": "Rate limit exceeded. Try again later.",
                "limit": RATE_LIMIT,
                "window_seconds": RATE_LIMIT_WINDOW_SECONDS,
                "retry_after": result.retry_after,
            },
            headers={"Retry-After": str(result.retry_after)},
        )

    return await call_next(request)


def cache_key(request: Request) -> str:
    query = request.url.query
    return f"{request.url.path}?{query}" if query else request.url.path


def get_or_compute(request: Request, response: Response, compute: Callable):
    key = cache_key(request)
    cached = cache.get(key)
    if cached is not None:
        response.headers["X-Cache"] = "HIT"
        return cached

    value = compute()
    cache.set(key, value)
    response.headers["X-Cache"] = "MISS"
    return value


def find_product(product_id: int) -> Product:
    product = repository.get_product(product_id)
    if product is None:
        raise HTTPException(status_code=404, detail=f"Product {product_id} not found")
    return product


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


# ---------- Products ----------

@router.get("/products")
def list_products(
    request: Request, response: Response, category_id: int | None = None
) -> list[Product]:
    return get_or_compute(
        request, response, lambda: repository.list_products(category_id)
    )


@router.get("/products/{product_id}")
def get_product(product_id: int, request: Request, response: Response) -> Product:
    return get_or_compute(request, response, lambda: find_product(product_id))


@router.post("/products", status_code=201, dependencies=[Depends(require_admin)])
def create_product(data: ProductCreate, response: Response) -> Product:
    try:
        product = repository.create_product(data)
    except repository.CategoryNotFoundError:
        raise HTTPException(
            status_code=422, detail=f"Category {data.category_id} does not exist"
        )
    cache.clear()
    response.headers["Location"] = f"{API_PREFIX}/products/{product.id}"
    return product


@router.patch("/products/{product_id}", dependencies=[Depends(require_admin)])
def update_product_price(product_id: int, data: ProductUpdate) -> Product:
    product = repository.update_price(product_id, data.price_paise)
    if product is None:
        raise HTTPException(status_code=404, detail=f"Product {product_id} not found")
    cache.clear()
    return product


@router.delete("/products/{product_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_product(product_id: int) -> None:
    if not repository.soft_delete_product(product_id):
        raise HTTPException(status_code=404, detail=f"Product {product_id} not found")
    cache.clear()

# ---------- Orders ----------

@router.post("/orders", status_code=201)
def create_order(data: OrderCreate, user: CurrentUser, response: Response) -> Order:
    try:
        order_id = repository.place_order(user.id, data.items)
    except repository.ProductNotFoundError as error:
        raise APIError(
            422, "product_not_found", f"Product {error.product_id} does not exist"
        ) from None
    except repository.InsufficientStockError as error:
        raise APIError(
            409,
            "insufficient_stock",
            f"Not enough stock for product {error.product_id}",
            extra={
                "product_id": error.product_id,
                "requested": error.requested,
                "available": error.available,
            },
        ) from None

    cache.clear()
    response.headers["Location"] = f"{API_PREFIX}/orders/{order_id}"
    return repository.get_order_for_user(order_id, user.id)

@router.get("/orders")
def list_my_orders(
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[OrderSummary]:
    return repository.list_orders_for_user(user.id, limit, offset)


@router.get("/orders/{order_id}")
def get_my_order(order_id: UUID, user: CurrentUser) -> Order:
    order = repository.get_order_for_user(order_id, user.id)
    if order is None:
        raise APIError(404, "order_not_found", "Order not found")
    return order

# ---------- Admin orders ----------

@admin_router.get("/orders")
def list_all_orders(
    status: OrderStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AdminOrderSummary]:
    return repository.list_all_orders(status, limit, offset)


@admin_router.get("/orders/{order_id}")
def get_any_order(order_id: UUID) -> Order:
    order = repository.get_order(order_id)
    if order is None:
        raise APIError(404, "order_not_found", "Order not found")
    return order


@admin_router.patch("/orders/{order_id}")
def update_order_status(order_id: UUID, data: OrderStatusUpdate) -> Order:
    try:
        order = repository.change_order_status(order_id, data.status)
    except repository.OrderNotFoundError:
        raise APIError(404, "order_not_found", "Order not found") from None
    except repository.InvalidStatusTransitionError as error:
        raise APIError(
            409,
            "invalid_status_transition",
            f"Cannot change an order from {error.current} to {error.requested}",
            extra={
                "current_status": error.current,
                "allowed": ALLOWED_TRANSITIONS[error.current],
            },
        ) from None

    if data.status == "cancelled":
        cache.clear()
    return order

# ---------- Authentication ----------

@auth_router.post("/register", status_code=201)
def register(data: UserCreate) -> User:
    email = data.email.lower()
    try:
        return repository.create_user(email, hash_password(data.password))
    except repository.EmailAlreadyRegisteredError:
        raise APIError(409, "email_taken", "Email is already registered") from None


@auth_router.post("/login")
def login(form: Annotated[OAuth2PasswordRequestForm, Depends()]) -> Token:
    user = repository.get_user_for_login(form.username)
    stored_hash = user["password_hash"] if user else DUMMY_HASH
    password_ok = verify_password(form.password, stored_hash)

    if user is None or not password_ok:
            raise APIError(
                401,
                "invalid_credentials",
                "Invalid email or password",
                headers={"WWW-Authenticate": "Bearer"},
            )
    if not user["is_active"]:
        raise APIError(403, "account_disabled", "Account is disabled")

    token = create_access_token(user["id"])
    return Token(access_token=token, expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60)

@auth_router.get("/me")
def read_me(user: CurrentUser) -> User:
    return user


app.include_router(router)
app.include_router(auth_router)
app.include_router(admin_router)