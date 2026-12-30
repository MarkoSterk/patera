# Service scopes

A small, core-only Patera example with application-scoped and
request-scoped services. No optional packages or database are needed.

| Service | Scope | What it holds |
| --- | --- | --- |
| `Catalogue` | application | The products, the same for everybody. |
| `CurrencyRates` | application | Exchange rates, configured by `CURRENCY_RATES`. |
| `AuditLog` | application | The audit records of finished requests. |
| `Pricing` | application | Prices products; injects both shared and request-scoped services. |
| `RequestCurrency` | request | The currency this request asked for (`?currency=` or `X-Currency`). |
| `RequestAudit` | request | Notes collected during one request; written to `AuditLog` in `dispose()`. |

Services are application-scoped by default: one instance, created on first
injection and shared by every request. `@request_scoped` gives a service one
instance per request instead. It is created the first time the request uses
it, every component that injects it gets that same instance during the
request, and its `dispose()` runs after the response has been sent:

```python
@request_scoped
class RequestAudit(Service["App"]):
    log: Inject[AuditLog]

    def init(self) -> None:
        self.notes: list[str] = []

    async def dispose(self) -> None:
        self.log.write({"request_id": self.request_id, "notes": self.notes})
```

An application-scoped service can inject a request-scoped one, as `Pricing`
does. The attribute then returns the current request's instance on every
access, so one `Pricing` serves concurrent requests without mixing their
currencies. Using it outside a request (in `init()`, at startup, in a
detached background task, after the request has ended) raises
`RequestScopeError`.

Work that is not a request opens a scope of its own with `request_scope(app)`,
as the CLI command does:

```python
async with request_scope(self.app):
    self.currency.choose(currency)
    prices = self.pricing.price_list()
```

## Run

From `examples/service_scopes`, with the repository's virtual environment:

```powershell
cp .env.example .env
../../.venv/Scripts/patera.exe dev
```

Then try:

- <http://localhost:3000/api/products> – prices in EUR
- <http://localhost:3000/api/products?currency=USD> – prices in USD
- <http://localhost:3000/api/products/2?currency=GBP> – one product
- <http://localhost:3000/api/audit> – the audit records of the requests so far

Every response carries an `X-Request-ID` header; send your own `X-Request-ID`
to see it in the audit log.

The command line opens its own request scope:

```powershell
../../.venv/Scripts/patera.exe cli prices:list USD
```

With `PATERA_DEBUG=true`, the startup log lists the request-scoped services
and the components that inject them.

## Tests

`tests/integration/test_service_scopes_example.py` in the repository runs this
application: `uv run pytest tests/integration/test_service_scopes_example.py`.
