"""使用中の印のファイル（作業の記録の退避。REQ-61、ADR-0034 決定5）。

画面（GUI）が開いている間、データのフォルダに「いま書いているファイルの一覧」を小さな印のファイルとして置く。作業の記録の退避の4つの操作は、
印のファイルの中のプロセスが動いていれば、そこに挙がっているファイルを使用中として扱う（書き出しは写しを入れてよい・消す操作は消さずに ``in_use``）。

**名前と形**（REQ-61 で決めた。Claude の判断）

- 場所と名前：``<データのフォルダ>/in-use/<プロセスの番号>.json``。画面を2つ開いても上書きし合わないよう、プロセスごとに1つ
- 形：``{"schema": "commandpilot.in-use", "schema_version": "1", "pid": <整数>, "started_at": "<時差つきの日時>", "files": ["data/tasks/….jsonl", "data/logs/….log", …]}``
- ``files`` の名前は ZIP の中の名前と同じ付け方（``data/…``・設定でデータのフォルダの外に置いた端末ログは ``logs/…``。``archive.archive_name``）
- 書き方：同じフォルダの一時ファイルに書いてから ``os.replace`` で置き換える（途中の形を読まれない）。画面が閉じるときに消す
- 読み方：``pid`` のプロセスが動いているときだけ使う。動いていない古い印・読めない印は無視する（消さない）

プロセスの番号が別のプロセスに使い回されていると、使用中を多めに見ることになる。消さない側へずれるので、そのままにする。
書けなくても、画面は止めない（``update`` は偽を返すだけ）。
"""

from __future__ import annotations

import json
import os
import re
import sys
import uuid
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Final

IN_USE_DIR_NAME: Final = "in-use"
SCHEMA: Final = "commandpilot.in-use"
SCHEMA_VERSION: Final = "1"
MAX_MARKER_BYTES: Final = 4 * 1024 * 1024
_MARKER_NAME = re.compile(r"[0-9]+\.json")


def marker_path(data_dir: Path, pid: int) -> Path:
    return data_dir / IN_USE_DIR_NAME / f"{pid}.json"


def process_alive(pid: int) -> bool:
    """その番号のプロセスが動いているか。分からなければ（権限で断られたときを含む）動いていると見る。"""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if sys.platform == "win32":  # pragma: no cover - Windows だけ
        return _windows_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _windows_alive(pid: int) -> bool:  # pragma: no cover - Windows だけ
    import ctypes
    from ctypes import wintypes

    process_query_limited_information = 0x1000
    error_access_denied = 5
    still_active = 259
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return ctypes.get_last_error() == error_access_denied
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


class InUseMarker:
    """画面が1つ持つ印のファイル。``update`` で書き直し、``remove`` で消す。"""

    def __init__(self, data_dir: Path, *, pid: int | None = None, now: Callable[[], datetime] | None = None) -> None:
        self._data_dir = data_dir
        self._pid = os.getpid() if pid is None else pid
        self._now = now or (lambda: datetime.now().astimezone())
        self._started_at = self._now().isoformat(timespec="seconds")

    @property
    def path(self) -> Path:
        return marker_path(self._data_dir, self._pid)

    def update(self, files: Iterable[str]) -> bool:
        """書いているファイルの一覧で印を置き直す（同じフォルダの一時ファイルから置き換える）。書けなければ偽（画面は止めない）。"""
        names = sorted({name for name in files if isinstance(name, str) and name})
        document = {
            "schema": SCHEMA,
            "schema_version": SCHEMA_VERSION,
            "pid": self._pid,
            "started_at": self._started_at,
            "files": names,
        }
        target = self.path
        temp = target.with_name(f".{target.stem}-{uuid.uuid4().hex}.tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            data = (json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, target)
            except BaseException:
                try:
                    temp.unlink()
                except OSError:
                    pass
                raise
        except OSError:
            return False
        return True

    def remove(self) -> None:
        """印を消す（無ければ何もしない）。"""
        try:
            self.path.unlink()
        except OSError:
            pass
        try:
            self.path.parent.rmdir()  # 空なら、フォルダも片付ける（ほかの画面の印があれば残る）
        except OSError:
            pass


def read_in_use(data_dir: Path, *, alive: Callable[[int], bool] = process_alive) -> frozenset[str]:
    """動いているプロセスの印に挙がっているファイルの名前（ZIP の中の名前）。古い印・読めない印は無視する（消さない）。"""
    directory = data_dir / IN_USE_DIR_NAME
    try:
        with os.scandir(directory) as entries:
            names = sorted(entry.name for entry in entries if _MARKER_NAME.fullmatch(entry.name))
    except OSError:
        return frozenset()
    used: set[str] = set()
    for name in names:
        path = directory / name
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_MARKER_BYTES:
                continue
            document = json.loads(path.read_bytes().decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError, RecursionError):
            continue
        if not isinstance(document, dict) or document.get("schema") != SCHEMA:
            continue
        pid = document.get("pid")
        files = document.get("files")
        if not isinstance(pid, int) or isinstance(pid, bool) or not isinstance(files, list) or not alive(pid):
            continue
        used.update(item for item in files if isinstance(item, str))
    return frozenset(used)
