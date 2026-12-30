# Quick Exams

A complete Patera example with an instructor workspace, Patera Admin, and
public student exams. It uses Patera controllers and services, `patera-database`
repositories with `@transactional` request sessions, `patera-migrate`,
`patera-auth` with stateless JWT access tokens, and `patera-admin`. The browser
UI is a Jinja page with plain JavaScript; no frontend build or external QR
service is needed.

## Run

From `examples/quick_exams`, with the repository's virtual environment
(or `uv sync` for an independent installation):

```powershell
../../.venv/Scripts/patera.exe cli migrate:init
../../.venv/Scripts/patera.exe cli migrate:migrate
../../.venv/Scripts/patera.exe cli migrate:validate
../../.venv/Scripts/patera.exe cli users:create instructor@example.com both
../../.venv/Scripts/patera.exe dev
```

Open <http://localhost:3000>. `patera dev` and `patera cli` load the first of
`.env`, `.env.dev` and `.env.local` they find in the current folder. The
`.env.dev` file is ready for local development: it has a development
secret key and uses the database `exams.sqlite3` in this folder. Never use it
elsewhere.

For any other environment, copy `.env.example` to `.env` (which takes
precedence and is ignored by Git) and set your own values. The application
refuses to start without a `PATERA_SECRET_KEY` of at least 32 characters;
generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`.

### Settings

`app/configs.py` declares the settings, and `.env` (or the environment) holds
their values. `.env.example` lists all of them; these are the ones to review:

| Variable | In `.env.example` | Purpose |
| --- | --- | --- |
| `PATERA_SECRET_KEY` | (empty; required) | Signs the JWT access tokens. |
| `PATERA_PUBLIC_URL` | `http://localhost:3000` | Origin used in exam QR codes; `https://` also makes the auth cookie Secure. |
| `PATERA_CLOUDFLARE_TUNNEL_URL` | (unset) | Name of a cloudflared quick tunnel, the `<name>` in `https://<name>.trycloudflare.com`. When set, exam QR codes use the tunnel instead of `PATERA_PUBLIC_URL`. |
| `PATERA_EXAMS_DB__DATABASE_URI` | `sqlite+aiosqlite:///exams.sqlite3` | The exams database, relative to the current folder. |
| `PATERA_EXAMS_DB__SQLITE_FOREIGN_KEYS` | `true` | Enforce foreign keys on SQLite; the schema's cascades and restrictions rely on it. Off when the variable is missing. |
| `PATERA_EXAMS_DB__SQLITE_BUSY_TIMEOUT` | driver default, 5 seconds | Seconds a write waits for another connection's lock before failing. |
| `PATERA_JWT_LIFETIME_SECONDS` | `28800` (8 hours) | How long a sign-in lasts. |

For students on other devices, use a reachable host and set `PATERA_PUBLIC_URL`
to that origin. Use HTTPS for a hosted deployment and apply login and request
rate limits at the reverse proxy.

### Create users with the Patera CLI

```sh
patera cli users:create teacher@example.com instructor
patera cli users:create administrator@example.com admin
patera cli users:create owner@example.com both
```

The role defaults to `instructor` and is case-insensitive. The command prompts
for the password (12+ characters) and a confirmation; passwords are never
command-line arguments. Duplicate emails, unknown roles, short passwords and
mismatched confirmations fail without creating a user. The command
(`app/cli/users_cli.py`) runs in a database session opened by `@cli_session`.

### Import a question bank

```sh
patera cli questions:import teacher@example.com
patera cli questions:import teacher@example.com path/to/questions.json
```

`questions:import` loads a question bank into the account of an existing
instructor, identified by email. Without a path it imports the bundled
**Biomehanika** bank, `data/biomehanika/questions.json`: 454 Slovenian
multiple-choice questions in 19 categories, 20 of them with a diagram from
`data/biomehanika/images/`. The lecture decks are in the same folder.

