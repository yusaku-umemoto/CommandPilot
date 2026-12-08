"""端末ログをセッションにつなぐ：人が一時停止・再開・切り替える（REQ-31）。偽のリンクのセッション（127.0.0.1 にもつながない）。

一時停止中は、AI の送信が「ログが止まっている」で断られ（送信ゲートが断る理由と同じ ``log_paused``）、人のキー入力・貼り付けは機器へ届く。
再開か切り替えで、AI の止めが外れる。
"""

from __future__ import annotations

from pathlib import Path

import threading

import pytest

from commandpilot.terminal.logs import connection_info, logger as logger_module, open_terminal_log
from commandpilot.terminal.logs.writer import ConnectionInfo, LogSwitchError
from commandpilot.terminal.sendport import (
    DROP_LOG_PAUSED,
    DROPPED,
    KIND_INPUT_DROPPED,
    KIND_TERMINAL_LOG,
    LOG_SWITCHED,
    LOG_USER_PAUSED,
    LOG_USER_RESUMED,
    SENT,
)
from commandpilot.terminal.session import TelnetTarget
from tests.terminal.fakes import make_session, wait_until
from tests.terminal.logs.helpers import BIG, INFO, read_events

FAST = {"tick_seconds": 0.005, "retry_seconds": 0.05, "free_space": lambda _d: BIG}


@pytest.fixture
def rig(tmp_path: Path):
    made: list = []

    def build(chunks=(), *, info: ConnectionInfo = INFO, **options):
        session, link, events = make_session(chunks, start=False)
        logger = open_terminal_log(session, info, tmp_path / "logs", **{**FAST, **options})
        session.start()
        made.append((session, logger))
        return session, link, events, logger

    yield build
    for session, logger in made:
        session.close()
        logger.close()


def events_of(logger) -> list[dict]:
    assert logger.wait_idle()
    return read_events(logger.events_path)


def test_pause_stops_the_ai_first_and_the_writer_and_resume_lifts_the_ai_stop(rig):
    session, link, events, logger = rig()
    assert logger.state == "recording"
    assert logger.pause() is True
    assert logger.state == "paused" and session.is_ai_held is True
    token = session.begin_ai_turn()
    ticket = session.send_ai(token, "show version\r")
    assert (ticket.result, ticket.reason) == (DROPPED, DROP_LOG_PAUSED)  # 送信ゲートが「ログが止まっている」で断る
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, DROP_LOG_PAUSED) == 1)
    assert logger.pause() is False  # もう止めている
    assert logger.resume() is True
    assert logger.state == "recording" and session.is_ai_held is False
    assert session.send_ai(token, "show version\r").wait(2) == SENT
    assert wait_until(lambda: link.sent_bytes == b"show version\r")
    assert logger.resume() is False


def test_human_keys_and_pastes_reach_the_machine_while_paused_but_are_not_logged(rig):
    session, link, _events, logger = rig(timestamps=False)
    logger.pause()
    session.send_keys("ls\r")
    session.send_paste("pasted\r")
    assert wait_until(lambda: link.sent_bytes == b"ls\rpasted\r"), link.sent_bytes  # 人の側は止めない
    link.feed(b"output\r\n")
    assert wait_until(lambda: logger.received_chars == len("output\r\n"))
    assert logger.wait_idle()
    assert [r["kind"] for r in read_events(logger.events_path)] == ["connect"]  # ②には何も書かれない
    assert logger.raw_path.read_bytes() == b""  # ①にも書かれない
    logger.resume()
    session.send_keys("pwd\r")
    assert wait_until(lambda: link.sent_bytes.endswith(b"pwd\r"))
    kinds = [r["kind"] for r in events_of(logger) if r["kind"] != "notice"]  # AI の止めを外した知らせ（notice）も残る
    assert kinds == ["connect", "log_paused", "send"]


def test_the_state_changes_are_announced_as_terminal_log_events(rig, tmp_path: Path):
    session, _link, events, logger = rig()
    logger.pause()
    assert wait_until(lambda: events.count(KIND_TERMINAL_LOG, LOG_USER_PAUSED) == 1)
    logger.resume()
    assert wait_until(lambda: events.count(KIND_TERMINAL_LOG, LOG_USER_RESUMED) == 1)
    logger.pause()
    logger.switch_files("moved", tmp_path / "moved")
    assert wait_until(lambda: events.count(KIND_TERMINAL_LOG, LOG_SWITCHED) == 1)
    assert "moved.log" in events.of(KIND_TERMINAL_LOG, LOG_SWITCHED)[0].message


