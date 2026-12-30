from datetime import datetime, timedelta, timezone

import jwt
import pytest
from conftest import PASSWORD, SECRET
from patera.testing import PateraTestClient
from werkzeug.security import generate_password_hash


def window(hours_from: float = -1, hours_until: float = 1) -> dict:
    now = datetime.now(timezone.utc)
    return {
        "available_from": (now + timedelta(hours=hours_from)).isoformat(),
        "available_until": (now + timedelta(hours=hours_until)).isoformat(),
    }


def question_body(category: dict, **changes) -> dict:
    return {
        "subject_id": category["subject_id"],
        "category_id": category["id"],
        "question_text": "2 + 2?",
        "answers": ["3", "4", "5", "6"],
        "correct_answer": 1,
        "points": 3,
        **changes,
    }


async def login(client, email="teacher@example.com", password=PASSWORD) -> dict:
    response = await client.post(
        "/api/auth/login", json={"email": email, "password": password}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["token"]}


class Api:
    def __init__(self, client, headers):
        self.client, self.headers = client, headers

    async def __call__(self, method, path, expected=200, **kwargs):
        response = await self.client.request(
            method, path, headers=self.headers, **kwargs
        )
        assert response.status_code == expected, response.text
        return response.json() if response.content else None


async def subject(api, name="Mathematics") -> dict:
    return await api("POST", "/api/subjects/", 201, json={"name": name})


async def bank(api) -> tuple[dict, dict]:
    maths = await subject(api)
    category = await api(
        "POST",
        "/api/categories/",
        201,
        json={"subject_id": maths["id"], "name": "Arithmetic"},
    )
    question = await api("POST", "/api/questions/", 201, json=question_body(category))
    return category, question


async def test_login_issues_jwt_in_body_and_strict_cookie(exams_app):
    async with PateraTestClient(exams_app) as client:
        response = await client.post(
            "/api/auth/login",
            json={"email": " Teacher@Example.com ", "password": PASSWORD},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["token_type"] == "Bearer"
        assert body["user"]["roles"] == ["INSTRUCTOR", "ADMIN"]
        claims = jwt.decode(body["token"], SECRET, algorithms=["HS256"])
        assert claims["ver"] == 0 and "exp" in claims
        cookie = response.headers["set-cookie"]
        assert "quick_exams_token=" in cookie
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
        assert response.headers["cache-control"] == "no-store"

        assert (await client.get("/api/auth/me")).json()[
            "email"
        ] == "teacher@example.com"
        client.client.cookies.clear()
        assert (await client.get("/api/auth/me")).status_code == 401
        bearer = {"Authorization": "Bearer " + body["token"]}
        assert (await client.get("/api/auth/me", headers=bearer)).status_code == 200


async def test_rejected_credentials_and_tokens(exams_app):
    async with PateraTestClient(exams_app) as client:
        for credentials in (
            {"email": "teacher@example.com", "password": "wrong-password-123"},
            {"email": "nobody@example.com", "password": PASSWORD},
        ):
            response = await client.post("/api/auth/login", json=credentials)
            assert response.status_code == 401
            assert response.json()["message"] == "Invalid email or password"

        headers = await login(client)
        user_id = (await client.get("/api/auth/me", headers=headers)).json()["id"]
        client.client.cookies.clear()
        expired = jwt.encode(
            {
                "sub": user_id,
                "ver": 0,
                "exp": datetime.now(timezone.utc) - timedelta(seconds=1),
            },
            SECRET,
            algorithm="HS256",
        )
        forged = jwt.encode(
            {"sub": user_id, "ver": 0}, "another-secret-" * 4, algorithm="HS256"
        )
        for token in (expired, forged, "not-a-jwt"):
            response = await client.get(
                "/api/auth/me", headers={"Authorization": f"Bearer {token}"}
            )
            assert response.status_code == 401
            assert response.json() == {
                "status": "error",
                "message": "Login required",
                "data": None,
            }


async def test_logout_clears_cookie(exams_app):
    async with PateraTestClient(exams_app) as client:
        await login(client)
        response = await client.get("/api/auth/logout")
        assert response.status_code == 204
        assert "Max-Age=0" in response.headers["set-cookie"]
        assert (await client.get("/api/auth/me")).status_code == 401


async def test_password_change_and_role_removal_invalidate_tokens(exams_app):
    async with PateraTestClient(exams_app) as client:
        admin = Api(client, await login(client))
        other_headers = await login(client, "other@example.com")
        client.client.cookies.clear()
        users = (await admin("GET", "/api/admin/overview"))["users"]
        other = next(u for u in users if u["email"] == "other@example.com")

        await admin(
            "PUT",
            f"/api/admin/users/{other['id']}",
            json={
                "email": other["email"],
                "password": "brand-new-password",
                "roles": ["INSTRUCTOR"],
            },
        )
        assert (
            await client.get("/api/auth/me", headers=other_headers)
        ).status_code == 401
        other_headers = await login(client, "other@example.com", "brand-new-password")
        client.client.cookies.clear()
        assert (
            await client.get("/api/auth/me", headers=other_headers)
        ).status_code == 200

        await admin(
            "PUT",
            f"/api/admin/users/{other['id']}",
            json={"email": other["email"], "roles": []},
        )
        assert (
            await client.get("/api/categories/", headers=other_headers)
        ).status_code == 401
        response = await client.post(
            "/api/auth/login",
            json={"email": "other@example.com", "password": "brand-new-password"},
        )
        assert response.status_code == 403


async def test_role_requirements(exams_app):
    async with PateraTestClient(exams_app) as client:
        teacher = Api(client, await login(client))
        await teacher(
            "POST",
            "/api/admin/users",
            201,
            json={
                "email": "admin-only@example.com",
                "password": PASSWORD,
                "roles": ["ADMIN"],
            },
        )
        client.client.cookies.clear()
        assert (await client.get("/api/categories/")).status_code == 401
        assert (await client.get("/api/admin/overview")).status_code == 401
        instructor = Api(client, await login(client, "other@example.com"))
        await instructor("GET", "/api/categories/")
        await instructor("GET", "/api/admin/overview", 403)
        administrator = Api(client, await login(client, "admin-only@example.com"))
        await administrator("GET", "/api/admin/overview")
        await administrator("GET", "/api/exams/", 403)


async def test_browser_protections(exams_app):
    async with PateraTestClient(exams_app) as client:
        api = Api(client, await login(client))
        response = await client.post(
            "/api/categories/",
            json={"name": "X"},
            headers={"Origin": "https://evil.example"},
        )
        assert response.status_code == 403
        response = await client.post(
            "/api/categories/",
            content='{"name": "X"}',
            headers={"Content-Type": "text/plain"},
        )
        assert response.status_code == 415
        assert await api("GET", "/api/categories/") == []
        page = await client.get("/")
        assert page.status_code == 200
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]


