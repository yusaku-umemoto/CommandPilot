"""送信の口：改行・待ち時間・優先の口・AI の番・送信を止める口・文字コード・書けないとき（REQ-13）。

偽のリンクの `send` の記録で、何がどの順で書かれたかを確かめる。待ちは条件がそろうまで最大2秒。
"""

from __future__ import annotations

import time

import pytest

from commandpilot.terminal.sendport import (
    DROPPED,
    KIND_AI_TURN,
    KIND_CLOSED,
    KIND_HOLD,
    KIND_INPUT_DROPPED,
    SENT,
    UNKNOWN,
    TerminalEvent,
)
from tests.terminal.fakes import make_session, wait_until


@pytest.fixture
def make():
    made = []

    def factory(*args, **kwargs):
        result = make_session(*args, **kwargs)
        made.append(result[0])
        return result

    yield factory
    for session in made:
        session.close()


def sent_is(link, expected: bytes) -> bool:
    return wait_until(lambda: link.sent_bytes == expected)


# ---- Enter の改行 ----


@pytest.mark.parametrize("enter, expected", [("CR", b"ls\r"), ("LF", b"ls\n"), ("CRLF", b"ls\r\n")])
def test_enter_setting_changes_the_cr_of_a_keystroke(make, enter: str, expected: bytes):
    session, link, _events = make(enter=enter)
    session.send_keys("ls\r")
    assert sent_is(link, expected), link.sent_bytes


def test_default_enter_is_cr(make):
    session, link, _events = make()
    assert session.enter == "CR"
    session.send_keys("\r")
    assert sent_is(link, b"\r")


@pytest.mark.parametrize("enter, expected", [
    ("CR", b"a\rb\rc\rd"),
    ("LF", b"a\nb\nc\nd"),
    ("CRLF", b"a\r\nb\r\nc\r\nd"),
])
def test_enter_setting_changes_the_line_breaks_of_a_paste_and_a_registered_command(make, enter: str, expected: bytes):
    session, link, _events = make(enter=enter)
    session.send_paste("a\r\nb\nc\rd")
    assert sent_is(link, expected), link.sent_bytes
    session.send_registered("a\r\nb\nc\rd")
    assert sent_is(link, expected + expected), link.sent_bytes


def test_enter_can_be_changed_while_running_and_a_bad_name_is_value_error(make):
    session, link, _events = make()
    session.set_enter("CRLF")
    session.send_keys("x\r")
    assert sent_is(link, b"x\r\n")
    with pytest.raises(ValueError):
        session.set_enter("NL")
    with pytest.raises(ValueError):
        make(enter="lf", start=False)


def test_a_keystroke_keeps_other_control_characters(make):
    session, link, _events = make()
    session.send_keys("\x1b[A")
    assert sent_is(link, b"\x1b[A")


# ---- 待ち時間 ----


def test_line_delay_waits_after_each_line_break(make):
    session, link, _events = make()
    session.send_paste("a\nb\nc", line_delay_ms=20)
    assert wait_until(lambda: link.sent_bytes == b"a\rb\rc")
    times = [t for t, _ in link.sent]
    assert [d for _, d in link.sent] == [b"a\r", b"b\r", b"c"]
    assert times[1] - times[0] >= 0.018
    assert times[2] - times[1] >= 0.018


def test_char_delay_waits_between_characters(make):
    session, link, _events = make()
    session.send_registered("abc", char_delay_ms=10)
    assert wait_until(lambda: link.sent_bytes == b"abc")
    assert [d for _, d in link.sent] == [b"a", b"b", b"c"]
    times = [t for t, _ in link.sent]
    assert times[1] - times[0] >= 0.009
    assert times[2] - times[1] >= 0.009


def test_without_delays_a_big_paste_is_written_in_chunks_of_about_1kb(make):
    session, link, _events = make()
    session.send_paste("y" * 2500)
    assert wait_until(lambda: len(link.sent_bytes) == 2500)
    assert [len(d) for _, d in link.sent] == [1024, 1024, 452]


