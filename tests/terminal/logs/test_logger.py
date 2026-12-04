"""端末ログをセッションにつなぐ：自動で始まる・受信と送信と知らせが書かれる・書けないとき送信が止まる（REQ-15）。

偽のリンク（127.0.0.1 にも接続しない）のセッションに、時計と置き場所を差し替えた端末ログをつなぐ。
待ちは条件がそろうまで最大2秒。
"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from commandpilot.terminal import logs as logs_package
from commandpilot.terminal.logs import connection_info, open_terminal_log
from commandpilot.terminal.logs.writer import ConnectionInfo
from commandpilot.terminal.session import SerialTarget, SshTarget, TelnetTarget
from commandpilot.tools.logs import read_log_file
from tests.terminal.fakes import make_session, wait_until
from tests.terminal.logs.helpers import BIG, INFO, FlakyOpener, read_events

FAST = {"tick_seconds": 0.005, "retry_seconds": 0.05, "free_space": lambda _d: BIG}


@pytest.fixture
def rig(tmp_path: Path):
    made: list = []

    def build(chunks=(), *, kind: str = "telnet", encoding: str = "utf-8", info: ConnectionInfo = INFO,
              start: bool = True, **options):
        session, link, events = make_session(chunks, kind=kind, encoding=encoding, start=False)
        merged = {**FAST, **options}
        logger = open_terminal_log(session, info, tmp_path / "logs", **merged)
        if start:
            session.start()
        made.append((session, logger))
        return session, link, events, logger

    yield build
    for session, logger in made:
        session.close()
        logger.close()


def raw_text(logger) -> str:
    """①の中身。改行を変換せずに読む（CR LF のまま）。"""
    return logger.raw_path.read_bytes().decode("utf-8")


def events_of(logger) -> list[dict]:
    assert logger.wait_idle()
    return read_events(logger.events_path)


def kinds_of(logger) -> list[str]:
    return [record["kind"] for record in events_of(logger)]


# ---- 自動で始まる・受信 ----


def test_connecting_starts_both_logs_without_any_user_action(rig, tmp_path: Path):
    _session, _link, _events, logger = rig(start=False)
    assert logger.raw_path.exists() and logger.events_path.exists()
    assert logger.raw_path.parent == tmp_path / "logs"
    assert [r["kind"] for r in read_events(logger.events_path)] == ["connect"]


def test_received_text_is_written_to_the_raw_log_even_the_first_output(rig):
    _session, link, _events, logger = rig([b"login: ", b"\x1b[1mPassword:\x1b[0m "], timestamps=False, plain=False)  # 受け取ったとおりに書く形（プレーンテキストを切った）
    assert wait_until(lambda: logger.received_chars == len("login: \x1b[1mPassword:\x1b[0m "))
    assert logger.wait_idle()
    assert raw_text(logger) == "login: \x1b[1mPassword:\x1b[0m "


def test_a_shift_jis_connection_is_written_as_utf_8(rig):
    text = "ルータ# 設定\r\n"
    info = ConnectionInfo("core-sw01", "telnet", "192.0.2.10", 23, "shift_jis")
    _session, _link, _events, logger = rig([text.encode("cp932")], encoding="shift_jis", info=info)
    assert wait_until(lambda: logger.received_chars == len(text))
    assert logger.wait_idle()
    data = logger.raw_path.read_bytes()
    assert data.decode("utf-8").endswith(text)  # UTF-8 として読める
    loaded = read_log_file(logger.raw_path)
    assert loaded.encoding == "utf-8" and loaded.replaced_chars == 0
    assert loaded.lines[0].text == "ルータ# 設定"
    first = read_events(logger.events_path)[0]
    assert first["encoding"] == "shift_jis"


def test_the_raw_log_is_readable_by_the_log_reader_with_times(rig):
    clock_values = iter([datetime(2026, 11, 15, 10, 23, 45, 123000).astimezone(),
                         datetime(2026, 11, 15, 10, 23, 50, 5000).astimezone()])
    _session, link, _events, logger = rig(clock=lambda: next(clock_values, datetime(2026, 11, 15, 11, 0, 0).astimezone()))
    link.feed(b"one\r\n")
    assert wait_until(lambda: logger.received_chars == 5)
    link.feed(b"two\r\n")
    assert wait_until(lambda: logger.received_chars == 10)
    assert logger.wait_idle()
    loaded = read_log_file(logger.raw_path)
    assert [line.text for line in loaded.lines] == ["one", "two"]
    assert all(line.time is not None for line in loaded.lines)
    assert loaded.lines[0].time < loaded.lines[1].time


# ---- 送信と知らせ ----


def test_what_was_sent_is_recorded_with_who_sent_it(rig):
    session, link, _events, logger = rig()
    session.send_keys("show clock\r")
    session.send_paste("a\rb")
    session.send_registered("ls\r")
    assert wait_until(lambda: link.sent_bytes == b"show clock\ra\rbls\r")
    token = session.begin_ai_turn()
    assert session.send_ai(token, "show version").wait(2) == "sent"
    sends = [r for r in events_of(logger) if r["kind"] == "send"]
    assert [(s["by"], s["text"]) for s in sends] == [
        ("human", "show clock\r"), ("paste", "a\r"), ("paste", "b"), ("registered", "ls\r"), ("ai", "show version")]
    assert sends[-1]["task"] is None and sends[-1]["step"] is None


def test_the_password_typed_through_the_session_is_not_recorded(rig):
    session, link, _events, logger = rig([b"Password: "])
    assert wait_until(lambda: logger.received_chars == 10)
    assert logger.wait_idle()
    session.send_keys("S3cret")
    session.send_keys("\r")
    assert wait_until(lambda: link.sent_bytes == b"S3cret\r")  # 機器へは届く
    records = events_of(logger)
    assert [r["kind"] for r in records] == ["connect", "password_input"]
    assert "S3cret" not in logger.events_path.read_text(encoding="utf-8")
    assert "S3cret" not in raw_text(logger)


def test_events_of_the_session_are_copied_as_notices_and_log_events_are_not(rig):
    session, _link, _events, logger = rig()
    token = session.hold("test hold")
    session.release(token)
    assert wait_until(lambda: sum(1 for r in events_of(logger) if r["kind"] == "notice") == 2)
    notices = [r for r in events_of(logger) if r["kind"] == "notice"]
    assert [(n["event"], n["reason"]) for n in notices] == [("hold", "on"), ("hold", "off")]


def test_a_human_typing_group_is_closed_by_the_two_second_gap_with_the_real_clock(rig):
    session, link, _events, logger = rig(keystroke_gap_seconds=0.05)
    session.send_keys("ab")
    assert wait_until(lambda: link.sent_bytes == b"ab")
    assert wait_until(lambda: [r["text"] for r in events_of(logger) if r["kind"] == "send"] == ["ab"])


# ---- 切断・閉じる ----


def test_the_disconnect_of_the_other_side_is_recorded_and_the_files_are_closed(rig):
    session, link, events, logger = rig()
    session.send_keys("ab")
    assert wait_until(lambda: link.sent_bytes == b"ab")
    link.end()
    assert wait_until(lambda: events.count("closed") == 1)
    assert wait_until(lambda: logger.writer.closed)
    records = read_events(logger.events_path)
    assert [(r["kind"], r.get("text")) for r in records[1:]] == [("send", "ab"), ("disconnect", None)]
    assert records[-1]["reason"] == "disconnected"


def test_closing_the_session_records_the_disconnect_by_us(rig):
    session, _link, _events, logger = rig()
    session.close()
    assert wait_until(lambda: logger.writer.closed)
    assert read_events(logger.events_path)[-1]["kind"] == "disconnect"
    assert read_events(logger.events_path)[-1]["reason"] == "user"


def test_closing_the_logger_many_times_is_safe(rig):
    session, link, _events, logger = rig(start=False)
    logger.close()  # セッションを始める前に閉じた
    logger.close()
    assert [r["kind"] for r in read_events(logger.events_path)] == ["connect", "disconnect"]
    session.start()
    link.feed(b"late")
    time.sleep(0.02)
    assert [r["kind"] for r in read_events(logger.events_path)] == ["connect", "disconnect"]
    session.close()
    logger.close()


def test_the_logger_close_writes_the_pending_typing(rig):
    session, link, _events, logger = rig()
    session.send_keys("sho")
    assert wait_until(lambda: link.sent_bytes == b"sho")
    logger.close()
    records = read_events(logger.events_path)
    assert [(r["kind"], r.get("text")) for r in records[1:]] == [("send", "sho"), ("disconnect", None)]
    session.send_keys("more")  # 閉じた後の送信は記録しない（送信は止めない）
    assert wait_until(lambda: link.sent_bytes == b"shomore")
    assert len(read_events(logger.events_path)) == 3


# ---- 書けないとき（ADR-0008 の合格条件） ----


def test_when_the_log_cannot_be_written_ai_and_paste_are_stopped_but_human_typing_still_arrives(rig):
    opener = FlakyOpener()
    session, link, events, logger = rig(opener=opener)
    session.send_keys("a")
    assert wait_until(lambda: link.sent_bytes == b"a")
    opener.pull_out()
    link.feed(b"output that cannot be written\r\n")
    assert wait_until(lambda: logger.writer.failed)
    # 送信の口の「止める」が掛かっている。知らせが出ている
    assert wait_until(lambda: events.count("hold", "on") == 1)
    assert wait_until(lambda: events.count("terminal_log", "write_failed") == 1)
    message = events.of("terminal_log", "write_failed")[0].message
    assert "保存先" in message and "切断" in message
    # 貼り付け・登録コマンド・AI は止まる
    session.send_paste("pasted\r")
    session.send_registered("registered\r")
    token = session.begin_ai_turn()
    ticket = session.send_ai(token, "show version")
    assert ticket.wait(2) == "dropped" and ticket.reason == "held"
    assert session.switch_to_manual()
    assert wait_until(lambda: events.count("input_dropped", "held") >= 2)
    assert link.sent_bytes == b"a"
    # 人の打鍵は届く
    session.send_keys("human\r")
    assert wait_until(lambda: link.sent_bytes == b"ahuman\r")


def test_when_it_can_write_again_a_log_gap_is_written_and_the_stop_is_lifted(rig):
    opener = FlakyOpener()
    session, link, events, logger = rig(opener=opener, timestamps=False)
    link.feed(b"before\r\n")
    assert wait_until(lambda: logger.received_chars == 8)
    assert logger.wait_idle()
    opener.pull_out()
    link.feed(b"lost\r\n")
    assert wait_until(lambda: events.count("hold", "on") == 1)  # 止めが掛かってから送る
    session.send_paste("dropped\r")
    time.sleep(0.02)
    assert link.sent_bytes == b""
    opener.plug_in()
    assert wait_until(lambda: not logger.writer.failed)
    assert wait_until(lambda: events.count("hold", "off") == 1)
    assert events.count("terminal_log", "recovered") == 1
    assert [r["kind"] for r in events_of(logger)].count("log_gap") == 1
    session.send_paste("kept\r")  # 止めが外れて送れる
    assert wait_until(lambda: link.sent_bytes == b"kept\r")
    link.feed(b"after\r\n")
    assert wait_until(lambda: logger.received_chars == 8 + 6 + 7)
    assert logger.wait_idle()
    raw = raw_text(logger)
    assert raw == "before\r\nafter\r\n"  # 書けなかった間の文字は後で書かない
    sends = [r["text"] for r in events_of(logger) if r["kind"] == "send"]
    assert sends == ["kept\r"]


def test_the_screen_is_not_held_up_by_a_log_that_cannot_be_written(rig):
    opener = FlakyOpener()
    session, link, _events, logger = rig(opener=opener)
    screen: list[str] = []
    session.add_receiver("screen", screen.append)
    opener.pull_out()
    link.feed(b"one\r\n")
    link.feed(b"two\r\n")
    assert wait_until(lambda: "".join(screen) == "one\r\ntwo\r\n")


def test_when_the_files_cannot_be_made_at_the_start_sending_is_held_and_it_is_made_later(rig, tmp_path: Path):
    blocker = tmp_path / "logs"
    blocker.write_text("not a folder", encoding="utf-8")  # 置き場所の名前のファイルがあって、フォルダを作れない
    session, link, events, logger = rig(start=False)
    assert logger.raw_path is None
    assert logger.writer.failed
    session.start()
    assert wait_until(lambda: events.count("hold", "on") == 1)
    assert wait_until(lambda: events.count("terminal_log", "write_failed") == 1)
    session.send_paste("x\r")
    session.send_keys("k")
    assert wait_until(lambda: link.sent_bytes == b"k")
    blocker.unlink()
    assert wait_until(lambda: logger.raw_path is not None and not logger.writer.failed)
    assert wait_until(lambda: events.count("hold", "off") == 1)
    records = events_of(logger)
    assert [r["kind"] for r in records[:2]] == ["connect", "log_gap"]
    assert {r["kind"] for r in records[2:]} <= {"notice"}  # 書けなかった間の打鍵は、後からは書かない


def test_too_much_waiting_input_is_dropped_and_treated_as_a_write_failure(rig):
    session, link, events, logger = rig(max_queued_chars=15)
    gate = threading.Event()
    original = logger.writer.receive

    def slow(text: str, start: int) -> None:
        gate.wait(5)
        original(text, start)

    logger.writer.receive = slow  # type: ignore[method-assign]
    for _ in range(4):
        link.feed(b"0123456789")
    assert wait_until(lambda: logger.received_chars == 40)
    gate.set()
    assert wait_until(lambda: events.count("terminal_log", "write_failed") == 1)
    assert wait_until(lambda: events.count("hold", "on") == 1)
    assert logger.wait_idle()
    session.send_paste("x\r")
    session.send_keys("k")
    assert wait_until(lambda: link.sent_bytes == b"k")  # 貼り付けは止まり、人の打鍵は届く


def test_a_failure_inside_the_writer_does_not_stop_the_thread(rig):
    session, link, events, logger = rig()
    original = logger.writer.receive
    calls: list[str] = []

    def broken(text: str, start: int) -> None:
        calls.append(text)
        original(text, start)
        if len(calls) == 1:
            raise RuntimeError("bug with secret text")

    logger.writer.receive = broken  # type: ignore[method-assign]
    link.feed(b"one")
    assert wait_until(lambda: events.count("terminal_log", "write_failed") == 1)
    message = events.of("terminal_log", "write_failed")[0].message
    assert "RuntimeError" in message and "secret" not in message
    assert wait_until(lambda: not logger.writer.failed)  # 5秒（ここでは0.05秒）後に開き直して続ける
    link.feed(b"two")
    assert wait_until(lambda: "two" in raw_text(logger))


# ---- 空き・ページャ ----


def test_low_free_space_is_warned_through_the_session_events(rig):
    _session, _link, events, logger = rig(free_space=lambda _d: 100 * 1024 * 1024)
    assert wait_until(lambda: events.count("terminal_log", "low_space") >= 1)
    assert not logger.writer.failed


def test_the_pager_range_is_removed_from_the_raw_log_when_the_option_is_on(rig):
    session, link, _events, logger = rig(timestamps=False, omit_pager=True, plain=False)  # ページャの表示を切り詰めて消すのは、プレーンテキストを切ったとき
    link.feed(b"line 1\r\nline 2\r\n")
    assert wait_until(lambda: logger.received_chars == 16)
    link.feed(b" --More-- ")
    assert wait_until(lambda: logger.received_chars == 26)
    logger.omit_pager_range(16, 26)
    assert logger.wait_idle()
    assert raw_text(logger) == "line 1\r\nline 2\r\n"
    assert [r["reason"] for r in events_of(logger) if r["kind"] == "notice"] == ["pager_omitted"]


def test_the_pager_range_is_kept_when_the_option_is_off(rig):
    _session, link, _events, logger = rig(timestamps=False)
    link.feed(b"line 1\r\n --More-- ")
    assert wait_until(lambda: logger.received_chars == 18)
    logger.omit_pager_range(8, 18)
    assert logger.wait_idle()
    assert raw_text(logger) == "line 1\r\n --More-- "


# ---- つなぐ側の道具 ----


def test_connection_info_is_made_from_each_kind_of_target():
    assert connection_info(SshTarget("192.0.2.10", "admin", 2222), device_name="core", encoding="utf-8") == ConnectionInfo(
        "core", "ssh", "192.0.2.10", 2222, "utf-8")
    assert connection_info(TelnetTarget("192.0.2.11"), encoding="shift_jis") == ConnectionInfo(
        "", "telnet", "192.0.2.11", 23, "shift_jis")
    assert connection_info(SerialTarget("COM3", 9600)) == ConnectionInfo("", "serial", "COM3", None, "utf-8")
    with pytest.raises(TypeError):
        connection_info("not a target")  # type: ignore[arg-type]


def test_the_secret_notice_constant_is_gone_for_good():  # REQ-85 件22（ADR-0008 の 2026-11-28 の注記）
    assert not hasattr(logs_package, "SECRET_NOTICE") and "SECRET_NOTICE" not in logs_package.__all__


def test_the_logger_registers_only_one_log_receiver(rig):
    session, _link, _events, logger = rig(start=False)
    with pytest.raises(ValueError):
        session.add_receiver("log", lambda text: None)  # 端末ログが使っている
    logger.close()
    session.add_receiver("log", lambda text: None)  # 閉じたら外れている


def test_a_serial_connection_names_the_files_with_the_port(tmp_path: Path):
    session, _link, _events = make_session(kind="serial", start=False)
    logger = open_terminal_log(session, connection_info(SerialTarget("/dev/ttyUSB0")), tmp_path / "logs",
                               free_space=lambda _d: BIG)
    try:
        assert logger.raw_path.name.endswith("__dev_ttyUSB0_serial.log")
    finally:
        logger.close()
        session.close()


def test_the_log_files_never_contain_a_masked_form_because_no_masking_is_applied(rig):
    line = b"enable secret 5 $1$abcd$EXAMPLEHASH\r\n"
    _session, _link, _events, logger = rig([line], timestamps=False)
    assert wait_until(lambda: logger.received_chars == len(line))
    assert logger.wait_idle()
    assert "$1$abcd$EXAMPLEHASH" in raw_text(logger)
