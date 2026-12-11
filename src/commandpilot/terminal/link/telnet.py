"""Telnet のリンク（ADR-0058 決定3）。小さな実装を自分で持つ。

受け取りの決まりは、REQ-55 より前に使っていた `telnetlib`（Python 3.13 で標準から消えた部品）の既定の動きと同じにする。

- 機器の申し出はすべて断る。`IAC DO x`・`IAC DONT x` には `IAC WONT x`、`IAC WILL x`・`IAC WONT x` には
  `IAC DONT x` をすぐ返す（`telnetlib` の既定と同じ。REQ-55 の判断の記録 1）。
- `IAC IAC` は 0xFF の1バイトのデータにする。`IAC SB` から `IAC SE` までは捨てる（SB の中の `IAC IAC` で SB を
  終えない）。ほかの `IAC` の命令（`NOP`・`GA` など）は捨てる。
- データの NUL（0x00）と DC1（0x11）は捨てる（NUL は Telnet の決まりの `CR NUL` の分）。
- `IAC` の列が読みの切れ目で割れても待たない。途中の状態を覚えておき、次の `recv` で続きを処理する。
- 送るときは 0xFF を `IAC IAC` に重ねる。こちらから選択肢を申し出ない。

開いただけでは何も送らない（ADR-0003 決定13）。書くのは `send`・`send_break` を呼ばれたときと、申し出を断る返事だけ。

## 対話の端末の交渉（CommandPilot の足し。REQ-14・ADR-0010 決定3）

開くときに交渉の設定（`TelnetNegotiation`）を渡したときだけ、上の「全部断る」を次の決まりに変える。渡さなければ、
上の決まりのまま（写し元と同じ動き）。どちらでも、開いただけでは何も送らず、こちらから先に申し出もしない。

- 機器の `WILL ECHO` には `DO ECHO`、`WILL SGA` には `DO SGA`、`DO SGA` には `WILL SGA`。
- `DO NAWS` には `WILL NAWS` と、今の桁・行を `SB NAWS <幅2バイト> <高さ2バイト> SE`（値の中の 0xFF は重ねる）。
- `DO TTYPE` には `WILL TTYPE`。`SB TTYPE SEND` には `SB TTYPE IS <端末の種類> SE`（`TTYPE` が成り立っているときだけ）。
- それ以外は断る（`DO x`→`WONT x`、`WILL x`→`DONT x`）。機器の `DO ECHO` も断る。
- 今の状態を覚える（RFC 1143 の考え方）。成り立っている選択肢への同じ申し出には答えない。成り立っている選択肢への
  `WONT`・`DONT` には `DONT`・`WONT` を1回返して戻す。成り立っていない選択肢への `WONT`・`DONT` には答えない。
  断る選択肢の `DO`・`WILL` には毎回断りを返す（こちらの状態は変わらないので、返事の打ち合いにならない）。
- `IAC SB` から `IAC SE` までは中身をためて終わりで読む（中の `IAC IAC` は 0xFF の1バイト）。ためる量は
  `SB_LIMIT` まで。超えたら、その SB は読まずに捨てる。
- `resize` で、NAWS が成り立っていれば新しい桁・行を送る。成り立っていなければ覚えるだけ（あとの `DO NAWS` で送る）。
- 書くのは読み（返事）・送り（打鍵）・画面（大きさの変更）の3つのスレッドなので、書き込みは1つの鍵でまとめる。

## 2026-12-09 の足し（バグ調査。設定の有無に関係なく）

- `IAC SB` の後に `SB_ABORT_LIMIT`（16KB）を越えても `IAC SE` が来なければ、その SB を打ち切って通常の受け取りに戻る（以後の出力を飲み込まない）。
- 送る単独の CR は、写し元どおり CR のまま送る（RFC 854 の `CR NUL` にはしない。いったん入れたが、検証環境の実機で確かめた
  送るバイトが変わるので戻した。変えるなら実機で確かめてから）。CR LF を塊の切れ目で割らないのは、送る側（sendport.py）の役目。
- 届いているかの確かめは、使えるときは `select.poll`（fd が 1024 以上でも使える）。
- 開いた後の送る待ちの値 `SEND_TIMEOUT`（`open` は写し元どおり接続の待ちを残す。対話の端末として開く側（session.py）が付け直す。
  接続の待ちの 10 秒のままだと、機器の受けが少し詰まっただけで切断になる）。
"""

