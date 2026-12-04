"""リンクを包んだチャネルと、SSH・シリアルのリンクの読みの決まり（REQ-55。ADR-0058）。

チャネルは偽のリンクで確かめる。値はすべて架空。
"""

import socket

import pytest

from commandpilot.terminal.link import LinkChannel, LinkClosed, SerialLink, SshLink, TelnetLink
from commandpilot.terminal.errors import ChannelClosed, NotSupported
from tests.vendor.convoypilot_link.helpers import read_until_closed


class FakeLink:
    """`chunks` を1回の `recv` に1つずつ返す（例外なら投げる。尽きたら `b""`）。"""

    def __init__(self, chunks=(), *, send_error=None, break_error=None):
        self.chunks = list(chunks)
        self.sent = []
        self.breaks = 0
        self.close_calls = 0
        self.send_error = send_error
        self.break_error = break_error

    def recv(self):
        if not self.chunks:
            return b""
        item = self.chunks.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def send(self, data):
        if self.send_error is not None:
            raise self.send_error
        self.sent.append(data)

    def send_break(self):
        if self.break_error is not None:
            raise self.break_error
        self.breaks += 1

    def is_alive(self):
        return True

    def close(self):
        self.close_calls += 1


def test_kind_is_checked():
    with pytest.raises(ValueError):
        LinkChannel("scp", FakeLink(), "utf-8")


def test_link_is_exposed():
    link = FakeLink()
    channel = LinkChannel("telnet", link, "utf-8")
    assert channel.link is link
    assert channel.kind == "telnet"


def test_multibyte_character_split_across_reads():
    """「あ」の UTF-8 の3バイトが2回の `recv` に割れても1文字で読める（今までは切れ目で捨てていた）。"""
    channel = LinkChannel("ssh", FakeLink([b"x\xe3\x81", b"\x82y"]), "utf-8")
    assert channel.read() == "x"
    assert channel.read() == "あy"


def test_undecodable_bytes_are_dropped():
    channel = LinkChannel("serial", FakeLink([b"a\xffb\xfe\r\n"]), "utf-8")
    assert channel.read() == "ab\r\n"


def test_pending_comes_first():
    channel = LinkChannel("telnet", FakeLink([b"TEST-SW01#"]), "utf-8")
    channel.push_pending("User Access Verification\r\n")
    channel.push_pending("")
    assert channel.read() == "User Access Verification\r\nTEST-SW01#"
    assert channel.read() == ""


def test_link_closed_after_data_returns_data_then_channel_closed():
    channel = LinkChannel("telnet", FakeLink([b"bye\r\n", LinkClosed("test")]), "utf-8")
    assert channel.read() == "bye\r\n"
    with pytest.raises(ChannelClosed):
        channel.read()
    assert not channel.is_alive()
    with pytest.raises(ChannelClosed):
        channel.read()


def test_link_closed_returns_pending_first():
    channel = LinkChannel("serial", FakeLink([LinkClosed("test")]), "utf-8")
    channel.push_pending("Password: ")
    assert channel.read() == "Password: "
    with pytest.raises(ChannelClosed):
        channel.read()


@pytest.mark.parametrize("error", [OSError("test"), EOFError()])
def test_other_link_errors_are_channel_closed(error):
    channel = LinkChannel("ssh", FakeLink([error]), "utf-8")
    with pytest.raises(ChannelClosed):
        channel.read()


def test_write_encodes_and_maps_errors():
    link = FakeLink()
    channel = LinkChannel("telnet", link, "utf-8")
    channel.write("show clock\r")
    assert link.sent == [b"show clock\r"]
    for error in (OSError("test"), LinkClosed("test"), EOFError()):
        with pytest.raises(ChannelClosed):
            LinkChannel("telnet", FakeLink(send_error=error), "utf-8").write("x")


def test_after_close():
    link = FakeLink([b"late"])
    channel = LinkChannel("telnet", link, "utf-8")
    channel.close()
    channel.close()
    assert link.close_calls == 1
    assert not channel.is_alive()
    with pytest.raises(ChannelClosed):
        channel.read()
    with pytest.raises(ChannelClosed):
        channel.write("x")
    with pytest.raises(ChannelClosed):
        channel.send_break()
    assert link.sent == [] and link.breaks == 0


def test_after_close_ssh_send_break_is_channel_closed():
    channel = LinkChannel("ssh", FakeLink(), "utf-8")
    with pytest.raises(NotSupported):
        channel.send_break()
    channel.close()
    with pytest.raises(ChannelClosed):
        channel.send_break()


def test_send_break_uses_the_link():
    link = FakeLink()
    LinkChannel("serial", link, "utf-8").send_break()
    assert link.breaks == 1
    with pytest.raises(ChannelClosed):
        LinkChannel("telnet", FakeLink(break_error=OSError("test")), "utf-8").send_break()


# ---- SSH のリンクの読み（偽の paramiko のチャネル） ----


class FakeTransport:
    def __init__(self, active=True):
        self.active = active

    def is_active(self):
        return self.active


