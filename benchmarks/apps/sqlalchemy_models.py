"""SQLAlchemy models and statements, used by Patera, FastAPI and Flask."""

from types import SimpleNamespace
from sqlalchemy import ForeignKey, func, select
from sqlalchemy.orm import (
    Mapped,
    contains_eager,
    joinedload,
    mapped_column,
    relationship,
    selectinload,
)


def define(Base):
    """The models on ``Base``: Patera needs its own base class."""

    class Product(Base):
        __tablename__ = "products"
        id: Mapped[int] = mapped_column(primary_key=True)
        sku: Mapped[str]
        name: Mapped[str]
        price: Mapped[int]

    class Author(Base):
        __tablename__ = "authors"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]

    class Comment(Base):
        __tablename__ = "comments"
        id: Mapped[int] = mapped_column(primary_key=True)
        post_id: Mapped[int] = mapped_column(ForeignKey("posts.id"))
        name: Mapped[str]
        text: Mapped[str]

    class Post(Base):
        __tablename__ = "posts"
        id: Mapped[int] = mapped_column(primary_key=True)
        author_id: Mapped[int] = mapped_column(ForeignKey("authors.id"))
        title: Mapped[str]
        body: Mapped[str]
        views: Mapped[int]
        author: Mapped[Author] = relationship(Author)
        comments: Mapped[list[Comment]] = relationship(Comment, order_by=Comment.id)

    class OrderLine(Base):
        __tablename__ = "order_lines"
        id: Mapped[int] = mapped_column(primary_key=True)
        order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"))
        product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
        quantity: Mapped[int]
        price: Mapped[int]

    class Order(Base):
        __tablename__ = "orders"
        id: Mapped[int] = mapped_column(primary_key=True)
        customer: Mapped[str]
        total: Mapped[int]
        lines: Mapped[list[OrderLine]] = relationship(OrderLine)

    def products():
        return select(Product).order_by(Product.id).limit(100)

    def post_count(query):
        return (
            select(func.count()).select_from(Post).where(Post.views >= query.min_views)
        )

    def post_page(query):
        return (
            select(Post)
            .join(Post.author)
            .options(contains_eager(Post.author))
            .where(Post.views >= query.min_views)
            .order_by(Post.views.desc(), Post.id)
            .limit(query.per_page)
            .offset((query.page - 1) * query.per_page)
        )

    def post_detail(post_id):
        return (
            select(Post)
            .where(Post.id == post_id)
            .options(
                joinedload(Post.author, innerjoin=True), selectinload(Post.comments)
            )
        )

    def report():
        views = func.sum(Post.views).label("views")
        return (
            select(
                Author.name.label("author"), func.count(Post.id).label("posts"), views
            )
            .join(Post, Post.author_id == Author.id)
            .where(Post.views >= 900)
            .group_by(Author.id, Author.name)
            .order_by(views.desc(), Author.id)
            .limit(10)
        )

    def wanted(data):
        return select(Product).where(
            Product.id.in_([line.product_id for line in data.lines])
        )

    def new_order(data, found):
        price = {p.id: p.price for p in found}
        return Order(
            customer=data.customer,
            total=sum(price[line.product_id] * line.quantity for line in data.lines),
            lines=[
                OrderLine(
                    product_id=line.product_id,
                    quantity=line.quantity,
                    price=price[line.product_id],
                )
                for line in data.lines
            ],
        )

    return SimpleNamespace(
        Product=Product,
        Post=Post,
        Order=Order,
        products=products,
        post_count=post_count,
        post_page=post_page,
        post_detail=post_detail,
        report=report,
        wanted=wanted,
        new_order=new_order,
    )
