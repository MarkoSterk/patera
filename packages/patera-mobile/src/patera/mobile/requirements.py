"""
What an app installs on the phone.

The project's own requirements, without what only a server or a desktop
needs, in the versions installed in the project's environment: the ones the
application was developed and tested with. Packages that are installed from
a local folder (a workspace, an editable install) are built into wheels.
Packages with compiled code need a phone build, see phone_builds.py.
"""

from __future__ import annotations

import importlib.metadata
import json
import platform
import re
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator, Optional
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import url2pathname

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import (
    InvalidWheelFilename,
    canonicalize_name,
    parse_wheel_filename,
)
from packaging.version import Version

from .phone_builds import (
    CHAQUOPY_CPP_LIBRARY,
    CPP_LIBRARY,
    PYTHON_VERSION,
    covers,
    download,
    fetch,
    is_for,
    phone_build,
    wheel_requirements,
)

#: Requirements of a project that its phone app leaves out.
NOT_ON_PHONES = frozenset(
    {
        "briefcase",
        "granian",
        "gunicorn",
        "httptools",
        "hypercorn",
        "patera-desktop",
        "patera-desktop-ui",
        "psutil",
        "pyinstaller",
        "pywebview",
        "uvloop",
        "watchfiles",
    }
)
#: Extras of a project's requirements that its phone app leaves out.
EXTRAS_NOT_ON_PHONES = {
    "patera": {"desktop", "desktop-ui", "dev", "prod", "testing"},
    "patera-mobile": {"briefcase"},
    "uvicorn": {"standard"},
}

FLET_INDEX = "https://pypi.flet.dev/"


@dataclass
class PhoneRequirements:
    """What Briefcase gets to install."""

    #: Requirements by name, and the wheels of local packages by path.
    requires: list[str]
    #: "name==version" lines.
    constraints: list[str]
    #: Wheels with compiled code, and what they need.
    wheels: list[Path]
    #: Local packages: name and folder.
    local: dict[str, Path]
    #: What the developer should know.
    notes: list[str] = field(default_factory=list)


# ---- the project's requirements ---------------------------------------------------


def project_requirements(root: Path) -> list[str]:
    """What pyproject.toml ([project] dependencies) or requirements.txt lists."""
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        with pyproject.open("rb") as file:
            project = tomllib.load(file).get("project", {})
        if "dependencies" in project:
            return list(project["dependencies"])
    if (root / "requirements.txt").is_file():
        return list(_requirements_file(root / "requirements.txt"))
    return []


def _requirements_file(path: Path) -> Iterator[str]:
    text = path.read_text(encoding="utf-8").replace("\\\n", " ")
    for line in text.splitlines():
        line = re.sub(r"(^|\s)#.*", "", line).strip()
        line = re.split(r"\s--hash", line)[0].strip()
        included = re.match(r"(?:-r|--requirement)[ =]?\s*(.+)", line)
        if included:
            yield from _requirements_file(path.parent / included[1])
        elif line and not line.startswith("-"):
            yield line


def direct_requirements(lines: Iterable[str]) -> list[Requirement]:
    """``lines`` without what phones do not need, and with patera-mobile."""
    found: list[Requirement] = []
    for line in lines:
        try:
            requirement = Requirement(line)
        except InvalidRequirement as error:
            raise ValueError(
                f"The requirement {line!r} cannot be used for the phone: {error}"
            ) from error
        name = canonicalize_name(requirement.name)
        if name in NOT_ON_PHONES:
            continue
        requirement.extras -= EXTRAS_NOT_ON_PHONES.get(name, set())
        found.append(requirement)
    names = {canonicalize_name(requirement.name) for requirement in found}
    for needed in ("patera", "patera-mobile"):
        if needed not in names:
            found.append(Requirement(needed))
    return found


# ---- what is installed in the project's environment -------------------------------


def _environments(system: str) -> list[dict[str, str]]:
    """The values of requirement markers on each kind of phone and simulator."""
    machines = ("aarch64", "x86_64") if system == "android" else ("arm64", "x86_64")
    version = platform.python_version()
    return [
        {
            "implementation_name": "cpython",
            "implementation_version": version,
            "os_name": "posix",
            "platform_machine": machine,
            "platform_python_implementation": "CPython",
            "platform_release": "",
            "platform_system": "Android" if system == "android" else "iOS",
            "platform_version": "",
            "python_full_version": version,
            "python_version": ".".join(version.split(".")[:2]),
            "sys_platform": system,
        }
        for machine in machines
    ]


