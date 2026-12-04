from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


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