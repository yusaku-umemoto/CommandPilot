"""機器一覧の任意の2項目「シェルの種類」（devices.json では shell）と「目印を使わない」（no_marker）（REQ-42）。値はすべて架空。

保護された設定ではない。読むときは省ける（bash・オフ）。書くときは全部書く。schema_version は "1" のまま。
欄の確かめ・devices.json・TSV の列（日本語と英語の見出し）・取り込みの違いの比べ・画面と CLI の編集の口・設定の書き出し（bundle）の往復。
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
from commandpilot.terminal.completion import defaults

HEADER_JA = "名前\tホスト\t方式\tフォルダ\tシェルの種類\t目印を使わない"
HEADER_EN = "name\thost\tkind\tfolder\tshell\tno_marker"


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


def test_the_defaults_are_bash_and_off_and_the_shell_names_match_the_completion_part():
    device = make()
    assert device.shell == "bash" and device.no_marker is False
    assert model.DEFAULT_SHELL == defaults.DEFAULT_SHELL == "bash"
    assert set(model.SHELL_KINDS) == set(defaults.MARKER_SHELLS) | {"other"}  # 設定の部品と端末の部品で同じ名前（同じ値を持つので、ここで確かめる）


@pytest.mark.parametrize("value", ["bash", "zsh", "sh", "busybox", "other", "BASH", " Zsh "])
def test_check_shell_accepts_the_five_names_in_any_case(value):
    assert model.check_shell(value) == value.strip().casefold()


@pytest.mark.parametrize("value", ["", "fish", "csh", None, 1, "ba sh"])
def test_check_shell_refuses_other_values(value):
    with pytest.raises(FieldError) as caught:
        model.check_shell(value)
    assert "シェルの種類" in str(caught.value)


@pytest.mark.parametrize("text, expected", [("", "bash"), ("  ", "bash"), ("zsh", "zsh"), ("Busybox", "busybox"), ("その他", "other"), ("other", "other")])
def test_the_shell_text_parser_gives_bash_for_an_empty_cell(text, expected):
    assert model.parse_shell_text(text) == expected


def test_the_shell_text_parser_refuses_unknown_names():
    with pytest.raises(FieldError):
        model.parse_shell_text("fish")


@pytest.mark.parametrize("value", [True, False])
def test_check_no_marker_accepts_booleans(value):
    assert model.check_no_marker(value) is value


@pytest.mark.parametrize("value", [None, "true", 1, 0, ""])
def test_check_no_marker_refuses_other_types(value):
    with pytest.raises(FieldError) as caught:
        model.check_no_marker(value)
    assert "終了マーカーを使わない" in str(caught.value)


@pytest.mark.parametrize("kind", ["ssh", "telnet", "serial"])
def test_all_three_kinds_can_use_both_fields(kind):
    device = make(kind=kind, shell="busybox", no_marker=True)
    assert (device.shell, device.no_marker) == ("busybox", True)


# ---- devices.json ----


def test_round_trip_keeps_both_fields_writes_them_all_and_the_version_stays_one(tmp_path: Path):
    path = tmp_path / "devices.json"
    original = DeviceList(roots=[Folder("本社")], devices=[make("a", shell="zsh"), make("b", "telnet", no_marker=True), make("c", "serial", shell="other", no_marker=True)])
    save_devices(path, original)
    data = json.loads(path.read_text("utf-8"))
    assert data["schema_version"] == "1"
    assert [(d["shell"], d["no_marker"]) for d in data["devices"]] == [("zsh", False), ("bash", True), ("other", True)]  # 書くときは全部書く
    assert [(d.shell, d.no_marker) for d in load_devices(path).devices] == [("zsh", False), ("bash", True), ("other", True)]


def test_an_old_file_without_the_fields_is_read_with_the_defaults(tmp_path: Path):
    data = to_data(sample(shell="zsh", no_marker=True))
    del data["devices"][0]["shell"], data["devices"][0]["no_marker"]
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    device = load_devices(path).devices[0]
    assert (device.shell, device.no_marker) == ("bash", False)


@pytest.mark.parametrize(("key", "value"), [("shell", "fish"), ("shell", 1), ("shell", None), ("no_marker", "true"), ("no_marker", 1), ("no_marker", None)])
def test_a_wrong_value_in_the_file_is_an_error_with_the_place(tmp_path: Path, key, value):
    data = to_data(sample())
    data["devices"][0][key] = value
    path = tmp_path / "devices.json"
    path.write_text(json.dumps(data), "utf-8")
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert key in str(caught.value)


def test_the_settings_export_carries_both_fields_and_reads_them_back():
    """設定の書き出し（bundle）は devices.json と同じ形を使う。2項目が往復する（古い書き出しで項目が無ければ既定）。"""
    from commandpilot.settings.transfer.bundle import Bundle, build_content, parse_content

    original = DeviceList(roots=[Folder("本社")], devices=[make("a", shell="busybox", no_marker=True), make("b")])
    content = build_content(Bundle(("devices",), original))
    assert content["devices"]["devices"][0]["shell"] == "busybox" and content["devices"]["devices"][0]["no_marker"] is True
    back = parse_content(content).devices
    assert [(d.shell, d.no_marker) for d in back.devices] == [("busybox", True), ("bash", False)]
    for item in content["devices"]["devices"]:  # 2項目を知らない古い書き出し
        del item["shell"], item["no_marker"]
    old = parse_content(content).devices
    assert [(d.shell, d.no_marker) for d in old.devices] == [("bash", False), ("bash", False)]


# ---- 表（TSV・Excel）----


def test_the_columns_are_optional_and_read_in_japanese_and_english(tmp_path: Path):
    japanese = read_table(_tsv(tmp_path / "a.tsv", [HEADER_JA, "c1\t192.0.2.1\ttelnet\t本社\tzsh\tはい"]))
    assert japanese.columns[-2:] == (table.COL_SHELL, table.COL_NO_MARKER) == ("shell", "no_marker")
    english = read_table(_tsv(tmp_path / "b.tsv", [HEADER_EN, "c1\t192.0.2.1\ttelnet\t本社\tzsh\ttrue"]))
    assert english.columns[-2:] == ("shell", "no_marker")
    plain = read_table(_tsv(tmp_path / "c.tsv", ["名前\tホスト\t方式\tフォルダ", "c1\t192.0.2.1\ttelnet\t本社"]))
    assert table.COL_SHELL not in plain.columns and table.COL_NO_MARKER not in plain.columns
    assert table.COL_SHELL in table.COLUMNS and table.COL_NO_MARKER in table.COLUMNS
    assert not {table.COL_SHELL, table.COL_NO_MARKER} & set(table.REQUIRED_COLUMNS)
    assert table.LABELS[table.COL_SHELL] == "シェルの種類" and table.LABELS[table.COL_NO_MARKER] == "終了マーカーを使わない"


@pytest.mark.parametrize("header", [HEADER_JA, HEADER_EN])
def test_import_reads_both_columns_with_either_header(tmp_path: Path, locations: Locations, header: str):
    source = _tsv(tmp_path / "a.tsv", [
        header,
        "empty\t192.0.2.1\ttelnet\t本社\t\t",
        "zsh\t192.0.2.2\tssh\t本社\tzsh\tはい",
        "other\t192.0.2.3\ttelnet\t本社\tother\ttrue",
        "ja\t192.0.2.4\ttelnet\t本社\tその他\tfalse",
    ])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 0 and outcome.written, outcome.plan.errors
    got = {d.name: (d.shell, d.no_marker) for d in load_devices(devices_path(locations)).devices}
    assert got == {"empty": ("bash", False), "zsh": ("zsh", True), "other": ("other", True), "ja": ("other", False)}


def test_import_without_the_columns_gives_the_defaults(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", ["名前\tホスト\t方式\tフォルダ", "c1\t192.0.2.1\ttelnet\t本社"])
    assert run_import(source, locations).written
    device = load_devices(devices_path(locations)).find_device("c1")
    assert device is not None and (device.shell, device.no_marker) == ("bash", False)


def test_a_wrong_value_is_an_error_of_that_row_and_nothing_is_written(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "a.tsv", [HEADER_JA, "ok\t192.0.2.1\ttelnet\t本社\tzsh\ttrue", "bad\t192.0.2.2\ttelnet\t本社\tfish\tたぶん"])
    outcome = run_import(source, locations)
    assert outcome.exit_code == 2 and outcome.written is False
    assert {(e.row, e.column) for e in outcome.plan.errors} == {(3, "シェルの種類"), (3, "終了マーカーを使わない")}
    assert not devices_path(locations).exists()


def test_the_differing_fields_include_both_columns(tmp_path: Path, locations: Locations):
    assert run_import(_tsv(tmp_path / "a.tsv", [HEADER_JA, "c1\t192.0.2.1\ttelnet\t本社\t\t"]), locations).written
    again = run_import(_tsv(tmp_path / "b.tsv", [HEADER_JA, "c1\t192.0.2.1\ttelnet\t本社\tzsh\ttrue"]), locations)
    assert again.written is False and again.plan.existing[0].differing == ("シェルの種類", "終了マーカーを使わない")
    same = run_import(_tsv(tmp_path / "c.tsv", [HEADER_JA, "c1\t192.0.2.1\ttelnet\t本社\tbash\tfalse"]), locations)
    assert len(same.plan.skipped) == 1  # 空は bash・オフ。中身が同じなら飛ばす


# ---- 画面と CLI の編集の口 ----


def test_the_screen_values_are_the_shell_name_and_a_boolean():
    assert "shell" in editing.FIELD_NAMES and "no_marker" in editing.FIELD_NAMES
    new = editing.new_device_raw(sample())
    assert new["shell"] == "bash" and new["no_marker"] is False
    raw = editing.device_to_raw(make(shell="zsh", no_marker=True))
    assert raw["shell"] == "zsh" and raw["no_marker"] is True


@pytest.mark.parametrize("kind, host", [("ssh", "192.0.2.5"), ("telnet", "192.0.2.5"), ("serial", "COM4")])
@pytest.mark.parametrize("given_shell, given_marker, shell, marker", [
    ("", "", "bash", False), ("zsh", True, "zsh", True), ("OTHER", "true", "other", True), ("busybox", False, "busybox", False), (None, None, "bash", False),
])
def test_adding_a_device_reads_both_fields_for_every_kind(kind, host, given_shell, given_marker, shell, marker):
    raw = {"name": "new1", "host": host, "kind": kind, "port": model.DEFAULT_PORTS[kind], "shell": given_shell, "no_marker": given_marker}
    added = editing.add_device(sample(), raw).devices.find_device("new1")
    assert added is not None and (added.shell, added.no_marker) == (shell, marker)


def test_editing_changes_only_when_given_and_keeps_the_value_otherwise():
    devices = sample(shell="zsh", no_marker=True)
    kept = editing.update_device(devices, "core1", {"hostname": "core"})
    assert (kept.devices.devices[0].shell, kept.devices.devices[0].no_marker) == ("zsh", True)
    changed = editing.update_device(devices, "core1", {"shell": "other", "no_marker": "false"})
    device = changed.devices.devices[0]
    assert (device.shell, device.no_marker) == ("other", False) and changed.change.edited == (("core1", "core1"),)
    unchanged = editing.update_device(devices, "core1", {"shell": "zsh", "no_marker": "true"})
    assert unchanged.change.edited == ()


@pytest.mark.parametrize("field, bad", [("shell", "fish"), ("shell", 1), ("no_marker", "たぶん"), ("no_marker", 1)])
def test_a_wrong_screen_value_is_an_error_of_that_field(field, bad):
    with pytest.raises(EditError) as caught:
        editing.update_device(sample(), "core1", {field: bad})
    assert caught.value.code == "invalid_input" and set(caught.value.errors) == {field}


def test_editing_these_fields_is_not_a_protected_change():
    """保護された設定（フォルダの許可・必ず承認・聞く形・ホスト鍵の自動許可・登録コマンド）ではない。"""
    result = editing.update_device(sample(), "core1", {"shell": "other", "no_marker": "true"})
    assert result.change.prompts == ()


def test_the_cli_help_names_both_fields():
    from commandpilot.cli.main import _build_parser

    parser = _build_parser()
    help_text = parser.format_help() + "".join(sub.format_help() for sub in _sub_parsers(parser))
    assert "shell・no_marker" in help_text


def _sub_parsers(parser):  # noqa: ANN001, ANN202
    import argparse

    found = []
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for sub in action.choices.values():
                found.append(sub)
                found.extend(_sub_parsers(sub))
    return found
