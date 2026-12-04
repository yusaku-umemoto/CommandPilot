"""機器一覧のシリアルの欄：データビット・パリティ・ストップビット・フロー制御・DTR・RTS（REQ-18）。値はすべて架空。

欄の確かめ・devices.json（欄の無い版 1 のファイルも読める。schema_version は "1" のまま）・TSV と Excel の任意の列・
取り込みでの違いの比べ・端末の部品との値の一致。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.settings.devices import model, table
from commandpilot.settings.devices.importer import run_import
from commandpilot.settings.devices.model import Device, DeviceList, FieldError, Folder
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices, save_devices, to_data
from commandpilot.settings.devices.table import TableError, read_table
from commandpilot.settings.paths import Locations

DEFAULTS = (8, "none", 1, "none", True, True)


def serial_of(device: Device) -> tuple:
    return (device.data_bits, device.parity, device.stop_bits, device.flow_control, device.dtr, device.rts)


def make(name: str = "console1", kind: str = "serial", **kwargs) -> Device:
    values = dict(host="COM3" if kind == "serial" else "192.0.2.10", kind=kind,
                  port={"serial": 9600, "ssh": 22, "telnet": 23}[kind], username=None, encoding="utf-8",
                  hostname=None, folder=("本社",))
    values.update(kwargs)
    return Device(name=name, **values)


@pytest.fixture
def locations(tmp_path: Path) -> Locations:
    settings = tmp_path / "settings"
    return Locations(settings, settings / "config.toml", tmp_path / "data")


# ---- 型の既定値・端末の部品との一致 ----


def test_the_new_fields_are_optional_with_the_tera_term_defaults():
    assert serial_of(make()) == DEFAULTS
    assert Device("a", "COM1", "serial", 9600, None, "utf-8", None, ("x",)).parity == "none"


def test_the_values_are_the_same_in_settings_and_terminal():
    """設定の部品は端末の部品を import できないので、同じ値を持つ。同じであることをここで確かめる。"""
    from commandpilot.terminal.link.serial_link import DATA_BITS, FLOW_CONTROLS, PARITIES, STOP_BITS, SerialSettings

    assert model.DATA_BITS == DATA_BITS == (7, 8)
    assert model.PARITIES == tuple(PARITIES) == ("none", "even", "odd", "mark", "space")
    assert model.STOP_BITS == STOP_BITS == (1, 2)
    assert model.FLOW_CONTROLS == FLOW_CONTROLS == ("none", "rtscts", "xonxoff")
    defaults = SerialSettings()
    assert (defaults.data_bits, defaults.parity, defaults.stop_bits, defaults.flow_control, defaults.dtr,
            defaults.rts) == DEFAULTS
    assert (model.DEFAULT_DATA_BITS, model.DEFAULT_PARITY, model.DEFAULT_STOP_BITS, model.DEFAULT_FLOW_CONTROL) == (
        8, "none", 1, "none")
    assert make().dtr is True and make().rts is True


def test_every_value_settings_accept_the_terminal_accepts():
    from commandpilot.terminal.session import SerialTarget

    for data_bits in model.DATA_BITS:
        for parity in model.PARITIES:
            for stop_bits in model.STOP_BITS:
                for flow in model.FLOW_CONTROLS:
                    device = make(data_bits=data_bits, parity=parity, stop_bits=stop_bits, flow_control=flow)
                    model.check_serial_fields(device)
                    SerialTarget(device.host, device.port, device.data_bits, device.parity, device.stop_bits,
                                 device.flow_control, device.dtr, device.rts)


# ---- 欄の確かめ ----


def test_data_bits_checks():
    assert model.check_data_bits("serial", 7) == 7 and model.check_data_bits("serial", 8) == 8
    for bad in (5, 6, 9, 0, -1):
        with pytest.raises(FieldError):
            model.check_data_bits("serial", bad)
    for bad in ("8", 8.0, True, None):
        with pytest.raises(FieldError):
            model.check_data_bits("serial", bad)  # type: ignore[arg-type]


def test_parity_checks():
    for word in model.PARITIES:
        assert model.check_parity("serial", word) == word
    for bad in ("even-ish", "EVEN", "偶数", "", None, 1):
        with pytest.raises(FieldError):
            model.check_parity("serial", bad)  # type: ignore[arg-type]


def test_stop_bits_checks():
    assert model.check_stop_bits("serial", 1) == 1 and model.check_stop_bits("serial", 2) == 2
    for bad in (0, 3, 1.5, "1", True):
        with pytest.raises(FieldError):
            model.check_stop_bits("serial", bad)  # type: ignore[arg-type]


def test_flow_control_checks():
    for word in model.FLOW_CONTROLS:
        assert model.check_flow_control("serial", word) == word
    for bad in ("dsrdtr", "RTSCTS", "rts/cts", "", None):
        with pytest.raises(FieldError):
            model.check_flow_control("serial", bad)  # type: ignore[arg-type]


def test_dtr_and_rts_checks():
    assert model.check_line_state("serial", "DTR", False) is False
    assert model.check_line_state("serial", "RTS", True) is True
    for bad in (1, 0, "true", None):
        with pytest.raises(FieldError):
            model.check_line_state("serial", "DTR", bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("kind", ["ssh", "telnet"])
def test_non_default_values_are_only_for_serial_devices(kind: str):
    assert model.check_data_bits(kind, 8) == 8  # 既定の値はどの方式でも書ける
    assert model.check_parity(kind, "none") == "none"
    assert model.check_stop_bits(kind, 1) == 1
    assert model.check_flow_control(kind, "none") == "none"
    assert model.check_line_state(kind, "DTR", True) is True
    for call, value in ((model.check_data_bits, 7), (model.check_parity, "even"), (model.check_stop_bits, 2),
                        (model.check_flow_control, "xonxoff")):
        with pytest.raises(FieldError) as caught:
            call(kind, value)
        assert "シリアルの機器だけ" in str(caught.value)
    for label in ("DTR", "RTS"):
        with pytest.raises(FieldError):
            model.check_line_state(kind, label, False)


def test_rts_off_with_rtscts_is_an_error():
    model.check_rts_with_flow("rtscts", True)
    model.check_rts_with_flow("none", False)
    model.check_rts_with_flow("xonxoff", False)
    with pytest.raises(FieldError):
        model.check_rts_with_flow("rtscts", False)
    with pytest.raises(FieldError):
        model.check_serial_fields(make(flow_control="rtscts", rts=False))
    model.check_serial_fields(make(flow_control="rtscts", dtr=False))  # DTR はオフにできる


def test_the_device_list_check_includes_the_serial_fields():
    bad = DeviceList(roots=[Folder("本社")], devices=[make("ssh1", "ssh", parity="even")])
    with pytest.raises(FieldError):
        model.check_device_list(bad)


# ---- 表の文字を読む ----


@pytest.mark.parametrize(("text", "expected"), [
    ("", "none"), ("  ", "none"),
    ("なし", "none"), ("偶数", "even"), ("奇数", "odd"), ("マーク", "mark"), ("スペース", "space"),
    ("none", "none"), ("even", "even"), ("odd", "odd"), ("mark", "mark"), ("space", "space"),
    ("EVEN", "even"), (" Odd ", "odd"), ("MARK", "mark"),
])
def test_parse_parity_text(text: str, expected: str):
    assert model.parse_parity_text(text) == expected


@pytest.mark.parametrize("text", ["偶", "even odd", "n", "0", "ＥＶＥＮ"])
def test_parse_parity_text_rejects(text: str):
    with pytest.raises(FieldError):
        model.parse_parity_text(text)


@pytest.mark.parametrize(("text", "expected"), [
    ("", "none"), ("なし", "none"), ("none", "none"),
    ("RTS/CTS", "rtscts"), ("rts/cts", "rtscts"), ("rtscts", "rtscts"), ("RTSCTS", "rtscts"),
    ("XON/XOFF", "xonxoff"), ("xon/xoff", "xonxoff"), ("xonxoff", "xonxoff"), (" XonXoff ", "xonxoff"),
])
def test_parse_flow_control_text(text: str, expected: str):
    assert model.parse_flow_control_text(text) == expected


@pytest.mark.parametrize("text", ["DSR/DTR", "dsrdtr", "ハードウェア", "rts"])
def test_parse_flow_control_text_rejects(text: str):
    with pytest.raises(FieldError):
        model.parse_flow_control_text(text)


@pytest.mark.parametrize(("text", "expected"), [("", 8), ("7", 7), (" 8 ", 8), ("5", 5)])
def test_parse_data_bits_text_reads_the_number_and_the_check_judges_it(text: str, expected: int):
    assert model.parse_data_bits_text(text) == expected  # 7・8 の確かめは check_data_bits


@pytest.mark.parametrize("text", ["7.5", "abc", "-1", "７", "7ビット"])
def test_parse_data_bits_text_rejects(text: str):
    with pytest.raises(FieldError):
        model.parse_data_bits_text(text)


@pytest.mark.parametrize(("text", "expected"), [("", 1), ("1", 1), ("2", 2), (" 2 ", 2)])
def test_parse_stop_bits_text(text: str, expected: int):
    assert model.parse_stop_bits_text(text) == expected


@pytest.mark.parametrize("text", ["1.5", "x", "-2"])
def test_parse_stop_bits_text_rejects(text: str):
    with pytest.raises(FieldError):
        model.parse_stop_bits_text(text)


@pytest.mark.parametrize(("text", "expected"), [
    ("", True), ("  ", True),
    ("オン", True), ("on", True), ("ON", True), ("On", True), ("はい", True), ("true", True), ("TRUE", True), ("yes", True), ("1", True),
    ("オフ", False), ("off", False), ("OFF", False), ("いいえ", False), ("false", False), ("FALSE", False), ("no", False),
    ("0", False),
])
def test_parse_on_off_text(text: str, expected: bool):
    assert model.parse_on_off_text(text, "DTR") is expected


@pytest.mark.parametrize("text", ["2", "y", "maybe", "オンオフ"])
def test_parse_on_off_text_rejects(text: str):
    with pytest.raises(FieldError):
        model.parse_on_off_text(text, "RTS")


# ---- devices.json ----


def sample() -> DeviceList:
    return DeviceList(
        roots=[Folder("本社")],
        devices=[
            make("core1", "ssh"),
            make("console1", port=115200, data_bits=7, parity="even", stop_bits=2, flow_control="xonxoff",
                 dtr=False, rts=False),
            make("console2", host="COM4", flow_control="rtscts", dtr=False),
            make("old-sw", "telnet"),
        ],
    )


def test_round_trip_with_the_serial_fields(tmp_path: Path):
    path = tmp_path / "devices.json"
    original = sample()
    save_devices(path, original)
    loaded = load_devices(path)
    assert loaded == original
    console = loaded.find_device("console1")
    assert console is not None and serial_of(console) == (7, "even", 2, "xonxoff", False, False)
    assert console.port == 115200  # 速度は「ポート」の欄のまま
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema_version"] == "1"  # 版は上げない
    item = data["devices"][1]
    assert (item["data_bits"], item["parity"], item["stop_bits"], item["flow_control"], item["dtr"], item["rts"]) == (
        7, "even", 2, "xonxoff", False, False)


def test_writing_puts_out_all_the_serial_fields_for_every_device(tmp_path: Path):
    path = tmp_path / "devices.json"
    save_devices(path, sample())
    data = json.loads(path.read_text(encoding="utf-8"))
    keys = {"data_bits", "parity", "stop_bits", "flow_control", "dtr", "rts"}
    assert all(keys <= set(item) for item in data["devices"])
    assert [item["data_bits"] for item in data["devices"]] == [8, 7, 8, 8]
    assert data["devices"][0]["parity"] == "none" and data["devices"][0]["dtr"] is True
    assert list(data["devices"][0])[-16:-10] == ["data_bits", "parity", "stop_bits", "flow_control", "dtr", "rts"]


def _old_file(tmp_path: Path) -> Path:
    """REQ-17 までの形（シリアルの6欄が無い）。"""
    data = to_data(sample())
    for item in data["devices"]:
        for key in ("data_bits", "parity", "stop_bits", "flow_control", "dtr", "rts"):
            del item[key]
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_a_version_1_file_without_the_serial_fields_reads_with_defaults(tmp_path: Path):
    loaded = load_devices(_old_file(tmp_path))
    assert [d.name for d in loaded.devices] == ["core1", "console1", "console2", "old-sw"]
    assert all(serial_of(d) == DEFAULTS for d in loaded.devices)
    assert json.loads(_old_file(tmp_path).read_text(encoding="utf-8"))["schema_version"] == "1"


def test_some_serial_fields_may_be_omitted(tmp_path: Path):
    data = to_data(sample())
    for key in ("dtr", "rts", "stop_bits", "flow_control"):
        del data["devices"][1][key]
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    console = load_devices(path).find_device("console1")
    assert console is not None and serial_of(console) == (7, "even", 1, "none", True, True)


@pytest.mark.parametrize(("key", "value"), [
    ("data_bits", "8"), ("data_bits", True), ("data_bits", 8.0), ("data_bits", 6), ("data_bits", 9),
    ("parity", 0), ("parity", "EVEN"), ("parity", "odd-ish"), ("parity", None),
    ("stop_bits", "1"), ("stop_bits", True), ("stop_bits", 3), ("stop_bits", 0),
    ("flow_control", 1), ("flow_control", "dsrdtr"), ("flow_control", "RTS/CTS"),
    ("dtr", "true"), ("dtr", 1), ("dtr", None), ("rts", "off"), ("rts", 0),
])
def test_wrong_serial_values_are_errors_with_the_location(tmp_path: Path, key: str, value):
    data = to_data(sample())
    data["devices"][1][key] = value
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert f"devices[1].{key}" in str(caught.value)


def test_rts_off_with_rtscts_in_the_file_is_an_error_with_the_location(tmp_path: Path):
    data = to_data(sample())
    data["devices"][2]["rts"] = False  # console2 は rtscts
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert "devices[2].rts" in str(caught.value) and "RTS/CTS" in str(caught.value)


@pytest.mark.parametrize(("key", "value"), [
    ("data_bits", 7), ("parity", "even"), ("stop_bits", 2), ("flow_control", "rtscts"), ("dtr", False), ("rts", False),
])
@pytest.mark.parametrize("index", [0, 3])  # ssh・telnet
def test_non_default_serial_fields_on_other_devices_are_errors(tmp_path: Path, key: str, value, index: int):
    data = to_data(sample())
    data["devices"][index][key] = value
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert f"devices[{index}].{key}" in str(caught.value) and "シリアルの機器だけ" in str(caught.value)


def test_default_serial_fields_on_other_devices_are_fine(tmp_path: Path):
    path = tmp_path / "devices.json"
    save_devices(path, sample())  # ssh・telnet の機器にも既定の6欄が書かれる
    assert load_devices(path).find_device("core1") is not None


def test_an_unknown_field_is_still_an_error(tmp_path: Path):
    data = to_data(sample())
    data["devices"][1]["databits"] = 8  # 名前の書き間違い
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert "devices[1].databits" in str(caught.value) and "知らない欄" in str(caught.value)


def test_saving_an_invalid_device_is_refused(tmp_path: Path):
    path = tmp_path / "devices.json"
    bad = DeviceList(roots=[Folder("本社")], devices=[make(flow_control="rtscts", rts=False)])
    with pytest.raises(DevicesFileError):
        save_devices(path, bad)
    assert not path.exists()


# ---- TSV・Excel の任意の列 ----

HEADER = "名前\tホスト\t方式\tポート\tフォルダ\tデータビット\tパリティ\tストップビット\tフロー制御\tDTR\tRTS"


def _tsv(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_the_columns_are_optional_and_read_in_japanese_and_english(tmp_path: Path):
    japanese = read_table(_tsv(tmp_path / "a.tsv", [HEADER, "c1\tCOM3\tserial\t9600\t本社\t\t\t\t\t\t"]))
    assert japanese.columns == ("name", "host", "kind", "port", "folder", "data_bits", "parity", "stop_bits",
                                "flow_control", "dtr", "rts")
    english = read_table(_tsv(tmp_path / "b.tsv", [
        "name\thost\tkind\tport\tfolder\tData_Bits\tPARITY\tstop_bits\tFlow_Control\tdtr\tRTS",
        "c1\tCOM3\tserial\t9600\t本社\t\t\t\t\t\t"]))
    assert english.columns == japanese.columns
    plain = read_table(_tsv(tmp_path / "c.tsv", ["名前\tホスト\t方式\tフォルダ", "c1\tCOM3\tserial\t本社"]))
    assert plain.columns == ("name", "host", "kind", "folder")
    assert {table.COL_DATA_BITS, table.COL_PARITY, table.COL_STOP_BITS, table.COL_FLOW_CONTROL, table.COL_DTR,
            table.COL_RTS} <= set(table.COLUMNS)
    assert set(table.REQUIRED_COLUMNS).isdisjoint({table.COL_DATA_BITS, table.COL_PARITY, table.COL_RTS})


def test_the_new_columns_are_read(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", [
        HEADER,
        "plain\tCOM3\tserial\t\t本社\t\t\t\t\t\t",
        "full\tCOM4\tserial\t115200\t本社\t7\t偶数\t2\tXON/XOFF\tオフ\toff",
        "english\tCOM5\tserial\t19200\t本社\t8\tODD\t1\trtscts\tFALSE\t",
        "marks\tCOM6\tserial\t\t本社\t\tマーク\t\tRTS/CTS\t\t",
        "spaces\tCOM7\tserial\t\t本社\t\tspace\t\tなし\t\t",
        "ssh1\t192.0.2.10\tssh\t\t本社\t8\tなし\t1\tなし\tオン\ton",
    ])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 0 and outcome.written, outcome.plan.errors
    loaded = load_devices(devices_path(locations))
    got = {name: serial_of(loaded.find_device(name)) for name in ("plain", "full", "english", "marks", "spaces", "ssh1")}  # type: ignore[arg-type]
    assert got == {
        "plain": DEFAULTS,  # 空は既定の値（DTR・RTS は空ならオン）
        "full": (7, "even", 2, "xonxoff", False, False),
        "english": (8, "odd", 1, "rtscts", False, True),
        "marks": (8, "mark", 1, "rtscts", True, True),
        "spaces": (8, "space", 1, "none", True, True),
        "ssh1": DEFAULTS,
    }
    assert loaded.find_device("full").port == 115200  # type: ignore[union-attr]


def test_a_file_without_the_new_columns_gives_defaults(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", ["名前\tホスト\t方式\tフォルダ", "c1\tCOM3\tserial\t本社"])
    assert run_import(source, locations).written
    assert serial_of(load_devices(devices_path(locations)).find_device("c1")) == DEFAULTS  # type: ignore[arg-type]


def test_wrong_values_are_errors_with_the_row_and_the_column_and_nothing_is_written(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", [
        HEADER,
        "a\tCOM3\tserial\t\t本社\t9\t\t\t\t\t",  # 2 行目：データビット
        "b\tCOM3\tserial\t\t本社\t\t斜め\t\t\t\t",  # 3 行目：パリティ
        "c\tCOM3\tserial\t\t本社\t\t\t3\t\t\t",  # 4 行目：ストップビット
        "d\tCOM3\tserial\t\t本社\t\t\t\tDSR/DTR\t\t",  # 5 行目：フロー制御
        "e\tCOM3\tserial\t\t本社\t\t\t\t\tたぶん\t",  # 6 行目：DTR
        "f\tCOM3\tserial\t\t本社\t\t\t\t\t\t2",  # 7 行目：RTS
        "g\tCOM3\tserial\t\t本社\tabc\t\t\t\t\t",  # 8 行目：データビット（数でない）
    ])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 2 and not outcome.written
    found = {(i.row, i.column) for i in outcome.plan.errors}
    assert found == {(2, "データビット"), (3, "パリティ"), (4, "ストップビット"), (5, "フロー制御"), (6, "DTR"),
                     (7, "RTS"), (8, "データビット")}
    assert not devices_path(locations).exists()


def test_rts_off_with_rtscts_is_an_error_in_the_table(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", [HEADER, "a\tCOM3\tserial\t\t本社\t\t\t\tRTS/CTS\t\tオフ"])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 2 and not outcome.written
    assert [(i.row, i.column) for i in outcome.plan.errors] == [(2, "RTS")]
    assert "RTS/CTS" in outcome.plan.errors[0].message
    assert not devices_path(locations).exists()


@pytest.mark.parametrize("kind", ["ssh", "telnet"])
@pytest.mark.parametrize(("cell_index", "value", "column"), [
    (5, "7", "データビット"), (6, "偶数", "パリティ"), (7, "2", "ストップビット"), (8, "xonxoff", "フロー制御"),
    (9, "オフ", "DTR"), (10, "off", "RTS"),
])
def test_non_default_values_on_non_serial_rows_are_errors(tmp_path: Path, locations: Locations, kind: str,
                                                          cell_index: int, value: str, column: str):
    cells = ["a", "192.0.2.10", kind, "", "本社", "", "", "", "", "", ""]
    cells[cell_index] = value
    outcome = run_import(_tsv(tmp_path / "a.tsv", [HEADER, "\t".join(cells)]), locations)
    assert outcome.exit_code == 2 and not outcome.written
    assert [(i.row, i.column) for i in outcome.plan.errors] == [(2, column)]
    assert "シリアルの機器だけ" in outcome.plan.errors[0].message


def test_errors_in_the_serial_columns_are_collected_with_other_errors_of_the_row(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", [HEADER, "a\tCOM3\tbad-kind\tx\t本社\t9\t斜め\t\t\t\t"])
    outcome = run_import(source, locations)
    columns = {i.column for i in outcome.plan.errors}
    assert {"接続方式", "データビット", "パリティ"} <= columns  # 接続方式が誤りでも、シリアルの欄の誤りは出す


def test_import_same_name_with_a_different_serial_field_is_reported_not_changed(tmp_path: Path, locations: Locations):
    first = _tsv(tmp_path / "a.tsv", [HEADER, "c1\tCOM3\tserial\t9600\t本社\t8\tなし\t1\tなし\tオン\tオン"])
    assert run_import(first, locations).written
    same = run_import(first, locations)
    assert [s.name for s in same.plan.skipped] == ["c1"] and not same.plan.existing  # 同じなら飛ばす
    second = _tsv(tmp_path / "b.tsv", [HEADER, "c1\tCOM3\tserial\t9600\t本社\t7\t偶数\t2\tXON/XOFF\tオフ\tオフ"])
    outcome = run_import(second, locations)
    assert outcome.exit_code == 0 and not outcome.written
    assert len(outcome.plan.existing) == 1
    assert set(outcome.plan.existing[0].differing) == {
        "データビット", "パリティ", "ストップビット", "フロー制御", "DTR", "RTS"}
    assert serial_of(load_devices(devices_path(locations)).find_device("c1")) == DEFAULTS  # type: ignore[arg-type]


def test_import_reads_excel_cells(tmp_path: Path, locations: Locations):
    """Excel の数の 7・TRUE・FALSE・空のセルが読める。"""
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.append(["名前", "ホスト", "方式", "ポート", "フォルダ", "データビット", "パリティ", "ストップビット", "フロー制御", "DTR", "RTS"])
    sheet.append(["c1", "COM3", "serial", 115200, "本社", 7, "偶数", 2, "XON/XOFF", False, False])
    sheet.append(["c2", "COM4", "serial", None, "本社", None, None, None, None, True, None])
    sheet.append(["c3", "COM5", "serial", None, "本社", 8.0, "odd", 1.0, "rtscts", None, True])
    path = tmp_path / "a.xlsx"
    book.save(path)
    outcome = run_import(path, locations)
    assert outcome.exit_code == 0, outcome.plan.errors
    loaded = load_devices(devices_path(locations))
    assert serial_of(loaded.find_device("c1")) == (7, "even", 2, "xonxoff", False, False)  # type: ignore[arg-type]
    assert serial_of(loaded.find_device("c2")) == DEFAULTS  # type: ignore[arg-type]
    assert serial_of(loaded.find_device("c3")) == (8, "odd", 1, "rtscts", True, True)  # type: ignore[arg-type]


def test_an_unknown_header_lists_the_new_labels(tmp_path: Path):
    with pytest.raises(TableError) as caught:
        read_table(_tsv(tmp_path / "a.tsv", ["名前\tホスト\t方式\t謎", "a\tb\tssh\tc"]))
    text = str(caught.value)
    for label in ("データビット", "パリティ", "ストップビット", "フロー制御", "DTR", "RTS"):
        assert label in text


def test_a_duplicated_new_column_is_an_error(tmp_path: Path):
    with pytest.raises(TableError):
        read_table(_tsv(tmp_path / "a.tsv", ["名前\tホスト\t方式\tパリティ\tparity", "a\tb\tserial\t\t"]))
