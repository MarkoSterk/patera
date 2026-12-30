"""
The request and response models and the calculation of the nested POST, used by
every application.
"""

import os
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

REQUEST_LOG = os.environ.get("REQUEST_LOG") == "1"


class Row(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ItemIn(BaseModel):
    name: str
    price: float
    tags: list[str] = []


class ItemOut(BaseModel):
    id: int
    name: str
    price: float
    tags: list[str]


class Address(BaseModel):
    street: str
    city: str
    postcode: str = Field(pattern=r"^\d{4,5}$")
    country: str = Field(min_length=2, max_length=2)


class Customer(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+$")
    address: Address


class QuoteLine(BaseModel):
    sku: str
    quantity: int = Field(ge=1, le=100)
    price: int = Field(ge=0)
    discount: int = Field(0, ge=0, le=90)


class QuoteIn(BaseModel):
    customer: Customer
    lines: list[QuoteLine] = Field(min_length=1)


class QuoteQuery(BaseModel):
    express: bool = False
    currency: str = "EUR"


class QuoteLineOut(QuoteLine):
    total: int


class QuoteOut(BaseModel):
    customer: Customer
    lines: list[QuoteLineOut]
    currency: str
    subtotal: int
    shipping: int
    tax: int
    total: int


class ProductOut(Row):
    id: int
    sku: str
    name: str
    price: int


class AuthorOut(Row):
    id: int
    name: str


class PostOut(Row):
    id: int
    title: str
    views: int
    author: AuthorOut


class PageQuery(BaseModel):
    min_views: int = 0
    page: int = Field(1, ge=1)
    per_page: int = Field(20, ge=1, le=100)


class PostPage(BaseModel):
    total: int
    page: int
    items: list[PostOut]


class CommentOut(Row):
    id: int
    name: str
    text: str


class PostDetail(PostOut):
    body: str
    comments: list[CommentOut]


class ReportRow(Row):
    author: str
    posts: int
    views: int


class OrderLineIn(BaseModel):
    product_id: int
    quantity: int = Field(ge=1, le=100)


class OrderIn(BaseModel):
    customer: str
    lines: list[OrderLineIn] = Field(min_length=1)


class OrderOut(Row):
    id: int
    customer: str
    total: int


ITEMS = [
    {"id": i, "name": f"item {i}", "price": i * 1.5, "tags": ["a", "b"]}
    for i in range(100)
]


def quote(data: QuoteIn, query: QuoteQuery) -> dict:
    lines = [
        {
            **line.model_dump(),
            "total": line.quantity * line.price * (100 - line.discount) // 100,
        }
        for line in data.lines
    ]
    subtotal = sum(line["total"] for line in lines)
    shipping = 1500 if query.express else 500
    tax = (subtotal + shipping) * 22 // 100
    return {
        "customer": data.customer.model_dump(),
        "lines": lines,
        "currency": query.currency,
        "subtotal": subtotal,
        "shipping": shipping,
        "tax": tax,
        "total": subtotal + shipping + tax,
    }


# For Flask and Django, which have no response models.
Items, Products, Report = (
    TypeAdapter(list[m]) for m in (ItemOut, ProductOut, ReportRow)
)
