"""
Runs the service scopes example (examples/service_scopes): application-
scoped and request-scoped services in a real application, over HTTP and in
a CLI command.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest
from dotenv import dotenv_values

from patera.exceptions import RequestScopeError
from patera.testing import PateraTestClient

pytestmark = pytest.mark.integration

EXAMPLE_DIR = Path(__file__).resolve().parents[2] / "examples" / "service_scopes"


def _forget_example_modules() -> None:
    for name in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[name]


@pytest.fixture
def application(monkeypatch, tmp_path):
    for name, value in dotenv_values(EXAMPLE_DIR / ".env.example").items():
        monkeypatch.setenv(name, value or "")
    monkeypatch.syspath_prepend(str(EXAMPLE_DIR))
    monkeypatch.setenv("PATERA_STARTUP_BANNER", "false")
    monkeypatch.setenv("PATERA_LOG_FILES__PATH", str(tmp_path / "app.jsonl"))
    _forget_example_modules()
    from app import App

    yield App()
    _forget_example_modules()


async def test_prices_follow_each_requests_currency(application):
    async with PateraTestClient(application) as client:
        eur = await client.get("/api/products")
        usd = await client.get("/api/products?currency=USD")
        gbp = await client.get("/api/products/2", headers={"X-Currency": "gbp"})
        missing = await client.get("/api/products/99")
    assert [p["price"] for p in eur.json()["products"]] == [4.5, 12.9, 9.0]
    assert [p["currency"] for p in usd.json()["products"]] == ["USD"] * 3
    assert usd.json()["products"][0]["price"] == 4.86
    assert gbp.json() == {
        "id": 2,
        "name": "Espresso beans",
        "price": 10.96,
        "currency": "GBP",
    }
    assert missing.status_code == 404


async def test_concurrent_requests_keep_their_own_currency(application):
    async with PateraTestClient(application) as client:
        responses = await asyncio.gather(
            *(
                client.get(f"/api/products/1?currency={c}")
                for c in ["EUR", "USD", "GBP"] * 5
            )
        )
    assert [r.json()["currency"] for r in responses] == ["EUR", "USD", "GBP"] * 5


async def test_request_audit_is_disposed_into_the_app_audit_log(application):
    async with PateraTestClient(application) as client:
        first = await client.get(
            "/api/products?currency=xyz", headers={"X-Request-ID": "req-1"}
        )
        await client.get("/api/products/3")
        records = (await client.get("/api/audit")).json()["records"]
    assert first.headers["X-Request-ID"] == "req-1"
    assert records[0] == {
        "request_id": "req-1",
        "source": "GET /api/products",
        "notes": ["unknown currency XYZ, using EUR", "price list in EUR"],
    }
    assert records[1]["notes"] == ["price of Ceramic mug in EUR"]
    assert records[1]["request_id"] != "req-1"
    # The audit request itself is recorded only once it has finished.
    assert len(records) == 2


def test_request_scoped_services_are_not_app_wide(application):
    from app.services.audit import RequestAudit
    from app.services.pricing import Pricing

    pricing = application.get_extension(Pricing)
    with pytest.raises(RequestScopeError):
        pricing.currency
    assert not any(isinstance(e, RequestAudit) for e in application.extensions.values())


def test_cli_command_opens_its_own_request_scope(monkeypatch, tmp_path, capsys):
    for name, value in dotenv_values(EXAMPLE_DIR / ".env.example").items():
        monkeypatch.setenv(name, value or "")
    monkeypatch.syspath_prepend(str(EXAMPLE_DIR))
    monkeypatch.setenv("PATERA_STARTUP_BANNER", "false")
    monkeypatch.setenv("PATERA_LOG_FILES__PATH", str(tmp_path / "app.jsonl"))
    _forget_example_modules()
    try:
        from app import App

        App(cli_mode=True).run_cli("prices:list", command_args=["usd"])
    finally:
        _forget_example_modules()
    output = capsys.readouterr().out
    assert "Green tea" in output and "4.86 USD" in output
    assert "audit: ['price list in USD']" in output
