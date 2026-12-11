"""開く処理：偽の Telnet・SSH サーバー（127.0.0.1）で、開いて・打って・受けて・閉じるまで（REQ-13）。値はすべて架空。"""

from __future__ import annotations

import socket
import threading

import pytest

from commandpilot.terminal.errors import Unreachable
from commandpilot.terminal.session import (
    SerialTarget,
    SshTarget,
    TelnetTarget,
    open_session,
)
from tests.terminal.fake_ssh_hosts import record_host_key
from tests.terminal.fake_ssh_server import PASSWORD, USERNAME, FakeSshServer
from tests.terminal.fakes import Collector, EventLog, wait_until


class FakeTelnetServer:
    """1回つなぐ偽のサーバー。届いたバイトを全部覚え、決めた文を送り、接続の終わりを見る。

    `hold_greeting=True` なら、`release()` を呼ぶまで決めた文を送らない。pyserial の `socket://` は、開く最後に
    受信を捨てる（`reset_input_buffer`）ので、開く前に届いた文字は読めない（実機のシリアルでも、開く前に届いていた
    文字は捨てられる。ConvoyPilot の写しのままで、製品の動きとして受け入れた）。シリアルの試験は、開いて始めた後に
    `release()` で送らせる。
    """

    def __init__(self, greeting: bytes = b"", hold_greeting: bool = False) -> None:
        self._go = threading.Event()
        if not hold_greeting:
            self._go.set()
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(1)
        self.port: int = self._listener.getsockname()[1]
        self._greeting = greeting
        self.received = bytearray()
        self.eof = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        try:
            conn, _ = self._listener.accept()
        except OSError:
            return
        self._conn = conn
        with conn:
            conn.settimeout(5)
            if self._greeting:
                self._go.wait(5)
                conn.sendall(self._greeting)
            try:
                while True:
                    data = conn.recv(4096)
                    if not data:
                        self.eof.set()
                        return
                    self.received.extend(data)
            except OSError:
                return

    def release(self) -> None:
        """止めていた決めた文を送らせる。"""
        self._go.set()

    def drop(self) -> None:
        """サーバー側から接続を切る。"""
        self._conn.shutdown(socket.SHUT_RDWR)

    def close(self) -> None:
        self._listener.close()
        self._thread.join(timeout=5)


@pytest.fixture
def telnet_server():
    servers = []

    def make(greeting: bytes = b"", hold_greeting: bool = False) -> FakeTelnetServer:
        server = FakeTelnetServer(greeting, hold_greeting)
        servers.append(server)
        return server

    yield make
    for server in servers:
        server.close()


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# ---- Telnet ----


def test_telnet_open_type_receive_and_close(telnet_server):
    server = telnet_server("こんにちは\r\nswitch01# ".encode())
    session = open_session(TelnetTarget("127.0.0.1", server.port))
    log = Collector()
    events = EventLog()
    session.add_receiver("log", log)
    session.add_event_handler(events)
    session.start()
    try:
        assert session.kind == "telnet"
        assert wait_until(lambda: log.text == "こんにちは\r\nswitch01# "), log.text
        session.send_keys("show version\r")
        # 単独の CR は CR NUL で送る（RFC 854。2026-12-09）
        assert wait_until(lambda: bytes(server.received) == b"show version\r")
    finally:
        session.close()
    assert server.eof.wait(5)  # 閉じたら、サーバーは接続の終わりを受ける
    assert bytes(server.received) == b"show version\r"  # 閉じるときに余計なバイトを書いていない
    assert events.count("closed", "user") == 1


def test_telnet_with_shift_jis_and_crlf_enter(telnet_server):
    server = telnet_server("設定".encode("cp932"))
    session = open_session(TelnetTarget("127.0.0.1", server.port), encoding="shift_jis", enter="CRLF")
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    try:
        assert wait_until(lambda: log.text == "設定"), log.text
        session.send_keys("確認\r")
        assert wait_until(lambda: bytes(server.received) == "確認".encode("cp932") + b"\r\n")
    finally:
        session.close()


