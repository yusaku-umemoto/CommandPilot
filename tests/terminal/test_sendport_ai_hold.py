"""送信の口の「AI だけを止める口」（REQ-31）：人が端末ログを一時停止している間、AI の送信だけを断る。

AI の送信は理由 ``log_paused``（端末ログを一時停止している）で断られ、捨てた知らせが出る。人の打鍵・貼り付け・登録コマンドは止めない。
列に入っていた AI の分は、書き始める前に捨てる。外すと、また送れる。
"""

from __future__ import annotations

import time

import pytest

from commandpilot.terminal.sendport import (
    DROP_LOG_PAUSED,
    DROPPED,
    KIND_HOLD,
    KIND_INPUT_DROPPED,
    LOG_PAUSED_MESSAGE,
    SENT,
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


def test_an_ai_send_is_refused_as_log_paused_and_a_dropped_notice_says_why(make):
    session, link, events = make()
    token = session.begin_ai_turn()
    hold = session.hold_ai("端末ログを一時停止している")
    assert session.is_ai_held is True and session.is_held is False  # 全部を止める止め（hold）とは別
    ticket = session.send_ai(token, "show version")
    assert (ticket.result, ticket.reason) == (DROPPED, DROP_LOG_PAUSED) and DROP_LOG_PAUSED == "log_paused"
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, DROP_LOG_PAUSED) == 1)
    message = events.of(KIND_INPUT_DROPPED, DROP_LOG_PAUSED)[0].message
    assert message.startswith(LOG_PAUSED_MESSAGE) and "再開すると送信できます" in message  # 黙って止まらない（ADR-0013 決定3）
    assert "show version" not in message  # 送ろうとした文字は事件に入れない
    time.sleep(0.02)
    assert link.sent_bytes == b""
    assert session.release_ai(hold) is True


def test_a_human_keys_a_paste_and_a_registered_command_are_not_stopped(make):
    session, link, events = make()
    session.hold_ai("paused")
    session.send_keys("k")
    session.send_paste("p")
    session.send_registered("r")
    assert sent_is(link, b"kpr"), link.sent_bytes
    assert events.count(KIND_INPUT_DROPPED) == 0


def test_the_login_send_is_not_stopped(make):
    session, link, _events = make()
    session.hold_ai("paused")
    ticket = session.send_login("user", "username")
    assert ticket.wait(2) == SENT
    assert sent_is(link, b"user\r")


def test_ctrl_c_still_goes_out(make):
    session, link, _events = make()
    session.hold_ai("paused")
    session.send_ctrl_c()
    assert sent_is(link, b"\x03")


def test_releasing_lets_the_ai_send_again_and_two_holds_need_two_releases(make):
    session, link, events = make()
    token = session.begin_ai_turn()
    first = session.hold_ai("a")
    second = session.hold_ai("b")
    assert session.send_ai(token, "x").result == DROPPED
    assert session.release_ai(first) is True
    assert session.is_ai_held is True
    assert session.send_ai(token, "y").result == DROPPED  # まだ1件の止めが残っている
    assert session.release_ai(second) is True
    assert session.is_ai_held is False
    ticket = session.send_ai(token, "z\r")
    assert ticket.wait(2) == SENT and sent_is(link, b"z\r")
    assert session.release_ai(second) is False and session.release_ai(999) is False
    assert wait_until(lambda: events.count(KIND_HOLD, "on") == 2 and events.count(KIND_HOLD, "off") == 2)


def test_an_ai_item_already_in_the_queue_is_dropped_before_it_starts_writing(make):
    session, link, events = make()
    link.block_sends()
    session.send_keys("a")  # 書いている途中の項目で、列を詰まらせる（AI の番の前に、人が打つ）
    assert link.send_started.wait(2)
    token = session.begin_ai_turn()
    ticket = session.send_ai(token, "show version\r")  # 列に入る（まだ書き始めない）
    assert ticket.result is None
    session.hold_ai("paused")
    link.unblock()
    assert ticket.wait(2) == DROPPED and ticket.reason == DROP_LOG_PAUSED
    assert wait_until(lambda: events.count(KIND_INPUT_DROPPED, DROP_LOG_PAUSED) == 1)
    assert sent_is(link, b"a")  # AI の分は1バイトも書かれていない


def test_it_does_not_change_the_all_stopping_hold(make):
    """AI だけの止めを外しても、全部を止める止め（端末ログに書けない）は残る。"""
    session, link, events = make()
    token = session.begin_ai_turn()
    log_failed = session.hold("端末ログに書けない")
    paused = session.hold_ai("paused")
    session.release_ai(paused)
    assert session.is_held is True
    ticket = session.send_ai(token, "x")
    assert (ticket.result, ticket.reason) == (DROPPED, "held")
    session.release(log_failed)
    assert session.send_ai(token, "y").wait(2) == SENT
