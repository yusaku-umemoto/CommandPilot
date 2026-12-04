"""REQ-67：機器一覧の欄「乗り込むときのオプション」（hop_vrf・hop_source）。値はすべて架空（192.0.2.0/24）。

欄の確かめ・devices.json（欄の無い古いファイルも読める。schema_version は "1" のまま）・設定の書き出し・
機器の窓と CLI の編集の口・取り込み（TSV・Excel の省ける列）。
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
from tests.cli_edit_support import new_home, run
from tests.test_devices_req42 import _sub_parsers

HEADER_JA = "名前\tホスト\t方式\tフォルダ\t乗り込むときのVRF\t乗り込むときの送り元"
HEADER_EN = "name\thost\tkind\tfolder\thop_vrf\thop_source"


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


def test_both_fields_are_optional_and_default_to_none():
    device = make()
    assert device.hop_vrf is None and device.hop_source is None


@pytest.mark.parametrize("value, expected", [(None, None), ("", None), ("   ", None), ("MGMT", "MGMT"), (" MGMT ", "MGMT")])
def test_the_vrf_check_trims_and_treats_empty_as_none(value, expected):
    assert model.check_hop_vrf(value) == expected


@pytest.mark.parametrize("value, expected", [(None, None), ("", None), ("Loopback0", "Loopback0"), ("192.0.2.5", "192.0.2.5")])
def test_the_source_check_accepts_an_interface_or_an_address(value, expected):
    assert model.check_hop_source(value) == expected


@pytest.mark.parametrize("check", [model.check_hop_vrf, model.check_hop_source])
@pytest.mark.parametrize("value", ["a b", "a\tb", "a\x00b", "a\nb", 5, ["x"]])
def test_whitespace_control_characters_and_other_types_are_errors(check, value):
    with pytest.raises(FieldError):
        check(value)


def test_the_form_of_the_value_is_not_checked_here_because_a_wrong_form_is_skipped_when_hopping():
    # 乗り込むときに、その項目だけ付けずに記録する（乗り込みを止めない）。ここでは空白・制御文字だけを断る
    assert model.check_hop_vrf("a;b") == "a;b"
    assert model.check_hop_source("eth0") == "eth0"


@pytest.mark.parametrize("kind, host", [("ssh", "192.0.2.5"), ("telnet", "192.0.2.5"), ("serial", "COM4")])
def test_every_kind_can_have_the_fields(kind, host):
    raw = {"name": "new1", "host": host, "kind": kind, "port": model.DEFAULT_PORTS[kind], "hop_vrf": "MGMT", "hop_source": "Loopback0"}
    added = editing.add_device(sample(), raw).devices.find_device("new1")
    assert added is not None and (added.hop_vrf, added.hop_source) == ("MGMT", "Loopback0")


# ---- devices.json ----


def test_round_trip_keeps_the_fields_writes_them_for_every_device_and_the_version_stays_one(tmp_path: Path):
    path = tmp_path / "devices.json"
    devices = DeviceList(roots=[Folder("本社")], devices=[make("a", hop_vrf="MGMT", hop_source="192.0.2.5"), make("b")])
    save_devices(path, devices)
    data = json.loads(path.read_text("utf-8"))
    assert data["schema_version"] == "1"
    first, second = data["devices"]
    assert (first["hop_vrf"], first["hop_source"]) == ("MGMT", "192.0.2.5")
    assert second["hop_vrf"] is None and second["hop_source"] is None  # 書くときは必ず書く（null）
    loaded = load_devices(path)
    assert [(d.hop_vrf, d.hop_source) for d in loaded.devices] == [("MGMT", "192.0.2.5"), (None, None)]
    assert to_data(loaded) == data


def test_a_file_without_the_keys_is_read_as_none(tmp_path: Path):
    path = tmp_path / "devices.json"
    save_devices(path, sample())
    data = json.loads(path.read_text("utf-8"))
    for item in data["devices"]:
        del item["hop_vrf"], item["hop_source"]
    path.write_text(json.dumps(data), "utf-8")
    device = load_devices(path).devices[0]
    assert device.hop_vrf is None and device.hop_source is None


@pytest.mark.parametrize("key, value", [("hop_vrf", 3), ("hop_vrf", ["x"]), ("hop_source", True), ("hop_source", "a b")])
def test_a_wrong_value_in_the_file_is_an_error_with_the_place(tmp_path: Path, key, value):
    path = tmp_path / "devices.json"
    save_devices(path, sample())
    data = json.loads(path.read_text("utf-8"))
    data["devices"][0][key] = value
    path.write_text(json.dumps(data), "utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert f"devices[0].{key}" in str(caught.value) or key in str(caught.value)


def test_the_settings_export_carries_the_fields_and_reads_them_back():
    from commandpilot.settings.transfer.bundle import Bundle, build_content, parse_content

    original = DeviceList(roots=[Folder("本社")], devices=[make("a", hop_vrf="MGMT", hop_source="Loopback0"), make("b")])
    content = build_content(Bundle(("devices",), original))
    assert content["devices"]["devices"][0]["hop_vrf"] == "MGMT"
    assert [(d.hop_vrf, d.hop_source) for d in parse_content(content).devices.devices] == [("MGMT", "Loopback0"), (None, None)]
    for item in content["devices"]["devices"]:  # 欄を知らない古い書き出し
        del item["hop_vrf"], item["hop_source"]
    assert [(d.hop_vrf, d.hop_source) for d in parse_content(content).devices.devices] == [(None, None), (None, None)]


# ---- 表（TSV・Excel）----


def test_the_columns_are_optional_and_read_in_japanese_and_english(tmp_path: Path):
    japanese = read_table(_tsv(tmp_path / "a.tsv", [HEADER_JA, "c1\t192.0.2.1\ttelnet\t本社\tMGMT\tLoopback0"]))
    assert table.COL_HOP_VRF in japanese.columns and table.COL_HOP_SOURCE in japanese.columns
    english = read_table(_tsv(tmp_path / "b.tsv", [HEADER_EN, "c1\t192.0.2.1\ttelnet\t本社\tMGMT\tLoopback0"]))
    assert table.COL_HOP_VRF in english.columns and table.COL_HOP_SOURCE in english.columns
    plain = read_table(_tsv(tmp_path / "c.tsv", ["名前\tホスト\t方式\tフォルダ", "c1\t192.0.2.1\ttelnet\t本社"]))
    assert table.COL_HOP_VRF not in plain.columns
    assert (table.COL_HOP_VRF, table.COL_HOP_SOURCE) == ("hop_vrf", "hop_source")
    assert {table.COL_HOP_VRF, table.COL_HOP_SOURCE} <= set(table.COLUMNS) and not {table.COL_HOP_VRF, table.COL_HOP_SOURCE} & set(table.REQUIRED_COLUMNS)
    assert not any(" " in label for label in table.LABELS.values())  # 見出しは空白なし（REQ-64）


@pytest.mark.parametrize("header", [HEADER_JA, HEADER_EN])
def test_import_reads_the_columns_with_either_header(tmp_path: Path, locations: Locations, header: str):
    source = _tsv(tmp_path / "a.tsv", [
        header,
        "empty\t192.0.2.1\ttelnet\t本社\t\t",
        "vrf1\t192.0.2.2\tssh\t本社\tMGMT\t",
        "both1\t192.0.2.3\ttelnet\t本社\tMGMT\tLoopback0",
        "serial1\tCOM3\tserial\t本社\tMGMT\t",
    ])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 0 and outcome.written, outcome.plan.errors
    got = {d.name: (d.hop_vrf, d.hop_source) for d in load_devices(devices_path(locations)).devices}
    assert got == {"empty": (None, None), "vrf1": ("MGMT", None), "both1": ("MGMT", "Loopback0"), "serial1": ("MGMT", None)}


def test_import_without_the_columns_gives_none_and_an_xlsx_works_too(tmp_path: Path, locations: Locations):
    from openpyxl import Workbook

    source = _tsv(tmp_path / "a.tsv", ["名前\tホスト\t方式\tフォルダ", "c1\t192.0.2.1\ttelnet\t本社"])
    assert run_import(source, locations).written
    device = load_devices(devices_path(locations)).find_device("c1")
    assert (device.hop_vrf, device.hop_source) == (None, None)

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["name", "host", "kind", "folder", "hop_vrf", "hop_source"])
    sheet.append(["x1", "192.0.2.9", "ssh", "本社", "MGMT", "192.0.2.5"])
    workbook.save(tmp_path / "b.xlsx")
    assert run_import(tmp_path / "b.xlsx", locations).written
    device = load_devices(devices_path(locations)).find_device("x1")
    assert (device.hop_vrf, device.hop_source) == ("MGMT", "192.0.2.5")


def test_a_value_with_a_space_is_an_error_of_that_row_and_nothing_is_written(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", [HEADER_JA, "ok\t192.0.2.1\ttelnet\t本社\tMGMT\t", "bad\t192.0.2.2\ttelnet\t本社\ta b\t"])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 2 and outcome.written is False
    assert {(e.row, e.column) for e in outcome.plan.errors} == {(3, "乗り込むときのVRF")}
    assert not devices_path(locations).exists()


def test_the_differing_fields_include_the_new_columns(tmp_path: Path, locations: Locations):
    assert run_import(_tsv(tmp_path / "a.tsv", [HEADER_JA, "c1\t192.0.2.1\ttelnet\t本社\t\t"]), locations).written
    again = run_import(_tsv(tmp_path / "b.tsv", [HEADER_JA, "c1\t192.0.2.1\ttelnet\t本社\tMGMT\tLoopback0"]), locations)
    assert again.written is False
    assert again.plan.existing[0].differing == ("乗り込むときのVRF", "乗り込むときの送り元")
    same = run_import(_tsv(tmp_path / "c.tsv", [HEADER_JA, "c1\t192.0.2.1\ttelnet\t本社\t\t"]), locations)
    assert len(same.plan.skipped) == 1  # 空は無し。中身が同じなら飛ばす


# ---- 画面と CLI の編集の口 ----


def test_the_screen_values_are_text_and_empty_means_none():
    assert {"hop_vrf", "hop_source"} <= set(editing.FIELD_NAMES)
    assert editing.new_device_raw(sample())["hop_vrf"] == "" and editing.new_device_raw(sample())["hop_source"] == ""
    raw = editing.device_to_raw(make(hop_vrf="MGMT", hop_source="Loopback0"))
    assert (raw["hop_vrf"], raw["hop_source"]) == ("MGMT", "Loopback0")
    raw = editing.device_to_raw(make())
    assert (raw["hop_vrf"], raw["hop_source"]) == ("", "")


def test_editing_changes_only_when_given_and_keeps_the_value_otherwise():
    devices = sample(hop_vrf="MGMT", hop_source="Loopback0")
    kept = editing.update_device(devices, "core1", {"hostname": "core"})
    assert (kept.devices.devices[0].hop_vrf, kept.devices.devices[0].hop_source) == ("MGMT", "Loopback0")
    changed = editing.update_device(devices, "core1", {"hop_vrf": "OTHER"})
    assert changed.devices.devices[0].hop_vrf == "OTHER" and changed.devices.devices[0].hop_source == "Loopback0"
    assert changed.change.edited == (("core1", "core1"),)
    cleared = editing.update_device(devices, "core1", {"hop_vrf": "", "hop_source": ""})
    assert (cleared.devices.devices[0].hop_vrf, cleared.devices.devices[0].hop_source) == (None, None)
    unchanged = editing.update_device(devices, "core1", {"hop_vrf": "MGMT"})
    assert unchanged.change.edited == ()


@pytest.mark.parametrize("key", ["hop_vrf", "hop_source"])
@pytest.mark.parametrize("bad", ["a b", 1])
def test_a_wrong_screen_value_is_an_error_of_that_field(key, bad):
    with pytest.raises(EditError) as caught:
        editing.update_device(sample(), "core1", {key: bad})
    assert caught.value.code == "invalid_input" and set(caught.value.errors) == {key}


def test_editing_the_fields_is_not_a_protected_change():
    result = editing.update_device(sample(), "core1", {"hop_vrf": "MGMT", "hop_source": "192.0.2.5"})
    assert result.change.prompts == ()


def test_the_cli_help_names_the_fields():
    from commandpilot.cli.main import _build_parser

    parser = _build_parser()
    help_text = parser.format_help() + "".join(sub.format_help() for sub in _sub_parsers(parser))
    assert "hop_vrf・hop_source" in help_text


def test_the_cli_edit_sets_and_clears_the_fields_and_list_shows_them(tmp_path: Path):
    home = new_home(tmp_path / "cli")
    code, _, err = run(["devices", "edit", "hq1", "--set", "hop_vrf=MGMT", "--set", "hop_source=Loopback0"], home, tty=False)
    assert code == 0, err
    device = load_devices(home.world.devices_file).find_device("hq1")
    assert (device.hop_vrf, device.hop_source) == ("MGMT", "Loopback0")
    code, out, _ = run(["devices", "list", "--json"], home, tty=False)
    item = next(d for d in json.loads(out)["devices"] if d["name"] == "hq1")
    assert (item["hop_vrf"], item["hop_source"]) == ("MGMT", "Loopback0")
    code, out, _ = run(["devices", "list"], home, tty=False)
    assert "VRF MGMT" in out and "送り元 Loopback0" in out
    code, _, err = run(["devices", "edit", "hq1", "--set", "hop_vrf="], home, tty=False)
    assert code == 0, err
    assert load_devices(home.world.devices_file).find_device("hq1").hop_vrf is None
    code, _, err = run(["devices", "edit", "hq1", "--set", "hop_vrf=a b"], home, tty=False)
    assert code != 0
    assert load_devices(home.world.devices_file).find_device("hq1").hop_source == "Loopback0"  # 誤りのときは変わらない


def test_the_list_has_no_hop_column_when_no_device_uses_it(tmp_path: Path):
    home = new_home(tmp_path / "cli")
    code, out, _ = run(["devices", "list"], home, tty=False)
    assert code == 0 and "乗り込みオプション" not in out


# ---- 画面（機器の窓）の欄 ----


def test_the_device_window_has_the_inputs_and_the_script_lists_the_fields():
    root = Path(__file__).resolve().parents[1] / "src" / "commandpilot" / "gui" / "static"
    script = (root / "terminal.js").read_text("utf-8")
    html = (root / "index.html").read_text("utf-8")
    assert "'hop_vrf', 'hop_source'" in script
    for field in ("hop-vrf", "hop-source"):
        assert f'id="dev-{field}"' in html and f'id="dev-error-{field}"' in html
