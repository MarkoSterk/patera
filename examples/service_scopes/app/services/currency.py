from typing import TYPE_CHECKING

from patera import Service, request_scoped
from patera.ctx import get_request_context
from patera.injectable import Inject

from .audit import RequestAudit
from .rates import CurrencyRates

if TYPE_CHECKING:
    from app import App  # noqa: F401 - used in quoted generic bases


@request_scoped
class RequestCurrency(Service["App"]):
    """
    Request-scoped: the currency this request asked for, read once from the
    ``currency`` query parameter or the ``X-Currency`` header. Keeping it on
    an application-scoped service would mix up concurrent requests.
    """

    rates: Inject[CurrencyRates]
    audit: Inject[RequestAudit]

    def init(self) -> None:
        self.code = self.rates.base
        request = get_request_context().request
        if request is not None:
            asked = (
                request.query_parameters.get("currency")
                or request.headers.get("x-currency")
                or self.rates.base
            )
            self.choose(str(asked))

    def choose(self, currency: str) -> None:
        currency = currency.upper()
        if self.rates.supports(currency):
            self.code = currency
        else:
            self.audit.note(f"unknown currency {currency}, using {self.code}")
