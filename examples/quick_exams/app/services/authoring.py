from __future__ import annotations

import random
from typing import TYPE_CHECKING, Any

from patera.database.sql import Repository

from patera import Service
from patera.injectable import Inject

from ..errors import NotFound, require
from ..models import Category, Exam, Question, Subject
from ..repository import (
    Categories,
    ExamCategories,
    ExamQuestions,
    Exams,
    Questions,
    Subjects,
    Users,
)
from ..schemas import (
    CategoryIn,
    ExamIn,
    QuestionIn,
    SubjectIn,
    to_utc_iso,
)

if TYPE_CHECKING:
    from app import App  # noqa: F401 - used in quoted generic bases


class AuthoringService(Service["App"]):
    """
    An instructor's subjects and their content. A category belongs to one
    subject, a question to one subject and one of its categories, and an
    exam to one subject, from which it selects its questions: a fixed
    selection, or, for a random-per-attempt exam, a pool of categories from
    which every attempt draws its own questions.
    """

    users: Inject[Users]
    subjects: Inject[Subjects]
    categories: Inject[Categories]
    questions: Inject[Questions]
    exams: Inject[Exams]
    exam_questions: Inject[ExamQuestions]
    exam_categories: Inject[ExamCategories]

    async def _owned(
        self, repository: Repository[Any], record_id: str, owner_id: str, label: str
    ) -> Any:
        """The owner's record; another instructor's record is reported as missing."""
        record = await repository.get(record_id)
        require(
            record is not None and getattr(record, "owner_id", None) == owner_id,
            f"{label} not found",
            NotFound,
        )
        return record

    async def list_subjects(self, owner_id: str) -> list[Subject]:
        return await self.subjects.owned_by(owner_id)

    async def create_subject(self, owner_id: str, data: SubjectIn) -> Subject:
        await Subject.ensure_name_free(owner_id, data.name)
        return await self.subjects.create_and_flush(
            owner_id=owner_id, name=data.name, description=data.description
        )

    async def update_subject(
        self, owner_id: str, subject_id: str, data: SubjectIn
    ) -> Subject:
        subject: Subject = await self._owned(
            self.subjects, subject_id, owner_id, "Subject"
        )
        await Subject.ensure_name_free(owner_id, data.name, subject.id)
        subject.name = data.name
        subject.description = data.description
        await self.subjects.flush()
        return subject

    async def delete_subject(self, owner_id: str, subject_id: str) -> None:
        subject: Subject = await self._owned(
            self.subjects, subject_id, owner_id, "Subject"
        )
        await subject.ensure_unused()
        await self.subjects.delete(subject)

    async def list_categories(self, owner_id: str) -> list[Category]:
        return await self.categories.owned_by(owner_id)

    async def create_category(self, owner_id: str, data: CategoryIn) -> Category:
        await Subject.ensure_owned_by(data.subject_id, owner_id)
        return await self.categories.create_and_flush(
            owner_id=owner_id, subject_id=data.subject_id, name=data.name
        )

    async def update_category(
        self, owner_id: str, category_id: str, data: CategoryIn
    ) -> Category:
        category: Category = await self._owned(
            self.categories, category_id, owner_id, "Category"
        )
        await Subject.ensure_owned_by(data.subject_id, owner_id)
        await category.ensure_movable_to(data.subject_id)
        category.subject_id = data.subject_id
        category.name = data.name
        await self.categories.flush()
        return category

    async def delete_category(self, owner_id: str, category_id: str) -> None:
        category: Category = await self._owned(
            self.categories, category_id, owner_id, "Category"
        )
        await category.ensure_deletable()
        await self.categories.delete(category)

    async def list_questions(self, owner_id: str) -> list[Question]:
        return await self.questions.owned_by(owner_id)

    @staticmethod
    def _fill_question(question: Question, data: QuestionIn) -> Question:
        question.subject_id = data.subject_id
        question.category_id = data.category_id
        question.question_text = data.question_text
        question.answers = data.answers
        question.correct_answer = data.correct_answer
        question.points = data.points
        question.image = data.image
        return question

    async def create_question(self, owner_id: str, data: QuestionIn) -> Question:
        await Question.ensure_placement(owner_id, data.subject_id, data.category_id)
        return await self.questions.save(
            self._fill_question(Question(owner_id=owner_id), data)
        )

    async def update_question(
        self, owner_id: str, question_id: str, data: QuestionIn
    ) -> Question:
        question: Question = await self._owned(
            self.questions, question_id, owner_id, "Question"
        )
        await Question.ensure_placement(owner_id, data.subject_id, data.category_id)
        await question.ensure_movable_to(data.subject_id)
        return await self.questions.save(self._fill_question(question, data))

    async def delete_question(self, owner_id: str, question_id: str) -> None:
        question: Question = await self._owned(
            self.questions, question_id, owner_id, "Question"
        )
        await question.ensure_deletable()
        await self.questions.delete(question)

    async def list_exams(self, owner_id: str) -> list[dict[str, Any]]:
        exams = await self.exams.owned_by(owner_id)
        exam_ids = [exam.id for exam in exams]
        selected = await self.exam_questions.for_exams(exam_ids)
        pools = await self.exam_categories.for_exams(exam_ids)
        return [
            self._exam_out(exam, selected[exam.id], pools[exam.id]) for exam in exams
        ]

    async def get_exam(self, owner_id: str, exam_id: str) -> Exam:
        exam: Exam = await self._owned(self.exams, exam_id, owner_id, "Exam")
        return exam

    async def create_exam(self, owner_id: str, data: ExamIn) -> dict[str, Any]:
        await Subject.ensure_owned_by(data.subject_id, owner_id)
        question_ids, category_ids = await self._select_questions(owner_id, data)
        exam = await self.exams.save(self._fill_exam(Exam(owner_id=owner_id), data))
        await self.exam_questions.add_selection(exam.id, exam.subject_id, question_ids)
        await self.exam_categories.add_pool(exam.id, exam.subject_id, category_ids)
        return self._exam_out(exam, question_ids, category_ids)

    async def update_exam(
        self, owner_id: str, exam_id: str, data: ExamIn
    ) -> dict[str, Any]:
        exam = await self.get_exam(owner_id, exam_id)
        await Subject.ensure_owned_by(data.subject_id, owner_id)
        question_ids, category_ids = await self._select_questions(owner_id, data)
        # The old selection and pool refer to the exam's current subject, so
        # they go before the subject can change.
        await self.exam_questions.clear(exam.id)
        await self.exam_categories.clear(exam.id)
        await self.exams.save(self._fill_exam(exam, data))
        await self.exam_questions.add_selection(exam.id, exam.subject_id, question_ids)
        await self.exam_categories.add_pool(exam.id, exam.subject_id, category_ids)
        return self._exam_out(exam, question_ids, category_ids)

    async def exam_for_export(
        self, owner_id: str, exam_id: str
    ) -> tuple[Exam, list[Question]]:
        """
        The owner's exam and its questions in order, for a document export.
        A random-per-attempt exam has no fixed selection, so a new random set
        is drawn, as for an attempt: every export is a different version.
        """
        exam = await self.get_exam(owner_id, exam_id)
        if exam.random_per_attempt:
            category_ids = (await self.exam_categories.for_exams([exam.id]))[exam.id]
            pool = await self.questions.ids_in_categories(
                owner_id, exam.subject_id, category_ids
            )
            count = exam.random_count or 0
            require(
                count >= 1 and len(pool) >= count,
                "Not enough questions in the exam's categories",
            )
            question_ids = random.SystemRandom().sample(pool, count)
        else:
            question_ids = (await self.exam_questions.for_exams([exam.id]))[exam.id]
        rows = await self.questions.query.where(Question.id.in_(question_ids)).all()
        by_id = {question.id: question for question in rows}
        return exam, [by_id[question_id] for question_id in question_ids]

    async def delete_exam(self, owner_id: str, exam_id: str) -> None:
        await self.exams.delete(await self.get_exam(owner_id, exam_id))

    async def _select_questions(
        self, owner_id: str, data: ExamIn
    ) -> tuple[list[str], list[str]]:
        """
        The exam's fixed question selection and its category pool. A
        random-per-attempt exam has only a pool; other exams only a selection.
        """
        if data.random is not None:
            category_ids = set(data.random.category_ids)
            in_subject = await self.categories.query.where(
                Category.id.in_(category_ids),
                Category.subject_id == data.subject_id,
            ).count()
            require(
                in_subject == len(category_ids),
                "Choose categories of the exam's subject",
            )
            pool = await self.questions.ids_in_categories(
                owner_id, data.subject_id, list(category_ids)
            )
            require(
                data.random.count <= len(pool),
                "Not enough questions in the selected categories",
            )
            if data.random.per_attempt:
                return [], list(dict.fromkeys(data.random.category_ids))
            return random.SystemRandom().sample(pool, data.random.count), []
        owned = await self.questions.query.where(
            Question.id.in_(data.question_ids),
            Question.owner_id == owner_id,
            Question.subject_id == data.subject_id,
        ).count()
        require(
            owned == len(data.question_ids),
            "Select only questions of the exam's subject",
        )
        return data.question_ids, []

    @staticmethod
    def _fill_exam(exam: Exam, data: ExamIn) -> Exam:
        exam.subject_id = data.subject_id
        exam.title = data.title
        exam.available_from = to_utc_iso(data.available_from)
        exam.available_until = to_utc_iso(data.available_until)
        exam.pass_percentage = data.pass_percentage
        per_attempt = data.random is not None and data.random.per_attempt
        exam.random_per_attempt = per_attempt
        exam.random_count = data.random.count if per_attempt else None  # type: ignore[union-attr]
        return exam

    @staticmethod
    def _exam_out(
        exam: Exam, question_ids: list[str], category_ids: list[str]
    ) -> dict[str, Any]:
        return {
            "id": exam.id,
            "subject_id": exam.subject_id,
            "title": exam.title,
            "available_from": exam.available_from,
            "available_until": exam.available_until,
            "pass_percentage": exam.pass_percentage,
            "question_ids": question_ids,
            "random_per_attempt": bool(exam.random_per_attempt),
            "random_count": exam.random_count,
            "category_ids": category_ids,
        }
