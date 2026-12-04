"""端末のセッションのテスト用の偽のもの（偽のリンク・事件を集める口・待つ道具）。値はすべて架空。

偽のリンクは `recv` が決めたバイトの塊を1回に1つずつ返し、尽きたら空を返す。`end()` の後、塊を返し終えると
切断（`LinkClosed`）になる。`send` は受けたバイトと時刻を記録する。
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Iterable

from commandpilot.terminal.link import LinkClosed
from commandpilot.terminal.sendport import TerminalEvent
from commandpilot.terminal.session import TerminalSession, make_channel

POLL = 0.002


def wait_until(condition: Callable[[], object], timeout: float = 2.0) -> bool:
    """条件がそろうまで最大 `timeout` 秒待つ（決まった秒数を眠らない）。"""
    deadline = time.monotonic() + timeout
    while True:
        if condition():
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.001)


class FakeLink:
    def __init__(self, chunks: Iterable[bytes] = ()) -> None:
        self._lock = threading.Lock()
        self._chunks: deque[bytes] = deque(chunks)
        self._ended = False
        self.sent: list[tuple[float, bytes]] = []
        self.actions: list[tuple] = []  # 機器へ届いたものを届いた順に：("send", バイト)・("break",)・("dtr", 真偽)・("rts", 真偽)
        self.break_count = 0
        self.break_error: Exception | None = None
        self.line_error: Exception | None = None
        self.send_attempts = 0
        self.send_error: Exception | None = None
        self.resizes: list[tuple[int, int]] = []
        self.silent_resizes: list[tuple[int, int]] = []  # 覚えるだけで、機器へは知らせなかった大きさ（REQ-31）
        self.close_count = 0
        self._gate: threading.Event | None = None
        self.send_started = threading.Event()

    # ---- テスト側の操作

    def feed(self, data: bytes) -> None:
        with self._lock:
            self._chunks.append(data)

    def end(self) -> None:
        with self._lock:
            self._ended = True

    def block_sends(self) -> None:
        """次の `send` を `unblock` まで止める（書いている途中の状態を作る）。"""
        self._gate = threading.Event()
        self.send_started.clear()

    def unblock(self) -> None:
        if self._gate is not None:
            self._gate.set()

    @property
    def remaining(self) -> int:
        with self._lock:
            return len(self._chunks)

    @property
    def sent_bytes(self) -> bytes:
        with self._lock:
            return b"".join(data for _, data in self.sent)

    # ---- リンクの口

    def recv(self) -> bytes:
        with self._lock:
            if self._chunks:
                return self._chunks.popleft()
            if self._ended:
                raise LinkClosed("接続が切れた")
            return b""

    def send(self, data: bytes) -> None:
        self.send_attempts += 1
        gate = self._gate
        if gate is not None:
            self.send_started.set()
            gate.wait(5)
        if self.send_error is not None:
            raise self.send_error
        with self._lock:
            self.sent.append((time.monotonic(), data))
            self.actions.append(("send", data))

    def send_break(self) -> None:
        if self.break_error is not None:
            raise self.break_error
        with self._lock:
            self.break_count += 1
            self.actions.append(("break",))

    def set_dtr(self, on: bool) -> None:
        if self.line_error is not None:
            raise self.line_error
        with self._lock:
            self.actions.append(("dtr", on))

    def set_rts(self, on: bool) -> None:
        if self.line_error is not None:
            raise self.line_error
        with self._lock:
            self.actions.append(("rts", on))

    def resize(self, width: int, height: int, *, notify: bool = True) -> None:
        """Telnet の接続の部品は、知らせない設定（REQ-31）のとき notify=False で呼ばれる（覚えるだけ。機器へは送らない）。"""
        (self.resizes if notify else self.silent_resizes).append((width, height))

    def is_alive(self) -> bool:
        return True

    def close(self) -> None:
        self.close_count += 1


class EventLog:
    """事件の受け口。届いた事件を順に覚える。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: list[TerminalEvent] = []

    def __call__(self, event: TerminalEvent) -> None:
        with self._lock:
            self._events.append(event)

    @property
    def events(self) -> list[TerminalEvent]:
        with self._lock:
            return list(self._events)

    def of(self, kind: str, reason: str | None = None) -> list[TerminalEvent]:
        return [e for e in self.events if e.kind == kind and (reason is None or e.reason == reason)]

    def count(self, kind: str, reason: str | None = None) -> int:
        return len(self.of(kind, reason))


class Collector:
    """受け手。受け取った文字を覚える。"""

    def __init__(self, name: str = "", shared: list | None = None) -> None:
        self.name = name
        self.chunks: list[str] = []
        self._shared = shared

    def __call__(self, text: str) -> None:
        self.chunks.append(text)
        if self._shared is not None:
            self._shared.append((self.name, text))

    @property
    def text(self) -> str:
        return "".join(self.chunks)


def make_session(chunks: Iterable[bytes] = (), *, kind: str = "telnet", encoding: str = "utf-8",
                 start: bool = True, link: FakeLink | None = None, **options) -> tuple[TerminalSession, FakeLink, EventLog]:
    """偽のリンクのセッションと、事件の記録を作る（`start=True` なら始める）。"""
    link = link if link is not None else FakeLink(chunks)
    options.setdefault("poll_seconds", POLL)
    session = TerminalSession(make_channel(kind, link, encoding), encoding=encoding, **options)
    events = EventLog()
    session.add_event_handler(events)
    if start:
        session.start()
    return session, link, events
