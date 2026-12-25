"""
Redis cache implementation

Settings of the cache extension that uses it:
REDIS_URL       = "redis://localhost:6379/0"   # required
REDIS_PASSWORD  = None                          # optional
DURATION        = 300                           # optional (default TTL)
KEY_PREFIX      = "patera:<app>:<cache>:"      # optional prefix/namespace

Every key lives under the prefix, and clear() deletes only those keys. An
empty prefix is allowed for get/set/delete, but clear() then refuses to run,
because it would flush the whole Redis database, including data that other
applications keep there.

Connections come from a pool of at most 100 by default; when all are in use, a
command waits for a free one. REDIS_URL can change this and the timeouts of two
seconds: redis://localhost:6379/0?max_connections=20&socket_timeout=1

While Redis cannot be reached, the application works without the cache: get()
finds nothing and set() stores nothing. delete() and clear() raise, because the
entries they should have removed may still be there afterwards.
"""

from __future__ import annotations

import re
import time
from fnmatch import fnmatchcase
from typing import Generic, Optional, TypeVar, cast, List, TYPE_CHECKING, Any

from loguru import logger as default_logger
from pydantic import BaseModel
from redis.asyncio import BlockingConnectionPool, Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import AuthenticationError
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from .base_cache_backend import BaseCacheBackend

DEFAULT_KEY_PREFIX = "patera:cache:"

# Redis cannot be reached (OSError includes Python's own TimeoutError).
_UNREACHABLE = (RedisConnectionError, RedisTimeoutError, OSError)

if TYPE_CHECKING:
    from patera import Patera

AppT = TypeVar("AppT", bound="Patera", default="Patera")