class FakeParamikoChannel:
    def __init__(self, chunks=(), *, eof_received=False):
        self.chunks = list(chunks)
        self.closed = False
        self.eof_received = eof_received
        self.transport = FakeTransport()
        self.sent = []

    def recv_ready(self):
        return bool(self.chunks)

    def recv(self, size):
        return self.chunks.pop(0)

    def get_transport(self):
        return self.transport

    def sendall(self, data):
        self.sent.append(data)

    def close(self):
        self.closed = True


class FakeClient:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_ssh_zero_byte_read_returns_earlier_data_then_link_closed():
    """0バイトの受信の前に読んだ分を返し、次の `recv` で `LinkClosed`（今までは先に読んだ分も捨てていた）。"""
    link = SshLink(FakeClient(), FakeParamikoChannel([b"bye\r\n", b""]))
    assert link.recv() == b"bye\r\n"
    assert not link.is_alive()
    with pytest.raises(LinkClosed):
        link.recv()


def test_ssh_nothing_ready_and_alive_returns_empty():
    link = SshLink(FakeClient(), FakeParamikoChannel())
    assert link.recv() == b""
    assert link.is_alive()


def test_ssh_eof_only_is_link_closed():
    channel = FakeParamikoChannel([b"last"], eof_received=True)
    link = SshLink(FakeClient(), channel)
    assert link.recv() == b"last"
    with pytest.raises(LinkClosed):
        link.recv()


def test_ssh_transport_down_is_link_closed():
    channel = FakeParamikoChannel()
    channel.transport.active = False
    with pytest.raises(LinkClosed):
        SshLink(FakeClient(), channel).recv()


def test_ssh_close_is_quiet_and_repeatable():
    client, channel = FakeClient(), FakeParamikoChannel()
    link = SshLink(client, channel)
    link.close()
    link.close()
    assert client.closed and channel.closed and channel.sent == []
    assert not link.is_alive()
    with pytest.raises(NotSupported):
        link.send_break()


# ---- シリアルのリンクの読み（偽のポート） ----


class FakeSerialPort:
    """`in_waiting` は残りがあれば1、`read` は `chunks` を1つずつ返す（尽きたら `b""`）。"""

    def __init__(self, chunks=()):
        self.chunks = list(chunks)
        self.is_open = True
        self.written = []

    @property
    def in_waiting(self):
        return 1 if self.chunks else 0

    def read(self, size):
        return self.chunks.pop(0) if self.chunks else b""

    def write(self, data):
        self.written.append(data)

    def flush(self):
        pass

    def close(self):
        self.is_open = False


def test_serial_zero_byte_read_returns_earlier_data_then_link_closed():
    """届いていると言いながら0バイトだったら切れた印。先に読んだ分を返し、次の `recv` で `LinkClosed`。"""
    link = SerialLink(FakeSerialPort([b"la", b"st", b""]))
    assert link.recv() == b"last"
    assert not link.is_alive()
    with pytest.raises(LinkClosed):
        link.recv()


def test_serial_zero_byte_read_without_data_is_link_closed():
    link = SerialLink(FakeSerialPort([b""]))
    with pytest.raises(LinkClosed):
        link.recv()
    assert not link.is_alive()


def test_serial_zero_byte_read_through_channel():
    channel = LinkChannel("serial", SerialLink(FakeSerialPort([b"last", b""])), "utf-8")
    assert channel.read() == "last"
    assert not channel.is_alive()
    with pytest.raises(ChannelClosed):
        channel.read()


def test_serial_nothing_waiting_returns_empty():
    port = FakeSerialPort()
    link = SerialLink(port)
    assert link.recv() == b""
    assert link.is_alive()
    assert port.written == []


# ---- 相手が閉じたとき（127.0.0.1） ----


@pytest.fixture
def listener():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    yield server
    server.close()


def test_serial_socket_peer_close_returns_data_then_channel_closed(listener):
    """`socket://` のシリアルの相手が閉じたら、届いていた分を返した後で `ChannelClosed`。"""
    link = SerialLink.open(f"socket://127.0.0.1:{listener.getsockname()[1]}", 9600)
    peer, _ = listener.accept()
    channel = LinkChannel("serial", link, "utf-8")
    try:
        assert channel.read() == ""
        assert channel.is_alive()
        peer.sendall("TEST-SW01>あ".encode())
        peer.close()
        assert read_until_closed(channel) == "TEST-SW01>あ"
        assert not channel.is_alive()
        with pytest.raises(ChannelClosed):
            channel.read()
    finally:
        channel.close()


def test_telnet_peer_close_returns_data_then_channel_closed(listener):
    link = TelnetLink.open("127.0.0.1", listener.getsockname()[1])
    peer, _ = listener.accept()
    channel = LinkChannel("telnet", link, "utf-8")
    try:
        peer.sendall(b"TEST-SW01#")
        peer.close()
        assert read_until_closed(channel) == "TEST-SW01#"
        with pytest.raises(ChannelClosed):
            channel.read()
    finally:
        channel.close()
