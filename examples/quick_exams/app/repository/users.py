from patera.database.sql import Repository

from ..models import User


class Users(Repository[User]):
    model = User
