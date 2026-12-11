"""起動（REQ-19）：置き場所の決め方・`webview/` が書けないときの止まり方・設定ファイルが壊れているとき・窓の開き方（偽の webview）。"""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path

import pytest

from commandpilot.gui import launch
from commandpilot.gui.bridge import Api
from commandpilot.settings.paths import LocationError, resolve_locations


@pytest.fixture(autouse=True)
def stop_notifiers(monkeypatch):
    """`run` が始める知らせのスレッドを、テストの終わりに止める（ほかのテストにスレッドを残さない）。"""
    made = []
    original = launch.ScreenNotifier

    def track(*args, **kwargs):
        notifier = original(*args, **kwargs)
        made.append(notifier)
        return notifier

    monkeypatch.setattr(launch, "ScreenNotifier", track)
    yield
    for notifier in made:
        notifier.stop()


def locations_in(tmp_path: Path):
    return resolve_locations(frozen=False, environ={"COMMANDPILOT_DATA": str(tmp_path / "base")}, platform="darwin",
                             home=tmp_path / "home")


def test_prepare_decides_the_places_and_creates_the_webview_folder(tmp_path):
    locations = locations_in(tmp_path)
    startup = launch.prepare(locations)
    assert startup.webview_dir == locations.settings_dir / "webview" and startup.webview_dir.is_dir()
    assert startup.known_hosts == locations.data_dir / "known_hosts.json"
    assert startup.log_settings.directory == locations.data_dir / "logs"
    assert startup.log_settings.timestamps is False and startup.config_error == ""
    assert startup.devices_file == locations.settings_dir / "devices.json"  # 機器一覧の場所（REQ-20）
    # REQ-80：初めての起動では、「シリアル」フォルダだけの機器一覧ができる（機器は無い。決まりはすべて「引き継ぐ」）
    from commandpilot.settings.devices.model import DeviceList, Folder
    from commandpilot.settings.devices.store import load_devices

    assert load_devices(startup.devices_file) == DeviceList(roots=[Folder("シリアル")])
    assert (startup.paste_line_delay_ms, startup.paste_char_delay_ms) == (10, 0)  # 行の間は Tera Term と同じ 10 ミリ秒


def test_prepare_uses_the_log_directory_from_the_config_file(tmp_path):
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    log_dir = tmp_path / "my-logs"
    locations.config_file.write_text(
        f'schema_version = "1"\n[comfort]\nterminal_log_dir = "{log_dir.as_posix()}"\nterminal_log_timestamp = false\n'
        'terminal_log_omit_pager = true\npassword_prompts = ["Token:"]\n', "utf-8")
    startup = launch.prepare(locations)
    assert startup.log_settings.directory == log_dir and startup.config_error == ""
    assert startup.log_settings.timestamps is False and startup.log_settings.omit_pager is True
    assert startup.log_settings.password_prompts == ("Token:",)


def test_prepare_passes_the_paste_delays_from_the_config_file(tmp_path):
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    locations.config_file.write_text(
        'schema_version = "1"\n[comfort]\npaste_line_delay_ms = 150\npaste_char_delay_ms = 4\n', "utf-8")
    startup = launch.prepare(locations)
    assert (startup.paste_line_delay_ms, startup.paste_char_delay_ms) == (150, 4) and startup.config_error == ""


def test_prepare_passes_the_display_and_key_settings_from_the_config_file(tmp_path):
    from commandpilot.settings.config import ColorScheme, Comfort, CtrlV

    locations = locations_in(tmp_path)
    assert launch.prepare(locations).comfort == Comfort()  # ファイルが無ければ既定
    locations.settings_dir.mkdir(parents=True, exist_ok=True)
    locations.config_file.write_text(
        'schema_version = "1"\n[comfort]\nfont_family = "Fira Code"\nfont_size = 18\ncolor_scheme = "light"\n'
        'ctrl_v = "send"\ncopy_on_select = false\nright_click_paste = false\n', "utf-8")
    startup = launch.prepare(locations)
    comfort = startup.comfort
    assert startup.config_error == ""
    assert (comfort.font_family, comfort.font_size) == ("Fira Code", 18)
    assert (comfort.color_scheme, comfort.ctrl_v) == (ColorScheme.LIGHT, CtrlV.SEND)
    assert (comfort.copy_on_select, comfort.right_click_paste) == (False, False)


