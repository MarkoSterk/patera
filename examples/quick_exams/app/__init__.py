from patera import Patera, app

# from patera.telemetry import Telemetry
from .configs import Config
from .admin import Admin
from .database import Databases


@app(__name__, configs=Config)
class App(Patera[Config]):
    # Infrastructure only. The services are created when the controllers, CLI
    # commands and middleware inject them; Admin model hooks use the models'
    # own rule methods instead of the services.
    app_extensions = [
        # Telemetry,
        Databases,
        Admin,
    ]
