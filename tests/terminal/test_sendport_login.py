"""送信の口のログインの口（SendPort.send_login。REQ-23）。偽のリンクの記録で、何がどの順で書かれたかを確かめる。値はすべて架空。"""

from __future__ import annotations

import pytest

from commandpilot.terminal.sendport import (
    DROPPED,
    KIND_INPUT_DROPPED,
    LOGIN,
    SENT,
    WHAT_ENABLE,
    WHAT_PASSWORD,
    WHAT_USERNAME,
)
from tests.terminal.fakes import make_session, wait_until

SECRET = "Fake-Pw-9z!"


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


def sent_log(session):
    """送った文字の受け口に渡ったものを、(出どころ, 渡された文字) の並びで集める。"""
    items: list[tuple[str, str]] = []
    session.add_sent_handler(lambda source, text: items.append((source, text)))
    return items


@pytest.mark.parametrize("enter, tail", [("CR", b"\r"), ("LF", b"\n"), ("CRLF", b"\r\n")])
def test_the_enter_newline_is_added_and_the_text_is_written_in_one_go(make, enter: str, tail: bytes):
    session, link, _events = make(enter=enter)
    ticket = session.send_login(SECRET, WHAT_PASSWORD)
    assert ticket.wait(2) == SENT
    assert link.sent_bytes == SECRET.encode() + tail
    assert len(link.sent) == 1  # 途中で止めない


def test_the_sent_handler_gets_only_the_name_of_what_was_sent(make):
    session, link, _events = make()
    items = sent_log(session)
    for text, what in (("admin", WHAT_USERNAME), (SECRET, WHAT_PASSWORD), ("Fake-En-4q#", WHAT_ENABLE)):
        assert session.send_login(text, what).wait(2) == SENT
    assert wait_until(lambda: len(items) == 3)
    assert items == [(LOGIN, "username"), (LOGIN, "password"), (LOGIN, "enable")]
    assert all(SECRET not in text and "admin" not in text for _source, text in items)


def test_an_unknown_name_is_refused(make):
    session, link, _events = make()
    with pytest.raises(ValueError):
        session.send_login(SECRET, "something")
    assert link.sent_bytes == b""


@pytest.mark.parametrize("what", [WHAT_USERNAME, WHAT_ENABLE])
def test_an_empty_text_is_dropped(make, what):
    session, link, _events = make()
    ticket = session.send_login("", what)
    assert ticket.result == DROPPED and link.sent_bytes == b""


def test_an_empty_login_password_sends_only_the_enter(make):
    # パスワードなし（Enter だけでログインする機器。決定者 2026-12-09）
    session, link, _events = make()
    ticket = session.send_login("", WHAT_PASSWORD)
    assert ticket.wait(2) == SENT
    assert wait_until(lambda: link.sent_bytes == b"\r")


def test_hold_drops_it_and_the_notice_has_no_secret_and_no_length(make):
    session, link, events = make()
    session.hold("test")
    ticket = session.send_login(SECRET, WHAT_PASSWORD)
    assert ticket.wait(2) == DROPPED and ticket.reason == "held"
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED) == 1)
    message = events.of(KIND_INPUT_DROPPED)[0].message
    assert SECRET not in message and str(len(SECRET)) not in message and "文字を破棄した" not in message
    assert "自動ログインの送信は送っていません" in message
    assert link.sent_bytes == b""


def test_the_ai_turn_drops_it_in_the_same_way(make):
    session, link, events = make()
    session.begin_ai_turn()
    ticket = session.send_login(SECRET, WHAT_PASSWORD)
    assert ticket.wait(2) == DROPPED and ticket.reason == "ai_turn"
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED) == 1)
    message = events.of(KIND_INPUT_DROPPED)[0].message
    assert SECRET not in message and str(len(SECRET)) not in message
    assert link.sent_bytes == b""


