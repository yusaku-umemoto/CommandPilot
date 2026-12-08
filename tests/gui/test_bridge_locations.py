"""置き場所の欄（REQ-58）の画面の口：locations_view（3つの場所と覚え方のモードの1行）と locations_open（場所の種類だけを受けて開く）。
場所は一時フォルダ、値はすべて架空。開く部品は偽物に差し替える（本物のファイル管理アプリは開かない）。窓を開くテストは ``ui`` の印（test_window_ui.py）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.gui import folders
from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from commandpilot.gui.notifier import ScreenNotifier
from commandpilot.safety.storage.session import StorageSession
from commandpilot.settings import llm_profile_editor
from commandpilot.settings.config import STORAGE_FILE, STORAGE_MEMORY, STORAGE_PERSISTENT, Config, save_config
from commandpilot.settings.paths import Locations, terminal_log_directory
from commandpilot.settings.storage.memory_secrets import SwitchableSecretStore
from commandpilot.terminal.open_terminal import LogSettings
from tests.gui.helpers import FakeScreen, Rig
from tests.storage_support import make_file
from tests.transfer_support import FAST_KDF, NOW, PASSPHRASE, Home

MODE_FILE_LINE = "設定はメモリ上と次のファイルにあります：{file}（ローカルの設定フォルダには書き込みません）"
MODE_FILE_MISSING_LINE = "設定はメモリ上のみにあります。保存先のファイルがまだありません（ローカルの設定フォルダには書き込みません）"
MODE_MEMORY_LINE = "設定はメモリ上のみにあります。終了すると失われます"


def locations_of(tmp_path: Path) -> Locations:
    base = tmp_path / "base"
    return Locations(base, base / "config.toml", base / "data")


class Opened:
    """開く部品の偽物。渡された場所を残す。"""

    def __init__(self, error: OSError | None = None) -> None:
        self.paths: list[Path] = []
        self.error = error

    def __call__(self, path: Path) -> None:
        self.paths.append(path)
        if self.error is not None:
            raise self.error


@pytest.fixture
def rig(tmp_path: Path):
    made: list[Rig] = []

    def build(**options) -> Rig:
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield build
    for r in made:
        r.close()


# ---- 公開の口 ----
def test_the_two_location_doors_are_public_and_nothing_else_is_added():
    assert "locations_view" in PUBLIC_NAMES and "locations_open" in PUBLIC_NAMES
    assert len(PUBLIC_NAMES) == 137 and len(set(PUBLIC_NAMES)) == 137
    assert sorted(name for name in dir(Api) if not name.startswith("_")) == sorted(PUBLIC_NAMES)


def test_the_default_openers_are_the_never_create_one_for_the_box_and_the_old_one_for_the_log_folder(tmp_path: Path):
    screen = ScreenNotifier(FakeScreen(), flush_seconds=0.005)
    api = Api(known_hosts=tmp_path / "k.json", log_settings=LogSettings(tmp_path / "logs"), notifier=screen)
    assert api._place_opener is folders.open_existing_folder
    assert api._folder_opener is folders.open_folder  # 端末ログのフォルダを開く今の口は、今までの部品（無ければ作る）のまま
    assert api._file_opener is folders.open_file  # REQ-85：「ログを表示」は、ファイルを作らずに開く部品


# ---- 3つの場所 ----
def test_the_view_gives_the_three_places_and_the_empty_log_setting_means_logs_under_the_data_folder(rig, tmp_path: Path):
    locations = locations_of(tmp_path)
    r = rig(locations=locations, log_directory=lambda configured: terminal_log_directory(locations, configured))
    r.api._log_settings = LogSettings(terminal_log_directory(locations, ""))
    view = r.api.locations_view()
    assert view["ok"] is True
    assert view["settings_dir"] == str(locations.settings_dir) and view["data_dir"] == str(locations.data_dir)
    assert view["logs_dir"] == str(locations.data_dir / "logs")
    assert view["profile_note"] == llm_profile_editor.STORAGE_NOTE
    assert not locations.settings_dir.exists() and not locations.data_dir.exists()  # 何も作らない


def test_a_configured_log_place_is_shown_as_it_is_and_a_saved_change_replaces_it(rig, tmp_path: Path):
    locations = locations_of(tmp_path)
    configured = tmp_path / "my-logs"
    r = rig(locations=locations, log_directory=lambda text: terminal_log_directory(locations, text))
    r.api._log_settings = LogSettings(configured)
    assert r.api.locations_view()["logs_dir"] == str(configured)
    # 端末ログのタブで保存すると、欄の場所も入れ替わる
    moved = tmp_path / "moved-logs"
    assert r.api.comfort_extra_save({"terminal_log_dir": str(moved)})["ok"] is True
    assert r.api.locations_view()["logs_dir"] == str(moved)
    assert r.api.comfort_extra_save({"terminal_log_dir": ""})["ok"] is True
    assert r.api.locations_view()["logs_dir"] == str(locations.data_dir / "logs")


def test_without_decided_locations_the_view_and_the_open_refuse(rig):
    r = rig()
    result = r.api.locations_view()
    assert result["ok"] is False and result["code"] == "no_locations"
    opened = Opened()
    r2 = rig(place_opener=opened)
    for kind in ("settings", "data", "logs"):
        result = r2.api.locations_open(kind)
        assert result["ok"] is False and result["code"] == "no_locations"
    assert opened.paths == []


# ---- 覚え方のモードの1行 ----
class StorageSetup:
    def __init__(self, tmp_path: Path, mode: str, last_file: Path | str = "") -> None:
        self.home = Home(tmp_path / "me")
        save_config(Config(), self.home.paths.config_file)
        self.secrets = SwitchableSecretStore(self.home.store.service)
        self.session = StorageSession(self.home.paths, self.home.audit("gui"), self.secrets, mode=mode, last_file=str(last_file),
                                      kdf=FAST_KDF, now=lambda: NOW)
        self.session.begin()
        self.rig = Rig(tmp_path / "me", devices_file=self.home.paths.devices_file, credentials_file=self.home.credentials_file,
                       commands_file=self.home.commands_file, secret_store=self.secrets, storage_session=self.session,
                       locations=locations_of(tmp_path))
        self.api = self.rig.api

    def close(self) -> None:
        self.rig.close()
        self.session.end()


@pytest.fixture
def storage(tmp_path: Path):
    made: list[StorageSetup] = []

    def build(mode: str, last_file: Path | str = "") -> StorageSetup:
        item = StorageSetup(tmp_path, mode, last_file)
        made.append(item)
        return item

    yield build
    for item in made:
        item.close()


def test_mode_one_has_no_mode_line_but_still_has_the_profile_note(storage):
    view = storage(STORAGE_PERSISTENT).api.locations_view()
    assert view["mode_line"] == "" and view["profile_note"] == llm_profile_editor.STORAGE_NOTE


def test_mode_two_with_a_file_names_the_file(storage, tmp_path: Path):
    last = make_file(tmp_path)
    item = storage(STORAGE_FILE, last)
    assert item.api.storage_unlock(PASSPHRASE)["ok"] is True
    view = item.api.locations_view()
    assert view["mode_line"] == MODE_FILE_LINE.format(file=last)
    assert view["profile_note"] == llm_profile_editor.STORAGE_NOTE  # モードにかかわらず出る


def test_mode_two_without_a_file_does_not_claim_a_file(storage, tmp_path: Path):
    waiting = storage(STORAGE_FILE, make_file(tmp_path))  # 合言葉を待っている間は、書き戻すファイルがまだ無い
    assert waiting.api.locations_view()["mode_line"] == MODE_FILE_MISSING_LINE
    gone = storage(STORAGE_FILE, tmp_path / "gone.cpconf")  # 前回のファイルが無い
    view = gone.api.locations_view()
    assert view["mode_line"] == MODE_FILE_MISSING_LINE and str(tmp_path / "gone.cpconf") not in view["mode_line"]
    assert view["profile_note"] == llm_profile_editor.STORAGE_NOTE


def test_mode_three_says_memory_only_and_keeps_the_profile_note(storage):
    view = storage(STORAGE_MEMORY).api.locations_view()
    assert view["mode_line"] == MODE_MEMORY_LINE and view["profile_note"] == llm_profile_editor.STORAGE_NOTE


# ---- 開く ----
@pytest.mark.parametrize("bad", ["other", "", "SETTINGS", " data", "/tmp", "../data", None, 1, True, False, ["settings"], {"kind": "data"}, b"data"])
def test_an_unknown_kind_is_refused_and_the_opener_is_never_called(rig, tmp_path: Path, bad):
    opened = Opened()
    r = rig(locations=locations_of(tmp_path), place_opener=opened)
    result = r.api.locations_open(bad)
    assert result["ok"] is False and result["code"] == "invalid_input"
    assert opened.paths == []


def test_each_kind_opens_its_own_existing_folder(rig, tmp_path: Path):
    locations = locations_of(tmp_path)
    logs = tmp_path / "my-logs"
    for path in (locations.settings_dir, locations.data_dir, logs):
        path.mkdir(parents=True)
    opened = Opened()
    r = rig(locations=locations, place_opener=opened)
    r.api._log_settings = LogSettings(logs)
    results = {kind: r.api.locations_open(kind) for kind in ("settings", "data", "logs")}
    assert opened.paths == [locations.settings_dir, locations.data_dir, logs]
    for kind, expected in (("settings", locations.settings_dir), ("data", locations.data_dir), ("logs", logs)):
        assert results[kind]["ok"] is True and results[kind]["opened"] == str(expected) and results[kind]["missing"] is False
        assert results[kind]["requested"] == str(expected) and results[kind]["kind"] == kind


def test_a_missing_folder_opens_the_nearest_existing_one_and_is_never_created(rig, tmp_path: Path):
    locations = locations_of(tmp_path)  # base も data も無い。tmp_path だけがある
    opened = Opened()
    r = rig(locations=locations, place_opener=opened)
    r.api._log_settings = LogSettings(locations.data_dir / "logs")
    for kind, wanted in (("settings", locations.settings_dir), ("data", locations.data_dir), ("logs", locations.data_dir / "logs")):
        result = r.api.locations_open(kind)
        assert result["ok"] is True and result["missing"] is True
        assert result["requested"] == str(wanted) and result["opened"] == str(tmp_path)
    assert opened.paths == [tmp_path, tmp_path, tmp_path]
    assert not locations.settings_dir.exists() and not locations.data_dir.exists()
    locations.settings_dir.mkdir(parents=True)  # 設定のフォルダだけができた：データのフォルダはその下なので、近いのは設定のフォルダ
    assert r.api.locations_open("logs")["opened"] == str(locations.settings_dir)
    locations.data_dir.mkdir()
    assert r.api.locations_open("logs")["opened"] == str(locations.data_dir)
    assert not (locations.data_dir / "logs").exists()


def test_a_file_with_the_name_of_the_folder_opens_its_parent(rig, tmp_path: Path):
    locations = locations_of(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    locations.data_dir.write_text("ファイル", encoding="utf-8")
    opened = Opened()
    r = rig(locations=locations, place_opener=opened)
    result = r.api.locations_open("data")
    assert result["ok"] is True and result["opened"] == str(locations.settings_dir) and result["missing"] is True
    assert opened.paths == [locations.settings_dir]


def test_a_failed_open_returns_the_failure_with_the_reason(rig, tmp_path: Path):
    locations = locations_of(tmp_path)
    locations.settings_dir.mkdir(parents=True)
    r = rig(locations=locations, place_opener=Opened(OSError(2, "No such file")))
    result = r.api.locations_open("settings")
    assert result["ok"] is False and result["code"] == "open_folder_failed"
    assert str(locations.settings_dir) in result["message"] and "No such file" in result["message"]


def test_the_log_folder_door_still_uses_the_old_opener_that_creates_the_folder(rig, tmp_path: Path):
    r = rig(locations=locations_of(tmp_path))
    opened = Opened()
    r.api._place_opener = opened
    assert r.api.open_log_folder() == {"ok": True}
    assert r.opened_folders == [r.log_directory]  # 端末ログのフォルダを開く今の口は、置き場所の欄の部品を使わない
    assert opened.paths == []