@dataclass
class Installed:
    """A package of the project's environment that the app needs."""

    name: str
    distribution: importlib.metadata.Distribution
    #: Who requires it, and in which versions.
    required_by: list[tuple[str, SpecifierSet]] = field(default_factory=list)
    extras: set[str] = field(default_factory=set)

    @property
    def version(self) -> str:
        return self.distribution.version

    @property
    def folder(self) -> Optional[Path]:
        """The local folder it was installed from."""
        text = self.distribution.read_text("direct_url.json")
        if not text:
            return None
        data = json.loads(text)
        if "dir_info" not in data:
            return None
        return Path(url2pathname(unquote(urlsplit(data["url"]).path)))

    @property
    def compiled(self) -> bool:
        tags = re.findall(
            r"^Tag: (.+)$", self.distribution.read_text("WHEEL") or "", re.MULTILINE
        )
        return bool(tags) and not any(tag.strip().endswith("-none-any") for tag in tags)

    def allows(self, version: str) -> bool:
        """Whether everything but exact pins allows ``version``. Exact pins are
        a pair of packages that change together, like pydantic and pydantic-core."""
        return all(
            specifiers.contains(version, prereleases=True)
            for _, specifiers in self.required_by
            if not _is_pin(specifiers)
        )


def _is_pin(specifiers: SpecifierSet) -> bool:
    return any(
        item.operator in ("==", "===") and "*" not in item.version
        for item in specifiers
    )


def installed_packages(
    requirements: Iterable[Requirement], system: str
) -> dict[str, Installed]:
    """The packages ``requirements`` need on ``system``, with what they need in turn."""
    environments = _environments(system)
    found: dict[str, Installed] = {}
    waiting = [("the project", requirement, set[str]()) for requirement in requirements]
    while waiting:
        parent, requirement, parent_extras = waiting.pop()
        marker = requirement.marker
        if marker is not None and not any(
            marker.evaluate({**environment, "extra": extra})
            for environment in environments
            for extra in (parent_extras or {""}) | {""}
        ):
            continue
        name = canonicalize_name(requirement.name)
        package = found.get(name)
        new_extras = {canonicalize_name(extra) for extra in requirement.extras}
        if package is None:
            try:
                distribution = importlib.metadata.distribution(name)
            except importlib.metadata.PackageNotFoundError:
                raise RuntimeError(
                    f"{name} (required by {parent}) is not installed. Install the "
                    "project's requirements first: the app gets the versions that "
                    "are installed here."
                ) from None
            package = found[name] = Installed(name, distribution)
        elif new_extras <= package.extras:
            package.required_by.append((parent, requirement.specifier))
            continue
        package.required_by.append((parent, requirement.specifier))
        package.extras |= new_extras
        for line in package.distribution.requires or []:
            waiting.append((name, Requirement(line), set(package.extras)))
    return found


# ---- phone builds of compiled packages --------------------------------------------


def _usable(filenames: Iterable[str]) -> list[str]:
    """The wheels Python on the phone can load, whatever the system."""
    major, minor = PYTHON_VERSION
    usable = []
    for filename in filenames:
        try:
            tags = parse_wheel_filename(filename)[3]
        except InvalidWheelFilename:
            continue
        for tag in tags:
            same = tag.interpreter == f"cp{major}{minor}"
            older = re.fullmatch(rf"cp{major}(\d+)", tag.interpreter)
            if (
                (same and tag.abi == f"cp{major}{minor}")
                or (tag.abi == "abi3" and older and int(older[1]) <= minor)
                or (tag.abi == "none" and (same or tag.interpreter in ("py3", "py313")))
            ):
                usable.append(filename)
                break
    return usable


def _get(url: str) -> Optional[bytes]:
    """The content at ``url``, or None when there is no such page."""
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise RuntimeError(f"{url} answered {error.code}.") from error
    except OSError as error:
        raise RuntimeError(f"{url} could not be read: {error}") from error


