from pathlib import Path
from patera.telemetry import TelemetryConfig
from patera import BaseConfig
from patera.admin import AdminConfig
from patera.auth import AuthConfig
from patera.database.sql import SqlDatabaseConfig
from pydantic import Field

APP_DIR = Path(__file__).parent


class Config(BaseConfig):
    """
    Quick Exams settings. The values come from the environment or a ``.env``
    file, with the ``PATERA_`` prefix; see ``.env.example``.
    """

    BASE_PATH: str = str(APP_DIR)

    SECRET_KEY: str = Field(min_length=32)
    JWT_LIFETIME_SECONDS: int = Field(gt=0)
    AUTH_COOKIE_NAME: str

    PUBLIC_URL: str
    CLOUDFLARE_TUNNEL_URL: str | None = None  # optional

    EXAMS_DB: SqlDatabaseConfig
    ADMIN: AdminConfig
    JWT_AUTHENTICATION: AuthConfig  # the middleware in app/middleware
    TELEMETRY: TelemetryConfig

    @property
    def exam_base_url(self) -> str:
        """Origin used in exam QR codes: the Cloudflare tunnel if set, else PUBLIC_URL."""
        tunnel = (self.CLOUDFLARE_TUNNEL_URL or "").strip()
        if tunnel:
            # Accept the bare name, or a pasted host or URL of the tunnel.
            tunnel = tunnel.removeprefix("https://").removeprefix("http://").strip("/")
            tunnel = tunnel.removesuffix(".trycloudflare.com")
            return f"https://{tunnel}.trycloudflare.com"
        return self.PUBLIC_URL.rstrip("/")

    @property
    def secure_cookies(self) -> bool:
        return self.PUBLIC_URL.startswith("https://")