async def test_exam_workflow_and_privacy(exams_app):
    async with PateraTestClient(exams_app) as client:
        teacher = Api(client, await login(client))
        other = Api(client, await login(client, "other@example.com"))
        client.client.cookies.clear()

        category, question = await bank(teacher)
        assert [c["name"] for c in await teacher("GET", "/api/categories/")] == [
            "Arithmetic"
        ]
        listed = await teacher("GET", "/api/questions/")
        assert listed == [question] and question["answers"] == ["3", "4", "5", "6"]
        exam = await teacher(
            "POST",
            "/api/exams/",
            201,
            json={
                "subject_id": question["subject_id"],
                "title": "Quiz",
                **window(),
                "random": {"category_ids": [category["id"]], "count": 1},
            },
        )
        assert exam["question_ids"] == [question["id"]]
        assert await teacher("GET", "/api/exams/") == [exam]
        assert (await client.get("/exam/" + exam["id"])).status_code == 200
        qr = await client.get(f"/api/exams/{exam['id']}/qr", headers=teacher.headers)
        assert qr.status_code == 200
        assert "image/svg+xml" in qr.headers["content-type"] and "<svg" in qr.text
        # The QR code encodes the exam link on the configured origin.
        from app.api import exams_api

        encoded = []
        original = exams_api.qrcode.make
        exams_api.qrcode.make = lambda data, **kw: (
            encoded.append(data) or original(data, **kw)
        )
        try:
            exams_app.configs.CLOUDFLARE_TUNNEL_URL = "my-tunnel"
            await client.get(f"/api/exams/{exam['id']}/qr", headers=teacher.headers)
            exams_app.configs.CLOUDFLARE_TUNNEL_URL = None
            await client.get(f"/api/exams/{exam['id']}/qr", headers=teacher.headers)
        finally:
            exams_api.qrcode.make = original
        assert encoded == [
            f"https://my-tunnel.trycloudflare.com/exam/{exam['id']}",
            f"http://localhost:3000/exam/{exam['id']}",
        ]

        assert await other("GET", "/api/exams/") == []
        await other("DELETE", f"/api/exams/{exam['id']}", 404)
        await other("GET", f"/api/exams/{exam['id']}/qr", 404)
        await other("POST", "/api/questions/", 400, json=question_body(category))

        response = await client.post(
            "/api/attempts/",
            json={"exam_id": exam["id"], "email": "Student@Example.com"},
        )
        assert response.status_code == 201, response.text
        attempt = response.json()
        assert "correct" not in response.text and "owner" not in response.text
        assert attempt["questions"][0]["id"] == question["id"]
        submit = f"/api/attempts/{attempt['id']}/submit"
        response = await client.post(submit, json={"answers": {question["id"]: [1, 2]}})
        assert response.status_code == 422
        result = (
            await client.post(submit, json={"answers": {question["id"]: 1}})
        ).json()
        review = result.pop("questions")
        assert result == {"points": 3, "maximum": 3, "percentage": 100, "passed": True}
        # The submission's own response carries a one-time review ...
        assert review == [
            {
                "id": question["id"],
                "question_text": question["question_text"],
                "image": "",
                "answers": question["answers"],
                "points": 3,
                "correct_answer": 1,
                "selected_answer": 1,
            }
        ]
        # ... a repeated submit returns only the stored result.
        assert (
            await client.post(submit, json={"answers": {question["id"]: 0}})
        ).json() == {**result, "questions": None}
        response = await client.post(
            "/api/attempts/guessed/submit", json={"answers": {}}
        )
        assert response.status_code == 404

        await teacher("DELETE", f"/api/questions/{question['id']}", 409)
        await teacher("DELETE", f"/api/categories/{category['id']}", 409)
        await teacher("DELETE", f"/api/exams/{exam['id']}", 204)
        await teacher("DELETE", f"/api/questions/{question['id']}", 204)
        await teacher("DELETE", f"/api/categories/{category['id']}", 204)
        reports = await teacher("GET", "/api/reports/")
        assert reports[0]["count"] == 1 and reports[0]["exam_title"] == "Quiz"
        archived = reports[0]["attempts"][0]
        assert archived["student_email"] == "student@example.com"
        assert archived["questions"][0]["correct_answer"] == 1
        assert archived["questions"][0]["selected_answer"] == 1
        assert await other("GET", "/api/reports/") == []
        overview = await teacher("GET", "/api/admin/overview")
        assert overview["counts"] == {"questions": 0, "exams": 0, "attempts": 1}
        assert len(overview["reports"]) == 1


