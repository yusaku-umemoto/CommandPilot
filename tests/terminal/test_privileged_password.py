"""ログインの見張り：特権のパスワードを送るかの確認（REQ-23。ADR-0027 決定1）。値はすべて架空。

人が enable などを打って Enter を押したあと、画面の最後の行がパスワードを聞く形になったら、その Enter につき1回だけ聞く。
自動では送らない。人が「送る」を選んだときだけ、もう一度確かめてから送る。
"""

from __future__ import annotations

import pytest

from commandpilot.terminal.login_watch import (
    ANSWER_DECLINED,
    ANSWER_FAILED,
    ANSWER_SENT,
    ANSWER_STALE,
    ANSWER_UNKNOWN,
    PRIVILEGED_QUESTION,
    LoginSpec,
)
from tests.terminal.fake_login_server import FakeLoginServer
from tests.terminal.fakes import wait_until
from tests.terminal.login_rig import ENABLE_PASSWORD, LoginRig


@pytest.fixture
def rigs(tmp_path):
    made: list[LoginRig] = []
    servers: list[FakeLoginServer] = []

    def make(greeting: bytes = b"switch01> ", replies=(b"Password: ",), *, spec: LoginSpec | None = None,
             login_options: dict | None = None) -> LoginRig:
        server = FakeLoginServer(greeting, replies)
        servers.append(server)
        spec = spec or LoginSpec(credential="core", read_enable=lambda: ENABLE_PASSWORD, auto=False)
        rig = LoginRig(tmp_path, server, spec, login_options=login_options, release=False)
        made.append(rig)
        ready = greeting.decode().strip()
        assert wait_until(lambda: ready in rig.raw_text())
        return rig

    yield make
    for rig in made:
        rig.close()
    for server in servers:
        server.close()


def ask_after_enable(rig: LoginRig) -> int:
    rig.session.send_keys("enable\r")
    assert wait_until(lambda: rig.asks())
    return rig.asks()[0].ref


def test_it_asks_once_after_the_human_enter_and_sends_nothing_by_itself(rigs):
    rig = rigs()
    ask_id = ask_after_enable(rig)
    assert rig.asks()[0].message == PRIVILEGED_QUESTION == "enable パスワードを送信しますか？"
    assert rig.watch.pending_ask == ask_id
    assert not wait_until(lambda: len(rig.asks()) > 1, 0.5)  # その Enter につき1回だけ
    assert rig.lines_sent() == [b"enable"]  # 自動では送らない（答えが来るまで、打った分だけ）


def test_send_answer_sends_the_enable_password_after_checking_again(rigs):
    rig = rigs()
    ask_id = ask_after_enable(rig)
    assert rig.watch.answer(ask_id, True) == ANSWER_SENT
    assert rig.wait_lines(2)
    assert rig.lines_sent() == [b"enable", ENABLE_PASSWORD.encode()]
    assert wait_until(lambda: rig.closes())
    assert rig.watch.pending_ask is None
    rig.opened.log.wait_idle()
    sent = [r for r in rig.event_records() if r["kind"] == "login_send"]
    assert [(r["what"], r["by"], r["note"]) for r in sent] == [("enable", "human", "enable パスワードを送信した（ユーザーが選択）")]
    assert ENABLE_PASSWORD not in rig.raw_text() and ENABLE_PASSWORD not in rig.events_text()
    assert ENABLE_PASSWORD not in rig.all_event_messages()


def test_decline_sends_nothing(rigs):
    rig = rigs()
    ask_id = ask_after_enable(rig)
    assert rig.watch.answer(ask_id, False) == ANSWER_DECLINED
    assert not wait_until(lambda: len(rig.lines_sent()) > 1, 0.4)
    assert rig.closes()[0].message == "declined"
    assert rig.watch.answer(ask_id, True) == ANSWER_UNKNOWN  # もう取り出された


def test_a_non_boolean_send_value_is_a_decline(rigs):
    rig = rigs()
    ask_id = ask_after_enable(rig)
    assert rig.watch.answer(ask_id, "yes") == ANSWER_DECLINED  # 真そのものだけが「送る」
    assert rig.lines_sent() == [b"enable"]


def test_the_human_typing_another_key_closes_the_question_and_nothing_is_sent(rigs):
    rig = rigs()
    ask_id = ask_after_enable(rig)
    rig.session.send_keys("x")
    assert wait_until(lambda: rig.closes())
    assert rig.closes()[0].ref == ask_id and rig.closes()[0].message == "typed"
    assert rig.watch.pending_ask is None
    assert rig.watch.answer(ask_id, True) == ANSWER_UNKNOWN
    assert wait_until(lambda: b"x" in rig.server.received_bytes())
    assert rig.lines_sent() == [b"enable"]  # x は改行なしなので、行としては届かない
    assert ENABLE_PASSWORD.encode() not in rig.server.received_bytes()


