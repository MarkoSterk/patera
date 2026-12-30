from typing import Annotated
from fastapi import Depends, FastAPI, Query
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from schemas import (
    ITEMS,
    ItemIn,
    ItemOut,
    OrderIn,
    OrderOut,
    PageQuery,
    PostDetail,
    PostPage,
    ProductOut,
    QuoteIn,
    QuoteOut,
    QuoteQuery,
    ReportRow,
    quote,
)
from sqlalchemy_models import define


class Base(DeclarativeBase):
    pass


models = define(Base)
Session = async_sessionmaker(
    create_async_engine(
        "postgresql+asyncpg://bench@database/bench",
        pool_size=15,
        max_overflow=0,
        pool_pre_ping=True,
    ),
    expire_on_commit=False,
    autoflush=False,
)


async def session():
    async with Session() as s:
        yield s


S = Annotated[AsyncSession, Depends(session)]
app = FastAPI(openapi_url=None)


@app.get("/json")
async def hello():
    return {"message": "Hello, World!"}


@app.get("/items/{item_id}")
async def item(item_id: int):
    return {"id": item_id}


@app.post("/items")
async def create(data: ItemIn) -> ItemOut:
    return {"id": 1, **data.model_dump()}


@app.get("/items")
async def items() -> list[ItemOut]:
    return ITEMS


@app.post("/quote")
async def make_quote(data: QuoteIn, query: Annotated[QuoteQuery, Query()]) -> QuoteOut:
    return quote(data, query)


@app.get("/products/{product_id}")
async def product(product_id: int, s: S) -> ProductOut:
    return await s.get(models.Product, product_id)


@app.get("/products")
async def product_list(s: S) -> list[ProductOut]:
    return (await s.scalars(models.products())).all()


@app.get("/posts")
async def post_page(query: Annotated[PageQuery, Query()], s: S) -> PostPage:
    return {
        "total": await s.scalar(models.post_count(query)),
        "page": query.page,
        "items": (await s.scalars(models.post_page(query))).all(),
    }


@app.get("/posts/{post_id}")
async def post_detail(post_id: int, s: S) -> PostDetail:
    return (await s.scalars(models.post_detail(post_id))).one()


@app.get("/report")
async def report(s: S) -> list[ReportRow]:
    return (await s.execute(models.report())).all()


@app.post("/orders")
async def order(data: OrderIn, s: S) -> OrderOut:
    async with s.begin():
        new = models.new_order(data, (await s.scalars(models.wanted(data))).all())
        s.add(new)
    return new