from __future__ import annotations

import select
import socket
import threading
from dataclasses import dataclass
from typing import Final

from commandpilot.terminal.link.errors import LinkClosed
from commandpilot.terminal.link.hostkey import CONNECT_TIMEOUT

IAC: Final = b"\xff"
DONT: Final = b"\xfe"
DO: Final = b"\xfd"
WONT: Final = b"\xfc"
WILL: Final = b"\xfb"
SB: Final = b"\xfa"
SE: Final = b"\xf0"
BRK: Final = b"\xf3"
NUL: Final = b"\x00"
DC1: Final = b"\x11"

OPT_ECHO: Final = b"\x01"
OPT_SGA: Final = b"\x03"
OPT_TTYPE: Final = b"\x18"
OPT_NAWS: Final = b"\x1f"
TTYPE_IS: Final = b"\x00"
TTYPE_SEND: Final = b"\x01"

RECV_SIZE: Final = 4096
SB_LIMIT: Final = 512  # IAC SB の中身をためる上限（バイト）。超えた SB は読まずに捨てる
SB_ABORT_LIMIT: Final = 16 * 1024  # SB の中で IAC SE を待つ上限（バイト）。越えたら SB を打ち切って通常の受け取りに戻る（2026-12-09）
SEND_TIMEOUT: Final = 120.0  # 開いた後の送る待ち（秒。2026-12-09）
DEFAULT_TERM: Final = "xterm-256color"
MAX_NAWS_VALUE: Final = 0xFFFF

_NEGOTIATION: Final = (DO, DONT, WILL, WONT)
_IGNORED_DATA: Final = (NUL, DC1)
_WANT_FROM_PEER: Final = (OPT_ECHO, OPT_SGA)  # 機器の WILL を受ける（DO を返す）選択肢
_OFFER_TO_PEER: Final = (OPT_SGA, OPT_NAWS, OPT_TTYPE)  # 機器の DO を受ける（WILL を返す）選択肢


def _check_size(columns: int, rows: int) -> None:
    for value in (columns, rows):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"桁・行は 1 以上の整数: {columns!r}×{rows!r}")


@dataclass(frozen=True)
class TelnetNegotiation:
    """対話の端末の交渉の設定。端末の種類（`SB TTYPE IS` で答える）と、開くときの桁・行（NAWS で知らせる）。"""

    term: str = DEFAULT_TERM
    columns: int = 80
    rows: int = 24

    def __post_init__(self) -> None:
        if not isinstance(self.term, str) or not self.term or not all(0x21 <= ord(c) <= 0x7E for c in self.term):
            raise ValueError(f"端末の種類は空白のない ASCII の文字列: {self.term!r}")
        _check_size(self.columns, self.rows)


def _naws_value(value: int) -> bytes:
    return min(value, MAX_NAWS_VALUE).to_bytes(2, "big")


