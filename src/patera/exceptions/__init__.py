"""
Exceptions submodule
"""

from .http_exceptions import (
    BaseHttpException,
    StaticAssetNotFound,
    AborterException,
    StaticPageNotFound,
    InvalidRequestBody,
    RequestBodyTooLarge,
    RequestValidationError,
    abort,
    html_abort,
)

from .runtime_exceptions import (
    CustomException,
    ClientDisconnected,
    MethodNotControllerMethod,
    UnexpectedDecorator,
    DuplicateRouteError,
    CircularDependencyError,
    RequestScopeError,
    ComponentConfigurationError,
)

from .exception_handler import ExceptionHandler, handles, exception_handler
from werkzeug.exceptions import NotFound, MethodNotAllowed

__all__ = [
    "CustomException",
    "BaseHttpException",
    "StaticAssetNotFound",
    "StaticPageNotFound",
    "AborterException",
    "InvalidRequestBody",
    "RequestBodyTooLarge",
    "RequestValidationError",
    "ClientDisconnected",
    "abort",
    "html_abort",
    "MethodNotControllerMethod",
    "UnexpectedDecorator",
    "DuplicateRouteError",
    "CircularDependencyError",
    "RequestScopeError",
    "ComponentConfigurationError",
    "ExceptionHandler",
    "handles",
    "NotFound",
    "MethodNotAllowed",
    "exception_handler",
]
