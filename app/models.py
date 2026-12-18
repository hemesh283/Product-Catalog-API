from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field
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