IAC, DO, WILL, WONT, SB, SE = b"\xff", b"\xfd", b"\xfb", b"\xfc", b"\xfa", b"\xf0"
ECHO, SGA, NAWS, TTYPE = b"\x01", b"\x03", b"\x1f", b"\x18"
OFFERS = IAC + WILL + ECHO + IAC + WILL + SGA + IAC + DO + SGA + IAC + DO + NAWS + IAC + DO + TTYPE + IAC + DO + b"\x22"


def naws_bytes(columns: int, rows: int) -> bytes:
    return IAC + SB + NAWS + columns.to_bytes(2, "big") + rows.to_bytes(2, "big") + IAC + SE


def test_telnet_negotiates_replies_reach_the_server_and_the_receiver_gets_only_the_greeting(telnet_server):
    """申し出への返事がサーバーへ届き、受け手には挨拶の文だけが届く。そのあと大きさを変えると NAWS が届く（REQ-14）。"""
    server = telnet_server(OFFERS + b"login: ")
    session = open_session(TelnetTarget("127.0.0.1", server.port), size=(100, 30))
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    try:
        expected = (IAC + DO + ECHO + IAC + DO + SGA + IAC + WILL + SGA + IAC + WILL + NAWS + naws_bytes(100, 30)
                    + IAC + WILL + TTYPE + IAC + WONT + b"\x22")
        assert wait_until(lambda: log.text == "login: "), log.text
        assert wait_until(lambda: bytes(server.received) == expected), bytes(server.received)
        session.resize(132, 43)
        assert wait_until(lambda: bytes(server.received) == expected + naws_bytes(132, 43)), bytes(server.received)
        assert session.size == (132, 43)
        assert log.text == "login: "
    finally:
        session.close()
    assert server.eof.wait(5)


def test_telnet_answers_the_terminal_type_as_xterm_256color(telnet_server):
    server = telnet_server(IAC + DO + TTYPE + IAC + SB + TTYPE + b"\x01" + IAC + SE)
    session = open_session(TelnetTarget("127.0.0.1", server.port))
    session.start()
    try:
        expected = IAC + WILL + TTYPE + IAC + SB + TTYPE + b"\x00xterm-256color" + IAC + SE
        assert wait_until(lambda: bytes(server.received) == expected), bytes(server.received)
    finally:
        session.close()


def test_telnet_resize_before_the_server_asks_is_sent_when_it_asks(telnet_server):
    server = telnet_server(IAC + DO + NAWS, hold_greeting=True)
    session = open_session(TelnetTarget("127.0.0.1", server.port))
    session.start()
    try:
        session.resize(90, 40)
        assert bytes(server.received) == b""
        server.release()
        assert wait_until(lambda: bytes(server.received) == IAC + WILL + NAWS + naws_bytes(90, 40)), bytes(server.received)
    finally:
        session.close()


def test_telnet_backspace_bs_reaches_the_server_as_0x08(telnet_server):
    server = telnet_server(b"$ ")
    session = open_session(TelnetTarget("127.0.0.1", server.port), backspace="BS")
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    try:
        assert wait_until(lambda: log.text == "$ ")
        session.send_keys("ab\x7f")
        assert wait_until(lambda: bytes(server.received) == b"ab\x08"), bytes(server.received)
    finally:
        session.close()


def test_telnet_backspace_default_del_reaches_the_server_as_0x7f(telnet_server):
    server = telnet_server(b"$ ")
    session = open_session(TelnetTarget("127.0.0.1", server.port))
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    try:
        assert wait_until(lambda: log.text == "$ ")
        session.send_keys("ab\x7f")
        assert wait_until(lambda: bytes(server.received) == b"ab\x7f"), bytes(server.received)
    finally:
        session.close()


def test_telnet_refused_is_unreachable():
    with pytest.raises(Unreachable) as info:
        open_session(TelnetTarget("127.0.0.1", free_port()))
    assert info.value.reason == "connect_failed"


def test_opening_returns_a_session_that_is_not_started_yet(telnet_server):
    server = telnet_server(b"early output")
    session = open_session(TelnetTarget("127.0.0.1", server.port))
    log = Collector()
    session.add_receiver("log", log)  # start の前につなぐので、最初の出力を取りこぼさない
    try:
        session.start()
        assert wait_until(lambda: log.text == "early output")
    finally:
        session.close()


