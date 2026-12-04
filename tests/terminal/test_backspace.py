"""Backspace キーで送る文字の切り替え（REQ-14）：画面から来た 0x7F を、`DEL`（0x7F）か `BS`（0x08）で送る。

直すのは人の打鍵だけ。貼り付け・登録コマンド・AI の送信は直さない。SSH・Telnet・シリアルで同じ設定が効く。
"""

from __future__ import annotations

import pytest

from commandpilot.terminal.sendport import DEFAULT_BACKSPACE, check_backspace
from commandpilot.terminal.session import TelnetTarget, TerminalSession, make_channel, open_session
from tests.terminal.fakes import FakeLink, make_session, wait_until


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


def test_default_is_del(make):
    session, link, _events = make()
    assert DEFAULT_BACKSPACE == "DEL"
    assert session.backspace == "DEL"
    session.send_keys("ab\x7f")
    assert sent_is(link, b"ab\x7f")


def test_bs_sends_0x08_for_a_backspace_keystroke(make):
    session, link, _events = make(backspace="BS")
    assert session.backspace == "BS"
    session.send_keys("ab\x7f\x7fc")
    assert sent_is(link, b"ab\x08\x08c")


def test_del_leaves_0x7f_as_it_is(make):
    session, link, _events = make(backspace="DEL")
    session.send_keys("ab\x7f")
    assert sent_is(link, b"ab\x7f")


@pytest.mark.parametrize("backspace", ["DEL", "BS"])
def test_ctrl_h_is_sent_as_it_is(make, backspace: str):
    session, link, _events = make(backspace=backspace)
    session.send_keys("a\x08b")
    assert sent_is(link, b"a\x08b")


@pytest.mark.parametrize("backspace", ["DEL", "BS"])
def test_paste_registered_and_ai_are_not_rewritten(make, backspace: str):
    session, link, _events = make(backspace=backspace)
    session.send_paste("a\x7fb")
    assert sent_is(link, b"a\x7fb")
    session.send_registered("c\x7fd")
    assert sent_is(link, b"a\x7fbc\x7fd")
    token = session.begin_ai_turn()
    ticket = session.send_ai(token, "e\x7ff")
    assert ticket.wait(2) == "sent"
    assert sent_is(link, b"a\x7fbc\x7fde\x7ff")


def test_it_can_be_switched_midway(make):
    session, link, _events = make()
    session.send_keys("\x7f")
    assert sent_is(link, b"\x7f")
    session.set_backspace("BS")
    assert session.backspace == "BS"
    session.send_keys("\x7f")
    assert sent_is(link, b"\x7f\x08")
    session.set_backspace("DEL")
    session.send_keys("\x7f")
    assert sent_is(link, b"\x7f\x08\x7f")


def test_backspace_and_enter_are_fixed_together(make):
    session, link, _events = make(backspace="BS", enter="CRLF")
    session.send_keys("ab\x7f\r")
    assert sent_is(link, b"ab\x08\r\n")


@pytest.mark.parametrize("value", ["bs", "DELETE", "", "\x7f", None, 8])
def test_a_bad_value_is_value_error(make, value):
    with pytest.raises(ValueError):
        check_backspace(value)
    with pytest.raises(ValueError):
        make(backspace=value, start=False)
    session, link, _events = make(start=False)
    with pytest.raises(ValueError):
        session.set_backspace(value)
    assert session.backspace == "DEL"


def test_a_bad_value_for_open_session_fails_before_connecting():
    with pytest.raises(ValueError):
        open_session(TelnetTarget("127.0.0.1", 9), backspace="BACK")  # つなぐ前に失敗する（ポート 9 へは行かない）


@pytest.mark.parametrize("kind", ["ssh", "telnet", "serial"])
def test_the_same_setting_works_for_every_kind(make, kind: str):
    session, link, _events = make(kind=kind, backspace="BS")
    session.send_keys("x\x7f")
    assert sent_is(link, b"x\x08")
    session.set_backspace("DEL")
    session.send_keys("\x7f")
    assert sent_is(link, b"x\x08\x7f")


def test_session_constructor_takes_backspace_directly():
    link = FakeLink()
    session = TerminalSession(make_channel("serial", link), backspace="BS")
    try:
        assert session.backspace == "BS"
    finally:
        session.close()
