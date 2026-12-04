"""標準入力が閉じられたかを見る見張り役（シリーズの合意 7章：止める合図は標準入力を閉じることだけ）。

別のスレッドで標準入力を最後まで読み、閉じたら印を立てる。読んだ中身は使わない（捨てる）。
読めない（閉じた・無効な標準入力）ときも、閉じたとみなす。スレッドは daemon で、終了を待たない（読みで止まっていてもプロセスは終われる）。
"""

from __future__ import annotations

import threading
from typing import Any

_READ_SIZE = 4096


class StdinWatch:
    def __init__(self, stream: Any) -> None:
        self._stream = stream
        self._closed = threading.Event()
        self._thread = threading.Thread(target=self._run, name="pilot-call-stdin-watch", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def is_closed(self) -> bool:
        """標準入力が閉じられたか。"""
        return self._closed.is_set()

    def wait_closed(self, timeout: float | None = None) -> bool:
        """閉じられるのを待つ（テスト用）。閉じられたら真。"""
        return self._closed.wait(timeout)

    def _run(self) -> None:
        reader = getattr(self._stream, "buffer", self._stream)
        read = getattr(reader, "read1", None) or reader.read
        try:
            while read(_READ_SIZE):
                pass
        except (OSError, ValueError):
            pass
        finally:
            self._closed.set()
