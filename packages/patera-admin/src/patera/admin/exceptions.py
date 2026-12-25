class AdminUnsupportedLanguage(RuntimeError):
    def __init__(self, lang: str):
        self.lang = lang
        super().__init__(f"Unsupported language: {lang}")


class AdminCrossOriginRequest(RuntimeError):
    def __init__(self, origin: str | None):
        self.origin = origin
        super().__init__(f"Cross-origin request denied: {origin}")


class AdminMissingPermission(RuntimeError):
    def __init__(self, permission: str):
        self.permission = permission
        super().__init__(f"Missing user permission for: {permission}")


class AdminUnknownModelException(RuntimeError):
    def __init__(self, model_name: str, db_name):
        self.model_name = model_name
        self.db_name = db_name
        super().__init__(f"Model {model_name} in database {db_name} not found.")


class AdminUnknownDatabaseException(RuntimeError):
    def __init__(self, db_name: str):
        self.db_name = db_name
        super().__init__(f"Database with name {db_name} not found.")


class AdminUnknownMigrationException(RuntimeError):
    def __init__(self, script_name: str, db_name: str):
        self.script_name = script_name
        self.db_name = db_name
        super().__init__(
            f"Migration script {script_name} of database {db_name} not found."
        )


class AdminRecordNotFound(RuntimeError):
    def __init__(self, db_name: str, model_name, **pk_values):
        self.db_name = db_name
        self.model_name = model_name
        self.pk_values = pk_values
        super().__init__(
            f"Record with values {pk_values} for found in database {db_name} and table {model_name}"
        )


class AdminLoginRequiredException(RuntimeError):
    def __init__(self, msg: str):
        self.msg = msg
        super().__init__(msg)


class AdminAuthorizationRequiredException(RuntimeError):
    def __init__(self, msg: str, roles: list[str]):
        self.msg = msg
        self.roles = roles
        super().__init__(msg)


class AdminUnknownEmailClientException(RuntimeError):
    def __init__(self, email: str):
        self.email = email
        super().__init__(f"Email client with sender email {email} does not exist.")


class AdminModelMetaError(ValueError):
    """A model's ``Meta`` names a database column instead of an attribute."""
