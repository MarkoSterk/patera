import os
from patera import BaseConfig, Patera, Request, Response, app, MediaType
from patera.controller import (
    Controller,
    QueryParams,
    RequestBody,
    consumes,
    get,
    path,
    post,
)
from patera.database.sql import (
    DeclarativeBaseModel,
    Repository,
    SqlDatabase,
    SqlDatabaseConfig,
    SqlDatabaseManager,
    transactional,
)
from patera.injectable import Inject
from patera.logging import DefaultLoggerConfig, LogFilesConfig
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
    REQUEST_LOG,
    ReportRow,
    quote,
)
from sqlalchemy_models import define


class MainDb(SqlDatabase):
    __db_name__ = "main"


class Databases(SqlDatabaseManager):
    databases = [MainDb]


class Base(DeclarativeBaseModel):
    __abstract__ = True
    __db_name__ = "main"


models = define(Base)


class Products(Repository[models.Product]):
    model = models.Product


class Posts(Repository[models.Post]):
    model = models.Post


class Orders(Repository[models.Order]):
    model = models.Order


class Config(BaseConfig):
    BASE_PATH: str = os.path.dirname(__file__)
    APP_NAME: str = "bench"
    DEBUG: bool = False
    OPEN_API: bool = False
    CORS_ENABLED: bool = False
    STARTUP_BANNER: bool = False
    if not REQUEST_LOG:
        DEFAULT_LOGGER: DefaultLoggerConfig = DefaultLoggerConfig(LEVEL="ERROR")
        LOG_FILES: LogFilesConfig = LogFilesConfig(ENABLED=False)
    MAIN_DB: SqlDatabaseConfig = SqlDatabaseConfig(
        DATABASE_URI="postgresql+asyncpg://bench@database/bench",
        POOL_SIZE=15,
        POOL_MAX_OVERFLOW=0,
    )


@path("/")
class Api(Controller):
    products: Inject[Products]
    posts: Inject[Posts]
    orders: Inject[Orders]

    @get("/json")
    async def hello(self, req: Request) -> Response:
        return req.res.json({"message": "Hello, World!"})

    @get("/items/<int:item_id>")
    async def item(self, req: Request, item_id: int) -> Response:
        return req.res.json({"id": item_id})

    @post("/items")
    @consumes(MediaType.APPLICATION_JSON)
    async def create(
        self, req: Request, data: RequestBody[ItemIn]
    ) -> Response[ItemOut]:
        return req.res.json({"id": 1, **data.model_dump()})

    @get("/items")
    async def items(self, req: Request) -> Response[list[ItemOut]]:
        return req.res.json(ITEMS)

    @post("/quote")
    @consumes(MediaType.APPLICATION_JSON)
    async def quote(
        self, req: Request, data: RequestBody[QuoteIn], query: QueryParams[QuoteQuery]
    ) -> Response[QuoteOut]:
        return req.res.json(quote(data, query))

    @get("/products/<int:product_id>")
    async def product(self, req: Request, product_id: int) -> Response[ProductOut]:
        return req.res.json(await self.products.get(product_id))

    @get("/products")
    async def product_list(self, req: Request) -> Response[list[ProductOut]]:
        return req.res.json(await self.products.execute(models.products()))

    @get("/posts")
    async def post_page(
        self, req: Request, query: QueryParams[PageQuery]
    ) -> Response[PostPage]:
        session = self.posts.session
        return req.res.json(
            {
                "total": await session.scalar(models.post_count(query)),
                "page": query.page,
                "items": await self.posts.execute(models.post_page(query)),
            }
        )

    @get("/posts/<int:post_id>")
    async def post_detail(self, req: Request, post_id: int) -> Response[PostDetail]:
        return req.res.json((await self.posts.execute(models.post_detail(post_id)))[0])

    @get("/report")
    async def report(self, req: Request) -> Response[list[ReportRow]]:
        return req.res.json((await self.posts.session.execute(models.report())).all())

    @post("/orders")
    @consumes(MediaType.APPLICATION_JSON)
    @transactional
    async def order(
        self, req: Request, data: RequestBody[OrderIn]
    ) -> Response[OrderOut]:
        order = self.orders.add(
            models.new_order(data, await self.products.execute(models.wanted(data)))
        )
        await self.orders.flush()
        return req.res.json(order)


@app(__name__, configs=Config)
class App(Patera[Config]):
    app_extensions = [Databases]


def create():
    application = App()
    application.register_controller(Api)
    return application