async def test_validation_window_and_snapshot(exams_app, db):
    async with PateraTestClient(exams_app) as client:
        teacher = Api(client, await login(client))
        category, question = await bank(teacher)
        for invalid in (
            {"correct_answer": [0, 1]},
            {"correct_answer": 4},
            {"points": 0},
            {"answers": ["a"]},
            {"answers": ["a", "b", " ", "d"]},
            {"image": "javascript:alert(1)"},
        ):
            await teacher(
                "POST",
                "/api/questions/",
                422,
                json=question_body(category, **invalid),
            )
        await teacher(
            "POST",
            "/api/exams/",
            400,
            json={
                "subject_id": question["subject_id"],
                "title": "Too many",
                **window(),
                "random": {"category_ids": [category["id"]], "count": 2},
            },
        )
        await teacher(
            "POST",
            "/api/exams/",
            422,
            json={
                "subject_id": question["subject_id"],
                "title": "Backwards",
                **window(1, -1),
                "question_ids": [question["id"]],
            },
        )
        await teacher(
            "POST",
            "/api/exams/",
            422,
            json={"subject_id": question["subject_id"], "title": "Empty", **window()},
        )
        exam = await teacher(
            "POST",
            "/api/exams/",
            201,
            json={
                "subject_id": question["subject_id"],
                "title": "Test",
                **window(),
                "question_ids": [question["id"]],
            },
        )

        attempt = (
            await client.post(
                "/api/attempts/", json={"exam_id": exam["id"], "email": "s@example.com"}
            )
        ).json()
        await teacher(
            "PUT",
            f"/api/questions/{question['id']}",
            json=question_body(category, question_text="Changed", correct_answer=0),
        )
        result = await client.post(
            f"/api/attempts/{attempt['id']}/submit",
            json={"answers": {question["id"]: 1}},
        )
        assert result.json()["passed"] is True
        reports = await teacher("GET", "/api/reports/")
        assert reports[0]["attempts"][0]["questions"][0]["question_text"] == "2 + 2?"

        closed = await teacher(
            "POST",
            "/api/exams/",
            201,
            json={
                "subject_id": question["subject_id"],
                "title": "Closed",
                **window(-2, -1),
                "question_ids": [question["id"]],
            },
        )
        response = await client.post(
            "/api/attempts/", json={"exam_id": closed["id"], "email": "s@example.com"}
        )
        assert response.status_code == 400

        late = (
            await client.post(
                "/api/attempts/",
                json={"exam_id": exam["id"], "email": "late@example.com"},
            )
        ).json()
        past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        with db:
            db.execute(
                "UPDATE attempts SET available_until=? WHERE id=?", (past, late["id"])
            )
        response = await client.post(
            f"/api/attempts/{late['id']}/submit", json={"answers": {question["id"]: 1}}
        )
        assert response.status_code == 400
        assert "availability window" in response.json()["message"]


