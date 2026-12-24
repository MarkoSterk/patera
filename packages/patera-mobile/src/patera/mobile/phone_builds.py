"""
Phone builds of packages with compiled code.

PyPI has few wheels for Android and iOS yet. For the packages below, which
Patera applications commonly need, the wheels are the ones the Flet project
(https://flet.dev) builds and publishes. patera-mobile names each file with
its SHA-256 and passes the downloaded, verified files to the build; Flet's
package index is never a source of the build itself, so nothing else can
come from there.
"""

from __future__ import annotations

import hashlib
import os
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import unquote, urlsplit

FLET_FILES = "https://pypi.flet.dev/-/"

#: The Python version the builds are for.
PYTHON_VERSION = (3, 13)

#: What the file names of the wheels for each phone system end with. An iOS
#: app is built for phones and for the simulators of both kinds of Macs.
PLATFORM_TAGS = {
    "android": ("arm64_v8a", "x86_64"),
    "ios": ("arm64_iphoneos", "arm64_iphonesimulator", "x86_64_iphonesimulator"),
}


@dataclass(frozen=True)
class PhoneBuild:
    """The wheels of one version of a package: (path, SHA-256)."""

    name: str
    version: str
    files: tuple[tuple[str, str], ...]


#: Tested with patera-mobile on an Android emulator and an iOS simulator.
PHONE_BUILDS = (
    PhoneBuild(
        "pydantic-core",
        "2.50.4",
        (
            (
                "ver_ToFTS/pydantic_core-2.50.4-1-cp313-cp313-android_24_arm64_v8a.whl",
                "62090f1c725c391ed05fe85e2edc191a13592a323b9a384c08ee714f998f25df",
            ),
            (
                "ver_1otiA2/pydantic_core-2.50.4-1-cp313-cp313-android_24_x86_64.whl",
                "79ecbd15c1f0c02bee43f13bde2455786058937577db7805f54ad2648a94b097",
            ),
            (
                "ver_1xBEkw/pydantic_core-2.50.4-1-cp313-cp313-ios_13_0_arm64_iphoneos.whl",
                "5f3c92675bb78527714af6ed9448a87c8d5f0717e9f666fd1234eac10952af2c",
            ),
            (
                "ver_27iJTJ/pydantic_core-2.50.4-1-cp313-cp313-ios_13_0_arm64_iphonesimulator.whl",
                "16ca8a45d93a711ac77f3cddecab1cf4222417eda08baa5009bc02777aa87617",
            ),
            (
                "ver_joHVQ/pydantic_core-2.50.4-1-cp313-cp313-ios_13_0_x86_64_iphonesimulator.whl",
                "0d01024538166c03e8a33fe772590f73aef4e994d305b9ae0e6b6b476af9ae4f",
            ),
        ),
    ),
    PhoneBuild(
        "bcrypt",
        "5.0.0",
        (
            (
                "ver_rwN5B/bcrypt-5.0.0-1-cp313-cp313-android_24_arm64_v8a.whl",
                "a19648c7852fd3329fb6385f6a73c87e54d124f4fb5299c1ef6e329259632071",
            ),
            (
                "ver_11dSEG/bcrypt-5.0.0-1-cp313-cp313-android_24_x86_64.whl",
                "2f5f6988db4eae4ec9eeb0a591fed3051aa0713287881ecd9633f764350aeeec",
            ),
            (
                "ver_tc0SB/bcrypt-5.0.0-1-cp313-cp313-ios_13_0_arm64_iphoneos.whl",
                "258b8a9bd96125c5f417c4a7e82b4602737c5cfd32c52e5bb2d1f88fdfc1bc64",
            ),
            (
                "ver_10CBwg/bcrypt-5.0.0-1-cp313-cp313-ios_13_0_arm64_iphonesimulator.whl",
                "c628460da3760acd83a3ac53bf7833fc799d3caf07ada63883330a2c0e6edfeb",
            ),
            (
                "ver_1vM8jZ/bcrypt-5.0.0-1-cp313-cp313-ios_13_0_x86_64_iphonesimulator.whl",
                "41e047ea45bade8e83701f73b0a80a7db9db5e1b2efef05af3b3a400ad66680b",
            ),
        ),
    ),
    PhoneBuild(
        "greenlet",
        "3.5.6",
        (
            (
                "ver_bqadP/greenlet-3.5.6-1-cp313-cp313-android_24_arm64_v8a.whl",
                "27d684f963076b168abc009d05ac8cb23d3b650e05848b733db904a105423434",
            ),
            (
                "ver_1j5Xyf/greenlet-3.5.6-1-cp313-cp313-android_24_x86_64.whl",
                "c308bf20fab3420bbc87a06cf1eba5c298435046e26902e076e4b00434c55486",
            ),
            (
                "ver_1xRoti/greenlet-3.5.6-1-cp313-cp313-ios_13_0_arm64_iphoneos.whl",
                "7875f2ad835a3e482543c2bb7baa301de35d49bbc11ddfdb09fb8f6dad217fe3",
            ),
            (
                "ver_27r4MH/greenlet-3.5.6-1-cp313-cp313-ios_13_0_arm64_iphonesimulator.whl",
                "09b2eb06196078cb3ec379b0c0efc54c35e5066a4aaff5b1660709f25c6fdfff",
            ),
            (
                "ver_haN0B/greenlet-3.5.6-1-cp313-cp313-ios_13_0_x86_64_iphonesimulator.whl",
                "d4cdf98a4421e57a926321de199ac7f64c971a79fa3244815eb47ff0011cfd61",
            ),
        ),
    ),
    PhoneBuild(
        "flet-libcpp-shared",
        "27.3.13750724",
        (
            (
                "ver_1L5bdR/flet_libcpp_shared-27.3.13750724-11-py3-none-android_24_arm64_v8a.whl",
                "2ade437af638dfdb6a6a7ecea4dca4da391f27e09fcf753e34173f775287d3ea",
            ),
            (
                "ver_17L0Rn/flet_libcpp_shared-27.3.13750724-11-py3-none-android_24_x86_64.whl",
                "a551f0c6717717becbb5e0569c151c85b208c7e31befb8c3da48acaf40c54923",
            ),
        ),
    ),
)

