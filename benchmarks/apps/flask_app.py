from flask import Flask, Response, jsonify, request
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from schemas import (
    ITEMS,
    ItemIn,
    ItemOut,
    Items,
    OrderIn,
    OrderOut,
    PageQuery,
    PostDetail,
    PostPage,
    ProductOut,
    Products,
    QuoteIn,
    QuoteOut,
    QuoteQuery,
    Report,
    quote,
)
from sqlalchemy_models import define


class Base(DeclarativeBase):
    pass


models = define(Base)
Session = sessionmaker(
    create_engine(
        "postgresql+psycopg://bench@database/bench",
        pool_size=15,
        max_overflow=0,
        pool_pre_ping=True,
    ),
    expire_on_commit=False,
    autoflush=False,
)
app = Flask(__name__, static_folder=None)


def js(body):
    return Response(body, mimetype="application/json")


def many(adapter, rows):
    return js(adapter.dump_json(adapter.validate_python(rows, from_attributes=True)))


def single(model, value):
    return js(model.model_validate(value).model_dump_json())


@app.get("/json")
def hello():
    return jsonify({"message": "Hello, World!"})


@app.get("/items/<int:item_id>")
def item(item_id):
    return jsonify({"id": item_id})


@app.post("/items")
def create():
    return single(
        ItemOut,
        {"id": 1, **ItemIn.model_validate_json(request.get_data()).model_dump()},
    )


@app.get("/items")
def items():
    return many(Items, ITEMS)


@app.post("/quote")
def make_quote():
    return single(
        QuoteOut,
        quote(
            QuoteIn.model_validate_json(request.get_data()),
            QuoteQuery.model_validate(request.args.to_dict()),
        ),
    )


@app.get("/products/<int:product_id>")
def product(product_id):
    with Session() as s:
        return single(ProductOut, s.get(models.Product, product_id))


@app.get("/products")
def product_list():
    with Session() as s:
        return many(Products, s.scalars(models.products()).all())


@app.get("/posts")
def post_page():
    q = PageQuery.model_validate(request.args.to_dict())
    with Session() as s:
        return single(
            PostPage,
            {
                "total": s.scalar(models.post_count(q)),
                "page": q.page,
                "items": s.scalars(models.post_page(q)).all(),
            },
        )


@app.get("/posts/<int:post_id>")
def post_detail(post_id):
    with Session() as s:
        return single(PostDetail, s.scalars(models.post_detail(post_id)).one())


@app.get("/report")
def report():
    with Session() as s:
        return many(Report, s.execute(models.report()).all())


@app.post("/orders")
def order():
    data = OrderIn.model_validate_json(request.get_data())
    with Session() as s:
        with s.begin():
            new = models.new_order(data, s.scalars(models.wanted(data)).all())
            s.add(new)
        return single(OrderOut, new)
