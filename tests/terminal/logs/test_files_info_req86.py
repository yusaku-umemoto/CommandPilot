"""端末ログの2つのファイルの場所・大きさ・状態をまとめて返す口（REQ-86。人の番の間に足された分だけを後で読む目印。terminal/logs/logger.py）。

偽のリンクのセッションに、本物の書き手をつなぐ（127.0.0.1 にもつながない）。値はすべて架空。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.safety.gate.link import GateLink
from commandpilot.terminal.logs import open_terminal_log
from commandpilot.terminal.logs.logger import LogFilesInfo
from tests.terminal.fakes import make_session, wait_until
from tests.terminal.logs.helpers import BIG, INFO

FAST = {"tick_seconds": 0.005, "retry_seconds": 0.05, "free_space": lambda _d: BIG}


@pytest.fixture
def rig(tmp_path: Path):
    made: list = []

    def build(chunks=(b"hello\r\n",), **options):
        session, link, _events = make_session(chunks, start=False)
        logger = open_terminal_log(session, INFO, tmp_path / "logs", **{**FAST, **options})
        session.start()
        made.append((session, logger))
        return session, link, logger

    yield build
    for session, logger in made:
        session.close()
        logger.close()


def test_files_info_returns_the_paths_sizes_and_state_after_the_writer_catches_up(rig):
    session, link, logger = rig()
    first = logger.files_info()
    assert isinstance(first, LogFilesInfo)
    assert first.raw_path == logger.raw_path and first.events_path == logger.events_path
    assert first.state == "recording" and first.raw_size == first.raw_path.stat().st_size and first.events_size == first.events_path.stat().st_size
    session.send_keys("ls\r")
    assert wait_until(lambda: link.sent_bytes.endswith(b"ls\r"))
    link.feed(b"ls\r\nfile1\r\n")
    assert wait_until(lambda: logger.received_chars >= len("hello\r\nls\r\nfile1\r\n"))
    second = logger.files_info()  # 列に入れた分を書き手が書き終えるのを待ってから測る
    assert second.raw_size > first.raw_size and second.events_size > first.events_size
    assert second.received_chars == logger.received_chars
    assert second.raw_size == second.raw_path.stat().st_size


def test_the_state_follows_pause_and_resume(rig):
    _session, _link, logger = rig()
    assert logger.pause() and logger.files_info().state == "paused"
    assert logger.resume() and logger.files_info().state == "recording"


def test_the_gate_link_returns_the_info_and_none_without_a_log():
    class Logged:
        def files_info(self):
            return "info"

    link = GateLink.__new__(GateLink)
    link._log = Logged()  # noqa: SLF001 - 書き手を持つ受け口の形だけ作る
    assert link.log_info() == "info"
    link._log = None  # noqa: SLF001
    assert link.log_info() is None

    class Broken:
        def files_info(self):
            raise OSError("測れない")

    link._log = Broken()  # noqa: SLF001
    assert link.log_info() is None  # 測れないときは None（呼ぶ側は「ログが無い」として扱う）
