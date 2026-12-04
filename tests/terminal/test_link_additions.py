"""写した接続の部品に CommandPilot が足したもの（REQ-11）。

- `SshLink.open` の `term`・`width`・`height` と `SshLink.resize`（偽の SSH サーバー 127.0.0.1 で確かめる）
- `LinkChannel.read_bytes`（文字にせずバイトのまま返す）
- `usb:` 指定の形の確認（シリアル番号は ASCII の英数字と「.」「_」「-」だけ）
値はすべて架空。
"""

from __future__ import annotations

import time

import paramiko
import pytest

from commandpilot.terminal.errors import ChannelClosed
from commandpilot.terminal.link import LinkChannel, LinkClosed, SshLink
from commandpilot.terminal.link import ssh as ssh_module
from commandpilot.terminal.link import serial_device
from commandpilot.terminal.link.serial_device import normalize_serial_device, not_found_message
from tests.terminal.fake_ssh_server import PASSWORD, USERNAME, FakeSshServer


@pytest.fixture
def server():
    fake = FakeSshServer()
    yield fake
    fake.close()


def open_link(server: FakeSshServer, **kwargs) -> SshLink:
    return SshLink.open("127.0.0.1", server.port, username=USERNAME, password=PASSWORD,
                        accepted_key=server.host_key, legacy=False, **kwargs)


# ---- term・大きさ ----


def test_open_passes_term_and_size_to_the_server(server):
    link = open_link(server, term="xterm-256color", width=120, height=40)
    try:
        server.wait_channel()
        assert server.pty_requests == [("xterm-256color", 120, 40)]
    finally:
        link.close()


def test_open_without_arguments_keeps_the_source_defaults(server):
    link = open_link(server)
    try:
        server.wait_channel()
        assert server.pty_requests == [("vt100", 511, 1000)]
    finally:
        link.close()
    assert (ssh_module.SSH_TERM, ssh_module.SSH_WIDTH, ssh_module.SSH_HEIGHT) == ("vt100", 511, 1000)


# ---- resize ----


def test_resize_reaches_the_server(server):
    link = open_link(server, term="xterm-256color", width=80, height=24)
    try:
        server.wait_channel()
        link.resize(132, 43)
        assert server.wait_for(lambda: server.resizes == [(132, 43)]), server.resizes
        link.resize(100, 30)
        assert server.wait_for(lambda: server.resizes == [(132, 43), (100, 30)]), server.resizes
    finally:
        link.close()


def test_resize_after_close_does_nothing_and_does_not_raise(server):
    link = open_link(server)
    server.wait_channel()
    link.close()
    link.resize(90, 30)
    time.sleep(0.2)
    assert server.resizes == []


class BrokenChannel:
    def __init__(self, error: BaseException) -> None:
        self.error = error
        self.calls = 0

    def resize_pty(self, width, height):
        self.calls += 1
        raise self.error


@pytest.mark.parametrize("error", [OSError("gone"), EOFError(), paramiko.SSHException("closed")])
def test_resize_failure_is_not_raised(error):
    channel = BrokenChannel(error)
    link = SshLink(paramiko.SSHClient(), channel)  # type: ignore[arg-type]
    link.resize(100, 30)
    assert channel.calls == 1


def test_resize_after_the_end_was_seen_does_nothing():
    channel = BrokenChannel(OSError("gone"))
    link = SshLink(paramiko.SSHClient(), channel)  # type: ignore[arg-type]
    link._ended = True
    link.resize(100, 30)
    assert channel.calls == 0


# ---- read_bytes ----


class FakeLink:
    """`chunks` を1回の `recv` に1つずつ返す（例外なら投げる。尽きたら `b""`）。"""

    def __init__(self, chunks=()):
        self.chunks = list(chunks)

    def recv(self):
        if not self.chunks:
            return b""
        item = self.chunks.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def send(self, data):
        pass

    def send_break(self):
        pass

    def is_alive(self):
        return True

    def close(self):
        pass


def test_read_bytes_returns_bytes_cut_inside_a_multibyte_character():
    """「あ」（UTF-8 で3バイト）の途中で切れたバイトを、そのまま返す。次の読みで続きを返す。"""
    channel = LinkChannel("ssh", FakeLink([b"ok\xe3\x81", b"\x82!"]), "utf-8")
    assert channel.read_bytes() == b"ok\xe3\x81"
    assert channel.read_bytes() == b"\x82!"
    assert channel.read_bytes() == b""


