"""起動（REQ-33）：設定の覚え方に合わせた準備と後始末。②③は手元の設定を読まず、画面の部品の置き場所を空にし、②は閉じる前の知らせで1回目は閉じない。偽の webview。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from commandpilot.gui import launch
from commandpilot.gui.bridge import Api
from commandpilot.safety.storage import session as storage
from commandpilot.settings.config import STORAGE_FILE, STORAGE_MEMORY, STORAGE_PERSISTENT, Config, save_config, save_storage
from commandpilot.settings.devices.store import load_devices, save_devices
from commandpilot.settings.storage import memory
from tests.gui.test_launch import Exited, fake_webview, locations_in, stop_notifiers  # noqa: F401 - stop_notifiers は自動で使う道具
from tests.protected_support import sample_devices
from tests.storage_support import make_file
from tests.transfer_support import FAST_KDF, NOW, PASSPHRASE


def write_mode(locations, mode: str, last_file: Path | str = "") -> None:
    locations.settings_dir.mkdir(parents=True, exist_ok=True)
    save_config(Config(), locations.config_file)
    save_storage(locations.config_file, mode, str(last_file))


def options() -> dict:
    return {"kdf": FAST_KDF, "now": lambda: NOW}


def run_window(startup, monkeypatch) -> tuple[dict, Api]:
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
    return calls, created[0]


# ---- ① ----
def test_persistent_is_the_default_and_prepares_as_before(tmp_path):
    locations = locations_in(tmp_path)
    startup = launch.prepare(locations)
    assert startup.storage_mode == STORAGE_PERSISTENT and startup.storage_session is not None
    assert startup.storage_session.state == storage.S_PERSISTENT and not memory.is_active()
    assert startup.secret_store is not None and not startup.secret_store.uses_memory


def test_persistent_detects_hand_edits_at_startup_as_before(tmp_path):
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    save_devices(locations.settings_dir / "devices.json", sample_devices())
    startup = launch.prepare(locations)
    assert startup.config_error == "" and startup.storage_mode == STORAGE_PERSISTENT


# ---- ②③ の準備 ----
@pytest.mark.parametrize("mode", [STORAGE_MEMORY, STORAGE_FILE])
def test_the_memory_modes_do_not_read_the_local_settings_and_empty_the_webview_folder(tmp_path, mode):
    locations = locations_in(tmp_path)
    write_mode(locations, mode, tmp_path / "gone.cpconf")
    save_devices(locations.settings_dir / "devices.json", sample_devices())  # 手元に前からある設定
    stale = locations.settings_dir / "webview" / "cache" / "leftover.bin"  # 前の起動が落ちて残った、画面の部品のキャッシュ
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"x")
    startup = launch.prepare(locations, session_options=options())
    assert startup.storage_mode == mode and memory.is_active()
    assert load_devices(startup.devices_file).devices == []  # 手元のファイルは読まない
    assert not stale.exists() and startup.webview_dir.is_dir()  # 空の置き場所に作り直す
    assert startup.detection_error == "" and startup.manual_edits == ()  # 手での書き換えの検出は、①だけ起動時に流す


def test_file_mode_startup_reads_a_plain_last_file_and_waits_for_the_passphrase_of_an_encrypted_one(tmp_path):
    locations = locations_in(tmp_path)
    plain = make_file(tmp_path / "p", passphrase=None)
    write_mode(locations, STORAGE_FILE, plain)
    startup = launch.prepare(locations, session_options=options())
    assert startup.storage_session.state == storage.S_READY and len(load_devices(startup.devices_file).devices) == 3
    memory.reset()
    encrypted = make_file(tmp_path / "e")
    write_mode(locations, STORAGE_FILE, encrypted)
    startup = launch.prepare(locations, session_options=options())
    assert startup.storage_session.state == storage.S_NEEDS_PASSPHRASE and load_devices(startup.devices_file).devices == []


def test_an_unreadable_config_opens_the_window_like_the_memory_mode_with_the_reason(tmp_path):
    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    locations.config_file.write_text("schema_version = [\n", encoding="utf-8")
    save_devices(locations.settings_dir / "devices.json", sample_devices())
    startup = launch.prepare(locations, session_options=options())
    assert startup.config_error and startup.storage_mode == STORAGE_MEMORY and memory.is_active()
    assert startup.storage_session.state == storage.S_MEMORY and load_devices(startup.devices_file).devices == []


def test_the_webview_folder_not_writable_still_stops_the_start(tmp_path):
    from commandpilot.settings.paths import LocationError

    locations = locations_in(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    (locations.settings_dir / "webview").write_text("ファイルがあって、フォルダを作れない", encoding="utf-8")
    with pytest.raises(LocationError):
        launch.prepare(locations)


# ---- 窓 ----
def test_the_api_gets_the_session_and_the_switchable_vault_from_the_startup(tmp_path, monkeypatch):
    locations = locations_in(tmp_path)
    write_mode(locations, STORAGE_MEMORY)
    startup = launch.prepare(locations, session_options=options())
    _, api = run_window(startup, monkeypatch)
    assert api._storage_session is startup.storage_session and api._storage is not None
    assert api.app_info()["storage"]["mode"] == "memory"
    api._shutdown()


def test_a_window_that_cannot_open_leaves_no_in_use_marker(tmp_path, monkeypatch):
    """Windows の報告 N8：画面の部品を読めずに終わるとき、使用中の印を残さない。理由の例外はそのまま出る。"""
    locations = locations_in(tmp_path)
    startup = launch.prepare(locations, session_options=options())
    seen: list[list[str]] = []
    fake = fake_webview({})

    def broken(*args, **kwargs):
        seen.append([p.name for p in (locations.data_dir / "in-use").glob("*.json")])
        raise RuntimeError("cannot load")

    monkeypatch.setattr(fake, "start", broken)
    monkeypatch.setitem(sys.modules, "webview", fake)
    with pytest.raises(RuntimeError, match="cannot load"):
        launch.run(startup, environ={})
    assert seen == [[f"{os.getpid()}.json"]]  # 開こうとしている間はあった
    assert list((locations.data_dir / "in-use").glob("*.json")) == []


def test_the_closing_handler_stops_the_first_close_in_the_file_mode_and_lets_it_go_after_the_close_button(tmp_path, monkeypatch):
    locations = locations_in(tmp_path)
    last = make_file(tmp_path / "p", passphrase=None)
    write_mode(locations, STORAGE_FILE, last)
    startup = launch.prepare(locations, session_options=options())
    calls, api = run_window(startup, monkeypatch)
    handlers = calls["window"].events.closing.handlers
    assert len(handlers) == 1
    assert handlers[0]() is False  # 1回目は、閉じるのを止める（pywebview は偽を返すと閉じない）
    assert handlers[0]() is False
    destroyed: list[bool] = []
    calls["window"].destroy = lambda: destroyed.append(True)
    assert api.storage_close()["ok"] is True
    from tests.gui.helpers import wait_for

    assert wait_for(lambda: destroyed == [True])
    # Mac の destroy は「閉じる前」の知らせを通らない：知らせを呼び直さなくても、「閉じる」の中で後始末（画面への知らせを止める）が済んでいる
    assert wait_for(lambda: not api._notifier.thread.is_alive())
    assert handlers[0]() is True  # 「閉じる」を押したあとは、閉じてよい（知らせが来る Windows でも、後始末が二重に困らない）


@pytest.mark.parametrize("mode", [STORAGE_PERSISTENT, STORAGE_MEMORY])
def test_the_closing_handler_does_not_stop_the_other_modes(tmp_path, monkeypatch, mode):
    locations = locations_in(tmp_path)
    write_mode(locations, mode)
    startup = launch.prepare(locations, session_options=options())
    calls, api = run_window(startup, monkeypatch)
    assert calls["window"].events.closing.handlers[0]() is True


def test_the_window_closer_destroys_the_window(tmp_path, monkeypatch):
    locations = locations_in(tmp_path)
    write_mode(locations, STORAGE_MEMORY)
    startup = launch.prepare(locations, session_options=options())
    calls, api = run_window(startup, monkeypatch)
    destroyed: list[bool] = []
    calls["window"].destroy = lambda: destroyed.append(True)
    api.storage_close()
    from tests.gui.helpers import wait_for

    assert wait_for(lambda: destroyed == [True])


@pytest.mark.parametrize("mode, removed", [(STORAGE_MEMORY, True), (STORAGE_FILE, True), (STORAGE_PERSISTENT, False)])
def test_the_webview_folder_is_removed_after_the_window_closes_in_the_memory_modes_only(tmp_path, monkeypatch, mode, removed):
    locations = locations_in(tmp_path)
    write_mode(locations, mode, tmp_path / "gone.cpconf")
    startup = launch.prepare(locations, session_options=options())
    calls: dict = {}
    module = fake_webview(calls)

    def start(*args, **kwargs):  # 窓が開いている間に、部品が置き場所へ書く一時ファイル・キャッシュ
        calls["start"] = (args, kwargs)
        (startup.webview_dir / "EBWebView").mkdir()
        (startup.webview_dir / "EBWebView" / "cache.bin").write_bytes(b"x")

    module.start = start
    monkeypatch.setitem(sys.modules, "webview", module)
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    with pytest.raises(Exited):
        launch.run(startup, environ={})
    assert startup.webview_dir.exists() is (not removed)
    assert calls["start"][1]["private_mode"] is True  # private_mode は今のまま有効


def test_a_webview_folder_that_cannot_be_removed_is_reported_on_standard_error(tmp_path, monkeypatch, capsys):
    locations = locations_in(tmp_path)
    write_mode(locations, STORAGE_MEMORY)
    startup = launch.prepare(locations, session_options=options())
    monkeypatch.setattr(launch, "WEBVIEW_REMOVE_WAIT", 0.0)
    monkeypatch.setattr(launch.shutil, "rmtree", lambda path, ignore_errors=True: None)  # 消せない（部品がつかんでいる）
    run_window(startup, monkeypatch)
    err = capsys.readouterr().err
    assert str(startup.webview_dir) in err and "削除できませんでした" in err


def test_remove_webview_dir_retries_a_few_times_and_gives_up(tmp_path, monkeypatch):
    folder = tmp_path / "webview"
    folder.mkdir()
    attempts: list[int] = []
    monkeypatch.setattr(launch, "WEBVIEW_REMOVE_WAIT", 0.0)
    real = launch.shutil.rmtree

    def flaky(path, ignore_errors=True):
        attempts.append(1)
        if len(attempts) >= 3:
            real(path, ignore_errors=True)

    monkeypatch.setattr(launch.shutil, "rmtree", flaky)
    assert launch.remove_webview_dir(folder) == "" and len(attempts) == 3  # 3回目で消えたら、そこで終わる
    folder.mkdir()
    monkeypatch.setattr(launch.shutil, "rmtree", lambda path, ignore_errors=True: None)
    assert launch.remove_webview_dir(folder) == str(folder)


# ---- REQ-93 の6：閉じるときの後始末は、閉じるときの覚え方で決める ----
@pytest.mark.parametrize("start_mode", [STORAGE_PERSISTENT, STORAGE_FILE, STORAGE_MEMORY])
@pytest.mark.parametrize("end_mode", [STORAGE_PERSISTENT, STORAGE_FILE, STORAGE_MEMORY])
def test_the_webview_folder_follows_the_mode_at_the_end(tmp_path, monkeypatch, start_mode, end_mode):
    locations = locations_in(tmp_path)
    write_mode(locations, start_mode, tmp_path / "gone.cpconf")
    startup = launch.prepare(locations, session_options=options())
    calls: dict = {}
    module = fake_webview(calls)

    def start(*args, **kwargs):
        (startup.webview_dir / "cache.bin").write_bytes(b"x")
        startup.storage_session._mode = end_mode  # noqa: SLF001 - 設定の「保存モード」で切り替えた

    module.start = start
    monkeypatch.setitem(sys.modules, "webview", module)
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Exited(code)))
    with pytest.raises(Exited):
        launch.run(startup, environ={})
    assert startup.webview_dir.exists() is (end_mode == STORAGE_PERSISTENT)
