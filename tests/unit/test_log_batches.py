"""
Records that the background thread of a sink formats and writes in batches.
"""

from __future__ import annotations

import io
import json
import re
import sys
import threading
from datetime import timedelta

import pytest
from loguru import logger

from patera.logging import JsonLogFiles, LogFilesConfig
from patera.logging.log_files import serialize_record
from patera.logging.logger_config_base import DefaultLoggerConfig, add_sink
from patera.logging.thread_queue import Batch

FORMAT = str(DefaultLoggerConfig().FORMAT)


@pytest.fixture
def held_back():
    """
    Holds the background threads in their first write until it is released, so
    all later records of a test wait together.
    """
    release = threading.Event()
    yield release
    release.set()


class Output(io.StringIO):
    """A console that remembers what it was given in one piece."""

    def __init__(self, release: threading.Event) -> None:
        super().__init__()
        self.pieces: list[str] = []
        self.threads: set[int] = set()
        self._release = release

    def write(self, text: str) -> int:
        self._release.wait(10)
        self.pieces.append(str(text))
        self.threads.add(threading.get_ident())
        return len(text)


@pytest.fixture
def console(held_back):
    return Output(held_back)


def add_console(output: Output, **options) -> int:
    # Only for the call: pytest replaces sys.stderr itself.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sys, "stderr", output)
        return add_sink(sys.stderr, enqueue=True, **options)


def _name(record) -> bool:
    record["extra"].setdefault("logger_name", "Test")
    return True


def test_waiting_records_are_written_to_the_console_together(console, held_back):
    sink = add_console(console, format="{message}")
    for number in range(200):
        logger.info(f"record {number}")
    held_back.set()
    logger.remove(sink)
    assert "".join(console.pieces) == "".join(f"record {n}\n" for n in range(200))
    assert len(console.pieces) < 100
    assert all(len(piece) <= 4096 for piece in console.pieces)
    assert threading.get_ident() not in console.threads


def test_complete_waits_for_a_batch(console, held_back):
    sink = add_console(console, format="{message}")
    for number in range(20):
        logger.info(f"{number}")
    held_back.set()
    logger.complete()
    assert "".join(console.pieces).split() == [str(n) for n in range(20)]
    logger.remove(sink)


def test_only_ascii_records_are_batched(console, held_back):
    sink = add_console(console, format="{message}")
    for text in ("first", "a", "b", "č", "c", "d"):
        logger.info(text)
    held_back.set()
    logger.remove(sink)
    # The background thread may have taken "first" before the rest arrived.
    assert "".join(console.pieces).split() == ["first", "a", "b", "č", "c", "d"]
    assert "č\n" in console.pieces


@pytest.mark.parametrize("colorize", [True, False])
def test_the_text_is_the_same_as_without_the_queue(colorize):
    """Everything the background thread formats, and all it must not."""
    texts: dict[bool, list[str]] = {True: [], False: []}
    template = FORMAT.replace("HH:mm:ss", "YYYY") + " {name}:{function}:{line} {extra}"
    sinks = [
        add_sink(
            lambda m, enqueue=enqueue: texts[enqueue].append(str(m)),
            enqueue=enqueue,
            format=template,
            colorize=colorize,
            filter=_name,
        )
        for enqueue in (False, True)
    ]
    logger.info("plain {braces} <red>tag</red>")
    logger.warning("arguments {} {name}", 1, name="two")
    logger.bind(number=1, text="č", nothing=None).error("bound")
    logger.bind(items=[1, 2]).info("a list")
    logger.opt(colors=True).info("<red>red</red>")
    logger.opt(raw=True).info("raw\n")
    try:
        raise ValueError("boom")
    except ValueError:
        logger.exception("failed")
    for sink in sinks:
        logger.remove(sink)
    assert len(texts[True]) == 7
    assert texts[True] == texts[False]


def test_a_record_shows_values_as_they_were_when_it_was_logged(console, held_back):
    sink = add_console(console, format="{message} {extra[value]}")
    items = [1]
    logger.bind(value="first").info("start")
    logger.bind(value=items).info("list")
    items.append(2)
    held_back.set()
    logger.remove(sink)
    assert "".join(console.pieces) == "start first\nlist [1]\n"


def test_a_later_sink_does_not_change_the_record_of_an_earlier_one(console, held_back):
    first = add_console(console, format="{message} {extra}")

    def add_name(record) -> bool:
        record["extra"]["added"] = "later"
        return True

    second = add_sink(lambda _: None, filter=add_name)
    logger.info("one")
    logger.info("two")
    held_back.set()
    logger.remove(second)
    logger.remove(first)
    assert "".join(console.pieces) == "one {}\ntwo {}\n"


def test_a_format_that_fails_is_reported_and_logging_goes_on(capsys):
    written: list[str] = []
    sink = add_sink(
        lambda m: written.append(str(m)), enqueue=True, format="{extra[id]} {message}"
    )
    logger.info("no id")
    logger.bind(id=7).info("with id")
    logger.remove(sink)
    assert written == ["7 with id\n"]
    errors = capsys.readouterr().err
    assert "KeyError: 'id'" in errors and "no id" in errors


def test_a_format_that_fails_raises_with_catch_off():
    sink = add_sink(
        lambda _: None, enqueue=True, format="{extra[missing]}", catch=False
    )
    try:
        with pytest.raises((KeyError, ValueError)):  # Loguru 0.7, 0.8
            logger.info("no id")
    finally:
        logger.remove(sink)


