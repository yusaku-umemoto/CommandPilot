"""REQ-87：ゲートと端末をつなぐもの（GateLink）が持つ「送った後の文字」の末尾。偽のセッションを使い、登録された受け手を試験の中から直接呼ぶ。

スレッドも時間待ちも使わないので、順番は決まっている。
"""

from __future__ import annotations

from typing import Any

from commandpilot.safety.gate.link import SINCE_SEND_CHARS, WHAT_PASSWORD, GateLink
from commandpilot.terminal.session import RECEIVER_AI


class FakeSession:
    """GateLink が呼ぶ口だけを持つ偽のセッション。"""

    kind = "ssh"
    is_closed = False

    def __init__(self) -> None:
        self.receivers: dict[str, Any] = {}
        self.sent: list[tuple[str, str]] = []

    def add_receiver(self, kind: str, fn: Any) -> None:
        self.receivers[kind] = fn

    def remove_receiver(self, kind: str) -> None:
        self.receivers.pop(kind, None)

    def send_ai(self, token: str, text: str) -> str:
        self.sent.append(("ai", text))
        return "ticket"

    def send_login_ai(self, token: str, secret: str, what: str) -> str:
        self.sent.append(("login", what))
        return "ticket"

    def send_ctrl_c(self) -> None:
        self.sent.append(("ctrl_c", ""))

    def arrive(self, text: str) -> None:
        """機器から文字が届く（受け手を直接呼ぶ）。"""
        self.receivers[RECEIVER_AI](text)


def make() -> tuple[FakeSession, GateLink]:
    session = FakeSession()
    return session, GateLink(session)


def test_characters_that_arrived_before_sending_are_not_in_the_copy():
    session, link = make()
    session.arrive("output of the previous command\r\n")
    link.send_line("ssh db01")
    _, earlier = link.open_feed_after_send()
    assert earlier == ""


def test_characters_that_arrived_after_sending_are_in_the_copy():
    session, link = make()
    session.arrive("old\r\n")
    link.send_line("ssh db01")
    session.arrive("Host key verification failed.\r\n")
    session.arrive("admin@core1:~$ ")
    _, earlier = link.open_feed_after_send()
    assert earlier == "Host key verification failed.\r\nadmin@core1:~$ "


def test_only_the_last_chars_are_kept_and_the_old_side_is_dropped():
    session, link = make()
    link.send_line("ssh db01")
    session.arrive("a" * 700)
    session.arrive("b" * 700)
    _, earlier = link.open_feed_after_send()
    assert len(earlier) == SINCE_SEND_CHARS == 1000
    assert earlier == "a" * 300 + "b" * 700


def test_characters_after_opening_go_only_to_the_feed_and_do_not_overlap_the_copy():
    session, link = make()
    link.send_line("ssh db01")
    session.arrive("before-open ")
    feed, earlier = link.open_feed_after_send()
    session.arrive("after-open")
    assert earlier == "before-open "
    assert feed.get(0) == "after-open"
    assert feed.get(0) is None


def test_sending_again_empties_the_copy():
    session, link = make()
    link.send_line("ssh db01")
    session.arrive("first")
    link.send_line("show version")
    _, earlier = link.open_feed_after_send()
    assert earlier == ""


def test_sending_characters_without_enter_also_empties_the_copy():
    session, link = make()
    link.send_line("show version")
    session.arrive(" --More-- ")
    link.send_chars(" ")
    _, earlier = link.open_feed_after_send()
    assert earlier == ""
    assert session.sent[-1] == ("ai", " ")


def test_a_reply_that_comes_right_after_sending_is_not_lost():
    session, link = make()

    def send_ai(token: str, text: str) -> str:
        session.arrive("instant reply\r\n")  # 機器が書き込み中にすぐ答える
        return "ticket"

    session.send_ai = send_ai  # type: ignore[method-assign]
    session.arrive("old")
    link.send_line("ssh db01")
    _, earlier = link.open_feed_after_send()
    assert earlier == "instant reply\r\n"


def test_sending_a_login_secret_does_not_empty_the_copy():
    session, link = make()
    link.send_line("ssh db01")
    session.arrive("password: ")
    assert link.send_login_secret(WHAT_PASSWORD, lambda: "pw-fake-123") is not None
    _, earlier = link.open_feed_after_send()
    assert earlier == "password: "


def test_a_human_interrupt_does_not_empty_the_copy():
    session, link = make()
    link.send_line("ssh db01")
    session.arrive("waiting")
    link.interrupt()
    _, earlier = link.open_feed_after_send()
    assert earlier == "waiting"


def test_the_copy_is_empty_after_close():
    session, link = make()
    link.send_line("ssh db01")
    session.arrive("something")
    link.close()
    _, earlier = link.open_feed_after_send()
    assert earlier == ""


def test_open_feed_still_works_as_before():
    session, link = make()
    feed = link.open_feed()
    session.arrive("x")
    assert feed.get(0) == "x"
