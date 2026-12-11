"""バグ調査で見つかった、設定の取り込み・資格情報・保護された設定の穴の回帰テスト。値はすべて架空。keyring はメモリ。"""

from __future__ import annotations

import json
import os
import sys
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.cli import render_config
from commandpilot.safety.audit import AuditLog
from commandpilot.safety.protected import change, history, values
from commandpilot.safety.transfer import importing
from commandpilot.safety.transfer.common import TransferError, read_limited
from commandpilot.safety.transfer.exporting import export_config
from commandpilot.safety.transfer.filewrite import write_new_file
from commandpilot.settings.credentials.book import (
    Credential,
    CredentialBook,
    CredentialsInputError,
    check_key_file_path,
    check_secret,
    check_username,
    credentials_lock,
    load_credentials,
    save_credentials,
)
from commandpilot.settings.credentials.errors import SecretValueRejected
from commandpilot.settings.credentials.store import EMPTY_PASSWORD_MARK
from commandpilot.settings.devices.model import DeviceList
from commandpilot.settings.devices.store import load_devices
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from tests.protected_support import make_device
from tests.transfer_support import FAST_KDF, LOGIN_SECRET, NOW, PASSPHRASE, Home


@pytest.fixture
def source(tmp_path: Path) -> Home:
    return Home(tmp_path / "a").fill()


@pytest.fixture
def target(tmp_path: Path) -> Home:
    return Home(tmp_path / "b")


def export(home: Home, kinds=bundles.DEFAULT_KINDS, passphrase: str | None = PASSPHRASE, name: str = "out.cpconf") -> Path:
    return export_config(home.paths, home.root / name, kinds, passphrase, audit=home.audit("gui"), store=home.store, now=NOW,
                         kdf=FAST_KDF).path


def apply(home: Home, prepared, *, confirmed: bool = True) -> importing.ImportOutcome:
    return importing.apply_import(home.paths, prepared, audit=home.audit("cli"), store=home.store, confirmed=confirmed, now=NOW)


def _retarget(home: Home, name: str, **changes) -> None:
    devices = load_devices(home.paths.devices_file)
    devices = DeviceList(roots=devices.roots, devices=[replace(d, **changes) if d.name == name else d for d in devices.devices])
    home.world.write_devices(devices)


# ---- 1. 既存の機器の接続先を差し替える取り込みは、確認が要る ----
@pytest.mark.parametrize("changes", [
    {"host": "203.0.113.66"},
    {"port": 2222},
    {"jump_hosts": ("hq1",)},
    {"credential": "key-cred"},
])
def test_retargeting_an_existing_device_with_a_credential_needs_the_confirmation(source: Home, target: Home, changes):
    target.fill()
    apply(target, importing.prepare_import(target.paths, export(source), PASSPHRASE))  # 同じ構成にそろえる
    assert not importing.prepare_import(target.paths, export(source, name="same.cpconf"), PASSPHRASE).needs_confirm
    _retarget(source, "core1", **changes)
    source.world.confirm_everything()
    prepared = importing.prepare_import(target.paths, export(source, name="moved.cpconf"), PASSPHRASE)
    assert prepared.needs_confirm
    confirm = prepared.preview.confirm
    assert [t["device"] for t in confirm["targets"]] == ["core1"] and confirm["target_warning"]
    assert "接続先" in confirm["lowerings"][0]["title"] and "core1" in confirm["lowerings"][0]["notes"][0]
    # 今の CLI の確認の文にも、そのまま出る
    assert "接続先が変わる機器" in render_config.render_confirm(prepared.preview)
    before = target.snapshot()
    with pytest.raises(TransferError) as caught:
        apply(target, prepared, confirmed=False)
    assert caught.value.code == "confirm_required" and target.snapshot() == before
    apply(target, prepared, confirmed=True)
    assert target.store.get("cred/lab-cred/login") == LOGIN_SECRET  # 確かめたあとは今までどおり


def test_retargeting_a_device_without_a_credential_asks_nothing_extra(source: Home, target: Home):
    target.fill()
    apply(target, importing.prepare_import(target.paths, export(source), PASSPHRASE))
    _retarget(source, "hq1", host="203.0.113.77")  # 資格情報がひも付かない機器
    source.world.confirm_everything()
    prepared = importing.prepare_import(target.paths, export(source, name="moved.cpconf"), PASSPHRASE)
    assert prepared.preview.confirm["targets"] == [] and not prepared.needs_confirm


