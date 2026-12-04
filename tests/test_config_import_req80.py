"""「シリアル」フォルダと設定の書き出し・取り込み・覚え方②③（REQ-80。ADR-0041 決定1）。値はすべて架空。

- 取り込みで消えても作り直す（決まりはすべて「引き継ぐ」。確かめの要る下げる変更にならない）
- 書き出し・取り込みで、このフォルダの決まりが残る
- 空の「シリアル」フォルダだけの機器一覧は、空として扱う（空の設定を書き出させない）
- ②③で読み込んだ後・初期状態で始めた後に、このフォルダがあり、それだけでは書き戻しが起きない
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.safety.storage import session as storage
from commandpilot.safety.transfer import importing
from commandpilot.safety.transfer.common import current_bundle
from commandpilot.safety.transfer.exporting import export_config
from commandpilot.settings.config import STORAGE_FILE, STORAGE_MEMORY
from commandpilot.settings.devices import model, serial_folder
from commandpilot.settings.devices.model import DeviceList, Folder, LlmPermission
from commandpilot.settings.devices.store import load_devices, save_devices
from commandpilot.settings.storage import memory
from commandpilot.settings.transfer import bundle as bundles
from tests.protected_support import make_device
from tests.storage_support import Rig, make_file
from tests.transfer_support import FAST_KDF, NOW, PASSPHRASE, Home

NAME = "シリアル"
LLM_ID = "a" * 32


@pytest.fixture
def source(tmp_path: Path) -> Home:
    return Home(tmp_path / "a").fill()


@pytest.fixture
def target(tmp_path: Path) -> Home:
    return Home(tmp_path / "b")


def export(home: Home, kinds=bundles.DEFAULT_KINDS, name: str = "out.cpconf") -> Path:
    return export_config(home.paths, home.root / name, kinds, PASSPHRASE, audit=home.audit("gui"), store=home.store, now=NOW, kdf=FAST_KDF).path


def prepare(home: Home, file: Path) -> importing.PreparedImport:
    return importing.prepare_import(home.paths, file, PASSPHRASE)


def apply(home: Home, prepared) -> importing.ImportOutcome:
    return importing.apply_import(home.paths, prepared, audit=home.audit("cli"), store=home.store, confirmed=True, now=NOW)


def names(devices: DeviceList) -> list[str]:
    return [root.name for root in devices.roots]


# ---- 取り込み ----


def test_a_file_without_the_serial_folder_gets_it_made_again_after_the_import(source: Home, target: Home):
    assert NAME not in names(load_devices(source.paths.devices_file))
    file = export(source)
    prepared = prepare(target, file)
    assert names(prepared.devices)[-1] == NAME and prepared.devices.roots[-1] == Folder(NAME)  # 確認の表にも「作る」と出る（新しいフォルダの差分）
    assert NAME in prepared.preview.folders.added
    apply(target, prepared)
    after = load_devices(target.paths.devices_file)
    assert names(after) == [*names(load_devices(source.paths.devices_file)), NAME]
    assert after.devices == load_devices(source.paths.devices_file).devices


def test_the_made_folder_inherits_everything_so_the_import_needs_no_extra_confirmation(source: Home, target: Home):
    file = export(source)
    with_serial = prepare(target, file)
    plain_names = [root.name for root in with_serial.devices.roots if root.name != NAME]
    assert plain_names and not any(item.place.endswith(NAME) for item in with_serial.plan.items if hasattr(item, "place"))
    assert not [item for item in with_serial.plan.lowerings if NAME in str(item)]  # 下げる変更に数えない


def test_the_serial_folders_rules_survive_export_and_import(source: Home, target: Home):
    devices = load_devices(source.paths.devices_file)
    devices.roots.append(Folder(NAME, llm_profiles=LlmPermission(model.LIST_MODE, (LLM_ID,))))
    save_devices(source.paths.devices_file, devices)
    source.world.confirm_everything()
    apply(target, prepare(target, export(source)))
    kept = load_devices(target.paths.devices_file).folder((NAME,))
    assert kept.llm_profiles == LlmPermission(model.LIST_MODE, (LLM_ID,))
    assert names(load_devices(target.paths.devices_file)).count(NAME) == 1  # 二重に作らない


def test_an_import_that_has_no_devices_leaves_the_devices_file_alone(source: Home, target: Home):
    file = export(source, (bundles.KIND_COMMANDS,))
    prepared = prepare(target, file)
    assert prepared.devices is None
    apply(target, prepared)
    assert not target.paths.devices_file.exists()


# ---- 空の判定 ----


def test_a_serial_folder_that_inherits_everything_alone_is_an_empty_devices_bundle(tmp_path: Path):
    home = Home(tmp_path / "me")
    save_devices(home.paths.devices_file, DeviceList(roots=[Folder(NAME)]))
    bundle, _ = current_bundle(home.paths, (bundles.KIND_DEVICES,), None)
    assert storage.bundle_is_empty(bundle) is True
    save_devices(home.paths.devices_file, DeviceList(roots=[Folder(NAME)], devices=[make_device("tty1", (NAME,), kind="serial", host="COM3", port=9600)]))
    bundle, _ = current_bundle(home.paths, (bundles.KIND_DEVICES,), None)
    assert storage.bundle_is_empty(bundle) is False
    save_devices(home.paths.devices_file, DeviceList(roots=[Folder(NAME, llm_profiles=LlmPermission(model.LIST_MODE, (LLM_ID,)))]))
    bundle, _ = current_bundle(home.paths, (bundles.KIND_DEVICES,), None)
    assert storage.bundle_is_empty(bundle) is False


# ---- ②③ ----


def test_mode_3_starts_with_the_serial_folder_in_memory_and_without_writing_files(tmp_path: Path):
    rig = Rig(tmp_path, mode=STORAGE_MEMORY).begin()
    assert names(load_devices(rig.paths.devices_file)) == [NAME] and rig.local_files() == []
    assert rig.session.state == storage.S_MEMORY and rig.session.unsaved is False and rig.events == 0  # 足すだけで、書き戻しの知らせは出さない
    assert not memory.is_placed(rig.paths.config_file)


def test_mode_2_after_loading_a_file_has_the_folder_and_does_not_write_back_by_itself(tmp_path: Path):
    last = make_file(tmp_path)
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    before = last.read_bytes()
    assert rig.session.state == storage.S_READY
    loaded = load_devices(rig.paths.devices_file)
    assert names(loaded)[-1] == NAME and loaded.roots[-1] == Folder(NAME)
    assert rig.session.unsaved is False and last.read_bytes() == before  # それだけで書き戻しは起きない
    assert "storage_file_written" not in rig.audit_kinds()


def test_mode_2_starting_empty_has_the_folder_and_marks_nothing_unsaved(tmp_path: Path):
    rig = Rig(tmp_path, last_file=tmp_path / "gone.cpconf").begin()
    assert rig.session.start_empty().ok
    assert names(load_devices(rig.paths.devices_file)) == [NAME]
    assert rig.session.unsaved is False and rig.local_files() == []


def test_an_empty_mode_2_session_does_not_offer_a_file_with_only_the_serial_folder(tmp_path: Path):
    rig = Rig(tmp_path, last_file=tmp_path / "gone.cpconf").begin()
    rig.session.start_empty()
    assert rig.session.omitted_kinds() == ()  # 「シリアル」フォルダだけ。ファイルに入れていない種類として数えない


def test_the_sorting_keeps_a_serial_folder_that_was_in_the_loaded_file(tmp_path: Path):
    """読み込むファイルにすでに「シリアル」があるときは、そのまま（二重に足さない）。"""
    root = tmp_path / "x"
    home = Home(root / "src").fill()
    devices = load_devices(home.paths.devices_file)
    devices.roots.append(Folder(NAME, llm_profiles=LlmPermission(model.LIST_MODE, (LLM_ID,))))
    save_devices(home.paths.devices_file, devices)
    home.world.confirm_everything()
    last = export_config(home.paths, root / "last.cpconf", bundles.DEFAULT_KINDS, PASSPHRASE, audit=home.audit("gui"), store=home.store,
                         now=NOW, kdf=FAST_KDF).path
    rig = Rig(root, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    loaded = load_devices(rig.paths.devices_file)
    assert names(loaded).count(NAME) == 1 and loaded.folder((NAME,)).llm_profiles == LlmPermission(model.LIST_MODE, (LLM_ID,))
    assert serial_folder.has_serial_folder(loaded)
