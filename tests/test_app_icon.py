"""動いている間のアイコン（REQ-76。ADR-0040 決定3。src/commandpilot/gui/app_icon.py）。OS の口は偽物に替える（本物の Dock・窓は触らない）。

- OS ごと・オンとオフで、選ぶファイルが正しい
- オンで Character、オフに戻すと Business で口が呼ばれる。同じ値なら呼ばない
- 口が例外を出しても止まらない。ほかの OS・ファイルが無いときは何も呼ばない
- 本物の口（Mac の AppKit・Windows の System）は、無い・失敗しても例外を外へ出さない
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from commandpilot.gui import app_icon
from commandpilot.gui.app_icon import RunningIcon, icon_file, icon_name


class Calls:
    """偽の OS の口。呼ばれた物を順に覚える。"""

    def __init__(self) -> None:
        self.mac: list[str] = []
        self.windows: list[tuple[str, list]] = []

    def icon(self, platform: str, **more) -> RunningIcon:
        return RunningIcon(platform=platform, mac_setter=self.mac.append,
                           windows_setter=lambda path, windows: self.windows.append((path, list(windows))), **more)


@pytest.mark.parametrize("platform, character, name", [
    ("darwin", False, "CommandPilot_Business.icns"), ("darwin", True, "CommandPilot_Character_Mac_1024.png"),
    ("win32", False, "CommandPilot_Business.ico"), ("win32", True, "CommandPilot_Character.ico"),
    ("linux", False, "CommandPilot_Business_1024.png"), ("linux", True, "CommandPilot_Character_1024.png"),
])
def test_the_file_is_chosen_by_os_and_by_the_character_setting(platform: str, character: bool, name: str):
    assert icon_name(character, platform) == name
    path = icon_file(character, platform)
    assert path.name == name and path.is_file() and path.is_absolute() and path.parent.name == "icons"


def test_without_a_platform_the_running_os_decides():
    assert icon_name(False) == icon_name(False, sys.platform) and icon_file(True) == icon_file(True, sys.platform)


def test_windows_keeps_the_ico_and_other_systems_keep_the_1024_png():
    """REQ-95：Mac だけ表が変わった。Windows は今の .ico のまま、ほかの OS は今の 1024 の png のまま。"""
    assert [icon_name(c, "win32") for c in (False, True)] == ["CommandPilot_Business.ico", "CommandPilot_Character.ico"]
    for platform in ("linux", "freebsd", "cygwin"):
        assert [icon_name(c, platform) for c in (False, True)] == ["CommandPilot_Business_1024.png", "CommandPilot_Character_1024.png"]
    assert app_icon.BUSINESS_PNG == "CommandPilot_Business_1024.png" and app_icon.CHARACTER_PNG == "CommandPilot_Character_1024.png"


def test_mac_uses_the_icns_but_the_module_never_writes_into_the_app():
    """REQ-95：Mac のピクセル風は .app の .icns を使う。ただし読むだけ（起動したあとに .app の中のファイルを書き換えない決まりは変えない）。"""
    import ast

    assert icon_name(False, "darwin") == app_icon.BUSINESS_ICNS
    source = Path(app_icon.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    called = {node.func.attr for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
    called |= {node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    assert not called & {"write_bytes", "write_text", "unlink", "rename", "replace", "copy", "copy2", "copyfile", "move", "rmtree", "remove", "touch", "save"}
    for node in ast.walk(tree):  # open() も書く形（"w"・"a"・"x"・"+"）では呼ばない
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "open":
            modes = [a.value for a in node.args[1:2] if isinstance(a, ast.Constant)] + [k.value.value for k in node.keywords if k.arg == "mode"]
            assert all(not set(str(m)) & set("wax+") for m in modes)


def test_startup_returns_the_path_for_the_setting_and_remembers_it():
    calls = Calls()
    icon = calls.icon("darwin")
    assert Path(icon.startup(False)).name == "CommandPilot_Business.icns"
    assert Path(RunningIcon(platform="win32").startup(True)).name == "CommandPilot_Character.ico"
    assert calls.mac == [] and calls.windows == []  # 起動のときは口を呼ばない（webview.start(icon=…) に渡すだけ）
    icon.follow(False)  # 起動のときと同じ値なら、何も呼ばない
    assert calls.mac == []


def test_on_switches_to_the_character_and_off_switches_back_on_mac():
    calls = Calls()
    icon = calls.icon("darwin")
    icon.startup(False)
    icon.follow(True)
    assert [Path(p).name for p in calls.mac] == ["CommandPilot_Character_Mac_1024.png"]
    icon.follow(False)
    assert [Path(p).name for p in calls.mac] == ["CommandPilot_Character_Mac_1024.png", "CommandPilot_Business.icns"]
    assert calls.windows == []


def test_on_switches_to_the_character_and_off_switches_back_on_windows_with_the_windows():
    calls = Calls()
    icon = calls.icon("win32")
    icon.startup(False)
    window = object()
    icon.follow(True, [window])
    icon.follow(False, [window])
    assert [(Path(p).name, w) for p, w in calls.windows] == [("CommandPilot_Character.ico", [window]), ("CommandPilot_Business.ico", [window])]
    assert calls.mac == []


def test_the_same_value_does_not_call_the_hook_again():
    calls = Calls()
    icon = calls.icon("darwin")
    icon.startup(True)
    icon.follow(True)
    icon.follow(True)
    assert calls.mac == []
    icon.follow(False)
    icon.follow(False)
    assert len(calls.mac) == 1


def test_a_follow_without_a_startup_switches_once():
    calls = Calls()
    icon = calls.icon("darwin")
    icon.follow(True)
    icon.follow(True)
    assert len(calls.mac) == 1


def test_other_systems_call_nothing():
    calls = Calls()
    icon = calls.icon("linux")
    icon.startup(False)
    icon.follow(True)
    icon.follow(False)
    assert calls.mac == [] and calls.windows == []


def test_a_missing_file_calls_nothing(tmp_path: Path):
    calls = Calls()
    icon = calls.icon("darwin", folder=tmp_path)  # アイコンの無い空のフォルダー
    icon.startup(False)
    icon.follow(True)
    assert calls.mac == []


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_a_hook_that_raises_does_not_stop_anything(platform: str):
    def boom(*_args) -> None:
        raise RuntimeError("OS の口が落ちた")

    icon = RunningIcon(platform=platform, mac_setter=boom, windows_setter=boom)
    icon.startup(False)
    icon.follow(True)  # 例外が外へ出ない
    icon.follow(False)


def test_the_real_hooks_do_not_raise_even_when_the_os_parts_are_missing(monkeypatch):
    """本物の口は、AppKit・System（pythonnet）が読めなくても、窓が無くても、例外を出さない。"""
    monkeypatch.setitem(sys.modules, "AppKit", None)  # import できない
    monkeypatch.setitem(sys.modules, "System", None)
    app_icon.set_mac_icon("/nonexistent/icon.png")
    app_icon.set_windows_icon("/nonexistent/icon.ico", [object(), None])


def test_the_mac_hook_calls_setapplicationiconimage_on_the_main_thread(monkeypatch):
    """Mac の口：メインのスレッドの呼び出し（AppHelper.callAfter）の中で、NSApplication.setApplicationIconImage_ を呼ぶ（AppKit は偽物）。"""
    events: list = []

    class Image:
        @classmethod
        def alloc(cls):
            return cls()

        def initWithContentsOfFile_(self, path):
            events.append(("image", path))
            return ("image", path)

    class Application:
        @classmethod
        def sharedApplication(cls):
            return cls()

        def setApplicationIconImage_(self, image):
            events.append(("set", image))

    fake_appkit = type(sys)("AppKit")
    fake_appkit.NSImage = Image
    fake_appkit.NSApplication = Application
    fake_helper = type(sys)("PyObjCTools.AppHelper")
    fake_helper.callAfter = lambda fn: (events.append(("main-thread",)), fn())
    fake_tools = type(sys)("PyObjCTools")
    fake_tools.AppHelper = fake_helper
    monkeypatch.setitem(sys.modules, "AppKit", fake_appkit)
    monkeypatch.setitem(sys.modules, "PyObjCTools", fake_tools)
    monkeypatch.setitem(sys.modules, "PyObjCTools.AppHelper", fake_helper)
    app_icon.set_mac_icon("/x/icon.png")
    assert events == [("main-thread",), ("image", "/x/icon.png"), ("set", ("image", "/x/icon.png"))]


def _fake_appkit(monkeypatch, image_result, events: list, *, set_raises: bool = False) -> None:
    class Image:
        @classmethod
        def alloc(cls):
            return cls()

        def initWithContentsOfFile_(self, path):
            events.append(("read", path))
            return image_result

    class Application:
        @classmethod
        def sharedApplication(cls):
            return cls()

        def setApplicationIconImage_(self, image):
            events.append(("set", image))
            if set_raises:
                raise RuntimeError("Dock が受けつけない")

    appkit = type(sys)("AppKit")
    appkit.NSImage, appkit.NSApplication = Image, Application
    helper = type(sys)("PyObjCTools.AppHelper")
    helper.callAfter = lambda fn: fn()
    tools = type(sys)("PyObjCTools")
    tools.AppHelper = helper
    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    monkeypatch.setitem(sys.modules, "PyObjCTools", tools)
    monkeypatch.setitem(sys.modules, "PyObjCTools.AppHelper", helper)


def test_the_mac_hook_keeps_the_current_icon_when_the_image_cannot_be_read(monkeypatch):
    events: list = []
    _fake_appkit(monkeypatch, None, events)  # 画像が読めない（None）
    app_icon.set_mac_icon("/x/broken.png")
    assert events == [("read", "/x/broken.png")]  # Dock のアイコンは替えない


def test_the_mac_hook_swallows_a_failure_on_the_main_thread(monkeypatch):
    events: list = []
    _fake_appkit(monkeypatch, "image", events, set_raises=True)
    app_icon.set_mac_icon("/x/icon.png")  # 例外が外へ出ない
    assert events == [("read", "/x/icon.png"), ("set", "image")]


# ---- Windows の口：偽の System（pythonnet）と偽の窓 ----


class FakeForm:
    """WinForms の Form の代わり。``invoke_required`` が真なら、画面のスレッドの外から呼ばれた形（Invoke を通す）。"""

    def __init__(self, invoke_required: bool, *, invoke_raises: bool = False) -> None:
        self.InvokeRequired = invoke_required
        self.invoke_raises = invoke_raises
        self.invoked = 0
        self.Icon = None

    def Invoke(self, delegate):
        self.invoked += 1
        if self.invoke_raises:
            raise RuntimeError("窓がもう閉じている")
        delegate()


class FakeWindow:
    def __init__(self, native) -> None:
        self.native = native


def _fake_system(monkeypatch) -> None:
    class Action:  # System.Action：渡された関数を、そのまま呼べる形で持つ
        def __init__(self, fn) -> None:
            self.fn = fn

        def __call__(self) -> None:
            self.fn()

    class Icon:  # System.Drawing.Icon：どのファイルから作ったかを覚える
        def __init__(self, path) -> None:
            self.path = path

    system = type(sys)("System")
    system.Action = Action
    drawing = type(sys)("System.Drawing")
    drawing.Icon = Icon
    system.Drawing = drawing
    monkeypatch.setitem(sys.modules, "System", system)
    monkeypatch.setitem(sys.modules, "System.Drawing", drawing)


def test_the_windows_hook_goes_through_the_ui_thread_and_the_icon_is_character_then_business(monkeypatch):
    _fake_system(monkeypatch)
    form = FakeForm(invoke_required=True)
    icon = RunningIcon(platform="win32")  # 本物の口（偽の System の上で動く）
    icon.startup(False)
    icon.follow(True, [FakeWindow(form)])
    assert Path(form.Icon.path).name == "CommandPilot_Character.ico" and form.invoked == 1  # 画面のスレッドを通した
    icon.follow(False, [FakeWindow(form)])
    assert Path(form.Icon.path).name == "CommandPilot_Business.ico" and form.invoked == 2


def test_the_windows_hook_sets_the_icon_directly_when_already_on_the_ui_thread(monkeypatch):
    _fake_system(monkeypatch)
    form = FakeForm(invoke_required=False)
    app_icon.set_windows_icon("/x/icon.ico", [FakeWindow(form)])
    assert form.Icon.path == "/x/icon.ico" and form.invoked == 0


def test_the_windows_hook_skips_a_window_that_fails_and_still_sets_the_others(monkeypatch):
    _fake_system(monkeypatch)
    broken = FakeForm(invoke_required=True, invoke_raises=True)
    good = FakeForm(invoke_required=True)
    windows = [FakeWindow(None), object(), FakeWindow(broken), FakeWindow(good)]  # まだ無い窓・native の無い物・失敗する窓・正常な窓
    app_icon.set_windows_icon("/x/icon.ico", windows)
    assert broken.Icon is None and broken.invoked == 1
    assert good.Icon.path == "/x/icon.ico"


def test_the_windows_hook_does_nothing_without_windows(monkeypatch):
    _fake_system(monkeypatch)
    app_icon.set_windows_icon("/x/icon.ico", [])  # 例外なし・何も起きない


def test_the_module_does_not_touch_the_private_pywebview_state():
    import ast

    tree = ast.parse(Path(app_icon.__file__).read_text(encoding="utf-8"))
    names = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    names |= {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) < 30}
    assert "_state" not in names and "webview" not in {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