class RedisCacheBackend(BaseCacheBackend[AppT], Generic[AppT]):
    """Redis-backed cache storing JSON payloads."""

    # Seconds during which get() and set() do not try Redis again after it
    # could not be reached, so requests do not each wait for a timeout.
    retry_after: float = 5.0

    def __init__(
        self,
        url: str,
        password: Optional[str] = None,
        default_ttl: int = 300,
        key_prefix: str = DEFAULT_KEY_PREFIX,
    ) -> None:
        if not url:
            raise ValueError("REDIS_URL must be set for RedisCacheBackend")
        self._url = url
        self._password = password
        self._client: Optional[Redis] = None
        self._logger: Any = default_logger
        self._unreachable_until = 0.0
        self.default_ttl = int(default_ttl)
        # Normalize prefix to empty or end with ':' for nicer namespaces
        key_prefix = key_prefix or ""
        if key_prefix and not key_prefix.endswith(":"):
            key_prefix = key_prefix + ":"
        self._prefix = key_prefix

    @classmethod
    def from_configs(
        cls,
        app: AppT,
        configs: dict[str, Any] | BaseModel,
        namespace: str = "cache",
    ) -> "RedisCacheBackend[AppT]":
        """
        Creates a backend from a config mapping or a CachingConfig
        (REDIS_URL, REDIS_PASSWORD, DURATION, KEY_PREFIX). KEY_PREFIX
        defaults to "patera:<application>:<namespace>:" (see
        default_key_prefix), so caches sharing a Redis database stay apart;
        set it to "" explicitly to use no namespace.
        """
        values = cls._config_values(configs)
        ttl = values.get("DURATION")
        key_prefix = values.get("KEY_PREFIX")
        backend = cls(
            url=values.get("REDIS_URL", ""),
            password=values.get("REDIS_PASSWORD", None),
            default_ttl=int(ttl) if ttl is not None else 300,
            key_prefix=(
                cls.default_key_prefix(app, namespace)
                if key_prefix is None
                else key_prefix
            ),
        )
        backend._logger = getattr(app, "logger", None) or default_logger
        return backend

    async def connect(self) -> None:
        if not self._client:
            # Options in the URL win over these defaults. The pool waits for a
            # free connection; redis-py's default pool raises an error instead.
            # decode_responses=False -> bytes in/out
            pool = BlockingConnectionPool.from_url(
                self._url,
                max_connections=100,
                timeout=5,
                socket_timeout=2.0,
                socket_connect_timeout=2.0,
                # Once more after a lost connection, not after a timeout.
                retry=Retry(NoBackoff(), 1, (RedisConnectionError,)),
                encoding="utf-8",
                decode_responses=False,
                password=self._password,
            )
            # The client owns the pool and closes it in disconnect().
            self._client = Redis.from_pool(pool)

    async def disconnect(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    # ---- helpers ----
    def _k(self, key: str) -> str:
        return f"{self._prefix}{key}" if self._prefix else key

    async def _ensure(self) -> Redis:
        if not self._client:
            # Allow lazy connect if caller forgot to call connect()
            await self.connect()
        assert self._client is not None
        return self._client

    async def _scan(self, pattern: str = "*") -> List[bytes]:
        """
        The keys in this backend's namespace that match a pattern of literal
        characters and "*". The prefix itself is matched literally.
        """
        client = await self._ensure()
        prefix = re.sub(r"([*?\[\]\\])", r"\\\1", self._prefix)
        return [key async for key in client.scan_iter(match=f"{prefix}{pattern}")]

    def _short_key(self, raw_key: bytes | str) -> str:
        text = raw_key.decode() if isinstance(raw_key, bytes) else raw_key
        return text[len(self._prefix) :]

    def _is_paused(self) -> bool:
        return time.monotonic() < self._unreachable_until

    def _pause(self, error: BaseException) -> None:
        """Works without Redis for ``retry_after`` seconds; logs it once."""
        if not self._is_paused():
            self._logger.warning(
                f"Redis cache cannot be reached ({type(error).__name__}); "
                f"working without it, next attempt in {self.retry_after:g} seconds"
            )
        self._unreachable_until = time.monotonic() + self.retry_after

    async def get(self, key: str) -> Optional[dict]:
        if self._is_paused():
            return None
        client = await self._ensure()
        try:
            raw = await client.get(self._k(key))
        except AuthenticationError:
            raise  # a wrong password is a configuration error, not an outage
        except _UNREACHABLE as error:
            self._pause(error)
            return None
        if not raw:
            return None
        # An entry that cannot be read (e.g. written by an older version)
        # counts as a miss and is replaced on the next set().
        return self.decode_payload(cast(bytes, raw))

    async def set(self, key: str, value: dict, duration: Optional[int] = None) -> None:
        if self._is_paused():
            return
        client = await self._ensure()
        ttl = int(duration) if duration is not None else self.default_ttl
        payload = self.encode_payload(value)
        try:
            if ttl <= 0:
                # Redis rejects non-positive expiry times; nothing to cache.
                await client.delete(self._k(key))
            else:
                await client.set(self._k(key), payload, ex=ttl)
        except AuthenticationError:
            raise
        except _UNREACHABLE as error:
            self._pause(error)

    async def delete(
        self, key: str, *, regex: bool = False, wildcard: bool = False
    ) -> int:
        """
        Deletes entries (exact key, wildcard pattern or regex) in this
        backend's namespace and returns the number of deleted entries.
        """
        if regex and wildcard:
            raise ValueError("Use either regex=True or wildcard=True, not both.")

        client = await self._ensure()

        if not regex and not wildcard:
            return int(await client.delete(self._k(key)))

        if wildcard:
            if any(character in key for character in "?[\\"):
                # Redis reads these differently from the shell-style patterns
                # of the other backends ("[!a]", or "?" for a letter like "č").
                matches = [
                    raw_key
                    for raw_key in await self._scan()
                    if fnmatchcase(self._short_key(raw_key), key)
                ]
            else:
                matches = await self._scan(key)
        else:
            pattern = re.compile(key)
            matches = [
                raw_key
                for raw_key in await self._scan()
                if pattern.search(self._short_key(raw_key))
            ]

        deleted = 0
        for i in range(0, len(matches), 1000):
            deleted += int(await client.delete(*matches[i : i + 1000]))
        return deleted

    async def clear(self) -> None:
        """
        Deletes every key under this backend's prefix. Without a prefix it
        raises RuntimeError rather than flushing the whole Redis database.
        """
        if not self._prefix:
            raise RuntimeError(
                "RedisCacheBackend has no key prefix, so clear() would delete "
                "every key in the Redis database. Set KEY_PREFIX (the default "
                "is 'patera:cache:'), or flush the database explicitly."
            )
        client = await self._ensure()
        keys = await self._scan()
        # Delete in chunks to avoid huge payloads.
        for i in range(0, len(keys), 1000):
            await client.delete(*keys[i : i + 1000])
