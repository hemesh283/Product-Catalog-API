from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, model_validator
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class Category(BaseModel):
    id: int
    name: str


class Product(BaseModel):
    id: int
    name: str
    category: Category
    description: str
    price_paise: int = Field(ge=0)
    stock: int = Field(ge=0)
    image_url: str
    created_at: datetime
    updated_at: datetime

class ProductCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    category_id: int
    description: str = Field(min_length=1)
    price_paise: int = Field(ge=0)
    stock: int = Field(default=0, ge=0)
    image_url: str = Field(min_length=1, max_length=500)

class ProductUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    price_paise: int = Field(ge=0)

class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class User(BaseModel):
    id: UUID
    email: str
    role: Literal["user", "admin"]
    is_active: bool
    created_at: datetime

class Token(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int

MAX_QUANTITY_PER_PRODUCT = 100
MAX_LINES_PER_ORDER = 50
OrderStatus = Literal["pending", "confirmed", "shipped", "delivered", "cancelled"]

class OrderItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: int = Field(gt=0)
    quantity: int = Field(ge=1, le=MAX_QUANTITY_PER_PRODUCT)


class OrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[OrderItemCreate] = Field(min_length=1, max_length=MAX_LINES_PER_ORDER)

    @model_validator(mode="after")
    def merge_duplicate_products(self):
        merged: dict[int, int] = {}
        for item in self.items:
            merged[item.product_id] = merged.get(item.product_id, 0) + item.quantity
        if any(quantity > MAX_QUANTITY_PER_PRODUCT for quantity in merged.values()):
            raise ValueError(f"Total quantity per product cannot exceed {MAX_QUANTITY_PER_PRODUCT}")
        self.items = [OrderItemCreate(product_id=p, quantity=q) for p, q in merged.items()]
        return self


class OrderItem(BaseModel):
    product_id: int
    product_name: str
    unit_price_paise: int
    quantity: int
    line_total_paise: int


class Order(BaseModel):
    id: UUID
    user_id: UUID
    status: OrderStatus
    items: list[OrderItem]
    total_paise: int
    created_at: datetime
    updated_at: datetime

class OrderSummary(BaseModel):
    id: UUID
    status: OrderStatus
    item_count: int
    total_paise: int
    created_at: datetime

class AdminOrderSummary(OrderSummary):
    customer_email: str


class OrderStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: OrderStatus