"""REQ-69：資格情報の「保存済みか」を、鍵を読まずに控え（secret-index.json）から見る（settings/credentials/book.py）。

値はすべて架空。keyring は conftest のメモリ（読んだ回数は ``memory_keyring.calls``）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.settings.credentials.book import AUTH_KEY_FILE, AUTH_PASSWORD, CredentialBook, CredentialsInputError
from commandpilot.settings.credentials.errors import KeyringUnavailable
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import save_devices
from commandpilot.settings.secret_index import INDEX_NAME, SecretIndex
from commandpilot.settings.storage.indexed_secrets import IndexedSecretStore
from commandpilot.settings.storage.memory_secrets import MemorySecretStore, SwitchableSecretStore

PASSWORD = "Fake-Login-Pass-1"
ENABLE = "Fake-Enable-Pass-2"
PHRASE = "fake-key-passphrase-3"
SERVICE = "CommandPilot-dev"


@pytest.fixture
def book(tmp_path: Path) -> CredentialBook:
    return CredentialBook(tmp_path / "credentials.toml", tmp_path / "devices.json")


def _reads(memory_keyring) -> list[tuple[str, str, str]]:
    return [call for call in memory_keyring.calls if call[0] == "get"]


def _index_text(tmp_path: Path) -> str:
    return (tmp_path / INDEX_NAME).read_text("utf-8")


def test_the_default_book_keeps_the_note_beside_its_file(book, tmp_path: Path, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD)
    assert (tmp_path / INDEX_NAME).is_file()
    # 暗黙の本物のフォルダに書かない：テストの場所の外に控えは無い
    assert SecretIndex.in_dir(tmp_path).lookup(SERVICE, "cred/a/login").saved is True


def test_add_notes_saved_and_missing_and_never_the_secret(book, tmp_path: Path, memory_keyring):
    book.add("本社コア", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    book.add("鍵", "ops", AUTH_KEY_FILE, None, key_file="/keys/id_example")
    book.add("鍵2", "ops", AUTH_KEY_FILE, PHRASE, key_file="/keys/id_example2")
    text = _index_text(tmp_path)
    for secret in (PASSWORD, ENABLE, PHRASE):
        assert secret not in text
    index = SecretIndex.in_dir(tmp_path)
    assert index.lookup(SERVICE, "cred/本社コア/login").saved and index.lookup(SERVICE, "cred/本社コア/enable").saved
    assert index.lookup(SERVICE, "cred/鍵/ssh_key_passphrase").saved is False  # パスフレーズなしは「未設定」
    assert index.lookup(SERVICE, "cred/鍵/enable").saved is False
    assert index.lookup(SERVICE, "cred/鍵2/ssh_key_passphrase").saved is True
    assert all(entry.tail is None for entry in index.entries())  # パスワード類は末尾も書かない
    assert _reads(memory_keyring) == []  # 足すときに鍵を読まない


def test_secret_states_come_from_the_note_and_never_read_the_keys(book, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    book.add("b", "ops", AUTH_KEY_FILE, None, key_file="/keys/id_example")
    book.add("c", "admin", AUTH_PASSWORD, PASSWORD)
    for _ in range(5):  # 開く・選ぶを繰り返す
        assert book.secret_states("a") == {"login": "saved", "enable": "saved"}
        assert book.secret_states("b") == {"ssh_key_passphrase": "missing"}
        assert book.secret_states("c") == {"login": "saved"}  # 特権を持たない資格情報には、特権の欄を出さない
        book.list()
    assert _reads(memory_keyring) == []


def test_secret_states_for_an_unknown_name_is_an_input_error(book):
    with pytest.raises(CredentialsInputError):
        book.secret_states("none")


def test_without_a_note_the_state_is_unknown_and_nothing_is_read(book, tmp_path: Path, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    (tmp_path / INDEX_NAME).unlink()  # この版より前に保存した鍵
    memory_keyring.calls.clear()
    assert book.secret_states("a") == {"login": "unknown", "enable": "unknown"}
    assert _reads(memory_keyring) == []


def test_a_store_without_a_note_is_unknown(tmp_path: Path, memory_keyring):
    from commandpilot.settings.credentials.store import SecretStore

    plain = CredentialBook(tmp_path / "credentials.toml", None, SecretStore(SERVICE))
    plain.add("a", "admin", AUTH_PASSWORD, PASSWORD)
    assert plain.secret_states("a") == {"login": "unknown"}
    assert _reads(memory_keyring) == []


def test_check_reads_only_the_applicable_kinds_of_that_one_credential(book, tmp_path: Path, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD)  # 特権なし
    book.add("b", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    book.add("k", "ops", AUTH_KEY_FILE, PHRASE, key_file="/keys/id_example")
    (tmp_path / INDEX_NAME).unlink()
    memory_keyring.calls.clear()
    assert book.check("a") == {"login": "saved"}
    assert _reads(memory_keyring) == [("get", SERVICE, "cred/a/login")]  # 特権は持たないので読まない・別の資格情報は読まない
    memory_keyring.calls.clear()
    assert book.check("k") == {"ssh_key_passphrase": "saved"}
    assert _reads(memory_keyring) == [("get", SERVICE, "cred/k/ssh_key_passphrase")]  # ログインのパスワードの項目は読まない
    memory_keyring.calls.clear()
    assert book.check("b") == {"login": "saved", "enable": "saved"}
    assert sorted(c[2] for c in _reads(memory_keyring)) == ["cred/b/enable", "cred/b/login"]
    # 読んだ分だけ控えができた
    assert book.secret_states("a") == {"login": "saved"} and book.secret_states("b") == {"login": "saved", "enable": "saved"}
    assert PASSWORD not in _index_text(tmp_path)


def test_check_reports_unavailable_and_unknown_names(book, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD)
    with pytest.raises(CredentialsInputError):
        book.check("none")
    memory_keyring.fail_on.add("cred/a/login")
    with pytest.raises(KeyringUnavailable):
        book.check("a")


def test_set_secret_does_not_read_the_previous_value_in_the_ordinary_case(book, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    memory_keyring.calls.clear()
    book.set_secret("a", "Fake-Login-Pass-9")  # ふつうの入れ直し
    book.set_secret("a", "Fake-Enable-Pass-9", enable=True)  # 特権を持ったまま入れ直し
    assert _reads(memory_keyring) == []
    assert memory_keyring.items[(SERVICE, "cred/a/login")] == "Fake-Login-Pass-9"


def test_set_secret_reads_the_previous_value_only_when_credentials_toml_changes(book, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD)
    memory_keyring.calls.clear()
    book.set_secret("a", ENABLE, enable=True)  # 特権を持たない→持つ：ファイルが変わるので、戻すための前の値を読む
    assert [c[2] for c in _reads(memory_keyring)] == ["cred/a/enable"]


def test_a_failed_toml_write_restores_the_previous_value_and_the_note(book, tmp_path: Path, memory_keyring, monkeypatch):
    from commandpilot.settings.credentials import book as book_module

    book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    monkeypatch.setattr(book_module, "save_credentials", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        book.set_secret("a", None, enable=True)  # 特権を外す途中で失敗
    assert memory_keyring.items[(SERVICE, "cred/a/enable")] == ENABLE  # 戻った
    assert SecretIndex.in_dir(tmp_path).lookup(SERVICE, "cred/a/enable").saved is True


def test_removing_the_enable_or_passphrase_notes_missing(book, tmp_path: Path, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    book.set_secret("a", None, enable=True)
    assert book.secret_states("a") == {"login": "saved"}  # 特権を外した：欄が消える
    index = SecretIndex.in_dir(tmp_path)
    assert index.lookup(SERVICE, "cred/a/enable").saved is False  # 控えは「未設定」
    book.add("k", "ops", AUTH_KEY_FILE, PHRASE, key_file="/keys/id_example")
    book.set_secret("k", None)
    assert book.secret_states("k") == {"ssh_key_passphrase": "missing"}
    book.set_secret("k", PHRASE)
    assert book.secret_states("k") == {"ssh_key_passphrase": "saved"}


def test_renaming_carries_the_note_and_forgets_the_old_name(book, tmp_path: Path, memory_keyring):
    book.add("old", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    book.update("old", new_name="new")
    index = SecretIndex.in_dir(tmp_path)
    assert book.secret_states("new") == {"login": "saved", "enable": "saved"}
    assert index.lookup(SERVICE, "cred/old/login") is None and index.lookup(SERVICE, "cred/old/enable") is None
    assert "cred/old/" not in _index_text(tmp_path)


def test_removing_leaves_no_entry_behind(book, tmp_path: Path, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    book.add("b", "admin", AUTH_PASSWORD, PASSWORD)
    book.remove("a")
    text = _index_text(tmp_path)
    assert "cred/a/" not in text and "cred/b/login" in text


def test_a_mismatch_is_repaired_when_the_secret_is_used(book, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    memory_keyring.items.clear()  # 控えは保存済みのまま、ほかのアプリで消した
    assert book.secret_states("a") == {"login": "saved", "enable": "saved"}  # 表示は控えのまま（読まない）
    assert book.read_secret("a", "login") is None  # 使うときに分かる
    assert book.known_secrets("a") == ()  # 伏せ字の既知の秘密も、読んだ結果で直す
    assert book.secret_states("a") == {"login": "missing", "enable": "missing"}
    memory_keyring.items[(SERVICE, "cred/a/login")] = PASSWORD  # 逆：控えは未設定のまま、ほかのアプリで入れた
    assert book.secret_states("a")["login"] == "missing"
    assert book.read_secret("a", "login") == PASSWORD
    assert book.secret_states("a")["login"] == "saved"


def test_the_memory_modes_do_not_write_the_file_and_read_the_memory(tmp_path: Path, memory_keyring):
    index = SecretIndex.in_dir(tmp_path)
    switchable = SwitchableSecretStore(SERVICE, index)
    switchable.use_memory(MemorySecretStore(SERVICE))
    book = CredentialBook(tmp_path / "credentials.toml", None, switchable)
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    assert not (tmp_path / INDEX_NAME).exists()  # ファイルを書かない（再起動の後に嘘の「保存済み」を残さない）
    assert book.secret_states("a") == {"login": "saved", "enable": "saved"}  # メモリを読む
    assert book.check("a") == {"login": "saved", "enable": "saved"}
    assert memory_keyring.calls == []  # OS の保管庫には触れない
    book.set_secret("a", None, enable=True)
    assert book.secret_states("a") == {"login": "saved"}
    assert not (tmp_path / INDEX_NAME).exists()


def test_for_locations_uses_a_noted_store(tmp_path: Path, memory_keyring):
    from commandpilot.settings.paths import resolve_locations

    locations = resolve_locations(environ={"COMMANDPILOT_DATA": str(tmp_path)})
    book = CredentialBook.for_locations(locations)
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD)
    assert (tmp_path / INDEX_NAME).is_file()
    store = IndexedSecretStore(SERVICE, SecretIndex.in_dir(tmp_path))
    assert CredentialBook.for_locations(locations, store).secret_states("a") == {"login": "saved"}


def test_the_note_is_valid_json_with_only_names_flags_and_dates(book, tmp_path: Path, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    data = json.loads(_index_text(tmp_path))
    for item in data["secrets"]:
        assert set(item) == {"service", "username", "saved", "recorded_at", "tail"} and item["tail"] is None


def test_the_auto_login_reads_only_that_credential(book, tmp_path: Path, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    book.add("b", "admin", AUTH_PASSWORD, PASSWORD)
    devices = tmp_path / "devices.json"
    save_devices(devices, DeviceList(roots=[Folder("本社")], devices=[
        Device("sw1", "192.0.2.10", "ssh", 22, None, "utf-8", None, ("本社",), credential="a")]))
    memory_keyring.calls.clear()
    loaded = CredentialBook(tmp_path / "credentials.toml", devices)
    from commandpilot.settings.devices.store import load_devices

    device_list = load_devices(devices)
    loaded.known_secrets_for_device(device_list, device_list.devices[0])
    assert {c[2] for c in _reads(memory_keyring)} <= {"cred/a/login", "cred/a/enable", "cred/a/ssh_key_passphrase"}
    assert all("cred/b/" not in c[2] for c in memory_keyring.calls)