def test_read_bytes_keeps_bytes_that_read_would_drop():
    channel = LinkChannel("ssh", FakeLink([b"a\xffb"]), "utf-8")
    assert channel.read_bytes() == b"a\xffb"


def test_read_bytes_returns_pending_text_first_as_bytes():
    channel = LinkChannel("ssh", FakeLink([b"\xe3\x81"]), "utf-8")
    channel.push_pending("あ>")
    assert channel.read_bytes() == "あ>".encode() + b"\xe3\x81"
    assert channel.read_bytes() == b""


def test_read_bytes_pending_uses_the_channel_encoding():
    channel = LinkChannel("serial", FakeLink(), "shift_jis")
    channel.push_pending("あ")
    assert channel.read_bytes() == "あ".encode("shift_jis")


def test_read_bytes_does_not_touch_the_decoder():
    """`read_bytes` で読んでも、文字にする部品の途中の状態は変わらない。"""
    channel = LinkChannel("ssh", FakeLink([b"\xe3\x81", b"\x82"]), "utf-8")
    channel.read_bytes()
    assert channel._decoder.getstate() == (b"", 0)


def test_read_bytes_after_close_raises_channel_closed_like_read():
    channel = LinkChannel("ssh", FakeLink([b"x"]), "utf-8")
    channel.close()
    with pytest.raises(ChannelClosed) as by_read:
        channel.read()
    with pytest.raises(ChannelClosed) as by_bytes:
        channel.read_bytes()
    assert str(by_bytes.value) == str(by_read.value)


@pytest.mark.parametrize("error", [LinkClosed("x"), OSError("x"), EOFError(), paramiko.SSHException("x")])
def test_read_bytes_after_disconnect_returns_the_rest_then_raises_like_read(error):
    def run(method):
        channel = LinkChannel("ssh", FakeLink([error]), "utf-8")
        channel.push_pending("pending")
        first = getattr(channel, method)()
        with pytest.raises(ChannelClosed) as caught:
            getattr(channel, method)()
        return first, str(caught.value)

    read_first, read_message = run("read")
    bytes_first, bytes_message = run("read_bytes")
    assert read_first == "pending" and bytes_first == b"pending"
    assert bytes_message == read_message == "接続が切れた"


@pytest.mark.parametrize("error", [LinkClosed("x"), OSError("x"), EOFError()])
def test_read_bytes_disconnect_without_pending_raises_with_the_same_message_as_read(error):
    messages = []
    for method in ("read", "read_bytes"):
        channel = LinkChannel("ssh", FakeLink([error]), "utf-8")
        with pytest.raises(ChannelClosed) as caught:
            getattr(channel, method)()
        messages.append(str(caught.value))
    assert messages[0] == messages[1] == f"接続が切れた（{type(error).__name__}）"
    assert not channel.is_alive()


def test_read_bytes_over_a_real_ssh_link_returns_the_cut_bytes(server):
    link = open_link(server, term="xterm-256color", width=80, height=24)
    channel = LinkChannel("ssh", link, "utf-8")
    try:
        server.send(b"\xe3\x81")  # 「あ」の途中
        got = b""
        deadline = time.monotonic() + 10
        while not got:
            assert time.monotonic() < deadline, "届かない"
            got = channel.read_bytes()
            time.sleep(0.01)
        assert got == b"\xe3\x81"
    finally:
        channel.close()


def test_read_bytes_over_a_real_ssh_link_raises_after_the_server_disconnects(server):
    link = open_link(server)
    channel = LinkChannel("ssh", link, "utf-8")
    try:
        server.wait_channel()
        server.disconnect()
        deadline = time.monotonic() + 10
        with pytest.raises(ChannelClosed):
            while True:
                assert time.monotonic() < deadline, "切断が届かない"
                channel.read_bytes()
                time.sleep(0.01)
        with pytest.raises(ChannelClosed):
            channel.read_bytes()
    finally:
        channel.close()


# ---- usb: 指定の形（写しに無い部品を同じ働きで書いたもの） ----


@pytest.mark.parametrize(("value", "expected"), [
    ("usb:0403:6001:EXAMPLE01", "usb:0403:6001:EXAMPLE01"),
    ("usb:0A0B:FF0C:Example01", "usb:0a0b:ff0c:Example01"),
    ("usb:0a0b:ff0c:a.b_c-1", "usb:0a0b:ff0c:a.b_c-1"),
    ("usb:0403:6001:0", "usb:0403:6001:0"),
])
def test_normalize_accepts_the_form(value, expected):
    assert normalize_serial_device(value) == expected


