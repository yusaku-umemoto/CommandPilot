"""Telnet のリンク（REQ-55。ADR-0058 決定3）。

`socket.socketpair()` の片方を `TelnetLink` で包み、もう片方を機器の代わりにして、受け取りの決まりと書くものを
確かめる。機器の申し出への返事は、REQ-55 より前に使っていた `telnetlib` の既定と同じ（`DO`・`DONT` に `WONT`、
`WILL`・`WONT` に `DONT`。判断の記録 1）。値はすべて架空。
"""

import select
import socket
import time

import pytest

from commandpilot.terminal.link import LinkClosed, TelnetLink
from commandpilot.terminal.link import telnet
from commandpilot.terminal.link.hostkey import CONNECT_TIMEOUT

IAC, DONT, DO, WONT, WILL = b"\xff", b"\xfe", b"\xfd", b"\xfc", b"\xfb"
SB, SE, NOP, GA, BRK = b"\xfa", b"\xf0", b"\xf1", b"\xf9", b"\xf3"
ECHO, SGA, TTYPE = b"\x01", b"\x03", b"\x18"


@pytest.fixture
def pair():
    left, right = socket.socketpair()
    link = TelnetLink(left)
    yield link, right
    link.close()
    right.close()


def feed(link, peer, data):
    """機器の代わりに `data` を送り、届いたのを待ってから1回だけ `recv` する。"""
    peer.sendall(data)
    select.select([link.sock], [], [], 2)
    return link.recv()


def peer_received(peer, *, expect=True):
    """機器の側に届いたバイト列（何も届かないことを確かめるときは少し待ってから見る）。"""
    if expect:
        select.select([peer], [], [], 2)
    else:
        time.sleep(0.1)
    peer.setblocking(False)
    chunks = []
    try:
        while True:
            data = peer.recv(4096)
            if not data:
                break
            chunks.append(data)
    except BlockingIOError:
        pass
    finally:
        peer.setblocking(True)
    return b"".join(chunks)


def test_constants():
    assert (telnet.IAC, telnet.DONT, telnet.DO, telnet.WONT, telnet.WILL) == (IAC, DONT, DO, WONT, WILL)
    assert (telnet.SB, telnet.SE, telnet.BRK) == (SB, SE, BRK)


# ---- 申し出への返事 ----


@pytest.mark.parametrize(("command", "reply"), [(DO, WONT), (WILL, DONT), (DONT, WONT), (WONT, DONT)],
                         ids=["DO", "WILL", "DONT", "WONT"])
def test_negotiation_is_refused(pair, command, reply):
    link, peer = pair
    assert feed(link, peer, b"a" + IAC + command + ECHO + b"b") == b"ab"
    assert peer_received(peer) == IAC + reply + ECHO


def test_several_negotiations_in_one_read(pair):
    link, peer = pair
    data = IAC + DO + TTYPE + IAC + WILL + ECHO + IAC + WILL + SGA + b"Username: "
    assert feed(link, peer, data) == b"Username: "
    assert peer_received(peer) == IAC + WONT + TTYPE + IAC + DONT + ECHO + IAC + DONT + SGA


# ---- データの決まり ----


def test_doubled_iac_is_one_data_byte(pair):
    link, peer = pair
    assert feed(link, peer, b"a" + IAC + IAC + b"b") == b"a\xffb"
    assert peer_received(peer, expect=False) == b""


def test_subnegotiation_is_dropped(pair):
    link, peer = pair
    assert feed(link, peer, b"a" + IAC + SB + TTYPE + b"\x01xyz" + IAC + SE + b"b") == b"ab"
    assert peer_received(peer, expect=False) == b""


def test_doubled_iac_inside_subnegotiation_does_not_end_it(pair):
    link, peer = pair
    assert feed(link, peer, b"a" + IAC + SB + TTYPE + IAC + IAC + b"in" + IAC + SE + b"b") == b"ab"


def test_other_commands_are_dropped(pair):
    link, peer = pair
    assert feed(link, peer, b"a" + IAC + NOP + b"b" + IAC + GA + b"c") == b"abc"
    assert peer_received(peer, expect=False) == b""