def test_negative_delay_is_value_error(make):
    session, link, _events = make()
    with pytest.raises(ValueError):
        session.send_paste("a", line_delay_ms=-1)
    with pytest.raises(ValueError):
        session.send_registered("a", char_delay_ms=-1)


def test_empty_input_sends_nothing(make):
    session, link, events = make()
    session.send_keys("")
    session.send_paste("")
    session.send_keys("z")
    assert sent_is(link, b"z")
    assert events.count(KIND_INPUT_DROPPED) == 0


# ---- 優先の口 ----


def test_ctrl_c_comes_first_and_the_rest_of_a_big_paste_is_dropped(make):
    session, link, events = make()
    session.send_paste("x" * 200, char_delay_ms=5)
    session.send_paste("queued paste")
    assert wait_until(lambda: len(link.sent_bytes) >= 3)
    session.send_ctrl_c()
    assert wait_until(lambda: link.sent_bytes.endswith(b"\x03"))
    time.sleep(0.03)  # 捨てた分がその後に書かれないこと
    data = link.sent_bytes
    assert data.endswith(b"\x03") and data.count(b"\x03") == 1
    assert 3 <= data.count(b"x") < 200
    assert b"queued" not in data
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "priority") == 1)
    assert "文字" in events.of(KIND_INPUT_DROPPED, "priority")[0].message


def test_a_keystroke_that_is_exactly_ctrl_c_goes_to_the_priority_port(make):
    session, link, events = make()
    session.send_paste("x" * 200, char_delay_ms=5)
    assert wait_until(lambda: len(link.sent_bytes) >= 3)
    session.send_keys("\x03")
    assert wait_until(lambda: link.sent_bytes.endswith(b"\x03"))
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "priority") == 1)
    assert link.sent_bytes.count(b"x") < 200


def test_ctrl_c_inside_a_paste_or_a_longer_keystroke_stays_in_the_normal_line(make):
    session, link, events = make()
    session.send_paste("ab\x03cd")
    session.send_keys("e\x03")
    assert sent_is(link, b"ab\x03cde\x03")
    assert events.count(KIND_INPUT_DROPPED) == 0


def test_ctrl_c_with_nothing_queued_just_sends_it_and_reports_no_drop(make):
    session, link, events = make()
    session.send_ctrl_c()
    assert sent_is(link, b"\x03")
    time.sleep(0.02)
    assert events.count(KIND_INPUT_DROPPED) == 0


def test_abort_without_ctrl_c_writes_nothing_and_drops_the_line(make):
    session, link, events = make()
    session.send_paste("x" * 200, char_delay_ms=5)
    assert wait_until(lambda: len(link.sent_bytes) >= 3)
    session.abort(False)
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "priority") == 1)
    time.sleep(0.03)
    before = link.sent_bytes
    time.sleep(0.03)
    assert link.sent_bytes == before
    assert b"\x03" not in before and len(before) < 200


def test_abort_with_ctrl_c_writes_ctrl_c(make):
    session, link, _events = make()
    session.send_paste("x" * 200, char_delay_ms=5)
    assert wait_until(lambda: len(link.sent_bytes) >= 3)
    session.abort(True)
    assert wait_until(lambda: link.sent_bytes.endswith(b"\x03"))


def test_input_after_ctrl_c_is_sent_normally(make):
    session, link, _events = make()
    session.send_ctrl_c()
    assert sent_is(link, b"\x03")
    session.send_keys("ls")
    assert sent_is(link, b"\x03ls")


# ---- AI の番 ----


