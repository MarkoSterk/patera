from __future__ import annotations

from typing import Any

from patera import UploadedFile
from patera.admin.custom_elements import FileInput, LatexInput
from sqlalchemy import (
    CheckConstraint,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..errors import Conflict, ExamError, require
from ..schemas import IMAGE_TYPES, MAX_IMAGE_BYTES, QuestionIn, image_data_url
from .base import Base


class Question(Base):
    __tablename__ = "questions"
    __table_args__ = (
        CheckConstraint("correct_answer BETWEEN 0 AND 3"),
        CheckConstraint("points > 0 AND points <= 100000"),
        UniqueConstraint("id", "subject_id"),
        ForeignKeyConstraint(
            ["subject_id", "owner_id"],
            ["subjects.id", "subjects.owner_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["category_id", "subject_id"],
            ["categories.id", "categories.subject_id"],
            ondelete="RESTRICT",
        ),
    )

    owner_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    subject_id: Mapped[str] = mapped_column(String(32))
    category_id: Mapped[str] = mapped_column(String(32))
    question_text: Mapped[str] = mapped_column(Text)
    image: Mapped[str] = mapped_column(Text, default="")
    answer_1: Mapped[str] = mapped_column(Text)
    answer_2: Mapped[str] = mapped_column(Text)
    answer_3: Mapped[str] = mapped_column(Text)
    answer_4: Mapped[str] = mapped_column(Text)
    correct_answer: Mapped[int] = mapped_column(Integer)
    points: Mapped[float] = mapped_column(Float, default=1)

    class Meta(Base.Meta):
        exclude_from_table = ["image"]
        custom_form_fields = [
            LatexInput(name="question_text", maxlength=5000),
            *(
                LatexInput(name=f"answer_{n}", multiline=False, maxlength=2000)
                for n in range(1, 5)
            ),
            FileInput(name="image", accept=IMAGE_TYPES, max_size=MAX_IMAGE_BYTES),
        ]
        add_to_form = {"remove_image": bool}
        custom_labels = {
            "question_text": "Question (LaTeX math between $…$ or $$…$$)",
            "correct_answer": "Correct answer index (0–3)",
            "image": "Image (PNG, JPEG, GIF or WebP; up to 2 MB)",
            "remove_image": "Remove the current image",
        }
        form_fields_order = [
            "owner_id",
            "subject_id",
            "category_id",
            "question_text",
            "answer_1",
            "answer_2",
            "answer_3",
            "answer_4",
            "correct_answer",
            "points",
            "image",
            "remove_image",
        ]

    @property
    def answers(self) -> list[str]:
        return [self.answer_1, self.answer_2, self.answer_3, self.answer_4]

    @answers.setter
    def answers(self, values: list[str]) -> None:
        self.answer_1, self.answer_2, self.answer_3, self.answer_4 = values

    @classmethod
    async def ensure_placement(
        cls, owner_id: str, subject_id: str, category_id: str
    ) -> None:
        """The subject is the owner's, and the category belongs to it."""
        from .category import Category
        from .subject import Subject

        await Subject.ensure_owned_by(subject_id, owner_id)
        category = await Category.by_id(category_id)
        require(
            category is not None and category.subject_id == subject_id,
            "Choose a category of the selected subject",
        )

    async def ensure_movable_to(self, subject_id: str) -> None:
        """The question may move to ``subject_id``: no exam selects it."""
        from .exam import ExamQuestion

        require(
            subject_id == self.subject_id
            or not await ExamQuestion.query().filter_by(question_id=self.id).exists(),
            "Remove this question from exams before moving it to another subject",
            Conflict,
        )

    async def ensure_deletable(self) -> None:
        """No exam selects the question."""
        from .exam import ExamQuestion

        require(
            not await ExamQuestion.query().filter_by(question_id=self.id).exists(),
            "Remove this question from live exams first",
            Conflict,
        )

    async def admin_clean(
        self, values: dict[str, Any], creating: bool
    ) -> dict[str, Any]:
        owner_id = await self.admin_owner(values, creating)
        image = values.get("image") or ""
        if isinstance(image, UploadedFile):
            try:
                image = image_data_url(image.read())
            except ValueError as exc:
                raise ExamError(str(exc)) from exc
        if values.pop("remove_image", False):
            image = ""
        data = QuestionIn.model_validate(
            {
                "subject_id": values.get("subject_id") or "",
                "category_id": values.get("category_id") or "",
                "question_text": values.get("question_text") or "",
                "answers": [values.get(f"answer_{n}") or "" for n in range(1, 5)],
                "correct_answer": values.get("correct_answer"),
                "points": values.get("points"),
                "image": image,
            }
        )
        await Question.ensure_placement(owner_id, data.subject_id, data.category_id)
        if not creating:
            await self.ensure_movable_to(data.subject_id)
        values.update(
            subject_id=data.subject_id,
            category_id=data.category_id,
            question_text=data.question_text,
            image=data.image,
            correct_answer=data.correct_answer,
            points=data.points,
            **{f"answer_{n}": answer for n, answer in enumerate(data.answers, start=1)},
        )
        return values

    async def admin_check_delete(self) -> None:
        await self.ensure_deletable()
