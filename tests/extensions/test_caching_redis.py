"""
The Redis cache backend.

Runs with fakeredis and, when PATERA_TEST_REDIS_URL points at a Redis server,
against that server too. The tests use key prefixes of their own and remove
their keys.
"""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest

from patera import BaseConfig, HttpStatus, Request, Response
from patera.caching import Caching, CachingConfig, MemoryCacheBackend, cache
from patera.caching.backends.redis_cache_backend import RedisCacheBackend
from patera.controller import Controller, get, path

REDIS_URL = os.environ.get("PATERA_TEST_REDIS_URL", "")
SERVERS = ["fake"] + (["real"] if REDIS_URL else [])
# Nothing listens on this port.
UNREACHABLE_URL = "redis://127.0.0.1:1/0"


@pytest.fixture(params=SERVERS)
async def make_backend(request):
    """Creates backends that share one Redis server."""
    root = f"patera-test-{uuid.uuid4().hex}"
    backends: list[RedisCacheBackend] = []
    server = None
    if request.param == "fake":
        fakeredis = pytest.importorskip("fakeredis")
        server = fakeredis.FakeServer()

    def make(key_prefix: str) -> RedisCacheBackend:
        backend = RedisCacheBackend(
            REDIS_URL or UNREACHABLE_URL, key_prefix=f"{root}{key_prefix}"
        )
        if server is not None:
            backend._client = fakeredis.FakeAsyncRedis(server=server)
        backends.append(backend)
        return backend

    yield make
    for backend in backends:
        await backend.clear()
        await backend.disconnect()


@pytest.mark.parametrize("prefix", ["app[1]", "app*", "app?", "app\\", "app^"])
async def test_special_characters_in_the_prefix_are_literal(make_backend, prefix):
    backend = make_backend(prefix)
    # Matches "app*" and "app?" if they are read as patterns.
    neighbour = make_backend("app1")
    await neighbour.set("k", {"owner": "neighbour"})

    await backend.set("k1", {"a": 1})
    assert await backend.delete("k*", wildcard=True) == 1
    await backend.set("k1", {"a": 1})
    assert await backend.delete(r"^k\d$", regex=True) == 1
    await backend.set("k1", {"a": 1})
    await backend.clear()
    assert await backend.get("k1") is None
    assert await neighbour.get("k") == {"owner": "neighbour"}


@pytest.mark.parametrize("pattern", ["u:*", "u:?", "u:[!1]", "u:[12]", "*[čd]"])
async def test_wildcards_match_like_the_memory_backend(make_backend, pattern):
    left = []
    keys = ("u:1", "u:2", "u:č", "u:10", "x:d")
    for backend in (MemoryCacheBackend(), make_backend("wild")):
        for key in keys:
            await backend.set(key, {"a": 1})
        await backend.delete(pattern, wildcard=True)
        left.append([key for key in keys if await backend.get(key)])
    assert left[0] == left[1]


@pytest.mark.skipif(not REDIS_URL, reason="needs PATERA_TEST_REDIS_URL")
async def test_more_parallel_commands_than_connections():
    backend = RedisCacheBackend(REDIS_URL, key_prefix=f"patera-test-{uuid.uuid4().hex}")
    try:
        await asyncio.gather(*(backend.set(f"k{i}", {"i": i}) for i in range(400)))
        values = await asyncio.gather(*(backend.get(f"k{i}") for i in range(400)))
        assert values == [{"i": i} for i in range(400)]
    finally:
        await backend.clear()
        await backend.disconnect()


async def test_url_options_win_over_the_defaults():
    default = RedisCacheBackend("redis://localhost:6379/0")
    await default.connect()
    pool = default._client.connection_pool
    assert pool.max_connections == 100
    assert pool.connection_kwargs["socket_timeout"] == 2.0

    tuned = RedisCacheBackend(
        "redis://localhost:6379/0?max_connections=7&socket_timeout=0.5"
    )
    await tuned.connect()
    pool = tuned._client.connection_pool
    assert pool.max_connections == 7
    assert pool.connection_kwargs["socket_timeout"] == 0.5
    await default.disconnect()
    await tuned.disconnect()


