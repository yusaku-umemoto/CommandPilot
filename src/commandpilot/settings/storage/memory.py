"""メモリの置き場所（REQ-33。ADR-0028 決定5）：機器一覧・資格情報の一覧・登録コマンド・ホスト鍵の記録を、手元のフォルダに書かず、メモリの上だけに置く。

モード②（ファイルがあれば覚える）・③（閉じたら必ず忘れる）の起動のときに、決めたファイルの場所（devices.json・credentials.toml・commands.toml・
known_hosts.json）を「メモリに置く」と登録する。登録した場所の読み書きは、メモリの中のバイト列だけになる（手元には何もできない）。
読み書きの口（settings/devices/store.py など）が、この部品に「その場所はメモリか」を聞いて分かれる。メモリに置く場所でなければ、
今のファイルの処理をそのまま通る（モード①の動きは変わらない）。

- **プロセスに1つ**。画面と CLI の起動のときに登録する。テストは毎回 ``release`` で空に戻す
- **ほかの commandpilot のモジュールを import しない**（末端の部品。端末の層からも import される）。ファイルを置き換える処理は持たない
- 「まだ使えない」の状態（``set_ready(False)``）：②で合言葉を待っている間・前回のファイルが無いと知らせている間。書き込みを断り、理由を出す
- 「手元を見る」の印（``local_view``）：そのスレッドの中だけ、登録を無いものとして扱う（手元のファイルを直接読み書きする）。
  使うのは、モードの切り替えで手元の設定を読む・手元へ戻すときだけ
- 書き込みの知らせ（``add_listener``）：書かれるたびに呼ぶ（②の書き戻しが使う）。``batch`` の中では、最後に1回だけ呼ぶ。``muted`` の中では呼ばない
"""

from __future__ import annotations

import hashlib
import os
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

NOT_READY_MESSAGE = "先に前回のファイルの扱いを選んでください（まだ設定を書き込めません）"


class StorageNotReady(OSError):
    """メモリの置き場所がまだ使えない（②で、前回のファイルの扱いが決まっていない）。``OSError`` なので、読み書きの口は「書けません」の誤りにする。"""

    def __init__(self, message: str = NOT_READY_MESSAGE) -> None:
        super().__init__(0, message)


_LOCK = threading.RLock()
_data: dict[str, bytes | None] = {}
_ready = True
_ready_reason = NOT_READY_MESSAGE
_listeners: list[Callable[[tuple[str, ...]], None]] = []
_local = threading.local()


def _key(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _depth(name: str) -> int:
    return getattr(_local, name, 0)


def _bump(name: str, delta: int) -> None:
    setattr(_local, name, _depth(name) + delta)


# ---- 登録 ----
def place(paths: Iterable[Path | str]) -> None:
    """これらの場所をメモリに置く（中身は空から始まる）。それまでの登録は捨てる。使える状態にする。"""
    global _ready
    with _LOCK:
        _data.clear()
        for path in paths:
            _data[_key(path)] = None
        _ready = True


def release() -> None:
    """登録をすべて外し、メモリの中身を捨てる。使える状態に戻す（書き込みの知らせの受け手は、そのまま残す）。"""
    global _ready
    with _LOCK:
        _data.clear()
        _ready = True


def reset() -> None:
    """登録・中身・書き込みの知らせの受け手を、すべて捨てる（テストの後始末）。"""
    release()
    with _LOCK:
        _listeners.clear()


def is_active() -> bool:
    """メモリに置く場所が1つでもあるか（このスレッドの「手元を見る」の中でも、登録そのものがあれば真）。"""
    with _LOCK:
        return bool(_data)


def is_placed(path: Path | str) -> bool:
    """この場所はメモリに置いてあるか。「手元を見る」の中のスレッドでは、いつも偽。"""
    if _depth("local") > 0:
        return False
    with _LOCK:
        return _key(path) in _data


def placed_keys() -> tuple[str, ...]:
    with _LOCK:
        return tuple(sorted(_data))


# ---- 使える状態 ----
def set_ready(ready: bool, reason: str = NOT_READY_MESSAGE) -> None:
    global _ready, _ready_reason
    with _LOCK:
        _ready = ready
        _ready_reason = reason


def is_ready() -> bool:
    with _LOCK:
        return _ready


# ---- 読み書き ----
def read(path: Path | str) -> bytes | None:
    """メモリの中身。まだ何も書かれていなければ ``None``（ファイルが無いのと同じ）。"""
    with _LOCK:
        return _data.get(_key(path))


def write(path: Path | str, data: bytes) -> None:
    """メモリへ書く。使えない状態なら ``StorageNotReady``。登録していない場所なら ``KeyError``。"""
    key = _key(path)
    with _LOCK:
        if key not in _data:
            raise KeyError("メモリに置く場所ではありません")
        if not _ready:
            raise StorageNotReady(_ready_reason)
        _data[key] = bytes(data)
    notify(key)


def digest(path: Path | str) -> str:
    """メモリの中身の SHA-256（無ければ空文字）。計画のあとに変わっていないかを見る印。"""
    data = read(path)
    return hashlib.sha256(data).hexdigest() if data is not None else ""


def snapshot_digest() -> str:
    """メモリに置いた全部の場所の中身の印（確認の窓を出したあとに、中身が変わっていないかを見る）。"""
    with _LOCK:
        total = hashlib.sha256()
        for key in sorted(_data):
            data = _data[key]
            total.update(key.encode("utf-8"))
            total.update(b"\0" if data is None else hashlib.sha256(data).digest())
        return total.hexdigest()


# ---- 書き込みの知らせ ----
def add_listener(listener: Callable[[tuple[str, ...]], None]) -> None:
    with _LOCK:
        if listener not in _listeners:
            _listeners.append(listener)


def remove_listener(listener: Callable[[tuple[str, ...]], None]) -> None:
    with _LOCK:
        if listener in _listeners:
            _listeners.remove(listener)


def _pending() -> set[str]:
    pending = getattr(_local, "pending", None)
    if pending is None:
        pending = set()
        _local.pending = pending
    return pending


def notify(key: str) -> None:
    """書かれたことを知らせる（``batch`` の中なら、最後に1回。``muted`` の中なら何もしない）。メモリの保管庫も、これを呼ぶ。"""
    if _depth("muted") > 0:
        return
    if _depth("batch") > 0:
        _pending().add(key)
        return
    _call((key,))


def _call(keys: tuple[str, ...]) -> None:
    with _LOCK:
        listeners = list(_listeners)
    for listener in listeners:
        try:
            listener(keys)
        except Exception:  # noqa: BLE001 - 受け手は、自分で失敗を覚える。書き込みそのものは成功している
            pass


@contextmanager
def batch() -> Iterator[None]:
    """この中の書き込みの知らせを、外へ出るときに1回にまとめる（取り込みのように、何か所も書く処理）。"""
    _bump("batch", 1)
    try:
        yield
    finally:
        _bump("batch", -1)
        if _depth("batch") == 0:
            pending = _pending()
            keys = tuple(sorted(pending))
            pending.clear()
            if keys and _depth("muted") == 0:
                _call(keys)


@contextmanager
def muted() -> Iterator[None]:
    """この中の書き込みは、知らせない（起動のとき、読んだ中身をメモリへ入れるだけのとき）。"""
    _bump("muted", 1)
    try:
        yield
    finally:
        _bump("muted", -1)


@contextmanager
def local_view() -> Iterator[None]:
    """「手元を見る」：このスレッドの中だけ、メモリの登録を無いものとして、手元のファイルを直接読み書きする。"""
    _bump("local", 1)
    try:
        yield
    finally:
        _bump("local", -1)
