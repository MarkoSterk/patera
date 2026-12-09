import os

from pydantic import BaseModel

from patera import BaseConfig


class CurrencyRatesConfig(BaseModel):
    BASE_CURRENCY: str = "EUR"
    RATES: dict[str, float] = {"EUR": 1.0, "USD": 1.08, "GBP": 0.85}


class Config(BaseConfig):
    BASE_PATH: str = os.path.dirname(__file__)
    APP_NAME: str = "Service scopes"
    VERSION: str = "1.0.0"

    # Settings of the CurrencyRates service, found by its class name.
    CURRENCY_RATES: CurrencyRatesConfig = CurrencyRatesConfig()