The categories follow the lectures. Each lecture ends three segments with a
quick test (a "HITRI TEST" slide), and a category's prefix names the test by
which its topic has been taught: `P2-T1 Antropometrija` is lecture 2, up to its
first quick test. A quick exam therefore selects every category up to its own
label – for P2-T1, all `P1-…` categories and the `P2-T1 …` ones. The names
sort in teaching order in the category lists.

To start over, `questions:clear` deletes all of an instructor's questions and
categories in a subject (by default the bundled bank's subject) and keeps the
subject itself:

```sh
patera cli questions:clear teacher@example.com
patera cli questions:clear teacher@example.com Biomehanika yes
```

It asks for the subject name as confirmation unless `yes` is given. If an exam
still selects some of the questions or draws from the categories, it names the
exam and deletes nothing; delete or change those exams first. Archived attempts
and reports keep their own copies and are not affected.

The bank names its subject, declares its categories, and lists questions:

```json
{
  "subject": {"name": "Biomehanika", "description": "..."},
  "categories": [{"key": "sklepi", "name": "Biomehanika sklepov"}],
  "questions": [{
    "category": "sklepi",
    "question_text": "Kateri sklep je najbolj prosto gibljiv?",
    "answers": ["Kolenski", "Glenohumeralni", "Sternoklavikularni", "Korakoklavikularni"],
    "correct_answer": 1,
    "points": 1,
    "image": ""
  }]
}
```

`correct_answer` is the 0-based index of the correct answer, as in the
`questions` table. `image` is empty or a PNG/JPEG/GIF/WebP path relative to
the bank file; it is stored as a data URL, like an upload. The subject and
categories are created when the user does not have them yet. A question
whose text the subject already contains is not created again; if the bank
puts it in another category it is moved there, with its content unchanged.
A bank can thus be imported again after it grows or its categories are
reorganised; categories it no longer uses are kept, and the empty ones are
listed so they can be deleted. The import runs in one transaction: an
unknown email, a user without the INSTRUCTOR role or an invalid question
leaves the database unchanged. `questions.json` is the master copy of the
bank and is edited directly; `data/biomehanika/build_images.py` redraws the
diagrams.

## Structure

```
app/
  __init__.py          App: infrastructure extensions (database, Admin)
  configs.py           typed settings (Config)
  database.py          ExamsDb (SqlDatabase + Migrate) and its manager
  models/              ORM models with the data rules; their Admin hooks apply them
  repository/          Repository subclasses with the queries
  schemas/             Pydantic request and response bodies
  errors.py            domain errors, free of HTTP
  exceptions/          ExamExceptionHandler: maps domain errors to HTTP responses
  services/            accounts (passwords, JWT), authoring, attempts, reports;
                       created when injected, and using the models' rules
  api/                 JSON controllers, one per file
  public/              the HTML page
  static/              exams.js, math_text.js and the vendored Temml library
  middleware/          JwtAuthentication, BrowserSecurity
  cli/                 users:create, questions:import, questions:clear
  migrations/          versioned SQL for Patera Migrate
data/biomehanika/      Biomehanika question bank (JSON) and its images
tests/                 pytest suite (PateraTestClient)
```

## Authentication

Staff sign in at `POST /api/auth/login`. The response contains a signed JWT
(HS256, `PATERA_SECRET_KEY`), and the same token is set in an HttpOnly,
SameSite=Strict cookie so the browser UI and Patera Admin never handle the
token in JavaScript. API clients send `Authorization: Bearer <token>`.

There is no server-side session store. `JwtAuthentication`
(`app/middleware/auth_middleware.py`) is a `patera-auth` `Authentication`
middleware: for every endpoint marked `@login_required` or `@role_required`,
it verifies the token's signature and expiry and loads the user. The user's
database row decides on every request:

- roles are read from the database, so a role change takes effect at once;
- the token carries the user's `token_version`; changing a password (in the
  workspace or in Patera Admin) increments it and invalidates all earlier
  tokens of that user;
- a user without roles has no staff access and cannot sign in.