def test_a_character_the_encoding_cannot_make_is_dropped_without_the_text(make):
    session, link, events = make(encoding="shift_jis")
    ticket = session.send_login("pw😀", WHAT_PASSWORD)
    assert ticket.wait(2) == DROPPED and ticket.reason == "encode"
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED) == 1)
    assert "😀" not in events.of(KIND_INPUT_DROPPED)[0].message and "pw" not in events.of(KIND_INPUT_DROPPED)[0].message
    assert link.sent_bytes == b""


def test_after_close_it_is_dropped(make):
    session, link, _events = make()
    session.close()
    ticket = session.send_login(SECRET, WHAT_PASSWORD)
    assert ticket.wait(2) == DROPPED and ticket.reason == "closed"
    assert link.sent_bytes == b""


def test_a_login_item_queued_before_a_hold_is_not_written_after_it(make):
    session, link, _events = make()
    link.block_sends()
    session.send_keys("a")  # 書いている途中で止まる
    assert link.send_started.wait(2)
    ticket = session.send_login(SECRET, WHAT_PASSWORD)  # 待ち行列に入る
    session.hold("test")
    link.unblock()
    assert ticket.wait(2) == DROPPED and ticket.reason == "held"
    assert SECRET.encode() not in link.sent_bytes


def test_the_priority_abort_does_not_cut_a_login_write_in_half(make):
    session, link, _events = make()
    ticket = session.send_login(SECRET, WHAT_PASSWORD)
    session.abort(True)
    ticket.wait(2)
    written = link.sent_bytes
    # 書き始めたら最後まで書く（半端な秘密を機器に残さない）。書かなかったなら、秘密の一部も書かれていない
    assert SECRET.encode()[:3] not in written or SECRET.encode() + b"\r" in written


# ---- 待ちを諦めたときの取り下げ（結果不明を送れなかったとは扱わない） ----


def test_a_login_item_that_has_not_started_can_be_withdrawn_and_is_never_written_later(make):
    from commandpilot.terminal.sendport import DROP_WITHDRAWN

    session, link, _events = make()
    session.send_paste("a\nb\nc\nd\n", line_delay_ms=300)  # 列の先頭で時間がかかる項目
    ticket = session.send_login(SECRET, WHAT_PASSWORD)
    assert ticket.wait(0.1) is None  # まだ結果が決まらない（前の項目の後ろで待っている）
    assert session.withdraw_login(ticket) is True
    assert ticket.result == DROPPED and ticket.reason == DROP_WITHDRAWN
    assert wait_until(lambda: b"d" in link.sent_bytes, 5)  # 前の項目は最後まで書かれる
    assert not wait_until(lambda: SECRET.encode() in link.sent_bytes, 0.5)  # 取り下げた秘密は、あとからも書かれない
    assert ticket.result == DROPPED


def test_withdrawing_after_it_was_written_or_with_an_unknown_ticket_does_nothing(make):
    from commandpilot.terminal.sendport import SendTicket

    session, link, _events = make()
    ticket = session.send_login(SECRET, WHAT_PASSWORD)
    assert ticket.wait(2) == SENT
    assert session.withdraw_login(ticket) is False and ticket.result == SENT  # 書いた後は取り下げられない
    assert session.withdraw_login(SendTicket()) is False
    assert link.sent_bytes.count(SECRET.encode()) == 1


def test_withdrawing_an_item_that_was_taken_out_but_not_started_is_not_written(make):
    """列から取り出された後・書き始める前に取り下げても、書かない。"""
    from commandpilot.terminal.sendport import DROP_WITHDRAWN

    session, link, _events = make(start=False)  # 送りのスレッドを始めない：列に入れるだけ
    ticket = session.send_login(SECRET, WHAT_PASSWORD)
    assert session.withdraw_login(ticket) is True and ticket.reason == DROP_WITHDRAWN
    session.start()
    assert not wait_until(lambda: SECRET.encode() in link.sent_bytes, 0.3)
