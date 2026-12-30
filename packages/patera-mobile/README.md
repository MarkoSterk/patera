# patera-mobile

Android and iOS apps from [Patera](https://github.com/MarkoSterk/Patera) applications, built with
[Briefcase](https://briefcase.beeware.org). The application runs on the phone, and a web view shows
its pages: no server is needed, and the app works offline.

> **Experimental.** This package is not yet ready for production use; its API may change in any release.

## Installation

```sh
uv add patera-mobile
uv add --dev "patera-mobile[briefcase]" pillow   # to build the apps
```

Building needs Python 3.13 and `patera>=0.130`; for Android the Android SDK (Briefcase downloads it and asks you to
accept its licences), for iOS a Mac with Xcode.

## Usage

```python
from patera.mobile import Mobile, MobileConfig


class Config(BaseConfig):
    ...
    MOBILE: MobileConfig


@app(__name__, configs=Config)
class App(Patera):
    app_extensions = [Mobile]
```

| Command | |
|---|---|
| `patera cli mobile:check [system]` | Lists what this computer and the project still need. |
| `patera cli mobile:config` | Writes `mobile.toml`, which describes the app. |
| `patera cli mobile:env` | Writes `mobile.env`, the app's settings. |
| `patera cli mobile:run <system> [device]` | Builds the app and runs it on a phone, an emulator or a simulator. |
| `patera cli mobile:package <system> [kind]` | Builds the app for release, unsigned. |

`<system>` is `android` or `ios`.

An app does not read `.env`. Change its settings in `mobile.env`, for example
`PATERA_MOBILE__BACKGROUND_COLOR="#17191C"`.

Anyone with a copy of an app can read its files: put no passwords, keys or tokens in `mobile.env`
or in the application's code. Other apps on the phone cannot use the application: it only answers
the app's own web view.

Some packages with compiled code, such as `pydantic-core`, are installed from builds of the
[Flet](https://flet.dev) project. patera-mobile names each file with its SHA-256 and verifies it
after the download.

See the [documentation](https://github.com/MarkoSterk/Patera/blob/main/docs/extensions/mobile.md)
for the settings, how apps behave on a phone, releasing, and the limits.
