from typing import TYPE_CHECKING

from patera import request_scope
from patera.cli import CLIController, cli_controller, command
from patera.injectable import Inject

from app.services.audit import AuditLog
from app.services.currency import RequestCurrency
from app.services.pricing import Pricing

if TYPE_CHECKING:
    from app import App  # noqa: F401 - used in quoted generic bases


@cli_controller(name="prices")
class PricesCLI(CLIController["App"]):
    pricing: Inject[Pricing]
    currency: Inject[RequestCurrency]
    log: Inject[AuditLog]

    @command("list", help="Print the price list in a currency")
    async def list_prices(self, currency: str = "EUR"):
        # A command is not a request, so it opens a request scope of its
        # own. Inside it, self.currency and self.pricing.currency are the
        # same instance; both are disposed when the block ends.
        async with request_scope(self.app):
            self.currency.choose(currency)
            for product in self.pricing.price_list():
                print(
                    f"{product['name']:<16} {product['price']:>8.2f} {product['currency']}"
                )
        print(f"audit: {self.log.records[-1]['notes']}")