def test_nul_and_dc1_are_dropped(pair):
    link, peer = pair
    assert feed(link, peer, b"line\r\x00next\x11\r\n") == b"line\rnext\r\n"


# ---- 読みの切れ目で割れた IAC の列 ----


def test_split_after_iac(pair):
    link, peer = pair
    started = time.monotonic()
    assert feed(link, peer, b"ab" + IAC) == b"ab"
    assert time.monotonic() - started < 1.0
    assert feed(link, peer, IAC + b"c") == b"\xffc"
    assert feed(link, peer, IAC) == b""
    assert feed(link, peer, NOP + b"d") == b"d"


def test_split_after_negotiation_command(pair):
    link, peer = pair
    assert feed(link, peer, b"x" + IAC + DO) == b"x"
    assert peer_received(peer, expect=False) == b""
    assert feed(link, peer, TTYPE + b"y") == b"y"
    assert peer_received(peer) == IAC + WONT + TTYPE


def test_split_inside_subnegotiation(pair):
    link, peer = pair
    assert feed(link, peer, b"a" + IAC + SB + TTYPE + b"in") == b"a"
    assert feed(link, peer, b"side" + IAC) == b""
    assert feed(link, peer, IAC + b"more") == b""  # SB の中の IAC IAC で SB を終えない
    assert feed(link, peer, IAC + SE + b"b") == b"b"


# ---- 書くもの ----


def test_send_doubles_iac(pair):
    link, peer = pair
    link.send(b"a\xffb\r")
    assert peer_received(peer) == b"a\xff\xffb\r"


def test_send_break_writes_iac_brk(pair):
    link, peer = pair
    link.send_break()
    assert peer_received(peer) == IAC + BRK


def test_writes_only_what_was_given_and_refusals(pair):
    link, peer = pair
    assert peer_received(peer, expect=False) == b""
    assert feed(link, peer, b"Username: ") == b"Username: "
    assert link.recv() == b""
    assert peer_received(peer, expect=False) == b""
    feed(link, peer, IAC + WILL + ECHO)
    link.send(b"testuser\r")
    assert peer_received(peer) == IAC + DONT + ECHO + b"testuser\r"


# ---- 切断 ----


def test_peer_close_returns_data_then_link_closed(pair):
    link, peer = pair
    peer.sendall(b"bye\r\n")
    peer.shutdown(socket.SHUT_WR)
    select.select([link.sock], [], [], 2)
    time.sleep(0.05)
    assert link.recv() == b"bye\r\n"
    with pytest.raises(LinkClosed):
        link.recv()
    assert not link.is_alive()


def test_refusal_that_cannot_be_sent_is_a_disconnect(pair):
    """申し出を断る返事を送れなければ切れたとみなす（届いた分を返した後で `LinkClosed`）。"""
    link, peer = pair
    link.sock.shutdown(socket.SHUT_WR)  # 書けなくする
    assert feed(link, peer, b"a" + IAC + DO + ECHO + b"b") == b"ab"
    assert not link.is_alive()
    with pytest.raises(LinkClosed):
        link.recv()


def test_close_is_quiet_and_repeatable(pair):
    link, peer = pair
    link.close()
    link.close()
    assert not link.is_alive()
    with pytest.raises(LinkClosed):
        link.recv()
    with pytest.raises(LinkClosed):
        link.send(b"x")
    assert peer_received(peer) == b""


# ---- 開く ----


@pytest.fixture
def listener():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    yield server
    server.close()


def test_open_writes_nothing_and_sets_keepalive(listener):
    link = TelnetLink.open("127.0.0.1", listener.getsockname()[1])
    peer, _ = listener.accept()
    try:
        assert link.sock.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE) != 0
        assert link.sock.gettimeout() == CONNECT_TIMEOUT
        assert link.recv() == b""
        assert link.is_alive()
        assert peer_received(peer, expect=False) == b""
    finally:
        link.close()
        peer.close()


def test_open_refused_raises_os_error():
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    with pytest.raises(OSError):
        TelnetLink.open("127.0.0.1", port)
