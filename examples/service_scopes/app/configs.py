import os

from pydantic import BaseModel

from patera import BaseConfig


class CurrencyRatesConfig(BaseModel):
    BASE_CURRENCY: str = "EUR"
    RATES: dict[str, float] = {"EUR": 1.0, "USD": 1.08, "GBP": 0.85}


class Config(BaseConfig):
    """The values live in .env; see .env.example."""

    BASE_PATH: str = os.path.dirname(__file__)

    # Settings of the CurrencyRates service, found by its class name.
    CURRENCY_RATES: CurrencyRatesConfig
