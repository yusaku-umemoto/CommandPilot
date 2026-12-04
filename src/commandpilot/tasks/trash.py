"""ごみ箱へ移す口（作業の記録の退避の ``records-delete`` の ``method: trash``。REQ-61）。

結果は3つだけ：``TRASHED``（移した）・``UNAVAILABLE``（ごみ箱へ移せない場所・仕組み。**完全には消さない**）・``FAILED``（OS が断った。権限・ロックなど）。
どの場合も、完全に消すほうへは切り替えない。依存のライブラリは増やさない（Windows は ctypes、Mac は pyobjc の Foundation。pyproject.toml にすでにある）。

- **Windows**：``SHFileOperationW`` の ``FOF_ALLOWUNDO`` だけでは、ネットワークの共有などごみ箱の無い場所で、確かめなしに完全に消えることがある。
  次の3つを重ね、1つでも合わなければ移さず ``UNAVAILABLE`` にする（DriftPilot REQ-387 と同じ。driftpilot-dev d015583）
  1. 固定のディスクである（``GetDriveTypeW`` が ``DRIVE_FIXED``）
  2. ``SHQueryRecycleBinW`` が成功する（その場所にごみ箱がある）
  3. ``FOF_WANTNUKEWARNING`` を付ける（完全に消えるときは、消さずに取りやめになる＝ ``fAnyOperationsAborted``。これも ``UNAVAILABLE``）
  付ける印：``FOF_ALLOWUNDO``・``FOF_WANTNUKEWARNING``・``FOF_NOCONFIRMATION``・``FOF_SILENT``・``FOF_NOERRORUI``。失敗の番号が返ったら ``FAILED``
- **Mac**：``NSFileManager.trashItemAtURL_resultingItemURL_error_``。Foundation が無い・ごみ箱の無い場所（``NSFeatureUnsupportedError``）は ``UNAVAILABLE``、
  権限などは ``FAILED``
- 構造体 SHQUERYRBINFO・SHFILEOPSTRUCTW は、32 ビットのときだけ 1 バイトに詰める（query_info_type・file_op_type。64 ビットは自然な並びで 24 バイト）
- ほかの OS：``UNAVAILABLE``

OS の口（``WindowsShell``・``MacTrash``）は差し替えられる（テストは偽物を渡す。本物のごみ箱は使わない）。
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

TRASHED: Final = "trashed"
UNAVAILABLE: Final = "unavailable"
FAILED: Final = "failed"

DRIVE_FIXED: Final = 3
FO_DELETE: Final = 0x0003
FOF_SILENT: Final = 0x0004
FOF_NOCONFIRMATION: Final = 0x0010
FOF_ALLOWUNDO: Final = 0x0040
FOF_NOERRORUI: Final = 0x0400
FOF_WANTNUKEWARNING: Final = 0x4000
RECYCLE_FLAGS: Final = FOF_ALLOWUNDO | FOF_WANTNUKEWARNING | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI

NS_FEATURE_UNSUPPORTED_ERROR: Final = 3328  # NSCocoaErrorDomain：この場所はごみ箱に対応していない


class WindowsShell(Protocol):
    """Windows の OS の口（偽物に差し替えられる）。"""

    def drive_type(self, root: str) -> int:
        """``GetDriveTypeW``（ルートは ``C:\\`` や ``\\\\server\\share\\``）。"""

    def query_recycle_bin(self, root: str) -> bool:
        """``SHQueryRecycleBinW`` が成功したか。"""

    def file_operation(self, path: str, flags: int) -> tuple[int, bool]:
        """``SHFileOperationW``（``FO_DELETE``）。(戻り値, ``fAnyOperationsAborted``)。"""


class MacTrash(Protocol):
    """Mac の OS の口（偽物に差し替えられる）。"""

    def trash(self, path: str) -> tuple[bool, int | None]:
        """ごみ箱へ移す。(移せたか, 失敗したときの NSCocoaErrorDomain の番号)。Foundation が無ければ ``ImportError`` を上げる。"""


@dataclass(frozen=True)
class TrashSystem:
    platform: str
    windows: WindowsShell | None = None
    mac: MacTrash | None = None
    windows_root: Callable[[Path], str | None] | None = None  # ファイルのあるドライブのルート（差し替え用。省略は OS のパスの決め方）


def default_system() -> TrashSystem:
    return TrashSystem(sys.platform, _RealWindowsShell() if sys.platform == "win32" else None, _RealMacTrash() if sys.platform == "darwin" else None)


def trash_file(path: Path, system: TrashSystem | None = None) -> str:
    """ファイル1つをごみ箱へ移す。``TRASHED``・``UNAVAILABLE``・``FAILED`` のどれか。完全に消すほうへは切り替えない。"""
    system = system or default_system()
    if system.platform == "win32":
        return _trash_windows(path, system.windows, system.windows_root or _windows_root) if system.windows is not None else UNAVAILABLE
    if system.platform == "darwin":
        return _trash_mac(path, system.mac) if system.mac is not None else UNAVAILABLE
    return UNAVAILABLE


def _windows_root(path: Path) -> str | None:
    """ファイルのあるドライブのルート（ドライブ文字か、ネットワークの共有の名前に区切りを足したもの）。ドライブが無ければ None。"""
    drive, _ = os.path.splitdrive(os.path.abspath(path))
    return drive + "\\" if drive else None


def _trash_windows(path: Path, shell: WindowsShell, root_of: Callable[[Path], str | None]) -> str:
    root = root_of(path)
    if root is None:
        return UNAVAILABLE
    try:
        if shell.drive_type(root) != DRIVE_FIXED:
            return UNAVAILABLE
        if not shell.query_recycle_bin(root):
            return UNAVAILABLE
        code, aborted = shell.file_operation(str(os.path.abspath(path)), RECYCLE_FLAGS)
    except OSError:
        return FAILED
    if aborted:
        return UNAVAILABLE
    return TRASHED if code == 0 else FAILED


def _trash_mac(path: Path, mac: MacTrash) -> str:
    try:
        moved, error_code = mac.trash(str(path))
    except ImportError:
        return UNAVAILABLE
    except OSError:
        return FAILED
    if moved:
        return TRASHED
    return UNAVAILABLE if error_code == NS_FEATURE_UNSUPPORTED_ERROR else FAILED


class _RealMacTrash:
    def trash(self, path: str) -> tuple[bool, int | None]:  # pragma: no cover - Mac だけ（本物のごみ箱）
        from Foundation import NSFileManager, NSURL  # noqa: PLC0415 - Mac の pyobjc

        url = NSURL.fileURLWithPath_(path)
        moved, _, error = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(url, None, None)
        if moved:
            return True, None
        return False, int(error.code()) if error is not None else None


def _pack_for(pointer_size: int) -> int:
    """Windows の定義（shellapi.h）：1 バイトに詰めるのは 32 ビットのときだけ。64 ビットは自然な並び（8）。"""
    return 1 if pointer_size == 4 else 8


def query_info_type(pointer_size: int | None = None) -> type:
    """SHQUERYRBINFO（cbSize・i64Size・i64NumItems）。32 ビットは 20 バイト、64 ビットは自然な並びの 24 バイト（DriftPilot d015583 と同じ）。"""
    import ctypes

    size = ctypes.sizeof(ctypes.c_void_p) if pointer_size is None else pointer_size

    class QueryInfo(ctypes.Structure):
        _layout_ = "ms"  # Windows と同じ並べ方（Python 3.14 は _pack_ だけだと警告する。Windows ではもともとこの並べ方）
        _pack_ = _pack_for(size)
        _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]

    return QueryInfo


def file_op_type(pointer_size: int | None = None) -> type:
    """SHFILEOPSTRUCTW。詰め方は query_info_type と同じ決まり。"""
    import ctypes
    from ctypes import wintypes

    size = ctypes.sizeof(ctypes.c_void_p) if pointer_size is None else pointer_size

    class FileOp(ctypes.Structure):
        _layout_ = "ms"  # Windows と同じ並べ方（Python 3.14 は _pack_ だけだと警告する。Windows ではもともとこの並べ方）
        _pack_ = _pack_for(size)
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", ctypes.c_uint32),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", ctypes.c_int32),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    return FileOp


class _RealWindowsShell:  # pragma: no cover - Windows だけ
    def drive_type(self, root: str) -> int:
        import ctypes

        return int(ctypes.windll.kernel32.GetDriveTypeW(root))

    def query_recycle_bin(self, root: str) -> bool:
        import ctypes

        query_info = query_info_type()
        info = query_info()
        info.cbSize = ctypes.sizeof(query_info)
        return int(ctypes.windll.shell32.SHQueryRecycleBinW(root, ctypes.byref(info))) == 0

    def file_operation(self, path: str, flags: int) -> tuple[int, bool]:
        import ctypes
        from ctypes import wintypes

        file_op = file_op_type()
        source = ctypes.create_unicode_buffer(path + "\0")  # 末尾が二重の NUL になる
        operation = file_op()
        operation.wFunc = FO_DELETE
        operation.pFrom = ctypes.cast(source, wintypes.LPCWSTR)
        operation.fFlags = flags
        code = int(ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation)))
        return code, bool(operation.fAnyOperationsAborted)
