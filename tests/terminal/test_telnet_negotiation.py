"""Telnet の対話の端末の交渉（REQ-14。ADR-0010 決定3）。

`socket.socketpair()` の片方を `TelnetLink` で包み、もう片方を機器の代わりにする（写した約束のテストと同じ作り）。
開く処理を通すものは 127.0.0.1 の偽のサーバーを使う。値はすべて架空。
"""

from __future__ import annotations

import re
import select
import socket
import threading

import pytest

from commandpilot.terminal.link import LinkClosed, TelnetLink, TelnetNegotiation, telnet

IAC, DONT, DO, WONT, WILL = b"\xff", b"\xfe", b"\xfd", b"\xfc", b"\xfb"
SB, SE = b"\xfa", b"\xf0"
ECHO, SGA, TTYPE, NAWS, LINEMODE = b"\x01", b"\x03", b"\x18", b"\x1f", b"\x22"
IS, SEND = b"\x00", b"\x01"
TERM = b"xterm-256color"


def naws(columns_bytes: bytes, rows_bytes: bytes) -> bytes:
    """`IAC SB NAWS <幅> <高さ> IAC SE`（値のバイトは、重ねた後のものを渡す）。"""
    return IAC + SB + NAWS + columns_bytes + rows_bytes + IAC + SE


NAWS_80X24 = naws(b"\x00\x50", b"\x00\x18")
TTYPE_IS_XTERM = IAC + SB + TTYPE + IS + TERM + IAC + SE


def new_pair(negotiation: TelnetNegotiation | None = TelnetNegotiation()):
    left, right = socket.socketpair()
    return TelnetLink(left, negotiation), right


@pytest.fixture
def pair():
    link, peer = new_pair()
    yield link, peer
    link.close()
    peer.close()


@pytest.fixture
def plain_pair():
    link, peer = new_pair(None)
    yield link, peer
    link.close()
    peer.close()


def drain(peer: socket.socket) -> bytes:
    """機器の側に届いているバイトを、待たずに全部読む（リンクの書き込みは同じ機械の中で、すぐ届いている）。"""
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


def feed(link: TelnetLink, peer: socket.socket, data: bytes) -> bytes:
    peer.sendall(data)
    select.select([link.sock], [], [], 2)
    return link.recv()


# ---- 正しい返事のバイト ----


def test_replies_for_each_offer_come_back_in_order(pair):
    link, peer = pair
    data = (IAC + WILL + ECHO + IAC + WILL + SGA + IAC + DO + SGA + IAC + DO + NAWS + IAC + DO + TTYPE
            + IAC + SB + TTYPE + SEND + IAC + SE)
    assert feed(link, peer, data) == b""
    assert drain(peer) == (IAC + DO + ECHO + IAC + DO + SGA + IAC + WILL + SGA
                           + IAC + WILL + NAWS + NAWS_80X24 + IAC + WILL + TTYPE + TTYPE_IS_XTERM)


def test_nothing_is_written_just_by_opening_or_by_data(pair):
    link, peer = pair
    assert drain(peer) == b""
    assert feed(link, peer, b"login: ") == b"login: "
    assert drain(peer) == b""


@pytest.mark.parametrize(("command", "option", "reply"), [
    (DO, LINEMODE, WONT),
    (WILL, LINEMODE, DONT),
    (DO, ECHO, WONT),  # こちらに文字を返させる申し出は断る
    (WILL, NAWS, DONT),
    (WILL, TTYPE, DONT),
], ids=["DO LINEMODE", "WILL LINEMODE", "DO ECHO", "WILL NAWS", "WILL TTYPE"])
def test_other_offers_are_refused(pair, command, option, reply):
    link, peer = pair
    assert feed(link, peer, b"a" + IAC + command + option + b"b") == b"ab"
    assert drain(peer) == IAC + reply + option


