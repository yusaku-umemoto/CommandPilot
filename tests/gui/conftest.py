"""画面を開くテスト（ui の印）の窓を、見えない・前に出ない形で動かす。

テストの窓が作業中の画面の前に出ると、邪魔になるうえに、打っているキーがテストの窓に入って結果も変わる。
ここで子のプロセスの頭に UNSEEN を足すので、テストの側は何もしなくてよい。窓を見ながら調べたいときは、環境変数 COMMANDPILOT_UI_SHOW=1 を付けて流す。
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

SHOW_ENV = "COMMANDPILOT_UI_SHOW"

# Mac：Dock に出さず、アプリを前に出さず、窓は透明・キーを受けない・クリックは下へ通す。
# 隠れた窓は WebKit が描くのを止めるので、その見張りも切る（大きさの計算とタイマーは、見えている窓と同じに動く）
UNSEEN = '''
import sys as _sys
if _sys.platform == "darwin":
    import AppKit as _AppKit
    _RealApplication = _AppKit.NSApplication

    class _QuietApp:
        def __init__(self, app):
            self._app = app
            app.setActivationPolicy_(1)
        def setActivationPolicy_(self, policy):
            return True
        def activateIgnoringOtherApps_(self, flag):
            return None
        def __getattr__(self, name):
            return getattr(self._app, name)

    class _QuietApplication:
        @staticmethod
        def sharedApplication():
            return _QuietApp(_RealApplication.sharedApplication())

    _AppKit.NSApplication = _QuietApplication
    from webview.platforms import cocoa as _cocoa
    _AppKit.NSApplication = _RealApplication
    _first_show = _cocoa.BrowserView.first_show

    def _unseen_first_show(self):
        self.window.focus = False
        self.window.setAlphaValue_(0.0)
        self.window.setIgnoresMouseEvents_(True)
        if self.webview.respondsToSelector_("_setWindowOcclusionDetectionEnabled:"):
            self.webview._setWindowOcclusionDetectionEnabled_(False)
        self.window.orderFrontRegardless()
        self.hidden = True
        _first_show(self)

    _cocoa.BrowserView.first_show = _unseen_first_show
'''


@pytest.fixture(autouse=True)
def unseen_window(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("ui") is None or os.environ.get(SHOW_ENV) == "1":
        return
    real = subprocess.run

    def run(args, *rest, **options):  # noqa: ANN001, ANN002, ANN003, ANN202 - subprocess.run と同じ形
        if isinstance(args, list) and args[:3] == [sys.executable, "-I", "-c"] and "launch.run(" in args[3]:
            args = [*args[:3], UNSEEN + args[3], *args[4:]]
            # 保管庫は、何も覚えない偽物にする（動かした人の本物のキーチェーン・資格情報マネージャーに触らない）
            options["env"] = {**(options.get("env") or os.environ), "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring"}
        return real(args, *rest, **options)

    monkeypatch.setattr(subprocess, "run", run)
