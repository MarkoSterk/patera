# Email

Install `patera-email`. Subclass `EmailClient` from `patera.email`, e.g. `Mail`,
inject it where mail is sent, and declare `MAIL: EmailConfig` (the subclass name
in upper snake case) with SMTP settings; without that field the application does
not start. `EmailClient` is a `Service`, application-scoped by default.

```python
from typing import TYPE_CHECKING

from patera.email import EmailClient

if TYPE_CHECKING:
    from app import App


class Mail(EmailClient["App"]):
    pass

```

Put the SMTP settings in `.env`:

```dotenv
PATERA_MAIL__SENDER_NAME_OR_ADDRESS="App <app@example.test>"
PATERA_MAIL__SMTP_SERVER=localhost
PATERA_MAIL__SMTP_PORT=1025
```

`await mail.send_email(recipient, subject, body)` accepts one address string or a
list. A comma-separated string is not split. Attachments map filenames to bytes.
Use the client's template APIs for rendered mail, inspecting their signatures.

`USE_TLS` means STARTTLS (commonly 587); `USE_SSL` means implicit TLS (commonly
465). They are mutually exclusive. Credentials are used only when both username
and password are supplied; declare them through environment-backed settings.
Each send creates its SMTP connection.

Use a capture service or fake client in tests. A send is an external side effect
that a database rollback cannot undo. Use a durable outbox and idempotent retry
strategy when delivery must track committed business operations. Scheduling an
in-memory task alone does not guarantee delivery after a crash.

Sources: tutorial chapters 12 and 19; architecture chapter 18.
