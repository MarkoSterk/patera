"""
Log files that several processes write and rotate.
"""

from __future__ import annotations

import gzip
import os
import subprocess
import sys
import textwrap
import time
from collections import Counter
from datetime import timedelta
from pathlib import Path

import pytest
from loguru import logger

from patera.logging import shared_file
from patera.logging.logger_config_base import add_sink

WORKER = textwrap.dedent(
    """
    import sys, time
    from pathlib import Path
    from loguru import logger
    from patera.logging import JsonLogFiles, LogFilesConfig, shared_file
    from patera.logging.logger_config_base import add_sink

    folder, name, count, kind, close = sys.argv[1:]
    shared_file.CLOSE_AFTER_WRITE = close == "close"
    logger.remove()
    if kind == "jsonl":
        config = LogFilesConfig(PATH="app.jsonl", ROTATION=20_000, FILE_COUNT=1000)
        JsonLogFiles(config, folder).attach()
    elif kind == "few":
        config = LogFilesConfig(PATH="app.jsonl", ROTATION=20_000, FILE_COUNT=3)
        JsonLogFiles(config, folder).attach()
    elif kind == "long":
        add_sink(folder + "/app.log", enqueue=True, format="{message}", rotation="1 GB")
    else:
        add_sink(folder + "/app.log", enqueue=True, format="{message}",
                 rotation=2_000, compression="gz")
    Path(folder, "ready-" + name).touch()
    while not Path(folder, "go").exists():
        time.sleep(0.002)
    for number in range(int(count)):
        padding = " " + "x" * 30_000 if kind == "long" and number % 5 == 0 else ""
        logger.info(f"{name}-{number}{padding}")
    logger.remove()
    """
)


def run_workers(folder: Path, kind: str, close: str, workers=4, count=400) -> None:
    """Runs processes that log at the same time; fails on any error output."""
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", WORKER, str(folder), f"w{n}", str(count), kind]
            + [close],
            stderr=subprocess.PIPE,
            text=True,
        )
        for n in range(workers)
    ]
    try:
        deadline = time.monotonic() + 60
        while len(list(folder.glob("ready-*"))) < workers:
            assert time.monotonic() < deadline, "the workers did not start"
            assert all(p.poll() is None for p in processes)
            time.sleep(0.01)
        (folder / "go").touch()
        for process in processes:
            _, errors = process.communicate(timeout=60)
            assert (process.returncode, errors) == (0, "")
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.communicate()


def expected(workers=4, count=400) -> Counter:
    return Counter(f"w{w}-{n}" for w in range(workers) for n in range(count))


# "close" is how Windows works; it is tested everywhere.
CLOSE = ["close"] if os.name == "nt" else ["keep", "close"]


@pytest.mark.parametrize("close", CLOSE)
def test_no_record_is_lost_when_workers_rotate(tmp_path, close):
    from patera.logging import JsonLogFiles, LogFilesConfig

    run_workers(tmp_path, "jsonl", close)
    files = JsonLogFiles(LogFilesConfig(PATH="app.jsonl"), tmp_path)
    messages = Counter(record["message"] for record in files.read())
    assert messages == expected()
    rotated = files.files()[1:]
    assert len(rotated) >= 5
    # Every file was filled before it was rotated, and not much further.
    # (Workers that write at the same moment can add a record each.)
    assert all(19_000 < path.stat().st_size < 22_000 for path in rotated)


@pytest.mark.parametrize("close", CLOSE)
def test_no_record_is_lost_when_rotated_files_are_compressed(tmp_path, close):
    run_workers(tmp_path, "gz", close)
    lines = (tmp_path / "app.log").read_text().splitlines()
    archives = list(tmp_path.glob("app.*.log.gz"))
    assert len(archives) >= 5
    for archive in archives:
        lines += gzip.decompress(archive.read_bytes()).decode().splitlines()
    assert Counter(lines) == expected()


def test_long_records_are_not_mixed(tmp_path):
    run_workers(tmp_path, "long", CLOSE[0], count=100)
    lines = (tmp_path / "app.log").read_text().splitlines()
    assert Counter(line.split()[0] for line in lines) == expected(count=100)
    assert {line.partition(" ")[2] for line in lines} == {"", "x" * 30_000}


@pytest.mark.parametrize("close", CLOSE)
def test_mode_w_empties_the_file_only_at_the_start(tmp_path, monkeypatch, close):
    monkeypatch.setattr(shared_file, "CLOSE_AFTER_WRITE", close == "close")
    path = tmp_path / "app.log"
    path.write_text("old\n")
    sink = add_sink(path.as_posix(), format="{message}", rotation="1 MB", mode="w")
    logger.info("one")
    logger.info("two")
    logger.remove(sink)
    assert path.read_text().split() == ["one", "two"]


