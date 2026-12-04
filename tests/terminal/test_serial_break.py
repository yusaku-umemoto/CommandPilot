"""人の Break（REQ-18）：人の操作の口だけがあり、AI の口には Break が無い（ADR-0013 決定1）。値はすべて架空。

- 人の Break は `send_break` を呼び、打鍵と同じ順に届く。AI の番の間は捨てて、決まった文で知らせる
- SSH は「送れない」を知らせる。Telnet は `IAC BRK`。書けなければ切断として知らせる
- AI の送信の口の引数と型に Break を表すものが無い
- 端末ログ（②）に、送った Break と捨てた Break が残る
"""

from __future__ import annotations

import inspect
import socket
import threading
from pathlib import Path

import pytest

from commandpilot.terminal import sendport
from commandpilot.terminal.link import SerialLink
from commandpilot.terminal.logs import open_terminal_log
from commandpilot.terminal.sendport import (
    AI_TYPING_BREAK_MESSAGE,
    KIND_BREAK,
    KIND_CLOSED,
    KIND_INPUT_DROPPED,
    KIND_SIGNAL,
    SendPort,
)
from commandpilot.terminal.session import SerialTarget, TelnetTarget, TerminalSession, open_session
from tests.terminal.fakes import FakeLink, make_session, wait_until
from tests.terminal.logs.helpers import BIG, INFO, FlakyOpener, read_events

ASK_MESSAGE = "AI がコマンドを実行中です。Break を送信するには先に［手動で操作］か［中止］を押してください"


# ---- 人の Break が機器へ届く ----


def test_a_human_break_calls_send_break_once_and_is_reported():
    session, link, events = make_session(kind="serial")
    try:
        session.send_break()
        assert wait_until(lambda: events.count(KIND_BREAK, "sent") == 1)
        assert link.break_count == 1
        assert link.sent_bytes == b""  # 文字は送らない
        assert events.of(KIND_BREAK)[0].message == "Break を送信しました"
    finally:
        session.close()


def test_the_human_break_calls_the_port_send_break_of_pyserial():
    session = open_session(SerialTarget("loop://", 9600))
    calls: list[int] = []
    session._channel.link.port.send_break = lambda *a, **k: calls.append(1)  # type: ignore[method-assign]
    session.start()
    try:
        session.send_break()
        assert wait_until(lambda: calls == [1])
    finally:
        session.close()


def test_the_order_of_keys_and_break_is_kept():
    session, link, events = make_session(kind="serial")
    try:
        session.send_keys("a")
        session.send_break()
        session.send_keys("b")
        assert wait_until(lambda: events.count(KIND_BREAK) == 1 and link.sent_bytes == b"ab")
        assert link.actions == [("send", b"a"), ("break",), ("send", b"b")]
    finally:
        session.close()


def test_break_is_not_stopped_by_a_hold():
    session, link, _events = make_session(kind="serial")
    try:
        session.hold("test")  # 止めているのは AI・貼り付け・登録コマンドだけ。人の操作は送る
        session.send_break()
        assert wait_until(lambda: link.break_count == 1)
    finally:
        session.close()


def test_a_break_after_closing_is_dropped_and_reported():
    """閉じた後の Break は送らずに捨てる（セッションは閉じると事件を出さないので、送信の口で確かめる）。"""
    channel = FakeChannel()
    emitted: list = []
    port = SendPort(channel, emitted.append)
    port.start()
    port.close()
    port.send_break()
    port.set_dtr(False)
    assert [(e.kind, e.reason) for e in emitted] == [(KIND_INPUT_DROPPED, "closed")] * 2
    assert emitted[0].message == "接続が閉じています（Break は送っていません）"
    assert emitted[1].message == "接続が閉じています（DTR のオフの操作はしていません）"
    assert channel.breaks == 0


# ---- AI の番の間は捨てる（決定者の回答） ----


def test_a_break_during_the_ai_turn_is_dropped_with_the_decided_sentence():
    session, link, events = make_session(kind="serial")
    try:
        token = session.begin_ai_turn()
        session.send_break()
        assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "ai_turn") == 1)
        assert events.of(KIND_INPUT_DROPPED)[0].message == f"{ASK_MESSAGE}（Break は送っていません）"
        assert AI_TYPING_BREAK_MESSAGE == ASK_MESSAGE
        assert events.count(KIND_BREAK) == 0 and link.break_count == 0
        assert session.end_ai_turn(token)
    finally:
        session.close()


def test_after_switching_to_manual_the_break_is_sent():
    session, link, events = make_session(kind="serial")
    try:
        session.begin_ai_turn()
        session.send_break()
        assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "ai_turn") == 1)
        assert session.switch_to_manual()
        session.send_break()
        assert wait_until(lambda: link.break_count == 1)
        # 知らせは Break を送った後に出るので、届くまで待つ（すぐ数えると、まれに 0 で落ちた）
        assert wait_until(lambda: events.count(KIND_BREAK, "sent") == 1)
    finally:
        session.close()


