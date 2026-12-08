"""REQ-78：CSV の取り込みと、UnisonPilot の台帳（機器一覧の CSV）の読み替え。値はすべて架空（アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24）。
CSV は、BOM・CRLF を確実に入れるため、テストの中でバイト列として作る。UnisonPilot のコードは使わない（列の名前の約束だけを写したもの）。
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pytest

from commandpilot.settings.devices import importer, ledger, model
from commandpilot.settings.devices.importer import plan_import, run_import
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import devices_path, load_devices, save_devices
from commandpilot.settings.devices.table import TableError, read_table
from commandpilot.settings.paths import Locations

LEDGER_HEADER = [
    "device_id", "hostname", "mgmt_ip", "port", "method", "platform", "model", "os_version", "serial", "credential_ref",
    "ledger_group", "console_host", "console_port", "console_method", "console_credential_ref", "serial_device", "baud",
    "jump_host", "jump_credential_ref", "depends_on", "redundancy_group", "tags", "legacy_ssh", "newline",
]
JAPANESE_HEADER = [
    "機器ID", "ホスト名", "管理IP", "ポート", "接続方式", "プラットフォーム", "型番", "OS版", "シリアル番号", "認証情報",
    "フォルダ", "コンソールサーバー", "コンソールポート", "console_method", "console_credential_ref", "シリアル装置", "ボーレート",
    "踏み台", "jump_credential_ref", "depends_on", "redundancy_group", "tags", "レガシー SSH", "newline",
]
SECRET_MARK = "SECRET-MARK-9f3a"


@pytest.fixture
def locations(tmp_path: Path) -> Locations:
    settings = tmp_path / "settings"
    return Locations(settings, settings / "config.toml", tmp_path / "data")


def _row(device_id: str, ip: str, **values: str) -> dict[str, str]:
    row = dict.fromkeys(LEDGER_HEADER, "")
    row.update(device_id=device_id, mgmt_ip=ip, method="ssh", platform="cisco_ios", ledger_group="unclassified")
    row.update(values)
    return row


def _csv_bytes(rows: list[dict[str, str]], header: list[str] = LEDGER_HEADER, *, keys: list[str] | None = None) -> bytes:
    """UnisonPilot の書き出しと同じ形：UTF-8（BOM あり）・CRLF・カンマ区切り。keys は rows の列の名前（header が日本語のとき、英語の列の名前の並び）。"""
    keys = keys or header
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([row.get(key, "") for key in keys])
    return b"\xef\xbb\xbf" + out.getvalue().encode("utf-8")


def _file(tmp_path: Path, data: bytes, name: str = "ledger.csv") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _ledger(tmp_path: Path, rows: list[dict[str, str]], name: str = "ledger.csv") -> Path:
    return _file(tmp_path, _csv_bytes(rows), name)


def _plan(path: Path, folder: str | None = None, current: DeviceList | None = None, **kwargs):
    return plan_import(path, current or DeviceList(), folder, **kwargs)


# ---- CSV の読み方 ----
def test_the_csv_bytes_made_by_the_tests_have_a_bom_and_crlf(tmp_path: Path):
    data = _csv_bytes([_row("a", "192.0.2.1")])
    assert data.startswith(b"\xef\xbb\xbf") and b"\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")


def test_csv_reads_quoted_commas_and_newlines_bom_and_crlf(tmp_path: Path):
    text = 'name,host,kind,folder,hostname\r\n"core,1",192.0.2.1,ssh,本社,"line1\r\nline2"\r\nsw2,192.0.2.2,telnet,本社,\r\n'
    path = _file(tmp_path, b"\xef\xbb\xbf" + text.encode("utf-8"), "a.csv")
    table = read_table(path)
    assert table.columns == ("name", "host", "kind", "folder", "hostname")
    assert table.rows[0].cells["name"] == "core,1"
    assert table.rows[0].cells["hostname"] == "line1\r\nline2"
    assert [row.number for row in table.rows] == [2, 4]  # 引用符の中の改行を挟んだ行の番号は、ファイルの行の番号


def test_csv_reads_utf8_without_bom_and_shift_jis(tmp_path: Path):
    text = "名前,ホスト,方式,フォルダ\r\n機器１,192.0.2.1,ssh,東京\r\n"
    assert read_table(_file(tmp_path, text.encode("utf-8"), "u.csv")).rows[0].cells["name"] == "機器１"
    assert read_table(_file(tmp_path, text.encode("cp932"), "s.csv")).rows[0].cells["name"] == "機器１"
    broken = b"name,host,kind,folder\r\n\x81\x20,192.0.2.1,ssh,x\r\n"
    with pytest.raises(TableError):
        read_table(_file(tmp_path, broken, "b.csv"))


def test_a_broken_quote_in_csv_is_a_file_error(tmp_path: Path):
    path = _file(tmp_path, b'name,host,kind,folder\r\n"core1"x,192.0.2.1,ssh,x\r\n', "q.csv")
    with pytest.raises(TableError, match="CSV として読めません"):
        read_table(path)


def test_a_csv_in_the_commandpilot_form_is_imported(tmp_path: Path):
    path = _file(tmp_path, "名前,ホスト,方式,ポート,フォルダ\r\ncore1,192.0.2.10,ssh,22,東京/本社\r\n".encode("utf-8"))
    plan = _plan(path)
    assert not plan.errors and plan.ledger is False
    assert [(d.name, d.host, d.kind, d.port, d.folder) for d in plan.add] == [("core1", "192.0.2.10", "ssh", 22, ("東京", "本社"))]


def test_tsv_and_txt_keep_commas_inside_cells(tmp_path: Path):
    text = "name\thost\tkind\tfolder\nsw1\t192.0.2.1\tssh\ta,b\n"
    for name in ("a.tsv", "a.txt"):
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        assert read_table(path).rows[0].cells["folder"] == "a,b"


def test_xls_is_still_refused(tmp_path: Path):
    path = tmp_path / "a.xls"
    path.write_bytes(b"x")
    with pytest.raises(TableError, match=r"\.xls"):
        read_table(path)


# ---- 台帳：英語・日本語の見出し ----
def test_an_english_ledger_is_read_and_converted(tmp_path: Path):
    path = _ledger(tmp_path, [
        _row("core1", "192.0.2.10", port="2222", credential_ref="lab-admin", ledger_group="tokyo", legacy_ssh="TRUE"),
        _row("sw2", "198.51.100.5", method="telnet", platform="linux", port="", credential_ref="", ledger_group="UNCLASSIFIED",
             legacy_ssh=""),
    ])
    plan = _plan(path, "本社")
    assert plan.ledger is True and not plan.errors
    core, sw = plan.add
    assert (core.name, core.host, core.port, core.kind, core.credential, core.folder, core.platform, core.legacy_ssh) == (
        "core1", "192.0.2.10", 2222, "ssh", "lab-admin", ("本社", "tokyo"), "cisco-ios", True)
    assert (sw.name, sw.host, sw.port, sw.kind, sw.credential, sw.folder, sw.platform, sw.legacy_ssh) == (
        "sw2", "198.51.100.5", 23, "telnet", None, ("本社",), "linux", False)  # ポートの空は方式の既定。unclassified は先のフォルダそのもの
    assert plan.new_folders == (("本社",), ("本社", "tokyo"))


def test_a_japanese_ledger_is_read_the_same_way(tmp_path: Path):
    rows = [_row("core1", "192.0.2.10", port="22", credential_ref="lab-admin", ledger_group="tokyo", legacy_ssh="はい")]
    path = _file(tmp_path, _csv_bytes(rows, JAPANESE_HEADER, keys=LEDGER_HEADER))
    plan = _plan(path, "本社")
    assert plan.ledger is True and not plan.errors
    device = plan.add[0]
    assert (device.name, device.host, device.credential, device.folder, device.legacy_ssh) == (
        "core1", "192.0.2.10", "lab-admin", ("本社", "tokyo"), True)


def test_fullwidth_and_upper_case_headers_are_matched(tmp_path: Path):
    header = ["Device_ID", "ＭＧＭＴ＿ＩＰ", "Method", "Platform", "Ledger_Group"]
    path = _file(tmp_path, _csv_bytes([_row("a", "192.0.2.1", platform="ios")], header, keys=["device_id", "mgmt_ip", "method", "platform", "ledger_group"]))
    plan = _plan(path, "先")
    assert plan.ledger and [d.platform for d in plan.add] == ["cisco-ios"]


def test_an_empty_method_is_ssh(tmp_path: Path):
    plan = _plan(_ledger(tmp_path, [_row("a", "192.0.2.1", method="")]), "先")
    assert plan.add[0].kind == "ssh"


def test_the_detection_needs_both_device_id_and_mgmt_ip(tmp_path: Path):
    only_id = _file(tmp_path, b"device_id,host,kind,folder\r\na,192.0.2.1,ssh,x\r\n", "a.csv")
    with pytest.raises(TableError, match="知らない見出し"):
        _plan(only_id)
    only_ip = _file(tmp_path, b"mgmt_ip,name,host,kind,folder\r\n192.0.2.1,a,192.0.2.1,ssh,x\r\n", "b.csv")
    with pytest.raises(TableError, match="知らない見出し"):
        _plan(only_ip)
    assert ledger.is_ledger([(1, ["機器ID", "管理IP"])]) and not ledger.is_ledger([(1, ["機器ID"])])


def test_a_ledger_saved_as_xlsx_is_also_read(tmp_path: Path):
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(LEDGER_HEADER)
    values = _row("core1", "192.0.2.10", port="22", ledger_group="tokyo")
    sheet.append([values[key] if key != "port" else 22 for key in LEDGER_HEADER])
    path = tmp_path / "ledger.xlsx"
    workbook.save(path)
    plan = _plan(path, "本社")
    assert plan.ledger and [(d.name, d.port, d.folder) for d in plan.add] == [("core1", 22, ("本社", "tokyo"))]


def test_a_duplicated_ledger_column_is_a_file_error(tmp_path: Path):
    path = _file(tmp_path, b"device_id,mgmt_ip,\xe7\xae\xa1\xe7\x90\x86IP\r\na,192.0.2.1,192.0.2.2\r\n", "d.csv")
    with pytest.raises(TableError, match="重なって"):
        _plan(path, "先")


# ---- 台帳：入らない行 ----
def test_console_jump_and_unknown_platform_rows_are_not_imported_with_reasons_and_the_rest_is(tmp_path: Path):
    path = _ledger(tmp_path, [
        _row("ok1", "192.0.2.1"),
        _row("con1", "192.0.2.2", method="console", console_host="192.0.2.99", console_port="2001"),
        _row("jmp1", "192.0.2.3", jump_host="203.0.113.7:22"),
        _row("unk1", "192.0.2.4", platform="juniper_junos"),
        _row("blank1", "192.0.2.5", platform=""),
        _row("ok2", "192.0.2.6", platform="ubuntu"),
    ])
    plan = _plan(path, "先")
    assert not plan.errors
    assert [d.name for d in plan.add] == ["ok1", "ok2"]
    by_code = {(n.name, n.reason_code) for n in plan.not_imported}
    assert by_code == {("con1", "console"), ("jmp1", "jump_host"), ("unk1", "unknown_platform"), ("blank1", "unknown_platform")}
    reasons = {n.name: n.reason for n in plan.not_imported}
    assert "console" in reasons["con1"] and "仕組みはありません" in reasons["con1"]
    assert "203.0.113.7:22" in reasons["jmp1"] and "踏み台の機器を登録してから" in reasons["jmp1"]
    assert "機種が分かりません" in reasons["unk1"]
    assert [(u.name, u.platform, u.chosen) for u in plan.unknown_platform] == [("unk1", "juniper_junos", None), ("blank1", "", None)]
    assert {n.row for n in plan.not_imported} == {3, 4, 5, 6}


def test_rows_that_are_not_imported_are_not_checked_for_other_errors(tmp_path: Path):
    path = _ledger(tmp_path, [
        _row("con1", "", method="console", port="abc"),
        _row("unk1", "192.0.2.4", platform="foo", port="99999"),
        _row("ok1", "192.0.2.1"),
    ])
    plan = _plan(path, "先")
    assert not plan.errors and [d.name for d in plan.add] == ["ok1"]


def test_a_picked_platform_imports_the_unknown_row(tmp_path: Path):
    path = _ledger(tmp_path, [_row("unk1", "192.0.2.4", platform="foo"), _row("unk2", "192.0.2.5", platform="")])
    plan = _plan(path, "先", platforms={2: "cisco-ios", 3: "windows"})  # windows は選べない機種：取り込まない
    assert [(d.name, d.platform) for d in plan.add] == [("unk1", "cisco-ios")]
    assert [(u.name, u.chosen) for u in plan.unknown_platform] == [("unk1", "cisco-ios"), ("unk2", None)]
    assert [n.name for n in plan.not_imported] == ["unk2"]


@pytest.mark.parametrize("word", ["cisco_ios", "ios", "cisco-ios", "IOS-XE", "iosxe", "Cisco IOS", "cisco-iosxe", "cisco_ios_xe", "cisco-xe"])
def test_cisco_words_become_cisco_ios(word: str):
    assert ledger.platform_of(word) == "cisco-ios"


@pytest.mark.parametrize("word", ["linux", "Ubuntu", "debian", "rhel", "redhat", "red-hat", "centos", "rocky", "rockylinux", "almalinux",
                                  "alma", "fedora", "oracle_linux", "amazon-linux", "amzn", "sles", "suse", "opensuse"])
def test_linux_words_become_linux(word: str):
    assert ledger.platform_of(word) == "linux"


@pytest.mark.parametrize("word", ["", "  ", "cisco", "cisco_nxos", "nxos", "ios-xr", "iosxr", "asa", "junos", "windows", "unknown", "f5"])
def test_other_words_are_not_guessed(word: str):
    assert ledger.platform_of(word) is None


def test_a_bad_port_is_an_error_and_nothing_is_written(tmp_path: Path, locations: Locations):
    path = _ledger(tmp_path, [_row("a", "192.0.2.1", port="abc"), _row("b", "192.0.2.2", port="70000"), _row("c", "192.0.2.3")])
    outcome = run_import(path, locations, default_folder="先")
    assert outcome.exit_code == 2 and not outcome.written
    assert {(i.row, i.column) for i in outcome.plan.errors} == {(2, "port"), (3, "port")}  # 台帳の列の名前で出る
    assert not devices_path(locations).exists()


def test_a_bad_device_id_and_host_are_reported_with_ledger_column_names(tmp_path: Path):
    plan = _plan(_ledger(tmp_path, [_row("", "192.0.2.1"), _row("b", "")]), "先")
    assert {(i.row, i.column) for i in plan.errors} == {(2, "device_id"), (3, "mgmt_ip")}


def test_duplicate_device_ids_are_an_error(tmp_path: Path):
    plan = _plan(_ledger(tmp_path, [_row("a", "192.0.2.1"), _row("A", "192.0.2.2")]), "先")
    assert [(i.row, i.column) for i in plan.errors] == [(3, "device_id")] and "重なっています" in plan.errors[0].message


def test_a_value_to_the_right_of_the_header_is_an_error(tmp_path: Path):
    data = _csv_bytes([_row("a", "192.0.2.1")]).replace(b"\r\n", b",extra\r\n", 0)
    text = data.decode("utf-8-sig").rstrip("\r\n") + ",oops\r\n"
    plan = _plan(_file(tmp_path, b"\xef\xbb\xbf" + text.encode("utf-8")), "先")
    assert any("右に値" in i.message for i in plan.errors)


def test_the_legacy_ssh_words_and_empty_follow_the_defaults(tmp_path: Path):
    from commandpilot.settings.devices.editing import NewDeviceDefaults

    path = _ledger(tmp_path, [
        _row("a", "192.0.2.1", legacy_ssh="yes"), _row("b", "192.0.2.2", legacy_ssh="false"), _row("c", "192.0.2.3", legacy_ssh=""),
        _row("d", "192.0.2.4", legacy_ssh="はい", method="telnet"),
    ])
    plan = _plan(path, "先", defaults=NewDeviceDefaults(legacy_ssh=True))
    by = {d.name: d for d in plan.add}
    assert (by["a"].legacy_ssh, by["b"].legacy_ssh, by["c"].legacy_ssh) == (True, False, True)  # 空は新しい機器の最初の値
    assert [i.column for i in plan.errors] == ["legacy_ssh"]  # telnet に legacy_ssh は付けられない（今の確認と同じ）
    assert _plan(path, "先").errors  # 既定を渡さなくても同じ


# ---- 台帳：使わない列・秘密の列 ----
def test_unused_and_unknown_columns_are_listed_and_never_an_error(tmp_path: Path):
    header = [*LEDGER_HEADER, "owner", "メモ"]
    row = {**_row("a", "192.0.2.1", hostname="h", model="m", serial="S", tags="x;y"), "owner": "ops", "メモ": "n"}
    plan = _plan(_file(tmp_path, _csv_bytes([row], header)), "先")
    assert not plan.errors and plan.ledger
    assert plan.unused_columns == ("hostname", "model", "os_version", "serial", "console_host", "console_port", "console_method",
                                   "console_credential_ref", "serial_device", "baud", "jump_credential_ref", "depends_on",
                                   "redundancy_group", "tags", "newline", "owner", "メモ")
    device = plan.add[0]
    assert device.hostname is None  # hostname は使わない（プロンプトのホスト名に写さない）


def test_password_like_columns_are_never_read_or_shown(tmp_path: Path):
    header = [*LEDGER_HEADER, "password", "Enable_Secret", "ssh_key", "api-token", "snmp_community", "パスワード"]
    row = _row("a", "192.0.2.1")
    row.update({"password": SECRET_MARK, "Enable_Secret": SECRET_MARK + "2", "ssh_key": SECRET_MARK + "3", "api-token": SECRET_MARK + "4",
                "snmp_community": SECRET_MARK + "5", "パスワード": SECRET_MARK + "6"})
    path = _file(tmp_path, _csv_bytes([row, _row("bad", "192.0.2.2", port="x")], header))
    loaded = importer.load_source(path)
    assert loaded.ledger is not None
    assert loaded.ledger.secret_columns == ("password", "Enable_Secret", "ssh_key", "api-token", "snmp_community", "パスワード")
    assert SECRET_MARK not in repr(loaded)  # 読んだ行（メモリに持つもの）にも残らない
    plan = importer.plan_loaded(loaded, DeviceList(), "先")
    assert plan.errors  # 2 行目の port が誤り
    assert SECRET_MARK not in repr(plan)
    assert plan.secret_columns == loaded.ledger.secret_columns and not any(c in plan.unused_columns for c in plan.secret_columns)


def test_the_secret_check_is_on_words_not_on_substrings(tmp_path: Path):
    header = [*LEDGER_HEADER, "monkey", "passport_note"]
    row = {**_row("a", "192.0.2.1"), "monkey": "x", "passport_note": "y"}
    plan = _plan(_file(tmp_path, _csv_bytes([row], header)), "先")
    assert plan.secret_columns == () and {"monkey", "passport_note"} <= set(plan.unused_columns)


# ---- 台帳：認証情報 ----
def test_missing_credentials_are_listed_but_do_not_stop_the_import(tmp_path: Path, locations: Locations):
    path = _ledger(tmp_path, [
        _row("a", "192.0.2.1", credential_ref="lab-admin"), _row("b", "192.0.2.2", credential_ref="Lab-Admin"),
        _row("c", "192.0.2.3", credential_ref="have-it"), _row("d", "192.0.2.4", credential_ref=""),
        _row("con", "192.0.2.5", method="console", credential_ref="console-only"),  # 取り込まない行の認証情報は数えない
    ])
    plan = _plan(path, "先", known_credentials=["HAVE-IT"])
    assert not plan.errors and plan.credentials_checked
    assert [(m.name, m.devices) for m in plan.missing_credentials] == [("lab-admin", ("a", "b"))]
    assert plan.missing_credentials[0].message == "認証情報『lab-admin』が CommandPilot に登録されていません（パスワードは各ソフトの保管庫に別々に登録します）"
    outcome = run_import(path, locations, default_folder="先")  # 認証情報が1つも無い置き場所：確かめられて、全部が足りない。それでも書ける
    assert outcome.written and outcome.exit_code == 0
    assert outcome.plan.credentials_checked and {m.name for m in outcome.plan.missing_credentials} == {"lab-admin", "have-it"}
    assert {d.name for d in load_devices(devices_path(locations)).devices} == {"a", "b", "c", "d"}


def test_credentials_that_exist_are_not_reported_and_unchecked_is_reported(tmp_path: Path, locations: Locations):
    from commandpilot.settings.credentials.book import Credential, credentials_path, render_credentials

    locations.settings_dir.mkdir(parents=True)
    credentials_path(locations).write_text(render_credentials([Credential("lab-admin", "admin", "password")]), encoding="utf-8")
    path = _ledger(tmp_path, [_row("a", "192.0.2.1", credential_ref="lab-admin"), _row("b", "192.0.2.2", credential_ref="other")])
    outcome = run_import(path, locations, default_folder="先", dry_run=True)
    assert outcome.plan.credentials_checked and [m.name for m in outcome.plan.missing_credentials] == ["other"]
    # 一覧を読めないときは「確かめられない」。取り込みは続く
    credentials_path(locations).write_text("not = [valid", encoding="utf-8")
    broken = run_import(path, locations, default_folder="先", dry_run=True)
    assert not broken.plan.credentials_checked and broken.plan.missing_credentials == () and not broken.plan.errors
    assert importer.registered_credential_names(None) is None


def test_the_tsv_and_xlsx_forms_never_check_credentials(tmp_path: Path, locations: Locations):
    path = _file(tmp_path, "名前,ホスト,方式,フォルダ,認証情報\r\na,192.0.2.1,ssh,先,nothing\r\n".encode("utf-8"))
    outcome = run_import(path, locations, dry_run=True)
    assert outcome.plan.ledger is False and outcome.plan.missing_credentials == () and outcome.plan.credentials_checked is False


# ---- 台帳：フォルダ ----
def test_ledger_groups_become_folders_under_the_destination_and_unclassified_is_the_destination_itself(tmp_path: Path):
    path = _ledger(tmp_path, [
        _row("a", "192.0.2.1", ledger_group="tokyo"), _row("b", "192.0.2.2", ledger_group="osaka"),
        _row("c", "192.0.2.3", ledger_group="unclassified"), _row("d", "192.0.2.4", ledger_group=""),
    ])
    current = DeviceList(roots=[Folder("本社", children=[Folder("tokyo")])])
    plan = _plan(path, "本社", current)
    assert {d.name: d.folder for d in plan.add} == {"a": ("本社", "tokyo"), "b": ("本社", "osaka"), "c": ("本社",), "d": ("本社",)}
    assert plan.new_folders == (("本社", "osaka"),)  # 今あるフォルダは作らない。足す機器が使うものだけ


def test_without_a_destination_codes_go_to_the_top_level_and_unclassified_is_an_error(tmp_path: Path):
    path = _ledger(tmp_path, [_row("a", "192.0.2.1", ledger_group="tokyo"), _row("c", "192.0.2.3", ledger_group="unclassified")])
    plan = _plan(path, None)
    assert [d.folder for d in plan.add] == [("tokyo",)]
    assert [(i.row, i.column) for i in plan.errors] == [(3, "ledger_group")]
    assert "unclassified" in plan.errors[0].message and "--folder" in plan.errors[0].message
    screen = _plan(path, None, folder_label="機器一覧の登録先フォルダ")
    assert "機器一覧の登録先フォルダ" in screen.errors[0].message and "--folder" not in screen.errors[0].message


def test_a_bad_group_code_is_an_error(tmp_path: Path):
    plan = _plan(_ledger(tmp_path, [_row("a", "192.0.2.1", ledger_group="tokyo/hq"), _row("b", "192.0.2.2", ledger_group="x\x01y")]), "先")
    assert [(i.row, i.column) for i in plan.errors] == [(2, "ledger_group"), (3, "ledger_group")]


def test_a_bad_destination_is_reported_once(tmp_path: Path):
    plan = _plan(_ledger(tmp_path, [_row("a", "192.0.2.1", ledger_group="tokyo"), _row("b", "192.0.2.2")]), "a//b")
    assert [(i.row, i.column) for i in plan.errors] == [(None, "--folder")]


# ---- 既にある機器の決まり ----
def test_existing_devices_follow_the_current_rules(tmp_path: Path, locations: Locations):
    path = _ledger(tmp_path, [_row("core1", "192.0.2.10", credential_ref="lab")])
    first = run_import(path, locations, default_folder="先")
    assert first.written
    again = run_import(path, locations, default_folder="先")  # 中身が同じ：飛ばす
    assert again.plan.add == () and [s.name for s in again.plan.skipped] == ["core1"] and not again.written
    changed = _ledger(tmp_path, [_row("CORE1", "192.0.2.99", credential_ref="lab")], "changed.csv")
    other = run_import(changed, locations, default_folder="別")  # 違う：変えずに「既にある」。別のフォルダへは移さない
    assert [(e.name, e.moved) for e in other.plan.existing] == [("core1", True)] and not other.written
    assert load_devices(devices_path(locations)).find_device("core1").host == "192.0.2.10"


def test_nothing_is_written_when_only_unimported_rows_exist(tmp_path: Path, locations: Locations):
    path = _ledger(tmp_path, [_row("con1", "192.0.2.2", method="console")])
    outcome = run_import(path, locations, default_folder="先")
    assert outcome.exit_code == 0 and not outcome.written and not devices_path(locations).exists()


def test_the_commandpilot_form_results_are_unchanged_for_the_new_fields(tmp_path: Path):
    path = tmp_path / "a.tsv"
    path.write_text("name\thost\tkind\tfolder\ncore1\t192.0.2.1\tssh\t東京\n", encoding="utf-8")
    plan = _plan(path)
    assert (plan.ledger, plan.not_imported, plan.unknown_platform, plan.unused_columns, plan.secret_columns, plan.missing_credentials,
            plan.credentials_checked) == (False, (), (), (), (), (), False)
    assert [d.name for d in plan.add] == ["core1"]


def test_the_with_error_helper_keeps_the_new_fields():
    plan = importer.ImportPlan((), (), (), (), (), ledger=True, unused_columns=("x",), credentials_checked=True)
    after = importer._with_error(plan, importer.ImportIssue(None, None, "e"))
    assert after.ledger and after.unused_columns == ("x",) and after.credentials_checked and len(after.errors) == 1


def test_a_device_made_from_a_ledger_row_is_a_valid_device(tmp_path: Path, locations: Locations):
    path = _ledger(tmp_path, [_row("core1", "192.0.2.10", port="22", credential_ref="lab", ledger_group="tokyo")])
    assert run_import(path, locations, default_folder="本社").written
    saved = load_devices(devices_path(locations))
    device = saved.find_device("core1")
    assert isinstance(device, Device) and device.folder == ("本社", "tokyo") and device.platform == "cisco-ios"
    assert model.folder_text(device.folder) == "本社/tokyo"
    save_devices(devices_path(locations), saved)  # 書き戻せる（確かめを通る）
