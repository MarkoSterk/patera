"""
Base/Blueprint class for cache implementation
"""

from __future__ import annotations
import json
import re
from abc import ABC, abstractmethod
from typing import Generic, Optional, Any, Self, TypeVar
from pydantic import BaseModel

from patera import Patera
from ..config import CachingConfig

AppT = TypeVar("AppT", bound=Patera[Any], default=Patera[Any])

# Declared settings that only some backends read; None means "not set".
_BACKEND_SETTINGS = frozenset(CachingConfig.model_fields) - {"DURATION", "MAX_SIZE"}


class BaseCacheBackend(ABC, Generic[AppT]):
    """
    Abstract cache backend blueprint.

    Subclasses implement:
    - from_configs(cls, app, configs, namespace) -> backend   (a classmethod)
    - connect / disconnect
    - get / set / delete / clear

    Every backend is created the same way: either directly with its
    constructor, or with ``from_configs`` from the Caching extension's
    configuration, which is what the extension does for its
    ``backend_class``.
    """

    @classmethod
    def from_configs(
        cls,
        app: AppT,
        configs: CachingConfig | BaseModel | dict[str, Any],
        namespace: str = "cache",
    ) -> Self:
        """
        Creates a backend configured from the Caching extension's settings.
        ``namespace`` names the cache (the Caching extension passes its
        configuration name, e.g. "public_cache"); shared stores use it for
        their default key prefix. The default calls the constructor without
        arguments; backends with settings override it.
        """
        return cls()

    @staticmethod
    def default_key_prefix(app: Optional[AppT], namespace: str = "cache") -> str:
        """
        Key prefix for a shared store (Redis, an SQLite file):
        "patera:<application>:<namespace>:", for example
        "patera:blog:public_cache:". Two caches, or two applications, using
        the same store then never share keys, and clear() on one leaves the
        others alone.
        """

        def slug(text: str) -> str:
            return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")

        parts = ["patera"]
        app_name = getattr(app, "app_name", None) if app is not None else None
        if app_name and slug(str(app_name)):
            parts.append(slug(str(app_name)))
        parts.append(slug(namespace) or "cache")
        return ":".join(parts) + ":"

    @staticmethod
    def _config_values(
        configs: CachingConfig | BaseModel | dict[str, Any],
    ) -> dict[str, Any]:
        """
        Returns the configuration, including extra keys, as a dictionary.
        Backend settings that are not set are left out, so a backend's own
        defaults apply (``values.get("SQLITE_TABLE", "cache_entries")``).
        """
        if isinstance(configs, BaseModel):
            return {
                key: value
                for key, value in configs.model_dump().items()
                if value is not None or key not in _BACKEND_SETTINGS
            }
        return dict(configs)

    @staticmethod
    def encode_payload(value: dict) -> bytes:
        """
        A cached payload as stored by backends outside the process: JSON.
        Payloads hold only JSON values (the response body is already encoded
        and stored as base64 text), so reading a cache entry never runs code.
        """
        return json.dumps(value, separators=(",", ":")).encode("utf-8")

    @staticmethod
    def decode_payload(raw: bytes | str) -> Optional[dict]:
        """The payload of a stored entry, or None if it cannot be read."""
        try:
            value = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return value if isinstance(value, dict) else None

    @abstractmethod
    async def connect(self) -> None:
        """Establish any required connections (no-op for memory)."""

    @abstractmethod
    async def disconnect(self) -> None:
        """Tear down connections (no-op for memory)."""

    @abstractmethod
    async def get(self, key: str) -> Optional[dict]:
        """Return cached payload dict or None."""

    @abstractmethod
    async def set(self, key: str, value: dict, duration: Optional[int] = None) -> None:
        """
        Store payload dict under key with optional TTL in seconds. The dict
        holds only JSON values; see encode_payload().
        """

    @abstractmethod
    async def delete(
        self, key: str, *, regex: bool = False, wildcard: bool = False
    ) -> int:
        """
        Delete cache entries and return the number of deleted entries.

        - exact key by default
        - wildcard=True: shell-style pattern (fnmatch), e.g. "users:*"
        - regex=True: regular expression searched in the key
        """

    @abstractmethod
    async def clear(self) -> None:
        """Clear the entire cache namespace."""