Users change their own password from the account menu (their email in the
header) → **Change password**, which calls `POST /api/auth/password`. The
current password must be given, and the new one must differ from it and have
12+ characters. The change increments the token version, so every other
session ends; the response carries a fresh token and cookie, so the current
browser stays signed in.

Signing out (`GET /api/auth/logout`, also used by Patera Admin's logout button)
removes the cookie. Because tokens are stateless, a token copied elsewhere stays
valid until it expires; keep the lifetime short for hosted deployments.

Passwords are hashed with `AuthUtils` (bcrypt over SHA-256). Werkzeug hashes
from earlier versions of this example still verify and are replaced with the
new format at the next sign-in.

`BrowserSecurity` rejects cross-site state-changing requests and marks API and
Admin responses `Cache-Control: no-store`. JSON endpoints use `@consumes`, so
other content types are answered with 415 and invalid bodies with 422.

## API

| Method and path | Access | Purpose |
| --- | --- | --- |
| `POST /api/auth/login` | public | Sign in; returns the token and sets the cookie. |
| `GET /api/auth/logout` | public | Remove the cookie. |
| `GET /api/auth/me` | signed in | The current user and roles. |
| `POST /api/auth/password` | signed in | Change one's own password (`current_password`, `new_password`); returns a new token. |
| `GET, POST /api/subjects/`, `PUT, DELETE /api/subjects/<id>` | INSTRUCTOR | Own subjects. |
| `GET, POST /api/categories/`, `PUT, DELETE /api/categories/<id>` | INSTRUCTOR | Own categories. |
| `GET, POST /api/questions/`, `PUT, DELETE /api/questions/<id>` | INSTRUCTOR | Own questions. |
| `GET, POST /api/exams/`, `PUT, DELETE /api/exams/<id>` | INSTRUCTOR | Own exams. |
| `GET /api/exams/<id>/qr` | INSTRUCTOR | SVG QR code of the student link. |
| `GET /api/exams/<id>/docx` | INSTRUCTOR | The exam as a Word document. |
| `GET /api/reports/` | INSTRUCTOR | Reports of own exams. |
| `DELETE /api/reports/<exam_id>` | INSTRUCTOR | Delete all submissions of an own exam's report. |
| `DELETE /api/reports/attempts/<attempt_id>` | INSTRUCTOR | Delete one submission of an own exam. |
| `GET /api/admin/overview` | ADMIN | Users, counts and all reports. |
| `POST /api/admin/users`, `PUT /api/admin/users/<id>` | ADMIN | Create and edit users. |
| `DELETE /api/admin/reports/<exam_id>`, `DELETE /api/admin/reports/attempts/<attempt_id>` | ADMIN | Delete any report or submission. |
| `POST /api/attempts/` | public | Start an attempt (`exam_id`, `email`). |
| `POST /api/attempts/<id>/submit` | public | Submit answers; returns the score. |

Every endpoint that writes is `@transactional`: its request session commits
when the handler succeeds and rolls back when it raises. The generated OpenAPI
document is at `/openapi/docs`.

## Database and migrations

The database uses named relational columns. `app/models/` defines the ORM
models and `app/migrations/` creates their schema through Patera Migrate; the
application never creates or alters tables at startup.

| Table | Data |
| --- | --- |
| `users` | Email, password hash, INSTRUCTOR and ADMIN role flags, token version |
| `subjects` | Instructor ID, name (unique per instructor) and description |
| `categories` | Instructor/subject IDs and category name |
| `questions` | Instructor/subject/category IDs, question text, image, four answer columns, correct answer index, points |
| `exams` | Instructor/subject IDs, title, availability timestamps, pass percentage, random-per-attempt flag and question count |
| `exam_questions` | Exam/question links, their shared subject ID and display position |
| `exam_categories` | The categories a random-per-attempt exam draws from, with the exam's subject ID |
| `attempts` | Student email, timestamps, copied exam settings, grade |
| `attempt_questions` | Copied question text, image, answers and points, plus the student's selected answer |

`V1_1__stateless_jwt_auth.sql` removes the former `sessions` table and adds
`users.token_version`; staff then sign in again once. `V1_2__subjects.sql`
adds subjects and recreates the categories, questions, exams and exam
selections with their subject: **it deletes the existing categories,
questions and exams.** Users and archived attempts are kept. An existing
database is upgraded with `patera cli migrate:migrate`. `V1_3__random_per_attempt.sql`
adds `exams.random_per_attempt`, `exams.random_count` and the `exam_categories`
table; existing exams keep their fixed selection. Keep applied migration
files unchanged and add new versions for later changes.

Timestamps are ISO 8601 UTC strings. Foreign keys, unique constraints and checks
protect references, question ordering, answer indices and point values.
Composite foreign keys keep the subject hierarchy consistent in the database
itself: a subject's categories, questions and exams have the subject's owner,
a question's category belongs to the question's subject, and an exam selects
only questions of its own subject.
Archived source exam/question IDs intentionally have no foreign key to live
content. Deleting an exam removes its live question selection, while archives
remain intact. This small example uses SQLite and suits modest exam sizes and
traffic.

## Instructor workflow

1. Create a subject, such as *Mathematics*, with an optional description.
   Subjects group everything else.
2. Create categories: pick the subject first, then name the category.
3. Create questions: pick the subject, then one of its categories; the rest of
   the form opens once both are chosen. Each question has exactly four
   answers, one correct answer, a positive point value (default 1), and an
   optional PNG/JPEG/GIF/WebP image (up to 2 MB) stored with the question.
4. Create an exam for a subject with a title, opening and closing date/time,
   and a pass threshold (default 50%). Date/time inputs use the browser's
   timezone; storage and enforcement use UTC.
5. Select questions of the exam's subject manually, or choose some of its
   categories and generate a random set (default 10). The sample is drawn once
   when the exam is saved, so every student receives the same selection.
   Tick **Random for each attempt** instead to store only the categories and
   the number of questions: every attempt then draws its own random set from
   the categories' current questions when the student starts. Saving checks
   that the categories hold enough questions; if questions are later removed
   below the count, starting the exam fails with 400 until more are added.
6. Expand **Share exam** to copy or open the link or download its SVG QR code.
   **Export → .docx** on an exam downloads its questions as a Word document:
   numbered questions with images, answers labelled a) to d), and the correct
   answer in bold. LaTeX math is written as plain text with Unicode symbols
   (`$\frac{\sqrt{3}}{2}$` becomes `√3/2`). A random-per-attempt exam has no
   fixed questions, so each export draws a new random version.
