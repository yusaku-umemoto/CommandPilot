"""設定の覚え方（REQ-33）：その起動での覚え方（safety/storage/session.py）。①②③。値はすべて架空。keyring はメモリ。合言葉もテストの中の架空の値。"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import keyring
import pytest

from commandpilot.safety.protected import guard
from commandpilot.safety.storage import session as storage
from commandpilot.safety.storage.session import FileSpec
from commandpilot.settings.config import STORAGE_FILE, STORAGE_MEMORY, STORAGE_PERSISTENT
from commandpilot.settings.credentials.book import Credential, load_credentials, save_credentials
from commandpilot.settings.credentials.naming import credential_username
from commandpilot.settings.devices.store import load_devices, save_devices
from commandpilot.settings.llm_keys import service_name, read_api_key
from commandpilot.settings.storage import memory
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from tests.storage_support import SERVICES, Rig, make_file
from tests.transfer_support import ENABLE_SECRET, LOGIN_SECRET, PASSPHRASE, PHRASE_SECRET, make_record

WRONG = "fake-wrong-phrase-9"


def decode(path: Path, passphrase: str | None = PASSPHRASE) -> dict:
    header, content = cpconf.decode(path.read_bytes(), passphrase)
    return content


def add_device(rig: Rig, name: str = "new1") -> None:
    """使っている間に、機器を足す（今の画面と同じく、機器一覧を読んで書く）。"""
    devices = load_devices(rig.paths.devices_file)
    from commandpilot.settings.devices.model import Folder
    from tests.protected_support import make_device

    if devices.folder(("東京",)) is None:
        devices.roots.append(Folder("東京"))
    devices.devices.append(make_device(name, ("東京",), host="192.0.2.99"))
    save_devices(rig.paths.devices_file, devices)


# ---- ① ----
def test_persistent_does_nothing_and_writes_where_it_always_wrote(tmp_path: Path):
    rig = Rig(tmp_path, mode=STORAGE_PERSISTENT).begin()
    assert rig.session.state == storage.S_PERSISTENT and not memory.is_active() and rig.session.keeps_backup
    rig.me.fill(confirm=False)
    assert rig.paths.devices_file.exists() and rig.paths.credentials_file.exists() and rig.paths.known_hosts_file.exists()
    assert rig.session.closing() is None  # ①は、今のとおりすぐ閉じる
    assert rig.audit_kinds() == []


# ---- ②：起動 ----
def test_file_mode_without_the_last_file_warns_and_starts_empty(tmp_path: Path):
    last = tmp_path / "gone" / "last.cpconf"
    rig = Rig(tmp_path, last_file=last).begin()
    session = rig.session
    assert session.state == storage.S_MISSING and session.needs_choice and session.needs_target
    assert session.warning == f"前回のファイル（{last}）がありません。初期状態で始めます"
    assert load_devices(rig.paths.devices_file).devices == [] and rig.local_files() == []
    # まだ使えない：選ぶまで書き込みを断る
    with pytest.raises(Exception) as caught:
        add_device(rig)
    assert "先に前回のファイルの扱いを選んでください" in str(caught.value)
    assert rig.audit_kinds() == []


def test_file_mode_with_no_last_file_at_all_also_warns(tmp_path: Path):
    rig = Rig(tmp_path, last_file="").begin()
    assert rig.session.state == storage.S_MISSING and "前回のファイルが決まっていません。初期状態で始めます" in rig.session.warning


def test_starting_empty_has_no_write_target_and_changes_stay_in_memory_with_a_mark(tmp_path: Path):
    rig = Rig(tmp_path, last_file=tmp_path / "gone.cpconf").begin()
    assert rig.session.start_empty().ok
    session = rig.session
    assert session.state == storage.S_NO_TARGET and session.target is None and session.needs_target and not session.needs_choice
    add_device(rig)
    assert session.unsaved is True and rig.events >= 2  # 書き戻していないことを知らせる
    assert [d.name for d in load_devices(rig.paths.devices_file).devices] == ["new1"]
    assert rig.local_files() == [] and list(tmp_path.glob("*.cpconf")) == []  # 勝手に別の場所へは書かない
    report = session.closing()
    assert report is not None and not report.saved and report.message == storage.CLOSE_FORGET_NO_TARGET


def test_an_encrypted_last_file_waits_for_the_passphrase_and_nothing_is_read_before(tmp_path: Path):
    last = make_file(tmp_path)
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.state == storage.S_NEEDS_PASSPHRASE and rig.session.needs_choice
    assert load_devices(rig.paths.devices_file).devices == [] and rig.audit_kinds() == []


def test_the_right_passphrase_reads_the_file_into_memory_and_records_the_read(tmp_path: Path):
    last = make_file(tmp_path, kinds=bundles.ALL_KINDS)
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    session = rig.session
    assert session.state == storage.S_READY and session.target is not None and session.target.file == last
    assert session.target.contents == bundles.ALL_KINDS and session.target.encrypted
    assert {d.name for d in load_devices(rig.paths.devices_file).devices} == {"core1", "hq1", "osaka1"}
    assert {c.name for c in load_credentials(rig.paths.credentials_file)} == {"lab-cred", "key-cred"}
    assert rig.secrets.get(credential_username("lab-cred", "login")) == LOGIN_SECRET  # パスワードはメモリの保管庫（ファイルに入っていたので）
    assert rig.os_secret_names() == [] and rig.local_files() == []
    loaded = [e for e in rig.audit_entries() if e["kind"] == "storage_file_loaded"]
    assert len(loaded) == 1 and loaded[0]["actor"]["entrance"] == "gui"
    assert loaded[0]["payload"] == {"file": "last.cpconf", "contents": list(bundles.ALL_KINDS), "encrypted": True}


def test_a_wrong_passphrase_reads_nothing_and_leaves_no_trace_and_the_right_one_still_works(tmp_path: Path):
    last = make_file(tmp_path)
    rig = Rig(tmp_path, last_file=last).begin()
    outcome = rig.session.unlock(WRONG)
    assert not outcome.ok and outcome.code == "wrong_passphrase" and outcome.message == cpconf.WRONG_OR_BROKEN
    assert WRONG not in outcome.message and WRONG not in repr(rig.session)
    assert rig.session.state == storage.S_NEEDS_PASSPHRASE  # もう一度打てる
    assert load_devices(rig.paths.devices_file).devices == [] and "storage_file_loaded" not in rig.audit_kinds()
    assert rig.session.unlock(PASSPHRASE).ok


def test_a_one_character_change_in_the_file_reads_nothing(tmp_path: Path):
    last = make_file(tmp_path)
    text = last.read_text("utf-8")
    index = text.index('"data": "') + len('"data": "') + 10
    last.write_text(text[:index] + ("A" if text[index] != "A" else "B") + text[index + 1:], encoding="utf-8")
    rig = Rig(tmp_path, last_file=last).begin()
    outcome = rig.session.unlock(PASSPHRASE)
    assert not outcome.ok and outcome.code == "wrong_passphrase"
    assert load_devices(rig.paths.devices_file).devices == [] and "storage_file_loaded" not in rig.audit_kinds()


def test_a_plain_last_file_is_read_at_once(tmp_path: Path):
    last = make_file(tmp_path, passphrase=None)
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.state == storage.S_READY and rig.session.target is not None and not rig.session.target.encrypted
    assert len(load_devices(rig.paths.devices_file).devices) == 3 and "storage_file_loaded" in rig.audit_kinds()


def test_a_broken_plain_file_is_not_read_and_is_never_overwritten(tmp_path: Path):
    last = tmp_path / "last.cpconf"
    last.write_text("これは設定のファイルではありません", encoding="utf-8")
    before = last.read_bytes()
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.state == storage.S_UNREADABLE and rig.session.error and rig.session.needs_choice
    assert rig.session.start_empty().ok
    add_device(rig)
    assert last.read_bytes() == before and rig.session.unsaved  # 読めなかったファイルは、黙って上書きしない


def test_starting_empty_after_a_wrong_passphrase_does_not_overwrite_the_file(tmp_path: Path):
    last = make_file(tmp_path)
    before = last.read_bytes()
    rig = Rig(tmp_path, last_file=last).begin()
    assert not rig.session.unlock(WRONG).ok
    assert rig.session.start_empty().ok and rig.session.target is None
    add_device(rig)
    assert last.read_bytes() == before and rig.session.state == storage.S_NO_TARGET


def test_unlock_and_start_empty_only_work_in_their_states(tmp_path: Path):
    rig = Rig(tmp_path, mode=STORAGE_PERSISTENT).begin()
    assert not rig.session.unlock(PASSPHRASE).ok and not rig.session.start_empty().ok
    rig2 = Rig(tmp_path / "x", last_file=make_file(tmp_path / "x")).begin()
    assert rig2.session.unlock(PASSPHRASE).ok
    assert not rig2.session.unlock(PASSPHRASE).ok and not rig2.session.start_empty().ok  # 読めたあとは、もう選べない


# ---- ②：書き戻し ----
def test_adding_a_device_writes_the_file_back_and_nothing_to_the_local_settings_folder(tmp_path: Path):
    last = make_file(tmp_path)
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    add_device(rig)
    names = [d["name"] for d in decode(last)["devices"]["devices"]]
    assert "new1" in names  # 同じ合言葉・同じ種類で書き戻された
    assert rig.session.unsaved is False and rig.local_files() == []
    assert not rig.paths.devices_file.exists() and not rig.paths.credentials_file.exists()
    assert not rig.paths.commands_file.exists() and not rig.paths.known_hosts_file.exists()
    written = [e for e in rig.audit_entries() if e["kind"] == "storage_file_written"]
    assert written and written[-1]["payload"]["reason"] == "change" and written[-1]["payload"]["file"] == "last.cpconf"
    assert list(last.parent.glob(".*.tmp")) == []  # 一時ファイルは残らない


def test_the_file_keeps_the_encryption_settings_it_was_read_with(tmp_path: Path):
    last = make_file(tmp_path)
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    add_device(rig)
    document = last.read_text("utf-8")
    assert '"encrypted": true' in document and "new1" not in document and "core1" not in document
    with pytest.raises(cpconf.CpconfError):
        cpconf.decode(last.read_bytes(), WRONG)
    plain = make_file(tmp_path / "p", passphrase=None)
    rig2 = Rig(tmp_path / "p", last_file=plain).begin()
    add_device(rig2)
    assert '"encrypted": false' in plain.read_text("utf-8")


@pytest.mark.parametrize("with_passwords", [True, False])
def test_a_password_enters_the_file_only_when_the_file_has_passwords_and_never_the_os_store(tmp_path: Path, with_passwords: bool):
    last = make_file(tmp_path, kinds=bundles.ALL_KINDS if with_passwords else bundles.DEFAULT_KINDS)
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    save_credentials(rig.paths.credentials_file, (*load_credentials(rig.paths.credentials_file),
                                                 Credential("extra", "ops", "password", None, False)))
    rig.secrets.set(credential_username("extra", "login"), "Fake-Extra-Secret-3")
    assert rig.os_secret_names() == [] and rig.secrets.os_store.get(credential_username("extra", "login")) is None
    content = decode(last)
    assert "extra" in [c["name"] for c in content["credentials"]]  # 資格情報の一覧は書き戻す
    if with_passwords:
        assert content["passwords"]["extra"]["login"] == "Fake-Extra-Secret-3"
    else:
        assert "passwords" not in content  # パスワードを入れない選びなら、ファイルに入らない


def test_a_secret_change_alone_does_not_rewrite_a_file_without_passwords(tmp_path: Path):
    last = make_file(tmp_path)
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    writes = len([k for k in rig.audit_kinds() if k == "storage_file_written"])
    rig.secrets.set(credential_username("lab-cred", "login"), "Fake-Other-Secret-4")
    assert len([k for k in rig.audit_kinds() if k == "storage_file_written"]) == writes


def test_a_failed_write_back_keeps_the_change_in_memory_tells_and_a_retry_writes_it(tmp_path: Path):
    last = make_file(tmp_path)
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    folder = last.parent
    os.chmod(folder, stat.S_IRUSR | stat.S_IXUSR)
    try:
        if os.access(folder, os.W_OK):
            pytest.skip("この環境ではフォルダを書き込めなくできない")
        add_device(rig)
    finally:
        os.chmod(folder, stat.S_IRWXU)
    session = rig.session
    assert session.unsaved is True and "last.cpconf" in session.error and "メモリに残しています" in session.error
    assert "new1" in [d.name for d in load_devices(rig.paths.devices_file).devices]  # 変更はメモリに残る（黙って捨てない）
    assert "new1" not in [d["name"] for d in decode(last)["devices"]["devices"]]
    assert session.retry().ok and session.unsaved is False and session.error == ""
    assert "new1" in [d["name"] for d in decode(last)["devices"]["devices"]]


def test_when_the_audit_log_cannot_be_written_the_file_is_not_written(tmp_path: Path, monkeypatch):
    last = make_file(tmp_path)
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    before = last.read_bytes()

    def broken(*args, **kwargs):
        from commandpilot.safety.audit import AuditError

        raise AuditError("write_failed", "監査ログを書けません")

    monkeypatch.setattr(rig.audit, "record", broken)
    add_device(rig)
    assert last.read_bytes() == before and rig.session.unsaved and "監査ログ" in rig.session.error


def test_create_file_writes_the_memory_content_and_becomes_the_write_target(tmp_path: Path):
    rig = Rig(tmp_path, last_file=tmp_path / "gone.cpconf").begin()
    assert rig.session.start_empty().ok
    add_device(rig)
    target = tmp_path / "out" / "mine.cpconf"
    target.parent.mkdir()
    outcome = rig.session.create_file(FileSpec(target, (bundles.KIND_DEVICES,), PASSPHRASE))
    assert outcome.ok and rig.session.state == storage.S_READY and rig.session.unsaved is False
    assert [d["name"] for d in decode(target)["devices"]["devices"]] == ["new1"]
    assert rig.session.last_file == str(target)
    assert [e["payload"]["reason"] for e in rig.audit_entries() if e["kind"] == "storage_file_written"] == ["create"]
    add_device(rig, "new2")  # 以後は、そのファイルへ書き戻す
    assert [d["name"] for d in decode(target)["devices"]["devices"]] == ["new1", "new2"]


def test_create_file_refuses_a_bad_spec_without_writing(tmp_path: Path):
    rig = Rig(tmp_path, last_file=tmp_path / "gone.cpconf").begin()
    existing = tmp_path / "exists.cpconf"
    existing.write_text("x", encoding="utf-8")
    for spec, code in ((FileSpec(existing, (bundles.KIND_DEVICES,), PASSPHRASE), "exists"),
                       (FileSpec(tmp_path / "a.cpconf", (bundles.KIND_DEVICES,), "short"), "invalid_input"),
                       (FileSpec(tmp_path / "a.cpconf", (), PASSPHRASE), "invalid_input"),
                       (FileSpec(tmp_path / "a.cpconf", (bundles.KIND_PASSWORDS,), PASSPHRASE), "invalid_input")):
        outcome = rig.session.create_file(spec)
        assert not outcome.ok and outcome.code == code, spec
    assert existing.read_text("utf-8") == "x" and not (tmp_path / "a.cpconf").exists()
    assert rig.session.state == storage.S_MISSING  # 選び直せる


# ---- ②：保護された設定 ----
def test_a_lowered_protected_setting_in_the_read_file_is_recorded_and_not_in_effect(tmp_path: Path):
    """読んだファイルの保護された設定が、最後に確認を通して保存した値より下がっていたら、確かめるまで効かない（今の「手での書き換えの検出」と同じ）。"""
    last = make_file(tmp_path, confirm=False)  # 書き出した側で、確認を通した記録は無い。ファイルの「東京」は危険を承認しない
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    edits = rig.session.manual_edits
    assert edits and any(edit.lowered for edit in edits)
    assert "protected_setting_manual_edit_found" in rig.audit_kinds()
    effective = guard.load_effective(rig.paths.protected)
    assert effective.device_by_name("core1").must_approve_off == ()  # 下がった値は効いていない（初期値＝すべて承認）
    assert rig.session.view()["detection_error"] == "" and rig.session.detection_error == ""  # 監査ログに書けたので、検出の問題は無い


def test_a_read_file_that_matches_the_saved_values_has_nothing_to_confirm(tmp_path: Path):
    last = make_file(tmp_path, confirm=True)
    rig = Rig(tmp_path, last_file=last)
    rig.me.fill(confirm=True)  # この手元で確認を通した設定（同じ中身）の記録
    for path in (rig.paths.devices_file, rig.paths.credentials_file, rig.paths.commands_file, rig.paths.known_hosts_file):
        path.unlink(missing_ok=True)
    rig.begin()
    assert rig.session.unlock(PASSPHRASE).ok
    assert rig.session.manual_edits == ()


# ---- ②：閉じる ----
def test_closing_writes_the_latest_content_and_tells_where_without_naming_a_service(tmp_path: Path):
    last = make_file(tmp_path)
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    add_device(rig)
    report = rig.session.closing()
    assert report is not None and report.saved and report.file == str(last) and report.folder == str(last.parent)
    assert report.message.startswith(f"最新の設定を {last} にエクスポートしました。必要に応じて、このファイルを端末の外の保管先へ移してください")
    assert not any(name.lower() in report.message.lower() for name in SERVICES)  # 特定のサービスの名前は出さない
    assert [e["payload"]["reason"] for e in rig.audit_entries() if e["kind"] == "storage_file_written"][-1] == "close"
    assert "new1" in [d["name"] for d in decode(last)["devices"]["devices"]]


def test_closing_tells_about_the_kinds_that_are_not_in_the_file(tmp_path: Path):
    last = make_file(tmp_path, kinds=(bundles.KIND_DEVICES,))
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    save_credentials(rig.paths.credentials_file, (Credential("lab", "admin", "password", None, False),))
    report = rig.session.closing()
    assert report is not None and report.saved and report.omitted == (bundles.KIND_CREDENTIALS,)
    assert "ファイルに入れていない種類" in report.message and bundles.KIND_LABELS[bundles.KIND_CREDENTIALS] in report.message
    assert "credentials" not in decode(last)  # ファイルには入れない（消える）


def test_closing_when_the_write_fails_says_the_unsaved_changes_will_be_lost_and_offers_a_retry(tmp_path: Path):
    last = make_file(tmp_path)
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    os.chmod(last.parent, stat.S_IRUSR | stat.S_IXUSR)
    try:
        if os.access(last.parent, os.W_OK):
            pytest.skip("この環境ではフォルダを書き込めなくできない")
        report = rig.session.closing()
    finally:
        os.chmod(last.parent, stat.S_IRWXU)
    assert report is not None and not report.saved and report.retry
    assert storage.CLOSE_UNSAVED in report.message and "last.cpconf" in report.message


def test_closing_before_the_start_choice_has_nothing_to_tell(tmp_path: Path):
    """起動の窓で選ぶ前に閉じるときは、何も読んでいない・書いていないので、知らせることが無い（すぐ閉じる）。"""
    waiting = Rig(tmp_path / "w", last_file=make_file(tmp_path / "w")).begin()
    assert waiting.session.state == storage.S_NEEDS_PASSPHRASE and waiting.session.closing() is None
    memory.reset()
    missing = Rig(tmp_path / "m", last_file=tmp_path / "gone.cpconf").begin()
    assert missing.session.state == storage.S_MISSING and missing.session.closing() is None


def test_closing_is_not_asked_in_persistent_and_memory_modes(tmp_path: Path):
    assert Rig(tmp_path / "a", mode=STORAGE_PERSISTENT).begin().session.closing() is None
    assert Rig(tmp_path / "b", mode=STORAGE_MEMORY).begin().session.closing() is None


# ---- ③ ----
def test_memory_mode_reads_nothing_and_writes_nothing_by_hand_and_forgets_everything(tmp_path: Path):
    rig = Rig(tmp_path, mode=STORAGE_MEMORY)
    # 手元に前からある設定は、読まない
    save_devices(rig.paths.devices_file, rig.me.world.write_devices())
    local_before = rig.local_files()
    rig.begin()
    assert rig.session.state == storage.S_MEMORY and memory.is_active() and not rig.session.keeps_backup
    assert load_devices(rig.paths.devices_file).devices == []
    add_device(rig)
    save_credentials(rig.paths.credentials_file, (Credential("lab", "admin", "password", None, True),))
    rig.secrets.set(credential_username("lab", "login"), LOGIN_SECRET)
    rig.secrets.set(credential_username("lab", "enable"), ENABLE_SECRET)
    from commandpilot.terminal.host_key_accept import add_imported_host_keys

    add_imported_host_keys(rig.paths.known_hosts_file, {"192.0.2.11:22": make_record("192.0.2.11:22")}, audit=lambda record: None)
    assert rig.local_files() == local_before  # 手元のファイルは、増えも変わりもしない
    assert rig.os_secret_names() == []
    assert keyring.get_password(rig.secrets.service, credential_username("lab", "login")) is None  # 保管庫に機器のパスワードは入らない
    assert rig.session.closing() is None
    rig.session.end()
    assert rig.local_files() == local_before and rig.os_secret_names() == []  # 閉じたあと：手元に何も残らない
    assert not memory.is_active() and not rig.secrets.uses_memory
    assert [d.name for d in load_devices(rig.paths.devices_file).devices] == ["core1", "hq1", "osaka1"]  # 手元のファイルは、前のまま


def test_memory_mode_leaves_no_device_list_credentials_commands_or_host_keys_on_disk(tmp_path: Path):
    rig = Rig(tmp_path, mode=STORAGE_MEMORY).begin()
    add_device(rig)
    save_credentials(rig.paths.credentials_file, (Credential("lab", "admin", "password", None, False),))
    from commandpilot.settings.registered.model import RegisteredCommand
    from commandpilot.settings.registered.store import save_commands

    save_commands(rig.paths.commands_file, (RegisteredCommand("a", "show clock\n"),))
    rig.session.end()
    for path in (rig.paths.devices_file, rig.paths.credentials_file, rig.paths.commands_file, rig.paths.known_hosts_file):
        assert not path.exists(), path
    assert rig.local_files() == []


# ---- どのモードでも ----
@pytest.mark.parametrize("mode", [STORAGE_PERSISTENT, STORAGE_FILE, STORAGE_MEMORY])
def test_the_api_key_is_read_from_the_vault_in_every_mode(tmp_path: Path, mode: str):
    keyring.set_password(service_name("p1"), "api_key", "fake-api-key-1")
    rig = Rig(tmp_path, mode=mode, last_file=tmp_path / "gone.cpconf").begin()
    result = read_api_key("p1")
    assert result.found and result.key == "fake-api-key-1"
    assert "fake-api-key-1" not in repr(rig.session) and "fake-api-key-1" not in repr(rig.secrets)


def test_the_audit_log_and_the_reprs_hold_names_and_kinds_only_never_contents_or_the_passphrase(tmp_path: Path):
    last = make_file(tmp_path, kinds=bundles.ALL_KINDS)
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    add_device(rig)
    rig.session.closing()
    lines = [line for line in rig.paths.audit_file.read_text("utf-8").splitlines() if '"kind":"storage_' in line]
    assert len(lines) >= 3  # 読んだ・書き戻した・閉じるときに書いた
    log = " ".join(lines)
    for secret in (PASSPHRASE, LOGIN_SECRET, ENABLE_SECRET, PHRASE_SECRET, str(last.parent), "192.0.2.99", "core1", "lab-cred"):
        assert secret not in log, secret
    for text in (repr(rig.session), repr(rig.session.target), repr(storage.FileSpec(last, (bundles.KIND_DEVICES,), PASSPHRASE))):
        assert PASSPHRASE not in text
    assert PASSPHRASE not in str(rig.session.view()) and LOGIN_SECRET not in str(rig.session.view())


def test_the_listener_is_removed_and_the_vault_is_back_to_the_os_when_the_session_ends(tmp_path: Path):
    last = make_file(tmp_path)
    rig = Rig(tmp_path, last_file=last).begin()
    assert rig.session.unlock(PASSPHRASE).ok
    assert rig.secrets.uses_memory
    rig.session.end()
    assert not rig.secrets.uses_memory and not memory.is_active() and rig.session.target is None
    before = last.read_bytes()
    save_devices(rig.paths.devices_file, rig.me.world.write_devices())  # 終えたあとは、手元のファイルへ（書き戻しはしない）
    assert last.read_bytes() == before