# ---- Redis cannot be reached -------------------------------------------------


class SharedCache(Caching):
    backend_class = RedisCacheBackend


@path("/numbers")
class NumbersController(Controller):
    calls = 0

    @get("/")
    @cache("SHARED_CACHE")
    async def index(self, req: Request) -> Response:
        NumbersController.calls += 1
        return req.res.json({"calls": NumbersController.calls})


async def test_cached_routes_work_without_redis(make_app, client_for):
    NumbersController.calls = 0
    app = make_app(
        controllers=[NumbersController],
        extensions=[SharedCache],
        SHARED_CACHE=CachingConfig(REDIS_URL=UNREACHABLE_URL),
    )
    async with client_for(app) as client:
        for expected in (1, 2):
            res = await client.get("/numbers/")
            assert res.status_code == HttpStatus.OK
            assert res.json() == {"calls": expected}


async def test_outage_pauses_and_recovers():
    from redis.exceptions import ConnectionError as RedisConnectionError

    fakeredis = pytest.importorskip("fakeredis")
    server = fakeredis.FakeServer()
    backend = RedisCacheBackend("redis://localhost:6379/0", key_prefix="app")
    backend._client = fakeredis.FakeAsyncRedis(server=server)
    warnings: list[str] = []

    class Log:
        def warning(self, message: str) -> None:
            warnings.append(message)

    backend._logger = Log()
    await backend.set("k", {"a": 1})

    server.connected = False
    assert await backend.get("k") is None
    await backend.set("k", {"a": 2})
    assert len(warnings) == 1
    # What cannot be removed is reported, never ignored.
    with pytest.raises(RedisConnectionError):
        await backend.delete("k")
    with pytest.raises(RedisConnectionError):
        await backend.clear()

    server.connected = True
    assert await backend.get("k") is None  # still paused
    backend._unreachable_until = 0.0
    assert await backend.get("k") == {"a": 1}


async def test_wrong_password_is_not_treated_as_an_outage():
    from redis.exceptions import AuthenticationError

    class Client:
        async def get(self, key):
            raise AuthenticationError("invalid username-password pair")

        async def set(self, key, value, ex=None):
            raise AuthenticationError("invalid username-password pair")

    backend = RedisCacheBackend("redis://localhost:6379/0", key_prefix="app")
    backend._client = Client()  # type: ignore[assignment]
    with pytest.raises(AuthenticationError):
        await backend.get("k")
    with pytest.raises(AuthenticationError):
        await backend.set("k", {"a": 1})


# ---- Settings from the environment -------------------------------------------


@pytest.mark.parametrize("name", ["REDIS_URL", "KEY_PREFIX", "SQLITE_PATH"])
def test_unset_backend_settings_are_left_out(name):
    values = MemoryCacheBackend._config_values(CachingConfig(DURATION=5))
    assert name not in values
    assert values["DURATION"] == 5
    values = MemoryCacheBackend._config_values(CachingConfig(**{name: "x"}))
    assert values[name] == "x"


def test_backend_settings_from_single_environment_variables(monkeypatch):
    monkeypatch.setenv("PATERA_SHARED_CACHE__REDIS_URL", "redis://cache:6379/1")
    monkeypatch.setenv("PATERA_SHARED_CACHE__REDIS_PASSWORD", "from-env")
    monkeypatch.setenv("PATERA_SHARED_CACHE__KEY_PREFIX", "shop")

    class CacheSettings(BaseConfig):
        BASE_PATH: str = "."
        SHARED_CACHE: CachingConfig

    backend = RedisCacheBackend.from_configs(
        None,  # type: ignore[arg-type]
        CacheSettings().SHARED_CACHE,
    )
    assert backend._url == "redis://cache:6379/1"
    assert backend._password == "from-env"
    assert backend._prefix == "shop:"