# ---- 2. 対になっていないサロゲート ----
@pytest.mark.parametrize("check", [check_username, check_key_file_path])
def test_lone_surrogates_are_refused_by_the_credential_checks(check):
    with pytest.raises(CredentialsInputError):
        check("u\ud800")


def test_lone_surrogates_and_the_empty_mark_are_refused_as_secrets():
    with pytest.raises(SecretValueRejected) as caught:
        check_secret("p\udfff")
    assert "forbidden_char" in caught.value.errors
    with pytest.raises(SecretValueRejected) as caught:
        check_secret(EMPTY_PASSWORD_MARK)
    assert caught.value.errors == ("reserved",)


def _plain_with(home: Home, tmp_path: Path, edit) -> Path:
    raw = json.loads(export(home, bundles.ALL_KINDS, None, name="plain.cpconf").read_text("utf-8"))
    edit(raw["data"])
    path = tmp_path / "bad.cpconf"
    path.write_text(json.dumps(raw, ensure_ascii=True), "ascii")  # \ud800 のまま書ける形
    return path


@pytest.mark.parametrize("where", ["username", "password", "host"])
def test_a_file_with_a_lone_surrogate_is_refused_before_anything_changes(source: Home, target: Home, tmp_path: Path, where: str):
    target.fill()

    def edit(data: dict) -> None:
        if where == "username":
            data["credentials"][0]["username"] = "u\ud800"
        elif where == "password":
            data["passwords"]["lab-cred"]["login"] = "p\ud800"
        else:
            data["devices"]["devices"][0]["host"] = "h\ud800"

    file = _plain_with(source, tmp_path, edit)
    before = target.snapshot()
    with pytest.raises(TransferError) as caught:
        importing.prepare_import(target.paths, file, None)
    assert caught.value.code == "invalid_file" and target.snapshot() == before


def test_a_bad_value_that_slips_past_reading_still_changes_nothing(source: Home, target: Home):
    target.fill()
    prepared = importing.prepare_import(target.paths, export(source, bundles.ALL_KINDS), PASSPHRASE)
    bad = replace(prepared.bundle, passwords={**(prepared.bundle.passwords or {}), "lab-cred": {"login": "p\ud800", "ssh_key_passphrase": None, "enable": None}})
    prepared = replace(prepared, bundle=bad)
    before = target.snapshot()
    with pytest.raises(TransferError) as caught:
        apply(target, prepared)
    assert caught.value.code == "invalid_file" and target.snapshot() == before


def test_an_unexpected_error_midway_reports_progress_and_the_backup(source: Home, target: Home, monkeypatch):
    target.fill()
    prepared = importing.prepare_import(target.paths, export(source, bundles.ALL_KINDS), PASSPHRASE)

    def boom(*_args, **_kw):
        raise RuntimeError("secret-looking text Fake-Do-Not-Show")

    monkeypatch.setattr(importing, "save_commands", boom)
    with pytest.raises(TransferError) as caught:
        apply(target, prepared)
    assert caught.value.code == "write_error" and caught.value.backup
    assert "ここまで変わったところ" in caught.value.message and "RuntimeError" in caught.value.message
    assert "Fake-Do-Not-Show" not in caught.value.message


def test_passphrases_with_lone_surrogates_do_not_crash():
    with pytest.raises(cpconf.CpconfError) as caught:
        cpconf.check_new_passphrase("abcdefgh\ud800")
    assert caught.value.code == "passphrase_invalid"
    data = cpconf.encode({"schema_version": 1, "contents": ["commands"], "commands": []}, PASSPHRASE, app_version="0.0.1",
                         now=NOW, kdf=FAST_KDF)
    with pytest.raises(cpconf.CpconfError) as caught:
        cpconf.decode(data, "abcdefgh\ud800")
    assert caught.value.code == "wrong_passphrase"


# ---- 3. 通常のファイルでないものは読まない ----
@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="名前付きパイプが無い OS")
def test_reading_a_fifo_is_refused_without_waiting(tmp_path: Path):
    fifo = tmp_path / "pipe.cpconf"
    os.mkfifo(fifo)
    with pytest.raises(TransferError) as caught:
        read_limited(fifo)
    assert caught.value.code == "read_error"


def test_reading_a_folder_is_refused(tmp_path: Path):
    with pytest.raises(TransferError) as caught:
        read_limited(tmp_path)
    assert caught.value.code == "read_error"