def test_a_break_already_queued_when_the_ai_turn_starts_is_dropped():
    session, link, events = make_session(kind="serial", start=False)
    session.send_break()  # 送りのスレッドが動く前に列に入れる
    session.begin_ai_turn()
    session.start()
    try:
        assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "ai_turn") >= 1)
        assert link.break_count == 0
        assert events.of(KIND_INPUT_DROPPED)[0].message.endswith("（Break は送っていません）")
    finally:
        session.close()


def test_dtr_and_rts_changes_during_the_ai_turn_are_dropped_too():
    session, link, events = make_session(kind="serial")
    try:
        session.begin_ai_turn()
        session.set_dtr(False)
        session.set_rts(False)
        assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "ai_turn") == 2)
        messages = [e.message for e in events.of(KIND_INPUT_DROPPED)]
        assert messages[0].startswith("AI がコマンドを実行中です。DTR・RTS を切り替えるには先に［手動で操作］か［中止］を押してください")
        assert messages[0].endswith("（DTR のオフの操作はしていません）") and messages[1].endswith("（RTS のオフの操作はしていません）")
        assert not [a for a in link.actions if a[0] in ("dtr", "rts")]
        assert events.count(KIND_SIGNAL) == 0
    finally:
        session.close()


def test_abort_discards_a_waiting_break_like_the_other_queued_input():
    session, link, events = make_session(kind="serial", start=False)
    session.send_break()
    session.abort(False)
    session.start()
    try:
        assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "priority") == 1)
        assert link.break_count == 0
    finally:
        session.close()


def test_a_break_works_while_the_log_cannot_be_written(tmp_path: Path):
    """端末ログが書けないときの止めは、人の操作を止めない（止めるのは AI の送信だけ）。"""
    opener = FlakyOpener()
    session, link, events = make_session(kind="serial", start=False)
    logger = open_terminal_log(session, INFO, tmp_path / "logs", opener=opener, tick_seconds=0.005,
                               retry_seconds=0.05, free_space=lambda _d: BIG)
    session.start()
    try:
        opener.pull_out()
        link.feed(b"output\r\n")
        assert wait_until(lambda: events.count("hold", "on") == 1)
        session.send_break()
        assert wait_until(lambda: link.break_count == 1)
        # 知らせは Break を送った後に出るので、届くまで待つ（すぐ数えると、まれに 0 で落ちた）
        assert wait_until(lambda: events.count(KIND_BREAK, "sent") == 1)
    finally:
        session.close()
        logger.close()


# ---- SSH・Telnet・切断 ----


def test_ssh_writes_nothing_and_reports_not_supported_and_stays_connected():
    session, link, events = make_session(kind="ssh")
    try:
        session.send_break()
        assert wait_until(lambda: events.count(KIND_BREAK, "not_supported") == 1)
        assert events.of(KIND_BREAK)[0].message == "SSH ではブレーク信号を送れない"  # 写し元の文のまま
        assert link.actions == [] and link.break_count == 0
        assert events.count(KIND_CLOSED) == 0 and session.is_alive()
        session.send_keys("x")
        assert wait_until(lambda: link.sent_bytes == b"x")
    finally:
        session.close()


def test_telnet_receives_iac_brk():
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    received = bytearray()
    done = threading.Event()

    def serve() -> None:
        conn, _ = listener.accept()
        with conn:
            conn.settimeout(5)
            try:
                while True:
                    data = conn.recv(4096)
                    if not data:
                        break
                    received.extend(data)
                    if b"\xff\xf3" in received:
                        done.set()
            except OSError:
                pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    session = open_session(TelnetTarget("127.0.0.1", listener.getsockname()[1]))
    session.start()
    try:
        session.send_break()
        assert done.wait(3)
        assert b"\xff\xf3" in bytes(received)  # IAC BRK
    finally:
        session.close()
        listener.close()
        thread.join(2)


def test_a_break_that_cannot_be_written_is_reported_as_a_disconnect():
    session, link, events = make_session(kind="serial")
    link.break_error = OSError("gone")
    try:
        session.send_break()
        assert wait_until(lambda: events.count(KIND_CLOSED, "disconnected") == 1)
        assert events.count(KIND_BREAK, "sent") == 0
        assert events.count(KIND_INPUT_DROPPED, "closed") == 1
    finally:
        session.close()


# ---- AI の口に Break が無い ----


def test_the_human_break_entrance_takes_no_argument():
    for owner in (SendPort, TerminalSession):
        signature = inspect.signature(owner.send_break)
        assert list(signature.parameters) == ["self"], owner
    # DTR・RTS の口も、AI の合言葉は受けない（オンかオフかだけ）
    for owner in (SendPort, TerminalSession):
        for name in ("set_dtr", "set_rts"):
            assert list(inspect.signature(getattr(owner, name)).parameters) == ["self", "on"], (owner, name)