@pytest.mark.parametrize("value", [
    "",
    "usb:",
    "usb:0403:6001",
    "usb:0403:6001:",
    "usb:403:6001:X",
    "usb:00403:6001:X",
    "usb:0403:601:X",
    "usb:040G:6001:X",
    "usb:0403:6001:BAD NUMBER",
    "usb:0403:6001:A:B",
    "usb:0403:6001:A/B",
    "usb:0403:6001:A+B",
    "usb:0403:6001:シリアル",  # ASCII の外の文字
    "usb:0403:6001:ＡＢ",  # 全角の英字
    "usb:0403:6001:EXAMPLE01\n",  # 末尾の改行
    "usb:0403:6001:EXAMPLE01\r\n",
    "usb:0403:6001:A\x00B",
    " usb:0403:6001:X",
    "USB:0403:6001:X",
    "port:COM3",
    "socket://127.0.0.1:1",
])
def test_normalize_rejects_other_forms(value):
    assert normalize_serial_device(value) is None


# ---- ポートの一覧（REQ-18。list_serial_ports。ポートは開かず、何も送らない） ----


class _P:
    def __init__(self, device, vid=None, pid=None, serial_number=None, description="n/a"):
        self.device, self.vid, self.pid = device, vid, pid
        self.serial_number, self.description = serial_number, description


def _listing(monkeypatch, ports):
    monkeypatch.setattr(serial_device, "_comports", lambda: list(ports))


def test_list_serial_ports_is_in_device_order(monkeypatch):
    _listing(monkeypatch, [_P("COM9"), _P("COM10"), _P("COM1"), _P("COM3")])
    assert [p.device for p in serial_device.list_serial_ports()] == ["COM1", "COM10", "COM3", "COM9"]  # 文字の順（写し元の並びと同じ）


def test_a_usb_port_with_a_serial_number_gets_the_usb_spec_and_the_source_sentence(monkeypatch):
    port = _P("COM5", 0x0403, 0x6001, "EXAMPLE01", "USB Serial Port (COM5)")
    _listing(monkeypatch, [port])
    [info] = serial_device.list_serial_ports()
    assert info.spec == "usb:0403:6001:EXAMPLE01"
    assert info.guide == "usb:0403:6001:EXAMPLE01（COM5）"
    assert (info.device, info.vid, info.pid, info.serial_number, info.description) == (
        "COM5", 0x0403, 0x6001, "EXAMPLE01", "USB Serial Port (COM5)")
    # 見つからないときの案内の文（写し元）と同じ形
    assert info.guide in not_found_message("usb:0403:6001:X", [port])


def test_a_usb_port_without_a_serial_number_gets_the_port_spec_and_the_guide(monkeypatch):
    port = _P("COM6", 0x0403, 0x6001, None)
    _listing(monkeypatch, [port])
    [info] = serial_device.list_serial_ports()
    assert info.spec == "port:COM6"
    assert info.guide == "port:COM6（シリアル番号がないため usb: では指せません。port: を使ってください）"
    assert info.guide in not_found_message("usb:0403:6001:X", [port])


def test_a_usb_port_whose_serial_number_cannot_be_written_as_usb_gets_the_port_spec(monkeypatch):
    _listing(monkeypatch, [_P("COM7", 0x0403, 0x6001, "BAD NUMBER")])
    [info] = serial_device.list_serial_ports()
    assert info.spec == "port:COM7" and info.guide.startswith("port:COM7（シリアル番号がないため")


def test_a_port_that_is_not_usb_says_so(monkeypatch):
    _listing(monkeypatch, [_P("COM1", description="Communications Port (COM1)")])
    [info] = serial_device.list_serial_ports()
    assert info.spec == "port:COM1" and (info.vid, info.pid) == (None, None)
    assert info.guide == "port:COM1（USB の変換器ではないため usb: では指せません）"


def test_an_empty_list_and_an_unreadable_list(monkeypatch):
    _listing(monkeypatch, [])
    assert serial_device.list_serial_ports() == []

    def broken():
        raise OSError("no access")

    monkeypatch.setattr(serial_device, "_comports", broken)
    with pytest.raises(serial_device.SerialPortListError, match="OSError"):
        serial_device.list_serial_ports()