async def test_weighted_grades_and_admin_safeguards(exams_app):
    async with PateraTestClient(exams_app) as client:
        teacher = Api(client, await login(client))
        weighted = await subject(teacher, "Weighting")
        category = await teacher(
            "POST",
            "/api/categories/",
            201,
            json={"subject_id": weighted["id"], "name": "Weighted"},
        )
        questions = [
            await teacher(
                "POST",
                "/api/questions/",
                201,
                json=question_body(
                    category,
                    question_text=str(points),
                    correct_answer=0,
                    points=points,
                ),
            )
            for points in (1, 3)
        ]
        exam = await teacher(
            "POST",
            "/api/exams/",
            201,
            json={
                "subject_id": category["subject_id"],
                "title": "Weighted",
                **window(),
                "question_ids": [q["id"] for q in questions],
            },
        )
        attempt = (
            await client.post(
                "/api/attempts/", json={"exam_id": exam["id"], "email": "s@example.com"}
            )
        ).json()
        response = await client.post(
            f"/api/attempts/{attempt['id']}/submit",
            json={"answers": {questions[0]["id"]: 0, questions[1]["id"]: 1}},
        )
        graded = response.json()
        review = graded.pop("questions")
        assert graded == {
            "points": 1,
            "maximum": 4,
            "percentage": 25,
            "passed": False,
        }
        assert [(q["selected_answer"], q["correct_answer"]) for q in review] == [
            (0, 0),
            (1, 0),
        ]

        me = await teacher("GET", "/api/auth/me")
        await teacher(
            "PUT",
            f"/api/admin/users/{me['id']}",
            409,
            json={"email": me["email"], "roles": ["INSTRUCTOR"]},
        )
        await teacher(
            "POST",
            "/api/admin/users",
            409,
            json={"email": "other@example.com", "password": PASSWORD},
        )
        await teacher(
            "POST",
            "/api/admin/users",
            422,
            json={"email": "new@example.com", "password": "short"},
        )
        created = await teacher(
            "POST",
            "/api/admin/users",
            201,
            json={"email": "new@example.com", "password": PASSWORD, "roles": ["ADMIN"]},
        )
        assert created["roles"] == ["ADMIN"]


