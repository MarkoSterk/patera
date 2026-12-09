from typing import TYPE_CHECKING

from patera import HttpStatus, MediaType, Request, Response
from patera.controller import Controller, get, path, produces
from patera.injectable import Inject

from app.services.audit import AuditLog, RequestAudit
from app.services.pricing import Pricing

if TYPE_CHECKING:
    from app import App  # noqa: F401 - used in quoted generic bases


@path("/api")
class ShopApi(Controller["App"]):
    """
    The controller is application-scoped, like every controller. It injects
    an application-scoped service (pricing, log) and a request-scoped one
    (audit) the same way.
    """

    pricing: Inject[Pricing]
    audit: Inject[RequestAudit]
    log: Inject[AuditLog]

    @get("/products")
    @produces(MediaType.APPLICATION_JSON, HttpStatus.OK)
    async def products(self, req: Request) -> Response:
        products = self.pricing.price_list()
        print("currency: ", self.pricing.currency)
        print("pricing: ", self.pricing)
        return self._with_request_id(req.res.json({"products": products}))

    @get("/products/<int:product_id>")
    @produces(MediaType.APPLICATION_JSON, HttpStatus.OK)
    async def product(self, req: Request, product_id: int) -> Response:
        product = self.pricing.price_of(product_id)
        if product is None:
            res = req.res.json({"message": "Product not found"}).status(
                HttpStatus.NOT_FOUND
            )
            return self._with_request_id(res)
        return self._with_request_id(req.res.json(product))

    @get("/audit")
    @produces(MediaType.APPLICATION_JSON, HttpStatus.OK)
    async def audit_log(self, req: Request) -> Response:
        # Records of earlier requests, written by their RequestAudit.dispose().
        return req.res.json({"records": self.log.records})

    def _with_request_id(self, res: Response) -> Response:
        # The same RequestAudit instance that Pricing wrote its notes to.
        return res.set_header("X-Request-ID", self.audit.request_id)
