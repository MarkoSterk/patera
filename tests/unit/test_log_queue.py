"""
The in-process queue of the log sinks, also in forked processes.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
import time

import pytest
from loguru import logger

from patera.logging import thread_queue
from patera.logging.logger_config_base import add_sink


def test_records_are_written_in_order_by_another_thread():
    written: list[tuple[str, int]] = []
    sink = add_sink(
        lambda m: written.append((m.record["message"], threading.get_ident())),
        enqueue=True,
        format="{message}",
    )
    for number in range(100):
        logger.info(f"{number}")
    logger.complete()
    logger.remove(sink)
    assert [message for message, _ in written] == [str(n) for n in range(100)]
    assert threading.get_ident() not in {thread for _, thread in written}


def test_removing_the_sink_writes_what_is_still_queued():
    written: list[str] = []

    def slow(message) -> None:
        time.sleep(0.005)
        written.append(message.record["message"])

    sink = add_sink(slow, enqueue=True, format="{message}")
    for number in range(10):
        logger.info(f"{number}")
    logger.remove(sink)
    assert written == [str(n) for n in range(10)]


def test_logging_waits_for_a_sink_that_falls_behind(monkeypatch):
    monkeypatch.setattr(thread_queue, "MAX_WAITING_RECORDS", 3)
    release = threading.Event()
    written: list[str] = []

    def stuck(message) -> None:
        release.wait(10)
        written.append(message.record["message"])

    sink = add_sink(stuck, enqueue=True, format="{message}")
    writer = threading.Thread(target=lambda: [logger.info(f"{n}") for n in range(20)])
    writer.start()
    writer.join(0.2)
    assert writer.is_alive()
    release.set()
    writer.join(10)
    logger.remove(sink)
    assert written == [str(n) for n in range(20)]


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs fork")
def test_forked_processes_log_without_losing_or_repeating_records(tmp_path):
    # Like gunicorn --preload: the sinks exist before the workers are forked.
    # In a process of its own, since pytest has threads.
    script = textwrap.dedent(
        """
        import os, sys, time
        from loguru import logger
        from patera.logging.logger_config_base import add_sink

        logger.remove()
        add_sink(sys.argv[1], enqueue=True, format="{message}")
        slow = add_sink(lambda m: time.sleep(0.001), enqueue=True)
        for number in range(50):  # still queued when the workers start
            logger.info(f"parent {number}")
        children = []
        for child in range(3):
            pid = os.fork()
            if pid == 0:
                for number in range(200):
                    logger.info(f"child{child} {number}")
                logger.complete()
                os._exit(0)  # no exit handlers: nothing may be pending
            children.append(pid)
        for number in range(50, 100):
            logger.info(f"parent {number}")
        assert [os.waitpid(pid, 0)[1] for pid in children] == [0, 0, 0]
        """
    )
    path = tmp_path / "out.log"
    subprocess.run(
        [sys.executable, "-W", "ignore", "-c", script, str(path)],
        check=True,
        timeout=60,
    )
    lines = path.read_text().splitlines()
    expected = [f"parent {n}" for n in range(100)]
    expected += [f"child{c} {n}" for c in range(3) for n in range(200)]
    assert sorted(lines) == sorted(expected)