def test_workers_together_keep_the_configured_number_of_files(tmp_path):
    run_workers(tmp_path, "few", CLOSE[0])
    assert len(list(tmp_path.glob("app*.jsonl"))) == 3
    assert (tmp_path / ".app.jsonl.lock").exists()


@pytest.fixture
def two_sinks(tmp_path):
    """Two sinks on one file stand for two workers."""
    path = tmp_path / "app.log"
    sinks: list[int] = []

    def add(**options):
        for name in ("a", "b"):
            sinks.append(
                add_sink(
                    path.as_posix(),
                    format="{message}",
                    filter=lambda record, name=name: record["extra"].get("to") == name,
                    **options,
                )
            )
        return path, logger.bind(to="a"), logger.bind(to="b")

    yield add
    for sink in sinks:
        logger.remove(sink)


@pytest.fixture(params=CLOSE)
def close_mode(request, monkeypatch):
    """
    "close" also refuses, like Windows, to rename a file this process has open.
    """
    close = request.param == "close"
    monkeypatch.setattr(shared_file, "CLOSE_AFTER_WRITE", close)
    if close and os.name != "nt":
        rename = os.rename

        def windows_rename(source, target):
            wanted = os.stat(source)
            for fd in map(int, os.listdir("/dev/fd")):
                try:
                    is_open = os.path.samestat(os.fstat(fd), wanted)
                except OSError:  # listdir's own descriptor, closed by now
                    continue
                if is_open:
                    raise PermissionError(f"{source} is open")
            rename(source, target)

        monkeypatch.setattr(os, "rename", windows_rename)


@pytest.mark.parametrize("delay", [False, True])
def test_a_worker_that_has_not_logged_yet_does_not_block_rotation(
    two_sinks, close_mode, capsys, delay
):
    path, first, second = two_sinks(rotation=10, delay=delay)
    assert path.exists() is not delay
    first.info("line 1")
    first.info("line 2")
    assert path.read_text().split("\n") == ["line 2", ""]
    second.info("line 3")
    assert path.read_text().split("\n") == ["line 3", ""]
    assert len(list(path.parent.glob("app.*.log"))) == 2
    assert capsys.readouterr().err == ""


def test_a_file_is_rotated_once_when_its_time_has_come(two_sinks):
    path, first, second = two_sinks(rotation=timedelta(seconds=1))
    first.info("1")
    second.info("2")
    time.sleep(1.1)
    first.info("3")
    second.info("4")
    assert path.read_text().split() == ["3", "4"]
    rotated = [p for p in path.parent.glob("app.*.log") if p != path]
    assert [p.read_text().split() for p in rotated] == [["1", "2"]]


def test_a_failed_rotation_loses_nothing_and_is_tried_again(
    two_sinks, close_mode, monkeypatch, capsys
):
    path, first, _ = two_sinks(rotation=10)
    rename = os.rename

    def in_use(*args):
        raise PermissionError("in use")

    monkeypatch.setattr(os, "rename", in_use)
    for number in range(6):
        first.info(f"line {number}")
    assert path.read_text().splitlines() == [f"line {n}" for n in range(6)]
    assert capsys.readouterr().err.count("could not rotate the log file") == 1

    monkeypatch.setattr(os, "rename", rename)
    first.info("next")
    assert path.read_text().splitlines() == ["next"]


@pytest.mark.parametrize("platform", ["win32", "linux", "ios"])
def test_the_lock_does_not_follow_a_changed_platform_name(
    tmp_path, monkeypatch, platform
):
    """Tests imitate other systems by changing sys.platform."""
    monkeypatch.setattr(sys, "platform", platform)
    lock = shared_file.ProcessLock(str(tmp_path / "lock"))
    for shared in (True, False):
        with lock.hold(shared=shared):
            pass
    lock.close()


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs fork")
def test_a_forked_process_does_not_share_the_lock_of_its_parent(tmp_path):
    lock = shared_file.ProcessLock(str(tmp_path / "lock"))
    script = textwrap.dedent(
        """
        import os, sys, time
        from patera.logging.shared_file import ProcessLock

        lock = ProcessLock(sys.argv[1])
        with lock.hold():
            pid = os.fork()
            if pid == 0:
                start = time.monotonic()
                with lock.hold():
                    os._exit(0 if time.monotonic() - start > 0.2 else 1)
            time.sleep(0.4)
        sys.exit(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]))
        """
    )
    subprocess.run([sys.executable, "-c", script, lock.path], check=True, timeout=30)
