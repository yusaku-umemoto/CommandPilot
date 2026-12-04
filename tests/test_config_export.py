"""設定の書き出し（REQ-32。ADR-0028 決定3・4）。値はすべて架空。keyring はメモリ。"""

from __future__ import annotations

import base64
import json
import os
import stat
from pathlib import Path

import keyring.errors
import pytest

from commandpilot.safety.transfer.common import TransferError
from commandpilot.safety.transfer.exporting import export_config, target_exists
from commandpilot.settings.credentials.store import SecretStore
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from tests.transfer_support import ENABLE_SECRET, FAST_KDF, LOGIN_SECRET, NOW, PASSPHRASE, PHRASE_SECRET, Home

SECRETS = (LOGIN_SECRET, ENABLE_SECRET, PHRASE_SECRET)


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path / "a").fill()


def export(home: Home, name: str = "out.cpconf", kinds=bundles.DEFAULT_KINDS, passphrase: str | None = PASSPHRASE, **kw):
    target = home.root / name
    return export_config(home.paths, target, kinds, passphrase, audit=home.audit(), store=home.store, now=NOW, kdf=FAST_KDF, **kw)


def content_of(home: Home, result, passphrase: str | None = PASSPHRASE) -> dict:
    return cpconf.decode(result.path.read_bytes(), passphrase)[1]


def test_the_default_leaves_the_passwords_out(home: Home):
    result = export(home)
    assert result.contents == ("devices", "credentials", "host_keys", "commands") and result.encrypted
    content = content_of(home, result)
    assert "passwords" not in content and content["contents"] == ["devices", "credentials", "host_keys", "commands"]
    text = json.dumps(content, ensure_ascii=False)
    for secret in SECRETS:
        assert secret not in text
    assert [item["name"] for item in content["credentials"]] == ["lab-cred", "key-cred"]
    assert content["credentials"][1]["key_file"] == "~/keys/id_ed25519"


def test_choosing_passwords_puts_them_in(home: Home):
    result = export(home, kinds=bundles.ALL_KINDS)
    content = content_of(home, result)
    assert content["passwords"] == {
        "lab-cred": {"login": LOGIN_SECRET, "ssh_key_passphrase": None, "enable": ENABLE_SECRET},
        "key-cred": {"login": None, "ssh_key_passphrase": PHRASE_SECRET, "enable": None}}
    assert result.missing_secrets == 0


def test_a_secret_missing_from_the_vault_is_none_and_counted(home: Home):
    home.store.delete("cred/lab-cred/enable")
    home.store.delete("cred/lab-cred/login")
    result = export(home, kinds=bundles.ALL_KINDS)
    assert content_of(home, result)["passwords"]["lab-cred"] == {"login": None, "ssh_key_passphrase": None, "enable": None}
    assert result.missing_secrets == 2


def test_the_encrypted_data_shows_no_device_name_ip_or_password(home: Home):
    result = export(home, kinds=bundles.ALL_KINDS)
    document = json.loads(result.path.read_bytes())
    sealed = base64.b64decode(document["data"])
    raw = result.path.read_text("utf-8")
    for needle in ("core1", "osaka1", "192.0.2.11", "198.51.100.5", "lab-cred", *SECRETS):
        assert needle not in document["data"] and needle.encode() not in sealed and needle not in raw


def test_a_plain_file_is_readable(home: Home):
    result = export(home, passphrase=None)
    assert not result.encrypted
    raw = result.path.read_text("utf-8")
    assert "core1" in raw and "192.0.2.11" in raw
    for secret in SECRETS:
        assert secret not in raw  # パスワードは選んでいない
    assert json.loads(raw)["encrypted"] is False


def test_dropping_commands_also_drops_the_folder_commands(home: Home):
    result = export(home, kinds=("devices",))
    content = content_of(home, result)
    assert "commands" not in content and "本社の確認" not in json.dumps(content, ensure_ascii=False)
    with_commands = content_of(home, export(home, "b.cpconf", kinds=("devices", "commands")))
    assert "本社の確認" in json.dumps(with_commands, ensure_ascii=False)
    assert [c["name"] for c in with_commands["commands"]] == ["版を見る", "時刻"]


def test_each_kind_can_be_chosen_alone(home: Home):
    assert set(content_of(home, export(home, "k.cpconf", kinds=("host_keys",)))) == {"schema_version", "contents", "host_keys"}
    hosts = content_of(home, export(home, "k2.cpconf", kinds=("host_keys",)))["host_keys"]["hosts"]
    assert set(hosts) == {"192.0.2.11:22", "198.51.100.5:22"}


