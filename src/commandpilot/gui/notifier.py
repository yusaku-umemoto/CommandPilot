"""「画面への知らせ」のスレッド（ADR-0010 決定8）と、画面の受け取り口を呼ぶ式（ADR-0009 決定2）。

- 知らせを画面へ送るのは、アプリに1本のこのスレッドだけ。セッションの読み・事件のスレッドは、列に入れるだけで待たない
- 受け取った文字は、最初の文字から 16 ミリ秒たったときか、6万5536文字たまったときの早い方で、1つの知らせにまとめて送る
- 事件（切断など）を送る前に、たまっている文字を先に送る（切断の知らせが最後の出力より先に届かないように）
- 送る関数（`window.evaluate_js` を呼ぶもの）が失敗しても、スレッドは止めない

pywebview は読まない（画面を開かずにテストできる）。
"""

from __future__ import annotations

import json
import queue
import threading
import time
from collections.abc import Callable
from typing import Any, Final

RECEIVER: Final = "window.commandpilot.receive"
FLUSH_SECONDS: Final = 0.016
MAX_CHARS: Final = 65536  # 未描画の数と同じ数え方（Python の文字の数）

Send = Callable[[str], object]

_OUTPUT = "output"
_EVENT = "event"
_STOP = "stop"
_FORGET = "forget"


def encode_event(event: dict[str, Any]) -> str:
    """`event` を JSON にする。ASCII だけにし、さらに `<`・`>`・`&` も逃がすので、`</script>`・U+2028・引用符・改行が入っても式は壊れない。"""
    if not isinstance(event.get("type"), str):
        raise ValueError("event は type が文字の dict にする")
    text = json.dumps(event, ensure_ascii=True, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def receive_script(event: dict[str, Any]) -> str:
    """画面の受け取り口を呼ぶ式 `window.commandpilot.receive(<JSON>)`。画面へ渡す式はこれだけ。"""
    return f"{RECEIVER}({encode_event(event)})"


class ScreenNotifier:
    """画面への知らせを送るスレッド。`start` で始め、`stop` で残りを送って止める。"""

    def __init__(self, send: Send, *, flush_seconds: float = FLUSH_SECONDS, max_chars: int = MAX_CHARS) -> None:
        if flush_seconds <= 0 or max_chars < 1:
            raise ValueError("flush_seconds・max_chars は正の数")
        self._send = send
        self._flush_seconds = flush_seconds
        self._max_chars = max_chars
        self._queue: queue.SimpleQueue[tuple[str, Any, Any]] = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._stopped = False

    # ---------------------------------------------------------------- 外から（待たない）

    def start(self) -> None:
        with self._lock:
            if self._thread is not None:
                raise RuntimeError("もう始めている")
            self._thread = threading.Thread(target=self._run, name="screen-notifier", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        """たまっている分を送って止める。何度呼んでもよい。"""
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            thread = self._thread
        self._queue.put((_STOP, None, None))
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def output(self, text: str, generation: int = 0) -> None:
        """受け取った文字を渡す（画面の受け手）。`generation` は接続の通し番号。"""
        if text and not self._stopped:
            self._queue.put((_OUTPUT, text, generation))

    def event(self, event: dict[str, Any]) -> None:
        """事件を渡す。たまっている文字を先に送ってから送る。"""
        if not self._stopped:
            self._queue.put((_EVENT, event, None))

    def forget(self, generation: int) -> None:
        """閉じた接続の文字の数えを捨てる（接続を閉じたあと、ブリッジが呼ぶ）。列の順に処理するので、先に受け取った文字は今までの数えで送る。"""
        if not self._stopped:
            self._queue.put((_FORGET, generation, None))

    @property
    def thread(self) -> threading.Thread | None:
        return self._thread

    # ---------------------------------------------------------------- 送るスレッド

    def _run(self) -> None:
        pieces: list[str] = []
        size = 0
        generation = 0
        deadline: float | None = None
        totals: dict[int, int] = {}  # 接続ごとの、これまでに受け取った文字の数（端末ログの「受け取った文字の通し番号」と同じ数え方。REQ-45）

        def flush() -> None:
            nonlocal size, deadline
            if pieces:
                text = "".join(pieces)
                pieces.clear()
                text_start = totals.get(generation, 0) - len(text)
                for start in range(0, len(text), self._max_chars):
                    part = text[start:start + self._max_chars]
                    # end：この知らせの最後の文字の次の通し番号（始まりは end - chars）。画面が「端末のこの位置へ」の対応を覚えるのに使う
                    self._deliver({"type": "output", "text": part, "chars": len(part), "gen": generation,
                                   "end": text_start + start + len(part)})
            size = 0
            deadline = None

        while True:
            timeout = None if deadline is None else max(deadline - time.monotonic(), 0.0)
            try:
                kind, payload, extra = self._queue.get(timeout=timeout)
            except queue.Empty:
                flush()
                continue
            if kind == _STOP:
                flush()
                return
            if kind == _EVENT:
                flush()
                self._deliver(payload)
                continue
            if kind == _FORGET:
                if pieces and payload == generation:
                    flush()
                totals.pop(payload, None)  # 閉じた接続の数えを持ち続けない
                continue
            if pieces and extra != generation:
                flush()
            generation = extra
            if not pieces:
                deadline = time.monotonic() + self._flush_seconds
            pieces.append(payload)
            totals[generation] = totals.get(generation, 0) + len(payload)
            size += len(payload)
            if size >= self._max_chars or (deadline is not None and time.monotonic() >= deadline):
                flush()

    def _deliver(self, event: dict[str, Any]) -> None:
        try:
            self._send(receive_script(event))
        except Exception:  # noqa: BLE001 - 窓が閉じた後などの失敗で止まらない
            pass
