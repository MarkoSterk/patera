# Administrative interfaces

Install `patera-admin`. Subclass `AdminInterface` from `patera.admin`, register
that class in `app_extensions`, and declare the matching upper-snake field with
`AdminConfig` on `Config` (e.g. `BLOG_ADMIN: AdminConfig` for `BlogAdmin`); it is
required. Mark a `SqlDatabase` subclass with `@admin_database` (from
`patera.admin`) to show its overview, and set `expose_in_admin = True` in a
model's `Meta` to make that model editable; a database with an exposed model is
shown without the decorator. Expose models deliberately: setting the flag on a
shared base model's `Meta` exposes every model that extends it.

Key fields include `ADMIN_BASE_URL`, `DEFAULT_LANGUAGE`, `URL_FOR_FOR_LOGIN` and
`URL_FOR_FOR_LOGOUT` (the repeated FOR is intentional). Login/logout values are
route names implemented by the application. Admin does not create accounts or
provide your authentication policy. URLs include a language segment, e.g.
`/admin/en/dashboard`, plus the application URL prefix when configured.

Map roles returned by the auth loader to `Permissions` values from `patera.admin`:
`ADMIN_CAN_ENTER`, `ADMIN_CAN_VIEW`, `ADMIN_CAN_CREATE`, `ADMIN_CAN_EDIT`,
`ADMIN_CAN_DELETE`. A role named `admin` does not automatically grant these.
Each action needs entry permission and its own permission. Protect operational
panels and changing requests, not merely the dashboard navigation.

After version 0.19.0, Admin rejects POST, PUT, PATCH and DELETE requests to its own
routes with 403 when a page of another origin sent them (CSRF), using the browser's
`Sec-Fetch-Site` and `Origin` headers. Do not add a token or patch Admin's scripts.
Allow another origin with `TRUSTED_ORIGINS` in `AdminConfig`. With 0.19.0 or older,
add a middleware that makes the same check. The application's own endpoints,
including login and logout, always need their own CSRF protection.

Model form metadata derives from
`patera.database.sql.declarative_base.ModelMeta`. Exclude sensitive/uneditable
fields and provide create/update schemas. `admin_create`, `admin_update`, and
`admin_delete` hooks implement application rules; raise `AdminFormError` from
`patera.admin.form_values` for field errors. After version 0.19.0, JSON and array
columns are edited as JSON text, and values the database refuses (duplicates,
references, constraints) answer 409 or 422; do not catch those in the hooks. After 0.19.0,
`SelectInput(options_url=...)` loads choices from an endpoint, which needs its own
permission check, and `JsonInput` edits JSON. `Meta` settings name
attributes, never differing column names (after 0.19.0 a startup error). Generic CRUD does not know password
hashing, ownership, or publication rules. Test direct requests with forged fields
and insufficient permissions, not just the displayed form.

Sources: tutorial chapters 11 and 19; architecture chapter 17.