def test_switching_continues_in_new_files_lifts_the_ai_stop_and_keeps_the_old_files(rig, tmp_path: Path):
    session, link, _events, logger = rig(timestamps=False)
    session.send_keys("one\r")
    assert wait_until(lambda: link.sent_bytes == b"one\r")
    assert logger.wait_idle()
    old_raw, old_events = logger.raw_path, logger.events_path
    logger.pause()
    new_raw = logger.switch_files("session-2", tmp_path / "other")
    assert new_raw == tmp_path / "other" / "session-2.log" and logger.raw_path == new_raw
    assert logger.state == "recording" and session.is_ai_held is False
    assert logger.directory == tmp_path / "other"
    session.send_keys("two\r")
    assert wait_until(lambda: link.sent_bytes == b"one\rtwo\r")
    link.feed(b"after\r\n")
    assert wait_until(lambda: logger.received_chars == len("after\r\n"))
    new_records = events_of(logger)
    new_records = [r for r in new_records if r["kind"] != "notice"]  # AI の止めを外した知らせ（notice）も残る
    assert [r["kind"] for r in new_records] == ["connect", "log_paused", "send"]
    assert new_records[0]["continued_from"] == old_raw.name and new_records[2]["text"] == "two\r"
    assert new_raw.read_bytes() == b"after\r\n"
    old_records = read_events(old_events)
    assert [r["kind"] for r in old_records] == ["connect", "send", "log_switched"] and old_raw.exists()


def test_the_new_file_after_a_switch_uses_the_settings_passed_in_and_none_keeps_the_old_ones(rig, tmp_path: Path):
    """設定で「行の頭に時刻を付ける」を外して、ログファイルを切り替えると、新しいファイルには時刻が付かない（2026-12-08：付いたままだった）。"""
    _session, link, _events, logger = rig(timestamps=True, plain=False)
    link.feed(b"before\r\n")
    assert wait_until(lambda: logger.received_chars == len("before\r\n"))
    assert logger.wait_idle()
    assert logger.raw_path.read_bytes().startswith(b"[")  # 初めのファイルは時刻つき
    logger.pause()
    no_stamp = logger.switch_files("plain-now", tmp_path / "s", timestamps=False)
    link.feed(b"after\r\n")
    assert wait_until(lambda: logger.received_chars == len("before\r\nafter\r\n"))
    assert logger.wait_idle()
    assert no_stamp.read_bytes() == b"after\r\n"
    logger.pause()
    kept = logger.switch_files("kept", tmp_path / "s")  # 渡さなければ、直前の値（時刻なし）のまま
    link.feed(b"again\r\n")
    assert wait_until(lambda: logger.received_chars == len("before\r\nafter\r\nagain\r\n"))
    assert logger.wait_idle()
    assert kept.read_bytes() == b"again\r\n"


def test_switching_while_recording_is_refused_and_nothing_moves(rig, tmp_path: Path):
    _session, _link, _events, logger = rig()
    before = logger.raw_path
    with pytest.raises(LogSwitchError):
        logger.switch_files("x", tmp_path / "other")
    assert logger.raw_path == before and not (tmp_path / "other").exists()


def test_a_name_that_is_already_taken_gets_a_number(rig, tmp_path: Path):
    _session, _link, _events, logger = rig()
    logger.pause()
    first = logger.switch_files("dup", tmp_path / "d")
    logger.pause()
    second = logger.switch_files("dup", tmp_path / "d")
    assert (first.name, second.name) == ("dup.log", "dup_2.log")


def test_a_failed_switch_keeps_the_ai_stopped_and_the_old_files(rig, tmp_path: Path):
    session, _link, _events, logger = rig()
    old = logger.raw_path
    logger.pause()
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder", "utf-8")
    with pytest.raises(LogSwitchError):
        logger.switch_files("x", blocker / "inside")  # フォルダを作れない
    assert logger.state == "paused" and session.is_ai_held is True and logger.raw_path == old


def test_closing_while_paused_writes_the_paused_time_and_the_disconnect(rig):
    session, _link, _events, logger = rig()
    logger.pause()
    events_path = logger.events_path
    logger.close()
    kinds = [r["kind"] for r in read_events(events_path)]
    assert kinds[-2:] == ["log_paused", "disconnect"]
    assert session.is_ai_held is False  # 閉じるときに、AI の止めも外す


def test_after_closing_the_calls_are_refused_without_waiting(rig):
    _session, _link, _events, logger = rig()
    logger.close()
    with pytest.raises(LogSwitchError):
        logger.switch_files("x", Path("/nonexistent-dir-for-test"))
    assert logger.pause() is False  # 閉じた後は止められない
    assert logger.resume() is False


