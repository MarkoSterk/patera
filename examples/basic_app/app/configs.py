import os
from patera import BaseConfig


class Config(BaseConfig):
    """The values live in .env; see .env.example."""

    BASE_PATH: str = os.path.dirname(__file__)
