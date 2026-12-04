"""機器一覧の任意の列「窓の大きさを知らせない」（REQ-31。devices.json では no_resize_notice）。値はすべて架空。

値は 3 つ：None（空。全体の設定に従う）・True（知らせない）・False（知らせる）。
欄の確かめ・devices.json・TSV の列・取り込みの違いの比べ・画面の編集の口。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.settings.devices import editing, model, table
from commandpilot.settings.devices.editing import EditError
from commandpilot.settings.devices.importer import run_import
from commandpilot.settings.devices.model import Device, DeviceList, FieldError, Folder
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices, save_devices, to_data
from commandpilot.settings.devices.table import read_table
from commandpilot.settings.paths import Locations

HEADER = "名前\tホスト\t方式\tフォルダ\t窓の大きさを知らせない"


def make(name: str = "core1", kind: str = "ssh", **kwargs) -> Device:
    values = dict(host="192.0.2.10" if kind != "serial" else "COM3", kind=kind,
                  port={"serial": 9600, "ssh": 22, "telnet": 23}[kind], username="admin" if kind == "ssh" else None,
                  encoding="utf-8", hostname=None, folder=("本社",))
    values.update(kwargs)
    return Device(name=name, **values)


def sample(**kwargs) -> DeviceList:
    return DeviceList(roots=[Folder("本社")], devices=[make(**kwargs)])


@pytest.fixture
def locations(tmp_path: Path) -> Locations:
    settings = tmp_path / "settings"
    return Locations(settings, settings / "config.toml", tmp_path / "data")


def _tsv(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ---- 型・確かめ ----


def test_the_field_is_optional_and_defaults_to_none():
    assert make().no_resize_notice is None
    assert Device("a", "192.0.2.1", "telnet", 23, None, "utf-8", None, ("x",)).no_resize_notice is None


@pytest.mark.parametrize("value", [None, True, False])
def test_check_accepts_the_three_values(value):
    assert model.check_no_resize_notice(value) is value


@pytest.mark.parametrize("value", ["true", 1, 0, "", []])
def test_check_refuses_other_types(value):
    with pytest.raises(FieldError):
        model.check_no_resize_notice(value)


@pytest.mark.parametrize("text, expected", [("", None), ("  ", None), ("はい", True), ("true", True), ("TRUE", True), ("yes", True),
                                            ("1", True), ("いいえ", False), ("false", False), ("No", False), ("0", False)])
def test_the_text_parser_gives_none_for_an_empty_cell(text, expected):
    assert model.parse_no_resize_notice_text(text) is expected


def test_the_text_parser_refuses_other_words():
    with pytest.raises(FieldError) as caught:
        model.parse_no_resize_notice_text("たぶん")
    assert "ウィンドウサイズを通知しない" in str(caught.value)


@pytest.mark.parametrize("kind", ["ssh", "telnet", "serial"])
def test_all_three_kinds_can_use_the_field(kind):
    devices = sample(kind=kind, no_resize_notice=True)
    assert devices.devices[0].no_resize_notice is True


# ---- devices.json ----


def test_round_trip_keeps_the_three_values_and_the_version_stays_one(tmp_path: Path):
    path = tmp_path / "devices.json"
    original = DeviceList(roots=[Folder("本社")], devices=[
        make("a", "ssh", no_resize_notice=True), make("b", "telnet", no_resize_notice=False), make("c", "serial")])
    save_devices(path, original)
    data = json.loads(path.read_text("utf-8"))
    assert data["schema_version"] == "1"
    assert [d["no_resize_notice"] for d in data["devices"]] == [True, False, None]  # 書くときは null も書く
    assert [d.no_resize_notice for d in load_devices(path).devices] == [True, False, None]


def test_a_file_without_the_field_or_with_null_is_read_as_none(tmp_path: Path):
    data = to_data(sample(no_resize_notice=True))
    del data["devices"][0]["no_resize_notice"]
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    assert load_devices(path).devices[0].no_resize_notice is None
    data["devices"][0]["no_resize_notice"] = None
    path.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    assert load_devices(path).devices[0].no_resize_notice is None


@pytest.mark.parametrize("value", ["true", 1, 0, "", []])
def test_a_wrong_value_in_the_file_is_an_error_with_the_place(tmp_path: Path, value):
    data = to_data(sample())
    data["devices"][0]["no_resize_notice"] = value
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data), "utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert "no_resize_notice" in str(caught.value)


# ---- 表（TSV）----


def test_the_column_is_optional_and_read_in_japanese_and_english(tmp_path: Path):
    japanese = read_table(_tsv(tmp_path / "a.tsv", [HEADER, "c1\t192.0.2.1\ttelnet\t本社\tはい"]))
    assert japanese.columns[-1] == table.COL_NO_RESIZE_NOTICE == "no_resize_notice"
    english = read_table(_tsv(tmp_path / "b.tsv", ["name\thost\tkind\tfolder\tno_resize_notice", "c1\t192.0.2.1\ttelnet\t本社\ttrue"]))
    assert english.columns[-1] == "no_resize_notice"
    plain = read_table(_tsv(tmp_path / "c.tsv", ["名前\tホスト\t方式\tフォルダ", "c1\t192.0.2.1\ttelnet\t本社"]))
    assert table.COL_NO_RESIZE_NOTICE not in plain.columns
    assert table.COL_NO_RESIZE_NOTICE in table.COLUMNS and table.COL_NO_RESIZE_NOTICE not in table.REQUIRED_COLUMNS
    assert table.LABELS[table.COL_NO_RESIZE_NOTICE] == "ウィンドウサイズを通知しない"


def test_import_reads_true_false_and_empty(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", [
        HEADER,
        "empty\t192.0.2.1\ttelnet\t本社\t",
        "yes\t192.0.2.2\tssh\t本社\tはい",
        "no\t192.0.2.3\ttelnet\t本社\tfalse",
        "serial\tCOM3\tserial\t本社\tTRUE",
    ])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 0 and outcome.written, outcome.plan.errors
    got = {d.name: d.no_resize_notice for d in load_devices(devices_path(locations)).devices}
    assert got == {"empty": None, "yes": True, "no": False, "serial": True}


def test_import_without_the_column_gives_none(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", ["名前\tホスト\t方式\tフォルダ", "c1\t192.0.2.1\ttelnet\t本社"])
    assert run_import(source, locations).written
    device = load_devices(devices_path(locations)).find_device("c1")
    assert device is not None and device.no_resize_notice is None


def test_a_wrong_value_is_an_error_of_that_row_and_nothing_is_written(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", [HEADER, "ok\t192.0.2.1\ttelnet\t本社\ttrue", "bad\t192.0.2.2\ttelnet\t本社\tたぶん"])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 2 and outcome.written is False
    assert {(e.row, e.column) for e in outcome.plan.errors} == {(3, "ウィンドウサイズを通知しない")}
    assert not devices_path(locations).exists()


def test_the_differing_fields_include_the_column(tmp_path: Path, locations: Locations):
    first = _tsv(tmp_path / "a.tsv", [HEADER, "c1\t192.0.2.1\ttelnet\t本社\t"])
    assert run_import(first, locations).written
    again = _tsv(tmp_path / "b.tsv", [HEADER, "c1\t192.0.2.1\ttelnet\t本社\ttrue"])
    outcome = run_import(again, locations)
    assert outcome.written is False and outcome.exit_code == 0
    assert outcome.plan.existing[0].differing == ("ウィンドウサイズを通知しない",)
    same = _tsv(tmp_path / "c.tsv", [HEADER, "c1\t192.0.2.1\ttelnet\t本社\t"])
    assert len(run_import(same, locations).plan.skipped) == 1  # 空は None で、中身が同じなら飛ばす
    false_vs_empty = _tsv(tmp_path / "d.tsv", [HEADER, "c1\t192.0.2.1\ttelnet\t本社\tfalse"])
    assert run_import(false_vs_empty, locations).plan.existing[0].differing == ("ウィンドウサイズを通知しない",)  # 空と false は別


# ---- 画面の編集の口 ----


def test_the_screen_values_are_empty_true_and_false_texts():
    assert "no_resize_notice" in editing.FIELD_NAMES
    assert editing.new_device_raw(sample())["no_resize_notice"] == ""
    assert editing.device_to_raw(make())["no_resize_notice"] == ""
    assert editing.device_to_raw(make(no_resize_notice=True))["no_resize_notice"] == "true"
    assert editing.device_to_raw(make(no_resize_notice=False))["no_resize_notice"] == "false"


@pytest.mark.parametrize("kind, host", [("ssh", "192.0.2.5"), ("telnet", "192.0.2.5"), ("serial", "COM4")])
@pytest.mark.parametrize("given, expected", [("", None), (None, None), ("true", True), ("false", False), (True, True), (False, False)])
def test_adding_a_device_reads_the_field_for_every_kind(kind, host, given, expected):
    devices = sample()
    raw = {"name": "new1", "host": host, "kind": kind, "port": model.DEFAULT_PORTS[kind], "no_resize_notice": given}
    result = editing.add_device(devices, raw)
    added = result.devices.find_device("new1")
    assert added is not None and added.no_resize_notice is expected


def test_editing_changes_only_when_given_and_keeps_the_value_otherwise():
    devices = sample(no_resize_notice=True)
    kept = editing.update_device(devices, "core1", {"hostname": "core"})
    assert kept.devices.devices[0].no_resize_notice is True  # 渡さない欄は今の値のまま
    cleared = editing.update_device(devices, "core1", {"no_resize_notice": ""})
    assert cleared.devices.devices[0].no_resize_notice is None
    flipped = editing.update_device(devices, "core1", {"no_resize_notice": "false"})
    assert flipped.devices.devices[0].no_resize_notice is False
    assert flipped.change.edited == (("core1", "core1"),)
    unchanged = editing.update_device(devices, "core1", {"no_resize_notice": "true"})
    assert unchanged.devices.devices[0].no_resize_notice is True and unchanged.change.edited == ()


@pytest.mark.parametrize("bad", ["たぶん", 1, ["true"]])
def test_a_wrong_screen_value_is_an_error_of_that_field(bad):
    with pytest.raises(EditError) as caught:
        editing.update_device(sample(), "core1", {"no_resize_notice": bad})
    assert caught.value.code == "invalid_input" and set(caught.value.errors) == {"no_resize_notice"}


def test_editing_this_field_is_not_a_protected_change():
    """保護された設定（フォルダの許可・必ず承認・聞く形・ホスト鍵の自動許可・登録コマンド）ではない：聞く形の変更として扱われない。"""
    devices = sample()
    result = editing.update_device(devices, "core1", {"no_resize_notice": "true"})
    assert result.change.prompts == ()