def test_ai_turn_drops_human_input_and_says_so_but_ctrl_c_gets_through(make):
    session, link, events = make()
    token = session.begin_ai_turn()
    session.send_keys("ls\r")
    session.send_paste("secret-paste")
    session.send_registered("show run")
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "ai_turn") == 3)
    assert [e.message for e in events.of(KIND_INPUT_DROPPED, "ai_turn")] == [
        "AI が操作中なので、キー入力は送っていません", "AI が操作中なので、貼り付けは送っていません", "AI が操作中なので、登録コマンドは送っていません"]
    assert all("secret" not in e.message for e in events.events)  # 打った中身は事件に入れない
    session.send_ctrl_c()
    assert sent_is(link, b"\x03")
    assert session.end_ai_turn(token) is True
    session.send_keys("x")
    assert sent_is(link, b"\x03x")  # ためて後で送ることはしない


def test_end_with_a_wrong_token_does_nothing(make):
    session, link, events = make()
    token = session.begin_ai_turn()
    assert session.end_ai_turn("wrong") is False
    assert session.end_ai_turn("") is False
    session.send_keys("a")
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "ai_turn") == 1)
    assert session.end_ai_turn(token) is True
    assert session.end_ai_turn(token) is False  # 終えた後は合言葉も効かない


def test_begin_twice_is_runtime_error_and_tokens_differ(make):
    session, _link, _events = make()
    first = session.begin_ai_turn()
    with pytest.raises(RuntimeError):
        session.begin_ai_turn()
    session.end_ai_turn(first)
    second = session.begin_ai_turn()
    assert first != second and len(second) >= 16


def test_switch_to_manual_ends_the_ai_turn_without_a_token(make):
    session, link, events = make()
    token = session.begin_ai_turn()
    assert session.switch_to_manual() is True
    assert session.switch_to_manual() is False
    session.send_keys("hello")
    assert sent_is(link, b"hello")
    ai = [e.reason for e in events.of(KIND_AI_TURN)]
    assert ai == ["begin", "manual"]
    assert session.end_ai_turn(token) is False


def test_an_ai_turn_stops_a_paste_that_is_being_sent(make):
    session, link, events = make()
    session.send_paste("x" * 200, char_delay_ms=5)
    assert wait_until(lambda: len(link.sent_bytes) >= 3)
    session.begin_ai_turn()
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "ai_turn") == 1)
    time.sleep(0.03)
    before = link.sent_bytes
    time.sleep(0.03)
    assert link.sent_bytes == before and len(before) < 200


def test_ai_send_with_the_right_token_is_sent_and_the_ticket_says_so(make):
    session, link, events = make()
    token = session.begin_ai_turn()
    ticket = session.send_ai(token, "show version\n")
    assert ticket.wait(2) == SENT
    assert link.sent_bytes == b"show version\r"
    assert ticket.result == SENT


def test_ai_send_with_a_wrong_token_or_outside_the_turn_is_not_sent(make):
    session, link, events = make()
    outside = session.send_ai("anything", "show version")
    assert (outside.result, outside.reason) == (DROPPED, "token")
    token = session.begin_ai_turn()
    wrong = session.send_ai("wrong", "show version")
    assert (wrong.result, wrong.reason) == (DROPPED, "token")
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "token") == 2)
    session.end_ai_turn(token)
    after = session.send_ai(token, "show version")
    assert after.result == DROPPED
    time.sleep(0.02)
    assert link.sent_bytes == b""


def test_ai_items_still_queued_when_the_turn_ends_are_dropped(make):
    session, link, _events = make()
    link.block_sends()
    session.send_keys("k")
    assert link.send_started.wait(2)  # 送りのスレッドは書いている途中
    token = session.begin_ai_turn()
    ticket = session.send_ai(token, "show version")
    assert ticket.result is None
    assert session.end_ai_turn(token) is True
    assert (ticket.result, ticket.reason) == (DROPPED, "ai_turn_ended")
    link.unblock()
    session.send_keys("z")
    assert sent_is(link, b"kz")


def test_ctrl_c_drops_a_queued_ai_item(make):
    session, link, _events = make()
    link.block_sends()
    session.send_keys("k")
    assert link.send_started.wait(2)
    token = session.begin_ai_turn()
    ticket = session.send_ai(token, "show version")
    session.send_ctrl_c()
    assert (ticket.result, ticket.reason) == (DROPPED, "priority")
    link.unblock()
    assert sent_is(link, b"k\x03")


