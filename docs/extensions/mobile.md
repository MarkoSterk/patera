# Mobile applications

!!! warning "Experimental"

    This package is not yet ready for production use; its API may change in any release.

`patera-mobile` makes an Android and an iOS app from a Patera application. The application runs
on the phone itself, in the app's own process, and a web view shows its pages: no server is
needed, and the app works offline. [Briefcase](https://briefcase.beeware.org) builds the apps;
their single screen is a [Toga](https://toga.beeware.org) web view.

```sh
uv add "patera[mobile]"
uv add --dev "patera-mobile[briefcase]" pillow   # to build the apps
```

Building needs Python 3.13 (the packages with compiled code are made for it) and:

- **Android:** the Android SDK. Briefcase downloads it the first time, several gigabytes, and asks
  you to accept Google's licences.
- **iOS:** a Mac with Xcode and a simulator.

`patera cli mobile:check` lists what is missing, with the command that adds it. It installs nothing
and accepts no licence for you.

## The first app

Register the extension and declare its settings:

```python
from patera.mobile import Mobile, MobileConfig


class Config(BaseConfig):
    ...
    MOBILE: MobileConfig


@app(__name__, configs=Config)
class App(Patera[Config]):
    app_extensions = [Mobile]
```

```sh
uv run patera cli mobile:config        # writes mobile.toml: set the app's identifier in it
uv run patera cli mobile:env           # writes mobile.env: the app's settings
uv run patera cli mobile:check
uv run patera cli mobile:run android   # an emulator or a connected phone
uv run patera cli mobile:run ios       # a simulator
```

An app does not read `.env`. Change its settings in [`mobile.env`](#mobileenv), for example
`PATERA_MOBILE__BACKGROUND_COLOR="#17191C"`.

`mobile:run` builds the app, installs it, starts it and shows its log until you press Ctrl+C. A
second argument chooses the device: an Android serial number or emulator (`emulator-5554`), or the
name of a simulator (`"iPhone 17e"`). There is no auto-reload: run it again after a change. It is
faster from the second time on. Use `patera dev` for everything that does not need the phone.

!!! note

    `mobile:run ios` starts with empty data every time, because Briefcase removes the app from the
    simulator before it installs it again. Updates of an installed app keep the data.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `INDEX_PAGE` | `"/"` | The page the app opens: a path relative to `URL_PREFIX`. |
| `TITLE` | `None` | The title of a bar above the page. Not set: no bar, the page fills the screen. |
| `BACKGROUND_COLOR` | `"#FFFFFF"` | Shown before the page has loaded and behind the status bar; set it to the page's background. The status bar's icons are dark or light to suit it. |
| `RESTORE_PAGE` | `True` | Open the page the user was on when the app starts again. |
| `DEV_TOOLS` | `None` | The page can be inspected from a computer (`chrome://inspect`, Safari's Develop menu). Not set: on when `DEBUG` is on. Android always allows it in debug builds. |

### mobile.toml

`mobile.toml` describes the app to the stores and the phone. Only `identifier` is required.

| Setting | Default | Meaning |
|---|---|---|
| `identifier` | | The app's name in the stores, forever: a domain name of yours in reverse and a name, `"com.example.notes"`. |
| `name`, `version` | `APP_NAME`, `VERSION` | The version is one to three numbers. |
| `build` | `1` | Count it up for every upload of the same version, up to 99. |
| `description`, `author` | | |
| `icon` | Briefcase's | A square PNG image, at least 1024 pixels wide. Every size is made from it. |
| `requirements` | `[]` | Packages only the app needs. |
| `wheels` | `[]` | Phone builds of packages with compiled code, see below. |
| `excludes` | `[]` | More files of the application's package that are not copied. |
| `[permissions]` | | What the app asks the user to allow, and why: `camera`, `microphone`, `bluetooth`, `photo_library`, `coarse_location`, `fine_location`, `background_location`. |
| `[briefcase]`, `[briefcase.android]`, `[briefcase.iOS]` | | Any other [setting of Briefcase](https://briefcase.beeware.org/en/stable/reference/configuration/). |

### mobile.env

An app reads no `.env`: that file holds development values and often secrets. Its settings come
from `mobile.env`, which works as a desktop program's
[`desktop.env`](desktop.md#the-programs-settings): `mobile:env` writes it from the configuration
class, required settings must have a value before anything is built, and `${PATERA_DATA_DIR}` is the
app's data folder on the phone.

```sh
PATERA_MAIN_DB__DATABASE_URI=sqlite+aiosqlite:///${PATERA_DATA_DIR}/app.db
```

!!! danger "Anyone with a copy of the app can read what is in it"

    This goes for `mobile.env` and for the application's code: put no passwords, keys or tokens in
    them. The commands warn about settings that look like secrets. A `SECRET_KEY` that the
    configuration class declares needs no value: each installation makes a key of its own at its
    first start.

## What goes into the app

The app gets the application's package (the folder with its controllers, templates and static
files) without `.env` files, SQLite databases, logs and caches, and the packages that
`pyproject.toml` or `requirements.txt` lists, in the versions installed in the project's
environment. `patera-desktop`, servers such as Granian, and development tools are left out. An
application for both desktop and phones must not import what phones lack at the top of a module;
`mobile:check` names the file and line. Shared code can import `user_data_dir` and `settings_file`
from `patera.embedded` instead of `patera.desktop`.

Packages written in Python work as they are. Packages with compiled code need a build for phones:

1. PyPI's, when the installed version has them for all phones and simulators.
2. Otherwise the ones patera-mobile is tested with: `pydantic-core`, `bcrypt` and `greenlet` (which
   SQLAlchemy needs). They come from the [Flet](https://flet.dev) project; each file is
   named with its SHA-256 and verified after the download.
3. Otherwise the ones `wheels` in `mobile.toml` lists. When Flet has a build of a package, the error
   message contains the lines to add.

The app may therefore get another version of these packages than your environment has; the command
says so.

## How the app behaves

- **Only the app reaches the application.** The server listens on `127.0.0.1`, which other apps on
  the phone can reach too, so every request needs a cookie that only the app's web view gets.
  Requests without it are answered with 403.
- **Data:** `user_data_dir(APP_NAME)` is the app's private folder. Updates keep it, removing the app
  deletes it. The phone's backups can include it, with the database and the installation's
  `SECRET_KEY`.
- **Background:** phones end apps in the background at any time, without a warning, so shutdown
  methods may not run: save data when it changes. At the next start the app opens the page the user
  was on. iOS also closes the server's port while the app is hidden, and with it WebSockets; let the page connect
  again.
- **Links** to other sites, and `mailto:` and `tel:` addresses, open in the phone's own apps.
  Addresses of other kinds are ignored. Links with `target="_blank"` to the application's own
  pages open in the same view.
- **Back** on Android goes to the previous page, and leaves the app on the first one. iOS has the
  swipe from the left edge.
- `alert`, `confirm`, `prompt` and `<input type="file">` work. On iOS a file input also offers to
  take a photo or video. The phone then asks once for the camera, and for the microphone with a
  video, and shows a reason in English: "To take a photo or video when you choose a file." and "To
  record sound with a video when you choose a file." Write your own in `mobile.toml`, in your users'
  language. Under `[permissions]` they would add the permissions to the Android app too, which does
  not need them for this. Choosing an existing photo needs no permission.

    ```toml
    [briefcase.iOS]
    info.NSCameraUsageDescription = "To add a photo to your note."
    info.NSMicrophoneUsageDescription = "To record sound with a video for your note."
    ```

Make the pages for a small screen: a `<meta name="viewport" content="width=device-width">`,
`100dvh` rather than `100vh`, and targets large enough for a finger.

## Releasing

```sh
uv run patera cli mobile:package android         # an .aab file for Google Play
uv run patera cli mobile:package android apk     # an .apk file for other ways
uv run patera cli mobile:package android debug-apk   # signed for testing only
uv run patera cli mobile:package ios             # the Xcode project
```

The files go to `dist/mobile/`. **They are not signed**: signing uses your own keys and accounts,
which patera-mobile does not touch. Sign Android files with `jarsigner` (`.aab`) or `apksigner`
(`.apk`). For iOS the command checks that the app builds for real iPhones and names the project to open in
Xcode; choose your team there, then Product > Archive.

Everything under `build/mobile/` is made again from your files: change `mobile.toml` instead.

## Limits

- Python 3.13 only, Android 7 (API 24) and iOS 17 or newer.
- Tested on Android 15 and 17 emulators (17 with 16 KB memory pages), an iOS 27.3 simulator and one
  real phone, an iPhone 12 with iOS 27.2.1 (an app signed for development). Not tested on real
  Android phones, on other versions, or with an upload to a store.
- [Desktop UI](desktop-ui/index.md) pages are not supported.
- Tasks of the [task manager](taskmanager.md) run only while the app does; phones have no service
  for them.
- Android ignores downloads. Pages that use the camera, microphone or location themselves
  (`getUserMedia`, `geolocation`) are not supported. On Android a file input opens the file picker, not
  the camera.
- PostgreSQL and MySQL drivers and `cryptography` have no phone builds that patera-mobile is tested
  with; use SQLite in the app, and an HTTP API for shared data.
