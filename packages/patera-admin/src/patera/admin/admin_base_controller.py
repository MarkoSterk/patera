"""
Base class of the admin controllers
"""

from typing import Any, Generic, TypeVar, cast

from patera import Patera, Request
from patera.controller import Controller, before_request

from .admin_interface import AdminInterface
from .exceptions import AdminCrossOriginRequest, AdminUnsupportedLanguage

AppT = TypeVar("AppT", bound="Patera[Any]")

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class _AdminBaseController(Controller[AppT], Generic[AppT]):
    """
    Checks every admin request, whichever panel it is for
    """

    def __init__(self, *args, **kwargs):
        self._admin_interface: AdminInterface = cast(AdminInterface, None)
        super().__init__(*args, **kwargs)

    @before_request
    async def check_language(self, req: Request):
        lang = cast(str, req.route_parameters.get("lang"))
        if lang not in self.admin_interface.supported_languages:
            raise AdminUnsupportedLanguage(lang)

    @before_request
    async def check_origin(self, req: Request):
        """
        Rejects changes that a page of another origin sent through the
        browser of a signed-in user (CSRF). Browsers set Sec-Fetch-Site and
        Origin themselves; a page cannot change them.
        """
        if req.method in SAFE_METHODS or self._is_same_origin(req):
            return
        origin = req.headers.get("origin")
        if (origin or "").lower() in self.admin_interface.configs.TRUSTED_ORIGINS:
            return
        self.app.logger.warning(
            "Admin denied a {} request from another origin: {!r}. "
            "List the origin in TRUSTED_ORIGINS of the admin configuration to allow it.",
            req.method,
            origin,
        )
        raise AdminCrossOriginRequest(origin)

    @staticmethod
    def _is_same_origin(req: Request) -> bool:
        fetch_site = req.headers.get("sec-fetch-site")
        if fetch_site is not None:
            # "none": the user started the request, not a page.
            return fetch_site in ("same-origin", "none")
        # Browsers leave Sec-Fetch-Site out on plain HTTP, except on localhost.
        origin = req.headers.get("origin")
        if origin is None:
            # Not sent by a page: scripts and other clients use neither header.
            return True
        host = req.headers.get("host", "")
        return origin.partition("://")[2].lower() == host.lower() != ""

    @property
    def admin_interface(self) -> AdminInterface:
        return self._admin_interface

    @admin_interface.setter
    def admin_interface(self, interface: AdminInterface) -> None:
        self._admin_interface = interface