async def test_admin_access_follows_current_roles(exams_app):
    async with PateraTestClient(exams_app) as client:
        response = await client.get("/admin/en/dashboard", follow_redirects=False)
        assert response.status_code == 303
        assert (await client.get("/admin/en/")).status_code == 200
        assert (await client.get("/admin", follow_redirects=False)).headers[
            "location"
        ] == "/admin/en/dashboard"

        teacher = Api(client, await login(client))
        dashboard = await client.get("/admin/en/dashboard")
        assert dashboard.status_code == 200
        assert "Users &amp; reports" in dashboard.text

        me = await teacher("GET", "/api/auth/me")
        await teacher(
            "POST",
            "/api/admin/users",
            201,
            json={
                "email": "second-admin@example.com",
                "password": PASSWORD,
                "roles": ["ADMIN"],
            },
        )
        await teacher(
            "PUT",
            f"/api/admin/users/{me['id']}",
            json={"email": me["email"], "roles": ["INSTRUCTOR"]},
        )
        response = await client.get("/admin/en/dashboard", follow_redirects=False)
        assert response.headers["location"] == "/admin/en/unauthorized"

        await client.get("/api/auth/logout")
        response = await client.get("/admin/en/dashboard", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/admin/en/"


async def test_admin_crud_obeys_domain_rules(exams_app, db):
    async with PateraTestClient(exams_app) as client:
        await login(client)

        async def form(method, path, data):
            return await client.request(
                method, path, files={k: (None, str(v)) for k, v in data.items()}
            )

        base = "/admin/en/databases/exams/model/"
        for model in (
            "User",
            "Subject",
            "Category",
            "Question",
            "Exam",
            "ExamQuestion",
            "ExamCategory",
            "Attempt",
            "AttemptQuestion",
        ):
            response = await client.get(base + model)
            assert response.status_code == 200, (model, response.text)

        owner = db.execute(
            "SELECT id FROM users WHERE email='teacher@example.com'"
        ).fetchone()["id"]
        other = db.execute(
            "SELECT id FROM users WHERE email='other@example.com'"
        ).fetchone()["id"]
        response = await form(
            "POST",
            base + "Subject/create",
            {"owner_id": owner, "name": " Astronomy ", "description": "Sky"},
        )
        assert response.status_code == 303, response.text
        subject = db.execute("SELECT id, name, description FROM subjects").fetchone()
        assert (subject["name"], subject["description"]) == ("Astronomy", "Sky")
        assert (
            await form(
                "POST",
                base + "Subject/create",
                {"owner_id": owner, "name": "Astronomy"},
            )
        ).status_code == 422
        assert (
            await form(
                "POST",
                base + "Category/create",
                {"owner_id": other, "subject_id": subject["id"], "name": "Stars"},
            )
        ).status_code == 422
        response = await form(
            "POST",
            base + "Category/create",
            {"owner_id": owner, "subject_id": subject["id"], "name": " Planets "},
        )
        assert response.status_code == 303, response.text
        category = db.execute("SELECT id, name FROM categories").fetchone()
        assert category["name"] == "Planets"
        response = await client.delete(base + "Subject/pk/id/" + subject["id"])
        assert response.status_code == 422
        assert "categories and exams first" in response.json()["message"]

        question = {
            "owner_id": owner,
            "subject_id": subject["id"],
            "category_id": category["id"],
            "question_text": "Red planet?",
            "answer_1": "Mars",
            "answer_2": "Venus",
            "answer_3": "Earth",
            "answer_4": "Jupiter",
            "correct_answer": "0",
            "points": "2",
            "image": "",
        }
        assert (
            await form("POST", base + "Question/create", question)
        ).status_code == 303
        assert (
            await form(
                "POST", base + "Question/create", {**question, "owner_id": other}
            )
        ).status_code == 422
        question_id = db.execute("SELECT id FROM questions").fetchone()["id"]
        url = base + "Question/pk/id/" + question_id
        assert (await form("PUT", url, {**question, "points": "3"})).status_code == 303
        assert (
            await form("PUT", url, {**question, "correct_answer": "4"})
        ).status_code == 422
        assert (
            await form("PUT", url, {**question, "owner_id": other})
        ).status_code == 422

        exam = {
            "owner_id": owner,
            "subject_id": subject["id"],
            "title": "Planets",
            "pass_percentage": "50",
            **window(),
        }
        assert (await form("POST", base + "Exam/create", exam)).status_code == 303
        assert (
            await form("POST", base + "Exam/create", {**exam, **window(1, -1)})
        ).status_code == 422
        exam_id = db.execute("SELECT id FROM exams").fetchone()["id"]
        response = await form(
            "POST",
            base + "ExamQuestion/create",
            {"exam_id": exam_id, "question_id": question_id, "position": "0"},
        )
        assert response.status_code == 303, response.text
        stored = db.execute("SELECT subject_id FROM exam_questions").fetchone()
        assert stored["subject_id"] == subject["id"]

        await form("POST", base + "Subject/create", {"owner_id": owner, "name": "Sea"})
        sea = db.execute("SELECT id FROM subjects WHERE name='Sea'").fetchone()["id"]
        response = await form(
            "PUT", base + "Exam/pk/id/" + exam_id, {**exam, "subject_id": sea}
        )
        assert response.status_code == 422
        await form(
            "POST", base + "Exam/create", {**exam, "subject_id": sea, "title": "Sea"}
        )
        sea_exam = db.execute("SELECT id FROM exams WHERE title='Sea'").fetchone()
        response = await form(
            "POST",
            base + "ExamQuestion/create",
            {"exam_id": sea_exam["id"], "question_id": question_id, "position": "0"},
        )
        assert response.status_code == 422
        assert "exam's subject" in response.json()["details"][0]["msg"]

        attempt = (
            await client.post(
                "/api/attempts/",
                json={"exam_id": exam_id, "email": "learner@example.com"},
            )
        ).json()
        result = await client.post(
            f"/api/attempts/{attempt['id']}/submit", json={"answers": {question_id: 0}}
        )
        assert result.json()["points"] == 3

        response = await form(
            "PUT",
            base + "Attempt/pk/id/" + attempt["id"],
            {"student_email": "Corrected@Example.com"},
        )
        assert response.status_code == 303, response.text
        row = db.execute("SELECT student_email, earned_points FROM attempts").fetchone()
        assert tuple(row) == ("corrected@example.com", 3)
        archived = db.execute("SELECT id FROM attempt_questions").fetchone()["id"]
        response = await client.delete(base + "AttemptQuestion/pk/id/" + archived)
        assert response.status_code == 422
        assert "whole attempt" in response.json()["message"]
        # Deleting the attempt in Admin removes its archived questions too.
        response = await client.delete(base + "Attempt/pk/id/" + attempt["id"])
        assert response.status_code in (200, 303), response.text
        assert db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM attempt_questions").fetchone()[0] == 0
        response = await client.delete(base + "User/pk/id/" + owner)
        assert response.status_code == 422
        assert response.json()["message"] == "Keep at least one admin"
        response = await client.get(base + "Session")
        assert response.status_code == 404
        assert "Unknown database or model" in response.text

        new_user = {
            "email": "native@example.com",
            "password": "native-password-123",
            "is_instructor": "on",
        }
        assert (await form("POST", base + "User/create", new_user)).status_code == 303
        assert (
            await form(
                "POST",
                base + "User/create",
                {**new_user, "email": "short@example.com", "password": "short"},
            )
        ).status_code == 422
        stored = db.execute(
            "SELECT id, password_hash, token_version FROM users WHERE email='native@example.com'"
        ).fetchone()
        assert stored["password_hash"].startswith("bcrypt-sha256$")
        native = await login(client, "native@example.com", "native-password-123")
        await login(client)

        user_url = base + "User/pk/id/" + stored["id"]
        response = await form(
            "PUT",
            user_url,
            {
                "email": "native@example.com",
                "password": "changed-password-123",
                "is_instructor": "on",
            },
        )
        assert response.status_code == 303, response.text
        assert (
            db.execute(
                "SELECT token_version FROM users WHERE id=?", (stored["id"],)
            ).fetchone()[0]
            == 1
        )
        client.client.cookies.clear()
        assert (await client.get("/api/auth/me", headers=native)).status_code == 401
        await login(client, "native@example.com", "changed-password-123")


@pytest.mark.parametrize(
    "role,expected",
    [("instructor", [1, 0]), ("ADMIN", [0, 1]), ("both", [1, 1])],
)
def test_user_cli(exams_app, create_user, db, monkeypatch, role, expected):
    from app.cli import users_cli

    create_user("new@example.com", role)
    row = db.execute(
        "SELECT is_instructor, is_admin, password_hash FROM users WHERE email='new@example.com'"
    ).fetchone()
    assert [row["is_instructor"], row["is_admin"]] == expected
    assert row["password_hash"].startswith("bcrypt-sha256$")
    with pytest.raises(SystemExit):
        create_user("new@example.com", role)
    with pytest.raises(SystemExit):
        create_user("invalid@example.com", "student")
    with pytest.raises(SystemExit):
        create_user("weak@example.com", "instructor", password="short")
    passwords = iter([PASSWORD, "different-password"])
    with pytest.raises(SystemExit):
        monkeypatch.setattr(users_cli, "getpass", lambda _prompt: next(passwords))
        exams_app.run_cli("users:create", command_args=["mismatch@example.com"])
    assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 3


async def test_legacy_werkzeug_hash_is_upgraded_on_login(exams_app, db):
    with db:
        db.execute(
            "UPDATE users SET password_hash=? WHERE email='other@example.com'",
            (generate_password_hash("legacy-password-123"),),
        )
    async with PateraTestClient(exams_app) as client:
        await login(client, "other@example.com", "legacy-password-123")
    stored = db.execute(
        "SELECT password_hash FROM users WHERE email='other@example.com'"
    ).fetchone()[0]
    assert stored.startswith("bcrypt-sha256$")


def test_sqlite_foreign_keys_are_on_in_the_example_settings(env, monkeypatch):
    from app import App

    application = App(cli_mode=True)
    assert application.configs.EXAMS_DB.SQLITE_FOREIGN_KEYS is True
    application._remove_logger_sinks()

    monkeypatch.setenv("PATERA_EXAMS_DB__SQLITE_FOREIGN_KEYS", "false")
    application = App(cli_mode=True)
    assert application.configs.EXAMS_DB.SQLITE_FOREIGN_KEYS is False
    application._remove_logger_sinks()


async def test_deleting_an_exam_cascades_to_its_question_selection(exams_app, db):
    async with PateraTestClient(exams_app) as client:
        teacher = Api(client, await login(client))
        _, question = await bank(teacher)
        exam = await teacher(
            "POST",
            "/api/exams/",
            201,
            json={
                "subject_id": question["subject_id"],
                "title": "Quiz",
                **window(),
                "question_ids": [question["id"]],
            },
        )
        await teacher("DELETE", f"/api/exams/{exam['id']}", 204)
    assert db.execute("SELECT COUNT(*) FROM exam_questions").fetchone()[0] == 0


async def test_openapi_documents_the_api(exams_app):
    async with PateraTestClient(exams_app) as client:
        response = await client.get("/openapi/specs.json")
        assert response.status_code == 200, response.text
        paths = response.json()["paths"]
        assert "/api/auth/login" in paths and "/api/exams/{exam_id}" in paths


PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cf000000020001e221bc330000000049454e44ae426082"
)


