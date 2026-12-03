import json
from pathlib import Path

import pytest

BANK = Path(__file__).resolve().parents[1] / "data" / "biomehanika" / "questions.json"


@pytest.fixture
def migrated(cli_app, create_user):
    cli_app.run_cli("migrate:migrate")
    create_user("teacher@example.com", "instructor")
    create_user("admin@example.com", "admin")
    return cli_app


def test_bank_is_well_formed():
    bank = json.loads(BANK.read_text(encoding="utf-8"))
    keys = {category["key"] for category in bank["categories"]}
    assert bank["subject"]["name"] == "Biomehanika"
    for question in bank["questions"]:
        assert question["category"] in keys
        assert len(question["answers"]) == 4
        assert len(set(question["answers"])) == 4
        assert 0 <= question["correct_answer"] <= 3
        if question["image"]:
            assert (BANK.parent / question["image"]).is_file()


def test_import_creates_subject_categories_and_questions(migrated, db, capsys):
    bank = json.loads(BANK.read_text(encoding="utf-8"))
    migrated.run_cli("questions:import", command_args=["Teacher@Example.com"])

    owner = db.execute(
        "SELECT id FROM users WHERE email = 'teacher@example.com'"
    ).fetchone()["id"]
    subject = db.execute(
        "SELECT id FROM subjects WHERE owner_id = ? AND name = 'Biomehanika'", (owner,)
    ).fetchone()
    assert subject is not None
    categories = db.execute(
        "SELECT COUNT(*) FROM categories WHERE subject_id = ?", (subject["id"],)
    ).fetchone()[0]
    rows = db.execute(
        "SELECT question_text, correct_answer, answer_1, answer_2, answer_3, "
        "answer_4, image FROM questions WHERE subject_id = ?",
        (subject["id"],),
    ).fetchall()
    assert categories == len(bank["categories"])
    assert len(rows) == len(bank["questions"])

    by_text = {row["question_text"]: row for row in rows}
    for question in bank["questions"]:
        row = by_text[question["question_text"]]
        stored = [row[f"answer_{n}"] for n in range(1, 5)]
        assert stored == question["answers"]
        assert row["correct_answer"] == question["correct_answer"]
        assert row["image"].startswith("data:image/png;base64,") == bool(
            question["image"]
        )

    # A repeated import adds nothing.
    migrated.run_cli("questions:import", command_args=["teacher@example.com"])
    assert db.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == len(rows)
    assert "0 questions created" in capsys.readouterr().out


def test_import_requires_an_existing_instructor(migrated, db):
    for email in ("nobody@example.com", "admin@example.com"):
        with pytest.raises(SystemExit):
            migrated.run_cli("questions:import", command_args=[email])
    assert db.execute("SELECT COUNT(*) FROM subjects").fetchone()[0] == 0


def test_reimport_moves_questions_to_their_new_category(migrated, db, tmp_path, capsys):
    """A bank whose categories were reorganised moves existing questions; content stays."""

    def bank(category_name):
        return {
            "subject": {"name": "Physics"},
            "categories": [{"key": "c", "name": category_name}],
            "questions": [
                {
                    "category": "c",
                    "question_text": "What is 2 + 2?",
                    "answers": ["3", "4", "5", "6"],
                    "correct_answer": 1,
                    "points": 1,
                    "image": "",
                }
            ],
        }

    first, second = tmp_path / "first.json", tmp_path / "second.json"
    first.write_text(json.dumps(bank("Old category")), encoding="utf-8")
    second.write_text(json.dumps(bank("P1-T1 New category")), encoding="utf-8")
    migrated.run_cli(
        "questions:import", command_args=["teacher@example.com", str(first)]
    )
    db.execute("UPDATE questions SET answer_1 = 'edited in the workspace'")
    db.commit()
    capsys.readouterr()

    migrated.run_cli(
        "questions:import", command_args=["teacher@example.com", str(second)]
    )
    out = capsys.readouterr().out
    assert "0 questions created, 1 moved to another category" in out
    assert "Empty categories not in the bank" in out and "Old category" in out
    row = db.execute(
        "SELECT c.name, q.answer_1 FROM questions q JOIN categories c ON c.id = q.category_id"
    ).fetchone()
    assert tuple(row) == ("P1-T1 New category", "edited in the workspace")
    assert db.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 1


def counts(db):
    return tuple(
        db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("subjects", "categories", "questions")
    )


def test_clear_removes_questions_and_categories(migrated, db, monkeypatch, capsys):
    from app.cli import questions_cli

    bank = json.loads(BANK.read_text(encoding="utf-8"))
    migrated.run_cli("questions:import", command_args=["teacher@example.com"])
    full = (1, len(bank["categories"]), len(bank["questions"]))
    assert counts(db) == full

    # A wrong confirmation deletes nothing.
    monkeypatch.setattr(questions_cli, "input", lambda _prompt: "no", raising=False)
    with pytest.raises(SystemExit):
        migrated.run_cli("questions:clear", command_args=["teacher@example.com"])
    assert counts(db) == full

    # Typing the subject name confirms; the subject itself stays.
    monkeypatch.setattr(
        questions_cli, "input", lambda _prompt: "Biomehanika", raising=False
    )
    migrated.run_cli("questions:clear", command_args=["teacher@example.com"])
    assert counts(db) == (1, 0, 0)
    assert (
        f"Deleted {full[2]} questions and {full[1]} categories"
        in capsys.readouterr().out
    )

    # The bank can be imported again; "yes" skips the confirmation.
    migrated.run_cli("questions:import", command_args=["teacher@example.com"])
    migrated.run_cli(
        "questions:clear", command_args=["teacher@example.com", "Biomehanika", "yes"]
    )
    assert counts(db) == (1, 0, 0)


def test_clear_refuses_while_exams_use_the_content(migrated, db):
    migrated.run_cli("questions:import", command_args=["teacher@example.com"])
    subject_id, owner_id = db.execute("SELECT id, owner_id FROM subjects").fetchone()
    category_id = db.execute("SELECT id FROM categories LIMIT 1").fetchone()[0]
    db.execute(
        "INSERT INTO exams (id, owner_id, subject_id, title, available_from, available_until,"
        " pass_percentage, random_per_attempt, random_count)"
        " VALUES ('e1', ?, ?, 'Kolokvij', '2026-01-01T00:00:00+00:00',"
        " '2026-01-02T00:00:00+00:00', 50, 1, 1)",
        (owner_id, subject_id),
    )
    db.execute(
        "INSERT INTO exam_categories (id, exam_id, subject_id, category_id) VALUES ('x1', 'e1', ?, ?)",
        (subject_id, category_id),
    )
    db.commit()
    before = counts(db)
    with pytest.raises(SystemExit):
        migrated.run_cli(
            "questions:clear", command_args=["teacher@example.com", "", "yes"]
        )
    assert counts(db) == before

    with pytest.raises(SystemExit):  # unknown subject
        migrated.run_cli(
            "questions:clear", command_args=["teacher@example.com", "Kemija", "yes"]
        )