def test_server_closing_the_connection_is_reported_as_disconnected(telnet_server):
    server = telnet_server(b"bye")
    session = open_session(TelnetTarget("127.0.0.1", server.port))
    events = EventLog()
    session.add_event_handler(events)
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    try:
        assert wait_until(lambda: log.text == "bye")
        server.drop()
        assert wait_until(lambda: events.count("closed", "disconnected") == 1)
    finally:
        session.close()
    assert events.count("closed") == 1


# ---- 正しくない引数は接続する前に ValueError ----


@pytest.mark.parametrize("options", [
    {"encoding": "utf8"},
    {"encoding": "latin-1"},
    {"enter": "NL"},
    {"enter": "cr"},
    {"serial_crlf": True},
    {"serial_crlf": False},
    {"size": (0, 24)},
    {"high_water": 10, "low_water": 10},
])
def test_bad_options_are_value_error_before_connecting(telnet_server, options):
    server = telnet_server()
    with pytest.raises(ValueError):
        open_session(TelnetTarget("127.0.0.1", server.port), **options)
    server.close()
    assert server.received == b""  # つながれていない（つながれていれば何も書かなくても eof になる）
    assert not server.eof.is_set()


def test_ssh_without_a_known_hosts_file_is_value_error():
    """受け入れ済みの鍵を直接渡す口は無い。ホスト鍵の記録のファイル（REQ-17）が無ければ、つなぐ前に ValueError。"""
    with pytest.raises(ValueError):
        open_session(SshTarget("127.0.0.1", USERNAME, port=free_port()), password=PASSWORD)


def test_open_session_has_no_accepted_host_key_argument():
    with pytest.raises(TypeError):
        open_session(SshTarget("127.0.0.1", USERNAME, port=free_port()), accepted_host_key=None)  # type: ignore[call-arg]


def test_serial_crlf_for_ssh_is_value_error_before_connecting(tmp_path):
    with pytest.raises(ValueError):
        open_session(SshTarget("127.0.0.1", USERNAME, port=free_port()), serial_crlf=True,
                     known_hosts=tmp_path / "known_hosts.json")


# ---- SSH ----


@pytest.fixture
def ssh_server():
    server = FakeSshServer()
    yield server
    server.close()


def ssh_target(server: FakeSshServer) -> SshTarget:
    return SshTarget("127.0.0.1", USERNAME, port=server.port)


@pytest.fixture
def known_hosts(tmp_path, ssh_server):
    path = tmp_path / "known_hosts.json"
    record_host_key(path, ssh_server)  # 人が受け入れた状態
    return path


def test_ssh_opens_with_xterm_256color_and_the_given_size_and_resize_reaches_the_server(ssh_server, known_hosts):
    session = open_session(ssh_target(ssh_server), password=PASSWORD, known_hosts=known_hosts, size=(100, 30))
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    try:
        ssh_server.wait_channel()
        assert ssh_server.pty_requests == [("xterm-256color", 100, 30)]
        assert session.kind == "ssh"
        ssh_server.send("login: ".encode())
        assert wait_until(lambda: log.text == "login: ")
        session.resize(132, 43)
        assert ssh_server.wait_for(lambda: ssh_server.resizes == [(132, 43)]), ssh_server.resizes
    finally:
        session.close()


def test_ssh_default_size_is_80_by_24(ssh_server, known_hosts):
    session = open_session(ssh_target(ssh_server), password=PASSWORD, known_hosts=known_hosts)
    try:
        ssh_server.wait_channel()
        assert ssh_server.pty_requests == [("xterm-256color", 80, 24)]
    finally:
        session.close()


# ---- シリアル（socket:// の偽の機器。127.0.0.1） ----


def test_serial_opens_and_adds_cr_before_lf_by_default(telnet_server):
    server = telnet_server(b"line1\nline2\n", hold_greeting=True)
    session = open_session(SerialTarget(f"socket://127.0.0.1:{server.port}", 9600))
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    server.release()  # 開いて始めた後に送らせる（開く最後の受信の破棄と競争しない）
    try:
        assert session.kind == "serial" and session.serial_crlf is True
        assert wait_until(lambda: log.text == "line1\r\nline2\r\n"), log.text
    finally:
        session.close()


def test_serial_that_cannot_be_opened_is_unreachable():
    with pytest.raises(Unreachable):
        open_session(SerialTarget(f"socket://127.0.0.1:{free_port()}", 9600))