class TelnetLink:
    """開いた Telnet の接続。`sock` はソケット。`negotiation` を渡すと対話の端末の交渉をする（渡さなければ全部断る）。"""

    def __init__(self, sock: socket.socket, negotiation: TelnetNegotiation | None = None) -> None:
        self._sock = sock
        self._closed = False
        self._ended = False  # 切断を見た（届いた分を返した後は LinkClosed）
        self._iacseq = b""  # 途中の IAC の列（空、IAC、IAC＋申し出の命令）
        self._in_sb = False  # IAC SB から IAC SE の間
        self._negotiation = negotiation
        self._wlock = threading.Lock()  # 書き込みと交渉の状態を守る（書くのは読み・送り・画面の3つのスレッド）
        self._remote: set[bytes] = set()  # 機器が使うと言い、こちらが受けた選択肢（DO を返したもの）
        self._local: set[bytes] = set()  # こちらが使うと言った選択肢（WILL を返したもの）
        self._columns = negotiation.columns if negotiation is not None else 0
        self._rows = negotiation.rows if negotiation is not None else 0
        self._sb = bytearray()  # IAC SB の中身（交渉の設定があるときだけためる）
        self._sb_over = False  # 中身が SB_LIMIT を超えた
        self._sb_count = 0  # 今の SB で受けたバイト数（設定が無くても数える。SB_LIMIT を越えたら SB を打ち切る）
        self._poll = None
        if hasattr(select, "poll"):
            try:
                self._poll = select.poll()
                self._poll.register(sock, select.POLLIN | select.POLLPRI)
            except (OSError, ValueError, TypeError):
                self._poll = None

    def __repr__(self) -> str:
        return f"TelnetLink(closed={self._closed!r})"

    @classmethod
    def open(cls, host: str, port: int, *, negotiation: TelnetNegotiation | None = None,
             connect_timeout: float = CONNECT_TIMEOUT) -> TelnetLink:
        """TCP を開き、`SO_KEEPALIVE` を付ける。何も送らない。開けなければ `OSError` をそのまま投げる。"""
        sock = socket.create_connection((host, port), timeout=connect_timeout)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except BaseException:
            sock.close()
            raise
        return cls(sock, negotiation)

    @property
    def sock(self) -> socket.socket:
        return self._sock

    def recv(self) -> bytes:
        """今届いている分を待たずに全部読み、データの分だけを返す。切れたら、届いた分を返した後で `LinkClosed`。"""
        if self._closed or self._ended:
            raise LinkClosed("接続が切れた")
        out = bytearray()
        try:
            while not self._ended and self._readable():
                raw = self._sock.recv(RECV_SIZE)
                if not raw:
                    self._ended = True
                    break
                self._process(raw, out)
        except (OSError, EOFError, ValueError):
            self._ended = True
        if out:
            return bytes(out)
        if self._ended:
            raise LinkClosed("接続が切れた")
        return b""

    def _readable(self) -> bool:
        """待たずに、読める分が届いているか。poll が使えればそれで（fd が 1024 以上でも ValueError にならない）。"""
        if self._poll is not None:
            return bool(self._poll.poll(0))
        return bool(select.select([self._sock], [], [], 0)[0])

    def send(self, data: bytes) -> None:
        if self._closed:
            raise LinkClosed("リンクは閉じている")
        if not data:
            return
        with self._wlock:  # 0xFF は IAC IAC に重ねる
            self._sock.sendall(data.replace(IAC, IAC + IAC))

    def send_break(self) -> None:
        if self._closed:
            raise LinkClosed("リンクは閉じている")
        with self._wlock:
            self._sock.sendall(IAC + BRK)

    def resize(self, columns: int, rows: int, *, notify: bool = True) -> None:
        """端末の大きさを覚え、NAWS が成り立っていれば新しい桁・行を送る（成り立っていなければ送らない）。

        ``notify`` が偽（REQ-31：接続した後の窓の大きさを機器に知らせない設定）のときは、覚えるだけで送らない。
        あとで機器から最初の ``DO NAWS`` が来たら、覚えた大きさを送る（最初の NAWS は送る）。
        閉じている・切断を見たとき、交渉の設定が無いときは何もしない。送れなければ切断を見たことにし、例外は投げない。
        """
        _check_size(columns, rows)
        if self._negotiation is None or self._closed or self._ended:
            return
        with self._wlock:
            self._columns, self._rows = columns, rows
            if notify and OPT_NAWS in self._local:
                self._write_locked(self._naws_report())

    def is_alive(self) -> bool:
        return not self._closed and not self._ended

    def close(self) -> None:
        """何も書かずに閉じる。何度呼んでもよく、例外を投げない。"""
        if self._closed:
            return
        self._closed = True
        try:
            self._sock.close()
        except Exception:
            pass

    # ------------------------------------------------------------ 受け取りの処理

    def _process(self, raw: bytes, out: bytearray) -> None:
        """受け取ったバイトを処理し、データを `out` に足す（`telnetlib` の `process_rawq` と同じ決まり）。"""
        for i in range(len(raw)):
            c = raw[i:i + 1]
            if not self._iacseq:
                if c in _IGNORED_DATA:
                    continue
                if c == IAC:
                    self._iacseq = c
                elif not self._in_sb:
                    out += c
                else:
                    self._keep_sb(c)
            elif len(self._iacseq) == 1:
                if c in _NEGOTIATION:
                    self._iacseq += c
                    continue
                self._iacseq = b""
                if c == IAC:
                    if not self._in_sb:
                        out += c
                    else:
                        self._keep_sb(c)
                elif c == SB:
                    self._in_sb = True
                    self._sb.clear()
                    self._sb_over = False
                    self._sb_count = 0
                elif c == SE:
                    if self._in_sb:
                        self._finish_sb()
                    self._in_sb = False
                # ほかの命令（NOP・GA など）は捨てる
            else:
                command = self._iacseq[1:2]
                self._iacseq = b""
                if self._negotiation is None:
                    self._refuse(DONT if command in (WILL, WONT) else WONT, c)
                else:
                    self._negotiate(command, c)

    def _refuse(self, reply: bytes, option: bytes) -> None:
        """申し出を断る返事を送る。送れなければ切れたとみなす（届いた分は返す）。"""
        with self._wlock:
            self._write_locked(IAC + reply + option)

    def _write_locked(self, payload: bytes) -> None:
        """返事・NAWS を書く（`_wlock` の中で呼ぶ）。送れなければ切れたとみなす。"""
        if self._ended:
            return
        try:
            self._sock.sendall(payload)
        except OSError:
            self._ended = True

    # ------------------------------------------------------------ 対話の端末の交渉（交渉の設定があるときだけ）

    def _negotiate(self, command: bytes, option: bytes) -> None:
        """機器の申し出1つに、今の状態を見て返事する。状態が変わらない申し出には答えない（断りの DO・WILL は毎回断る）。"""
        with self._wlock:
            reply = b""
            if command == WILL:
                if option not in _WANT_FROM_PEER:
                    reply = IAC + DONT + option
                elif option not in self._remote:
                    self._remote.add(option)
                    reply = IAC + DO + option
            elif command == WONT:
                if option in self._remote:
                    self._remote.discard(option)
                    reply = IAC + DONT + option
            elif command == DO:
                if option not in _OFFER_TO_PEER:
                    reply = IAC + WONT + option
                elif option not in self._local:
                    self._local.add(option)
                    reply = IAC + WILL + option
                    if option == OPT_NAWS:
                        reply += self._naws_report()
            elif option in self._local:  # DONT
                self._local.discard(option)
                reply = IAC + WONT + option
            if reply:
                self._write_locked(reply)

    def _naws_report(self) -> bytes:
        """`IAC SB NAWS <幅2バイト> <高さ2バイト> IAC SE`（値の中の 0xFF は重ねる）。"""
        body = OPT_NAWS + _naws_value(self._columns) + _naws_value(self._rows)
        return IAC + SB + body.replace(IAC, IAC + IAC) + IAC + SE

    def _keep_sb(self, c: bytes) -> None:
        """IAC SB の中身を1バイトためる（交渉の設定が無いときは捨てる）。SB_LIMIT を超えたら、その SB は読まない。
        SB_ABORT_LIMIT を越えたら打ち切って通常の受け取りに戻る（IAC SE が来ないまま、以後の出力を飲み込まないため。2026-12-09）。"""
        self._sb_count += 1
        if self._sb_count > SB_ABORT_LIMIT:
            self._in_sb = False
            self._sb.clear()
            self._sb_over = False
            self._sb_count = 0
            return
        if self._negotiation is None:
            return
        if len(self._sb) < SB_LIMIT:
            self._sb += c
        else:
            self._sb_over = True

    def _finish_sb(self) -> None:
        """IAC SE で終わった SB を読む。答えるのは、TTYPE が成り立っているときの `SB TTYPE SEND` だけ。"""
        negotiation = self._negotiation
        body = bytes(self._sb)
        over = self._sb_over
        self._sb.clear()
        self._sb_over = False
        if negotiation is None or over or body != OPT_TTYPE + TTYPE_SEND:
            return
        with self._wlock:
            if OPT_TTYPE in self._local:
                term = negotiation.term.encode("ascii")
                self._write_locked(IAC + SB + OPT_TTYPE + TTYPE_IS + term + IAC + SE)
