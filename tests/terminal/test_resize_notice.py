"""接続した後の窓の大きさの変更を、機器に知らせない設定（REQ-31。ADR-0010 決定3 の注記）。偽の SSH・Telnet サーバー（127.0.0.1）。

知らせないときも、接続したときの最初の大きさ（SSH の端末の要求・Telnet の最初の NAWS）は送る。止めるのは、接続した後に窓の大きさを
変えたときの知らせ（SSH の窓の変更・Telnet の NAWS）だけ。見えない画面の大きさは、知らせるかどうかに関係なく変わる。
"""

from __future__ import annotations

import pytest

from commandpilot.terminal.screen import ScreenModel
from commandpilot.terminal.session import SshTarget, TelnetTarget, open_session
from tests.terminal.fake_ssh_hosts import record_host_key
from tests.terminal.fake_ssh_server import PASSWORD, USERNAME, FakeSshServer
from tests.terminal.fakes import Collector, make_session, wait_until
from tests.terminal.telnet_wait import assert_only_later_text, wait_negotiated
from tests.terminal.test_session_open import DO, IAC, NAWS, OFFERS, WILL, FakeTelnetServer, naws_bytes

# ---- SSH ----


@pytest.fixture
def ssh_server():
    server = FakeSshServer()
    yield server
    server.close()


@pytest.fixture
def known_hosts(tmp_path, ssh_server):
    path = tmp_path / "known_hosts.json"
    record_host_key(path, ssh_server)
    return path


def open_ssh(ssh_server, known_hosts, **options):
    return open_session(SshTarget("127.0.0.1", USERNAME, port=ssh_server.port), password=PASSWORD, known_hosts=known_hosts,
                        size=(100, 30), **options)


def test_ssh_by_default_tells_the_server_about_a_later_resize(ssh_server, known_hosts):
    session = open_ssh(ssh_server, known_hosts)
    session.start()
    try:
        ssh_server.wait_channel()
        assert session.notify_resize is True
        session.resize(132, 43)
        assert ssh_server.wait_for(lambda: ssh_server.resizes == [(132, 43)]), ssh_server.resizes
    finally:
        session.close()


def test_ssh_without_notice_sends_the_first_size_but_not_a_later_resize(ssh_server, known_hosts):
    session = open_ssh(ssh_server, known_hosts, notify_resize=False)
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    try:
        ssh_server.wait_channel()
        assert ssh_server.pty_requests == [("xterm-256color", 100, 30)]  # 最初の大きさは、今までどおり届く
        ssh_server.send(b"login: ")
        assert wait_until(lambda: log.text == "login: ")
        session.resize(132, 43)
        session.resize(90, 20)
        ssh_server.send(b"x")  # 後から届くものがあるなら、ここまでに届いている（順番に処理される）
        assert wait_until(lambda: log.text == "login: x")
        assert ssh_server.resizes == []  # 窓の変更は送られない
        assert session.size == (90, 20)  # 大きさは覚えている
    finally:
        session.close()


# ---- Telnet ----


@pytest.fixture
def telnet_server():
    servers: list[FakeTelnetServer] = []

    def make(greeting: bytes = b"", hold_greeting: bool = False) -> FakeTelnetServer:
        server = FakeTelnetServer(greeting, hold_greeting)
        servers.append(server)
        return server

    yield make
    for server in servers:
        server.close()


def test_telnet_without_notice_sends_the_first_naws_but_not_a_later_one(telnet_server):
    server = telnet_server(OFFERS + b"login: ")
    session = open_session(TelnetTarget("127.0.0.1", server.port), size=(100, 30), notify_resize=False)
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    try:
        assert wait_until(lambda: log.text == "login: "), log.text
        before = wait_negotiated(server, 100, 30, wait_until)  # 交渉の返事が全部届いてから（最初の NAWS を含む）
        session.resize(132, 43)
        session.send_keys("x")
        assert_only_later_text(server, before, b"x", wait_until)  # 増えた分に NAWS が無く、最後に送った x が届く
        assert naws_bytes(132, 43) not in bytes(server.received)
        assert session.size == (132, 43)
    finally:
        session.close()


def test_telnet_by_default_still_sends_a_later_naws(telnet_server):
    server = telnet_server(OFFERS + b"login: ")
    session = open_session(TelnetTarget("127.0.0.1", server.port), size=(100, 30))
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    try:
        assert wait_until(lambda: log.text == "login: "), log.text
        before = wait_negotiated(server, 100, 30, wait_until)
        session.resize(132, 43)
        assert wait_until(lambda: naws_bytes(132, 43) in bytes(server.received)[len(before):]), (
            f"後の NAWS が届かない: 受信の末尾 {bytes(server.received)[-40:]!r}")
    finally:
        session.close()


def test_telnet_without_notice_a_size_set_before_naws_is_agreed_goes_out_as_the_first_naws(telnet_server):
    """NAWS がまだ成り立っていないうちに変えた大きさは、あとの最初の NAWS に入る（知らせない設定でも、最初の NAWS は送る）。"""
    server = telnet_server(IAC + DO + NAWS, hold_greeting=True)
    session = open_session(TelnetTarget("127.0.0.1", server.port), notify_resize=False)
    session.start()
    try:
        session.resize(90, 40)
        assert bytes(server.received) == b""
        server.release()
        assert wait_until(lambda: bytes(server.received) == IAC + WILL + NAWS + naws_bytes(90, 40)), bytes(server.received)
    finally:
        session.close()


# ---- 見えない画面と、偽のリンク ----


@pytest.mark.parametrize("kind", ["ssh", "telnet"])
@pytest.mark.parametrize("notify", [True, False])
def test_the_hidden_screen_follows_the_size_whether_or_not_the_machine_is_told(kind: str, notify: bool):
    session, link, _events = make_session(kind=kind, notify_resize=notify)
    screen = ScreenModel(*session.size)
    session.add_resize_handler(screen.resize)
    try:
        session.resize(132, 43)
        assert session.size == (132, 43)
        assert screen.size == (132, 43)  # 知らせるかどうかに関係なく、画面の窓に合わせる
    finally:
        session.close()
        screen.close()


def test_a_fake_ssh_link_gets_the_resize_only_when_the_machine_is_told():
    session, link, _events = make_session(kind="ssh", notify_resize=False)
    session.resize(100, 30)
    assert link.resizes == []
    session.close()
    session, link, _events = make_session(kind="ssh")
    session.resize(100, 30)
    assert link.resizes == [(100, 30)]
    session.close()


def test_a_fake_telnet_link_is_told_to_remember_only_when_the_machine_is_not_told():
    session, link, _events = make_session(kind="telnet", notify_resize=False)
    session.resize(100, 30)
    assert link.resizes == [] and link.silent_resizes == [(100, 30)]
    session.close()
    session, link, _events = make_session(kind="telnet")
    session.resize(100, 30)
    assert link.resizes == [(100, 30)] and link.silent_resizes == []
    session.close()