def test_the_api_gets_the_display_and_key_settings_from_the_startup(tmp_path, monkeypatch):
    calls: dict = {}
    monkeypatch.setitem(sys.modules, "webview", fake_webview(calls))
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    locations.config_file.write_text(
        'schema_version = "1"\n[comfort]\nfont_size = 22\nctrl_v = "send"\nright_click_paste = false\n', "utf-8")
    created: list[Api] = []
    original = launch.Api

    def spy(**kwargs):
        api = original(**kwargs)
        created.append(api)
        return api

    monkeypatch.setattr(launch, "Api", spy)
    with pytest.raises(Exited):
        launch.run(launch.prepare(locations), environ={})
    api = created[0]
    display = api.app_info()["display"]
    assert (display["font_size"], display["ctrl_v"], display["right_click_paste"]) == (22, "send", False)
    assert api.input_action(1, "right_click", False) == {"ok": True, "action": "none"}  # 起動のときの設定で判断する
    api._shutdown()


def test_a_broken_config_uses_the_default_display_and_key_settings(tmp_path):
    from commandpilot.settings.config import Comfort

    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    locations.config_file.write_text("this is = = not toml", "utf-8")
    startup = launch.prepare(locations)
    assert startup.config_error and startup.comfort == Comfort()


def test_a_broken_config_still_opens_with_the_reason_and_the_default_log_place(tmp_path):
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    locations.config_file.write_text("this is = = not toml", "utf-8")
    startup = launch.prepare(locations)
    assert str(locations.config_file) in startup.config_error and startup.config_error
    assert startup.log_settings.directory == locations.data_dir / "logs"  # 既定の置き場所
    assert startup.webview_dir.is_dir()


def test_an_unwritable_webview_folder_stops_with_the_place_and_the_reason(tmp_path):
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    (locations.settings_dir / "webview").write_text("file", "utf-8")  # フォルダの場所にファイルがある
    with pytest.raises(LocationError) as caught:
        launch.prepare(locations)
    assert str(locations.settings_dir / "webview") in str(caught.value) and caught.value.reason


def test_main_exits_with_code_one_and_names_the_place_when_it_cannot_write(tmp_path, monkeypatch, capsys):
    def refuse():
        raise LocationError(tmp_path / "settings" / "webview", "Permission denied")

    monkeypatch.setattr(launch, "prepare", refuse)
    ran: list[object] = []
    monkeypatch.setattr(launch, "run", ran.append)
    assert launch.main() == 1
    assert ran == []  # 窓は開かない
    assert str(tmp_path / "settings" / "webview") in capsys.readouterr().err


def test_the_page_is_given_as_a_file_url():
    url = launch.page_url()
    assert url.startswith("file://") and url.endswith("/static/index.html")
    assert Path(url.removeprefix("file://")).name == "index.html"


class _Events:
    def __init__(self) -> None:
        self.handlers: list = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self


class FakeWindow:
    def __init__(self) -> None:
        self.events = types.SimpleNamespace(closing=_Events())
        self.scripts: list[str] = []
        self.titles: list[str] = []

    def set_title(self, title: str) -> None:
        self.titles.append(title)

    def evaluate_js(self, script: str) -> None:
        self.scripts.append(script)


class Exited(Exception):
    pass


def fake_webview(calls: dict) -> types.ModuleType:
    module = types.ModuleType("webview")
    window = FakeWindow()
    calls["window"] = window

    def create_window(title, url, **kwargs):
        calls["create"] = (title, url, kwargs)
        return window

    def start(*args, **kwargs):
        calls["start"] = (args, kwargs)

    module.create_window = create_window  # type: ignore[attr-defined]
    module.start = start  # type: ignore[attr-defined]
    return module