def test_sinks_of_the_application_get_one_record_at_a_time(held_back):
    written: list[str] = []

    def write(message) -> None:
        held_back.wait(10)
        assert not isinstance(message, Batch)
        assert message.record["message"] == message.strip()
        written.append(message.record["message"])

    sink = add_sink(write, enqueue=True, format="{message}")
    for number in range(50):
        logger.info(f"{number}")
    held_back.set()
    logger.remove(sink)
    assert written == [str(n) for n in range(50)]


@pytest.fixture
def slow_file(monkeypatch):
    """Lets records pile up for a file sink; returns the sizes of the batches."""
    from patera.logging.shared_file import SharedFileSink

    sizes: list[int] = []
    release = threading.Event()
    write = SharedFileSink.write

    def wait_and_write(self, message):
        release.wait(10)
        sizes.append(len(message.messages) if isinstance(message, Batch) else 1)
        write(self, message)

    monkeypatch.setattr(SharedFileSink, "write", wait_and_write)
    yield release, sizes
    release.set()


@pytest.mark.parametrize("close", [False, True])
def test_a_batch_is_rotated_between_the_same_records(
    tmp_path, slow_file, monkeypatch, close
):
    from patera.logging import shared_file

    monkeypatch.setattr(shared_file, "CLOSE_AFTER_WRITE", close)
    release, sizes = slow_file
    path = tmp_path / "app.log"
    sink = add_sink(path.as_posix(), enqueue=True, format="{message}", rotation=100)
    for number in range(95):  # ten characters and a line break each
        logger.info(f"record {number:03}")
    release.set()
    logger.remove(sink)
    assert max(sizes) > 50
    files = sorted(tmp_path.glob("app.*.log")) + [path]
    counts = [len(file.read_text().splitlines()) for file in files]
    if sys.platform == "win32":  # line breaks have two characters
        assert max(counts) <= 9
    else:
        assert counts == [9] * 10 + [5]
    lines = [line for file in files for line in file.read_text().splitlines()]
    assert sorted(lines) == [f"record {n:03}" for n in range(95)]


def test_a_batch_is_rotated_by_the_time_of_its_records(tmp_path, slow_file):
    release, sizes = slow_file
    path = tmp_path / "app.log"

    # Every record is an hour later than the one before it.
    hours = iter(range(100))

    def later(record) -> bool:
        record["time"] += timedelta(hours=next(hours))
        return True

    sink = add_sink(
        path.as_posix(),
        enqueue=True,
        format="{message}",
        filter=later,
        rotation=timedelta(hours=2, minutes=30),
    )
    for number in range(8):
        logger.info(f"{number}")
    release.set()
    logger.remove(sink)
    assert max(sizes) > 1
    assert len(list(tmp_path.glob("app.*.log"))) >= 1
    first = min(tmp_path.glob("app.*.log"))
    assert first.read_text().split() == ["0", "1", "2"]


def test_a_rotation_function_gets_one_record_at_a_time(tmp_path, slow_file):
    release, sizes = slow_file
    path = tmp_path / "app.log"

    def rotate(message, file) -> bool:
        return message.record["message"] == "rotate"

    sink = add_sink(path.as_posix(), enqueue=True, format="{message}", rotation=rotate)
    for text in ("one", "two", "rotate", "three"):
        logger.info(text)
    release.set()
    logger.remove(sink)
    assert set(sizes) == {1}
    assert path.read_text().split() == ["rotate", "three"]


def test_waiting_records_reach_the_json_file(tmp_path, slow_file):
    release, sizes = slow_file
    files = JsonLogFiles(LogFilesConfig(PATH="app.jsonl", ENQUEUE=True), tmp_path)
    files.attach()
    for number in range(100):
        logger.bind(number=number).info(f'"record" {number}')
    logger.info("č \ud800")  # cannot be encoded
    logger.info("last")
    release.set()
    files.detach()
    records = files.read()
    assert max(sizes) > 5
    assert [r["message"] for r in records[:-1]] == [f'"record" {n}' for n in range(100)]
    assert [r["extra"]["number"] for r in records[:-1]] == list(range(100))
    assert records[-1]["message"] == "last"


def test_a_serialized_record_is_what_the_json_encoder_writes():
    records: list = []
    sink = logger.add(lambda m: records.append(m.record))
    odd = 'quote " backslash \\ line\nbreak \x00 \x7f č 😀 {braces}'
    logger.info(odd)
    logger.bind(logger_name="Näme", odd=odd, number=1.5, thing={1, 2}).warning("x")
    logger.bind(logger_name=5).info("a number as a name")
    try:
        raise ValueError(odd)
    except ValueError:
        logger.exception("failed")
    logger.remove(sink)
    records[0]["name"] = None  # code without a module

    for record in records:
        line = serialize_record(record, "Default")
        data = json.loads(line)
        # Same spacing, order and escapes as the encoder.
        assert json.dumps(data, ensure_ascii=False) == line
        assert data["message"] == record["message"]
        assert data["time"] == record["time"].isoformat()
        assert data["line"] == record["line"]
    first, bound, number, failed = [
        json.loads(serialize_record(r, "D")) for r in records
    ]
    assert first["name"] is None and first["logger_name"] == "D"
    assert bound["logger_name"] == "Näme" and bound["extra"]["odd"] == odd
    assert number["logger_name"] == 5 and "extra" not in number
    assert re.search("ValueError: quote", failed["exception"])
