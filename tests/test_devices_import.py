"""TSV・Excel の取り込み（REQ-16）。値はすべて架空。TSV と .xlsx はテストの中で作る。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from commandpilot.settings.devices import importer, model
from commandpilot.settings.devices.importer import run_import
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import devices_path, load_devices, save_devices
from commandpilot.settings.devices.table import TableError, read_table
from commandpilot.settings.paths import Locations

HEADER = "名前\tホスト\t方式\tポート\tユーザー名\t文字コード\tフォルダ"
ID_A = "a" * 32


@pytest.fixture
def locations(tmp_path: Path) -> Locations:
    settings = tmp_path / "settings"
    return Locations(settings, settings / "config.toml", tmp_path / "data")


def _tsv(path: Path, lines: list[str], *, encoding: str = "utf-8", bom: bool = False) -> Path:
    text = "\n".join(lines) + "\n"
    data = text.encode(encoding)
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + data)
    return path


def _plain_lines() -> list[str]:
    return [
        HEADER,
        "core1\t192.0.2.10\tssh\t22\tadmin\tutf-8\t東京/本社/コア",
        "old-sw\t198.51.100.5\ttelnet\t\t\tshift_jis\t東京/本社",
    ]


def _write_bytes(locations: Locations) -> bytes:
    return devices_path(locations).read_bytes()


# ---- TSV の文字コード ----
def test_reads_utf8_tsv(tmp_path: Path):
    table = read_table(_tsv(tmp_path / "a.tsv", _plain_lines()))
    assert table.columns == ("name", "host", "kind", "port", "username", "encoding", "folder")
    assert [r.cells["name"] for r in table.rows] == ["core1", "old-sw"]
    assert [r.number for r in table.rows] == [2, 3]


def test_reads_utf8_tsv_with_bom(tmp_path: Path):
    table = read_table(_tsv(tmp_path / "a.tsv", _plain_lines(), bom=True))
    assert table.columns[0] == "name"
    assert table.rows[0].cells["folder"] == "東京/本社/コア"


def test_reads_shift_jis_tsv(tmp_path: Path):
    table = read_table(_tsv(tmp_path / "a.tsv", _plain_lines(), encoding="cp932"))
    assert table.rows[0].cells["folder"] == "東京/本社/コア"
    assert table.columns[0] == "name"


def test_tsv_that_is_neither_utf8_nor_shift_jis_is_a_file_error(tmp_path: Path):
    path = tmp_path / "a.tsv"
    path.write_bytes(b"name\thost\tkind\n\x81\x20\tx\tssh\n")  # UTF-8 でも cp932 でも読めない並び
    with pytest.raises(TableError, match="文字コード"):
        read_table(path)


def test_quoted_cells_and_blank_rows(tmp_path: Path):
    path = _tsv(tmp_path / "a.tsv", ["name\thost\tkind", '"a b"\t192.0.2.1\tssh', "\t\t", "", "c\t192.0.2.2\tssh"])
    table = read_table(path)
    assert [(r.number, r.cells["name"]) for r in table.rows] == [(2, "a b"), (5, "c")]


def test_xls_is_refused_and_missing_file(tmp_path: Path):
    old = tmp_path / "a.xls"
    old.write_bytes(b"x")
    with pytest.raises(TableError, match=r"\.xls"):
        read_table(old)
    with pytest.raises(TableError, match="開けません"):
        read_table(tmp_path / "none.tsv")


# ---- 見出し ----
def test_english_headers_and_mixed_case(tmp_path: Path):
    path = _tsv(
        tmp_path / "a.tsv",
        ["Name\tHOST\tkind\tPort\tusername\tEncoding\tfolder\thostname", "r1\t192.0.2.1\tssh\t2222\tu\teuc-jp\t東京\tr1.example.test"],
    )
    table = read_table(path)
    assert table.columns == ("name", "host", "kind", "port", "username", "encoding", "folder", "hostname")
    assert table.rows[0].cells["port"] == "2222"


def test_mixed_japanese_and_english_headers(tmp_path: Path):
    table = read_table(_tsv(tmp_path / "a.tsv", ["名前\thost\t方式\tfolder", "r1\t192.0.2.1\tssh\t東京"]))
    assert table.columns == ("name", "host", "kind", "folder")


def test_unknown_duplicate_and_missing_headers(tmp_path: Path):
    with pytest.raises(TableError, match="パスワード"):
        read_table(_tsv(tmp_path / "a.tsv", ["名前\tホスト\t方式\tパスワード", "r1\t192.0.2.1\tssh\tx"]))
    with pytest.raises(TableError, match="重なって"):
        read_table(_tsv(tmp_path / "b.tsv", ["名前\tname\tホスト\t方式"]))
    with pytest.raises(TableError, match="必須の見出し.*方式"):
        read_table(_tsv(tmp_path / "c.tsv", ["名前\tホスト"]))
    empty = tmp_path / "d.tsv"
    empty.write_bytes(b"")
    with pytest.raises(TableError, match="空"):
        read_table(empty)


def test_optional_columns_may_be_absent(tmp_path: Path, locations: Locations):
    path = _tsv(tmp_path / "a.tsv", ["名前\tホスト\t方式", "r1\t192.0.2.1\tssh"])
    outcome = run_import(path, locations, default_folder="東京")
    assert outcome.exit_code == 0 and outcome.written
    device = load_devices(devices_path(locations)).devices[0]
    assert (device.port, device.encoding, device.username, device.hostname) == (22, "utf-8", None, None)


# ---- 取り込みの本体 ----
def test_import_creates_nested_folders_all_inherit(tmp_path: Path, locations: Locations):
    outcome = run_import(_tsv(tmp_path / "a.tsv", _plain_lines()), locations)
    assert outcome.exit_code == 0 and outcome.written and not outcome.plan.errors
    assert outcome.plan.new_folders == (("東京",), ("東京", "本社"), ("東京", "本社", "コア"))
    loaded = load_devices(devices_path(locations))
    assert list(loaded.folder_paths()) == [("東京",), ("東京", "本社"), ("東京", "本社", "コア")]
    for path in loaded.folder_paths():
        folder = loaded.folder(path)
        assert folder is not None
        assert folder.llm_profiles == model.PERMISSION_INHERIT
        assert folder.must_approve == {item: "inherit" for item in model.MUST_APPROVE_ITEMS}
    # 最上位に作ったので、効く値は「許可なし」と必ず承認4つともオン
    for device in loaded.devices:
        assert loaded.effective_llm_profiles(device) == ()
        assert loaded.effective_must_approve(device) == {item: True for item in model.MUST_APPROVE_ITEMS}
    core, old = loaded.devices
    assert core == Device("core1", "192.0.2.10", "ssh", 22, "admin", "utf-8", None, ("東京", "本社", "コア"))
    assert old == Device("old-sw", "198.51.100.5", "telnet", 23, None, "shift_jis", None, ("東京", "本社"))


@pytest.mark.parametrize("encoding_kw", [{"encoding": "cp932"}, {"bom": True}, {}])
def test_import_each_tsv_encoding(tmp_path: Path, locations: Locations, encoding_kw):
    outcome = run_import(_tsv(tmp_path / "a.tsv", _plain_lines(), **encoding_kw), locations)
    assert outcome.written
    assert [d.folder for d in load_devices(devices_path(locations)).devices] == [("東京", "本社", "コア"), ("東京", "本社")]


def test_empty_folder_column_uses_folder_option(tmp_path: Path, locations: Locations):
    lines = [HEADER, "r1\t192.0.2.1\tssh\t\t\t\t", "r2\t192.0.2.2\tssh\t\t\t\t大阪"]
    outcome = run_import(_tsv(tmp_path / "a.tsv", lines), locations, default_folder="東京/本社")
    assert outcome.exit_code == 0
    loaded = load_devices(devices_path(locations))
    assert {d.name: d.folder for d in loaded.devices} == {"r1": ("東京", "本社"), "r2": ("大阪",)}


def test_empty_folder_column_without_option_is_an_error(tmp_path: Path, locations: Locations):
    lines = [HEADER, "r1\t192.0.2.1\tssh\t\t\t\t東京", "r2\t192.0.2.2\tssh\t\t\t\t"]
    outcome = run_import(_tsv(tmp_path / "a.tsv", lines), locations)
    assert outcome.exit_code == 2 and not outcome.written
    assert [(e.row, e.column) for e in outcome.plan.errors] == [(3, "フォルダ")]
    assert not devices_path(locations).exists()


def test_bad_folder_option_is_one_error(tmp_path: Path, locations: Locations):
    lines = [HEADER, "r1\t192.0.2.1\tssh\t\t\t\t", "r2\t192.0.2.2\tssh\t\t\t\t"]
    outcome = run_import(_tsv(tmp_path / "a.tsv", lines), locations, default_folder="東京//本社")
    assert outcome.exit_code == 2
    assert [(e.row, e.column) for e in outcome.plan.errors] == [(None, "--folder")]


def test_defaults_for_empty_cells(tmp_path: Path, locations: Locations):
    lines = [HEADER, "r1\t192.0.2.1\tssh\t\t\t\t東京", "r2\t192.0.2.2\tTelnet\t\t\t\t東京", "r3\tCOM3\tserial\t\t\t\t東京"]
    run_import(_tsv(tmp_path / "a.tsv", lines), locations)
    ports = {d.name: (d.port, d.encoding) for d in load_devices(devices_path(locations)).devices}
    assert ports == {"r1": (22, "utf-8"), "r2": (23, "utf-8"), "r3": (9600, "utf-8")}


def test_serial_rows(tmp_path: Path, locations: Locations):
    lines = [
        HEADER,
        "con1\tCOM3\tserial\t115200\t\t\t機器室",
        "con2\tusb:0403:6001:ABC123\tserial\t\t\t\t機器室",
        "con3\tport:/dev/cu.usbserial-0001\tserial\t\t\t\t機器室",
    ]
    outcome = run_import(_tsv(tmp_path / "a.tsv", lines), locations)
    assert outcome.exit_code == 0
    devices = {d.name: d for d in load_devices(devices_path(locations)).devices}
    assert (devices["con1"].host, devices["con1"].port) == ("COM3", 115200)
    assert (devices["con2"].host, devices["con2"].port) == ("usb:0403:6001:ABC123", 9600)


def test_hostname_column(tmp_path: Path, locations: Locations):
    path = _tsv(tmp_path / "a.tsv", ["名前\tホスト\t方式\tフォルダ\tホスト名", "r1\t192.0.2.1\tssh\t東京\tcore-sw1"])
    run_import(path, locations)
    assert load_devices(devices_path(locations)).devices[0].hostname == "core-sw1"


# ---- エラー：何も書かれない ----
@pytest.mark.parametrize(
    ("bad_row", "row_number", "column"),
    [
        ("bad1\t192.0.2.1\trsh\t\t\t\t東京", 3, "接続方式"),
        ("bad1\t192.0.2.1\tssh\t\t\tutf8\t東京", 3, "文字コード"),
        ("bad1\t192.0.2.1\tssh\t99999\t\t\t東京", 3, "ポート"),
        ("bad1\t192.0.2.1\tssh\tabc\t\t\t東京", 3, "ポート"),
        ("bad1\t\tssh\t\t\t\t東京", 3, "ホスト"),
        ("\t192.0.2.1\tssh\t\t\t\t東京", 3, "機器名"),
        ("bad1\tusb:0403:6001\tserial\t\t\t\t東京", 3, "ホスト"),
        ("bad1\t192.0.2.1\tssh\t\t\t\t東京//本社", 3, "フォルダ"),
    ],
)
def test_row_errors_write_nothing(tmp_path: Path, locations: Locations, bad_row, row_number, column):
    lines = [HEADER, "good1\t192.0.2.2\tssh\t\t\t\t東京", bad_row]
    outcome = run_import(_tsv(tmp_path / "a.tsv", lines), locations)
    assert outcome.exit_code == 2 and not outcome.written
    assert (row_number, column) in [(e.row, e.column) for e in outcome.plan.errors]
    assert not devices_path(locations).exists()


def test_errors_leave_existing_file_byte_identical(tmp_path: Path, locations: Locations):
    save_devices(devices_path(locations), DeviceList(roots=[Folder("既存")]))
    before = _write_bytes(locations)
    lines = [HEADER, "good1\t192.0.2.2\tssh\t\t\t\t既存", "bad\t192.0.2.3\trsh\t\t\t\t既存"]
    outcome = run_import(_tsv(tmp_path / "a.tsv", lines), locations)
    assert outcome.exit_code == 2
    assert _write_bytes(locations) == before


def test_all_errors_in_a_row_and_all_rows_are_reported(tmp_path: Path, locations: Locations):
    lines = [HEADER, "a\t192.0.2.1\trsh\t\t\tutf8\t東京", "b\t192.0.2.2\tssh\t0\t\t\t東京"]
    outcome = run_import(_tsv(tmp_path / "a.tsv", lines), locations)
    found = {(e.row, e.column) for e in outcome.plan.errors}
    assert found == {(2, "接続方式"), (2, "文字コード"), (3, "ポート")}


def test_duplicate_name_in_file_is_an_error(tmp_path: Path, locations: Locations):
    lines = [HEADER, "r1\t192.0.2.1\tssh\t\t\t\t東京", "R1\t192.0.2.2\tssh\t\t\t\t東京"]
    outcome = run_import(_tsv(tmp_path / "a.tsv", lines), locations)
    assert outcome.exit_code == 2
    assert [(e.row, e.column) for e in outcome.plan.errors] == [(3, "機器名")]
    assert "2 行目" in outcome.plan.errors[0].message
    assert not devices_path(locations).exists()


def test_extra_cells_beyond_header_are_an_error(tmp_path: Path, locations: Locations):
    lines = ["名前\tホスト\t方式", "r1\t192.0.2.1\tssh\t東京"]
    outcome = run_import(_tsv(tmp_path / "a.tsv", lines), locations, default_folder="東京")
    assert outcome.exit_code == 2 and outcome.plan.errors[0].row == 2


def test_unreadable_files_exit_2(tmp_path: Path, locations: Locations):
    outcome = run_import(tmp_path / "none.tsv", locations)
    assert outcome.exit_code == 2 and "開けません" in outcome.plan.errors[0].message
    devices_path(locations).parent.mkdir(parents=True)
    devices_path(locations).write_text("{broken", encoding="utf-8")
    outcome = run_import(_tsv(tmp_path / "a.tsv", _plain_lines()), locations)
    assert outcome.exit_code == 2 and not outcome.written
    assert devices_path(locations).read_text(encoding="utf-8") == "{broken"


# ---- 同じ名前の機器 ----
def test_importing_the_same_file_twice_skips_the_second_time(tmp_path: Path, locations: Locations):
    path = _tsv(tmp_path / "a.tsv", _plain_lines())
    first = run_import(path, locations)
    assert first.written and len(first.plan.add) == 2
    after_first = _write_bytes(locations)
    second = run_import(path, locations)
    assert second.exit_code == 0 and not second.written
    assert second.plan.add == () and second.plan.new_folders == ()
    assert [s.name for s in second.plan.skipped] == ["core1", "old-sw"]
    assert second.plan.existing == ()
    assert _write_bytes(locations) == after_first


def test_second_import_does_not_touch_the_file_at_all(tmp_path: Path, locations: Locations):
    path = _tsv(tmp_path / "a.tsv", _plain_lines())
    run_import(path, locations)
    target = devices_path(locations)
    before = target.stat().st_mtime_ns
    run_import(path, locations)
    assert target.stat().st_mtime_ns == before


def test_same_name_with_different_content_is_not_changed(tmp_path: Path, locations: Locations):
    run_import(_tsv(tmp_path / "a.tsv", _plain_lines()), locations)
    before = _write_bytes(locations)
    lines = [HEADER, "core1\t192.0.2.99\tssh\t22\tadmin\tutf-8\t東京/本社/コア", "new1\t192.0.2.50\tssh\t\t\t\t東京/本社/コア"]
    outcome = run_import(_tsv(tmp_path / "b.tsv", lines), locations)
    assert outcome.exit_code == 0 and outcome.written
    assert [(e.name, e.differing, e.moved) for e in outcome.plan.existing] == [("core1", ("ホスト",), False)]
    assert [d.name for d in outcome.plan.add] == ["new1"]
    loaded = load_devices(devices_path(locations))
    assert loaded.find_device("core1").host == "192.0.2.10"  # 上書きしない
    assert [d.name for d in loaded.devices] == ["core1", "old-sw", "new1"]
    assert before != _write_bytes(locations)


def test_same_name_case_insensitive_is_existing(tmp_path: Path, locations: Locations):
    run_import(_tsv(tmp_path / "a.tsv", _plain_lines()), locations)
    lines = [HEADER, "CORE1\t192.0.2.10\tssh\t22\tadmin\tutf-8\t東京/本社/コア"]
    outcome = run_import(_tsv(tmp_path / "b.tsv", lines), locations)
    assert outcome.plan.add == () and outcome.exit_code == 0
    assert [e.differing for e in outcome.plan.existing] == [("機器名",)]


def test_same_name_in_another_folder_is_not_moved(tmp_path: Path, locations: Locations):
    run_import(_tsv(tmp_path / "a.tsv", _plain_lines()), locations)
    before = _write_bytes(locations)
    lines = [HEADER, "core1\t192.0.2.10\tssh\t22\tadmin\tutf-8\t大阪/支社"]
    outcome = run_import(_tsv(tmp_path / "b.tsv", lines), locations)
    assert outcome.exit_code == 0 and not outcome.written
    [item] = outcome.plan.existing
    assert item.moved and item.folder == ("東京", "本社", "コア") and item.requested_folder == ("大阪", "支社")
    assert outcome.plan.new_folders == ()  # 移動しないので、フォルダも作らない
    assert _write_bytes(locations) == before
    loaded = load_devices(devices_path(locations))
    assert loaded.find_device("core1").folder == ("東京", "本社", "コア")
    assert ("大阪",) not in list(loaded.folder_paths())


# ---- 許可・必ず承認は変えない ----
def test_import_never_changes_existing_folder_settings(tmp_path: Path, locations: Locations):
    hq = Folder(
        "本社",
        llm_profiles=model.permission_of([ID_A]),
        must_approve={**{i: "inherit" for i in model.MUST_APPROVE_ITEMS}, "dangerous": False},
    )
    tokyo = Folder("東京", llm_profiles=model.permission_of(["default"]), must_approve={**{i: "inherit" for i in model.MUST_APPROVE_ITEMS}, "outbound": False}, children=[hq])
    save_devices(devices_path(locations), DeviceList(roots=[tokyo]))
    snapshot = load_devices(devices_path(locations))
    lines = [HEADER, "r1\t192.0.2.1\tssh\t\t\t\t東京/本社/新規", "r2\t192.0.2.2\tssh\t\t\t\t東京/本社"]
    outcome = run_import(_tsv(tmp_path / "a.tsv", lines), locations)
    assert outcome.written and outcome.plan.new_folders == (("東京", "本社", "新規"),)
    loaded = load_devices(devices_path(locations))
    for path in snapshot.folder_paths():
        before, after = snapshot.folder(path), loaded.folder(path)
        assert (before.llm_profiles, before.must_approve) == (after.llm_profiles, after.must_approve)
    new = loaded.folder(("東京", "本社", "新規"))
    assert new.llm_profiles == model.PERMISSION_INHERIT
    assert new.must_approve == {item: "inherit" for item in model.MUST_APPROVE_ITEMS}
    # 新しい機器は親の値を引き継ぐ
    r1 = loaded.find_device("r1")
    assert loaded.effective_llm_profiles(r1) == (ID_A,)
    assert loaded.effective_must_approve(r1) == {"unknown": True, "outbound": False, "disconnect_risk": True, "dangerous": False, "hop": True}


def test_dry_run_writes_nothing(tmp_path: Path, locations: Locations):
    outcome = run_import(_tsv(tmp_path / "a.tsv", _plain_lines()), locations, dry_run=True)
    assert outcome.exit_code == 0 and not outcome.written and outcome.dry_run
    assert len(outcome.plan.add) == 2 and len(outcome.plan.new_folders) == 3
    assert not devices_path(locations).exists()
    assert not locations.settings_dir.exists()


def test_only_folders_used_by_added_devices_are_created(tmp_path: Path, locations: Locations):
    run_import(_tsv(tmp_path / "a.tsv", _plain_lines()), locations)
    lines = [HEADER, "core1\t192.0.2.77\tssh\t\t\t\t大阪/支社/コア"]  # 既にある機器だけ
    outcome = run_import(_tsv(tmp_path / "b.tsv", lines), locations)
    assert outcome.plan.new_folders == ()


# ---- Excel ----
def _xlsx(path: Path, rows: list[list], second_sheet: list[list] | None = None) -> Path:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    if second_sheet is not None:
        other = workbook.create_sheet("2枚目")
        for row in second_sheet:
            other.append(row)
    workbook.save(path)
    return path


def test_reads_xlsx_first_sheet_only_with_numeric_ports(tmp_path: Path, locations: Locations):
    path = _xlsx(
        tmp_path / "a.xlsx",
        [
            ["名前", "ホスト", "方式", "ポート", "ユーザー名", "文字コード", "フォルダ"],
            ["core1", "192.0.2.10", "ssh", 2222, "admin", "utf-8", "東京/本社/コア"],
            ["con1", "COM3", "serial", 115200.0, None, None, "機器室"],
            [None, None, None, None, None, None, None],
        ],
        second_sheet=[["名前", "ホスト", "方式", "フォルダ"], ["sheet2-dev", "192.0.2.99", "ssh", "東京"]],
    )
    table = read_table(path)
    assert [r.cells["name"] for r in table.rows] == ["core1", "con1"]
    assert table.rows[0].cells["port"] == "2222"
    assert table.rows[1].cells["port"] == "115200"  # 22.0 のような小数は整数の文字に
    assert [r.number for r in table.rows] == [2, 3]
    outcome = run_import(path, locations)
    assert outcome.exit_code == 0 and outcome.written
    devices = load_devices(devices_path(locations)).devices
    assert [(d.name, d.port) for d in devices] == [("core1", 2222), ("con1", 115200)]
    assert devices[1].encoding == "utf-8"


def test_xlsx_english_headers_and_errors_write_nothing(tmp_path: Path, locations: Locations):
    path = _xlsx(
        tmp_path / "a.xlsx",
        [["name", "host", "kind", "folder"], ["r1", "192.0.2.1", "ssh", "東京"], ["r2", "192.0.2.2", "rsh", "東京"]],
    )
    outcome = run_import(path, locations)
    assert outcome.exit_code == 2 and [(e.row, e.column) for e in outcome.plan.errors] == [(3, "接続方式")]
    assert not devices_path(locations).exists()


def test_broken_xlsx_is_a_file_error(tmp_path: Path, locations: Locations):
    path = tmp_path / "a.xlsx"
    path.write_bytes(b"this is not a zip file")
    outcome = run_import(path, locations)
    assert outcome.exit_code == 2 and ".xlsx" in outcome.plan.errors[0].message


def test_missing_openpyxl_gives_a_clear_error(tmp_path: Path, locations: Locations, monkeypatch: pytest.MonkeyPatch):
    path = tmp_path / "a.xlsx"
    path.write_bytes(b"PK")
    monkeypatch.setitem(sys.modules, "openpyxl", None)  # import openpyxl が ImportError になる
    outcome = run_import(path, locations)
    assert outcome.exit_code == 2
    assert "openpyxl が入っていない" in outcome.plan.errors[0].message
    # TSV は openpyxl が無くても取り込める
    tsv = _tsv(tmp_path / "a.tsv", _plain_lines())
    assert run_import(tsv, locations).written


def test_exit_codes_are_the_documented_ones():
    assert (importer.EXIT_WROTE, importer.EXIT_REJECTED) == (0, 2)
