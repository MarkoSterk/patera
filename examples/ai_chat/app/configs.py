import os

from patera import BaseConfig
from patera.aiinterface import AiServiceConfig
from patera.database.sql import SqlDatabaseConfig


class Config(BaseConfig):
    """The values live in .env; see .env.example."""

    BASE_PATH: str = os.path.dirname(__file__)

    # Named after the classes that read them: ChatDb and Assistant.
    CHAT_DB: SqlDatabaseConfig
    ASSISTANT: AiServiceConfig