async def test_admin_question_image_upload_and_exam_dates(exams_app, db):
    async with PateraTestClient(exams_app) as client:
        await login(client)

        async def form(method, path, data, image=None):
            files = {k: (None, str(v)) for k, v in data.items()}
            if image is not None:
                files["image"] = image
            return await client.request(method, path, files=files)

        base = "/admin/en/databases/exams/model/"
        page = await client.get(base + "Question")
        assert 'type="file"' in page.text and 'id="update-field-image"' in page.text
        assert 'name="remove_image"' in page.text
        assert page.text.count("<latex-input data-field-name=") == 10
        assert (
            '<textarea name="question_text" id="create-field-question_text"'
            in page.text
        )
        assert '<input name="answer_1" id="update-field-answer_1"' in page.text

        owner = db.execute(
            "SELECT id FROM users WHERE email='teacher@example.com'"
        ).fetchone()[0]
        await form("POST", base + "Subject/create", {"owner_id": owner, "name": "Art"})
        subject = db.execute("SELECT id FROM subjects").fetchone()[0]
        await form(
            "POST",
            base + "Category/create",
            {"owner_id": owner, "subject_id": subject, "name": "Colour"},
        )
        category = db.execute("SELECT id FROM categories").fetchone()[0]
        question = {
            "owner_id": owner,
            "subject_id": subject,
            "category_id": category,
            "question_text": "Which colour is $\\mathrm{rgb}(255, 0, 0)$?",
            "answer_1": "Red",
            "answer_2": "Green",
            "answer_3": "Blue",
            "answer_4": "Grey",
            "correct_answer": "0",
            "points": "1",
        }
        response = await form(
            "POST", base + "Question/create", question, ("p.png", PNG, "image/png")
        )
        assert response.status_code == 303, response.text
        stored = db.execute("SELECT id, image FROM questions").fetchone()
        assert stored["image"].startswith("data:image/png;base64,")

        response = await form(
            "POST",
            base + "Question/create",
            question,
            ("p.png", b"not an image", "image/png"),
        )
        assert response.status_code == 422
        assert "PNG, JPEG, GIF or WebP" in response.json()["details"][0]["msg"]

        url = base + "Question/pk/id/" + stored["id"]
        assert (await form("PUT", url, {**question, "points": "2"})).status_code == 303
        assert (
            db.execute("SELECT image FROM questions").fetchone()[0] == stored["image"]
        )
        assert (
            await form("PUT", url, {**question, "remove_image": "on"})
        ).status_code == 303
        assert db.execute("SELECT image FROM questions").fetchone()[0] == ""

        page = await client.get(base + "Exam")
        assert 'type="datetime-local"' in page.text and 'data-utc="true"' in page.text
        exam = {
            "owner_id": owner,
            "subject_id": subject,
            "title": "Colours",
            "pass_percentage": "50",
            "available_from": "2026-10-20T08:00:00.000Z",
            "available_until": "2026-10-20T10:30:00.000Z",
        }
        assert (await form("POST", base + "Exam/create", exam)).status_code == 303
        row = db.execute("SELECT available_from, available_until FROM exams").fetchone()
        assert tuple(row) == ("2026-10-20T08:00:00+00:00", "2026-10-20T10:30:00+00:00")