def test_run_opens_the_window_without_an_http_server_and_with_the_webview_folder(tmp_path, monkeypatch):
    calls: dict = {}
    monkeypatch.setitem(sys.modules, "webview", fake_webview(calls))

    def fake_exit(code):
        raise Exited(code)

    monkeypatch.setattr(os, "_exit", fake_exit)
    startup = launch.prepare(locations_in(tmp_path))
    with pytest.raises(Exited) as exited:
        launch.run(startup, environ={})
    assert exited.value.args == (0,)
    title, url, kwargs = calls["create"]
    assert title == "CommandPilot" and url == launch.page_url() and url.startswith("file://")
    assert isinstance(kwargs["js_api"], Api)
    assert kwargs["text_select"] is True  # False だと pywebview が <style> を差し込み、CSP に引っかかる
    args, start_kwargs = calls["start"]
    assert start_kwargs["private_mode"] is True and start_kwargs["storage_path"] == str(startup.webview_dir)
    assert start_kwargs["debug"] is False
    assert not start_kwargs.get("http_server") and "server" not in start_kwargs  # 内部の HTTP サーバーを立てない
    assert len(calls["window"].events.closing.handlers) == 1  # 窓を閉じたら切断して知らせを止める


def test_debug_tools_open_only_with_the_environment_variable(tmp_path, monkeypatch):
    for environ, expected in (({"COMMANDPILOT_GUI_DEBUG": "1"}, True), ({"COMMANDPILOT_GUI_DEBUG": "0"}, False), ({}, False)):
        calls: dict = {}
        monkeypatch.setitem(sys.modules, "webview", fake_webview(calls))
        monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
        with pytest.raises(Exited):
            launch.run(launch.prepare(locations_in(tmp_path)), environ=environ)
        assert calls["start"][1]["debug"] is expected


def test_the_sender_calls_evaluate_js_with_the_receive_expression(tmp_path, monkeypatch):
    calls: dict = {}
    monkeypatch.setitem(sys.modules, "webview", fake_webview(calls))
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    created: list[Api] = []
    original = launch.Api

    def spy(**kwargs):
        api = original(**kwargs)
        created.append(api)
        return api

    monkeypatch.setattr(launch, "Api", spy)
    from tests.terminal.fakes import wait_until

    module = sys.modules["webview"]
    opened = module.start
    sent: list[bool] = []

    def start_and_send(*args, **kwargs):  # 窓が開いている間（start の中）に知らせを送る。start から戻ると、後始末で知らせのスレッドは止まる
        opened(*args, **kwargs)
        created[0]._notifier.event({"type": "notice", "message": "</script>"})
        sent.append(wait_until(lambda: calls["window"].scripts))

    module.start = start_and_send  # type: ignore[attr-defined]
    with pytest.raises(Exited):
        launch.run(launch.prepare(locations_in(tmp_path)), environ={})
    api = created[0]
    assert sent == [True]
    assert calls["window"].scripts[0].startswith("window.commandpilot.receive(") and "</script" not in calls["window"].scripts[0]
    assert api._wait_shutdown(0) is True  # 窓が閉じた（start から戻った）後に、アプリの後始末が済んでいる


def test_the_api_gets_the_devices_file_the_paste_delays_and_a_way_to_set_the_window_title(tmp_path, monkeypatch):
    calls: dict = {}
    monkeypatch.setitem(sys.modules, "webview", fake_webview(calls))
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    locations.config_file.write_text(
        'schema_version = "1"\n[comfort]\npaste_line_delay_ms = 20\npaste_char_delay_ms = 2\n', "utf-8")
    created: list[Api] = []
    original = launch.Api

    def spy(**kwargs):
        api = original(**kwargs)
        created.append(api)
        return api

    monkeypatch.setattr(launch, "Api", spy)
    with pytest.raises(Exited):
        launch.run(launch.prepare(locations), environ={})
    api = created[0]
    assert api._devices_file == locations.settings_dir / "devices.json"
    assert (api._paste_line_delay_ms, api._paste_char_delay_ms) == (20, 2)
    assert api.set_window_title("web01 - SSH [AI 操作中]\n") == {"ok": True}  # 窓の題は Python から渡す（pywebview は HTML の題を写さない）
    assert api.set_window_title("") == {"ok": True}
    assert calls["window"].titles == ["web01 - SSH [AI 操作中]", "CommandPilot"]
    api._shutdown()


# ---- REQ-25：起動の準備で、保護された設定の手での書き換えを見つけて記録する ----


