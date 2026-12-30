# E-mail

`patera-email` is an async SMTP e-mail client with Jinja templates.

```sh
uv add "patera[email]"
```

## Setup

```python
from patera.email import EmailClient, EmailConfig


class Mailer(EmailClient):
    pass


class Config(BaseConfig):
    ...
    MAILER: EmailConfig
```

```sh
# .env
PATERA_MAILER__SENDER_NAME_OR_ADDRESS="My app <noreply@example.com>"
PATERA_MAILER__SMTP_SERVER=smtp.example.com
PATERA_MAILER__SMTP_PORT=587
PATERA_MAILER__USERNAME=user
PATERA_MAILER__PASSWORD=secret
PATERA_MAILER__USE_TLS=true
```

`EmailClient` is a [service](../guide/dependency-injection.md): inject `Mailer` where e-mail is sent, or
list it in `app_extensions` so its settings are checked at startup. Its `init()` cannot register
template paths or other parts of the application; keep e-mail templates in the application's own
template folders. Keep the password out of version control and of the configuration class.

## Sending

```python
mailer: Inject[Mailer]
...
await self.mailer.send_email(
    "ana@example.com", "Report", "See attachment", attachments={"report.csv": data},
)
await self.mailer.send_email_with_template(
    ["a@example.com"], "Welcome", "mail/welcome.txt", context={"name": "Ana"},
)
```

- The recipient is one address string or a list; a comma-separated string is not split.
- Attachments map file names to bytes.
- Each send opens its own SMTP connection.

## TLS

- `USE_TLS` means STARTTLS (commonly port 587).
- `USE_SSL` means implicit TLS (commonly port 465).
- They are mutually exclusive. Credentials are used only when both username and password are set.

## Reliability

A send is an external side effect that a database rollback cannot undo. When delivery must track
committed business operations, use a durable outbox and an idempotent retry strategy; an
in-memory background task alone does not guarantee delivery after a crash. In tests, use a
capture service or a fake client.
