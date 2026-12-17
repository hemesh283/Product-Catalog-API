from typing import Callable

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from app.cache import TTLCache
from app.models import Product
from app.rate_limiter import FixedWindowRateLimiter
from contextlib import asynccontextmanager

from app.db import pool, run_migrations
from app import repository
from app.models import Product, ProductCreate, ProductUpdate

from app.models import Product, ProductCreate, ProductUpdate, User, UserCreate
from app.security import hash_password

API_PREFIX = "/api"
CACHE_TTL_SECONDS = 30
RATE_LIMIT = 10
RATE_LIMIT_WINDOW_SECONDS = 60
RATE_LIMIT_EXEMPT_PATHS = {
    "/health",
    f"{API_PREFIX}/docs",
    f"{API_PREFIX}/openapi.json",
    f"{API_PREFIX}/redoc",
}

@asynccontextmanager
async def lifespan(app: FastAPI):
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

router = APIRouter(prefix=API_PREFIX)
auth_router = APIRouter(prefix=f"{API_PREFIX}/auth", tags=["auth"])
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

@router.post("/products", status_code=201)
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

@router.patch("/products/{product_id}")
def update_product_price(product_id: int, data: ProductUpdate) -> Product:
    product = repository.update_price(product_id, data.price_paise)
    if product is None:
        raise HTTPException(status_code=404, detail=f"Product {product_id} not found")
    cache.clear()
    return product


@router.delete("/products/{product_id}", status_code=204)
def delete_product(product_id: int) -> None:
    if not repository.soft_delete_product(product_id):
        raise HTTPException(status_code=404, detail=f"Product {product_id} not found")
    cache.clear()


@auth_router.post("/register", status_code=201)
def register(data: UserCreate) -> User:
    email = data.email.lower()
    try:
        return repository.create_user(email, hash_password(data.password))
    except repository.EmailAlreadyRegisteredError:
        raise HTTPException(status_code=409, detail="Email is already registered")
    
app.include_router(router)
app.include_router(auth_router)