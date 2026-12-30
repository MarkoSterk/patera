from typing import TYPE_CHECKING

from patera import Service

from app.configs import CurrencyRatesConfig

if TYPE_CHECKING:
    from app import App  # noqa: F401 - used in quoted generic bases


class CurrencyRates(Service["App", CurrencyRatesConfig]):
    """
    Application-scoped, with settings: CURRENCY_RATES on the Config class,
    with its values in .env (for example PATERA_CURRENCY_RATES__RATES).
    """

    @property
    def base(self) -> str:
        return self.configs.BASE_CURRENCY

    def supports(self, currency: str) -> bool:
        return currency in self.configs.RATES

    def convert(self, amount: float, currency: str) -> float:
        return round(amount * self.configs.RATES[currency], 2)
