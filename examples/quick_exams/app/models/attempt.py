from __future__ import annotations

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    delete,
)
from sqlalchemy.ext.asyncio import async_object_session
from sqlalchemy.orm import Mapped, mapped_column

from typing import Any

from ..errors import ExamError
from ..schemas import normalize_email
from .base import Base


class Attempt(Base):
    """
    A student's attempt, with a copy of the exam settings. The source exam id
    has no foreign key, so the archive survives deletion of the live exam.
    """

    __tablename__ = "attempts"

    owner_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    source_exam_id: Mapped[str] = mapped_column(String(32), index=True)
    student_email: Mapped[str] = mapped_column(String(254))
    started_at: Mapped[str] = mapped_column(String(40))
    submitted_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    exam_title: Mapped[str] = mapped_column(String(200))
    available_from: Mapped[str] = mapped_column(String(40))
    available_until: Mapped[str] = mapped_column(String(40))
    pass_percentage: Mapped[float] = mapped_column(Float)
    earned_points: Mapped[float | None] = mapped_column(Float, nullable=True)
    maximum_points: Mapped[float | None] = mapped_column(Float, nullable=True)
    score_percentage: Mapped[float | None] = mapped_column(Float, nullable=True)
    passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    class Meta(Base.Meta):
        exclude_from_update_form = [
            "owner_id",
            "source_exam_id",
            "started_at",
            "submitted_at",
            "exam_title",
            "available_from",
            "available_until",
            "pass_percentage",
            "earned_points",
            "maximum_points",
            "score_percentage",
            "passed",
        ]

    async def admin_clean(
        self, values: dict[str, Any], creating: bool
    ) -> dict[str, Any]:
        """Admin may only correct a student's email; attempts start from exams."""
        if creating:
            raise ExamError("Students create attempts by starting exams")
        try:
            email = normalize_email(values.get("student_email") or "")
        except ValueError as exc:
            raise ExamError(str(exc)) from exc
        return {"student_email": email}

    async def admin_delete(self) -> None:
        # The archived questions go first, in Admin's own session; Admin then
        # deletes the attempt in the same transaction.
        session = async_object_session(self)
        if session is not None:
            await session.execute(
                delete(AttemptQuestion).where(AttemptQuestion.attempt_id == self.id)
            )


class AttemptQuestion(Base):
    __tablename__ = "attempt_questions"
    __table_args__ = (
        UniqueConstraint("attempt_id", "position"),
        UniqueConstraint("attempt_id", "source_question_id"),
        CheckConstraint("correct_answer BETWEEN 0 AND 3"),
        CheckConstraint("selected_answer IS NULL OR selected_answer BETWEEN 0 AND 3"),
        CheckConstraint("points > 0"),
    )

    attempt_id: Mapped[str] = mapped_column(
        ForeignKey("attempts.id", ondelete="RESTRICT"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    source_question_id: Mapped[str] = mapped_column(String(32))
    source_category_id: Mapped[str] = mapped_column(String(32))
    question_text: Mapped[str] = mapped_column(Text)
    image: Mapped[str] = mapped_column(Text, default="")
    answer_1: Mapped[str] = mapped_column(Text)
    answer_2: Mapped[str] = mapped_column(Text)
    answer_3: Mapped[str] = mapped_column(Text)
    answer_4: Mapped[str] = mapped_column(Text)
    correct_answer: Mapped[int] = mapped_column(Integer)
    points: Mapped[float] = mapped_column(Float)
    selected_answer: Mapped[int | None] = mapped_column(Integer, nullable=True)

    @property
    def answers(self) -> list[str]:
        return [self.answer_1, self.answer_2, self.answer_3, self.answer_4]

    async def admin_clean(self, values, creating):
        raise ExamError("Archived questions and answers are immutable")

    async def admin_check_delete(self):
        raise ExamError("Delete the whole attempt instead of single archived questions")
