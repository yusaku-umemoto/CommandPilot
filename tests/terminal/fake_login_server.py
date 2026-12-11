"""台本どおりに答える偽のログインサーバー（127.0.0.1。Telnet と、pyserial の ``socket://`` のシリアルの両方につなげる。REQ-23）。値はすべて架空。

1回つなぐ。最初に ``greeting`` を出し、1行（CR か LF で終わる）受けるたびに、台本の ``replies`` の次の文を返す。
返す前に、``echo`` が真なら改行（CRLF）を返す（機器が入力の改行を画面に返すのと同じ）。台本が尽きたら何も返さない。
台本の文が空（``b""``）なら、その行には返事を返さない（パスワードを受けても返さない、という使い方）。
``say`` で、台本と関係なく好きなときに文を送れる。``hold_greeting=True`` なら ``release()`` まで最初の文を出さない
（``socket://`` は開く最後に受信を捨てるので、開いて始めた後に送らせる）。
"""

from __future__ import annotations

import re
import socket
import threading
from collections.abc import Sequence

_LINE_END = re.compile(rb"\r\n|\r\x00|\r|\n")  # Telnet の CR NUL も1つの改行（本物の telnetd と同じ）


class FakeLoginServer:
    def __init__(self, greeting: bytes = b"", replies: Sequence[bytes] = (), *, echo: bool = True,
                 hold_greeting: bool = False) -> None:
        self._go = threading.Event()
        if not hold_greeting:
            self._go.set()
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(1)
        self.port: int = self._listener.getsockname()[1]
        self._greeting = greeting
        self._replies = list(replies)
        self._echo = echo
        self._lock = threading.Lock()
        self.received = bytearray()  # 届いたバイトの全部
        self.lines: list[bytes] = []  # 届いた行（改行は含まない）
        self.connected = threading.Event()
        self.eof = threading.Event()
        self._conn: socket.socket | None = None
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        try:
            conn, _ = self._listener.accept()
        except OSError:
            return
        self._conn = conn
        self.connected.set()
        with conn:
            conn.settimeout(5)
            try:
                if self._greeting:
                    self._go.wait(5)
                    conn.sendall(self._greeting)
                pending = b""
                while True:
                    data = conn.recv(4096)
                    if not data:
                        self.eof.set()
                        return
                    with self._lock:
                        self.received.extend(data)
                    pending += data
                    while (match := _LINE_END.search(pending)) is not None:
                        line, pending = pending[: match.start()], pending[match.end():]
                        if line.startswith(b"\x00"):  # CR と NUL が別々に届いたときの NUL
                            line = line[1:]
                        if not line:
                            continue  # CR と LF が別々に届いたときの、空の行は数えない
                        self._on_line(conn, line)
            except OSError:
                return

    def _on_line(self, conn: socket.socket, line: bytes) -> None:
        with self._lock:
            self.lines.append(line)
            reply = self._replies.pop(0) if self._replies else None
        if reply is None:
            return
        if self._echo:
            conn.sendall(b"\r\n")
        if reply:
            conn.sendall(reply)

    # ---- テスト側の操作

    def release(self) -> None:
        """止めていた最初の文を出させる。"""
        self._go.set()

    def say(self, data: bytes) -> None:
        """台本と関係なく、いま文を送る。"""
        assert self.connected.wait(5), "まだつながっていない"
        assert self._conn is not None
        self._conn.sendall(data)

    def received_bytes(self) -> bytes:
        with self._lock:
            return bytes(self.received)

    def received_lines(self) -> list[bytes]:
        with self._lock:
            return list(self.lines)

    def drop(self) -> None:
        if self._conn is not None:
            self._conn.shutdown(socket.SHUT_RDWR)

    def close(self) -> None:
        self._go.set()
        self._listener.close()
        self._thread.join(timeout=5)
