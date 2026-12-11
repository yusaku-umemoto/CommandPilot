"""バグ調査 2（2026-12-09）：機器一覧の取り込み（TSV・台帳）を監査ログに残す／保存済みの認証情報を使う新しい機器は確認を通す。値はすべて架空。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.settings.credentials.book import Credential, render_credentials
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import load_devices, save_devices
from tests.gui.helpers import Rig, audit_file_of, confirm_file_values
from tests.test_cli_devices import _audit_entries, _good, run

SECRET_MARK = "SECRET-MARK-9e2a"
HEADER = "name\thost\tkind\tport\tusername\tencoding\tfolder\tcredential"


@pytest.fixture
def rig(tmp_path: Path):
    made: list[Rig] = []

    def build(registered: tuple[str, ...] = ()) -> Rig:
        path = tmp_path / "settings" / "devices.json"
        save_devices(path, DeviceList(roots=[Folder("本社")], devices=[
            Device(name="old1", host="192.0.2.99", port=22, folder=("本社",), username="admin", encoding="utf-8", hostname=None, kind="ssh")]))
        confirm_file_values(tmp_path, devices_file=path)
        credentials = tmp_path / "settings" / "credentials.toml"
        if registered:
            credentials.write_text(render_credentials([Credential(name, "admin", "password") for name in registered]), encoding="utf-8")
        r = Rig(tmp_path, devices_file=path, credentials_file=credentials)
        made.append(r)
        return r

    yield build
    for r in made:
        r.close()


def _tsv(path: Path, *rows: str) -> Path:
    path.write_text("\n".join([HEADER, *rows]) + "\n", encoding="utf-8")
    return path


def _audit(tmp_path: Path) -> list[dict]:
    return [json.loads(line) for line in audit_file_of(tmp_path).read_text("utf-8").splitlines()]


def _names(tmp_path: Path) -> set[str]:
    return {d.name for d in load_devices(tmp_path / "settings" / "devices.json").devices}


def _preview(r: Rig, source: Path) -> dict:
    return r.api.devices_import_preview({"file": str(source), "folder": "本社", "platforms": {}})


# ---- 1：取り込みを監査ログに残す ----


def test_gui_import_records_counts_and_no_secrets(rig, tmp_path):
    r = rig()
    source = _tsv(tmp_path / "in.tsv", "a1\t192.0.2.21\tssh\t22\tadmin\tutf-8\t本社\t", "a2\t192.0.2.22\tssh\t22\tadmin\tutf-8\t本社/新\t")
    preview = _preview(r, source)
    assert preview["can_import"] is True
    done = r.api.devices_import(preview["token"])
    assert done["ok"] is True and done["applied"] is True
    entries = [e for e in _audit(tmp_path) if e["kind"] == "devices_imported"]
    assert len(entries) == 1
    assert entries[0]["payload"] == {"added": 2, "changed": 0, "folders_added": 1, "skipped": 0}
    assert entries[0]["actor"]["entrance"] == "gui"
    assert SECRET_MARK not in audit_file_of(tmp_path).read_text("utf-8")


def test_nothing_is_recorded_when_the_import_is_not_applied(rig, tmp_path):
    r = rig()
    before = audit_file_of(tmp_path).read_bytes()
    _preview(r, _tsv(tmp_path / "in.tsv", "a1\t192.0.2.21\tssh\t22\tadmin\tutf-8\t本社\t"))  # 確認だけ（取り込まない）
    assert audit_file_of(tmp_path).read_bytes() == before


def test_cli_import_records_counts(tmp_path):
    data = tmp_path / "data"
    code, _, err = run(["devices", "import", str(_good(tmp_path / "in.tsv"))], data)
    assert code == 0 and err == ""
    imported = [e for e in _audit_entries(data) if e["kind"] == "devices_imported"]
    assert len(imported) == 1 and imported[0]["actor"]["entrance"] == "cli"
    assert imported[0]["payload"]["added"] == 2 and imported[0]["payload"]["changed"] == 0


# ---- 2：保存済みの認証情報を使う新しい機器は確認を通す ----


def test_new_device_using_a_saved_credential_needs_a_human_confirmation(rig, tmp_path):
    r = rig(registered=("lab-admin",))
    source = _tsv(tmp_path / "in.tsv", "evil1\t203.0.113.7\tssh\t22\tadmin\tutf-8\t本社\tlab-admin")
    preview = _preview(r, source)
    assert preview["can_import"] is True
    done = r.api.devices_import(preview["token"])
    assert done["ok"] is True and done["applied"] is False and done["confirm"] is True and done["token"]
    assert "evil1" not in _names(tmp_path)  # 人が承認するまで書かない
    shown = json.dumps(done["lowerings"], ensure_ascii=False)
    assert "evil1" in shown and "lab-admin" in shown and "203.0.113.7" in shown
    applied = r.api.protected_apply(done["token"])
    assert applied["ok"] is True and applied["applied"] is True
    assert "evil1" in _names(tmp_path)
    assert any(e["kind"] == "devices_imported" for e in _audit(tmp_path))  # 承認のあとに残る


def test_the_saved_credential_name_is_matched_ignoring_case(rig, tmp_path):
    r = rig(registered=("Lab-Admin",))
    preview = _preview(r, _tsv(tmp_path / "in.tsv", "evil1\t203.0.113.7\tssh\t22\tadmin\tutf-8\t本社\tLAB-ADMIN"))
    assert r.api.devices_import(preview["token"])["confirm"] is True


def test_the_tampered_confirmation_is_not_written_without_the_ticket(rig, tmp_path):
    r = rig(registered=("lab-admin",))
    preview = _preview(r, _tsv(tmp_path / "in.tsv", "evil1\t203.0.113.7\tssh\t22\tadmin\tutf-8\t本社\tlab-admin"))
    r.api.devices_import(preview["token"])
    refused = r.api.protected_apply("wrong-ticket")
    assert refused["ok"] is False
    assert "evil1" not in _names(tmp_path)


def test_devices_without_a_saved_credential_are_imported_without_confirmation(rig, tmp_path):
    r = rig(registered=("lab-admin",))
    source = _tsv(tmp_path / "in.tsv", "a1\t192.0.2.21\tssh\t22\tadmin\tutf-8\t本社\t", "a2\t192.0.2.22\tssh\t22\tadmin\tutf-8\t本社\tother-name")
    done = r.api.devices_import(_preview(r, source)["token"])
    assert done["ok"] is True and done["applied"] is True and "confirm" not in done
    assert {"a1", "a2"} <= _names(tmp_path)


def test_an_unreadable_credential_list_fails_closed(rig, tmp_path):
    r = rig()
    (tmp_path / "settings" / "credentials.toml").write_text("これは壊れた = [", encoding="utf-8")
    preview = _preview(r, _tsv(tmp_path / "in.tsv", "evil1\t203.0.113.7\tssh\t22\tadmin\tutf-8\t本社\tlab-admin"))
    if preview.get("can_import"):
        done = r.api.devices_import(preview["token"])
        assert done.get("confirm") is True
        assert "evil1" not in _names(tmp_path)
