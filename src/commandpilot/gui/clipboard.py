"""OS のクリップボードの文字を Python の側で読む（REQ-31）。

右クリックの貼り付けは、Python に動きを聞いて答えが返った後に、画面の側で ``navigator.clipboard.readText()`` を呼ぶと、
WKWebView（Mac）が「クリックの直後でない」として読ませない。そこで、クリップボードは Python の側で読む（REQ-20 の判断
「画面の側で使えなかったら Python の側で扱う」）。Mac は AppKit の ``NSPasteboard``、Windows は Windows のクリップボードの API
（``user32``・``kernel32``。ctypes）。ほかの OS は「読めない」を返す。

読むだけで、クリップボードへは書かない。読んだ文字は信用しないデータ（貼り付けの流れで、人が確認の設定に従って確かめる）。
AppKit は関数の中で読み込む（pyobjc が無くても、このモジュールは読み込める）。
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from typing import Any, Final, Protocol

CF_UNICODETEXT: Final = 13
OPEN_ATTEMPTS: Final = 5  # ほかのソフトが開いている間は、短く数回試し直す
OPEN_WAIT_SECONDS: Final = 0.02


class WindowsClipboardApi(Protocol):
    """Windows のクリップボードの API の口（テストでは偽物に差し替える）。"""

    def open_clipboard(self) -> bool: ...

    def close_clipboard(self) -> None: ...

    def read_unicode_text(self) -> str | None:
        """開いている間に、文字（CF_UNICODETEXT）を読む。文字が入っていなければ None。"""
        ...


def _load_appkit() -> Any | None:
    try:
        import AppKit  # type: ignore[import-not-found]
    except ImportError:
        return None
    return AppKit


def read_mac(load_appkit: Callable[[], Any | None] = _load_appkit) -> str | None:
    """Mac：NSPasteboard の文字の型を読む。pyobjc が無い・文字が入っていない・読めないときは None。"""
    appkit = load_appkit()
    if appkit is None:
        return None
    try:
        board = appkit.NSPasteboard.generalPasteboard()
        value = board.stringForType_(appkit.NSPasteboardTypeString)
    except Exception:  # noqa: BLE001 - 読めなかったことだけを呼び出し元へ返す
        return None
    return str(value) if value is not None else None


class _CtypesWindowsApi:
    """本物の Windows のクリップボードの API（Windows でだけ作る）。"""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        self._user32.OpenClipboard.argtypes = [wintypes.HWND]
        self._user32.OpenClipboard.restype = wintypes.BOOL
        self._user32.CloseClipboard.restype = wintypes.BOOL
        self._user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        self._user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
        self._user32.GetClipboardData.argtypes = [wintypes.UINT]
        self._user32.GetClipboardData.restype = wintypes.HANDLE
        self._kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        self._kernel32.GlobalLock.restype = wintypes.LPVOID
        self._kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        self._kernel32.GlobalUnlock.restype = wintypes.BOOL

    def open_clipboard(self) -> bool:
        return bool(self._user32.OpenClipboard(None))

    def close_clipboard(self) -> None:
        self._user32.CloseClipboard()

    def read_unicode_text(self) -> str | None:
        if not self._user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        handle = self._user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        pointer = self._kernel32.GlobalLock(handle)
        if not pointer:
            return None
        try:
            return self._ctypes.wstring_at(pointer)
        finally:
            self._kernel32.GlobalUnlock(handle)


def read_windows(api: WindowsClipboardApi | None = None, *, attempts: int = OPEN_ATTEMPTS,
                 wait_seconds: float = OPEN_WAIT_SECONDS, sleep: Callable[[float], None] = time.sleep) -> str | None:
    """Windows：クリップボードを開き、文字（CF_UNICODETEXT）を読んで閉じる。ほかのソフトが開いているときは、短く数回試し直す。
    開けない・文字が入っていないときは None。"""
    try:
        api = api if api is not None else _CtypesWindowsApi()
    except Exception:  # noqa: BLE001
        return None
    for attempt in range(max(attempts, 1)):
        if api.open_clipboard():
            break
        if attempt + 1 < attempts:
            sleep(wait_seconds)
    else:
        return None
    try:
        return api.read_unicode_text()
    except Exception:  # noqa: BLE001
        return None
    finally:
        api.close_clipboard()


def read_clipboard_text(platform: str | None = None) -> str | None:
    """クリップボードの文字を読む。空・文字でないもの・読めないときは None（空の文字は None にする）。"""
    platform = sys.platform if platform is None else platform
    if platform == "darwin":
        text = read_mac()
    elif platform == "win32":
        text = read_windows()
    else:
        text = None
    return text if text else None