@pytest.mark.parametrize("owner", [SendPort, TerminalSession])
def test_the_ai_entrance_takes_only_the_token_and_the_text(owner):
    """AI の送信の口（send_ai）は、合言葉と文字だけを受ける。Break を表す引数も、可変の引数も無い。"""
    parameters = inspect.signature(owner.send_ai).parameters
    assert list(parameters) == ["self", "token", "text"]
    assert [p.annotation for name, p in parameters.items() if name != "self"] in (["str", "str"], [str, str])
    assert all(p.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD for p in parameters.values())
    assert inspect.signature(owner.send_ai).return_annotation in ("SendTicket", sendport.SendTicket)


def test_no_other_path_from_the_ai_entrance_reaches_break():
    """send_ai の中身は文字の列に積むだけで、Break を呼ぶ経路が無い。"""
    source = inspect.getsource(SendPort.send_ai)
    assert "break" not in source.lower()
    assert "set_dtr" not in source and "set_rts" not in source
    assert "ACTION_" not in source


def test_an_ai_send_never_calls_send_break():
    session, link, events = make_session(kind="serial")
    try:
        token = session.begin_ai_turn()
        # Break に見えるものを文字として送っても、送るのは文字そのもの（Break は呼ばれない）
        ticket = session.send_ai(token, "\x00\r")
        assert ticket.wait(2) == "sent"
        ticket = session.send_ai(token, "break")
        assert ticket.wait(2) == "sent"
        assert link.break_count == 0
        assert [a[0] for a in link.actions] == ["send", "send"]
        assert events.count(KIND_BREAK) == 0
    finally:
        session.close()


def test_the_channel_break_is_not_reachable_from_the_ai_item_type():
    """送信の項目で、Break を送れるのは人の操作の項目だけ（AI の項目は文字だけを持つ）。"""
    ai_fields = {f for f in sendport._Item.__dataclass_fields__}
    assert {"action", "on"} <= ai_fields  # 人の操作を表す欄は項目にある
    port = SendPort(FakeChannel(), lambda _e: None)
    port.start()
    try:
        token = port.begin_ai_turn()
        ticket = port.send_ai(token, "x")
        assert ticket.wait(2) == "sent"
        assert port._channel.breaks == 0
    finally:
        port.close()


class FakeChannel:
    """送信の口だけを確かめる偽のチャネル。"""

    def __init__(self) -> None:
        self.written: list[str] = []
        self.breaks = 0

    def write(self, text: str) -> None:
        self.written.append(text)

    def send_break(self) -> None:
        self.breaks += 1

    def set_dtr(self, on: bool) -> None:
        pass

    def set_rts(self, on: bool) -> None:
        pass


# ---- 端末ログ（②）に残る ----


def test_sent_and_dropped_breaks_are_in_the_annotated_log(tmp_path: Path):
    session, link, events = make_session(kind="serial", start=False)
    logger = open_terminal_log(session, INFO, tmp_path / "logs", tick_seconds=0.005, free_space=lambda _d: BIG)
    session.start()
    try:
        session.send_break()
        assert wait_until(lambda: link.break_count == 1)
        session.begin_ai_turn()
        session.send_break()
        assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "ai_turn") == 1)
        session.switch_to_manual()
        session.set_dtr(False)
        assert wait_until(lambda: events.count(KIND_SIGNAL, "dtr_off") == 1)
        assert logger.wait_idle()
        notices = [r for r in read_events(logger.events_path) if r["kind"] == "notice"]
        pairs = [(n["event"], n["reason"]) for n in notices]
        assert (KIND_BREAK, "sent") in pairs
        assert (KIND_INPUT_DROPPED, "ai_turn") in pairs
        assert (KIND_SIGNAL, "dtr_off") in pairs
        dropped = [n for n in notices if n["event"] == KIND_INPUT_DROPPED][0]
        assert dropped["message"] == f"{ASK_MESSAGE}（Break は送っていません）"
    finally:
        session.close()
        logger.close()


def test_the_break_events_do_not_carry_typed_text():
    link = FakeLink()
    session, _link, events = make_session(link=link, kind="serial")
    try:
        session.send_keys("secret-password")
        session.send_break()
        assert wait_until(lambda: events.count(KIND_BREAK) == 1)
        assert all("secret-password" not in e.message for e in events.events)
    finally:
        session.close()


def test_serial_link_send_break_is_the_source_call():
    link = SerialLink.open("loop://", 9600)
    calls: list[int] = []
    link.port.send_break = lambda *a, **k: calls.append(1)  # type: ignore[method-assign]
    try:
        link.send_break()
        assert calls == [1]
    finally:
        link.close()
