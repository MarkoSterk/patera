"""
Shared fixtures for the Patera test-suite.
"""

from __future__ import annotations

import pytest
from loguru import logger

from patera.testing import PateraTestClient

from tests.helpers import AppFactory


@pytest.fixture(autouse=True)
def _remove_leftover_log_sinks():
    """
    Removes the log sinks a test leaves behind, such as those of an application
    whose construction failed. Such a sink writes to the closed stream of its
    test. If its writer thread dies from that, logger.complete() waits forever.
    """
    before = set(logger._core.handlers)  # type: ignore[attr-defined]
    yield
    for sink_id in set(logger._core.handlers) - before:  # type: ignore[attr-defined]
        logger.remove(sink_id)


@pytest.fixture
def make_app(tmp_path):
    """Factory fixture: make_app(controllers=[...], **config) -> Patera app."""
    factory = AppFactory(tmp_path)
    yield factory
    factory.cleanup()


@pytest.fixture
def client_for():
    """
    Returns an async context manager factory running the app's lifespan:

        async with client_for(app) as client:
            await client.get("/")
    """

    def _client(application):
        return PateraTestClient(application)

    return _client