def test_data_is_returned_without_the_negotiation_bytes(pair):
    link, peer = pair
    data = b"ab" + IAC + WILL + ECHO + b"cd" + IAC + DO + NAWS + b"e" + IAC + IAC + b"f"
    assert feed(link, peer, data) == b"abcde\xfff"


def test_naws_follows_the_negotiation_size():
    link, peer = new_pair(TelnetNegotiation(columns=132, rows=43))
    try:
        feed(link, peer, IAC + DO + NAWS)
        assert drain(peer) == IAC + WILL + NAWS + naws(b"\x00\x84", b"\x00\x2b")
    finally:
        link.close()
        peer.close()


def test_the_term_answer_follows_the_negotiation():
    link, peer = new_pair(TelnetNegotiation(term="vt100"))
    try:
        feed(link, peer, IAC + DO + TTYPE + IAC + SB + TTYPE + SEND + IAC + SE)
        assert drain(peer) == IAC + WILL + TTYPE + IAC + SB + TTYPE + IS + b"vt100" + IAC + SE
    finally:
        link.close()
        peer.close()


def test_a_size_with_ff_in_it_doubles_the_ff_when_reported_at_do_naws():
    link, peer = new_pair(TelnetNegotiation(columns=255, rows=255))
    try:
        feed(link, peer, IAC + DO + NAWS)
        assert drain(peer) == IAC + WILL + NAWS + naws(b"\x00\xff\xff", b"\x00\xff\xff")
    finally:
        link.close()
        peer.close()


# ---- 繰り返さない決まり ----


@pytest.mark.parametrize(("offer", "reply"), [
    (IAC + WILL + ECHO, IAC + DO + ECHO),
    (IAC + WILL + SGA, IAC + DO + SGA),
    (IAC + DO + SGA, IAC + WILL + SGA),
    (IAC + DO + NAWS, IAC + WILL + NAWS + NAWS_80X24),
    (IAC + DO + TTYPE, IAC + WILL + TTYPE),
], ids=["WILL ECHO", "WILL SGA", "DO SGA", "DO NAWS", "DO TTYPE"])
def test_the_same_offer_twice_gets_one_reply(pair, offer, reply):
    link, peer = pair
    feed(link, peer, offer)
    assert drain(peer) == reply
    feed(link, peer, offer + offer)
    assert drain(peer) == b""


def test_a_wont_for_an_established_option_is_answered_once(pair):
    link, peer = pair
    feed(link, peer, IAC + WILL + ECHO)
    assert drain(peer) == IAC + DO + ECHO
    feed(link, peer, IAC + WONT + ECHO)
    assert drain(peer) == IAC + DONT + ECHO
    feed(link, peer, IAC + WONT + ECHO)
    assert drain(peer) == b""
    feed(link, peer, IAC + WILL + ECHO)  # 戻した後の申し出は、また受ける
    assert drain(peer) == IAC + DO + ECHO


def test_a_dont_for_an_established_option_is_answered_once(pair):
    link, peer = pair
    feed(link, peer, IAC + DO + SGA)
    drain(peer)
    feed(link, peer, IAC + DONT + SGA)
    assert drain(peer) == IAC + WONT + SGA
    feed(link, peer, IAC + DONT + SGA)
    assert drain(peer) == b""


def test_a_dont_naws_stops_the_size_reports(pair):
    link, peer = pair
    feed(link, peer, IAC + DO + NAWS)
    drain(peer)
    feed(link, peer, IAC + DONT + NAWS)
    assert drain(peer) == IAC + WONT + NAWS
    link.resize(100, 30)
    assert drain(peer) == b""


@pytest.mark.parametrize("command", [DONT, WONT], ids=["DONT", "WONT"])
def test_wont_and_dont_for_unknown_options_get_no_answer(pair, command):
    link, peer = pair
    feed(link, peer, IAC + command + LINEMODE + IAC + command + LINEMODE)
    assert drain(peer) == b""


