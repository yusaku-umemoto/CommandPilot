"""設定の覚え方（REQ-33）：モードの切り替え（safety/storage/switch.py）。値はすべて架空。keyring はメモリ。合言葉もテストの中の架空の値。

②③から①へ戻す取り込みは、取り込みの中核を呼ぶ画面と CLI の側（tests/gui/test_bridge_storage.py・tests/test_cli_storage.py）で確かめる。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.safety.audit import AuditError
from commandpilot.safety.storage import session as storage
from commandpilot.safety.storage import switch
from commandpilot.safety.storage.session import FileSpec
from commandpilot.settings.config import (
    STORAGE_FILE,
    STORAGE_MEMORY,
    STORAGE_PERSISTENT,
    Config,
    load_config,
    save_config,
)
from commandpilot.settings.credentials.errors import KeyringUnavailable
from commandpilot.settings.credentials.naming import credential_username
from commandpilot.settings.devices.store import load_devices
from commandpilot.settings.storage import memory
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from tests.storage_support import Rig
from tests.transfer_support import ENABLE_SECRET, LOGIN_SECRET, PASSPHRASE, PHRASE_SECRET

LOCAL_NAMES = ("devices.json", "credentials.toml", "commands.toml", "known_hosts.json")


def local_rig(tmp_path: Path) -> Rig:
    """①：手元に、機器3台・資格情報2つ（パスワードあり）・登録コマンド・ホスト鍵2件がある。設定の控えも1つある。"""
    rig = Rig(tmp_path, mode=STORAGE_PERSISTENT)
    rig.me.fill(confirm=True)
    backup = rig.paths.backup_dir
    backup.mkdir(parents=True)
    (backup / "config-20261116-090000.cpconf").write_text("{}", encoding="utf-8")
    save_config(Config(), rig.paths.config_file)
    return rig


def local_present(rig: Rig) -> list[str]:
    return [path.name for path in (rig.paths.devices_file, rig.paths.credentials_file, rig.paths.commands_file,
                                   rig.paths.known_hosts_file) if path.exists()]


def spec(tmp_path: Path, kinds=bundles.DEFAULT_KINDS, passphrase: str | None = PASSPHRASE, name: str = "mine.cpconf",
         overwrite: bool = False) -> FileSpec:
    return FileSpec(tmp_path / name, tuple(kinds), passphrase, overwrite)


def decode(path: Path) -> dict:
    return cpconf.decode(path.read_bytes(), PASSPHRASE)[1]


def secret_names(rig: Rig) -> list[str]:
    return rig.os_secret_names()


def audit_payloads(rig: Rig, kind: str) -> list[dict]:
    return [entry["payload"] for entry in rig.audit_entries() if entry["kind"] == kind]


# ---- 計画 ----
def test_the_plan_from_persistent_asks_about_removal_lists_what_would_go_and_advises_exporting_first(tmp_path: Path):
    rig = local_rig(tmp_path)
    plan = switch.plan_switch(rig.session, STORAGE_FILE, store=rig.secrets.os_store)
    assert plan.needs_file and plan.asks_removal and not plan.restores and plan.password_advice == switch.PASSWORD_ADVICE
    inventory = plan.inventory
    assert inventory is not None
    assert (inventory.devices, inventory.credentials, inventory.commands, inventory.host_keys, inventory.passwords, inventory.backups) == (
        3, 2, 2, 2, 3, 1)
    assert inventory.folders >= 4 and set(inventory.files) == set(LOCAL_NAMES)
    assert "エクスポートしておくことをおすすめします" in plan.advice
    lines = plan.as_dict()["inventory_lines"]
    assert any("機器 3 台" in line for line in lines) and any("OS の認証情報ストアの機器のパスワード 3 件" in line for line in lines)
    assert switch.plan_switch(rig.session, STORAGE_MEMORY).needs_file is False


def test_the_other_plans_and_the_refusals(tmp_path: Path):
    rig = local_rig(tmp_path)
    with pytest.raises(switch.SwitchError) as same:
        switch.plan_switch(rig.session, STORAGE_PERSISTENT)
    assert same.value.code == "same_mode" and "すでに" in same.value.message
    with pytest.raises(switch.SwitchError) as unknown:
        switch.plan_switch(rig.session, "forever")
    assert unknown.value.code == "invalid_input"
    memory_rig = Rig(tmp_path / "m", mode=STORAGE_MEMORY).begin()
    assert switch.plan_switch(memory_rig.session, STORAGE_FILE).needs_file
    assert switch.plan_switch(memory_rig.session, STORAGE_PERSISTENT).restores
    memory.reset()
    file_rig = Rig(tmp_path / "f", last_file=tmp_path / "gone.cpconf").begin()
    plan = switch.plan_switch(file_rig.session, STORAGE_MEMORY)
    assert plan.confirm == switch.FORGET_CONFIRM and not plan.needs_file and not plan.asks_removal


def test_the_plan_writes_nothing(tmp_path: Path):
    rig = local_rig(tmp_path)
    before = rig.me.snapshot()
    switch.plan_switch(rig.session, STORAGE_FILE, store=rig.secrets.os_store)
    assert rig.me.snapshot() == before and rig.audit_kinds() == [k for k in rig.audit_kinds() if not k.startswith("storage_")]


# ---- ①から② ----
def test_persistent_to_file_writes_the_first_file_records_it_and_keeps_the_local_settings_when_asked(tmp_path: Path):
    rig = local_rig(tmp_path)
    result = switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=spec(tmp_path), remove_local=False, store=rig.secrets.os_store)
    mine = tmp_path / "mine.cpconf"
    assert result.file == "mine.cpconf" and not result.removed and result.remaining == ()
    content = decode(mine)
    assert content["contents"] == list(bundles.DEFAULT_KINDS) and {d["name"] for d in content["devices"]["devices"]} == {"core1", "hq1", "osaka1"}
    assert "passwords" not in content  # 既定：パスワード以外
    # 監査ログ：先にファイルを書いた記録、そのあとモードを変えた記録
    kinds = [kind for kind in rig.audit_kinds() if kind.startswith("storage_")]
    assert kinds == ["storage_file_written", "storage_mode_changed"]
    assert audit_payloads(rig, "storage_file_written")[0] == {"file": "mine.cpconf", "contents": list(bundles.DEFAULT_KINDS),
                                                            "encrypted": True, "reason": "switch"}
    assert audit_payloads(rig, "storage_mode_changed")[0] == {"before": "persistent", "after": "file", "local_removed": False, "file": "mine.cpconf"}
    config = load_config(rig.paths.config_file)
    assert config.storage.mode == STORAGE_FILE and config.storage.last_file == str(mine)
    # この起動の中で使い続ける（②）。手元は、残すと選んだので、そのまま
    session = rig.session
    assert session.mode == STORAGE_FILE and session.state == storage.S_READY and session.target is not None and session.target.file == mine
    assert set(local_present(rig)) == set(LOCAL_NAMES) and len(secret_names(rig)) == 3
    assert len(load_devices(rig.paths.devices_file).devices) == 3  # メモリから読む（取り出した中身）
    assert memory.is_active() and rig.secrets.uses_memory
    assert rig.secrets.get(credential_username("lab-cred", "login")) == LOGIN_SECRET  # メモリの保管庫にもパスワードを取り出してある


def test_persistent_to_file_with_removal_deletes_the_local_settings_the_vault_passwords_and_the_backups(tmp_path: Path):
    rig = local_rig(tmp_path)
    result = switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=spec(tmp_path, kinds=bundles.ALL_KINDS), remove_local=True,
                                           store=rig.secrets.os_store)
    assert result.removed and result.remaining == ()
    assert local_present(rig) == [] and secret_names(rig) == []  # 保管庫の機器のパスワードも消える
    assert not rig.paths.backup_dir.exists()  # 設定の控えも消える
    content = decode(tmp_path / "mine.cpconf")
    assert content["passwords"]["lab-cred"]["login"] == LOGIN_SECRET and content["passwords"]["lab-cred"]["enable"] == ENABLE_SECRET
    assert audit_payloads(rig, "storage_mode_changed")[0]["local_removed"] is True
    # 消した後でも、この起動の中では、メモリの中身で使える
    assert len(load_devices(rig.paths.devices_file).devices) == 3
    assert rig.secrets.get(credential_username("key-cred", "ssh_key_passphrase")) == PHRASE_SECRET
    assert secret_names(rig) == []  # OS の保管庫には、戻らない


def test_persistent_to_memory_writes_no_file_and_forgets_the_last_file(tmp_path: Path):
    rig = local_rig(tmp_path)
    result = switch.switch_from_persistent(rig.session, STORAGE_MEMORY, remove_local=False, store=rig.secrets.os_store)
    assert result.file == "" and rig.session.mode == STORAGE_MEMORY and rig.session.state == storage.S_MEMORY
    config = load_config(rig.paths.config_file)
    assert config.storage.mode == STORAGE_MEMORY and config.storage.last_file == ""
    assert list(tmp_path.glob("*.cpconf")) == [] and set(local_present(rig)) == set(LOCAL_NAMES)
    assert audit_payloads(rig, "storage_mode_changed")[0] == {"before": "persistent", "after": "memory", "local_removed": False, "file": None}
    assert len(load_devices(rig.paths.devices_file).devices) == 3


def test_persistent_to_memory_with_removal_leaves_the_content_only_in_memory(tmp_path: Path):
    rig = local_rig(tmp_path)
    switch.switch_from_persistent(rig.session, STORAGE_MEMORY, remove_local=True, store=rig.secrets.os_store)
    assert local_present(rig) == [] and secret_names(rig) == []
    assert len(load_devices(rig.paths.devices_file).devices) == 3 and rig.session.closing() is None
    rig.session.end()  # 閉じたら、何も残らない
    assert local_present(rig) == [] and secret_names(rig) == []


def test_the_cli_style_switch_without_memory_only_changes_the_config_and_can_still_remove(tmp_path: Path):
    rig = local_rig(tmp_path)
    switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=spec(tmp_path), remove_local=True, in_process=False,
                                  store=rig.secrets.os_store)
    assert not memory.is_active() and rig.session.mode == STORAGE_PERSISTENT  # この起動の中は変えない
    assert load_config(rig.paths.config_file).storage.mode == STORAGE_FILE and local_present(rig) == [] and secret_names(rig) == []
    assert (tmp_path / "mine.cpconf").exists()


# ---- ①から：途中で失敗したときの止まり方 ----
def test_an_unreadable_vault_stops_before_anything_changes(tmp_path: Path, monkeypatch):
    rig = local_rig(tmp_path)
    before = rig.me.snapshot()

    def broken(self, username):
        raise KeyringUnavailable(username, "KeyringError")

    with monkeypatch.context() as patch:
        patch.setattr(type(rig.secrets.os_store), "get", broken)
        with pytest.raises(switch.SwitchError) as caught:
            switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=spec(tmp_path), remove_local=True, store=rig.secrets.os_store)
    assert caught.value.code == "keyring_unavailable" and not caught.value.changed
    assert rig.me.snapshot() == before and not (tmp_path / "mine.cpconf").exists() and not memory.is_active()
    assert rig.session.mode == STORAGE_PERSISTENT


def test_an_unreadable_local_file_stops_before_anything_changes(tmp_path: Path):
    rig = local_rig(tmp_path)
    rig.paths.commands_file.write_text("これは TOML ではない [", encoding="utf-8")
    before = rig.me.snapshot()
    with pytest.raises(switch.SwitchError) as caught:
        switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=spec(tmp_path), remove_local=True, store=rig.secrets.os_store)
    assert caught.value.code == "config_error" and rig.me.snapshot() == before and not (tmp_path / "mine.cpconf").exists()


@pytest.mark.parametrize("bad, code", [
    (lambda tmp: spec(tmp, passphrase="short"), "invalid_input"),
    (lambda tmp: spec(tmp, kinds=()), "invalid_input"),
    (lambda tmp: FileSpec(tmp / "nodir" / "x.cpconf", (bundles.KIND_DEVICES,), PASSPHRASE), "write_error"),
])
def test_a_bad_file_choice_stops_before_anything_changes(tmp_path: Path, bad, code: str):
    rig = local_rig(tmp_path)
    before = rig.me.snapshot()
    with pytest.raises(switch.SwitchError) as caught:
        switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=bad(tmp_path), remove_local=True, store=rig.secrets.os_store)
    assert caught.value.code == code and not caught.value.changed
    assert rig.me.snapshot() == before and load_config(rig.paths.config_file).storage.mode == STORAGE_PERSISTENT


def test_a_file_that_already_exists_is_not_overwritten_unless_chosen(tmp_path: Path):
    rig = local_rig(tmp_path)
    existing = tmp_path / "mine.cpconf"
    existing.write_text("先にあったファイル", encoding="utf-8")
    with pytest.raises(switch.SwitchError) as caught:
        switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=spec(tmp_path), remove_local=False, store=rig.secrets.os_store)
    assert caught.value.code == "exists" and existing.read_text("utf-8") == "先にあったファイル"
    assert load_config(rig.paths.config_file).storage.mode == STORAGE_PERSISTENT
    switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=spec(tmp_path, overwrite=True), remove_local=False,
                                  store=rig.secrets.os_store)
    assert decode(existing)["contents"]  # 上書きすると選べば、書ける


def test_when_the_audit_log_cannot_record_the_file_the_file_is_not_written(tmp_path: Path, monkeypatch):
    rig = local_rig(tmp_path)
    before = rig.me.snapshot()

    def broken(*args, **kwargs):
        raise AuditError("write_failed", "監査ログを書けません")

    with monkeypatch.context() as patch:
        patch.setattr(rig.audit, "record", broken)
        with pytest.raises(switch.SwitchError) as caught:
            switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=spec(tmp_path), remove_local=True, store=rig.secrets.os_store)
    assert caught.value.code == "audit_error" and not (tmp_path / "mine.cpconf").exists()
    assert rig.me.snapshot() == before and load_config(rig.paths.config_file).storage.mode == STORAGE_PERSISTENT


def test_when_the_mode_change_cannot_be_recorded_the_config_and_the_local_settings_stay(tmp_path: Path, monkeypatch):
    rig = local_rig(tmp_path)
    real = rig.audit.record

    def selective(kind, **fields):
        if kind == "storage_mode_changed":
            raise AuditError("write_failed", "監査ログを書けません")
        return real(kind, **fields)

    monkeypatch.setattr(rig.audit, "record", selective)
    with pytest.raises(switch.SwitchError) as caught:
        switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=spec(tmp_path), remove_local=True, store=rig.secrets.os_store)
    assert caught.value.code == "audit_error" and caught.value.changed  # 最初のファイルは書いてある
    assert "mine.cpconf" in caught.value.message and (tmp_path / "mine.cpconf").exists()
    assert load_config(rig.paths.config_file).storage.mode == STORAGE_PERSISTENT  # [storage] は書かない
    assert set(local_present(rig)) == set(LOCAL_NAMES) and len(secret_names(rig)) == 3  # 消さない
    assert rig.session.mode == STORAGE_PERSISTENT and not memory.is_active()


def test_when_the_config_cannot_be_written_the_local_settings_are_not_removed(tmp_path: Path):
    rig = local_rig(tmp_path)
    rig.paths.config_file.write_text("schema_version = [\n", encoding="utf-8")  # 壊れている config.toml
    with pytest.raises(switch.SwitchError) as caught:
        switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=spec(tmp_path), remove_local=True, store=rig.secrets.os_store)
    assert caught.value.code == "config_error" and set(local_present(rig)) == set(LOCAL_NAMES) and len(secret_names(rig)) == 3
    assert rig.session.mode == STORAGE_PERSISTENT


def test_items_that_cannot_be_removed_are_listed_and_the_switch_is_not_undone(tmp_path: Path, monkeypatch):
    rig = local_rig(tmp_path)
    real = type(rig.secrets.os_store).delete

    def flaky(self, username):
        if username == credential_username("lab-cred", "enable"):
            raise KeyringUnavailable(username, "KeyringError")
        return real(self, username)

    monkeypatch.setattr(type(rig.secrets.os_store), "delete", flaky)
    result = switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=spec(tmp_path), remove_local=True, store=rig.secrets.os_store)
    assert result.removed and len(result.remaining) == 1 and "lab-cred" in result.remaining[0]
    assert load_config(rig.paths.config_file).storage.mode == STORAGE_FILE  # 切り替えは取り消さない
    assert local_present(rig) == [] and secret_names(rig) == [credential_username("lab-cred", "enable")]


def test_the_switch_needs_the_persistent_mode_and_a_file_choice_for_file(tmp_path: Path):
    rig = local_rig(tmp_path)
    with pytest.raises(switch.SwitchError) as no_spec:
        switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=None, remove_local=False, store=rig.secrets.os_store)
    assert no_spec.value.code == "invalid_input"
    with pytest.raises(switch.SwitchError) as same:
        switch.switch_from_persistent(rig.session, STORAGE_PERSISTENT, store=rig.secrets.os_store)
    assert same.value.code == "same_mode"
    other = Rig(tmp_path / "o", mode=STORAGE_MEMORY).begin()
    with pytest.raises(switch.SwitchError) as wrong_state:
        switch.switch_from_persistent(other.session, STORAGE_FILE, spec=spec(tmp_path))
    assert wrong_state.value.code == "invalid_state"


# ---- ②と③の間 ----
def started_file_rig(tmp_path: Path) -> Rig:
    rig = local_rig(tmp_path)
    switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=spec(tmp_path, kinds=bundles.ALL_KINDS), remove_local=True,
                                  store=rig.secrets.os_store)
    return rig


def test_file_to_memory_stops_writing_back_and_drops_the_passphrase(tmp_path: Path):
    rig = started_file_rig(tmp_path)
    mine = tmp_path / "mine.cpconf"
    before = mine.read_bytes()
    result = switch.switch_between_memory_modes(rig.session, STORAGE_MEMORY)
    assert result.after == STORAGE_MEMORY and rig.session.mode == STORAGE_MEMORY and rig.session.target is None
    from tests.test_storage_session import add_device

    add_device(rig)  # もう書き戻さない
    assert mine.read_bytes() == before and PASSPHRASE not in repr(rig.session)
    config = load_config(rig.paths.config_file)
    assert config.storage.mode == STORAGE_MEMORY and config.storage.last_file == ""
    assert audit_payloads(rig, "storage_mode_changed")[-1] == {"before": "file", "after": "memory", "local_removed": False, "file": None}
    report = rig.session.closing()
    assert report is None  # ③は、閉じたら何も書かない


def test_memory_to_file_writes_the_first_file_from_the_memory_content(tmp_path: Path):
    rig = Rig(tmp_path, mode=STORAGE_MEMORY).begin()
    from tests.test_storage_session import add_device

    add_device(rig)
    save_config(Config(), rig.paths.config_file)
    result = switch.switch_between_memory_modes(rig.session, STORAGE_FILE, spec=spec(tmp_path, kinds=(bundles.KIND_DEVICES,)))
    mine = tmp_path / "mine.cpconf"
    assert result.file == "mine.cpconf" and rig.session.mode == STORAGE_FILE and rig.session.state == storage.S_READY
    assert [d["name"] for d in decode(mine)["devices"]["devices"]] == ["new1"]
    config = load_config(rig.paths.config_file)
    assert config.storage.mode == STORAGE_FILE and config.storage.last_file == str(mine)
    add_device(rig, "new2")  # 以後は書き戻す
    assert [d["name"] for d in decode(mine)["devices"]["devices"]] == ["new1", "new2"]
    assert audit_payloads(rig, "storage_file_written")[0]["reason"] == "switch"


def test_memory_to_file_needs_a_file_choice_and_does_not_write_when_it_is_wrong(tmp_path: Path):
    rig = Rig(tmp_path, mode=STORAGE_MEMORY).begin()
    with pytest.raises(switch.SwitchError) as no_spec:
        switch.switch_between_memory_modes(rig.session, STORAGE_FILE)
    assert no_spec.value.code == "invalid_input"
    with pytest.raises(switch.SwitchError) as short:
        switch.switch_between_memory_modes(rig.session, STORAGE_FILE, spec=spec(tmp_path, passphrase="short"))
    assert short.value.code == "invalid_input" and rig.session.mode == STORAGE_MEMORY and list(tmp_path.glob("*.cpconf")) == []


# ---- CLI の分：設定だけを変える ----
def test_set_mode_only_changes_the_storage_table_and_records_it(tmp_path: Path):
    rig = Rig(tmp_path, mode=STORAGE_MEMORY)
    save_config(Config(), rig.paths.config_file)
    result = switch.set_mode_only(rig.paths, rig.audit, STORAGE_MEMORY, STORAGE_FILE, file=tmp_path / "next")
    assert result.file == "next.cpconf"
    config = load_config(rig.paths.config_file)
    assert config.storage.mode == STORAGE_FILE and config.storage.last_file == str(tmp_path / "next.cpconf")
    result = switch.set_mode_only(rig.paths, rig.audit, STORAGE_FILE, STORAGE_MEMORY)
    assert load_config(rig.paths.config_file).storage.last_file == "" and result.after == STORAGE_MEMORY
    with pytest.raises(switch.SwitchError):
        switch.set_mode_only(rig.paths, rig.audit, STORAGE_MEMORY, STORAGE_FILE)  # ②へは場所が要る
    with pytest.raises(switch.SwitchError):
        switch.set_mode_only(rig.paths, rig.audit, STORAGE_FILE, STORAGE_FILE)
    assert [p["after"] for p in audit_payloads(rig, "storage_mode_changed")] == ["file", "memory"]


def test_the_mode_change_record_holds_names_only(tmp_path: Path):
    rig = local_rig(tmp_path)
    switch.switch_from_persistent(rig.session, STORAGE_FILE, spec=spec(tmp_path, kinds=bundles.ALL_KINDS), remove_local=False,
                                  store=rig.secrets.os_store)
    lines = [line for line in rig.paths.audit_file.read_text("utf-8").splitlines() if '"kind":"storage_' in line]
    text = " ".join(lines)
    for secret in (PASSPHRASE, LOGIN_SECRET, ENABLE_SECRET, PHRASE_SECRET, str(tmp_path), "192.0.2.11", "lab-cred"):
        assert secret not in text, secret
    for line in lines:
        payload = json.loads(line)["payload"]
        assert set(payload) <= {"file", "contents", "encrypted", "reason", "before", "after", "local_removed"}