#: Flet's Android wheels of C++ packages require this one. It has the C++
#: library where Flet's own runtime looks for it; the runtime of Briefcase's
#: apps (Chaquopy) finds it in Chaquopy's package only, so both are installed.
CPP_LIBRARY = "flet-libcpp-shared"
CHAQUOPY_CPP_LIBRARY = "chaquopy-libcxx==180000"


def phone_build(name: str) -> Optional[PhoneBuild]:
    return next((build for build in PHONE_BUILDS if build.name == name), None)


#: The oldest systems the apps run on; a wheel for a newer one is no use.
OLDEST_SYSTEM = {"android": 24, "ios": 17}


def _fits(tag: str, system: str, ending: str) -> bool:
    """Whether a wheel's platform tag, such as android_24_x86_64, is for one
    kind of phone or simulator."""
    parts = tag.split("_")
    return tag == "any" or (
        parts[0] == system
        and tag.endswith(f"_{ending}")
        and parts[1].isdigit()
        and int(parts[1]) <= OLDEST_SYSTEM[system]
    )


def _platforms(filename: str) -> list[str]:
    return filename.removesuffix(".whl").rsplit("-", 1)[-1].split(".")


def is_for(filename: str, system: str) -> bool:
    """Whether some phones or simulators with ``system`` can use the wheel."""
    return any(
        _fits(tag, system, ending)
        for tag in _platforms(filename)
        for ending in PLATFORM_TAGS[system]
    )


def covers(filenames: Iterable[str], system: str) -> bool:
    """Whether the wheels are enough for every kind of phone and simulator."""
    tags = [tag for filename in filenames for tag in _platforms(filename)]
    return all(
        any(_fits(tag, system, ending) for tag in tags)
        for ending in PLATFORM_TAGS[system]
    )


def cache_folder() -> Path:
    """Where downloaded wheels are kept, for all projects of this user."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "patera-mobile" / "wheels"


def download(url: str, sha256: str, folder: Optional[Path] = None) -> Path:
    """
    The file at ``url`` from the cache, or downloaded into it. A file whose
    content does not have the SHA-256 ``sha256`` is never kept or used.
    """
    name = Path(unquote(urlsplit(url).path)).name
    # A folder of its own for each content: file names alone are not unique.
    target = (folder or cache_folder()) / sha256[:16] / name
    if target.is_file() and _sha256(target.read_bytes()) == sha256:
        return target
    if urlsplit(url).scheme != "https":
        raise ValueError(f"Phone builds are only downloaded over https, not from {url}")
    print(f"Downloading {name}", flush=True)
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            content = response.read()
    except OSError as error:
        raise RuntimeError(f"{name} could not be downloaded: {error}") from error
    if _sha256(content) != sha256:
        raise RuntimeError(
            f"{url} is not the file patera-mobile expects: its SHA-256 is "
            f"{_sha256(content)} instead of {sha256}. It was not used."
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f"{name}.{os.getpid()}.part")
    partial.write_bytes(content)
    partial.replace(target)
    return target


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def fetch(build: PhoneBuild, system: str) -> list[Path]:
    """The wheels of ``build`` for ``system``, downloaded and verified."""
    return [
        download(FLET_FILES + path, sha256)
        for path, sha256 in build.files
        if is_for(path, system)
    ]


def wheel_requirements(wheel: Path) -> list[str]:
    """The Requires-Dist lines of a wheel."""
    with zipfile.ZipFile(wheel) as archive:
        name = next(
            name for name in archive.namelist() if name.endswith(".dist-info/METADATA")
        )
        metadata = archive.read(name).decode("utf-8")
    return [
        line.split(":", 1)[1].strip()
        for line in metadata.split("\n\n", 1)[0].splitlines()
        if line.startswith("Requires-Dist:")
    ]
