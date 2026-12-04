"""リンクを包んだチャネル（ADR-0003 決定2・REQ-12 の `Channel`）。

読み書きはリンク（`SshLink`・`TelnetLink`・`SerialLink`）の `recv`・`send` を使う。どの読み書きも待たない。
受け取ったバイトは、チャネルごとに1つの逐次の復号器で文字にする（読みの切れ目で割れた多バイトの文字も1文字に
戻す。変換できないバイトは捨てる）。資格情報は持たない。エンジンへ投げる例外は `ChannelClosed`（と SSH の
`send_break` の `NotSupported`）だけ。
"""

from __future__ import annotations

import codecs
from typing import Final, Protocol

import paramiko
import serial

from commandpilot.terminal.link.errors import LinkClosed
from commandpilot.terminal.errors import ChannelClosed, NotSupported

KINDS: Final = ("ssh", "telnet", "serial")

_LINK_ERRORS = (OSError, EOFError, LinkClosed, serial.SerialException, paramiko.SSHException)


class Link(Protocol):
    def recv(self) -> bytes: ...

    def send(self, data: bytes) -> None: ...

    def send_break(self) -> None: ...

    def is_alive(self) -> bool: ...

    def close(self) -> None: ...


class LinkChannel:
    """`kind` は `ssh`・`telnet`・`serial`。`link` はリンク。"""

    def __init__(self, kind: str, link: Link, encoding: str) -> None:
        if kind not in KINDS:
            raise ValueError(f"チャネルの種類が違う: {kind!r}")
        self._kind = kind
        self._link = link
        self._encoding = encoding
        self._decoder = codecs.getincrementaldecoder(encoding)(errors="ignore")
        self._pending = ""
        self._closed = False
        self._ended = False  # 切断を見た（届いた分を返した後は ChannelClosed）

    def __repr__(self) -> str:
        return f"LinkChannel(kind={self._kind!r}, closed={self._closed!r})"

    @property
    def kind(self) -> str:
        return self._kind

    @property
    def link(self) -> Link:
        return self._link

    def push_pending(self, text: str) -> None:
        """次の `read` で先に返す文字列の後ろに足す（`run_login` がログインの間に読んだ分）。"""
        if text:
            self._pending += text

    def write(self, text: str) -> None:
        if self._closed:
            raise ChannelClosed("チャネルは閉じている")
        data = text.encode(self._encoding)
        try:
            self._link.send(data)
        except _LINK_ERRORS as exc:
            raise ChannelClosed(f"送れない（{type(exc).__name__}）") from exc

    def read(self) -> str:
        if self._closed:
            raise ChannelClosed("チャネルは閉じている")
        text, self._pending = self._pending, ""
        if self._ended:
            if text:
                return text
            raise ChannelClosed("接続が切れた")
        try:
            data = self._link.recv()
        except _LINK_ERRORS as exc:
            self._ended = True
            text += self._decoder.decode(b"", final=True)
            if text:
                return text
            raise ChannelClosed(f"接続が切れた（{type(exc).__name__}）") from exc
        return text + self._decoder.decode(data)

    def read_bytes(self) -> bytes:
        """文字にせず、届いたバイトをそのまま返す。例外の扱いは `read` と同じ。

        `push_pending` で積んだ文字が残っていれば、チャネルの文字コードでバイトに戻して先に返す。
        復号器には触らない（`read` と `read_bytes` を同じチャネルで混ぜない。受信の流れは `read_bytes` だけで作る）。
        """
        if self._closed:
            raise ChannelClosed("チャネルは閉じている")
        head, self._pending = self._pending.encode(self._encoding), ""
        if self._ended:
            if head:
                return head
            raise ChannelClosed("接続が切れた")
        try:
            data = self._link.recv()
        except _LINK_ERRORS as exc:
            self._ended = True
            if head:
                return head
            raise ChannelClosed(f"接続が切れた（{type(exc).__name__}）") from exc
        return head + data

    def close(self) -> None:
        """何も書かずに閉じる。何度呼んでもよく、例外を投げない。"""
        if self._closed:
            return
        self._closed = True
        try:
            self._link.close()
        except Exception:
            pass

    def is_alive(self) -> bool:
        if self._closed or self._ended:
            return False
        try:
            return bool(self._link.is_alive())
        except Exception:
            return False

    def send_break(self) -> None:
        if self._closed:
            raise ChannelClosed("チャネルは閉じている")
        if self._kind == "ssh":
            raise NotSupported("SSH ではブレーク信号を送れない")
        try:
            self._link.send_break()
        except Exception as exc:
            raise ChannelClosed(f"ブレーク信号を送れない（{type(exc).__name__}）") from exc

    # ---- REQ-18 の足し（写し元に無い）：人が DTR・RTS をオン・オフする。シリアルだけ ----

    def set_dtr(self, on: bool) -> None:
        self._set_line("set_dtr", on)

    def set_rts(self, on: bool) -> None:
        self._set_line("set_rts", on)

    def _set_line(self, method: str, on: bool) -> None:
        if self._closed:
            raise ChannelClosed("チャネルは閉じている")
        if self._kind != "serial":
            raise NotSupported("DTR・RTS はシリアルだけの操作")
        try:
            getattr(self._link, method)(on)
        except Exception as exc:
            raise ChannelClosed(f"DTR・RTS を切り替えられない（{type(exc).__name__}）") from exc