def test_an_ai_turn_beginning_closes_the_question_and_nothing_is_sent(rigs):
    rig = rigs()
    ask_id = ask_after_enable(rig)
    rig.session.begin_ai_turn()
    assert wait_until(lambda: rig.closes())
    assert rig.closes()[0].message == "ai_turn"
    assert rig.watch.answer(ask_id, True) == ANSWER_UNKNOWN
    assert ENABLE_PASSWORD.encode() not in rig.server.received_bytes()


def test_the_ai_turn_stops_the_send_even_if_the_question_is_still_open(rigs):
    """確認の窓が開いたまま AI の番になった（取り消しの知らせがまだ届かない）場合でも、答えの確かめで止める。"""
    rig = rigs()
    ask_id = ask_after_enable(rig)
    rig.session.remove_event_handler(rig.watch.on_event)  # 取り消しの知らせが届かない（遅れた）状態を作る
    rig.session.begin_ai_turn()
    assert rig.watch.answer(ask_id, True) == ANSWER_STALE
    assert ENABLE_PASSWORD.encode() not in rig.server.received_bytes()


def test_it_does_not_ask_during_an_ai_turn(rigs):
    rig = rigs(replies=(b"",))
    rig.session.send_keys("enable\r")
    assert rig.wait_lines(1)
    rig.session.begin_ai_turn()
    rig.server.say(b"Password: ")
    assert not wait_until(lambda: rig.asks(), 0.5)


def test_it_does_not_send_when_the_last_line_is_no_longer_a_password_cue(rigs):
    rig = rigs()
    ask_id = ask_after_enable(rig)
    rig.server.say(b"\r\nswitch01# ")  # 画面が変わった
    assert wait_until(lambda: "switch01#" in rig.raw_text())
    assert rig.watch.answer(ask_id, True) == ANSWER_STALE
    assert wait_until(lambda: rig.closes())
    assert rig.closes()[-1].message == "stale"
    assert rig.lines_sent() == [b"enable"]


def test_an_old_number_is_refused_and_a_new_enter_gets_a_new_number(rigs):
    rig = rigs(replies=(b"Password: ", b"Password: "))
    first = ask_after_enable(rig)
    assert rig.watch.answer(first, False) == ANSWER_DECLINED
    rig.session.send_keys("enable\r")
    assert wait_until(lambda: len(rig.asks()) == 2)
    second = rig.asks()[1].ref
    assert second != first
    assert rig.watch.answer(first, True) == ANSWER_UNKNOWN
    assert rig.watch.answer(second, True) == ANSWER_SENT
    assert rig.wait_lines(3)
    assert rig.lines_sent()[-1] == ENABLE_PASSWORD.encode()


def test_a_declined_question_is_not_asked_again_for_the_same_enter(rigs):
    rig = rigs()
    ask_id = ask_after_enable(rig)
    rig.watch.answer(ask_id, False)
    rig.server.say(b"\r\nPassword: ")  # 同じ Enter のあとに、もう一度パスワードの形が出ても
    assert not wait_until(lambda: len(rig.asks()) > 1, 0.5)


def test_a_cue_that_was_already_on_the_screen_before_the_enter_is_not_asked(rigs):
    """人が打った Enter のあと、機器から改行が届く前の（もとからあった）パスワードの形では聞かない。"""
    rig = rigs(greeting=b"Password: ", replies=())  # 機器は何も返さない（改行も返さない）
    rig.server.release()
    rig.session.send_keys("secret-typed-by-human\r")
    assert not wait_until(lambda: rig.asks(), 0.6)


def test_a_failing_reader_gives_a_notice_without_the_exception_text(rigs):
    def broken() -> str:
        raise RuntimeError(f"keyring exploded {ENABLE_PASSWORD}")

    rig = rigs(spec=LoginSpec(credential="core", read_enable=broken, auto=False))
    ask_id = ask_after_enable(rig)
    assert rig.watch.answer(ask_id, True) == ANSWER_FAILED
    assert wait_until(lambda: rig.notices("secret_unavailable"))
    assert "exploded" not in rig.all_event_messages() and ENABLE_PASSWORD not in rig.all_event_messages()


def test_without_an_enable_password_the_question_is_never_asked(rigs):
    rig = rigs(spec=LoginSpec(credential="core", auto=False))
    rig.session.send_keys("enable\r")
    assert rig.wait_lines(1)
    assert not wait_until(lambda: rig.asks(), 0.5)