def test_ticket_wait_times_out_with_none_while_undecided(make):
    session, link, _events = make()
    link.block_sends()
    session.send_keys("k")
    assert link.send_started.wait(2)
    token = session.begin_ai_turn()
    ticket = session.send_ai(token, "x")
    assert ticket.wait(0.01) is None
    link.unblock()


# ---- 送信を止める口 ----


def test_hold_drops_paste_registered_and_ai_but_not_keys_or_ctrl_c(make):
    session, link, events = make()
    hold = session.hold("log full")
    session.send_paste("p")
    session.send_registered("r")
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "held") == 2)
    session.send_keys("k")
    assert sent_is(link, b"k")
    session.send_ctrl_c()  # 優先の口は、まだ送っていない分を捨てるので、打鍵が届いてから送る
    assert sent_is(link, b"k\x03")
    assert wait_until(lambda: events.count(KIND_HOLD, "on") == 1)
    assert session.release(hold) is True
    assert wait_until(lambda: events.count(KIND_HOLD, "off") == 1)
    assert session.release(hold) is False


def test_hold_drops_an_ai_send(make):
    session, link, events = make()
    token = session.begin_ai_turn()
    session.hold("log full")
    ticket = session.send_ai(token, "show version")
    assert (ticket.result, ticket.reason) == (DROPPED, "held")
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "held") == 1)
    time.sleep(0.02)
    assert link.sent_bytes == b""


def test_two_holds_need_two_releases(make):
    session, link, events = make()
    first = session.hold("log-1")
    second = session.hold("log-2")
    session.send_paste("a")
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "held") == 1)
    session.release(first)
    session.send_paste("b")
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "held") == 2)
    session.release(second)
    session.send_paste("c")
    assert sent_is(link, b"c")


def test_a_hold_stops_a_paste_at_the_next_line(make):
    session, link, events = make()
    session.send_paste("a\nb\nc", line_delay_ms=30)
    assert wait_until(lambda: link.sent_bytes == b"a\r")
    session.hold("log full")
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "held") == 1)
    time.sleep(0.05)
    assert link.sent_bytes == b"a\r"


def test_unknown_release_token_is_false(make):
    session, _link, _events = make()
    assert session.release(12345) is False


# ---- 文字コード ----


def test_shift_jis_connection_sends_shift_jis_bytes(make):
    session, link, _events = make(encoding="shift_jis")
    session.send_keys("設定\r")
    assert sent_is(link, "設定".encode("cp932") + b"\r")


def test_an_item_that_cannot_be_encoded_is_not_sent_at_all_and_reported(make):
    session, link, events = make(encoding="shift_jis")
    session.send_paste("show 設定\n😀 end")
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "encode") == 1)
    session.send_keys("ok")
    assert sent_is(link, b"ok")  # 前半の「show 設定」も送らない
    assert "😀" not in events.of(KIND_INPUT_DROPPED, "encode")[0].message


def test_ai_item_that_cannot_be_encoded_is_dropped(make):
    session, link, events = make(encoding="euc-jp")
    token = session.begin_ai_turn()
    ticket = session.send_ai(token, "echo 😀")
    assert (ticket.result, ticket.reason) == (DROPPED, "encode")
    assert link.sent_bytes == b""


# ---- 書けないとき・閉じる ----


def test_a_failed_write_makes_the_ai_result_unknown_and_nothing_is_sent_again(make):
    session, link, events = make()
    token = session.begin_ai_turn()
    link.send_error = OSError("broken pipe")
    ticket = session.send_ai(token, "configure terminal")
    assert ticket.wait(2) == UNKNOWN
    assert wait_until(lambda: events.count(KIND_CLOSED, "disconnected") == 1)
    assert link.send_attempts == 1
    link.send_error = None
    again = session.send_ai(token, "configure terminal")
    assert (again.result, again.reason) == (DROPPED, "closed")
    session.send_keys("x")
    time.sleep(0.03)
    assert link.send_attempts == 1  # 送り直さない
    assert link.sent_bytes == b""
    assert events.count(KIND_INPUT_DROPPED, "closed") >= 1


