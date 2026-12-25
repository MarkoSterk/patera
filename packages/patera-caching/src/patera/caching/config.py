"""
Configuration model for the Caching extension.

Kept in its own module so that backends can import it without importing the
extension itself (which would be a circular import).
"""

from pathlib import Path
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class CachingConfig(BaseModel):
    """
    Configuration model for Caching extension.

    The settings of the built-in backends are declared here, so they can be
    set in Python and with environment variables
    (PATERA_PUBLIC_CACHE__REDIS_URL). Settings of a custom backend are allowed
    too; declare them on a subclass of this model, because the name of an
    undeclared setting arrives in lower case from the environment.
    """

    model_config = ConfigDict(extra="allow")

    DURATION: Optional[int] = Field(
        None, description="Default cache duration in seconds"
    )
    MAX_SIZE: Optional[int] = Field(
        None,
        description="Maximum number of items in the cache (if supported by backend)",
    )
    KEY_PREFIX: Optional[str] = Field(
        None,
        description=(
            "Prefix of every key in a shared store (Redis, SQLite). Default "
            "'patera:<application>:<cache>:'; an empty string means no prefix"
        ),
    )
    REDIS_URL: Optional[str] = Field(
        None, description="URL of the Redis server (Redis backend)"
    )
    REDIS_PASSWORD: Optional[str] = Field(
        None, description="Password, if REDIS_URL does not hold one (Redis backend)"
    )
    SQLITE_PATH: Optional[str | Path] = Field(
        None, description="Path of the database file (SQLite backend)"
    )
    SQLITE_TABLE: Optional[str] = Field(
        None, description="Table that holds the entries (SQLite backend)"
    )
    SQLITE_WAL_CHECKPOINT_MODE: Optional[str] = Field(
        None, description="PASSIVE, FULL, RESTART or TRUNCATE (SQLite backend)"
    )
    SQLITE_WAL_CHECKPOINT_EVERY: Optional[int] = Field(
        None, description="Writes between two WAL checkpoints (SQLite backend)"
    )