def write_loosened(locations) -> None:
    """手で緩めた設定（承認を自動・フォルダの必ず承認オフ）を書く。画面で保存した記録は無い。"""
    from commandpilot.settings.config import ApprovalStage, Config, Safety, save_config
    from commandpilot.settings.devices.model import Device, DeviceList, Folder
    from commandpilot.settings.devices.store import save_devices

    save_config(Config(safety=Safety(approval_stage=ApprovalStage.AUTO)), locations.config_file)
    risky = Folder("検証", must_approve={"unknown": "inherit", "outbound": "inherit", "disconnect_risk": "inherit",
                                        "dangerous": False})
    device = Device("sw1", "192.0.2.10", "ssh", 22, "admin", "utf-8", None, ("検証",))
    save_devices(locations.settings_dir / "devices.json", DeviceList(roots=[risky], devices=[device]))


def test_prepare_finds_the_manual_edits_records_them_and_passes_the_places_on(tmp_path):
    from commandpilot.safety.audit import read_audit_log

    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    write_loosened(locations)
    startup = launch.prepare(locations)
    found = {(edit.place, edit.setting): edit for edit in startup.manual_edits}
    assert found[("config.toml", "safety.approval_stage")].lowered is True
    assert found[("folder:検証", "must_approve.dangerous")].found is False
    assert found[("device:sw1", "folder")].saved is None  # 記録の無い機器（手で足した）
    assert startup.detection_error == ""
    assert startup.config_file == locations.config_file
    assert startup.profiles_file == locations.settings_dir / "llm-profiles.json"
    entries = read_audit_log(startup.audit_file).entries
    assert {entry.kind for entry in entries} == {"protected_setting_manual_edit_found"}
    assert len(entries) == len(startup.manual_edits) and all(entry.entrance == "gui" for entry in entries)
    again = launch.prepare(locations)  # 起動のたびに、同じ内容の行を足さない
    assert len(again.manual_edits) == len(startup.manual_edits)
    assert len(read_audit_log(startup.audit_file).entries) == len(entries)


def test_prepare_finds_nothing_when_there_are_no_files_or_the_defaults_only(tmp_path):
    locations = locations_in(tmp_path)
    startup = launch.prepare(locations)
    assert startup.manual_edits == () and startup.detection_error == ""
    assert not startup.audit_file.exists()  # 何も見つからなければ、監査ログは作らない


def test_prepare_does_not_detect_when_the_config_file_is_broken(tmp_path):
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    write_loosened(locations)
    locations.config_file.write_text("this is = = not toml", "utf-8")
    startup = launch.prepare(locations)
    assert startup.config_error and startup.manual_edits == () and not startup.audit_file.exists()


def test_prepare_does_not_detect_when_the_devices_file_is_broken(tmp_path):
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    (locations.settings_dir / "devices.json").write_text("{ not json", "utf-8")
    startup = launch.prepare(locations)
    assert startup.manual_edits == () and startup.config_error == "" and not startup.audit_file.exists()


def test_a_failure_to_write_the_audit_log_is_passed_to_the_screen_but_the_window_still_opens(tmp_path, monkeypatch):
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    write_loosened(locations)
    blocker = tmp_path / "base" / "data" / "audit"
    blocker.parent.mkdir(parents=True)
    blocker.write_text("x")  # 監査ログのフォルダの場所にファイルがあるので、書けない
    startup = launch.prepare(locations)
    assert startup.manual_edits and "記録できませんでした" in startup.detection_error
    calls: dict = {}
    monkeypatch.setitem(sys.modules, "webview", fake_webview(calls))
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    created: list[Api] = []
    original = launch.Api

    def spy(**kwargs):
        api = original(**kwargs)
        created.append(api)
        return api

    monkeypatch.setattr(launch, "Api", spy)
    with pytest.raises(Exited):
        launch.run(startup, environ={})
    api = created[0]
    assert api._paths.config_file == locations.config_file and api._profiles_file == startup.profiles_file
    assert "記録できませんでした" in api.app_info()["detection_error"]
    api._shutdown()


def test_the_effective_values_ignore_the_loosened_files_until_the_screen_confirms(tmp_path):
    from commandpilot.safety.protected import guard
    from commandpilot.settings.config import ApprovalStage

    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    write_loosened(locations)
    startup = launch.prepare(locations)
    effective = guard.load_effective(guard.ProtectedPaths(startup.config_file, startup.devices_file, startup.audit_file))
    assert effective.approval_stage is ApprovalStage.SEMI_AUTO  # 手で自動にしても、確かめるまで初期値
    assert effective.device_by_name("sw1").must_approve["dangerous"] is True  # type: ignore[union-attr]


