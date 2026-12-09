from patera import Patera, app

from .configs import Config


@app(__name__, configs=Config)
class App(Patera[Config]):
    """
    Nothing is listed in app_extensions: every service is created when a
    controller or another service first injects it.
    """
