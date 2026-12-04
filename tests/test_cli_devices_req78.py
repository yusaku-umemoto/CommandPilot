"""REQ-78：``devices import`` が .csv と UnisonPilot の台帳を読める。値はすべて架空。入口の関数を直接呼ぶ。"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from commandpilot.cli.main import _build_parser as build_parser, main
from commandpilot.settings.credentials.book import Credential, credentials_path, render_credentials
from commandpilot.settings.devices.store import devices_path, load_devices
from commandpilot.settings.paths import ENV_DATA, audit_log_path, resolve_locations

HEADER = [
    "device_id", "hostname", "mgmt_ip", "port", "method", "platform", "model", "os_version", "serial", "credential_ref",
    "ledger_group", "console_host", "console_port", "console_method", "console_credential_ref", "serial_device", "baud",
    "jump_host", "jump_credential_ref", "depends_on", "redundancy_group", "tags", "legacy_ssh", "newline",
]
SECRET_MARK = "SECRET-MARK-77aa"


def run(argv: list[str], data: Path):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, environ={ENV_DATA: str(data)}, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def _row(device_id: str, ip: str, **values: str) -> dict[str, str]:
    row = dict.fromkeys(HEADER, "")
    row.update(device_id=device_id, mgmt_ip=ip, method="ssh", platform="cisco_ios", ledger_group="unclassified")
    row.update(values)
    return row


def _ledger(path: Path, rows: list[dict[str, str]], extra: list[str] = ()) -> Path:
    header = [*HEADER, *extra]
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([row.get(key, "") for key in header])
    path.write_bytes(b"\xef\xbb\xbf" + out.getvalue().encode("utf-8"))
    return path


def _mixed(path: Path) -> Path:
    return _ledger(path, [
        _row("core1", "192.0.2.10", credential_ref="lab-admin", ledger_group="tokyo"),
        _row("con1", "192.0.2.11", method="console"),
        _row("jmp1", "192.0.2.12", jump_host="203.0.113.5"),
        _row("unk1", "192.0.2.13", platform="junos"),
        _row("sw2", "198.51.100.5", platform="linux", ledger_group="unclassified"),
    ], extra=["password"])


def _audit(data: Path) -> list[dict]:
    path = audit_log_path(resolve_locations(environ={ENV_DATA: str(data)}))
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()] if path.exists() else []


def test_dry_run_json_has_the_five_old_items_and_the_new_ones(tmp_path: Path):
    source = _mixed(tmp_path / "ledger.csv")
    code, out, err = run(["devices", "import", str(source), "--folder", "本社", "--dry-run", "--json"], tmp_path / "data")
    assert code == 0 and err == ""
    result = json.loads(out)
    for key in ("new_folders", "add", "skipped", "existing", "errors"):  # 今の5項目はそのまま
        assert key in result
    assert result["new_folders"] == ["本社", "本社/tokyo"]
    assert [(d["name"], d["folder"], d["host"], d["port"], d["credential"]) for d in result["add"]] == [
        ("core1", "本社/tokyo", "192.0.2.10", 22, "lab-admin"), ("sw2", "本社", "198.51.100.5", 22, None)]
    assert result["ledger"] is True
    assert {(n["row"], n["name"], n["reason_code"]) for n in result["not_imported"]} == {
        (3, "con1", "console"), (4, "jmp1", "jump_host"), (5, "unk1", "unknown_platform")}
    assert all(n["reason"] for n in result["not_imported"])
    assert result["unknown_platform"] == [{"row": 5, "name": "unk1", "platform": "junos", "chosen": None}]
    assert "hostname" in result["unused_columns"] and "tags" in result["unused_columns"]
    assert result["ignored_secret_columns"] == ["password"]
    assert result["credentials_checked"] is True
    assert result["missing_credentials"][0]["name"] == "lab-admin" and result["missing_credentials"][0]["devices"] == ["core1"]
    assert "保管庫" in result["missing_credentials"][0]["message"]
    assert result["dry_run"] is True and result["written"] is False and result["exit_code"] == 0
    assert not (tmp_path / "data").exists() or not devices_path(resolve_locations(environ={ENV_DATA: str(tmp_path / "data")})).exists()


def test_the_new_json_items_are_empty_for_a_tsv(tmp_path: Path):
    source = tmp_path / "in.tsv"
    source.write_text("名前\tホスト\t方式\tフォルダ\ncore1\t192.0.2.10\tssh\t東京\n", encoding="utf-8")
    code, out, _ = run(["devices", "import", str(source), "--dry-run", "--json"], tmp_path / "data")
    result = json.loads(out)
    assert code == 0
    assert (result["ledger"], result["not_imported"], result["unknown_platform"], result["unused_columns"],
            result["ignored_secret_columns"], result["missing_credentials"], result["credentials_checked"]) == (False, [], [], [], [], [], False)


def test_the_human_output_has_each_section_for_a_ledger(tmp_path: Path):
    source = _mixed(tmp_path / "ledger.csv")
    code, out, _ = run(["devices", "import", str(source), "--folder", "本社", "--dry-run"], tmp_path / "data")
    assert code == 0
    assert out.splitlines()[0] == "UnisonPilot の台帳として読みます"
    assert "取り込まない行（3）" in out and "3 行目  con1" in out and "4 行目  jmp1" in out and "5 行目  unk1" in out
    assert "機種が分からない行は、CLI では取り込みません。画面の「機器一覧を取り込む…」で機種を選べます" in out
    assert "使わない列" in out and "読まなかった列" in out and "password" in out
    assert "認証情報『lab-admin』が CommandPilot に登録されていません（パスワードは各ソフトの保管庫に別々に登録します）" in out
    assert "dry-run のため書いていません" in out


def test_credentials_that_exist_are_not_listed_and_an_unreadable_list_says_so(tmp_path: Path):
    data = tmp_path / "data"
    locations = resolve_locations(environ={ENV_DATA: str(data)})
    credentials_path(locations).parent.mkdir(parents=True, exist_ok=True)
    credentials_path(locations).write_text(render_credentials([Credential("lab-admin", "admin", "password")]), encoding="utf-8")
    source = _mixed(tmp_path / "ledger.csv")
    _, out, _ = run(["devices", "import", str(source), "--folder", "本社", "--dry-run"], data)
    assert "CommandPilot に無い認証情報" not in out and "確かめていません" not in out
    credentials_path(locations).write_text("not = [valid", encoding="utf-8")
    code, out, _ = run(["devices", "import", str(source), "--folder", "本社", "--dry-run"], data)
    assert code == 0 and "認証情報の一覧を読めないため、登録されているかを確かめていません" in out


def test_unimported_rows_do_not_change_the_exit_code_and_the_import_writes_with_source_import(tmp_path: Path):
    data = tmp_path / "data"
    source = _mixed(tmp_path / "ledger.csv")
    code, out, err = run(["devices", "import", str(source), "--folder", "本社"], data)
    assert code == 0 and err == "" and "書きました" in out
    saved = load_devices(devices_path(resolve_locations(environ={ENV_DATA: str(data)})))
    assert [(d.name, d.folder) for d in saved.devices] == [("core1", ("本社", "tokyo")), ("sw2", ("本社",))]
    placed = {e["payload"]["device"]: e["payload"] for e in _audit(data) if e["kind"] == "device_placed"}
    assert placed == {"core1": {"device": "core1", "folder": "本社/tokyo", "source": "import"},
                      "sw2": {"device": "sw2", "folder": "本社", "source": "import"}}
    assert all(e["actor"]["entrance"] == "cli" for e in _audit(data))


def test_the_password_column_value_never_appears_in_any_output_or_file(tmp_path: Path):
    data = tmp_path / "data"
    rows = [_row("core1", "192.0.2.10", ledger_group="tokyo"), _row("bad", "192.0.2.11", port="abc")]
    rows[0]["password"] = SECRET_MARK
    rows[1]["password"] = SECRET_MARK
    source = _ledger(tmp_path / "ledger.csv", rows, extra=["password"])
    for flags in (["--dry-run"], ["--dry-run", "--json"], []):
        code, out, err = run(["devices", "import", str(source), "--folder", "本社", *flags], data)
        assert code == 2 and SECRET_MARK not in out + err  # 2 行目の port が誤りなので何も書かない
    good = _ledger(tmp_path / "good.csv", rows[:1], extra=["password"])
    code, out, err = run(["devices", "import", str(good), "--folder", "本社"], data)
    assert code == 0 and SECRET_MARK not in out + err
    root = tmp_path
    assert all(SECRET_MARK not in path.read_text("utf-8", errors="ignore") for path in root.rglob("*") if path.is_file() and path != good
               and path != source)


def test_a_ledger_without_a_folder_and_with_unclassified_is_an_error_naming_the_option(tmp_path: Path):
    source = _ledger(tmp_path / "ledger.csv", [_row("sw2", "198.51.100.5", platform="linux")])
    code, out, _ = run(["devices", "import", str(source), "--dry-run"], tmp_path / "data")
    assert code == 2 and "ledger_group" in out and "--folder" in out


def test_the_help_says_csv_and_the_ledger_and_no_new_argument_was_added():
    parser = build_parser()
    action = next(a for a in parser._subparsers._group_actions if a.choices and "devices" in a.choices)  # noqa: SLF001
    devices = action.choices["devices"]
    sub = next(a for a in devices._subparsers._group_actions if a.choices and "import" in a.choices)  # noqa: SLF001
    importer = sub.choices["import"]
    listing = "".join(devices.format_help().split())  # 折り返しの空白を除く。 「devices」の説明に並ぶ、import の1行の説明
    assert "CSV" in listing and "UnisonPilotの台帳のCSVも読める" in listing
    assert "UnisonPilot" in importer.format_help() and ".csv" in importer.format_help()
    options = sorted(opt for a in importer._actions for opt in a.option_strings)  # noqa: SLF001
    assert options == ["--dry-run", "--folder", "--help", "--json", "-h"]
