"""承認必須の新しい項目「ほかの機器への乗り込み」（hop。REQ-65）の設定の土台。値はすべて架空。

省いたファイルが読める（省いたら「引き継ぐ」・最上位ではオン）・書くときは全項目・子は親を引き継ぐ・オフにすると確認と監査ログ・
手での書き換えの検出・タブの題と端末の枠の印・古い .cpconf が取り込める・CLI の folder-settings で変えられる（TTY だけ）・画面の説明の1行。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.gui.device_request import request_from_device
from commandpilot.safety.protected import change, describe, detect, guard
from commandpilot.safety.protected.change import SettingChange
from commandpilot.safety.protected.guard import ProtectedPaths
from commandpilot.settings.config import Config
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import APPROVE_HOP, INHERIT, Device, DeviceList, Folder
from commandpilot.settings.devices.store import DevicesFileError, devices_from_data, load_devices, save_devices, to_data
from commandpilot.settings.transfer import bundle as bundles
from tests.cli_edit_support import audit_entries, new_home, run, snapshot
from tests.gui.helpers import audit_file_of, confirm_file_values
from tests.protected_support import World, loosen_folder, sample_devices

STATIC = Path(__file__).resolve().parents[1] / "src" / "commandpilot" / "gui" / "static"
FOUR = ("unknown", "outbound", "disconnect_risk", "dangerous")


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path)
    w.write_devices()
    w.write_config(Config())
    w.confirm_everything()
    return w


def file_data(devices: DeviceList, *, drop_hop: bool = True) -> dict:
    """今の形の設定ファイルの中身から、hop だけを省いた（古い形の）ものを作る。"""
    data = json.loads(json.dumps(to_data(devices)))

    def strip(folders: list[dict]) -> None:
        for folder in folders:
            if drop_hop:
                folder["must_approve"].pop(APPROVE_HOP)
            strip(folder["folders"])

    strip(data["folders"])
    return data


# ---- 項目の名前・並び・表示名 ----


def test_the_item_is_the_last_and_has_the_label() -> None:
    assert APPROVE_HOP == "hop" and model.MUST_APPROVE_ITEMS[-1] == "hop" and model.MUST_APPROVE_ITEMS[:4] == FOUR
    assert model.MUST_APPROVE_LABELS["hop"] == "ほかの機器への乗り込み"
    assert model.MUST_APPROVE_OPTIONAL_ITEMS == ("hop",)  # 省いてよいのはこの項目だけ（4つは今までどおり必須）


# ---- 読む・書く ----


def test_a_file_without_hop_is_read_as_inherit_and_the_top_level_is_on(tmp_path: Path) -> None:
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(file_data(sample_devices())), "utf-8")
    loaded = load_devices(path)
    assert all(loaded.folder(p).must_approve[APPROVE_HOP] == INHERIT for p in loaded.folder_paths())  # type: ignore[union-attr]
    for name in ("core1", "hq1", "osaka1"):
        assert loaded.effective_must_approve(loaded.find_device(name))[APPROVE_HOP] is True  # type: ignore[arg-type]


def test_the_four_old_items_are_still_required(tmp_path: Path) -> None:
    data = file_data(sample_devices())
    del data["folders"][0]["must_approve"]["dangerous"]
    with pytest.raises(DevicesFileError, match="がありません"):
        devices_from_data(data, "テスト")


def test_hop_must_be_a_valid_value_when_it_is_written(tmp_path: Path) -> None:
    data = file_data(sample_devices(), drop_hop=False)
    data["folders"][0]["must_approve"]["hop"] = "maybe"
    with pytest.raises(DevicesFileError):
        devices_from_data(data, "テスト")


def test_writing_always_writes_every_item_and_the_version_stays_one(tmp_path: Path) -> None:
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(file_data(sample_devices())), "utf-8")
    save_devices(path, load_devices(path))
    data = json.loads(path.read_text("utf-8"))
    assert data["schema_version"] == "1"
    assert list(data["folders"][0]["must_approve"]) == [*FOUR, "hop"]
    assert data["folders"][0]["must_approve"]["hop"] == "inherit"


def test_a_folder_made_without_hop_gets_inherit() -> None:
    folder = Folder("古い作り方", must_approve=dict.fromkeys(FOUR, INHERIT))
    assert folder.must_approve == {**dict.fromkeys(FOUR, INHERIT), "hop": INHERIT}


def test_children_inherit_the_parent_value() -> None:
    devices = sample_devices()
    loosen_folder(devices, ("東京",), hop=False)
    assert devices.effective_must_approve(devices.find_device("core1"))[APPROVE_HOP] is False  # type: ignore[arg-type]
    assert devices.effective_must_approve(devices.find_device("osaka1"))[APPROVE_HOP] is True  # type: ignore[arg-type]
    loosen_folder(devices, ("東京", "本社"), hop=True)  # 子が自分の値を持てば、そちらが勝つ
    assert devices.effective_must_approve(devices.find_device("core1"))[APPROVE_HOP] is True  # type: ignore[arg-type]
    assert devices.effective_must_approve(devices.find_device("hq1"))[APPROVE_HOP] is True  # type: ignore[arg-type]


# ---- 保護された設定：オフは確認と監査ログ ----


def test_turning_it_off_needs_the_confirmation_and_the_audit_log(world: World) -> None:
    plan = change.plan_change(world.paths, [SettingChange("folder:東京", "must_approve.hop", False)])
    assert plan.needs_confirm
    [lowering] = plan.lowerings
    assert lowering.setting == "must_approve.hop" and set(lowering.devices) == {"core1", "hq1"}  # 大阪は入らない
    text = describe.describe(lowering)
    assert "ほかの機器への乗り込み" in text.title and text.warning.startswith("警告")
    assert any("ssh core-sw02 が承認なしで送られます" in example for example in text.examples)
    change.apply_plan(world.paths, plan, world.log())
    written = [e["payload"] for e in world.audit_entries() if e["kind"] == "protected_setting_changed"][-1]
    assert (written["setting"], written["before"], written["after"]) == ("must_approve.hop", "inherit", False)
    assert world.read_devices().folder(("東京",)).must_approve[APPROVE_HOP] is False  # type: ignore[union-attr]
    assert world.effective().device_by_name("core1").must_approve[APPROVE_HOP] is False  # type: ignore[union-attr]


def test_turning_it_on_needs_no_confirmation(world: World) -> None:
    world.save_on_screen("folder:東京", "must_approve.hop", False, before="inherit")
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), hop=False))
    plan = change.plan_change(world.paths, [SettingChange("folder:東京", "must_approve.hop", True)])
    assert not plan.needs_confirm


def test_a_hand_edit_to_off_is_found_and_does_not_take_effect_until_confirmed(world: World) -> None:
    world.edit_devices(lambda d: loosen_folder(d, ("東京",), hop=False))
    edits = detect.find_manual_edits(world.effective())
    [found] = [e for e in edits if e.setting == "must_approve.hop"]
    assert found.place == "folder:東京" and found.found is False and found.lowered is True
    assert world.effective().device_by_name("core1").must_approve[APPROVE_HOP] is True  # type: ignore[union-attr]
    world.confirm_everything()
    assert world.effective().device_by_name("core1").must_approve[APPROVE_HOP] is False  # type: ignore[union-attr]


def test_an_old_saved_record_without_hop_does_not_report_a_manual_edit(world: World) -> None:
    assert [e for e in detect.find_manual_edits(world.effective()) if e.setting == "must_approve.hop"] == []


# ---- タブの題と端末の枠の印 ----


def test_the_tab_title_and_the_frame_mark_name_the_item_when_it_is_off(tmp_path: Path) -> None:
    risky = Folder("検証", must_approve={**dict.fromkeys(FOUR, INHERIT), "hop": False})
    devices = DeviceList(roots=[risky], devices=[Device("sw1", "192.0.2.30", "telnet", 23, None, "utf-8", None, ("検証",))])
    path = tmp_path / "settings" / "devices.json"
    save_devices(path, devices)
    paths = ProtectedPaths(tmp_path / "settings" / "config.toml", path, audit_file_of(tmp_path))
    assert request_from_device({"device_name": "sw1"}, path).must_approve_off == ()  # 確かめる前は効かない
    confirm_file_values(tmp_path, path)
    request = request_from_device({"device_name": "sw1"}, path, None, paths)
    assert request.must_approve_off == ("ほかの機器への乗り込み",)
    assert request.marks == ("承認必須を無効：ほかの機器への乗り込み",)


# ---- 古い .cpconf（設定の書き出し）が取り込める ----


def test_an_old_cpconf_content_without_hop_is_accepted() -> None:
    content = bundles.build_content(bundles.Bundle(contents=(bundles.KIND_DEVICES,), devices=sample_devices()))

    def strip(folders: list[dict]) -> None:
        for folder in folders:
            folder["must_approve"].pop(APPROVE_HOP)
            strip(folder["folders"])

    strip(content[bundles.KIND_DEVICES]["folders"])
    parsed = bundles.parse_content(content)
    assert parsed.devices is not None
    assert all(parsed.devices.folder(p).must_approve[APPROVE_HOP] == INHERIT for p in parsed.devices.folder_paths())  # type: ignore[union-attr]
    # 新しい書き出しは hop も書く
    assert APPROVE_HOP in bundles.build_content(parsed)[bundles.KIND_DEVICES]["folders"][0]["must_approve"]


# ---- CLI：devices-edit folder-settings --must-approve hop=… ----


def test_the_cli_changes_hop_only_with_a_tty_and_yes(tmp_path: Path) -> None:
    home = new_home(tmp_path / "cli")
    before = snapshot(home)
    code, out, err = run(["devices", "folder-settings", "東京/支社", "--must-approve", "hop=off"], home, typed="yes\n", tty=False)
    assert code == 2 and snapshot(home) == before  # TTY でないと、何も変わらない
    code, out, err = run(["devices", "folder-settings", "東京/支社", "--must-approve", "hop=off"], home, typed="no\n")
    assert code == 2 and snapshot(home) == before
    code, out, err = run(["devices", "folder-settings", "東京/支社", "--must-approve", "hop=off"], home, typed="yes\n")
    assert code == 0, err
    assert "ほかの機器への乗り込み" in err and "警告" in err  # 画面の確認の窓と同じ中身
    assert load_devices(home.world.devices_file).folder(("東京", "支社")).must_approve[APPROVE_HOP] is False  # type: ignore[union-attr]
    assert any(e["kind"] == "protected_setting_changed" and e["payload"]["setting"] == "must_approve.hop" for e in audit_entries(home.world))
    code, out, err = run(["devices", "folder-settings", "東京/支社", "--must-approve", "hop=inherit"], home, typed="yes\n")
    assert code == 0, err
    assert load_devices(home.world.devices_file).folder(("東京", "支社")).must_approve[APPROVE_HOP] == INHERIT  # type: ignore[union-attr]


def test_the_cli_lists_hop_in_the_folder_settings(tmp_path: Path) -> None:
    home = new_home(tmp_path / "cli")
    code, out, err = run(["devices", "folder-settings", "東京/本社", "--json"], home, tty=False)
    assert code == 0
    assert "hop" in [row["item"] for row in json.loads(out)["must_approve"]]
    code, out, err = run(["devices", "folder-settings", "東京/本社"], home, tty=False)
    assert "ほかの機器への乗り込み" in out


# ---- 画面の静的な検査 ----


def test_the_screen_has_the_hint_line_for_hop() -> None:
    script = (STATIC / "terminal.js").read_text("utf-8")
    start = script.index("const MUST_APPROVE_HINTS")
    block = script[start:script.index("};", start)]
    assert "hop:" in block and "ssh・telnet" in block and "乗り込む" in block
    for item in model.MUST_APPROVE_ITEMS:
        assert f"{item}:" in block  # どの項目にも説明がある
    assert guard.DEFAULT_EFF.must_approve[APPROVE_HOP] is True
