"""画面の口で確かめる、機器一覧の取り込み（REQ-78）：ファイルを選ぶ窓・取り込みの確認・取り込み。口の関数を直接呼ぶ。値はすべて架空。"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pytest

from commandpilot.gui.bridge import PUBLIC_NAMES
from commandpilot.settings.credentials.book import Credential, render_credentials
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import load_devices, save_devices
from tests.gui.helpers import Rig, audit_file_of, confirm_file_values

HEADER = [
    "device_id", "hostname", "mgmt_ip", "port", "method", "platform", "model", "os_version", "serial", "credential_ref",
    "ledger_group", "console_host", "console_port", "console_method", "console_credential_ref", "serial_device", "baud",
    "jump_host", "jump_credential_ref", "depends_on", "redundancy_group", "tags", "legacy_ssh", "newline", "password",
]
SECRET_MARK = "SECRET-MARK-5c1d"


def _row(device_id: str, ip: str, **values: str) -> dict[str, str]:
    row = dict.fromkeys(HEADER, "")
    row.update(device_id=device_id, mgmt_ip=ip, method="ssh", platform="cisco_ios", ledger_group="unclassified", password=SECRET_MARK)
    row.update(values)
    return row


def _ledger(path: Path, rows: list[dict[str, str]]) -> Path:
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(HEADER)
    for row in rows:
        writer.writerow([row.get(key, "") for key in HEADER])
    path.write_bytes(b"\xef\xbb\xbf" + out.getvalue().encode("utf-8"))
    return path


def _standard(tmp_path: Path) -> Path:
    return _ledger(tmp_path / "ledger.csv", [
        _row("core1", "192.0.2.10", credential_ref="lab-admin", ledger_group="tokyo"),
        _row("con1", "192.0.2.11", method="console"),
        _row("unk1", "192.0.2.13", platform="junos", ledger_group="tokyo"),
        _row("sw2", "198.51.100.5", platform="linux"),
    ])


@pytest.fixture
def rig(tmp_path: Path):
    made: list[Rig] = []

    def build(**options) -> Rig:
        path = tmp_path / "settings" / "devices.json"
        save_devices(path, DeviceList(roots=[Folder("本社")], devices=[
            Device(name="old1", host="192.0.2.99", port=22, folder=("本社",), username="admin", encoding="utf-8", hostname=None, kind="ssh")]))
        confirm_file_values(tmp_path, devices_file=path)
        options.setdefault("devices_file", path)
        options.setdefault("credentials_file", tmp_path / "settings" / "credentials.toml")  # まだ無い一覧（登録なし）
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield build
    for r in made:
        r.close()


def _devices(tmp_path: Path) -> DeviceList:
    return load_devices(tmp_path / "settings" / "devices.json")


def _audit(tmp_path: Path) -> list[dict]:
    path = audit_file_of(tmp_path)
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()] if path.exists() else []


def _request(source: Path, folder: str = "本社", **extra) -> dict:
    return {"file": str(source), "folder": folder, "platforms": {}, **extra}


def test_the_three_new_names_are_public_and_nothing_else_leaks():
    assert {"devices_import_choose_file", "devices_import_preview", "devices_import"} <= set(PUBLIC_NAMES)
    assert len(PUBLIC_NAMES) == 138 and len(set(PUBLIC_NAMES)) == 138


def test_preview_then_import_writes_devices_json_and_the_audit_log(rig, tmp_path):
    r = rig()
    before = (tmp_path / "settings" / "devices.json").read_bytes()
    audit_before = audit_file_of(tmp_path).read_bytes()
    preview = r.api.devices_import_preview(_request(_standard(tmp_path)))
    assert preview["ok"] is True and preview["ledger"] is True and preview["can_import"] is True and preview["token"]
    assert preview["count"] == 2
    assert [(d["name"], d["folder"], d["kind"], d["host"], d["port"], d["platform"], d["credential"]) for d in preview["add"]] == [
        ("core1", "本社/tokyo", "ssh", "192.0.2.10", 22, "cisco-ios", "lab-admin"),
        ("sw2", "本社", "ssh", "198.51.100.5", 22, "linux", "")]
    assert preview["new_folders"] == ["本社/tokyo"]
    assert {(n["name"], n["reason_code"]) for n in preview["not_imported"]} == {("con1", "console"), ("unk1", "unknown_platform")}
    assert preview["unknown_platform"] == [{"row": 4, "name": "unk1", "platform": "junos", "chosen": ""}]
    assert "hostname" in preview["unused_columns"] and preview["secret_columns"] == ["password"]
    assert [m["name"] for m in preview["missing_credentials"]] == ["lab-admin"] and preview["credentials_checked"] is True
    assert (tmp_path / "settings" / "devices.json").read_bytes() == before  # 確認では何も書かない
    assert audit_file_of(tmp_path).read_bytes() == audit_before  # 監査ログにも書かない

    done = r.api.devices_import(preview["token"])
    assert done["ok"] is True and done["applied"] is True and done["imported"] == 2 and done["folders_created"] == 1
    saved = _devices(tmp_path)
    assert {d.name: d.folder for d in saved.devices} == {"old1": ("本社",), "core1": ("本社", "tokyo"), "sw2": ("本社",)}
    assert saved.chain(("本社", "tokyo")) is not None
    placed = {e["payload"]["device"]: e for e in _audit(tmp_path) if e["kind"] == "device_placed"}
    assert set(placed) == {"old1", "core1", "sw2"}  # old1 は、この試験の前提（画面で確かめた記録）
    assert placed["core1"]["payload"] == {"device": "core1", "folder": "本社/tokyo", "source": "import"}
    assert all(e["actor"]["entrance"] == "gui" for e in placed.values())  # 入口は画面。出どころは import


def test_the_ticket_can_be_used_only_once_and_a_wrong_ticket_writes_nothing(rig, tmp_path):
    r = rig()
    source = _standard(tmp_path)
    token = r.api.devices_import_preview(_request(source))["token"]
    before = (tmp_path / "settings" / "devices.json").read_bytes()
    wrong = r.api.devices_import("not-the-ticket")
    assert wrong["ok"] is False and wrong["code"] == "plan_invalid"
    assert (tmp_path / "settings" / "devices.json").read_bytes() == before
    assert r.api.devices_import(token)["ok"] is True  # 間違った札は、確認を捨てない
    again = r.api.devices_import(token)
    assert again["ok"] is False and again["code"] == "plan_invalid"
    assert len(_devices(tmp_path).devices) == 3


def test_a_new_preview_discards_the_previous_ticket(rig, tmp_path):
    r = rig()
    first = r.api.devices_import_preview(_request(_standard(tmp_path)))["token"]
    second = r.api.devices_import_preview(_request(_standard(tmp_path)))["token"]
    assert first != second
    assert r.api.devices_import(first)["code"] == "plan_invalid"  # 確認は1つだけ。前の札は使えない
    assert r.api.devices_import(second)["ok"] is True  # 前の札の失敗は、今の確認を捨てない


def test_a_preview_that_fails_discards_the_previous_ticket(rig, tmp_path):
    r = rig()
    token = r.api.devices_import_preview(_request(_standard(tmp_path)))["token"]
    failed = r.api.devices_import_preview(_request(tmp_path / "nothing.csv"))
    assert failed["ok"] is False and failed["code"] == "table_error"
    assert r.api.devices_import(token)["ok"] is False and len(_devices(tmp_path).devices) == 1


def test_a_changed_device_list_after_the_preview_is_refused_and_nothing_is_written(rig, tmp_path):
    r = rig()
    token = r.api.devices_import_preview(_request(_standard(tmp_path)))["token"]
    path = tmp_path / "settings" / "devices.json"
    current = _devices(tmp_path)
    current.devices.append(Device(name="core1", host="192.0.2.77", port=22, folder=("本社",), username="admin", encoding="utf-8",
                                  hostname=None, kind="ssh"))  # 確認のあとに、同じ名前の機器が足された
    save_devices(path, current)
    before = path.read_bytes()
    result = r.api.devices_import(token)
    assert result["ok"] is False and result["code"] == "stale" and "もう一度取り込みの確認からやり直してください" in result["message"]
    assert path.read_bytes() == before
    assert not [e for e in _audit(tmp_path) if e["kind"] == "device_placed" and e["payload"]["device"] in ("core1", "sw2")]


def test_errors_give_no_ticket_and_the_import_is_refused(rig, tmp_path):
    r = rig()
    source = _ledger(tmp_path / "bad.csv", [_row("a", "192.0.2.1", port="abc"), _row("b", "192.0.2.2")])
    preview = r.api.devices_import_preview(_request(source))
    assert preview["ok"] is True and preview["can_import"] is False and preview["token"] is None
    assert [(e["row"], e["column"]) for e in preview["errors"]] == [(2, "port")]
    assert r.api.devices_import("anything")["ok"] is False
    nothing = r.api.devices_import_preview(_request(_ledger(tmp_path / "con.csv", [_row("c", "192.0.2.3", method="console")])))
    assert nothing["can_import"] is False and nothing["token"] is None and nothing["count"] == 0  # 足すものが無いときも札は出さない
    assert len(_devices(tmp_path).devices) == 1


def test_the_platform_choice_makes_the_unknown_row_come_in_and_only_the_picked_one(rig, tmp_path):
    r = rig()
    source = _standard(tmp_path)
    preview = r.api.devices_import_preview(_request(source, platforms={"4": "linux"}))
    assert preview["count"] == 3 and preview["unknown_platform"][0]["chosen"] == "linux"
    assert [d["name"] for d in preview["add"]] == ["core1", "unk1", "sw2"]
    assert {n["name"] for n in preview["not_imported"]} == {"con1"}
    assert r.api.devices_import(preview["token"])["imported"] == 3
    assert _devices(tmp_path).find_device("unk1").platform == "linux"
    other = r.api.devices_import_preview(_request(_ledger(tmp_path / "again.csv", [_row("x", "192.0.2.50", platform="foo")]),
                                                   platforms={"2": "cisco-ios"}))
    assert other["add"][0]["platform"] == "cisco-ios"
    assert r.api.devices_import_preview(_request(source, platforms={"4": "windows"}))["ok"] is False  # 選べない機種は入力の誤り


def test_the_password_column_value_is_in_no_return_value_and_no_file(rig, tmp_path):
    r = rig()
    source = _standard(tmp_path)
    preview = r.api.devices_import_preview(_request(source))
    done = r.api.devices_import(preview["token"])
    assert SECRET_MARK not in json.dumps(preview, ensure_ascii=False) + json.dumps(done, ensure_ascii=False)
    for path in tmp_path.rglob("*"):
        if path.is_file() and path != source:
            assert SECRET_MARK not in path.read_text("utf-8", errors="ignore"), path
    held = r.api._device_import._held
    assert held is None or SECRET_MARK not in repr(held)  # メモリに持つ確認待ちにも無い
    again = r.api.devices_import_preview(_request(source))
    assert SECRET_MARK not in repr(r.api._device_import._held) and again["ok"]


def test_missing_credentials_are_checked_against_the_credential_list(rig, tmp_path):
    credentials = tmp_path / "settings" / "credentials.toml"
    r = rig(credentials_file=credentials)
    credentials.write_text(render_credentials([Credential("lab-admin", "admin", "password")]), encoding="utf-8")
    preview = r.api.devices_import_preview(_request(_standard(tmp_path)))
    assert preview["credentials_checked"] is True and preview["missing_credentials"] == []
    other = r.api.devices_import_preview(_request(_ledger(tmp_path / "o.csv", [_row("z", "192.0.2.60", credential_ref="nobody")])))
    assert [m["name"] for m in other["missing_credentials"]] == ["nobody"] and other["can_import"] is True  # 足りなくても取り込める


def test_the_commandpilot_form_can_be_imported_from_the_screen_too(rig, tmp_path):
    r = rig()
    source = tmp_path / "plain.csv"
    source.write_bytes("名前,ホスト,方式,ポート,フォルダ\r\nswx,192.0.2.70,telnet,,本社\r\n".encode("utf-8"))
    preview = r.api.devices_import_preview(_request(source, folder=""))
    assert preview["ledger"] is False and preview["can_import"] is True and preview["add"][0]["port"] == 23
    assert r.api.devices_import(preview["token"])["imported"] == 1
    placed = [e for e in _audit(tmp_path) if e["kind"] == "device_placed"]
    assert placed[-1]["payload"]["source"] == "import"


def test_the_destination_decides_the_unclassified_rows(rig, tmp_path):
    r = rig()
    source = _ledger(tmp_path / "u.csv", [_row("u1", "192.0.2.80")])
    top = r.api.devices_import_preview(_request(source, folder=""))
    assert top["can_import"] is False and "機器一覧の登録先フォルダ" in top["errors"][0]["message"] and "--folder" not in top["errors"][0]["message"]
    inside = r.api.devices_import_preview(_request(source, folder="本社/新規"))
    assert inside["add"][0]["folder"] == "本社/新規" and inside["new_folders"] == ["本社/新規"]


def test_a_changed_plan_is_refused_after_a_credentials_less_edit_but_an_identical_one_goes_through(rig, tmp_path):
    r = rig()
    token = r.api.devices_import_preview(_request(_standard(tmp_path)))["token"]
    path = tmp_path / "settings" / "devices.json"
    current = _devices(tmp_path)
    current.devices.append(Device(name="unrelated", host="192.0.2.88", port=22, folder=("本社",), username="admin", encoding="utf-8",
                                  hostname=None, kind="ssh"))  # 取り込む機器に関係の無い変更
    save_devices(path, current)
    assert r.api.devices_import(token)["ok"] is True  # 足す機器と作るフォルダが同じなら、書ける


def test_the_file_dialog_returns_the_path_and_reports_when_it_cannot_open(rig, tmp_path):
    chosen: list[str] = []

    def chooser(current: str) -> str | None:
        chosen.append(current)
        return "/x/ledger.csv"

    r = rig(table_chooser=chooser)
    assert r.api.devices_import_choose_file("/old/path.csv") == {"ok": True, "path": "/x/ledger.csv"} and chosen == ["/old/path.csv"]
    none = rig(table_chooser=lambda current: None)
    assert none.api.devices_import_choose_file("") == {"ok": True, "path": None}
    absent = rig()
    result = absent.api.devices_import_choose_file("")
    assert result["ok"] is False and result["code"] == "unavailable" and "パスを直接入力してください" in result["message"]

    def broken(current: str) -> str | None:
        raise RuntimeError("no window")

    failed = rig(table_chooser=broken).api.devices_import_choose_file("")
    assert failed["ok"] is False and failed["code"] == "unavailable" and "パスを直接入力してください" in failed["message"]
    assert r.api.devices_import_choose_file(123)["code"] == "invalid_input"


@pytest.mark.parametrize("request_", [None, "x", [], {}, {"file": ""}, {"file": 3}, {"file": "a.csv", "folder": 3},
                                      {"file": "a.csv", "platforms": []}, {"file": "a.csv", "platforms": {"x": "linux"}},
                                      {"file": "a.csv", "platforms": {"2": 5}}, {"file": "a.csv", "platforms": {"2": "windows"}}])
def test_a_wrongly_shaped_request_is_refused(rig, request_):
    result = rig().api.devices_import_preview(request_)
    assert result["ok"] is False and result["code"] == "invalid_input"


@pytest.mark.parametrize("token", [None, 5, [], {}])
def test_a_wrongly_shaped_ticket_is_refused(rig, token):
    result = rig().api.devices_import(token)
    assert result["ok"] is False and result["code"] == "invalid_input"


def test_a_missing_file_and_an_unreadable_table_are_reported_without_writing(rig, tmp_path):
    r = rig()
    missing = r.api.devices_import_preview(_request(tmp_path / "missing.csv"))
    assert missing["ok"] is False and missing["code"] == "table_error"
    broken = tmp_path / "broken.csv"
    broken.write_bytes(b'device_id,mgmt_ip\r\n"a"x,192.0.2.1\r\n')
    result = r.api.devices_import_preview(_request(broken))
    assert result["ok"] is False and "CSV として読めません" in result["message"]
    assert len(_devices(tmp_path).devices) == 1