def test_a_failed_write_drops_the_rest_of_the_queue(make):
    session, link, events = make()
    link.block_sends()
    session.send_keys("a")
    assert link.send_started.wait(2)
    session.send_paste("b")
    session.send_registered("c")
    link.send_error = OSError("broken pipe")
    link.unblock()
    assert wait_until(lambda: events.count(KIND_CLOSED, "disconnected") == 1)
    time.sleep(0.02)
    assert link.send_attempts == 1
    assert link.sent_bytes == b""


def test_input_after_close_is_not_sent_and_ai_ticket_is_dropped(make):
    session, link, events = make()
    token = session.begin_ai_turn()
    session.close()
    session.send_keys("x")
    ticket = session.send_ai(token, "y")
    assert (ticket.result, ticket.reason) == (DROPPED, "closed")
    assert link.send_attempts == 0


def test_close_writes_nothing_even_with_input_waiting_and_can_be_repeated(make):
    session, link, events = make()
    session.send_paste("x" * 200, char_delay_ms=5)
    assert wait_until(lambda: len(link.sent_bytes) >= 1)
    session.send_paste("waiting")
    session.close()
    attempts = link.send_attempts
    session.close()
    session.close()
    time.sleep(0.03)
    assert link.send_attempts == attempts
    assert b"waiting" not in link.sent_bytes
    assert len(link.sent_bytes) < 200


def test_terminal_event_is_a_small_read_only_record():
    event = TerminalEvent("closed", "user", "x")
    assert (event.kind, event.reason, event.message) == ("closed", "user", "x")
    with pytest.raises(AttributeError):
        event.kind = "other"  # type: ignore[misc]


def test_a_hold_does_not_cut_a_human_keystroke_that_has_text_after_a_line_break(make):
    session, link, events = make()
    session.hold("log full")
    session.send_keys("abc\rdef")
    assert sent_is(link, b"abc\rdef")
    time.sleep(0.02)
    assert events.count(KIND_INPUT_DROPPED) == 0


def test_a_failed_write_after_we_started_closing_is_not_reported_as_disconnected():
    from commandpilot.terminal.sendport import SendPort
    from commandpilot.terminal.session import make_channel
    from tests.terminal.fakes import FakeLink

    link = FakeLink()
    events: list[TerminalEvent] = []
    broken: list[bool] = []
    port = SendPort(make_channel("telnet", link, "utf-8"), events.append, on_broken=lambda: broken.append(True))
    port.start()
    token = port.begin_ai_turn()
    link.block_sends()
    ticket = port.send_ai(token, "show version")
    assert link.send_started.wait(2)  # 書いている途中
    port.close()  # こちらから閉じる
    link.send_error = OSError("closed under us")
    link.unblock()
    assert ticket.wait(2) == UNKNOWN
    port.join(2)
    assert broken == []
    assert [e for e in events if e.kind == KIND_INPUT_DROPPED and e.reason == "closed"] == []


# ---- 送った文字の受け口（端末ログが使う。REQ-15） ----


class SentRecorder:
    def __init__(self) -> None:
        self.items: list[tuple[str, str]] = []

    def __call__(self, source: str, text: str) -> None:
        self.items.append((source, text))

    def joined(self, source: str) -> str:
        return "".join(text for src, text in self.items if src == source)


def test_sent_handler_gets_only_what_was_written_with_its_source(make):
    session, link, _events = make(enter="CRLF")
    sent = SentRecorder()
    session.add_sent_handler(sent)
    session.send_keys("ls\r")
    assert sent_is(link, b"ls\r\n")
    assert wait_until(lambda: sent.items == [("keys", "ls\r\n")]), sent.items
    session.send_paste("a\nb")
    session.send_registered("c")
    assert wait_until(lambda: sent.joined("paste") == "a\r\nb" and sent.joined("registered") == "c"), sent.items
    token = session.begin_ai_turn()
    ticket = session.send_ai(token, "show version")
    assert ticket.wait(2) == SENT
    assert wait_until(lambda: sent.joined("ai") == "show version"), sent.items


