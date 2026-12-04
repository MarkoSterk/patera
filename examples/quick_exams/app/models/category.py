from __future__ import annotations

from typing import Any

from sqlalchemy import ForeignKey, ForeignKeyConstraint, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..errors import Conflict, require
from ..schemas import CategoryIn
from .base import Base


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = (
        UniqueConstraint("id", "subject_id"),
        ForeignKeyConstraint(
            ["subject_id", "owner_id"],
            ["subjects.id", "subjects.owner_id"],
            ondelete="RESTRICT",
        ),
    )

    owner_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    subject_id: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(100))

    class Meta(Base.Meta):
        form_fields_order = ["owner_id", "subject_id", "name"]

    async def ensure_unused_by_exams(self) -> None:
        """No random-per-attempt exam draws questions from the category."""
        from .exam import ExamCategory

        require(
            not await ExamCategory.query().filter_by(category_id=self.id).exists(),
            "Remove the category from exams that draw random questions from it first",
            Conflict,
        )

    async def ensure_movable_to(self, subject_id: str) -> None:
        """The category may move to ``subject_id``: it has no questions or exams."""
        from .question import Question

        if subject_id == self.subject_id:
            return
        require(
            not await Question.query().filter_by(category_id=self.id).exists(),
            "A category with questions cannot move to another subject",
            Conflict,
        )
        await self.ensure_unused_by_exams()

    async def ensure_deletable(self) -> None:
        """The category has no questions and no exam draws from it."""
        from .question import Question

        require(
            not await Question.query().filter_by(category_id=self.id).exists(),
            "Move or delete the category's questions first",
            Conflict,
        )
        await self.ensure_unused_by_exams()

    async def admin_clean(
        self, values: dict[str, Any], creating: bool
    ) -> dict[str, Any]:
        from .subject import Subject

        owner_id = await self.admin_owner(values, creating)
        data = CategoryIn(
            subject_id=values.get("subject_id") or "", name=values.get("name") or ""
        )
        await Subject.ensure_owned_by(data.subject_id, owner_id)
        if not creating:
            await self.ensure_movable_to(data.subject_id)
        values.update(subject_id=data.subject_id, name=data.name)
        return values

    async def admin_check_delete(self) -> None:
        await self.ensure_deletable()
