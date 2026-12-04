from datetime import datetime

from pydantic import BaseModel, Field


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