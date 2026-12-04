"""送信の口の「登録コマンドの1行の口」・中止の回数・打ちかけの文字（REQ-26）。偽のリンクで、何がどの順で書かれたかを確かめる。"""

from __future__ import annotations

import time

import pytest

from commandpilot.terminal.sendport import (
    DROPPED,
    KIND_INPUT_DROPPED,
    SENT,
    UNKNOWN,
)
from commandpilot.terminal.errors import ChannelClosed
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


# ---- 1行を送る ----


@pytest.mark.parametrize("enter, expected", [("CR", b"show version\r"), ("LF", b"show version\n"), ("CRLF", b"show version\r\n")])
def test_a_line_gets_the_enter_of_the_connection_and_the_ticket_says_sent(make, enter, expected):
    session, link, _events = make(enter=enter)
    ticket = session.send_registered_line("版", "show version", session.abort_count)
    assert ticket.wait(2) == SENT
    assert link.sent_bytes == expected


def test_an_empty_line_sends_only_enter(make):
    session, link, _events = make()
    assert session.send_registered_line("版", "", session.abort_count).wait(2) == SENT
    assert link.sent_bytes == b"\r"


def test_the_name_goes_to_the_sent_handler_only_for_a_registered_line(make):
    session, _link, _events = make()
    seen: list[tuple] = []
    session.add_sent_handler(lambda *args: seen.append(args))
    session.send_keys("a")
    assert session.send_registered_line("版", "show version", session.abort_count).wait(2) == SENT
    session.send_paste("p")
    assert wait_until(lambda: len(seen) == 3)
    assert seen[0] == ("keys", "a")  # 名前の無いときは2つだけで呼ぶ
    assert seen[1] == ("registered", "show version\r", "版")
    assert seen[2] == ("paste", "p")


def test_an_old_two_argument_sent_handler_still_works_for_other_sources(make):
    session, _link, _events = make()
    seen: list[tuple[str, str]] = []
    session.add_sent_handler(lambda source, text: seen.append((source, text)))
    session.send_registered("old")  # 名前の無い、これまでの登録コマンドの口
    assert wait_until(lambda: seen == [("registered", "old")])


def test_lines_are_sent_in_order_one_by_one(make):
    session, link, _events = make()
    mark = session.abort_count
    for text in ("a", "b", "c"):
        assert session.send_registered_line("x", text, mark).wait(2) == SENT
    assert link.sent_bytes == b"a\rb\rc\r"


# ---- 断る ----


def test_an_ai_turn_drops_the_line_and_says_so(make):
    session, link, events = make()
    token = session.begin_ai_turn()
    ticket = session.send_registered_line("x", "show", session.abort_count)
    assert (ticket.result, ticket.reason) == (DROPPED, "ai_turn")
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "ai_turn") == 1)
    session.end_ai_turn(token)
    time.sleep(0.02)
    assert link.sent_bytes == b""


def test_a_hold_drops_the_line_for_example_when_the_terminal_log_cannot_be_written(make):
    session, link, events = make()
    session.hold("端末ログに書けない")
    ticket = session.send_registered_line("x", "show", session.abort_count)
    assert (ticket.result, ticket.reason) == (DROPPED, "held")
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "held") == 1)
    assert link.sent_bytes == b""


def test_a_closed_port_drops_the_line(make):
    session, link, _events = make()
    session.close()
    ticket = session.send_registered_line("x", "show", 0)
    assert (ticket.result, ticket.reason) == (DROPPED, "closed")
    assert link.sent_bytes == b""


def test_a_character_the_encoding_cannot_make_drops_the_line(make):
    session, link, events = make(encoding="shift_jis")
    ticket = session.send_registered_line("x", "show 😀", session.abort_count)
    assert (ticket.result, ticket.reason) == (DROPPED, "encode")
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, "encode") == 1)
    assert link.sent_bytes == b""


# ---- 中止の回数 ----


def test_abort_count_counts_aborts_including_a_human_ctrl_c(make):
    session, _link, _events = make()
    assert session.abort_count == 0
    session.abort(False)
    assert session.abort_count == 1
    session.send_keys("\x03")
    assert session.abort_count == 2
    session.send_ctrl_c()
    assert session.abort_count == 3


def test_a_line_asked_before_an_abort_is_not_written_after_it(make):
    session, link, events = make()
    mark = session.abort_count
    session.abort(False)
    ticket = session.send_registered_line("x", "show", mark)  # 中止より前に頼んだ（中止と同時に来た）行
    assert (ticket.result, ticket.reason) == (DROPPED, "priority")
    time.sleep(0.02)
    assert link.sent_bytes == b""
    assert events.count(KIND_INPUT_DROPPED, "priority") == 0  # 中止の側が知らせるので、行の側では出さない


def test_a_queued_line_is_dropped_by_an_abort_and_the_ticket_is_dropped(make):
    session, link, _events = make()
    link.block_sends()
    session.send_keys("k")  # これを書く途中で止める（行が列に残る）
    assert link.send_started.wait(2)
    ticket = session.send_registered_line("x", "show", session.abort_count)
    session.abort(False)
    link.unblock()
    assert ticket.wait(2) == DROPPED and ticket.reason == "priority"
    assert wait_until(lambda: link.sent_bytes == b"k")
    time.sleep(0.02)
    assert link.sent_bytes == b"k"