async def test_math_rendering_assets_are_served(exams_app):
    async with PateraTestClient(exams_app) as client:
        page = (await client.get("/")).text
        for asset in (
            "/static/vendor/temml/temml.min.js",
            "/static/vendor/temml/Temml-Local.css",
            "/static/math_text.js",
            "/static/math_text.css",
        ):
            assert asset in page
            assert (await client.get(asset)).status_code == 200
        assert (await client.get("/static/vendor/temml/Temml.woff2")).status_code == 200


async def test_subjects_hold_categories_questions_and_exams(exams_app, db):
    async with PateraTestClient(exams_app) as client:
        teacher = Api(client, await login(client))
        other = Api(client, await login(client, "other@example.com"))
        client.client.cookies.clear()

        maths = await teacher(
            "POST",
            "/api/subjects/",
            201,
            json={"name": " Mathematics ", "description": "Year 1"},
        )
        assert maths == {**maths, "name": "Mathematics", "description": "Year 1"}
        physics = await subject(teacher, "Physics")
        await teacher("POST", "/api/subjects/", 409, json={"name": "Physics"})
        await teacher("POST", "/api/subjects/", 422, json={"name": " "})
        assert [s["name"] for s in await teacher("GET", "/api/subjects/")] == [
            "Mathematics",
            "Physics",
        ]
        assert await other("GET", "/api/subjects/") == []
        await subject(other, "Physics")

        # A category needs one of the instructor's own subjects.
        await teacher("POST", "/api/categories/", 422, json={"name": "Algebra"})
        await other(
            "POST",
            "/api/categories/",
            400,
            json={"subject_id": maths["id"], "name": "Algebra"},
        )
        algebra = await teacher(
            "POST",
            "/api/categories/",
            201,
            json={"subject_id": maths["id"], "name": "Algebra"},
        )
        mechanics = await teacher(
            "POST",
            "/api/categories/",
            201,
            json={"subject_id": physics["id"], "name": "Mechanics"},
        )

        # A question's category must belong to the question's subject.
        response = await client.post(
            "/api/questions/",
            headers=teacher.headers,
            json={**question_body(algebra), "subject_id": physics["id"]},
        )
        assert response.status_code == 400
        assert "category of the selected subject" in response.json()["message"]
        question = await teacher(
            "POST", "/api/questions/", 201, json=question_body(algebra)
        )
        assert (question["subject_id"], question["category_id"]) == (
            maths["id"],
            algebra["id"],
        )
        moved = await teacher(
            "POST", "/api/questions/", 201, json=question_body(mechanics)
        )

        # An exam selects questions and random categories of its own subject.
        exam = {"subject_id": physics["id"], "title": "Forces", **window()}
        await teacher(
            "POST", "/api/exams/", 400, json={**exam, "question_ids": [question["id"]]}
        )
        await teacher(
            "POST",
            "/api/exams/",
            400,
            json={**exam, "random": {"category_ids": [algebra["id"]], "count": 1}},
        )
        created = await teacher(
            "POST",
            "/api/exams/",
            201,
            json={**exam, "random": {"category_ids": [mechanics["id"]], "count": 1}},
        )
        assert created["subject_id"] == physics["id"]
        assert created["question_ids"] == [moved["id"]]

        # Moving an exam to another subject replaces its selection.
        updated = await teacher(
            "PUT",
            f"/api/exams/{created['id']}",
            json={**exam, "subject_id": maths["id"], "question_ids": [question["id"]]},
        )
        assert updated["subject_id"] == maths["id"]
        assert updated["question_ids"] == [question["id"]]
        rows = db.execute("SELECT subject_id FROM exam_questions").fetchall()
        assert [row["subject_id"] for row in rows] == [maths["id"]]

        # Content used elsewhere cannot move subjects or disappear.
        await teacher(
            "PUT",
            f"/api/questions/{question['id']}",
            409,
            json={**question_body(mechanics)},
        )
        await teacher(
            "PUT",
            f"/api/categories/{algebra['id']}",
            409,
            json={"subject_id": physics["id"], "name": "Algebra"},
        )
        await teacher("DELETE", f"/api/subjects/{maths['id']}", 409)
        await other("DELETE", f"/api/subjects/{physics['id']}", 404)

        # Without its exam, the question moves; an empty subject is deleted.
        await teacher("DELETE", f"/api/exams/{created['id']}", 204)
        relocated = await teacher(
            "PUT", f"/api/questions/{question['id']}", json=question_body(mechanics)
        )
        assert relocated["subject_id"] == physics["id"]
        await teacher(
            "PUT",
            f"/api/categories/{algebra['id']}",
            json={"subject_id": physics["id"], "name": "Algebra"},
        )
        renamed = await teacher(
            "PUT",
            f"/api/subjects/{maths['id']}",
            json={"name": "Maths", "description": ""},
        )
        assert renamed["name"] == "Maths"
        await teacher("DELETE", f"/api/subjects/{maths['id']}", 204)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


