from typing import TYPE_CHECKING, Any, Optional

from patera import Service
from patera.injectable import Inject

from .audit import RequestAudit
from .catalogue import Catalogue, Product
from .currency import RequestCurrency
from .rates import CurrencyRates

if TYPE_CHECKING:
    from app import App  # noqa: F401 - used in quoted generic bases


class Pricing(Service["App"]):
    """
    Application-scoped, with both kinds of dependencies. ``catalogue`` and
    ``rates`` are the shared instances, injected once. ``currency`` and
    ``audit`` are request-scoped: every access returns the instance of the
    request being handled, so one Pricing serves concurrent requests safely.
    """

    catalogue: Inject[Catalogue]
    rates: Inject[CurrencyRates]
    currency: Inject[RequestCurrency]
    audit: Inject[RequestAudit]

    def price_list(self) -> list[dict[str, Any]]:
        self.audit.note(f"price list in {self.currency.code}")
        return [self._priced(product) for product in self.catalogue.all()]

    def price_of(self, product_id: int) -> Optional[dict[str, Any]]:
        product = self.catalogue.get(product_id)
        if product is None:
            self.audit.note(f"product {product_id} not found")
            return None
        self.audit.note(f"price of {product.name} in {self.currency.code}")
        return self._priced(product)

    def _priced(self, product: Product) -> dict[str, Any]:
        return {
            "id": product.id,
            "name": product.name,
            "price": self.rates.convert(product.price, self.currency.code),
            "currency": self.currency.code,
        }
