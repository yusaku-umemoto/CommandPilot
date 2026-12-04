"""設定の取り込み（REQ-32。ADR-0028 決定3）。値はすべて架空。keyring はメモリ。書き出した別のパソコン（``Home``）に取り込んで、同じ構成に戻ることを確かめる。"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.safety.protected import guard
from commandpilot.safety.transfer import importing
from commandpilot.safety.transfer.common import TransferError
from commandpilot.safety.transfer.exporting import export_config
from commandpilot.settings.credentials.book import Credential, load_credentials, save_credentials
from commandpilot.settings.devices import model, serial_folder
from commandpilot.settings.devices.store import load_devices
from commandpilot.settings.registered.model import RegisteredCommand
from commandpilot.settings.registered.store import load_commands, save_commands
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from commandpilot.terminal.known_hosts import load_known_hosts
from tests.protected_support import make_device
from tests.transfer_support import (
    ENABLE_SECRET,
    FAST_KDF,
    LOGIN_SECRET,
    NOW,
    PASSPHRASE,
    PHRASE_SECRET,
    Home,
    make_record,
)


@pytest.fixture
def source(tmp_path: Path) -> Home:
    return Home(tmp_path / "a").fill()


@pytest.fixture
def target(tmp_path: Path) -> Home:
    return Home(tmp_path / "b")


def export(home: Home, kinds=bundles.DEFAULT_KINDS, passphrase: str | None = PASSPHRASE, name: str = "out.cpconf") -> Path:
    result = export_config(home.paths, home.root / name, kinds, passphrase, audit=home.audit("gui"), store=home.store, now=NOW,
                           kdf=FAST_KDF)
    return result.path


def prepare(home: Home, file: Path, passphrase: str | None = PASSPHRASE) -> importing.PreparedImport:
    return importing.prepare_import(home.paths, file, passphrase)


def apply(home: Home, prepared, *, confirmed: bool = True, entrance: str = "cli") -> importing.ImportOutcome:
    return importing.apply_import(home.paths, prepared, audit=home.audit(entrance), store=home.store, confirmed=confirmed, now=NOW)


def import_all(home: Home, file: Path, **kw) -> importing.ImportOutcome:
    return apply(home, prepare(home, file), **kw)


# ---- 同じ構成に戻る ----
def test_importing_what_was_exported_restores_the_same_setup(source: Home, target: Home):
    file = export(source, bundles.ALL_KINDS)
    outcome = import_all(target, file)
    # 機器・フォルダの設定・フォルダの登録コマンド・聞く形。書き出した側に無かった「シリアル」フォルダ（REQ-80）は、取り込みの後に作り直される
    assert load_devices(target.paths.devices_file) == serial_folder.with_serial_folder(load_devices(source.paths.devices_file))
    assert load_credentials(target.credentials_file) == load_credentials(source.credentials_file)
    assert target.secrets() == source.secrets() == {
        "cred/lab-cred/login": LOGIN_SECRET, "cred/lab-cred/enable": ENABLE_SECRET, "cred/key-cred/ssh_key_passphrase": PHRASE_SECRET}
    assert load_commands(target.commands_file) == load_commands(source.commands_file)
    assert target.known_hosts() == source.known_hosts()
    assert outcome.steps == ("backup", "devices", "credentials", "commands", "host_keys")
    assert outcome.missing_passwords == () and outcome.host_keys_added == 2 and outcome.host_keys_different == ()


def test_the_effective_safety_values_match_after_the_import(source: Home, target: Home):
    import_all(target, export(source))
    a, b = source.world.effective(), target.world.effective()
    for name in ("core1", "hq1", "osaka1"):
        assert a.device_by_name(name) == b.device_by_name(name), name
    assert b.device_by_name("core1").must_approve_off == ("危険",)  # type: ignore[union-attr]
    assert b.device_by_name("osaka1").host_key_auto_accept is True  # type: ignore[union-attr]
    from commandpilot.safety.protected import detect

    assert detect.find_manual_edits(b) == []  # 取り込んだ値は、確かめた値として記録されている


def test_the_audit_log_records_the_import_and_every_protected_change(source: Home, target: Home):
    outcome = import_all(target, export(source))
    entries = target.world.audit_entries()
    kinds = [e["kind"] for e in entries]
    assert kinds[0] == "config_imported"  # 先に書く
    assert kinds.count("protected_setting_changed") + kinds.count("device_placed") == outcome.protected_items > 0
    assert kinds.count("device_placed") == 3
    imported_keys = [e for e in entries if e["kind"] == "host_key_accepted"]
    assert len(imported_keys) == 2 and all(e["payload"]["source"] == "import" for e in imported_keys)
    assert all(e["actor"]["entrance"] == "cli" for e in entries)
    assert all(e["payload"]["source"] == "import" for e in entries if e["kind"] == "device_placed")
    head = entries[0]["payload"]
    assert head["file"] == "out.cpconf" and head["encrypted"] is True and head["backup"].startswith("config-")
    assert head["contents"] == ["devices", "credentials", "host_keys", "commands"]
    raw = json.dumps(head)
    assert PASSPHRASE not in raw and LOGIN_SECRET not in raw


def test_an_unencrypted_file_imports_the_same_way(source: Home, target: Home):
    file = export(source, passphrase=None)
    assert importing.inspect_file(file).encrypted is False
    prepared = prepare(target, file, None)
    assert prepared.encrypted is False
    apply(target, prepared)
    assert load_devices(target.paths.devices_file) == serial_folder.with_serial_folder(load_devices(source.paths.devices_file))


# ---- 断る：何も変えない ----
def test_a_wrong_passphrase_changes_nothing(source: Home, target: Home):
    file = export(source)
    target.fill()
    before = target.snapshot()
    with pytest.raises(TransferError) as caught:
        prepare(target, file, "fake-wrong-phrase")
    assert caught.value.code == "wrong_passphrase"
    with pytest.raises(TransferError) as missing:
        prepare(target, file, None)
    assert missing.value.code == "passphrase_required"
    assert target.snapshot() == before


@pytest.mark.parametrize("where", ["data", "created", "nonce"])
def test_a_one_character_change_is_refused_and_nothing_changes(source: Home, target: Home, where: str):
    file = export(source)
    document = json.loads(file.read_bytes())
    if where == "created":
        document[where] = document[where].replace(":00:00+", ":00:01+")
    else:
        document[where] = ("B" if document[where][0] != "B" else "C") + document[where][1:]
    file.write_text(json.dumps(document), encoding="utf-8")
    target.fill()
    before = target.snapshot()
    with pytest.raises(TransferError) as caught:
        prepare(target, file)
    assert caught.value.code == "wrong_passphrase"
    assert target.snapshot() == before


@pytest.mark.parametrize("raw", [b"{broken", b"[]", b""])
def test_a_broken_file_is_refused_with_a_reason(source: Home, target: Home, tmp_path: Path, raw: bytes):
    file = tmp_path / "broken.cpconf"
    file.write_bytes(raw)
    with pytest.raises(TransferError) as caught:
        prepare(target, file)
    assert caught.value.code in ("invalid_file", "unsupported") and caught.value.message
    assert not target.paths.devices_file.exists()


def test_a_missing_file_is_refused(target: Home, tmp_path: Path):
    with pytest.raises(TransferError) as caught:
        prepare(target, tmp_path / "nothing.cpconf")
    assert caught.value.code == "read_error"


def test_a_file_with_a_bad_content_is_refused(source: Home, target: Home, tmp_path: Path):
    bad = {"schema_version": 1, "contents": ["devices"], "devices": {"schema_version": "1", "folders": "x", "devices": []}}
    file = tmp_path / "bad.cpconf"
    file.write_bytes(cpconf.encode(bad, PASSPHRASE, app_version="0.0.1", now=NOW, kdf=FAST_KDF))
    with pytest.raises(TransferError) as caught:
        prepare(target, file)
    assert caught.value.code == "invalid_file"
    assert not target.paths.devices_file.exists()


def test_a_broken_current_file_refuses_the_import(source: Home, target: Home):
    file = export(source)
    target.fill()
    target.paths.devices_file.write_text("{broken", encoding="utf-8")
    with pytest.raises(TransferError) as caught:
        prepare(target, file)
    assert caught.value.code == "config_error"


# ---- 見るだけは何も書かない ----
def test_preparing_writes_nothing_and_shows_what_would_change(source: Home, target: Home):
    file = export(source, bundles.ALL_KINDS)
    target.fill()
    target.paths.devices_file.write_bytes(target.paths.devices_file.read_bytes())  # 触る前の印
    before = target.snapshot()
    prepared = prepare(target, file)
    assert target.snapshot() == before
    preview = prepared.preview.as_dict()
    assert preview["file"] == "out.cpconf" and preview["encrypted"] is True and preview["contents"] == list(bundles.ALL_KINDS)
    assert preview["devices"]["unchanged"] == 3 and preview["devices"]["added"] == []
    assert preview["password_count"] == 3
    assert preview["host_keys"]["same"] == 2


def test_the_preview_lists_names_and_counts_and_no_secret(source: Home, target: Home):
    file = export(source, bundles.ALL_KINDS)
    target.world.write_devices(replace(__import__("tests.protected_support", fromlist=["x"]).sample_devices(),
                                       devices=[make_device("old-only", ("大阪",), host="203.0.113.9")]))
    save_credentials(target.credentials_file, (Credential("old-cred", "x", "password", None, False),))
    target.store.set("cred/old-cred/login", "Fake-Old-Secret-5")
    save_commands(target.commands_file, (RegisteredCommand("古い", "show clock\n"),))
    preview = prepare(target, file).preview
    assert preview.devices.added == ("core1", "hq1", "osaka1") and preview.devices.removed == ("old-only",)  # type: ignore[union-attr]
    assert preview.credentials.added == ("key-cred", "lab-cred") and preview.credentials.removed == ("old-cred",)  # type: ignore[union-attr]
    assert preview.commands.added == ("時刻", "版を見る") and preview.commands.removed == ("古い",)  # type: ignore[union-attr]
    assert dict(preview.folder_commands)["東京/本社"].added == ("本社の確認",)
    assert preview.folders.unchanged == 5 and preview.folders.added == ("シリアル",)  # type: ignore[union-attr]  # REQ-80：作り直す「シリアル」フォルダも、正直に「作る」と出る
    text = json.dumps(preview.as_dict(), ensure_ascii=False)
    for secret in (LOGIN_SECRET, ENABLE_SECRET, PHRASE_SECRET, "Fake-Old-Secret-5", PASSPHRASE):
        assert secret not in text
    assert "PreparedImport" in repr(prepare(target, file)) and LOGIN_SECRET not in repr(prepare(target, file))


# ---- 置き換えと控え ----
def test_a_backup_is_made_and_importing_it_restores_the_old_setup(source: Home, target: Home):
    target.fill()
    old_devices = load_devices(target.paths.devices_file)
    old_credentials = load_credentials(target.credentials_file)
    old_commands = load_commands(target.commands_file)
    old_keys = target.known_hosts()
    # 取り込み前の手元を、別の中身に（source と食い違う設定）
    target.world.write_devices(replace(old_devices, devices=old_devices.devices[:1]))
    target.world.confirm_everything()
    save_commands(target.commands_file, (RegisteredCommand("手元だけ", "show clock\n"),))
    file = export(source, bundles.ALL_KINDS)
    outcome = import_all(target, file)
    backups = sorted(target.paths.backup_dir.glob("config-*.cpconf"))
    assert [b.name for b in backups] == [outcome.backup.name] and outcome.backup.name.startswith("config-20261117-090000")
    backup_document = json.loads(outcome.backup.read_bytes())
    assert backup_document["encrypted"] is False and "passwords" not in backup_document["data"]["contents"]
    assert backup_document["data"]["contents"] == ["devices", "credentials", "host_keys", "commands"]
    # 控えを取り込むと、取り込み前の手元に戻る（パスワードは入っていない）
    assert load_commands(target.commands_file) == load_commands(source.commands_file)
    import_all(target, outcome.backup)
    assert [c.name for c in load_commands(target.commands_file)] == ["手元だけ"]
    assert len(load_devices(target.paths.devices_file).devices) == 1
    assert load_credentials(target.credentials_file) == old_credentials
    assert set(target.known_hosts()) >= set(old_keys)
    del old_commands


def test_the_import_replaces_what_was_in_the_file(source: Home, target: Home):
    target.fill()
    target.world.write_devices(replace(load_devices(target.paths.devices_file),
                                       devices=[make_device("extra", ("大阪",), host="203.0.113.7")]))
    target.world.confirm_everything()
    import_all(target, export(source))
    assert [d.name for d in load_devices(target.paths.devices_file).devices] == ["core1", "hq1", "osaka1"]


def test_a_backup_that_cannot_be_written_stops_before_any_change(source: Home, target: Home):
    file = export(source)
    target.fill()
    prepared = prepare(target, file)
    target.paths.backup_dir.parent.mkdir(parents=True, exist_ok=True)
    target.paths.backup_dir.write_text("a file, not a folder", encoding="utf-8")
    before = target.snapshot()
    with pytest.raises(TransferError) as caught:
        apply(target, prepared)
    assert caught.value.code == "backup_failed" and target.snapshot() == before


def test_an_audit_log_that_cannot_be_written_changes_nothing(source: Home, target: Home):
    file = export(source)
    target.fill()
    target.world.write_devices(replace(load_devices(target.paths.devices_file), devices=[]))
    prepared = prepare(target, file)
    target.world.audit_file.write_text(target.world.audit_file.read_text("utf-8") + "garbage\n", encoding="utf-8")
    before = {k: v for k, v in target.snapshot().items() if k != "backups"}
    with pytest.raises(TransferError) as caught:
        apply(target, prepared)
    assert caught.value.code == "audit_error"
    assert {k: v for k, v in target.snapshot().items() if k != "backups"} == before


# ---- 保護された設定 ----
def test_a_change_to_protected_settings_needs_the_confirmation(source: Home, target: Home):
    file = export(source)
    prepared = prepare(target, file)
    assert prepared.needs_confirm
    confirm = prepared.preview.confirm
    assert confirm["items"] and any(item["setting"] == "must_approve.dangerous" for item in confirm["items"])
    before = target.snapshot()
    with pytest.raises(TransferError) as caught:
        apply(target, prepared, confirmed=False)
    assert caught.value.code == "confirm_required" and target.snapshot() == before
    apply(target, prepared, confirmed=True)
    assert any(e["kind"] == "protected_setting_changed" for e in target.world.audit_entries())


def test_importing_the_same_setup_again_asks_for_nothing(source: Home, target: Home):
    import_all(target, export(source))
    again = prepare(target, export(source, name="again.cpconf"))
    assert not again.needs_confirm and again.plan is not None and not again.plan.items and not again.plan.moves
    assert again.preview.host_keys_added == () and again.preview.host_keys_same == 2


def test_raising_a_value_also_asks(source: Home, target: Home):
    import_all(target, export(source))
    devices = load_devices(target.paths.devices_file)
    devices.folder(("大阪",)).host_key_auto_accept = False  # type: ignore[union-attr]
    target.world.write_devices(devices)  # 手元は安全側に直した
    other = export(source, name="o.cpconf")
    prepared = prepare(target, other)
    assert prepared.needs_confirm  # ファイルの値（オン）と保存した値（オン）は同じだが、手元の記録と違う項目は出る
    del prepared


def test_moving_a_device_shows_before_and_after(source: Home, target: Home):
    import_all(target, export(source))
    devices = load_devices(target.paths.devices_file)
    moved = [replace(d, folder=("大阪",)) if d.name == "hq1" else d for d in devices.devices]
    target.world.write_devices(replace(devices, devices=moved))
    target.world.confirm_everything()
    prepared = prepare(target, export(source, name="m.cpconf"))
    assert [m.device for m in prepared.plan.moves] == ["hq1"]  # type: ignore[union-attr]
    assert prepared.needs_confirm and prepared.preview.confirm["moves"][0]["device"] == "hq1"
    apply(target, prepared)
    assert load_devices(target.paths.devices_file).find_device("hq1").folder == ("東京", "本社")  # type: ignore[union-attr]
    assert target.world.effective().device_by_name("hq1") == source.world.effective().device_by_name("hq1")


def test_adding_a_login_prompt_needs_the_confirmation(source: Home, target: Home):
    import_all(target, export(source))
    devices = load_devices(target.paths.devices_file)
    devices.devices = [replace(d, login_prompts=model.LoginPrompts()) if d.name == "osaka1" else d for d in devices.devices]
    target.world.write_devices(devices)
    prepared = prepare(target, export(source, name="p.cpconf"))
    assert [p.device for p in prepared.plan.prompt_adds] == ["osaka1"]  # type: ignore[union-attr]
    assert prepared.preview.confirm["prompts"][0]["device"] == "osaka1" and prepared.preview.confirm["prompt_warning"]


def test_a_removed_folder_forgets_its_old_permission_record(source: Home, target: Home):
    import_all(target, export(source))
    smaller = replace(load_devices(target.paths.devices_file))
    smaller.roots = [r for r in smaller.roots if r.name != "大阪"]
    smaller.devices = [d for d in smaller.devices if d.folder[0] != "大阪"]
    smaller_file = tmp = Home(target.root.parent / "c").fill()
    smaller_file.world.write_devices(smaller)
    smaller_file.world.confirm_everything()
    prepared = prepare(target, export(smaller_file, name="s.cpconf"))
    apply(target, prepared)
    assert target.world.effective().saved.get("folder:大阪", "host_key_auto_accept") == "inherit"
    del tmp


# ---- ホスト鍵 ----
def test_host_keys_are_added_audited_and_different_ones_are_kept(source: Home, target: Home):
    local_same = source.known_hosts()["192.0.2.11:22"]
    different = make_record("198.51.100.5:22", "rsa", "osaka1")  # ファイルの鍵とは別の鍵が手元にある
    only_local = make_record("203.0.113.40:22", device="local-only")
    target.write_known_hosts(different, only_local)
    file = export(source)
    prepared = prepare(target, file)
    assert [h.target for h in prepared.preview.host_keys_added] == ["192.0.2.11:22"]
    assert [(h.target, h.local_fingerprint) for h in prepared.preview.host_keys_different] == [("198.51.100.5:22", different.fingerprint)]
    outcome = apply(target, prepared)
    keys = target.known_hosts()
    assert keys["192.0.2.11:22"] == local_same  # 足した
    assert keys["198.51.100.5:22"]["fingerprint"] == different.fingerprint  # 違う鍵は置き換えない
    assert "203.0.113.40:22" in keys  # 手元だけの記録は消さない
    assert outcome.host_keys_added == 1 and [h.target for h in outcome.host_keys_different] == ["198.51.100.5:22"]
    accepted = [e["payload"] for e in target.world.audit_entries() if e["kind"] == "host_key_accepted"]
    assert [p["target"] for p in accepted] == ["192.0.2.11:22"] and accepted[0]["source"] == "import"
    assert not any(e["kind"] == "host_key_replaced" for e in target.world.audit_entries())


def test_adding_host_keys_needs_the_confirmation_even_without_protected_changes(source: Home, target: Home):
    import_all(target, export(source))
    target.known_hosts_file.unlink()
    again = prepare(target, export(source, name="k.cpconf"))
    assert [h.target for h in again.preview.host_keys_added] == ["192.0.2.11:22", "198.51.100.5:22"] and again.needs_confirm
    with pytest.raises(TransferError):
        apply(target, again, confirmed=False)


def test_a_broken_host_key_file_in_the_import_is_refused(source: Home, target: Home, tmp_path: Path):
    content = bundles.build_content(bundles.Bundle(("host_keys",), host_keys={"schema_version": "1", "hosts": {
        "192.0.2.1:22": {"key_type": "ssh-ed25519", "key_base64": "AAAA", "fingerprint": "SHA256:" + "A" * 43,
                         "accepted_at": "2026-11-17T09:00:00+09:00", "device": None}}}))
    file = tmp_path / "keys.cpconf"
    file.write_bytes(cpconf.encode(content, PASSPHRASE, app_version="0.0.1", now=NOW, kdf=FAST_KDF))
    with pytest.raises(TransferError) as caught:
        prepare(target, file)
    assert caught.value.code == "invalid_file"


# ---- パスワード ----
def test_a_file_without_passwords_reports_the_credentials_without_a_password(source: Home, target: Home):
    outcome = import_all(target, export(source))  # 既定：パスワードは入っていない
    assert target.secrets() == {}
    assert {m.name: m.missing for m in outcome.missing_passwords} == {"lab-cred": ("login", "enable")}  # key-cred はパスワードを使わない
    assert outcome.passwords_unchecked is False


def test_the_password_in_the_vault_is_kept_when_the_credential_is_the_same(source: Home, target: Home):
    target.fill()
    outcome = import_all(target, export(source))  # パスワード無しのファイル。名前・ユーザー名・認証の種類が同じ
    assert target.secrets()["cred/lab-cred/login"] == LOGIN_SECRET
    assert target.secrets()["cred/lab-cred/enable"] == ENABLE_SECRET
    assert outcome.missing_passwords == ()


def test_the_old_password_is_dropped_when_the_username_changes_or_the_credential_is_gone(source: Home, target: Home):
    target.fill()
    save_credentials(target.credentials_file, (Credential("lab-cred", "someone-else", "password", None, True),
                                               Credential("key-cred", "ops", "key_file", "~/keys/id_ed25519", False),
                                               Credential("gone", "x", "password", None, False)))
    target.store.set("cred/gone/login", "Fake-Gone-Secret-4")
    outcome = import_all(target, export(source))
    secrets = target.secrets()
    assert "cred/lab-cred/login" not in secrets and "cred/lab-cred/enable" not in secrets  # 別のユーザー名に古いパスワードを送らない
    assert target.store.get("cred/gone/login") is None  # 一覧から消えた資格情報
    assert secrets["cred/key-cred/ssh_key_passphrase"] == PHRASE_SECRET  # 同じものは残る
    assert [m.name for m in outcome.missing_passwords] == ["lab-cred"]


def test_passwords_in_the_file_replace_the_vault(source: Home, target: Home):
    target.fill()
    target.store.set("cred/lab-cred/login", "Fake-Old-Local-3")
    import_all(target, export(source, bundles.ALL_KINDS))
    assert target.store.get("cred/lab-cred/login") == LOGIN_SECRET


def test_an_empty_password_is_kept_as_an_empty_password(source: Home, target: Home):
    source.store.set_empty("cred/lab-cred/login")
    import_all(target, export(source, bundles.ALL_KINDS))
    assert target.store.get("cred/lab-cred/login") == ""
    assert import_missing(target) == ()


def import_missing(home: Home):
    return importing._missing_passwords(load_credentials(home.credentials_file), home.store)[0]


def test_an_enable_secret_is_dropped_when_the_file_says_there_is_none(source: Home, target: Home):
    target.fill()
    credentials = [replace(c, has_enable=False) if c.name == "lab-cred" else c for c in load_credentials(source.credentials_file)]
    save_credentials(source.credentials_file, credentials)
    import_all(target, export(source))
    assert "cred/lab-cred/enable" not in target.secrets()


# ---- 入っていない種類は変えない ----
def test_kinds_not_in_the_file_are_left_alone(source: Home, target: Home):
    target.fill()
    save_commands(target.commands_file, (RegisteredCommand("手元だけ", "show clock\n"),))
    before = {"commands": target.commands_file.read_bytes(), "credentials": target.credentials_file.read_bytes(),
              "keys": target.known_hosts_file.read_bytes(), "secrets": target.secrets()}
    devices = load_devices(target.paths.devices_file)
    target_device_commands = devices.folder(("東京", "本社")).commands  # type: ignore[union-attr]
    outcome = import_all(target, export(source, kinds=("devices",)))
    assert outcome.steps == ("backup", "devices")
    after = {"commands": target.commands_file.read_bytes(), "credentials": target.credentials_file.read_bytes(),
             "keys": target.known_hosts_file.read_bytes(), "secrets": target.secrets()}
    assert after == before
    # 登録コマンドを入れていないファイルは、フォルダの登録コマンドも手元のまま
    assert load_devices(target.paths.devices_file).folder(("東京", "本社")).commands == target_device_commands  # type: ignore[union-attr]


def test_a_commands_only_file_changes_only_the_global_commands(source: Home, target: Home):
    target.fill()
    before_devices = target.paths.devices_file.read_bytes()
    import_all(target, export(source, kinds=("commands",)))
    assert target.paths.devices_file.read_bytes() == before_devices
    assert [c.name for c in load_commands(target.commands_file)] == ["版を見る", "時刻"]


# ---- 途中の変化・最後 ----
def test_a_file_changed_after_the_preview_is_refused(source: Home, target: Home):
    file = export(source)
    target.fill()
    prepared = prepare(target, file)
    target.world.edit_devices(lambda devices: devices.devices.append(make_device("late", ("大阪",), host="203.0.113.8")))
    before = target.snapshot()
    with pytest.raises(TransferError) as caught:
        apply(target, prepared)
    assert caught.value.code == "stale" and target.snapshot() == before


def test_a_failure_in_the_middle_reports_where_and_the_backup(source: Home, target: Home, monkeypatch):
    file = export(source)
    prepared = prepare(target, file)

    def broken(path, items):
        raise importing.RegisteredFileError("commands.toml: 書けません（テスト）")

    monkeypatch.setattr(importing, "save_commands", broken)
    with pytest.raises(TransferError) as caught:
        apply(target, prepared)
    error = caught.value
    assert error.code == "write_error" and error.progress == ("backup", "devices", "credentials")
    assert "バックアップ" in error.message and error.backup and Path(error.backup).exists()
    assert load_devices(target.paths.devices_file) == serial_folder.with_serial_folder(load_devices(source.paths.devices_file))  # 書けた所は書けている
    assert not target.commands_file.exists()


def test_the_effective_values_are_safe_when_the_devices_file_is_written_but_the_audit_log_was_first(source: Home, target: Home):
    """保護された設定は、監査ログに先に書く：記録の無い値は効かない（取り込み後は記録がある）。"""
    import_all(target, export(source))
    effective = guard.load_effective(target.paths.protected)
    assert effective.saved.problem == ""
    assert effective.saved.get("folder:東京", "must_approve.dangerous") is False


def test_a_looser_value_in_the_file_shows_the_same_example_and_warning_as_the_screen(source: Home, target: Home):
    target.fill()
    target.world.write_devices(__import__("tests.protected_support", fromlist=["x"]).sample_devices())  # 手元は全部「引き継ぐ」（厳しい）
    target.world.confirm_everything()
    prepared = prepare(target, export(source))
    lowerings = prepared.preview.confirm["lowerings"]
    assert any("危険" in item["title"] and item["warning"] and item["examples"] for item in lowerings)
    assert any("自動で受け入れる" in item["title"] and item["warning"] for item in lowerings)
    assert "core1" in "".join(item["devices"] for item in lowerings)


def test_a_folder_login_prompt_in_the_file_needs_the_confirmation_and_is_recorded(source: Home, target: Home):
    prepared = prepare(target, export(source))
    items = {(i.place, i.setting): i for i in prepared.plan.items}  # type: ignore[union-attr]
    assert items[("folder:東京/支社", "login_prompts.username")].after == ["login name:"]
    assert items[("folder:東京/支社", "login_prompts.password")].before == "inherit"
    apply(target, prepared)
    recorded = [e["payload"] for e in target.world.audit_entries() if e["payload"].get("setting") == "login_prompts.password"]
    assert any(p["place"] == "folder:東京/支社" and p["after"] == ["secret word:"] for p in recorded)
    assert load_devices(target.paths.devices_file).folder(("東京", "支社")).login_prompts.password == ("secret word:",)  # type: ignore[union-attr]


def test_a_failure_while_writing_the_credentials_says_the_vault_may_have_changed(source: Home, target: Home, monkeypatch):
    prepared = prepare(target, export(source))

    def broken(paths, bundle, store):
        raise importing.KeyringUnavailable("cred/lab-cred/login", "locked")

    monkeypatch.setattr(importing, "_apply_credentials", broken)
    with pytest.raises(TransferError) as caught:
        apply(target, prepared)
    error = caught.value
    assert error.code == "keyring_unavailable" and error.progress == ("backup", "devices", "credentials")
    assert "認証情報とパスワード（途中まで）" in error.message and "バックアップにはパスワードが入っていない" in error.message
    assert error.backup and Path(error.backup).exists()


def test_a_failure_while_adding_host_keys_says_how_far_it_went(source: Home, target: Home, monkeypatch):
    prepared = prepare(target, export(source))
    monkeypatch.setattr(importing, "add_imported_host_keys", lambda *a, **k: (_ for _ in ()).throw(importing.KnownHostsError("書けません")))
    with pytest.raises(TransferError) as caught:
        apply(target, prepared)
    assert caught.value.progress[-1] == "host_keys" and "SSH ホストキー（known_hosts）（途中まで）" in caught.value.message


def test_the_bundle_repr_does_not_show_the_passwords(source: Home):
    from commandpilot.safety.transfer.common import current_bundle

    bundle, _ = current_bundle(source.paths, bundles.ALL_KINDS, source.store)
    assert bundle.passwords and LOGIN_SECRET not in repr(bundle) and ENABLE_SECRET not in repr(bundle)


def test_too_many_host_keys_in_a_file_are_refused(source: Home, target: Home, monkeypatch):
    file = export(source)
    monkeypatch.setattr(bundles, "MAX_HOST_KEYS", 1)
    with pytest.raises(TransferError) as caught:
        prepare(target, file)
    assert caught.value.code == "invalid_file" and "多すぎます" in caught.value.message
    with pytest.raises(TransferError):
        export(source, name="again.cpconf")  # 手元に2件あるので、書き出すときも断る


# ---- フォルダの入れ子が深すぎるファイル ----
@pytest.mark.parametrize("with_commands", [False, True])
@pytest.mark.parametrize("depth", [33, 200, 900])
def test_a_file_with_deeply_nested_folders_is_refused_with_a_reason_and_changes_nothing(target: Home, tmp_path: Path, depth: int,
                                                                                         with_commands: bool):
    from tests.transfer_support import write_deep_file

    file = write_deep_file(tmp_path / "deep.cpconf", depth, with_commands=with_commands)
    target.fill()
    before = target.snapshot()
    with pytest.raises(TransferError) as caught:
        prepare(target, file, None)
    assert caught.value.code == "invalid_file" and caught.value.message  # 理由が出る（Python の誤りで止まらない）
    assert depth > 200 or "深すぎ" in caught.value.message
    assert target.snapshot() == before


def test_the_deepest_allowed_nesting_still_imports(target: Home, tmp_path: Path):
    from tests.transfer_support import write_deep_file

    file = write_deep_file(tmp_path / "ok.cpconf", bundles.MAX_FOLDER_DEPTH, with_commands=False)
    prepared = prepare(target, file, None)
    assert len([p for p in prepared.devices.folder_paths() if p != ("シリアル",)]) == bundles.MAX_FOLDER_DEPTH  # type: ignore[union-attr]  # REQ-80：作り直す「シリアル」フォルダは数えない


def test_a_recursion_error_while_preparing_is_turned_into_a_reason(source: Home, target: Home, monkeypatch):
    file = export(source)

    def deep(*args, **kwargs):
        raise RecursionError

    monkeypatch.setattr(importing, "_load_local", deep)
    with pytest.raises(TransferError) as caught:
        prepare(target, file)
    assert caught.value.code == "invalid_file" and "深すぎ" in caught.value.message


def test_exporting_folders_nested_beyond_the_limit_is_refused(source: Home, monkeypatch):
    monkeypatch.setattr(bundles, "MAX_FOLDER_DEPTH", 2)  # 手元は東京 > 本社 > コア の3段
    with pytest.raises(TransferError) as caught:
        export(source)
    assert "深すぎ" in caught.value.message
