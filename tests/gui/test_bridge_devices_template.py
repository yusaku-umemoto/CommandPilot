"""画面の口 devices_template_save（REQ-95）：保存先を選ぶ窓（偽物）を渡して、書けた・選ばず閉じた・窓が無い・既にある・書けない を確かめる。"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from commandpilot.settings.devices import importer, template
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import save_devices
from commandpilot.settings.devices.table import COLUMNS, read_table
from tests.gui.helpers import Rig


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


def test_the_new_name_is_public_and_takes_no_path() -> None:
    assert "devices_template_save" in PUBLIC_NAMES
    params = list(inspect.signature(Api.devices_template_save).parameters)
    assert params == ["self"]  # 画面からパスを渡す口は無い


def test_saves_the_template_where_the_dialog_chose(rig, tmp_path: Path) -> None:
    asked: list[str] = []
    target = tmp_path / "out" / "t.xlsx"
    target.parent.mkdir()

    def chooser(name: str) -> str:
        asked.append(name)
        return str(target)

    r = rig(template_chooser=chooser)
    result = r.api.devices_template_save()
    assert result == {"ok": True, "path": str(target), "kind": "xlsx", "devices": 0}
    assert asked == [template.DEFAULT_FILE_NAME] == ["commandpilot-devices-template.xlsx"]
    assert read_table(target).columns == COLUMNS
    # 書き足せば、そのまま取り込める（確かめだけ。機器一覧は書かない）
    plan = importer.plan_import(target, DeviceList(roots=[Folder("本社")], devices=[]), "本社")
    assert not plan.errors and plan.add == ()


def test_csv_choice_writes_csv(rig, tmp_path: Path) -> None:
    target = tmp_path / "t.csv"
    r = rig(template_chooser=lambda name: str(target))
    result = r.api.devices_template_save()
    assert result["ok"] is True and result["kind"] == "csv"
    assert target.read_bytes().startswith(b"\xef\xbb\xbf")


def test_closed_without_choosing_writes_nothing(rig, tmp_path: Path) -> None:
    r = rig(template_chooser=lambda name: None)
    assert r.api.devices_template_save() == {"ok": True, "path": None}
    assert list(tmp_path.glob("*.xlsx")) == [] and list(tmp_path.glob("*.csv")) == []


def test_no_dialog_points_to_the_cli(rig) -> None:
    r = rig()
    result = r.api.devices_template_save()
    assert result["ok"] is False and result["code"] == "unavailable"
    assert "devices template" in result["message"]


def test_dialog_failure_points_to_the_cli(rig) -> None:
    def broken(name: str) -> str:
        raise RuntimeError("no window")

    r = rig(template_chooser=broken)
    result = r.api.devices_template_save()
    assert result["ok"] is False and result["code"] == "unavailable"
    assert "devices template" in result["message"]


def test_a_file_chosen_again_in_the_save_dialog_is_replaced(rig, tmp_path: Path) -> None:
    """置き換えるかは、保存のダイアログ（OS）が人に確かめている。"""
    target = tmp_path / "t.xlsx"
    target.write_bytes(b"old")
    r = rig(template_chooser=lambda name: str(target))
    assert r.api.devices_template_save() == {"ok": True, "path": str(target), "kind": "xlsx", "devices": 0}
    assert read_table(target).columns == COLUMNS
    assert list(tmp_path.glob(".*.tmp")) == []


def test_unwritable_place_gives_the_reason(rig, tmp_path: Path) -> None:
    r = rig(template_chooser=lambda name: str(tmp_path / "nope" / "t.csv"))
    result = r.api.devices_template_save()
    assert result["ok"] is False and result["code"] == "template_error"
    assert "保存先のフォルダがありません" in result["message"]
    r2 = rig(template_chooser=lambda name: str(tmp_path / "t.txt"))
    result = r2.api.devices_template_save()
    assert result["ok"] is False and "xlsx" in result["message"]
    assert not (tmp_path / "t.txt").exists()


def test_the_current_devices_are_in_the_saved_template(rig, tmp_path: Path) -> None:
    target = tmp_path / "t.xlsx"
    r = rig(template_chooser=lambda name: str(target), devices_file=tmp_path / "devices.json")
    save_devices(tmp_path / "devices.json", DeviceList(roots=[Folder("本社")], devices=[
        Device(name="core-sw01", host="192.0.2.1", kind="ssh", port=22, username="admin", encoding="utf-8", hostname=None, folder=("本社",))]))
    result = r.api.devices_template_save()
    assert result["ok"] is True and result["devices"] == 1
    assert [row.cells["name"] for row in read_table(target).rows] == ["core-sw01"]


def test_an_unreadable_device_list_is_refused_before_the_dialog(rig, tmp_path: Path) -> None:
    asked: list[str] = []
    r = rig(template_chooser=lambda name: asked.append(name), devices_file=tmp_path / "devices.json")
    (tmp_path / "devices.json").write_text("{", encoding="utf-8")
    result = r.api.devices_template_save()
    assert result["ok"] is False and result["code"] == "devices_error"
    assert asked == []