def test_a_line_that_has_started_is_written_to_the_end_even_if_an_abort_comes(make):
    session, link, _events = make()
    link.block_sends()
    ticket = session.send_registered_line("x", "show version", session.abort_count)
    assert link.send_started.wait(2)  # 書き始めた
    session.abort(False)  # 書いている途中の中止
    link.unblock()
    assert ticket.wait(2) == SENT
    assert link.sent_bytes == b"show version\r"


def test_a_line_asked_after_an_abort_with_the_new_mark_is_sent(make):
    session, link, _events = make()
    session.abort(False)
    assert session.send_registered_line("x", "show", session.abort_count).wait(2) == SENT
    assert link.sent_bytes == b"show\r"


def test_the_abort_that_comes_between_the_pop_and_the_write_drops_the_line(make):
    """列から取り出したあと書き始める前に、中止があった行は書かない（行が頼まれてから書き始めるまでに中止の回数が変わる）。"""
    session, link, _events = make()
    link.block_sends()
    session.send_keys("k")
    assert link.send_started.wait(2)
    mark = session.abort_count
    ticket = session.send_registered_line("x", "show", mark)
    session.abort(False)  # 行はまだ列の中。中止の回数が変わる
    link.unblock()
    assert ticket.wait(2) == DROPPED


# ---- 札の決まり：書けた量 ----


def test_a_write_failure_on_the_line_is_unknown_and_not_retried(make):
    session, link, events = make()
    link.send_error = ChannelClosed("切れた")
    ticket = session.send_registered_line("x", "show", session.abort_count)
    assert ticket.wait(2) == UNKNOWN
    link.send_error = None
    time.sleep(0.05)
    assert link.sent_bytes == b""  # 自動で送り直さない
    assert link.send_attempts == 1


def test_a_long_line_is_written_in_chunks_and_an_ai_turn_in_the_middle_makes_it_unknown(make):
    session, link, _events = make()
    # 1024 文字ずつ書く。2つ目の塊を書く前に AI の番になれば、1つ目は書けているので「結果不明」
    long_line = "a" * 3000
    link.block_sends()
    ticket = session.send_registered_line("x", long_line, session.abort_count)
    assert link.send_started.wait(2)
    session.begin_ai_turn()
    link.unblock()
    assert ticket.wait(2) == UNKNOWN and ticket.reason == "ai_turn"
    assert 0 < len(link.sent_bytes) < len(long_line)


def test_withdrawing_a_line_that_has_not_started_drops_it(make):
    session, link, _events = make()
    link.block_sends()
    session.send_keys("k")
    assert link.send_started.wait(2)
    ticket = session.send_registered_line("x", "show", session.abort_count)
    assert session.withdraw_registered(ticket) is True
    link.unblock()
    assert (ticket.result, ticket.reason) == (DROPPED, "withdrawn")
    time.sleep(0.02)
    assert link.sent_bytes == b"k"
    assert session.withdraw_registered(ticket) is False  # もう無い


def test_withdrawing_a_line_that_has_started_does_not_stop_it(make):
    session, link, _events = make()
    link.block_sends()
    ticket = session.send_registered_line("x", "show", session.abort_count)
    assert link.send_started.wait(2)
    assert session.withdraw_registered(ticket) is False
    link.unblock()
    assert ticket.wait(2) == SENT


# ---- 打ちかけの文字 ----


def typed(session, text: str) -> None:
    session.send_keys(text)


def test_typing_in_progress_is_remembered_and_cleared_by_enter(make):
    session, _link, _events = make()
    assert session.has_unsent_typing is False
    typed(session, "sho")
    assert session.has_unsent_typing is True
    typed(session, "\r")
    assert session.has_unsent_typing is False


def test_backspace_takes_typed_characters_back(make):
    session, _link, _events = make()
    typed(session, "ab")
    typed(session, "\x7f")
    assert session.has_unsent_typing is True
    typed(session, "\x7f")
    assert session.has_unsent_typing is False
    typed(session, "\x7f")  # 余分な Backspace で負にならない
    typed(session, "x")
    assert session.has_unsent_typing is True


def test_ctrl_c_clears_the_typing(make):
    session, _link, _events = make()
    typed(session, "abc")
    session.send_keys("\x03")
    assert session.has_unsent_typing is False


def test_an_arrow_key_means_typing_in_progress_until_the_next_enter(make):
    session, _link, _events = make()
    typed(session, "\x1b[A")
    assert session.has_unsent_typing is True
    typed(session, "\x7f\x7f\x7f")  # Backspace では戻らない
    assert session.has_unsent_typing is True
    typed(session, "\r")
    assert session.has_unsent_typing is False


def test_typing_that_was_dropped_by_an_ai_turn_is_not_counted(make):
    session, _link, _events = make()
    session.begin_ai_turn()
    typed(session, "abc")
    assert session.has_unsent_typing is False


def test_an_abort_without_ctrl_c_keeps_the_typing(make):
    session, _link, _events = make()
    typed(session, "abc")
    session.abort(False)
    assert session.has_unsent_typing is True
    session.abort(True)
    assert session.has_unsent_typing is False


# ---- 受け取った文字の数 ----


def test_the_session_counts_received_characters_and_newlines_after_the_receivers_have_them(make):
    seen: list[str] = []
    session, link, _events = make(start=False)
    session.add_receiver("screen_model", lambda text: seen.append(text))
    session.start()
    assert (session.received_chars, session.received_newlines) == (0, 0)
    link.feed(b"abc\r\ndef\n")
    link.feed(b"ghi\r")
    assert wait_until(lambda: session.received_chars == 13)
    assert session.received_newlines == 3 and "".join(seen) == "abc\r\ndef\nghi\r"
