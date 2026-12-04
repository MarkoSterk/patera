from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..errors import Conflict, require
from ..schemas import SubjectIn
from .base import Base


class Subject(Base):
    """An instructor's subject; it groups categories, questions and exams."""

    __tablename__ = "subjects"
    __table_args__ = (
        UniqueConstraint("owner_id", "name"),
        UniqueConstraint("id", "owner_id"),
    )

    owner_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")

    @classmethod
    async def ensure_owned_by(cls, subject_id: str, owner_id: str) -> None:
        """The subject exists and belongs to the owner."""
        subject = await cls.by_id(subject_id)
        require(
            subject is not None and subject.owner_id == owner_id,
            "Choose one of your subjects",
        )

    @classmethod
    async def ensure_name_free(
        cls, owner_id: str, name: str, subject_id: Optional[str] = None
    ) -> None:
        """The owner has no other subject with this name."""
        existing = await cls.query().filter_by(owner_id=owner_id, name=name).first()
        require(
            existing is None or existing.id == subject_id,
            "You already have a subject with this name",
            Conflict,
        )

    async def ensure_unused(self) -> None:
        """No category or exam refers to the subject, so it can be deleted."""
        from .category import Category
        from .exam import Exam

        require(
            not await Category.query().filter_by(subject_id=self.id).exists()
            and not await Exam.query().filter_by(subject_id=self.id).exists(),
            "Delete the subject's categories and exams first",
            Conflict,
        )

    async def admin_clean(
        self, values: dict[str, Any], creating: bool
    ) -> dict[str, Any]:
        owner_id = await self.admin_owner(values, creating)
        data = SubjectIn(
            name=values.get("name") or "",
            description=values.get("description") or "",
        )
        await Subject.ensure_name_free(owner_id, data.name, self.id)
        values.update(name=data.name, description=data.description)
        return values

    async def admin_check_delete(self) -> None:
        await self.ensure_unused()
