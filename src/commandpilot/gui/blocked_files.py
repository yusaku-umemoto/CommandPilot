"""Windows：「ネットから来た」印（Zone.Identifier）の付いた部品のせいで画面を開けないときに、理由と直し方を日本語で出す。

ブラウザで取った ZIP を、プロパティの「許可する」なしで展開すると、中のファイル全部に印が付く。.NET Framework は印の付いた DLL を読まないので、
画面の部品（pythonnet・WebView2）が読めず、英語のエラーで止まる（2026-12-04 に Windows 11 で確かめた）。
**印は外さない**（Windows の保護を外すことになるため）。見つけて知らせるだけ。画面を開けなかったときにだけ見る（開けるときは何もしない）。
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Final

STREAM: Final = ":Zone.Identifier"  # NTFS の代替データストリーム。中身は ini の形（[ZoneTransfer]・ZoneId=3）
UNTRUSTED_ZONES: Final = frozenset({"3", "4"})  # 3：インターネット、4：制限付きサイト
MB_ICONERROR: Final = 0x10

MESSAGE: Final = """CommandPilot の画面を開けませんでした。

展開したファイルに、Windows の「インターネットから取得した」という印が付いているため、必要なファイルを読み込めません。

次の手順で、展開し直してください。
1. すでに使っていたときは、CommandPilot.exe の隣の settings と data のフォルダを、別の場所へ移します（設定とログが入っています）。その後、CommandPilot を展開したフォルダを消します
2. ダウンロードした ZIP を右クリックし、「プロパティ」を開きます
3. 「許可する」にチェックを入れて、［OK］を押します
4. ZIP をもう一度展開します。手順1で移したフォルダがあれば、CommandPilot.exe の隣に戻します
5. CommandPilot.exe を開きます"""


def _read_stream(path: Path) -> str:
    """印の中身。印が無い・読めないなら空。"""
    try:
        with open(f"{path}{STREAM}", encoding="utf-8", errors="replace") as file:
            return file.read(4096)
    except OSError:
        return ""


def is_blocked(text: str) -> bool:
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key.strip().lower() == "zoneid":
            return value.strip() in UNTRUSTED_ZONES
    return False


def has_blocked_parts(folder: Path, read: Callable[[Path], str] = _read_stream) -> bool:
    """配布物の部品のフォルダ（_internal）に、印の付いた DLL が1つでもあるか。"""
    return any(is_blocked(read(path)) for path in folder.rglob("*.dll"))


def _show(text: str) -> None:
    import ctypes  # noqa: PLC0415 - Windows だけ

    ctypes.windll.user32.MessageBoxW(None, text, "CommandPilot", MB_ICONERROR)  # type: ignore[attr-defined]


def explain(show: Callable[[str], None] = _show, read: Callable[[Path], str] = _read_stream) -> bool:
    """画面を開けなかったときに呼ぶ。配布物の Windows 版で、印の付いた部品があれば、直し方を出して True。ほかは何もせず False。"""
    folder = getattr(sys, "_MEIPASS", None)
    if sys.platform != "win32" or not getattr(sys, "frozen", False) or not folder:
        return False
    if not has_blocked_parts(Path(folder), read):
        return False
    show(MESSAGE)
    return True