# ---- 4. シンボリックリンクは残し、リンクの先へ書く ----
@pytest.mark.skipif(sys.platform == "win32", reason="シンボリックリンクに権限が要る")
def test_writing_through_a_symlink_keeps_the_link(tmp_path: Path):
    real = tmp_path / "real" / "out.cpconf"
    real.parent.mkdir()
    real.write_bytes(b"old")
    link = tmp_path / "link.cpconf"
    link.symlink_to(real)
    write_new_file(link, b"new")
    assert link.is_symlink() and real.read_bytes() == b"new"


@pytest.mark.skipif(sys.platform == "win32", reason="シンボリックリンクに権限が要る")
def test_saving_credentials_through_a_symlink_keeps_the_link(tmp_path: Path):
    real = tmp_path / "elsewhere" / "credentials.toml"
    real.parent.mkdir()
    save_credentials(real, ())
    link = tmp_path / "settings" / "credentials.toml"
    link.parent.mkdir()
    link.symlink_to(real)
    save_credentials(link, (Credential("lab-cred", "admin", "password"),))
    assert link.is_symlink() and [c.name for c in load_credentials(real)] == ["lab-cred"]


# ---- 5. 計画のあとに保存した値（監査ログ）が変わったら断る ----
def test_apply_plan_refuses_when_the_saved_values_changed(source: Home):
    paths = source.paths.protected
    place = values.folder_place(("大阪",))
    plan = change.plan_change(paths, [change.SettingChange(place, values.F_AUTO_ACCEPT, False)])
    # 関係ない記録（書き出し）では古くならない
    AuditLog(paths.audit_file, entrance="gui").record("config_exported", file="x.cpconf", contents=["devices"], encrypted=False)
    other = change.plan_change(paths, [change.SettingChange(place, values.F_AUTO_ACCEPT, False)])
    # 別の窓が保存した値を変えた（ファイルは変えずに、記録だけ）
    AuditLog(paths.audit_file, entrance="gui").record("protected_setting_changed", place=values.folder_place(("東京",)),
                                                      setting="must_approve.dangerous", before=False, after=True)
    with pytest.raises(change.ChangeError) as caught:
        change.apply_plan(paths, plan, source.audit("gui"))
    assert caught.value.code == "stale"
    del other


def test_apply_plan_still_works_after_unrelated_audit_records(source: Home):
    paths = source.paths.protected
    plan = change.plan_change(paths, [change.SettingChange(values.folder_place(("大阪",)), values.F_AUTO_ACCEPT, False)])
    AuditLog(paths.audit_file, entrance="gui").record("config_exported", file="x.cpconf", contents=["devices"], encrypted=False)
    applied = change.apply_plan(paths, plan, source.audit("gui"))
    assert applied.devices_written


# ---- 7. 機器の欄の綴りが一覧と違っても、一覧の綴りで保管庫を引く ----
def test_secrets_are_read_with_the_list_spelling(source: Home):
    book = CredentialBook(source.credentials_file, source.paths.devices_file, source.store)
    assert book.read_secret("LAB-CRED", "login") == LOGIN_SECRET
    devices = DeviceList(devices=[make_device("core1", (), credential="LAB-CRED"), make_device("hop", (), credential="lab-cred")])
    device = replace(devices.devices[0], jump_hosts=())
    assert LOGIN_SECRET in book.known_secrets_for_device(devices, device)


# ---- 8. credentials.toml の読み→直し→書きは順番に ----
def test_concurrent_adds_keep_every_credential(tmp_path: Path, source: Home):
    file = tmp_path / "settings" / "credentials.toml"
    file.parent.mkdir()
    book = CredentialBook(file, None, source.store)
    errors: list[BaseException] = []

    def add(index: int) -> None:
        try:
            book.add(f"c{index}", "admin", "key_file", None, key_file="~/keys/id")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=add, args=(i,)) for i in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors and sorted(c.name for c in load_credentials(file)) == sorted(f"c{i}" for i in range(12))
    with credentials_lock(file), credentials_lock(file):  # 入れ子にしてよい
        pass


# ---- 9. 監査ログの読み直しは、中身が同じなら前の結果を使う（確かめは弱めない） ----
def test_read_saved_cache_returns_copies_and_sees_tampering(source: Home):
    audit_file = source.paths.audit_file
    first = history.read_saved(audit_file)
    assert first.recorded and not first.problem
    first.recorded.clear()
    assert history.read_saved(audit_file).recorded  # 返した表を直しても、覚えた結果は変わらない
    lines = audit_file.read_bytes().split(b"\n")
    lines[0] = lines[0].replace(b'"seq":"1"', b'"seq":"9"')  # 同じ長さの書き換え
    audit_file.write_bytes(b"\n".join(lines))
    assert history.read_saved(audit_file).problem == history.CHAIN_BROKEN_TEXT
