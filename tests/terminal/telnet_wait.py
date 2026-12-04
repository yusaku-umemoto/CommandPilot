"""偽の Telnet サーバーの受信を、交渉の返事が全部届いたところまで待つ道具（REQ-31 の窓の大きさの試験が使う）。

最初の NAWS だけを待つと、そのあとに続く返事（端末の種類・拒否）がまだ届いていないことがあり、そこから先の受信の比べが競合する。
なので、`OFFERS`（test_session_open.py）への返事がそろうまで待ってから、基準になる受信を取る。時間を待つ sleep は使わない。
"""

from __future__ import annotations

from collections.abc import Callable

from tests.terminal.test_session_open import DO, ECHO, IAC, NAWS, SB, SGA, TTYPE, WILL, WONT, naws_bytes

NAWS_HEAD = IAC + SB + NAWS  # 窓の大きさの知らせ（IAC SB NAWS …）の頭


def offers_reply(columns: int, rows: int) -> bytes:
    """`OFFERS` への返事の全部（test_session_open.py の expected と同じ並び）。最初の NAWS を含む。"""
    return (IAC + DO + ECHO + IAC + DO + SGA + IAC + WILL + SGA + IAC + WILL + NAWS + naws_bytes(columns, rows)
            + IAC + WILL + TTYPE + IAC + WONT + b"\x22")


def wait_negotiated(server, columns: int, rows: int, wait: Callable[..., object]) -> bytes:
    """交渉の返事が全部届くまで待ち、そのときの受信（基準）を返す。届かなければ、受信したバイトを添えて落ちる。"""
    expected = offers_reply(columns, rows)
    assert wait(lambda: bytes(server.received) == expected), (
        f"交渉の返事がそろわない: 受信 {bytes(server.received)!r}（期待 {expected!r}）")
    return bytes(server.received)


def assert_only_later_text(server, before: bytes, text: bytes, wait: Callable[..., object]) -> None:
    """基準のあとに送った文字（text）が届き、基準から増えた分に NAWS が含まれないこと。受信の全体の一致には頼らない。"""
    assert wait(lambda: bytes(server.received).endswith(text) and len(server.received) > len(before)), (
        f"後に送った文字が届かない: 受信の末尾 {bytes(server.received)[-40:]!r}")
    added = bytes(server.received)[len(before):]
    assert NAWS_HEAD not in added, f"基準のあとに NAWS が届いている: 増えた分 {added!r}"
    assert added.endswith(text), f"増えた分の末尾が違う: 増えた分 {added!r}"