# ---- REQ-30：接続の既定値・機器一覧の幅・端末ログの置き場所 ----


def spy_on_api(monkeypatch) -> list[Api]:
    created: list[Api] = []
    original = launch.Api

    def spy(**kwargs):
        api = original(**kwargs)
        created.append(api)
        return api

    monkeypatch.setattr(launch, "Api", spy)
    return created


def test_the_saved_connect_defaults_and_pane_width_reach_the_screen_at_the_next_start(tmp_path, monkeypatch):
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    locations.config_file.write_text(
        'schema_version = "1"\n[comfort]\ndefault_legacy_ssh = true\ndefault_encoding = "euc-jp"\ndefault_enter = "LF"\n'
        'default_backspace = "BS"\ndevices_pane_width = 333\n', "utf-8")
    startup = launch.prepare(locations)
    assert startup.comfort.devices_pane_width == 333 and startup.comfort.default_encoding == "euc-jp"
    monkeypatch.setitem(sys.modules, "webview", fake_webview({}))
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    created = spy_on_api(monkeypatch)
    with pytest.raises(Exited):
        launch.run(startup, environ={})
    extra = created[0].app_info()["comfort_extra"]
    assert (extra["devices_pane_width"], extra["default_legacy_ssh"], extra["default_encoding"], extra["default_enter"],
            extra["default_backspace"]) == (333, True, "euc-jp", "LF", "BS")
    created[0]._shutdown()


def test_a_pane_width_saved_in_one_run_is_the_width_of_the_next_run(tmp_path, monkeypatch):
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    monkeypatch.setitem(sys.modules, "webview", fake_webview({}))
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    created = spy_on_api(monkeypatch)
    with pytest.raises(Exited):
        launch.run(launch.prepare(locations), environ={})
    assert created[0].app_info()["comfort_extra"]["devices_pane_width"] == 0  # 初めは既定
    assert created[0].comfort_extra_save({"devices_pane_width": 444})["ok"] is True
    created[0]._shutdown()
    with pytest.raises(Exited):  # もう一度起動する（つなぎの部品を作り直す）
        launch.run(launch.prepare(locations), environ={})
    assert created[1].app_info()["comfort_extra"]["devices_pane_width"] == 444
    created[1]._shutdown()


def test_the_log_place_saved_on_the_screen_follows_the_same_rule_as_the_start(tmp_path, monkeypatch):
    """起動と同じ決め方（settings/paths.py の terminal_log_directory）：空ならデータのフォルダの下の logs、書けばその置き場所。"""
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    monkeypatch.setitem(sys.modules, "webview", fake_webview({}))
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    created = spy_on_api(monkeypatch)
    with pytest.raises(Exited):
        launch.run(launch.prepare(locations), environ={})
    api = created[0]
    elsewhere = tmp_path / "elsewhere"
    assert api.comfort_extra_save({"terminal_log_dir": str(elsewhere)})["comfort_extra"]["log_directory"] == str(elsewhere)
    assert api.comfort_extra_save({"terminal_log_dir": ""})["comfort_extra"]["log_directory"] == str(locations.data_dir / "logs")
    api._shutdown()


# ---- REQ-32：メニューとファイルを選ぶ窓 ----


class _FileDialogKinds:
    OPEN = 10
    SAVE = 30
    FOLDER = 20