def test_passwords_without_credentials_is_refused_and_nothing_is_written(home: Home):
    with pytest.raises(TransferError) as caught:
        export(home, kinds=("devices", "passwords"))
    assert caught.value.code == "invalid_input"
    assert not (home.root / "out.cpconf").exists()


def test_an_unusable_vault_stops_the_export_without_leaving_the_passwords_out(home: Home, memory_keyring, monkeypatch):
    def broken(self, service, username):
        raise keyring.errors.KeyringError("locked")

    monkeypatch.setattr(type(memory_keyring), "get_password", broken)
    with pytest.raises(TransferError) as caught:
        export(home, kinds=bundles.ALL_KINDS)
    assert caught.value.code == "keyring_unavailable"
    assert not (home.root / "out.cpconf").exists()
    assert "export" not in "".join(home.world.audit_kinds())


def test_an_unreadable_current_file_stops_the_export(home: Home):
    home.paths.devices_file.write_text("{broken", encoding="utf-8")
    with pytest.raises(TransferError) as caught:
        export(home)
    assert caught.value.code == "config_error" and not (home.root / "out.cpconf").exists()


# ---- ファイルの名前・上書き ----
def test_the_extension_is_added_and_an_existing_file_is_not_overwritten_without_asking(home: Home):
    result = export(home, "plain-name")
    assert result.path.name == "plain-name.cpconf" and result.path.exists()
    assert target_exists(home.root / "plain-name") and target_exists(home.root / "plain-name.cpconf")
    before = result.path.read_bytes()
    with pytest.raises(TransferError) as caught:
        export(home, "plain-name.cpconf")
    assert caught.value.code == "exists" and result.path.read_bytes() == before
    again = export(home, "plain-name.cpconf", overwrite=True)
    assert again.path.read_bytes() != before


def test_the_file_is_readable_only_by_the_owner(home: Home):
    if os.name == "nt":
        pytest.skip("POSIX の権限のテスト")
    result = export(home)
    assert stat.S_IMODE(result.path.stat().st_mode) == 0o600
    assert [p.name for p in home.root.iterdir() if p.name.startswith(".")] == []  # 一時ファイルが残らない


def test_a_missing_folder_or_a_folder_name_is_refused(home: Home):
    with pytest.raises(TransferError):
        export(home, "no-such-dir/out.cpconf")
    (home.root / "dir.cpconf").mkdir()
    with pytest.raises(TransferError):
        export(home, "dir.cpconf", overwrite=True)


@pytest.mark.parametrize("phrase", ["short", "bad\nphrase-long"])
def test_a_bad_passphrase_writes_nothing(home: Home, phrase: str):
    with pytest.raises(TransferError) as caught:
        export(home, passphrase=phrase)
    assert caught.value.code == "invalid_input" and not (home.root / "out.cpconf").exists()


# ---- 監査ログ ----
def test_the_audit_log_has_the_name_and_kinds_only(home: Home):
    before = len(home.world.audit_entries())
    export(home, "report.cpconf", kinds=bundles.ALL_KINDS)
    entry = home.world.audit_entries()[before]
    assert entry["kind"] == "config_exported" and entry["actor"]["entrance"] == "cli"
    payload = entry["payload"]
    assert payload == {"file": "report.cpconf", "contents": list(bundles.ALL_KINDS), "encrypted": True}
    raw = json.dumps(entry, ensure_ascii=False)  # この書き出しで足した行だけ（前の行には機器の置き場所の記録がある）
    for needle in (*SECRETS, PASSPHRASE, str(home.root), "192.0.2.11", "core1"):
        assert needle not in raw
    assert PASSPHRASE not in home.world.audit_file.read_text("utf-8")
    assert len(home.world.audit_entries()) == before + 1


def test_when_the_audit_log_cannot_be_written_no_file_is_made(home: Home):
    home.world.audit_file.write_text('{"broken": ', encoding="utf-8")  # 鎖が切れていて書けない
    with pytest.raises(TransferError) as caught:
        export(home)
    assert caught.value.code == "audit_error"
    assert not (home.root / "out.cpconf").exists()
    assert [p.name for p in home.root.iterdir() if p.name.endswith(".tmp")] == []


def test_the_default_strength_works_for_the_export_too(home: Home):
    result = export_config(home.paths, home.root / "slow.cpconf", ("commands",), PASSPHRASE, audit=home.audit(), now=NOW)
    document = json.loads(result.path.read_bytes())
    assert (document["kdf"]["n"], document["kdf"]["r"], document["kdf"]["p"]) == (2**17, 8, 1)
    assert cpconf.decode(result.path.read_bytes(), PASSPHRASE)[1]["contents"] == ["commands"]
