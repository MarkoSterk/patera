import uuid
from typing import TYPE_CHECKING, Any

from patera import Service, request_scoped
from patera.ctx import get_request_context
from patera.injectable import Inject

if TYPE_CHECKING:
    from app import App  # noqa: F401 - used in quoted generic bases


class AuditLog(Service["App"]):
    """
    Application-scoped: the place where finished requests leave their audit
    trail. A real application would write to a database or a log file.
    """

    def init(self) -> None:
        self.records: list[dict[str, Any]] = []

    def write(self, record: dict[str, Any]) -> None:
        self.records.append(record)


@request_scoped
class RequestAudit(Service["App"]):
    """
    Request-scoped: a fresh instance for every request, shared by every
    component that injects it during that request. It collects notes while
    the request runs and hands them to the application-wide AuditLog in
    dispose(), which Patera calls after the response has been sent.
    """

    log: Inject[AuditLog]

    def init(self) -> None:
        request = get_request_context().request
        if request is not None:
            self.request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
            self.source = f"{request.method} {request.path}"
        else:  # a request_scope() block, such as the CLI command
            self.request_id = uuid.uuid4().hex
            self.source = "cli"
        self.notes: list[str] = []

    def note(self, message: str) -> None:
        self.notes.append(message)

    async def dispose(self) -> None:
        self.log.write(
            {"request_id": self.request_id, "source": self.source, "notes": self.notes}
        )
