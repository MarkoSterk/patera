# Django has to be set up before its other modules and the models are imported.
# ruff: noqa: E402
import django
from django.conf import settings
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

settings.configure(
    DEBUG=False,
    SECRET_KEY="benchmark-only",
    ALLOWED_HOSTS=["*"],
    ROOT_URLCONF=__name__,
    USE_TZ=True,
    LOGGING_CONFIG=None,
    INSTALLED_APPS=["django_models"],
    MIDDLEWARE=[],
    DATABASES={
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "HOST": "database",
            "PORT": 5432,
            "USER": "bench",
            "NAME": "bench",
            "CONN_HEALTH_CHECKS": True,
            "OPTIONS": {"pool": {"min_size": 1, "max_size": 15}},
        }
    },
)
django.setup()
from django.core.wsgi import get_wsgi_application
from django.db import transaction
from django.db.models import Count, Sum
from django.http import HttpResponse, JsonResponse
from django.urls import path
from django.views.decorators.csrf import csrf_exempt
from django_models.models import Order, OrderLine, Post, Product


def js(body):
    return HttpResponse(body, content_type="application/json")


def many(adapter, rows):
    return js(adapter.dump_json(adapter.validate_python(rows, from_attributes=True)))


def single(model, value):
    return js(model.model_validate(value).model_dump_json())


def hello(r):
    return JsonResponse({"message": "Hello, World!"})


def item(r, item_id):
    return JsonResponse({"id": item_id})


@csrf_exempt
def items(r):
    if r.method == "POST":
        return single(
            ItemOut, {"id": 1, **ItemIn.model_validate_json(r.body).model_dump()}
        )
    return many(Items, ITEMS)


@csrf_exempt
def make_quote(r):
    return single(
        QuoteOut,
        quote(
            QuoteIn.model_validate_json(r.body), QuoteQuery.model_validate(r.GET.dict())
        ),
    )


def product(r, product_id):
    return single(ProductOut, Product.objects.get(pk=product_id))


def product_list(r):
    return many(Products, list(Product.objects.order_by("id")[:100]))


def post_page(r):
    q = PageQuery.model_validate(r.GET.dict())
    found = Post.objects.filter(views__gte=q.min_views)
    start = (q.page - 1) * q.per_page
    return single(
        PostPage,
        {
            "total": found.count(),
            "page": q.page,
            "items": list(
                found.select_related("author").order_by("-views", "id")[
                    start : start + q.per_page
                ]
            ),
        },
    )


def post_detail(r, post_id):
    p = (
        Post.objects.select_related("author")
        .prefetch_related("comment_set")
        .get(pk=post_id)
    )
    return single(
        PostDetail,
        {
            "id": p.id,
            "title": p.title,
            "views": p.views,
            "author": p.author,
            "body": p.body,
            "comments": list(p.comment_set.all()),
        },
    )


def report(r):
    rows = (
        Post.objects.filter(views__gte=900)
        .values("author_id", "author__name")
        .annotate(n=Count("id"), v=Sum("views"))
        .order_by("-v", "author_id")[:10]
    )
    return many(
        Report,
        [{"author": x["author__name"], "posts": x["n"], "views": x["v"]} for x in rows],
    )


@csrf_exempt
def order(r):
    data = OrderIn.model_validate_json(r.body)
    with transaction.atomic():
        price = {
            p.id: p.price
            for p in Product.objects.filter(
                id__in=[line.product_id for line in data.lines]
            )
        }
        new = Order.objects.create(
            customer=data.customer,
            total=sum(price[line.product_id] * line.quantity for line in data.lines),
        )
        OrderLine.objects.bulk_create(
            [
                OrderLine(
                    order=new,
                    product_id=line.product_id,
                    quantity=line.quantity,
                    price=price[line.product_id],
                )
                for line in data.lines
            ]
        )
    return single(OrderOut, new)


urlpatterns = [
    path("json", hello),
    path("items/<int:item_id>", item),
    path("items", items),
    path("quote", make_quote),
    path("products/<int:product_id>", product),
    path("products", product_list),
    path("posts", post_page),
    path("posts/<int:post_id>", post_detail),
    path("report", report),
    path("orders", order),
]
app = get_wsgi_application()
