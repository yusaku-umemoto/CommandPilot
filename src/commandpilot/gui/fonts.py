"""その PC に入っている等幅のフォントの名前を OS から集める（REQ-70。設定の窓「表示とキー」のフォント名のプルダウン）。

追加のライブラリは入れない（``clipboard.py`` と同じ作り）。

- Mac：AppKit の ``NSFontManager``（今も依存に入っている pyobjc-framework-Cocoa）で、等幅の印（``NSFixedPitchFontMask``）の付いたフォントを集め、
  ファミリーの名前にする。ファミリーに等幅でない書体が混ざるとき（``Osaka−等幅`` など）は、その書体の表示名を使う
- Windows：ctypes で ``EnumFontFamiliesExW`` を呼び、``FIXED_PITCH`` の書体だけを集める。「@」で始まる縦書き用の名前は外す
- 重なりを除いて、名前の順（大文字・小文字を区別しない）に並べる
- 集められないとき（pyobjc が無い・API が失敗・ほかの OS）は、今の既定の候補（``default_font_families``）だけを返す

読むだけで、フォントを入れたり消したりしない。AppKit は関数の中で読み込む（pyobjc が無くても、このモジュールは読み込める）。
"""

from __future__ import annotations

import sys
import unicodedata
from collections.abc import Callable, Iterable
from typing import Any, Final, Protocol

from commandpilot.settings.config import default_font_families

FIXED_PITCH: Final = 1  # LOGFONT.lfPitchAndFamily の下 2 ビット（FIXED_PITCH）
PITCH_MASK: Final = 0x3
DEFAULT_CHARSET: Final = 1
MAX_FONT_NAMES: Final = 500  # 画面へ返す数の上限（異常に多いときの歯止め）


class WindowsFontApi(Protocol):
    """Windows のフォントを数える API の口（テストでは偽物に差し替える）。"""

    def enum_families(self) -> Iterable[tuple[str, int]]:
        """(書体の名前, lfPitchAndFamily) の並び。同じ名前が文字セットごとに重なって出てよい。"""
        ...


def _load_appkit() -> Any | None:
    try:
        import AppKit  # type: ignore[import-not-found]
    except ImportError:
        return None
    return AppKit


def mac_families(load_appkit: Callable[[], Any | None] = _load_appkit) -> list[str] | None:
    """Mac：等幅のフォントのファミリーの名前。pyobjc が無い・読めないときは None。"""
    appkit = load_appkit()
    if appkit is None:
        return None
    try:
        manager = appkit.NSFontManager.sharedFontManager()
        mask = appkit.NSFixedPitchFontMask
        found: list[str] = []
        for postscript_name in manager.availableFontNamesWithTraits_(mask):
            font = appkit.NSFont.fontWithName_size_(str(postscript_name), 12.0)
            if font is None:
                continue
            family = str(font.familyName())
            members = manager.availableMembersOfFontFamily_(family) or []
            all_fixed = bool(members) and all(int(member[3]) & int(mask) for member in members)
            found.append(family if all_fixed else str(font.displayName()))
    except Exception:  # noqa: BLE001 - 集められなかったことだけを呼び出し元へ返す
        return None
    return found


class _CtypesWindowsFonts:
    """本物の Windows のフォントの API（Windows でだけ作る）。"""

    def enum_families(self) -> Iterable[tuple[str, int]]:
        import ctypes
        from ctypes import wintypes

        class LOGFONTW(ctypes.Structure):
            _fields_ = [
                ("lfHeight", wintypes.LONG), ("lfWidth", wintypes.LONG), ("lfEscapement", wintypes.LONG),
                ("lfOrientation", wintypes.LONG), ("lfWeight", wintypes.LONG), ("lfItalic", wintypes.BYTE),
                ("lfUnderline", wintypes.BYTE), ("lfStrikeOut", wintypes.BYTE), ("lfCharSet", wintypes.BYTE),
                ("lfOutPrecision", wintypes.BYTE), ("lfClipPrecision", wintypes.BYTE), ("lfQuality", wintypes.BYTE),
                ("lfPitchAndFamily", wintypes.BYTE), ("lfFaceName", wintypes.WCHAR * 32),
            ]

        callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.POINTER(LOGFONTW), ctypes.c_void_p, wintypes.DWORD, wintypes.LPARAM)
        user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)  # type: ignore[attr-defined]
        user32.GetDC.argtypes = [wintypes.HWND]
        user32.GetDC.restype = wintypes.HDC
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        gdi32.EnumFontFamiliesExW.argtypes = [wintypes.HDC, ctypes.POINTER(LOGFONTW), callback_type, wintypes.LPARAM, wintypes.DWORD]
        gdi32.EnumFontFamiliesExW.restype = ctypes.c_int
        found: list[tuple[str, int]] = []

        def collect(logfont: Any, _metric: Any, _kind: int, _param: int) -> int:
            item = logfont.contents
            found.append((str(item.lfFaceName), int(item.lfPitchAndFamily)))
            return 1  # 続ける

        callback = callback_type(collect)
        query = LOGFONTW()
        query.lfCharSet = DEFAULT_CHARSET
        query.lfFaceName = ""  # 空＝すべての書体
        context = user32.GetDC(None)
        if not context:
            raise OSError("画面の情報を取得できません")
        try:
            gdi32.EnumFontFamiliesExW(context, ctypes.byref(query), callback, 0, 0)
        finally:
            user32.ReleaseDC(None, context)
        return found


def windows_families(api: WindowsFontApi | None = None) -> list[str] | None:
    """Windows：等幅（FIXED_PITCH）の書体の名前。「@」で始まる縦書き用は外す。API が使えないときは None。"""
    try:
        api = api if api is not None else _CtypesWindowsFonts()
        entries = list(api.enum_families())
    except Exception:  # noqa: BLE001
        return None
    return [name for name, pitch in entries if name and not name.startswith("@") and (int(pitch) & PITCH_MASK) == FIXED_PITCH]


def _tidy(names: Iterable[str]) -> list[str]:
    """空・制御文字を含む名前を外し、重なりを除いて並べる。並びは NFKC でそろえた名前（全角の英数字は半角）で、大文字・小文字を区別しない。出す名前は変えない。"""
    unique: dict[str, str] = {}
    for name in names:
        text = str(name).strip()
        if not text or any(ord(char) < 0x20 or ord(char) == 0x7F for char in text):
            continue
        unique.setdefault(text.casefold(), text)
    return sorted(unique.values(), key=lambda text: (unicodedata.normalize("NFKC", text).casefold(), text))[:MAX_FONT_NAMES]


def monospace_font_choices(platform: str | None = None, *, mac: Callable[[], list[str] | None] | None = None,
                           windows: Callable[[], list[str] | None] | None = None) -> list[str]:
    """その PC の等幅のフォントの名前の一覧（重なり無し・名前の順）。集められないとき・ほかの OS・1つも見つからないときは、今の既定の候補。"""
    platform = sys.platform if platform is None else platform
    collected: list[str] | None
    if platform == "darwin":
        collected = (mac or mac_families)()
    elif platform == "win32":
        collected = (windows or windows_families)()
    else:
        collected = None
    tidy = _tidy(collected) if collected else []
    return tidy if tidy else list(default_font_families(platform))


__all__ = ["mac_families", "monospace_font_choices", "windows_families"]
