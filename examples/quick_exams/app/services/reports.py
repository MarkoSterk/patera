from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional

from patera import Service
from patera.injectable import Inject

from ..errors import NotFound, require
from ..repository import AttemptQuestions, Attempts, Exams, Questions
from .attempts import AttemptService

if TYPE_CHECKING:
    from app import App  # noqa: F401 - used in quoted generic bases


class ReportService(Service["App"]):
    attempts: Inject[Attempts]
    attempt_questions: Inject[AttemptQuestions]
    questions: Inject[Questions]
    exams: Inject[Exams]

    async def reports(self, owner_id: Optional[str] = None) -> list[dict[str, Any]]:
        """Submitted attempts grouped by exam: the owner's, or all for administrators."""
        attempts = await self.attempts.submitted(owner_id)
        questions = await self.attempt_questions.for_attempts([a.id for a in attempts])
        grouped: dict[str, list[dict[str, Any]]] = {}
        titles: dict[str, str] = {}
        for attempt in attempts:
            titles.setdefault(attempt.source_exam_id, attempt.exam_title)
            grouped.setdefault(attempt.source_exam_id, []).append(
                {
                    "id": attempt.id,
                    "student_email": attempt.student_email,
                    "started_at": attempt.started_at,
                    "submitted_at": attempt.submitted_at,
                    "pass_percentage": attempt.pass_percentage,
                    "result": AttemptService.result_of(attempt),
                    "questions": questions[attempt.id],
                }
            )
        reports = []
        for exam_id, archived in grouped.items():
            results = [a["result"] for a in archived]
            scores = [r["percentage"] for r in results]
            reports.append(
                {
                    "exam_id": exam_id,
                    "exam_title": titles[exam_id],
                    "count": len(archived),
                    "pass_rate": 100 * sum(r["passed"] for r in results) / len(results),
                    "average": sum(scores) / len(scores),
                    "lowest": min(scores),
                    "highest": max(scores),
                    "attempts": archived,
                }
            )
        return reports

    async def delete_submission(
        self, attempt_id: str, owner_id: Optional[str] = None
    ) -> None:
        """
        Deletes one submitted attempt and its archived questions: the owner's,
        or any for administrators. Unsubmitted attempts are not reports.
        """
        attempt = await self.attempts.get(attempt_id)
        require(
            attempt is not None
            and attempt.submitted_at is not None
            and (owner_id is None or attempt.owner_id == owner_id),
            "Submission not found",
            NotFound,
        )
        await self._delete([attempt_id])

    async def delete_exam_report(
        self, exam_id: str, owner_id: Optional[str] = None
    ) -> int:
        """
        Deletes every submitted attempt of an exam's report and returns their
        number. Attempts still in progress are kept, so students who are
        taking the exam can still submit.
        """
        attempts = await self.attempts.submitted_for_exam(exam_id, owner_id)
        require(attempts, "Report not found", NotFound)
        await self._delete([attempt.id for attempt in attempts])
        return len(attempts)

    async def _delete(self, attempt_ids: list[str]) -> None:
        await self.attempt_questions.delete_for_attempts(attempt_ids)
        await self.attempts.delete_many(attempt_ids)

    async def counts(self) -> dict[str, int]:
        return {
            "questions": await self.questions.count(),
            "exams": await self.exams.count(),
            "attempts": await self.attempts.count(),
        }
