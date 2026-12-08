"""動いている間のアイコン（REQ-76。ADR-0040 決定1・決定3）。

配る物のアイコン（Mac の .app の .icns・Windows の exe の .ico）は、いつもピクセル風（CommandPilot_Business）で、動いている間も書き換えない。
設定 ``[gui] character`` がオンのときだけ、動いている間のアイコン（Mac の Dock、Windows の窓の左上とタスクバー）をキャラクター版
（CommandPilot_Character）にする。オフに戻したらピクセル風に戻す。

REQ-95 件42：Mac の Dock は、渡した画像に余白と角丸をつけない（``.app`` の ``.icns`` は、余白と角丸が画像の中に入っている）。
そこで Mac で動いている間は、ピクセル風は ``.icns`` をそのまま読んで使い（読むだけ。``.app`` の中のファイルは書き換えない）、
キャラクター版は ``.icns`` と同じ余白（1024 のうち 100〜924）と角丸の Mac 用の画像（CommandPilot_Character_Mac_1024.png。
作り方は packaging/mac_running_icon.py）を使う。Windows の ``.ico`` と、ほかの OS の 1024 の png は今のまま。

使い方は2つ。
- 起動のとき：``RunningIcon.startup(オンか)`` が、今の設定を覚えて、``webview.start(icon=…)`` に渡すファイルのパスを返す（``launch.run``）
- 保存のとき：``RunningIcon.follow(オンか, 窓の並び)`` が、覚えている設定と違うときだけ、アイコンを替える（``bridge.Api`` が呼ぶ）

OS ごとの替え方（作り方は、Apple の AppKit と Microsoft の WinForms の文書、pyobjc・pythonnet の使い方にもとづく。書いた形は、この
ファイルの中だけにとどめる。試験は ``RunningIcon`` に偽の口を渡す）。
- Mac：``NSImage`` をファイルから読み、``NSApplication.setApplicationIconImage_`` で Dock のアイコンにする。AppKit の画面の部品は
  メインのスレッドからしか触れないので、``PyObjCTools.AppHelper.callAfter`` でメインのスレッドへ頼む
- Windows：pywebview の窓の ``native``（WinForms の Form）の ``Icon`` を替える。Form は作ったスレッドからしか触れないので、
  ``InvokeRequired`` が真なら ``Form.Invoke``（``System.Action``）で画面のスレッドへ頼む
- ほかの OS・ファイルが無いとき・失敗したとき：何もしない（知らせない。例外を外へ出さない）

pywebview の非公開の記録には触らない（窓は 1 つだけで、あとから窓を作らないため）。日本語の文は持たない（利用者への知らせは出さない）。
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable, Sequence
from importlib import resources
from pathlib import Path
from typing import Any, Final

MAC: Final = "darwin"
WINDOWS: Final = "win32"

ICON_DIR_NAME: Final = "icons"
BUSINESS_ICNS: Final = "CommandPilot_Business.icns"  # .app のファイルのアイコン。Mac で動いている間は、これを読むだけ（ファイルは書き換えない）
BUSINESS_ICO: Final = "CommandPilot_Business.ico"
BUSINESS_PNG: Final = "CommandPilot_Business_1024.png"
CHARACTER_ICO: Final = "CommandPilot_Character.ico"
CHARACTER_PNG: Final = "CommandPilot_Character_1024.png"
CHARACTER_MAC_PNG: Final = "CommandPilot_Character_Mac_1024.png"  # Mac の Dock 用：.icns と同じ余白と角丸（REQ-95）

# 動いている間のアイコンの表：(OS, キャラクターか) → ファイルの名前。Windows は .ico、Mac は余白と角丸のある画像（ピクセル風は .icns）、
# ほかの OS は 1024 の png
_RUNNING_FILES: Final = {
    (WINDOWS, False): BUSINESS_ICO, (WINDOWS, True): CHARACTER_ICO,
    (MAC, False): BUSINESS_ICNS, (MAC, True): CHARACTER_MAC_PNG,
}
_OTHER_FILES: Final = {False: BUSINESS_PNG, True: CHARACTER_PNG}


def icon_dir() -> Path:
    """アイコンのフォルダー（パッケージの中の gui/icons）。"""
    return Path(str(resources.files("commandpilot.gui").joinpath(ICON_DIR_NAME))).resolve()


def icon_name(character: bool, platform: str | None = None) -> str:
    """動いている間のアイコンのファイルの名前。"""
    platform = sys.platform if platform is None else platform
    return _RUNNING_FILES.get((platform, bool(character))) or _OTHER_FILES[bool(character)]


def icon_file(character: bool, platform: str | None = None, folder: Path | None = None) -> Path:
    """動いている間のアイコンのファイル（``webview.start(icon=…)`` に渡す物）。"""
    return (folder if folder is not None else icon_dir()) / icon_name(character, platform)


def set_mac_icon(path: str) -> None:
    """Dock のアイコンを、``path`` の画像に替える。画面の部品なので、メインのスレッドへ頼んで行う。失敗は捨てる。"""
    try:
        from AppKit import NSApplication, NSImage  # noqa: PLC0415 - Mac の部品は、替えるときにだけ読む
        from PyObjCTools.AppHelper import callAfter  # noqa: PLC0415
    except Exception:  # noqa: BLE001 - pyobjc が無い
        return

    def on_main_thread() -> None:
        try:
            image = NSImage.alloc().initWithContentsOfFile_(path)
            if image is not None:  # 読めない画像では、今のアイコンのままにする
                NSApplication.sharedApplication().setApplicationIconImage_(image)
        except Exception:  # noqa: BLE001 - メインのスレッドの中の失敗は捨てる
            pass

    callAfter(on_main_thread)


def set_windows_icon(path: str, windows: Sequence[Any]) -> None:
    """窓（pywebview の窓。``native`` が WinForms の Form）のアイコンを、``path`` の .ico に替える。窓ごとに、失敗したらその窓を飛ばす。"""
    try:
        from System import Action  # type: ignore[import-not-found]  # noqa: PLC0415 - pythonnet の部品は、替えるときにだけ読む
        from System.Drawing import Icon  # type: ignore[import-not-found]  # noqa: PLC0415
    except Exception:  # noqa: BLE001 - pythonnet が無い
        return
    for window in windows:
        try:
            form = getattr(window, "native", None)
            if form is None:  # まだ作られていない・閉じた
                continue
            icon = Icon(path)

            def assign(form: Any = form, icon: Any = icon) -> None:
                form.Icon = icon

            if form.InvokeRequired:  # 呼んでいるのは画面のスレッドではない
                form.Invoke(Action(assign))
            else:
                assign()
        except Exception:  # noqa: BLE001 - その窓は飛ばして、次の窓へ
            continue


class RunningIcon:
    """動いている間のアイコンを、設定に合わせて替える。

    ``platform`` は OS の名前（省くと ``sys.platform``）。``mac_setter(path)`` と ``windows_setter(path, windows)`` は OS に頼む関数
    （省くと本物。試験は偽物を渡す）。``folder`` はアイコンを探すフォルダー（省くと ``icon_dir()``）。
    """

    def __init__(self, *, platform: str | None = None, mac_setter: Callable[[str], None] | None = None,
                 windows_setter: Callable[[str, Sequence[Any]], None] | None = None, folder: Path | None = None) -> None:
        self._platform = sys.platform if platform is None else platform
        self._folder = folder
        mac = mac_setter or set_mac_icon
        windows = windows_setter or set_windows_icon
        # OS ごとの替え方（無い OS は何もしない）
        self._apply: dict[str, Callable[[str, Sequence[Any]], None]] = {
            MAC: lambda path, _windows: mac(path),
            WINDOWS: windows,
        }
        self._lock = threading.Lock()
        self._current: bool | None = None  # いま画面に出している設定（まだ決めていなければ None）

    def startup(self, character: bool) -> str:
        """起動の設定を覚え、``webview.start(icon=…)`` に渡すパスを返す。"""
        with self._lock:
            self._current = bool(character)
        return str(icon_file(bool(character), self._platform, self._folder))

    def follow(self, character: bool, windows: Sequence[Any] = ()) -> None:
        """設定が、覚えているものと違うときだけ、アイコンを替える。例外は外へ出さない。"""
        try:
            wanted = bool(character)
            with self._lock:
                if wanted == self._current:
                    return
                self._current = wanted
            path = icon_file(wanted, self._platform, self._folder)
            apply = self._apply.get(self._platform)
            if apply is not None and path.is_file():
                apply(str(path), list(windows))
        except Exception:  # noqa: BLE001 - 替えられないときは何も知らせない
            pass
