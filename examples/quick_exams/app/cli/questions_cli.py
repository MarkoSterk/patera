import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.configs import APP_DIR
from app.errors import require
from app.models import Category, Exam, ExamCategory, ExamQuestion, Question
from app.schemas import (
    CategoryIn,
    QuestionIn,
    SubjectIn,
    image_data_url,
    normalize_email,
)
from app.services.authoring import AuthoringService
from patera.database.sql import cli_session
from sqlalchemy import delete, or_, select

from patera.cli import CLIController, cli_controller, command
from patera.injectable import Inject

if TYPE_CHECKING:
    from app import App  # noqa: F401 - used in quoted generic bases

DEFAULT_BANK = APP_DIR.parent / "data" / "biomehanika" / "questions.json"


@dataclass
class QuestionBank:
    """A question bank file: one subject, its categories and questions."""

    subject_name: str
    subject_description: str
    categories: dict[str, str]  # key -> category name
    questions: list[dict[str, Any]]  # each with an "image" data URL or ""

    @classmethod
    def load(cls, path: Path) -> "QuestionBank":
        """
        Reads and checks the file before the database is touched. Image paths
        are relative to the file and become data URLs, as uploads do.
        """
        require(path.is_file(), f"Question bank not found: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        subject = data.get("subject") or {}
        categories = {c["key"]: c["name"] for c in data.get("categories", [])}
        require(subject.get("name"), "The bank must name its subject")
        require(categories, "The bank must declare at least one category")
        questions = []
        for number, question in enumerate(data.get("questions", []), start=1):
            require(
                question.get("category") in categories,
                f"Question {number} uses an undeclared category "
                f"{question.get('category')!r}",
            )
            image = question.get("image") or ""
            if image:
                image_path = path.parent / image
                require(image_path.is_file(), f"Question {number}: missing {image}")
                image = image_data_url(image_path.read_bytes())
            questions.append({**question, "image": image})
        require(questions, "The bank contains no questions")
        return cls(
            subject_name=subject["name"],
            subject_description=subject.get("description", ""),
            categories=categories,
            questions=questions,
        )


@cli_controller(name="questions")
class QuestionsCLI(CLIController["App"]):
    authoring: Inject[AuthoringService]

    @command(
        "import",
        help=(
            "Import a question bank for an instructor: EMAIL [PATH]; "
            "PATH defaults to data/biomehanika/questions.json"
        ),
    )
    @cli_session("exams")
    async def import_questions(self, email: str, path: str = "") -> None:
        bank = QuestionBank.load(Path(path) if path else DEFAULT_BANK)
        authoring = self.authoring

        user = await authoring.users.first_by(email=normalize_email(email))
        require(user is not None, f"No user with email {email}")
        require(user.is_instructor, f"{user.email} is not an instructor")

        subject = await authoring.subjects.first_by(
            owner_id=user.id, name=bank.subject_name
        )
        if subject is None:
            subject = await authoring.create_subject(
                user.id,
                SubjectIn(name=bank.subject_name, description=bank.subject_description),
            )

        category_ids: dict[str, str] = {}
        new_categories = 0
        for key, name in bank.categories.items():
            category = await authoring.categories.first_by(
                owner_id=user.id, subject_id=subject.id, name=name
            )
            if category is None:
                category = await authoring.create_category(
                    user.id, CategoryIn(subject_id=subject.id, name=name)
                )
                new_categories += 1
            category_ids[key] = category.id

        # A question already in the subject (same text) is not created again,
        created = skipped = moved = 0
        for question in bank.questions:
            data = QuestionIn(
                subject_id=subject.id,
                category_id=category_ids[question["category"]],
                question_text=question["question_text"],
                answers=question["answers"],
                correct_answer=question["correct_answer"],
                points=float(question.get("points", 1)),
                image=question["image"],
            )
            existing = await authoring.questions.first_by(
                owner_id=user.id,
                subject_id=subject.id,
                question_text=data.question_text,
            )
            if existing is None:
                await authoring.create_question(user.id, data)
                created += 1
            elif existing.category_id != data.category_id:
                existing.category_id = data.category_id
                await authoring.questions.flush()
                moved += 1
            else:
                skipped += 1

        print(
            f"Imported into {subject.name!r} for {user.email}: "
            f"{created} questions created, {moved} moved to another category, "
            f"{skipped} already in place, {new_categories} new categories "
            f"({len(category_ids)} in the bank)"
        )
        unused = [
            category.name
            for category in await authoring.categories.query.filter_by(
                owner_id=user.id, subject_id=subject.id
            ).all()
            if category.id not in category_ids.values()
            and not await authoring.questions.exists(category_id=category.id)
        ]
        if unused:
            print(
                "Empty categories not in the bank (delete them if unused): "
                + ", ".join(sorted(unused))
            )

    @command(
        "clear",
        help=(
            "Delete all of an instructor's questions and categories in a subject: "
            "EMAIL [SUBJECT] [yes]; SUBJECT defaults to the bundled bank's subject, "
            "yes skips the confirmation"
        ),
    )
    @cli_session("exams")
    async def clear_questions(
        self, email: str, subject: str = "", yes: bool = False
    ) -> None:
        """
        Removes the subject's questions and categories, keeping the subject.
        Exams that still use them must be deleted or changed first; archived
        attempts keep their own copies and are not affected.
        """
        authoring = self.authoring
        user = await authoring.users.first_by(email=normalize_email(email))
        require(user is not None, f"No user with email {email}")
        name = subject or QuestionBank.load(DEFAULT_BANK).subject_name
        found = await authoring.subjects.first_by(owner_id=user.id, name=name)
        require(found is not None, f"{user.email} has no subject named {name!r}")

        session = authoring.questions.session
        question_count = await authoring.questions.count(subject_id=found.id)
        category_count = await authoring.categories.count(subject_id=found.id)
        if not question_count and not category_count:
            print(f"{name!r} has no questions or categories.")
            return

        blocking = (
            (
                await session.execute(
                    select(Exam.title)
                    .where(
                        Exam.subject_id == found.id,
                        or_(
                            Exam.id.in_(select(ExamQuestion.exam_id)),
                            Exam.id.in_(select(ExamCategory.exam_id)),
                        ),
                    )
                    .order_by(Exam.title)
                )
            )
            .scalars()
            .all()
        )
        require(
            not blocking,
            "These exams use the subject's questions or categories; delete them "
            "or change their selection first: " + ", ".join(blocking),
        )

        if not yes:
            print(
                f"This deletes {question_count} questions and {category_count} "
                f"categories of {name!r} for {user.email}."
            )
            answer = input(f"Type the subject name ({name}) to confirm: ")
            require(answer.strip() == name, "Not confirmed; nothing was deleted")

        await session.execute(
            delete(Question).where(
                Question.owner_id == user.id, Question.subject_id == found.id
            )
        )
        await session.execute(
            delete(Category).where(
                Category.owner_id == user.id, Category.subject_id == found.id
            )
        )
        await session.flush()
        print(
            f"Deleted {question_count} questions and {category_count} categories "
            f"of {name!r} for {user.email}."
        )