7. Open **Reports** after submissions: count, pass rate, mean, minimum and
   maximum score, and each submission with its answers. Download a report as JSON.
   **Delete this submission** removes one submission and **Delete report** all
   submissions of the exam, after a confirmation; both are permanent, so
   download the report first if you need a copy. Attempts that students have
   started but not yet submitted are not part of a report and are kept, so
   those students can still submit.

The category, question and exam lists can be filtered by subject. Instructors
see and change only their own records; another instructor's record is answered
with 404. A question used by a live exam must be removed from that exam before
it is deleted or moved to another subject, a category must be empty before it
is deleted or moved, a category that a random-per-attempt exam draws from
cannot be deleted or moved, and a subject must have no categories or exams
before deletion (409). Changing an exam's subject replaces its question
selection and category pool.
Reports can only be deleted, never edited: a submission or a whole report is
removed together with its archived questions and answers.

## Students and grading

Anyone with the unpredictable exam link can enter an email and start during the
availability window. The email is self-reported, not verified; repeat attempts
are allowed and reported separately. For a random-per-attempt exam, each
start draws a new set of questions. Starting copies the exam, its pass
threshold, deadline, questions, images and answer keys into the archive, so
later edits or deletion of the live exam do not change a started attempt.

Students select one answer for every question and submit before the copied
deadline. Scores are weighted by question points; an answer earns all of its
question's points or none. Submission uses the random 192-bit attempt id kept
only in page memory. Its response holds that attempt's score and a one-time
review: every question with the student's answer and the correct one, shown
under the result as in the instructor's reports. The review exists only in
that response and in the open page; repeating the submission returns the
score without it, and no endpoint returns it again, so it is gone once the
page is closed or reloaded. Answer keys are never sent before submission.
Refreshing an unfinished student page starts a new attempt.