def pypi_has_builds(name: str, version: str, system: str) -> bool:
    """Whether PyPI's wheels of this version run on every phone and simulator."""
    content = _get(f"https://pypi.org/pypi/{name}/{version}/json")
    if content is None:
        return False
    files = [item["filename"] for item in json.loads(content)["urls"]]
    return covers(_usable(name for name in files if name.endswith(".whl")), system)


def flet_builds(name: str, system: str) -> dict[str, list[str]]:
    """Versions of a package that Flet has builds of, with their addresses."""
    content = _get(f"{FLET_INDEX}{name}/")
    addresses: dict[str, dict[str, str]] = {}
    for link in re.findall(r'href="([^"]+\.whl#sha256=[0-9a-f]{64})"', _text(content)):
        address = urljoin(f"{FLET_INDEX}{name}/", link)
        filename = unquote(urlsplit(address).path).rsplit("/", 1)[-1]
        if is_for(filename, system) and _usable([filename]):
            version, build = parse_wheel_filename(filename)[1:3]
            platform_tag = filename.rsplit("-", 1)[-1]
            versions = addresses.setdefault(str(version), {})
            known = versions.get(platform_tag)
            if known is None or parse_wheel_filename(_name_of(known))[2] < build:
                versions[platform_tag] = address
    return {
        version: sorted(files.values())
        for version, files in addresses.items()
        if covers([_name_of(address) for address in files.values()], system)
    }


def _text(content: Optional[bytes]) -> str:
    return (content or b"").decode("utf-8", "replace")


def _name_of(address: str) -> str:
    return unquote(urlsplit(address).path).rsplit("/", 1)[-1]


def _no_build(package: Installed, system: str) -> str:
    """What to do about a package without a phone build."""
    name = package.name
    parents = ", ".join(sorted({parent for parent, _ in package.required_by}))
    start = (
        f"{name} {package.version} (required by {parents}) contains compiled code, "
        f"and there is no {system} build of it"
    )
    builds = flet_builds(name, system)
    allowed = sorted((v for v in builds if package.allows(v)), key=Version)
    if not allowed:
        others = ", ".join(sorted(builds, key=Version)[-3:])
        known = (
            f" There are builds of {others}, which {parents} does not allow."
            * bool(others)
        )
        return (
            f"{start}.{known} The application cannot use it on {system}: look for a "
            "package without compiled code, or make a build and list it under wheels "
            "in mobile.toml."
        )
    lines = "\n".join(f'    "{address}",' for address in builds[allowed[-1]])
    return (
        f"{start} on PyPI or tested with patera-mobile. The Flet project has builds "
        f"of {name} {allowed[-1]}. To use them, add to mobile.toml:\nwheels = [\n{lines}\n]"
    )


# ---- everything together ----------------------------------------------------------


def _own_wheels(
    entries: Iterable[str], root: Path, system: str
) -> dict[str, list[Path]]:
    """The wheels mobile.toml lists for ``system``, by package."""
    found: dict[str, list[Path]] = {}
    for entry in entries:
        filename = _name_of(entry) if "://" in entry else Path(entry).name
        try:
            name = parse_wheel_filename(filename)[0]
        except InvalidWheelFilename as error:
            raise ValueError(f"wheels in mobile.toml: {error}") from error
        if not is_for(filename, system):
            continue
        if "://" in entry:
            sha256 = re.fullmatch(r"sha256=([0-9a-f]{64})", urlsplit(entry).fragment)
            if not sha256:
                raise ValueError(
                    f"wheels in mobile.toml: {entry} needs #sha256= and the file's "
                    "SHA-256 at the end."
                )
            path = download(entry.split("#")[0], sha256[1])
        else:
            path = root / entry
            if not path.is_file():
                raise FileNotFoundError(f"wheels in mobile.toml: there is no {path}.")
        found.setdefault(name, []).append(path)
    return found


