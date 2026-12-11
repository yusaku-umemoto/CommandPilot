"""バグ調査（2026-12-09）で見つかった端末の穴の回帰テスト。値はすべて架空。

- 自動ログイン：Enter で待ちを数え直す上限が無く、ログイン後に打った ssh のパスワードの問いへ保存したパスワードを送った
- 送信の口：打鍵の CRLF が CR LF LF になった・空の AI の送信が合言葉を見ずに「送れた」を返した・秘密を書く直前の確かめが無かった
- セッション：想定外の例外で読みのスレッドが黙って止まった・切断でチャネルを閉じなかった
- Telnet：SE の来ない SB が以後の出力を飲み込んだ・単独の CR を CR NUL にしていなかった
"""

from __future__ import annotations

import socket
import threading

import pytest

from commandpilot.terminal.autologin import MAX_ENTER_RESTARTS, MAX_TOTAL_SECONDS, AutoLogin
from commandpilot.terminal.link.telnet import IAC, SB, SB_ABORT_LIMIT, TelnetLink, TelnetNegotiation
from commandpilot.terminal.sendport import (
    DROP_STALE,
    DROP_TOKEN,
    DROPPED,
    KEYS,
    LOGIN,
    PASTE,
    SENT,
    WHAT_PASSWORD,
)
from commandpilot.terminal.login_watch import LoginSpec, LoginWatch
from tests.terminal.fakes import make_session, wait_until

SECRET = "Fake-Pw-9z!"


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def machine(clock: Clock) -> AutoLogin:
    return AutoLogin(can_send_username=True, can_send_password=True, clock=clock)


# ---- 自動ログイン ----


def test_human_enters_extend_the_wait_only_a_few_times():
    clock = Clock()
    login = machine(clock)
    for _ in range(MAX_ENTER_RESTARTS + 5):
        clock.now += 10
        login.human_enter()
    clock.now += 15.1
    action = login.tick()
    assert action is not None and action.kind == "notify"
    assert login.finished


def test_human_enters_never_extend_the_wait_past_the_total_limit():
    clock = Clock()
    login = machine(clock)
    clock.now += MAX_TOTAL_SECONDS - 1
    login.human_enter()
    clock.now += 1.1
    assert login.tick() is not None and login.finished


def test_a_typed_command_ends_the_auto_login_quietly():
    clock = Clock()
    login = machine(clock)
    login.human_typed()
    assert login.finished
    assert login.observe("Password:", 5) is None and login.tick() is None


@pytest.mark.parametrize("line", ["admin@192.0.2.9's password: ", "[sudo] password for admin: "])
def test_ssh_and_sudo_password_prompts_are_never_answered(line: str):
    clock = Clock()
    login = machine(clock)
    assert login.observe(line, 3) is None
    assert not login.sent_password
    assert login.observe(line, 4) is None and not login.sent_password


def test_a_device_password_cue_right_after_connecting_is_still_answered():
    login = machine(Clock())
    action = login.observe("Password: ", 1)
    assert action is not None and action.what == "password"


class _Screen:
    def snapshot(self, wait):  # 使わない（on_sent だけを確かめる）
        raise AssertionError


class _Session:
    is_ai_turn = False

    def emit_event(self, event):
        pass


def _watch() -> LoginWatch:
    spec = LoginSpec(username="admin", read_password=lambda: SECRET)
    return LoginWatch(_Session(), _Screen(), spec)


def test_keys_other_than_enter_end_the_auto_login():
    watch = _watch()
    watch.on_sent(KEYS, "\r")
    assert not watch.auto_finished
    watch.on_sent(KEYS, "s")
    assert watch.auto_finished


def test_a_paste_ends_the_auto_login():
    watch = _watch()
    watch.on_sent(PASTE, "ssh admin@192.0.2.9\r")
    assert watch.auto_finished


def test_our_own_login_send_does_not_end_the_auto_login():
    watch = _watch()
    watch.on_sent(LOGIN, "username")
    assert not watch.auto_finished


# ---- 送信の口 ----


def test_typed_crlf_becomes_one_enter_with_the_crlf_setting():
    session, link, _events = make_session(enter="CRLF")
    try:
        session.send_keys("a\r\n")
        assert wait_until(lambda: link.sent_bytes == b"a\r\n")
        session.send_keys("b\r")
        assert wait_until(lambda: link.sent_bytes == b"a\r\nb\r\n")
    finally:
        session.close()


def test_an_empty_ai_send_with_a_wrong_token_is_not_reported_as_sent():
    session, _link, _events = make_session()
    try:
        ticket = session.send_ai("wrong", "")
        assert (ticket.result, ticket.reason) == (DROPPED, DROP_TOKEN)
        token = session.begin_ai_turn()
        assert session.send_ai(token, "").result == SENT
    finally:
        session.close()


