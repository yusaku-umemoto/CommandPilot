"""ファイルのロック（排他）。Mac は ``fcntl``、Windows は ``msvcrt``。標準ライブラリだけ。

呼び出し回数の数えるファイル（llm/gateway/usage.py）と、作業記録の排他（tasks/record.py）、設定・機器一覧の読み直して書く間の排他が使う。
ロックは開いたファイルごと（同じプロセスの別のハンドルとも排他になる）。ロックを持ったまま落ちたときは、OS が放す。
取れるまで待つ（Mac の ``flock`` と同じ）。Windows の ``msvcrt.locking(LK_LOCK)`` は1秒おき10回で諦めてしまうので、
こちらで短い間隔でやり直し、十分長い上限（``WINDOWS_LOCK_TIMEOUT``）を過ぎたときだけ ``OSError`` にする。
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO

WINDOWS_LOCK_TIMEOUT = 300.0  # Windows で、ロックが取れるまで待つ上限の秒（持ち主が居なくならない限り取れる長さ）
WINDOWS_LOCK_INTERVAL = 0.05  # やり直しの間隔の秒


def retry_until(
    attempt: Callable[[], None],
    *,
    timeout: float = WINDOWS_LOCK_TIMEOUT,
    interval: float = WINDOWS_LOCK_INTERVAL,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """``attempt`` が ``OSError`` を出さなくなるまで、``interval`` 秒おきにやり直す。``timeout`` 秒を過ぎたら最後の ``OSError`` を出す。
    Windows の ``msvcrt.locking`` を包むために使う（Mac でも試せるように、ここに分けてある）。"""
    deadline = clock() + timeout
    while True:
        try:
            attempt()
            return
        except OSError:
            if clock() >= deadline:
                raise
            sleep(interval)


if sys.platform == "win32":  # pragma: no cover - Windows だけ
    import msvcrt

    def lock(handle: IO[bytes]) -> None:
        def attempt() -> None:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

        retry_until(attempt)

    def unlock(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def lock(handle: IO[bytes]) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)

    def unlock(handle: IO[bytes]) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


# ---- 読んで書き直す間の排他（プロセスをまたぐ）----
_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.RLock] = {}
_LOCAL = threading.local()  # このスレッドが今持っているロックの深さ（入れ子のとき、ファイルのロックを掛け直さない）


def lock_file_of(path: Path) -> Path:
    """``path`` を書き直す間の排他に使う、隣のロックファイル（``.<名前>.lock``）。本体のファイルには掛けない（置き換えで消えるため）。"""
    return path.with_name(f".{path.name}.lock")


@contextmanager
def locked(path: Path) -> Iterator[None]:
    """``path``（config.toml・devices.json など）を「読んで・変えて・書く」間、ほかのプロセス・スレッドと排他にする。入れ子にしてよい。
    ロックは隣のロックファイル（``lock_file_of``）に掛ける。開けない・取れないときは ``OSError``。"""
    key = str(path.absolute())
    with _GUARD:
        thread_lock = _THREAD_LOCKS.setdefault(key, threading.RLock())
    with thread_lock:
        depths: dict[str, int] = _LOCAL.__dict__.setdefault("depths", {})
        if depths.get(key, 0) > 0:
            depths[key] += 1
            try:
                yield
            finally:
                depths[key] -= 1
            return
        lock_path = lock_file_of(path)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(lock_path, "a+b")  # noqa: SIM115 - 下で閉じる
        try:
            lock(handle)
            depths[key] = 1
            try:
                yield
            finally:
                depths[key] = 0
                unlock(handle)
        finally:
            handle.close()