def test_a_refused_offer_is_refused_again_each_time(pair):
    link, peer = pair
    feed(link, peer, IAC + DO + LINEMODE)
    assert drain(peer) == IAC + WONT + LINEMODE
    feed(link, peer, IAC + DO + LINEMODE)
    assert drain(peer) == IAC + WONT + LINEMODE
    feed(link, peer, IAC + WILL + LINEMODE + IAC + WILL + LINEMODE)
    assert drain(peer) == (IAC + DONT + LINEMODE) * 2


def test_echo_and_sga_in_both_directions_are_kept_apart(pair):
    link, peer = pair
    feed(link, peer, IAC + WILL + SGA)
    assert drain(peer) == IAC + DO + SGA
    feed(link, peer, IAC + DO + SGA)  # こちらが送る側は別の状態
    assert drain(peer) == IAC + WILL + SGA


# ---- 大きさの変更 ----


def test_resize_after_naws_is_sent(pair):
    link, peer = pair
    feed(link, peer, IAC + DO + NAWS)
    drain(peer)
    link.resize(132, 43)
    assert drain(peer) == naws(b"\x00\x84", b"\x00\x2b")


@pytest.mark.parametrize(("columns", "rows", "expected"), [
    (255, 24, naws(b"\x00\xff\xff", b"\x00\x18")),
    (80, 255, naws(b"\x00\x50", b"\x00\xff\xff")),
    (255, 255, naws(b"\x00\xff\xff", b"\x00\xff\xff")),
    (256, 300, naws(b"\x01\x00", b"\x01\x2c")),
    (65535, 1, naws(b"\xff\xff\xff\xff", b"\x00\x01")),
    (70000, 70000, naws(b"\xff\xff\xff\xff", b"\xff\xff\xff\xff")),
], ids=["cols255", "rows255", "both255", "256-300", "65535", "over65535"])
def test_naws_values_are_doubled_for_ff_and_capped(pair, columns, rows, expected):
    link, peer = pair
    feed(link, peer, IAC + DO + NAWS)
    drain(peer)
    link.resize(columns, rows)
    assert drain(peer) == expected


def test_resize_before_naws_sends_nothing_and_the_later_do_naws_sends_the_new_size(pair):
    link, peer = pair
    link.resize(132, 43)
    assert drain(peer) == b""
    feed(link, peer, IAC + DO + NAWS)
    assert drain(peer) == IAC + WILL + NAWS + naws(b"\x00\x84", b"\x00\x2b")


def test_resize_after_close_does_nothing(pair):
    link, peer = pair
    feed(link, peer, IAC + DO + NAWS)
    drain(peer)
    link.close()
    link.resize(100, 30)
    assert drain(peer) == b""


def test_resize_after_disconnect_does_nothing(pair):
    link, peer = pair
    feed(link, peer, IAC + DO + NAWS)
    drain(peer)
    peer.shutdown(socket.SHUT_WR)
    select.select([link.sock], [], [], 2)
    with pytest.raises(LinkClosed):
        link.recv()
    assert not link.is_alive()
    link.resize(100, 30)
    assert drain(peer) == b""


def test_resize_that_cannot_be_written_is_a_disconnect_not_an_exception(pair):
    link, peer = pair
    feed(link, peer, IAC + DO + NAWS)
    drain(peer)
    link.sock.shutdown(socket.SHUT_WR)  # 書けなくする
    link.resize(100, 30)
    assert not link.is_alive()


@pytest.mark.parametrize(("columns", "rows"), [(0, 24), (80, 0), (-1, 5), (True, 24), (80.0, 24)])
def test_resize_with_a_bad_size_is_value_error(pair, columns, rows):
    link, peer = pair
    with pytest.raises(ValueError):
        link.resize(columns, rows)


def test_resize_without_negotiation_sends_nothing(plain_pair):
    link, peer = plain_pair
    feed(link, peer, IAC + DO + NAWS)
    assert drain(peer) == IAC + WONT + NAWS  # 写し元と同じ。断る
    link.resize(100, 30)
    assert drain(peer) == b""


# ---- 交渉の設定が無いときは写し元と同じ（全部断る）----