def phone_requirements(
    root: Path, system: str, more: Iterable[str] = (), own_wheels: Iterable[str] = ()
) -> PhoneRequirements:
    """
    What the app of the project in ``root`` installs on ``system``;
    ``more`` and ``own_wheels`` come from mobile.toml.
    """
    direct = direct_requirements([*project_requirements(root), *more])
    packages = installed_packages(direct, system)
    own = _own_wheels(own_wheels, root, system)
    local = {
        name: folder
        for name, package in packages.items()
        if (folder := package.folder) is not None
    }

    versions = {
        name: package.version.split("+")[0]
        for name, package in packages.items()
        if name not in local
    }
    wheels: list[Path] = []
    problems: list[str] = []
    notes: list[str] = []
    changed: set[str] = set()
    for name, package in sorted(packages.items()):
        build = phone_build(name)
        version = versions.get(name, "")
        if name in own:
            wheels += own[name]
            new = str(parse_wheel_filename(own[name][0].name)[1])
        elif name in local or not package.compiled:
            continue
        elif build is not None and version == build.version:
            wheels += fetch(build, system)
            continue
        elif pypi_has_builds(name, version, system):
            continue
        elif build is not None and package.allows(build.version):
            wheels += fetch(build, system)
            new = build.version
        else:
            problems.append(_no_build(package, system))
            continue
        if new != version:
            versions[name] = new
            changed.add(name)
            notes.append(
                f"The app gets {name} {new}, which has a phone build; "
                f"{version or 'a local copy'} is installed here."
            )
    if problems:
        raise RuntimeError("\n\n".join(problems))

    # What pins the old version of a changed package has to change with it.
    for name in changed:
        for parent, specifiers in packages[name].required_by:
            if not specifiers.contains(versions[name], prereleases=True):
                versions.pop(parent, None)

    requires: list[str] = []
    for requirement in direct:
        name = canonicalize_name(requirement.name)
        if name not in packages:
            continue  # its marker is for another system
        if name not in local:
            requirement.marker = None
            requires.append(str(requirement))
    for name in local:
        # Local packages are installed by path, which has no place for extras.
        requires += _of_extras(packages[name], system, local)
    if system == "android" and _needs_cpp_library(wheels):
        library = phone_build(CPP_LIBRARY)
        assert library is not None
        wheels += fetch(library, system)
        requires.append(CHAQUOPY_CPP_LIBRARY)
    return PhoneRequirements(
        requires=sorted(set(requires)),
        constraints=[
            f"{name}=={version}" for name, version in sorted(versions.items())
        ],
        wheels=wheels,
        local=local,
        notes=notes,
    )


def _of_extras(package: Installed, system: str, local: Iterable[str]) -> list[str]:
    """What the extras of a package add to its requirements."""
    found = []
    for line in package.distribution.requires or []:
        requirement = Requirement(line)
        marker = requirement.marker
        if marker is None or canonicalize_name(requirement.name) in local:
            continue
        environments = _environments(system)
        if any(marker.evaluate({**env, "extra": ""}) for env in environments):
            continue
        if any(
            marker.evaluate({**env, "extra": extra})
            for env in environments
            for extra in package.extras
        ):
            requirement.marker = None
            found.append(str(requirement))
    return found


def _needs_cpp_library(wheels: Iterable[Path]) -> bool:
    needed = False
    for wheel in wheels:
        for line in wheel_requirements(wheel):
            name = canonicalize_name(Requirement(line).name)
            if name == CPP_LIBRARY:
                needed = True
            elif name.startswith("flet-lib"):
                raise RuntimeError(
                    f"{wheel.name} needs {name}, a library that only apps made with "
                    "Flet can load on Android."
                )
    return needed


def build_local_wheels(local: dict[str, Path], output: Path) -> list[Path]:
    """Builds the packages installed from local folders into ``output``."""

    def build(item: tuple[str, Path]) -> Path:
        name, folder = item
        target = output / name
        target.mkdir(parents=True)
        result = subprocess.run(
            [
                *(sys.executable, "-m", "pip", "wheel", "--quiet", "--no-deps"),
                *("--disable-pip-version-check", "--wheel-dir", str(target)),
                str(folder),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        built = list(target.glob("*.whl"))
        if result.returncode != 0 or len(built) != 1:
            raise RuntimeError(f"{folder} could not be built:\n{result.stderr.strip()}")
        return built[0]

    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(build, sorted(local.items())))