def test_connection_info_is_unchanged_by_switching(rig, tmp_path: Path):
    """切り替えた後の②の接続の行も、同じ機器の情報を持つ。"""
    info = connection_info(TelnetTarget("192.0.2.20", 23), device_name="edge-rt01")
    _session, _link, _events, logger = rig(info=info)
    logger.pause()
    logger.switch_files("again", tmp_path / "again")
    first = events_of(logger)[0]
    assert (first["device_name"], first["method"], first["host"], first["port"]) == ("edge-rt01", "telnet", "192.0.2.20", 23)


# ---- 書き手が応えないときの時間切れ（頼んだ仕事は取り消す。あとで実行されて、状態だけが変わることはない） ----


class StalledWriter:
    """書き手のスレッドを、止めるまで塞ぐ（ディスクが固まった状態の代わり）。"""

    def __init__(self, logger) -> None:
        self.release = threading.Event()
        self.started = threading.Event()
        self._call = logger_module._Call(self._block)
        logger._queue.put((logger_module._CALL, self._call))
        assert self.started.wait(2)

    def _block(self) -> None:
        self.started.set()
        self.release.wait(5)

    def unstall(self, logger) -> None:
        self.release.set()
        assert self._call.done.wait(2) and logger.wait_idle()


def test_a_pause_that_times_out_is_cancelled_so_the_log_is_not_paused_later_without_the_ai_stop(rig, monkeypatch):
    session, link, _events, logger = rig()
    monkeypatch.setattr(logger_module, "CALL_SECONDS", 0.1)
    stall = StalledWriter(logger)
    with pytest.raises(TimeoutError):
        logger.pause()
    assert session.is_ai_held is False  # 止められなかったので、AI の止めも外れている
    stall.unstall(logger)  # 書き手が戻っても、頼みは実行されない
    assert logger.state == "recording" and logger.writer.paused is False
    assert session.is_ai_held is False
    # 戻ったあとは、ふつうに止められる
    assert logger.pause() is True and logger.state == "paused" and session.is_ai_held is True


def test_a_resume_that_times_out_keeps_the_log_paused_and_the_ai_stopped_and_can_be_tried_again(rig, monkeypatch):
    session, _link, _events, logger = rig()
    assert logger.pause() is True
    monkeypatch.setattr(logger_module, "CALL_SECONDS", 0.1)
    stall = StalledWriter(logger)
    with pytest.raises(TimeoutError):
        logger.resume()
    assert session.is_ai_held is True  # ログは止まったままなので、AI の止めも残る
    stall.unstall(logger)
    assert logger.state == "paused" and session.is_ai_held is True  # 取り消した頼みは、あとで実行されない
    assert logger.pause() is False  # もう止めている：止めの印は上書きされない
    assert logger.resume() is True
    assert logger.state == "recording" and session.is_ai_held is False  # 外れる印が残らない


def test_a_switch_that_times_out_does_not_switch_later_and_keeps_the_ai_stopped(rig, monkeypatch, tmp_path: Path):
    session, _link, _events, logger = rig()
    old = logger.raw_path
    assert logger.pause() is True
    monkeypatch.setattr(logger_module, "CALL_SECONDS", 0.1)
    stall = StalledWriter(logger)
    with pytest.raises(TimeoutError):
        logger.switch_files("later", tmp_path / "later")
    stall.unstall(logger)
    assert logger.raw_path == old and not (tmp_path / "later").exists()  # あとで切り替わらない
    assert logger.state == "paused" and session.is_ai_held is True
    assert logger.switch_files("now", tmp_path / "now").name == "now.log"
    assert session.is_ai_held is False


def test_a_call_the_writer_has_already_started_is_waited_for_and_not_cancelled(rig, monkeypatch):
    """始めてしまった仕事は、時間切れでも終わりを待つ（状態を、頼んだ側が知っているものと食い違わせない）。"""
    session, _link, _events, logger = rig()
    monkeypatch.setattr(logger_module, "CALL_SECONDS", 0.05)
    slow = threading.Event()
    real_pause = logger.writer.pause

    def slow_pause():
        slow.set()
        threading.Event().wait(0.3)  # 時間切れより長くかかる
        return real_pause()

    monkeypatch.setattr(logger.writer, "pause", slow_pause)
    assert logger.pause() is True  # 終わりを待って、止められた
    assert slow.is_set() and logger.state == "paused" and session.is_ai_held is True