def test_run_hands_the_window_menu_and_the_file_dialog_to_the_screen(tmp_path, monkeypatch):
    calls: dict = {}
    module = fake_webview(calls)
    module.FileDialog = _FileDialogKinds  # type: ignore[attr-defined]
    module.menu = types.SimpleNamespace(  # type: ignore[attr-defined]
        Menu=lambda title, items: ("menu", title, items),
        MenuAction=lambda title, function: types.SimpleNamespace(title=title, function=function))
    dialogs: list[tuple] = []

    def create_file_dialog(dialog, **kwargs):
        dialogs.append((dialog, kwargs))
        return ["/chosen/設定.cpconf"] if dialog == _FileDialogKinds.OPEN else "/chosen/save.cpconf"

    monkeypatch.setitem(sys.modules, "webview", module)
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    created = spy_on_api(monkeypatch)
    window_menu = launch.window_menu
    monkeypatch.setattr(launch, "window_menu", lambda module, api: window_menu(module, api, "darwin"))  # Windows ではメニューを出さない（REQ-94 W3）
    with pytest.raises(Exited):
        launch.run(launch.prepare(locations_in(tmp_path)), environ={})
    calls["window"].create_file_dialog = create_file_dialog
    args, start_kwargs = calls["start"]
    (menu,) = start_kwargs["menu"]
    assert menu[0] == "menu" and menu[1] == "設定の入出力" and [item.title for item in menu[2]] == ["設定をエクスポート…", "設定をインポート…"]
    api = created[0]
    # ファイルを選ぶ窓は、保存・開くで窓の種類を変え、拡張子 .cpconf の絞り込みを付ける
    assert api.config_choose_file("open", "") == {"ok": True, "path": "/chosen/設定.cpconf"}
    assert api.config_choose_file("save", str(tmp_path / "x" / "out.cpconf")) == {"ok": True, "path": "/chosen/save.cpconf"}
    assert [d[0] for d in dialogs] == [_FileDialogKinds.OPEN, _FileDialogKinds.SAVE]
    assert all(any("*.cpconf" in text for text in d[1]["file_types"]) for d in dialogs)
    assert dialogs[1][1]["save_filename"] == "out.cpconf"
    # REQ-78：機器一覧の表を選ぶ窓は、開く窓で、csv・tsv・xlsx の絞り込みを付ける（設定のファイルの窓とは別。.cpconf の絞り込みは付けない）
    dialogs.clear()
    assert api.devices_import_choose_file("") == {"ok": True, "path": "/chosen/設定.cpconf"}
    assert [d[0] for d in dialogs] == [_FileDialogKinds.OPEN]
    types_given = dialogs[0][1]["file_types"]
    assert any("*.csv" in text and "*.tsv" in text and "*.xlsx" in text for text in types_given)
    assert not any("*.cpconf" in text for text in types_given)
    api._shutdown()


def test_run_without_the_menu_module_still_opens_the_window(tmp_path, monkeypatch):
    calls: dict = {}
    monkeypatch.setitem(sys.modules, "webview", fake_webview(calls))
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    with pytest.raises(Exited):
        launch.run(launch.prepare(locations_in(tmp_path)), environ={})
    assert "menu" not in calls["start"][1]


def test_the_template_save_dialog_is_a_save_dialog_with_excel_and_csv_and_the_default_name(tmp_path, monkeypatch):
    """REQ-95：［ひな形を保存…］の保存先を選ぶダイアログ。保存の種類で、既定の名前と Excel・CSV の選択肢を付ける。選ばずに閉じたら何も書かない。"""
    calls: dict = {}
    module = fake_webview(calls)
    module.FileDialog = _FileDialogKinds  # type: ignore[attr-defined]
    dialogs: list[tuple] = []
    answers: list = []

    def create_file_dialog(dialog, **kwargs):
        dialogs.append((dialog, kwargs))
        return answers.pop(0)

    monkeypatch.setitem(sys.modules, "webview", module)
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    created = spy_on_api(monkeypatch)
    with pytest.raises(Exited):
        launch.run(launch.prepare(locations_in(tmp_path)), environ={})
    calls["window"].create_file_dialog = create_file_dialog
    api = created[0]
    target = tmp_path / "chosen.csv"
    answers.append(str(target))
    assert api.devices_template_save() == {"ok": True, "path": str(target), "kind": "csv", "devices": 0}
    assert target.read_bytes().startswith(b"\xef\xbb\xbf")
    (dialog, kwargs), = dialogs
    assert dialog == _FileDialogKinds.SAVE
    assert kwargs["save_filename"] == "commandpilot-devices-template.xlsx"
    assert [t.split(" ")[0] for t in kwargs["file_types"]] == ["Excel", "CSV"]
    assert any("*.xlsx" in t for t in kwargs["file_types"]) and any("*.csv" in t for t in kwargs["file_types"])
    answers.append(None)  # 選ばずに閉じた
    assert api.devices_template_save() == {"ok": True, "path": None}
    answers.append((str(tmp_path / "second.xlsx"),))  # 窓の部品によっては、並びで返す
    assert api.devices_template_save()["kind"] == "xlsx"
    assert (tmp_path / "second.xlsx").is_file()
    api._shutdown()

