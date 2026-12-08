"""ブリッジの、AI の欄の機器一覧の編集（REQ-98）の内部の口 ``_app_preview_edit``・``_app_saved_lookup``：試しの計画は何も書かず・札も残さない・公開の口は増えない。値はすべて架空。"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.flows import device_edit as de
from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from commandpilot.settings.devices import editing, model
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import save_devices
from tests.gui.helpers import Rig, audit_file_of, confirm_file_values

ALLOW = model.LlmPermission(model.LIST_MODE, ("a" * 32,))


def make(name: str, folder: tuple[str, ...], host: str) -> Device:
    return Device(name=name, host=host, port=22, folder=folder, username="admin", encoding="utf-8", hostname=None, kind="ssh")


@pytest.fixture
def rig(tmp_path: Path):
    made: list[Rig] = []

    def build() -> Rig:
        path = tmp_path / "settings" / "devices.json"
        save_devices(path, DeviceList(roots=[Folder("検証", children=[Folder("下")], llm_profiles=ALLOW), Folder("別")],
                                      devices=[make("sw-a", ("検証",), "192.0.2.11"), make("sw-b", ("別",), "192.0.2.12")]))
        confirm_file_values(tmp_path, devices_file=path)
        r = Rig(tmp_path, devices_file=path)
        made.append(r)
        return r

    yield build
    for r in made:
        r.close()


def state(tmp_path: Path) -> tuple[bytes, bytes]:
    return (tmp_path / "settings" / "devices.json").read_bytes(), audit_file_of(tmp_path).read_bytes()


def test_the_public_doors_stay_137_and_the_preview_doors_are_not_among_them():
    assert len(PUBLIC_NAMES) == 137 and len(set(PUBLIC_NAMES)) == 137
    for name in ("_app_preview_edit", "_app_saved_lookup", "app_preview_edit", "preview_edit", "saved_lookup"):
        assert name not in PUBLIC_NAMES
    assert callable(Api._app_preview_edit) and callable(Api._app_saved_lookup)


def test_a_preview_of_a_move_writes_nothing_leaves_no_token_and_says_a_confirmation_will_come(rig, tmp_path):
    r = rig()
    before = state(tmp_path)
    result = r.api._app_preview_edit(
        lambda devices: editing.update_device(devices, "sw-b", {**editing.device_to_raw(devices.find_device("sw-b")), "folder": "検証"}))
    assert result["ok"] is True and result["confirm"] is True  # 機器を移すときは、いつも確認の窓が出る
    assert result["changed_devices"] == ["sw-b"]  # 移す先の許可が、移す機器に効く（別 → 検証）
    assert state(tmp_path) == before
    assert r.api._plans == {} and r.api._plan_hooks == {}


def test_a_preview_of_a_host_edit_needs_no_confirmation_and_writes_nothing(rig, tmp_path):
    r = rig()
    before = state(tmp_path)
    result = r.api._app_preview_edit(lambda devices: editing.update_device(devices, "sw-a", {**editing.device_to_raw(devices.find_device("sw-a")), "host": "192.0.2.77"}))
    assert result == {"ok": True, "confirm": False, "changed_devices": [], "folder_settings": False, "empty": False}
    assert state(tmp_path) == before and r.api._plans == {}


def test_a_preview_of_deleting_a_folder_with_protected_settings_says_the_settings_vanish(rig, tmp_path):
    r = rig()
    before = state(tmp_path)

    def delete(devices: DeviceList):
        removed = editing.remove_folder_tree(devices, ("検証",))
        return editing.EditResult(removed.devices, editing.replace(removed.change, folder_settings=de.folder_settings_removed(devices, ("検証",))))

    result = r.api._app_preview_edit(delete)
    assert result["ok"] is True and result["confirm"] is True and result["folder_settings"] is True
    assert state(tmp_path) == before and r.api._plans == {}


def test_a_preview_that_cannot_be_planned_returns_the_reason_and_writes_nothing(rig, tmp_path):
    r = rig()
    before = state(tmp_path)
    result = r.api._app_preview_edit(lambda devices: editing.remove_folder_tree(devices, ("ない",)))
    assert result["ok"] is False and result["code"] == "not_found" and result["message"]
    assert state(tmp_path) == before and r.api._plans == {}


def test_the_saved_lookup_reads_the_confirmed_values_from_the_audit_log(rig):
    r = rig()
    lookup = r.api._app_saved_lookup()
    assert lookup is not None
    from commandpilot.safety.protected import values

    assert lookup(values.device_place("sw-a"), values.D_FOLDER) == "検証"
    assert lookup(values.device_place("ない機器"), values.D_FOLDER) is None