async def test_deleting_submissions_and_exam_reports(exams_app, db):
    async with PateraTestClient(exams_app) as client:
        teacher = Api(client, await login(client))
        other = Api(client, await login(client, "other@example.com"))
        client.client.cookies.clear()
        _, question = await bank(teacher)

        async def exam(title):
            return await teacher(
                "POST",
                "/api/exams/",
                201,
                json={
                    "subject_id": question["subject_id"],
                    "title": title,
                    **window(),
                    "question_ids": [question["id"]],
                },
            )

        async def attempt(exam_id, email, submit=True):
            started = await client.post(
                "/api/attempts/", json={"exam_id": exam_id, "email": email}
            )
            assert started.status_code == 201, started.text
            attempt_id = started.json()["id"]
            if submit:
                response = await client.post(
                    f"/api/attempts/{attempt_id}/submit",
                    json={"answers": {question["id"]: 1}},
                )
                assert response.status_code == 200, response.text
            return attempt_id

        quiz, test = await exam("Quiz"), await exam("Test")
        first = await attempt(quiz["id"], "a@example.com")
        second = await attempt(quiz["id"], "b@example.com")
        in_progress = await attempt(quiz["id"], "c@example.com", submit=False)
        await attempt(test["id"], "d@example.com")

        # One submission: only the exam's instructor may delete it.
        await other("DELETE", f"/api/reports/attempts/{first}", 404)
        await teacher("DELETE", f"/api/reports/attempts/{in_progress}", 404)
        await teacher("DELETE", f"/api/reports/attempts/{first}", 204)
        await teacher("DELETE", f"/api/reports/attempts/{first}", 404)
        reports = {r["exam_title"]: r for r in await teacher("GET", "/api/reports/")}
        assert reports["Quiz"]["count"] == 1
        assert reports["Quiz"]["attempts"][0]["id"] == second

        # A whole report: its submissions go, attempts in progress stay.
        await other("DELETE", f"/api/reports/{quiz['id']}", 404)
        await teacher("DELETE", f"/api/reports/{quiz['id']}", 204)
        await teacher("DELETE", f"/api/reports/{quiz['id']}", 404)
        assert [r["exam_title"] for r in await teacher("GET", "/api/reports/")] == [
            "Test"
        ]
        remaining = db.execute("SELECT id FROM attempts ORDER BY student_email")
        assert [row["id"] for row in remaining.fetchall()][0] == in_progress
        submitted = await client.post(
            f"/api/attempts/{in_progress}/submit",
            json={"answers": {question["id"]: 1}},
        )
        assert submitted.status_code == 200
        orphans = db.execute(
            "SELECT COUNT(*) FROM attempt_questions WHERE attempt_id NOT IN"
            " (SELECT id FROM attempts)"
        ).fetchone()[0]
        assert orphans == 0

        # Administrators may delete any instructor's reports.
        await other("DELETE", f"/api/admin/reports/{test['id']}", 403)
        await teacher("DELETE", f"/api/admin/reports/{test['id']}", 204)
        await teacher("DELETE", f"/api/admin/reports/attempts/{in_progress}", 204)
        assert db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM attempt_questions").fetchone()[0] == 0