@pytest.mark.parametrize(("command", "reply"), [(DO, WONT), (WILL, DONT), (DONT, WONT), (WONT, DONT)],
                         ids=["DO", "WILL", "DONT", "WONT"])
@pytest.mark.parametrize("option", [ECHO, SGA, NAWS, TTYPE, LINEMODE], ids=["ECHO", "SGA", "NAWS", "TTYPE", "LINEMODE"])
def test_without_negotiation_everything_is_refused_every_time(plain_pair, command, option, reply):
    link, peer = plain_pair
    for _ in range(2):
        assert feed(link, peer, IAC + command + option) == b""
        assert drain(peer) == IAC + reply + option


def test_without_negotiation_sb_is_dropped_and_not_answered(plain_pair):
    link, peer = plain_pair
    assert feed(link, peer, IAC + DO + TTYPE + IAC + SB + TTYPE + SEND + IAC + SE + b"x") == b"x"
    assert drain(peer) == IAC + WONT + TTYPE


# ---- SB の読み ----


def test_sb_ttype_send_before_ttype_is_established_gets_no_answer(pair):
    link, peer = pair
    assert feed(link, peer, IAC + SB + TTYPE + SEND + IAC + SE + b"x") == b"x"
    assert drain(peer) == b""


def test_sb_ttype_send_after_do_ttype_is_answered_each_time(pair):
    link, peer = pair
    feed(link, peer, IAC + DO + TTYPE)
    drain(peer)
    for _ in range(2):
        feed(link, peer, IAC + SB + TTYPE + SEND + IAC + SE)
        assert drain(peer) == TTYPE_IS_XTERM


def test_sb_that_is_not_ttype_send_gets_no_answer(pair):
    link, peer = pair
    feed(link, peer, IAC + DO + TTYPE)
    drain(peer)
    feed(link, peer, IAC + SB + TTYPE + IS + b"abc" + IAC + SE + IAC + SB + NAWS + b"\x00\x50\x00\x18" + IAC + SE)
    assert drain(peer) == b""


def test_a_long_sb_is_not_answered_and_the_buffer_is_bounded(pair):
    link, peer = pair
    feed(link, peer, IAC + DO + TTYPE)
    drain(peer)
    huge = IAC + SB + TTYPE + SEND + b"x" * 5000 + IAC + SE
    assert feed(link, peer, huge + b"ok") == b"ok"
    assert drain(peer) == b""
    assert len(link._sb) <= telnet.SB_LIMIT
    feed(link, peer, IAC + SB + TTYPE + SEND + IAC + SE)  # そのあとの普通の SB はまた読める
    assert drain(peer) == TTYPE_IS_XTERM


def test_a_new_sb_starts_with_an_empty_buffer(pair):
    link, peer = pair
    feed(link, peer, IAC + DO + TTYPE)
    drain(peer)
    feed(link, peer, IAC + SB + TTYPE + b"junk")  # SE の無いまま、次の SB が始まる
    feed(link, peer, IAC + SB + TTYPE + SEND + IAC + SE)
    assert drain(peer) == TTYPE_IS_XTERM


# ---- 割れた申し出 ----

MIXED = (b"ab" + IAC + WILL + ECHO + b"cd" + IAC + IAC + IAC + DO + NAWS + IAC + WILL + SGA + IAC + DO + SGA
         + IAC + DO + TTYPE + b"e" + IAC + SB + TTYPE + SEND + IAC + SE + b"f" + IAC + DO + LINEMODE
         + IAC + SB + b"\x99" + IAC + IAC + b"x" + IAC + SE + b"g" + IAC + WONT + ECHO + b"\x00h\x11")
MIXED_DATA = b"abcd\xffefgh"
MIXED_REPLY = (IAC + DO + ECHO + IAC + WILL + NAWS + NAWS_80X24 + IAC + DO + SGA + IAC + WILL + SGA
               + IAC + WILL + TTYPE + TTYPE_IS_XTERM + IAC + WONT + LINEMODE + IAC + DONT + ECHO)