def test_a_login_send_whose_guard_fails_right_before_writing_is_not_written():
    session, link, _events = make_session()
    try:
        ticket = session.send_login(SECRET, WHAT_PASSWORD, guard=lambda: False)
        assert ticket.wait(2) == DROPPED and ticket.reason == DROP_STALE
        assert SECRET.encode() not in link.sent_bytes
        ok = session.send_login(SECRET, WHAT_PASSWORD, guard=lambda: True)
        assert ok.wait(2) == SENT
    finally:
        session.close()


def test_a_guard_that_raises_counts_as_failed():
    def broken() -> bool:
        raise RuntimeError("x")

    session, link, _events = make_session()
    try:
        ticket = session.send_login(SECRET, WHAT_PASSWORD, guard=broken)
        assert ticket.wait(2) == DROPPED
        assert link.sent_bytes == b""
    finally:
        session.close()


# ---- セッション ----


def test_an_unexpected_read_error_is_reported_as_a_disconnect_and_the_channel_is_closed():
    session, link, events = make_session(start=False)

    def broken() -> bytes:
        raise RuntimeError("unexpected")

    link.recv = broken  # type: ignore[method-assign]
    session.start()
    try:
        assert wait_until(lambda: events.count("closed", "disconnected") == 1)
        assert session.is_closed
        assert wait_until(lambda: link.close_count >= 1)
    finally:
        session.close()
    assert link.close_count == 1  # 二度閉じても、リンクを閉じるのは1回


def test_a_disconnect_seen_by_the_reader_closes_the_channel():
    session, link, events = make_session()
    try:
        link.end()
        assert wait_until(lambda: events.count("closed", "disconnected") == 1)
        assert wait_until(lambda: link.close_count == 1)
    finally:
        session.close()


def test_a_write_failure_closes_the_channel_too():
    session, link, events = make_session()
    try:
        link.send_error = OSError("broken pipe")
        session.send_keys("x")
        assert wait_until(lambda: events.count("closed", "disconnected") == 1)
        assert wait_until(lambda: link.close_count == 1)
    finally:
        session.close()


# ---- Telnet ----


@pytest.fixture
def telnet_pair():
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    links: list[TelnetLink] = []
    peers: list[socket.socket] = []

    def make(negotiation: TelnetNegotiation | None = TelnetNegotiation()):
        link = TelnetLink.open("127.0.0.1", listener.getsockname()[1], negotiation=negotiation)
        peer, _ = listener.accept()
        peer.settimeout(2)
        links.append(link)
        peers.append(peer)
        return link, peer

    yield make
    for link in links:
        link.close()
    for peer in peers:
        peer.close()
    listener.close()


def _read_all(link: TelnetLink, want: bytes) -> bytes:
    out = bytearray()
    wait_until(lambda: out.extend(link.recv()) or want in out, 3)
    return bytes(out)


def test_an_sb_without_se_does_not_swallow_the_rest_of_the_output(telnet_pair):
    link, peer = telnet_pair()
    peer.sendall(IAC + SB + b"\x18" + b"x" * (SB_ABORT_LIMIT + 10) + b"router# ")
    assert b"router# " in _read_all(link, b"router# ")


def test_a_lone_cr_is_sent_as_it_is_like_the_source(telnet_pair):  # CR NUL にはしない（実機で確かめたバイトを変えない）
    link, peer = telnet_pair()
    link.send(b"show\r")
    link.send(b"a\r\nb")
    received = bytearray()
    wait_until(lambda: received.extend(peer.recv(100)) or len(received) >= 9, 2)
    assert bytes(received) == b"show\ra\r\nb"


def test_without_negotiation_the_cr_is_sent_as_given(telnet_pair):
    link, peer = telnet_pair(None)
    link.send(b"show\r")
    assert peer.recv(100) == b"show\r"


def test_sendport_does_not_split_crlf_between_writes():
    from commandpilot.terminal.sendport import _pieces

    text = "a" * 1023 + "\r\n" + "b"
    pieces = _pieces(text, 1024)
    assert all(not (left.endswith("\r") and right.startswith("\n")) for left, right in zip(pieces, pieces[1:]))
    assert "".join(pieces) == text
    assert _pieces("ab\r\n", 1) == ["a", "b", "\r\n"]


def test_the_reader_does_not_use_plain_select_when_poll_is_available(telnet_pair):
    import select

    if not hasattr(select, "poll"):
        pytest.skip("poll が無い OS（Windows）")
    link, _peer = telnet_pair()
    assert link._poll is not None


def test_closing_twice_from_two_threads_is_safe():
    session, link, _events = make_session()
    threads = [threading.Thread(target=session.close) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert link.close_count == 1
