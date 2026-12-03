from typing import TYPE_CHECKING

from app.models import INSTRUCTOR
from app.schemas import ReportOut
from app.services.reports import ReportService
from patera.auth import role_required
from patera.database.sql import transactional

from patera import Request, Response
from patera.controller import Controller, delete, get, path
from patera.injectable import Inject

if TYPE_CHECKING:
    from app import App  # noqa: F401 - used in quoted generic bases


@path("/api/reports", tags=["Reports"])
@role_required(INSTRUCTOR)
class ReportsApi(Controller["App"]):
    reports: Inject[ReportService]

    @get("/")
    async def own_reports(self, req: Request) -> Response[list[ReportOut]]:
        return req.res.json(await self.reports.reports(req.user.id))

    @delete("/<exam_id>")
    @transactional
    async def delete_exam_report(self, req: Request, exam_id: str) -> Response:
        """Deletes all submissions of one of the instructor's exams."""
        await self.reports.delete_exam_report(exam_id, req.user.id)
        return req.res.no_content()

    @delete("/attempts/<attempt_id>")
    @transactional
    async def delete_submission(self, req: Request, attempt_id: str) -> Response:
        """Deletes one submission of the instructor's exams."""
        await self.reports.delete_submission(attempt_id, req.user.id)
        return req.res.no_content()
