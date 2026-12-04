"""登録コマンドを、本物の送信の口・見えない画面・端末ログで確かめる（偽の Telnet サーバー 127.0.0.1。REQ-26）。値はすべて架空。"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from commandpilot.terminal.logs import connection_info, open_terminal_log
from commandpilot.terminal.registered_run import (
    MODE_CONTINUOUS,
    MODE_PROMPT,
    MODE_WAIT,
    REASON_ABORTED,
    REASON_DONE,
    REASON_DROPPED,
    REASON_PROMPT_TIMEOUT,
    RegisteredRun,
    RunSpec,
)
from commandpilot.terminal.screen import ScreenModel, ScreenSnapshot
from commandpilot.terminal.session import RECEIVER_SCREEN_MODEL, TelnetTarget, open_session
from tests.terminal.fake_login_server import FakeLoginServer
from tests.terminal.fakes import wait_until
from tests.terminal.logs.helpers import BIG, FlakyOpener, read_events

OK = "結果\r\nR1# ".encode()  # 機器の返事（echo の改行のあと、出力とプロンプト）
FAST = {"quiet_seconds": 0.1, "poll_seconds": 0.01}


class Rig:
    def __init__(self, tmp_path: Path, replies, *, opener=None) -> None:
        self.server = FakeLoginServer(b"R1# ", replies)
        target = TelnetTarget("127.0.0.1", self.server.port)
        self.session = open_session(target, poll_seconds=0.002)
        options = {"opener": opener} if opener is not None else {}
        self.logger = open_terminal_log(self.session, connection_info(target, device_name="core1"), tmp_path / "logs",
                                        tick_seconds=0.005, retry_seconds=0.05, free_space=lambda _d: BIG, **options)
        self.screen = ScreenModel(*self.session.size)
        self.session.add_receiver(RECEIVER_SCREEN_MODEL, self.screen.feed)
        self.session.start()
        assert wait_until(self._prompt_visible, 3), "最初のプロンプトが見えない"

    def _prompt_visible(self) -> bool:
        snapshot = self.screen.snapshot(1.0)
        return isinstance(snapshot, ScreenSnapshot) and snapshot.cursor_left_text == "R1# "

    def run(self, spec: RunSpec, **options) -> RegisteredRun:
        return RegisteredRun(self.session, self.screen, spec, **{**FAST, **options})

    def close(self) -> None:
        self.session.close()
        self.screen.close()
        self.logger.close()
        self.server.close()


@pytest.fixture
def rig(tmp_path: Path):
    made: list[Rig] = []

    def build(replies, **options) -> Rig:
        r = Rig(tmp_path, replies, **options)
        made.append(r)
        return r

    yield build
    for r in made:
        r.close()


def spec(*lines: str, mode: str = MODE_PROMPT, **kw) -> RunSpec:
    return RunSpec("版を見る", lines, mode, **kw)


def test_prompt_mode_sends_the_lines_in_order_waiting_for_the_prompt_each_time(rig):
    r = rig([OK, OK, OK])
    started = time.monotonic()
    outcome = r.run(spec("show version", "show clock", "show users")).run()
    assert outcome.status == REASON_DONE and outcome.sent == 3
    assert r.server.received_lines() == [b"show version", b"show clock", b"show users"]
    assert time.monotonic() - started >= 0.3  # 1行ごとに、出力が 0.1 秒止まるのを待つ


def test_a_prompt_that_does_not_come_back_stops_and_the_rest_is_not_sent(rig):
    r = rig([OK, "出力だけでプロンプトは戻らない\r\n".encode(), OK])
    outcome = r.run(spec("a", "b", "c", prompt_timeout_seconds=1)).run()
    assert outcome.status == REASON_PROMPT_TIMEOUT and outcome.sent == 2
    assert "1秒" in outcome.message and "残り1行" in outcome.message
    assert r.server.received_lines() == [b"a", b"b"]
    time.sleep(0.1)
    assert r.server.received_lines() == [b"a", b"b"]  # あとから送らない


def test_wait_mode_and_continuous_mode_send_everything_through_the_real_port(rig):
    r = rig([OK, OK, OK, OK, OK])
    assert r.run(spec("a", "b", "c", mode=MODE_WAIT, wait_seconds=0.05)).run().status == REASON_DONE
    assert r.run(spec("d", "e", mode=MODE_CONTINUOUS, line_interval_ms=20)).run().status == REASON_DONE
    assert wait_until(lambda: r.server.received_lines() == [b"a", b"b", b"c", b"d", b"e"])


def test_an_abort_while_waiting_for_the_prompt_stops_before_the_next_line(rig):
    r = rig([OK, b""])  # 2行目には、echo だけでプロンプトは戻さない
    run = r.run(spec("a", "b", "c", prompt_timeout_seconds=30))
    run.start()
    assert wait_until(lambda: len(r.server.received_lines()) == 2)
    r.session.abort(False)  # 「次を送らない」
    assert run.wait(5)
    assert run.outcome is not None and run.outcome.status == REASON_ABORTED
    assert r.server.received_lines() == [b"a", b"b"]


def test_a_human_ctrl_c_stops_it_too_and_ctrl_c_goes_out(rig):
    r = rig([OK, b""])
    run = r.run(spec("a", "b", "c", prompt_timeout_seconds=30))
    run.start()
    assert wait_until(lambda: len(r.server.received_lines()) == 2)
    r.session.send_keys("\x03")
    assert run.wait(5) and run.outcome is not None and run.outcome.status == REASON_ABORTED
    assert wait_until(lambda: r.server.received_bytes().endswith(b"\x03"))
    assert r.server.received_lines()[:2] == [b"a", b"b"]


# ---- 注釈付きログ ----


def test_the_annotated_log_has_each_line_with_by_registered_and_the_name(rig):
    r = rig([OK, OK])
    assert r.run(spec("show version", "show clock")).run().status == REASON_DONE
    # 知らせの事件は別のスレッドで端末ログへ渡るので、終わりの知らせが書かれるまで待つ
    assert wait_until(lambda: r.logger.wait_idle(0.5) and any(
        rec.get("event") == "registered" and rec.get("reason") == "done" for rec in read_events(r.logger.events_path)))
    records = read_events(r.logger.events_path)
    sends = [rec for rec in records if rec["kind"] == "send"]
    assert [(s["by"], s["text"], s["name"]) for s in sends] == [
        ("registered", "show version\r", "版を見る"), ("registered", "show clock\r", "版を見る")]
    notices = [rec for rec in records if rec["kind"] == "notice" and rec["event"] == "registered"]
    assert [n["reason"] for n in notices] == ["start", "done"]
    assert "show version" not in notices[0]["message"]


def test_other_senders_still_have_no_name_field(rig):
    r = rig([b"", b""])
    r.session.send_keys("x\r")
    r.session.send_paste("y\r")
    assert wait_until(lambda: len(r.server.received_lines()) == 2)
    assert r.logger.wait_idle()
    sends = [rec for rec in read_events(r.logger.events_path) if rec["kind"] == "send"]
    assert sends and all("name" not in s for s in sends)


# ---- 端末ログに書けないとき ----


def test_nothing_is_sent_when_the_terminal_log_cannot_be_written(tmp_path, rig):
    opener = FlakyOpener()
    r = rig([OK, OK], opener=opener)
    opener.pull_out()
    r.server.say("ログに書けない出力\r\n".encode())
    assert wait_until(lambda: r.logger.writer.failed)
    assert wait_until(lambda: r.session.is_held)
    outcome = r.run(spec("show version", "show clock", mode=MODE_CONTINUOUS)).run()
    assert outcome.status in (REASON_DROPPED, "refused")
    time.sleep(0.1)
    assert r.server.received_lines() == []  # 1行も送られない
