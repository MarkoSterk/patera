from pathlib import Path

from patera import BaseConfig
from patera.desktop import DesktopConfig
from patera.desktop.ui import DesktopUIConfig


class Config(BaseConfig):
    """
    The values live in .env during development (see .env.example) and in
    desktop.env in the packaged program.
    """

    BASE_PATH: str = str(Path(__file__).parent)
    DESKTOP: DesktopConfig
    DESKTOP_UI: DesktopUIConfig