def run_in_pieces(pieces: list[bytes]) -> tuple[bytes, bytes]:
    link, peer = new_pair()
    try:
        data = bytearray()
        for piece in pieces:
            peer.sendall(piece)
            select.select([link.sock], [], [], 2)
            data += link.recv()
        return bytes(data), drain(peer)
    finally:
        link.close()
        peer.close()


def test_the_mixed_stream_in_one_piece():
    assert run_in_pieces([MIXED]) == (MIXED_DATA, MIXED_REPLY)


@pytest.mark.parametrize("cut", range(1, len(MIXED)))
def test_the_mixed_stream_split_into_two_at_every_position(cut):
    assert run_in_pieces([MIXED[:cut], MIXED[cut:]]) == (MIXED_DATA, MIXED_REPLY)


def test_the_mixed_stream_one_byte_at_a_time():
    assert run_in_pieces([MIXED[i:i + 1] for i in range(len(MIXED))]) == (MIXED_DATA, MIXED_REPLY)


# ---- 開く処理・複数のスレッド ----


def test_open_with_negotiation_writes_nothing_and_negotiates():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    link = TelnetLink.open("127.0.0.1", server.getsockname()[1], negotiation=TelnetNegotiation())
    peer, _ = server.accept()
    try:
        assert link.recv() == b""
        assert drain(peer) == b""
        assert feed(link, peer, IAC + WILL + ECHO + b"hi") == b"hi"
        select.select([peer], [], [], 2)  # TCP は届くまで少しかかる
        assert drain(peer) == IAC + DO + ECHO
    finally:
        link.close()
        peer.close()
        server.close()


def test_the_negotiation_rejects_bad_values():
    for bad in ({"term": ""}, {"term": "a b"}, {"term": "端末"}, {"columns": 0}, {"rows": 0}, {"columns": True},
                {"rows": 2.5}):
        with pytest.raises(ValueError):
            TelnetNegotiation(**bad)


FRAME = re.compile(rb"(?:x|\xff\xfa\x1f(?:[^\xff]|\xff\xff){4}\xff\xf0|\xff\xfc\x01)*")


def test_writes_from_three_threads_do_not_mix_their_bytes():
    """読み（断りの返事）・送り（打鍵）・画面（NAWS）が同時に書いても、バイトの列が混ざらない。"""
    link, peer = new_pair()
    received = bytearray()

    def read_peer() -> None:
        while True:
            data = peer.recv(65536)
            if not data:
                return
            received.extend(data)

    reader = threading.Thread(target=read_peer, daemon=True)
    reader.start()
    try:
        feed(link, peer, IAC + DO + NAWS)
        errors: list[BaseException] = []

        def typer() -> None:
            try:
                for _ in range(100):
                    link.send(b"x" * 300)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        def resizer() -> None:
            try:
                for i in range(200):
                    link.resize(250 + i % 10, 20 + i % 10)  # 255（0xFF）を含む
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        def refuser() -> None:
            try:
                for _ in range(200):
                    peer.sendall(IAC + DO + ECHO)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=f) for f in (typer, resizer, refuser)]
        for t in threads:
            t.start()
        while any(t.is_alive() for t in threads) or select.select([link.sock], [], [], 0.05)[0]:
            link.recv()
        for t in threads:
            t.join()
        assert not errors, errors
        link.close()  # 閉じると、機器の側は届いた分を読んだ後で接続の終わりを受ける
        reader.join(5)
        stream = bytes(received)
        first = IAC + WILL + NAWS + NAWS_80X24  # 最初の DO NAWS への返事
        assert stream.startswith(first)
        rest = stream[len(first):]
        assert FRAME.fullmatch(rest), "バイトの列が混ざった"
        assert rest.count(b"x") == 100 * 300
        assert rest.count(IAC + WONT + ECHO) == 200
    finally:
        link.close()
        peer.close()