A student who has seen the review can pass the answers on. For exams with a
fixed selection, other students then know the key; random-per-attempt exams
limit this, since each attempt draws its own questions.

## Math in questions and answers

Question texts and answers can contain LaTeX math: `$…$` inline, `$$…$$` on a
centred line of its own, and `\$` for a literal dollar sign, for example
`Solve $x^2 - 5x + 6 = 0$.` The text is stored as typed. The browser renders it
with [Temml](https://temml.org) 0.14.0 (MIT licence), which converts LaTeX to
MathML; the library is served from `app/static/vendor/temml/`, so no CDN is
involved. `app/static/math_text.js` splits the text and renders each formula,
for students, in the workspace lists, the question editor (with a live preview
under each field) and the reports. Malformed math is shown as its source,
underlined in red.

The page's Content Security Policy allows no inline styles, so the renderer
applies the few styles Temml adds through the DOM instead of `style` attributes.
To update Temml, replace the four files in `app/static/vendor/temml/` with those
from the new release's `dist/` folder.

## Administration

The **Admin** link in the header opens Patera Admin at `/admin/en/dashboard`
(or `/admin`). Its sign-in page and logout button use the same JWT endpoints,
configured by `Config.ADMIN`. Users with the ADMIN role receive every Admin
permission; an INSTRUCTOR without ADMIN is sent to Admin's "unauthorized" page.

All nine models are registered under **Databases → Quick Exams**. The data
rules are methods of the models, such as `Subject.ensure_name_free`,
`Question.ensure_placement` and `User.ensure_admin_remains`. The services call
them for the API, and the models' Admin hooks call them for Admin forms
(`admin_clean`) and deletions (`admin_check_delete`), so both enforce the same
rules without Admin depending on the services: owners cannot change, subjects
must be their owner's, a question's category must belong to its subject, an
exam's selected questions must belong to the exam's subject, exam windows must
be valid, and the last administrator cannot be demoted or deleted. A subject,
category or question that is still in use cannot be deleted.
A password typed into the User form is hashed and invalidates the user's
existing tokens. Archived attempts allow email corrections only, and deleting
one removes its archived questions with it. The copied questions are immutable
and cannot be deleted on their own.

The models replace generated inputs with `Meta.custom_form_fields`. A
question's image is a `FileInput`: the uploaded file is checked by its content
(PNG, JPEG, GIF or WebP, up to 2 MB) and stored as a data URL. An update
without a new file keeps the image, and **Remove the current image** clears
it. An exam's availability uses `DateInput` date-and-time pickers in the
administrator's local time; the values are stored in UTC.

Question texts and answers use `LatexInput`, a textarea or text input with a
live preview of the rendered math underneath. Patera Admin brings its own copy
of Temml for it, so the Admin form does not depend on this application's
static files.

The workspace's **Users & reports** view lists users and counts, creates and
edits users and roles, and shows all archived reports, which administrators can
delete like instructors. Remove both roles to disable a user's staff access. Keep report exports and the database private:
they contain student email addresses and answer keys.

## Tests

From `examples/quick_exams`:

```powershell
../../.venv/Scripts/python.exe -m pytest -q
```

An independent installation needs the test tools first: `pip install "patera[testing]"`.

The tests run the application through `PateraTestClient` with a migrated
temporary database. They cover JWT sign-in by cookie and bearer token, expired
and forged tokens, token invalidation on password and role changes, role
checks, cross-origin and content-type protection, ownership, the subject
hierarchy, student answer-key
privacy, validation, snapshot isolation, availability windows, weighted grades,
archive retention, Admin CRUD through the domain rules, the CLI, the upgrade of
legacy password hashes, and the OpenAPI document.