def test_sent_handler_gets_a_paste_one_line_at_a_time(make):
    session, link, _events = make()
    sent = SentRecorder()
    session.add_sent_handler(sent)
    session.send_paste("one\ntwo\nthree")
    assert sent_is(link, b"one\rtwo\rthree")
    assert wait_until(lambda: [text for src, text in sent.items if src == "paste"] == ["one\r", "two\r", "three"]), sent.items


def test_sent_handler_treats_an_abort_ctrl_c_as_a_human_key(make):
    session, link, _events = make()
    sent = SentRecorder()
    session.add_sent_handler(sent)
    session.abort(True)
    assert sent_is(link, b"\x03")
    assert wait_until(lambda: sent.items == [("keys", "\x03")]), sent.items
    session.send_ctrl_c()
    assert wait_until(lambda: sent.items == [("keys", "\x03"), ("keys", "\x03")]), sent.items


def test_sent_handler_does_not_get_dropped_input(make):
    session, link, _events = make()
    sent = SentRecorder()
    session.add_sent_handler(sent)
    session.hold("log full")
    session.send_paste("x")
    session.send_registered("y")
    session.send_keys("k")  # 人の打鍵は止めない
    assert sent_is(link, b"k")
    token = session.begin_ai_turn()
    assert session.send_ai(token, "z").wait(2) == DROPPED
    time.sleep(0.02)
    assert sent.items == [("keys", "k")]


def test_sent_handler_does_not_get_an_unknown_result(make):
    session, link, events = make()
    sent = SentRecorder()
    session.add_sent_handler(sent)
    token = session.begin_ai_turn()
    link.send_error = OSError("broken pipe")
    assert session.send_ai(token, "configure terminal").wait(2) == UNKNOWN
    assert wait_until(lambda: events.count(KIND_CLOSED, "disconnected") == 1)
    assert sent.items == []


def test_a_failing_sent_handler_does_not_stop_sending(make):
    session, link, _events = make()
    good = SentRecorder()

    def bad(source: str, text: str) -> None:
        raise RuntimeError("handler broke")

    session.add_sent_handler(bad)
    session.add_sent_handler(good)
    session.send_keys("a")
    session.send_keys("b")
    assert sent_is(link, b"ab")
    assert wait_until(lambda: good.joined("keys") == "ab"), good.items


def test_sent_handler_can_be_removed_and_a_non_callable_is_refused(make):
    session, link, _events = make()
    sent = SentRecorder()
    session.add_sent_handler(sent)
    session.remove_sent_handler(sent)
    session.remove_sent_handler(sent)  # 無くても何もしない
    session.send_keys("a")
    assert sent_is(link, b"a")
    assert sent.items == []
    with pytest.raises(TypeError):
        session.add_sent_handler("not callable")  # type: ignore[arg-type]


def test_a_paste_stopped_in_the_middle_reports_only_what_was_written(make):
    session, link, _events = make()
    sent = SentRecorder()
    session.add_sent_handler(sent)
    session.send_paste("a\nb\nc", line_delay_ms=150)
    assert wait_until(lambda: sent.joined("paste") == "a\r")
    session.hold("log full")  # 次の行の前で止まる
    time.sleep(0.25)
    assert sent.joined("paste") == "a\r"
    assert link.sent_bytes == b"a\r"


def test_emit_event_reaches_event_handlers_in_order(make):
    session, _link, events = make()
    session.emit_event(TerminalEvent("terminal_log", "recovered", "m1"))
    session.emit_event(TerminalEvent("terminal_log", "low_space", "m2"))
    assert wait_until(lambda: [e.reason for e in events.of("terminal_log")] == ["recovered", "low_space"])
