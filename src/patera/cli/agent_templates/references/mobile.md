# Mobile applications (experimental)

Install `patera-mobile` (with `patera-mobile[briefcase]` as a development
dependency to build). Imports come from `patera.mobile`: `Mobile`,
`MobileConfig`, `run_on_phone`. Register `Mobile` in `app_extensions` and declare
`MOBILE: MobileConfig` on the configuration class. The same ASGI app runs inside
the Android or iOS app, and a web view shows its pages; controllers remain
unchanged.

## Commands

```sh
uv run patera cli mobile:config             # writes mobile.toml (identifier)
uv run patera cli mobile:env                # writes mobile.env (settings)
uv run patera cli mobile:check [system]     # only looks; prints what is missing
uv run patera cli mobile:run android|ios [device]
uv run patera cli mobile:package android [aab|apk|debug-apk]
uv run patera cli mobile:package ios        # returns the Xcode project
```

Python 3.13 only. Never accept SDK licences or create signing identities for the
developer: release files are unsigned on purpose. Do not edit `build/mobile/`,
which every run writes again; change `mobile.toml`, whose `[briefcase]` tables take
any other Briefcase setting.

## Configuration, data and secrets

The app does not read `.env`. `mobile.env` and the application's code ship inside
the app, where anyone can read them: no passwords, keys or tokens. A declared
`SECRET_KEY` is generated per installation. Use `${PATERA_DATA_DIR}` in paths,
for example for a SQLite database, and `user_data_dir(APP_NAME)` from
`patera.embedded` in code. Nothing next to the application's code is writable.

## Code that also runs on phones

- Do not import `patera.desktop`, `webview`, `psutil` or servers at the top of a
  module; `mobile:check` names the file and line. Import `user_data_dir` and
  `settings_file` from `patera.embedded` instead of `patera.desktop`.
- Packages with compiled code need a phone build. `pydantic-core`, `bcrypt` and
  `greenlet` are handled; others go under `wheels` in `mobile.toml`.
- Phones end apps in the background without running shutdown methods: save data
  when it changes. iOS closes WebSockets while the app is hidden; reconnect.
- Task manager jobs run only while the app does. Desktop UI pages, downloads on
  Android, and camera or location requests from pages are not supported.
- Other sites, `mailto:` and `tel:` open outside the app; other schemes are
  ignored.

`mobile:run ios` empties the app's data at each run. Verify on an emulator or
simulator, including a restart: a successful build alone is insufficient.

Sources: `packages/patera-mobile/README.md` and `docs/extensions/mobile.md`;
architecture chapter 19.
