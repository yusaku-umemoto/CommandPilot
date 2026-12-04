"""機器一覧の端末の欄：Enter改行（CR・LF・CRLF）と Backspace（DEL・BS）（REQ-20）。値はすべて架空。

欄の確かめ・devices.json（欄の無い版 1 のファイルも読める。schema_version は "1" のまま）・TSV の任意の列・
取り込みでの違いの比べ・送信の口との値の一致。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.settings.devices import model, table
from commandpilot.settings.devices.importer import run_import
from commandpilot.settings.devices.model import Device, DeviceList, FieldError, Folder
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices, save_devices, to_data
from commandpilot.settings.devices.table import read_table
from commandpilot.settings.paths import Locations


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


# ---- 型の既定値・送信の口との一致 ----


def test_the_new_fields_are_optional_and_default_to_cr_and_del():
    device = Device("a", "192.0.2.1", "telnet", 23, None, "utf-8", None, ("x",))
    assert (device.enter, device.backspace) == ("CR", "DEL")
    assert (model.DEFAULT_ENTER, model.DEFAULT_BACKSPACE) == ("CR", "DEL")


def test_the_values_are_the_same_in_settings_and_the_send_port():
    """設定の部品は端末の部品を import できないので、同じ値を持つ。同じであることをここで確かめる（文字コードと同じやり方）。"""
    from commandpilot.terminal import sendport

    assert set(model.ENTERS) == set(sendport.ENTERS) == {"CR", "LF", "CRLF"}
    assert set(model.BACKSPACES) == set(sendport.BACKSPACES) == {"DEL", "BS"}
    assert model.DEFAULT_ENTER == sendport.DEFAULT_ENTER and model.DEFAULT_BACKSPACE == sendport.DEFAULT_BACKSPACE
    for value in model.ENTERS:
        sendport.check_enter(value)
    for value in model.BACKSPACES:
        sendport.check_backspace(value)


# ---- 欄の確かめ ----


@pytest.mark.parametrize("value, expected", [("CR", "CR"), ("LF", "LF"), ("CRLF", "CRLF"), ("crlf", "CRLF"), (" lf ", "LF")])
def test_enter_accepts_the_three_values_in_any_case(value, expected):
    assert model.check_enter(value) == expected


@pytest.mark.parametrize("value", ["", "CRCR", "\r\n", "改行", "NL"])
def test_enter_refuses_other_values(value):
    with pytest.raises(FieldError) as caught:
        model.check_enter(value)
    assert "CR・LF・CRLF" in str(caught.value)


def test_enter_and_backspace_refuse_non_text():
    for check in (model.check_enter, model.check_backspace):
        with pytest.raises(FieldError):
            check(1)  # type: ignore[arg-type]


@pytest.mark.parametrize("value, expected", [("DEL", "DEL"), ("BS", "BS"), ("del", "DEL"), (" bs ", "BS")])
def test_backspace_accepts_the_two_values_in_any_case(value, expected):
    assert model.check_backspace(value) == expected


@pytest.mark.parametrize("value", ["", "^H", "backspace", "\x08"])
def test_backspace_refuses_other_values(value):
    with pytest.raises(FieldError) as caught:
        model.check_backspace(value)
    assert "DEL・BS" in str(caught.value)


def test_the_text_parsers_use_the_default_for_an_empty_cell():
    assert model.parse_enter_text("") == "CR" and model.parse_enter_text("  ") == "CR"
    assert model.parse_backspace_text("") == "DEL" and model.parse_backspace_text("  ") == "DEL"
    assert model.parse_enter_text("lf") == "LF" and model.parse_backspace_text("bs") == "BS"


def test_all_three_kinds_can_use_the_fields():
    for kind in ("ssh", "telnet", "serial"):
        model.check_device_list(DeviceList(roots=[Folder("本社")], devices=[make(kind=kind, enter="CRLF", backspace="BS")]))


def test_a_list_with_a_bad_value_is_refused_at_the_check():
    with pytest.raises(FieldError):
        model.check_device_list(sample(enter="XX"))


# ---- devices.json ----


def test_round_trip_keeps_the_values_and_the_version_stays_one(tmp_path: Path):
    path = tmp_path / "devices.json"
    original = DeviceList(roots=[Folder("本社")], devices=[
        make("a", "ssh", enter="CRLF", backspace="BS"), make("b", "telnet", enter="LF"), make("c", "serial", backspace="BS")])
    save_devices(path, original)
    data = json.loads(path.read_text("utf-8"))
    assert data["schema_version"] == "1"
    assert [(d["enter"], d["backspace"]) for d in data["devices"]] == [("CRLF", "BS"), ("LF", "DEL"), ("CR", "BS")]
    loaded = load_devices(path)
    assert [(d.enter, d.backspace) for d in loaded.devices] == [("CRLF", "BS"), ("LF", "DEL"), ("CR", "BS")]


def test_writing_puts_out_both_fields_for_every_device(tmp_path: Path):
    path = tmp_path / "devices.json"
    save_devices(path, sample())
    item = json.loads(path.read_text("utf-8"))["devices"][0]
    assert item["enter"] == "CR" and item["backspace"] == "DEL"
    assert list(item)[-10:-8] == ["enter", "backspace"]  # REQ-23 で credential・login_prompts、REQ-31 で no_resize_notice、REQ-42 で shell・no_marker、REQ-47 で platform、REQ-67 で hop_vrf・hop_source が後ろに足された


def test_a_file_without_the_fields_is_read_with_the_defaults(tmp_path: Path):
    data = to_data(sample(enter="LF", backspace="BS"))
    for item in data["devices"]:
        del item["enter"], item["backspace"]  # 欄の無い古い devices.json
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    device = load_devices(path).devices[0]
    assert (device.enter, device.backspace) == ("CR", "DEL")


@pytest.mark.parametrize("key, value", [("enter", "XX"), ("enter", ""), ("backspace", "^H"), ("backspace", "")])
def test_a_wrong_value_is_an_error_with_the_place(tmp_path: Path, key, value):
    data = to_data(sample())
    data["devices"][0][key] = value
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data), "utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert f"devices[0].{key}" in str(caught.value) and str(path) in str(caught.value)
    assert value not in str(caught.value) or value == ""  # 欄の中身はエラーの文に入れない


@pytest.mark.parametrize("key, value", [("enter", 1), ("enter", None), ("backspace", True), ("backspace", ["DEL"])])
def test_a_non_text_value_is_an_error_with_the_place(tmp_path: Path, key, value):
    data = to_data(sample())
    data["devices"][0][key] = value
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data), "utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert f"devices[0].{key}" in str(caught.value) and "文字" in str(caught.value)


def test_a_misspelled_field_is_still_an_unknown_field_error(tmp_path: Path):
    data = to_data(sample())
    data["devices"][0]["enter_key"] = "CR"
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data), "utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert "devices[0].enter_key" in str(caught.value) and "知らない欄" in str(caught.value)


def test_a_lowercase_value_in_the_file_is_read_and_written_back_in_capitals(tmp_path: Path):
    data = to_data(sample())
    data["devices"][0]["enter"] = "crlf"
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data), "utf-8")
    loaded = load_devices(path)
    assert loaded.devices[0].enter == "CRLF"
    save_devices(path, loaded)
    assert json.loads(path.read_text("utf-8"))["devices"][0]["enter"] == "CRLF"


# ---- TSV の任意の列 ----

HEADER = "名前\tホスト\t方式\tフォルダ\tEnter改行\tBackspace"


def _tsv(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_the_columns_are_optional_and_read_in_japanese_and_english(tmp_path: Path):
    japanese = read_table(_tsv(tmp_path / "a.tsv", [HEADER, "c1\t192.0.2.1\ttelnet\t本社\tCRLF\tBS"]))
    assert japanese.columns == ("name", "host", "kind", "folder", "enter", "backspace")
    english = read_table(_tsv(tmp_path / "b.tsv", [
        "name\thost\tkind\tfolder\tENTER\tBackSpace", "c1\t192.0.2.1\ttelnet\t本社\tCRLF\tBS"]))
    assert english.columns == japanese.columns
    plain = read_table(_tsv(tmp_path / "c.tsv", ["名前\tホスト\t方式\tフォルダ", "c1\t192.0.2.1\ttelnet\t本社"]))
    assert plain.columns == ("name", "host", "kind", "folder")
    assert {table.COL_ENTER, table.COL_BACKSPACE} <= set(table.COLUMNS)
    assert set(table.REQUIRED_COLUMNS).isdisjoint({table.COL_ENTER, table.COL_BACKSPACE})
    assert table.LABELS[table.COL_ENTER] == "Enter送信コード" and table.LABELS[table.COL_BACKSPACE] == "Backspace"


def test_the_new_columns_are_read_and_empty_cells_use_the_defaults(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", [
        HEADER,
        "plain\t192.0.2.1\ttelnet\t本社\t\t",
        "full\t192.0.2.2\tssh\t本社\tcrlf\tbs",
        "lower\t192.0.2.3\ttelnet\t本社\tlf\tdel",
        "partial\tCOM3\tserial\t本社\tCRLF\t",
    ])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 0 and outcome.written, outcome.plan.errors
    loaded = load_devices(devices_path(locations))
    got = {d.name: (d.enter, d.backspace) for d in loaded.devices}
    assert got == {"plain": ("CR", "DEL"), "full": ("CRLF", "BS"), "lower": ("LF", "DEL"), "partial": ("CRLF", "DEL")}


def test_a_file_without_the_new_columns_gives_defaults(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", ["名前\tホスト\t方式\tフォルダ", "c1\t192.0.2.1\ttelnet\t本社"])
    assert run_import(source, locations).written
    device = load_devices(devices_path(locations)).find_device("c1")
    assert device is not None and (device.enter, device.backspace) == ("CR", "DEL")


def test_a_wrong_value_is_an_error_of_that_row_and_nothing_is_written(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", [
        HEADER, "ok\t192.0.2.1\ttelnet\t本社\tCR\tDEL", "bad1\t192.0.2.2\ttelnet\t本社\tNL\t", "bad2\t192.0.2.3\ttelnet\t本社\t\t^H"])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 2 and outcome.written is False
    errors = {(e.row, e.column) for e in outcome.plan.errors}
    assert errors == {(3, "Enter送信コード"), (4, "Backspace")}
    assert not devices_path(locations).exists()


def test_the_differing_fields_include_the_new_ones(tmp_path: Path, locations: Locations):
    first = _tsv(tmp_path / "a.tsv", [HEADER, "c1\t192.0.2.1\ttelnet\t本社\tCR\tDEL"])
    assert run_import(first, locations).written
    again = _tsv(tmp_path / "b.tsv", [HEADER, "c1\t192.0.2.1\ttelnet\t本社\tCRLF\tBS"])
    outcome = run_import(again, locations)
    assert outcome.written is False and outcome.exit_code == 0
    assert len(outcome.plan.existing) == 1
    assert set(outcome.plan.existing[0].differing) == {"Enter送信コード", "Backspace"}
    same = _tsv(tmp_path / "c.tsv", [HEADER, "c1\t192.0.2.1\ttelnet\t本社\t\t"])
    assert len(run_import(same, locations).plan.skipped) == 1  # 空は既定（CR・DEL）で、中身が同じなら飛ばす
