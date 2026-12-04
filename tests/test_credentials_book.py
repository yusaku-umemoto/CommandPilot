"""資格情報の一覧（credentials.toml）と、秘密を keyring にだけ置く中心の処理（REQ-23）。値はすべて架空。keyring はメモリ。"""

from __future__ import annotations

import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.safety.masking import mask_text
from commandpilot.settings.credentials.book import (
    AUTH_KEY_FILE,
    AUTH_PASSWORD,
    Credential,
    CredentialBook,
    CredentialsFileError,
    CredentialsInputError,
    check_secret,
    load_credentials,
    render_credentials,
    save_credentials,
)
from commandpilot.settings.credentials.errors import KeyringUnavailable, SecretValueRejected
from commandpilot.settings.credentials.store import SecretStore
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import DevicesFileError, load_devices, save_devices

PASSWORD = "Fake-Login-Pass-1"
ENABLE = "Fake-Enable-Pass-2"
PHRASE = "fake-key-passphrase-3"
SERVICE = "CommandPilot-dev"


@pytest.fixture
def paths(tmp_path: Path):
    return tmp_path / "credentials.toml", tmp_path / "devices.json"


@pytest.fixture
def book(paths) -> CredentialBook:
    return CredentialBook(paths[0], paths[1])


def _keyring_keys(memory_keyring) -> set[str]:
    return {username for (service, username) in memory_keyring.items if service == SERVICE}


def _save_devices_using(path: Path, **uses: str | None) -> None:
    """機器 name=資格情報の名前 の機器を1つのフォルダに入れて書く。"""
    devices = [Device(name, f"192.0.2.{10 + i}", "ssh", 22, None, "utf-8", None, ("本社",), credential=ref)
               for i, (name, ref) in enumerate(uses.items())]
    save_devices(path, DeviceList(roots=[Folder("本社")], devices=devices))


# ---- 保存：ファイルに秘密を書かない。keyring にだけ入る ----


def test_the_file_has_no_secret_and_the_secrets_are_only_in_keyring(book, paths, memory_keyring):
    book.add("本社コア用", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    text = paths[0].read_text("utf-8")
    assert PASSWORD not in text and ENABLE not in text
    data = tomllib.loads(text)
    assert data["schema_version"] == "1"
    assert data["credential"] == [{"name": "本社コア用", "username": "admin", "auth": "password", "has_enable": True}]
    assert memory_keyring.items == {
        (SERVICE, "cred/本社コア用/login"): PASSWORD,
        (SERVICE, "cred/本社コア用/enable"): ENABLE,
    }


def test_a_key_file_credential_keeps_the_path_in_the_file_and_the_passphrase_in_keyring(book, paths, memory_keyring):
    book.add("鍵用", "ops", AUTH_KEY_FILE, PHRASE, key_file="~/.ssh/id_example")
    assert PHRASE not in paths[0].read_text("utf-8")
    [item] = book.list()
    assert item == Credential("鍵用", "ops", "key_file", "~/.ssh/id_example", False)
    assert memory_keyring.items == {(SERVICE, "cred/鍵用/ssh_key_passphrase"): PHRASE}
    book.add("鍵だけ", "ops", AUTH_KEY_FILE, None, key_file="/keys/other")  # パスフレーズなし
    assert (SERVICE, "cred/鍵だけ/ssh_key_passphrase") not in memory_keyring.items


def test_removing_deletes_from_both_places(book, paths, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    book.add("b", "admin", AUTH_PASSWORD, "Fake-Other-Pass-9")
    removed = book.remove("a")
    assert removed.name == "a"
    assert [c.name for c in book.list()] == ["b"]
    assert _keyring_keys(memory_keyring) == {"cred/b/login"}
    assert "a" not in [c.name for c in load_credentials(paths[0])]


def test_a_keyring_failure_on_removal_keeps_the_file(book, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD)
    memory_keyring.fail_on = {"cred/a/login"}
    memory_keyring.fail_on_ops = {"delete"}
    with pytest.raises(KeyringUnavailable) as caught:
        book.remove("a")
    assert PASSWORD not in str(caught.value)
    assert [c.name for c in book.list()] == ["a"]  # ファイルは変えない


def test_keyring_failure_while_adding_leaves_nothing(book, paths, memory_keyring):
    memory_keyring.fail_on = {"cred/a/enable"}
    memory_keyring.fail_on_ops = {"set"}
    with pytest.raises(KeyringUnavailable):
        book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    assert not paths[0].exists()
    assert memory_keyring.items == {}  # 先に書いた login も消して戻す


def test_a_file_write_failure_while_adding_removes_what_was_written_to_keyring(book, paths, memory_keyring):
    paths[0].mkdir()  # credentials.toml を置く場所がフォルダになっていて、置き換えられない
    with pytest.raises(CredentialsFileError):
        book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    assert memory_keyring.items == {}


# ---- 名前の決まり ----


def test_name_rules(book):
    book.add("本社コア用", "admin", AUTH_PASSWORD, PASSWORD)
    for bad in ("a/b", "a" * 65, "x\ty", "x\x00", "", " ", "-x"):
        with pytest.raises(CredentialsInputError) as caught:
            book.add(bad, "admin", AUTH_PASSWORD, PASSWORD)
        assert PASSWORD not in str(caught.value)
    book.add("a" * 64, "admin", AUTH_PASSWORD, PASSWORD)  # 64文字ちょうどは通る


def test_names_that_differ_only_by_case_collide(book, memory_keyring):
    book.add("Core", "admin", AUTH_PASSWORD, PASSWORD)
    with pytest.raises(CredentialsInputError, match="同じ名前"):
        book.add("core", "admin", AUTH_PASSWORD, PASSWORD)
    assert _keyring_keys(memory_keyring) == {"cred/Core/login"}  # 断られたので keyring にも書かない
    assert book.get("CORE").name == "Core"  # 引くときも大文字小文字を区別しない


def test_full_width_names_are_put_in_nfkc_form(book):
    created = book.add("ｃｏｒｅ１", "admin", AUTH_PASSWORD, PASSWORD)
    assert created.name == "core1"


def test_username_auth_and_key_file_rules(book):
    with pytest.raises(CredentialsInputError):
        book.add("a", " ", AUTH_PASSWORD, PASSWORD)
    with pytest.raises(CredentialsInputError):
        book.add("a", "ad\nmin", AUTH_PASSWORD, PASSWORD)
    with pytest.raises(CredentialsInputError):
        book.add("a", "admin", "token", PASSWORD)
    with pytest.raises(CredentialsInputError):
        book.add("a", "admin", AUTH_KEY_FILE, None)  # 鍵ファイルのパスが要る
    with pytest.raises(CredentialsInputError):
        book.add("a", "admin", AUTH_PASSWORD, PASSWORD, key_file="/keys/x")  # パスワードの種類にパスは付けない


# ---- 秘密の値の確かめ ----


@pytest.mark.parametrize("value, code", [("", "empty"), ("a" * 1025, "too_large"), ("a\nb", "forbidden_char"),
                                         ("a\tb", "forbidden_char"), ("a\x00b", "forbidden_char"),
                                         ("a\x7fb", "forbidden_char")])
def test_secret_value_rules(value, code):
    with pytest.raises(SecretValueRejected) as caught:
        check_secret(value)
    assert code in caught.value.errors and value not in str(caught.value) or value == ""
    assert "a" * 1025 not in repr(caught.value)


def test_secret_limits_are_inclusive_and_empty_is_only_allowed_when_asked():
    assert check_secret("a" * 1024) == "a" * 1024 and check_secret("x") == "x"
    assert check_secret("", allow_empty=True) == ""
    with pytest.raises(SecretValueRejected):
        check_secret(None)  # type: ignore[arg-type]


def test_the_login_password_cannot_be_empty(book, memory_keyring):
    with pytest.raises(SecretValueRejected):
        book.add("a", "admin", AUTH_PASSWORD, "")
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD)
    with pytest.raises(SecretValueRejected):
        book.set_secret("a", None)
    with pytest.raises(SecretValueRejected):
        book.set_secret("a", "")
    assert memory_keyring.items[(SERVICE, "cred/a/login")] == PASSWORD


# ---- 秘密を入れ直す ----


def test_set_secret_for_the_login_password_the_passphrase_and_enable(book, paths, memory_keyring):
    book.add("p", "admin", AUTH_PASSWORD, PASSWORD)
    book.add("k", "ops", AUTH_KEY_FILE, None, key_file="/keys/k")
    book.set_secret("p", "Fake-New-Pass-4")
    assert memory_keyring.items[(SERVICE, "cred/p/login")] == "Fake-New-Pass-4"
    updated = book.set_secret("k", PHRASE)  # 鍵ファイルの資格情報はパスフレーズ
    assert memory_keyring.items[(SERVICE, "cred/k/ssh_key_passphrase")] == PHRASE and not updated.has_enable
    book.set_secret("k", None)  # パスフレーズを持たない状態に戻す
    assert (SERVICE, "cred/k/ssh_key_passphrase") not in memory_keyring.items
    on = book.set_secret("p", ENABLE, enable=True)
    assert on.has_enable and memory_keyring.items[(SERVICE, "cred/p/enable")] == ENABLE
    assert tomllib.loads(paths[0].read_text("utf-8"))["credential"][0]["has_enable"] is True
    off = book.set_secret("p", None, enable=True)  # 特権のパスワードを持たない状態に戻す
    assert not off.has_enable and (SERVICE, "cred/p/enable") not in memory_keyring.items
    assert all(PASSWORD not in line and ENABLE not in line for line in paths[0].read_text("utf-8").splitlines())


def test_set_secret_restores_keyring_when_the_file_cannot_be_written(book, paths, memory_keyring, monkeypatch):
    book.add("p", "admin", AUTH_PASSWORD, PASSWORD)

    def broken(path, items):
        raise CredentialsFileError("credentials.toml: 書けません（テストで起こした失敗）")

    monkeypatch.setattr("commandpilot.settings.credentials.book.save_credentials", broken)
    with pytest.raises(CredentialsFileError):
        book.set_secret("p", ENABLE, enable=True)  # 特権のパスワードを足して、ファイルの印を書き換えようとして失敗
    assert (SERVICE, "cred/p/enable") not in memory_keyring.items  # 書いた特権のパスワードは戻した
    book.set_secret("p", "Fake-New-Pass-4")  # ログインのパスワードの入れ直しはファイルの印が変わらないので、ファイルは書かない（失敗しない）
    assert memory_keyring.items[(SERVICE, "cred/p/login")] == "Fake-New-Pass-4"


# ---- 名前を直す ----


def test_renaming_moves_keyring_items_and_rewrites_the_device_references(book, paths, memory_keyring):
    book.add("旧名", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    _save_devices_using(paths[1], sw1="旧名", sw2="旧名", sw3=None)
    result = book.update("旧名", new_name="新しい名前")
    assert result.credential.name == "新しい名前" and result.devices_updated == ("sw1", "sw2") and result.leftover == ()
    assert [c.name for c in book.list()] == ["新しい名前"]
    assert _keyring_keys(memory_keyring) == {"cred/新しい名前/login", "cred/新しい名前/enable"}  # 古い名前は消えた
    assert memory_keyring.items[(SERVICE, "cred/新しい名前/login")] == PASSWORD
    refs = {d.name: d.credential for d in load_devices(paths[1]).devices}
    assert refs == {"sw1": "新しい名前", "sw2": "新しい名前", "sw3": None}


def test_renaming_to_a_taken_name_or_a_bad_name_or_a_case_only_change_is_refused(book, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD)
    book.add("b", "admin", AUTH_PASSWORD, "Fake-Other-Pass-9")
    for new in ("B", "x/y", "A"):
        with pytest.raises(CredentialsInputError):
            book.update("a", new_name=new)
    assert _keyring_keys(memory_keyring) == {"cred/a/login", "cred/b/login"}


def test_an_old_name_that_cannot_be_deleted_is_reported_as_left_over(book, paths, memory_keyring):
    book.add("old", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    memory_keyring.fail_on = {"cred/old/enable"}
    memory_keyring.fail_on_ops = {"delete"}
    result = book.update("old", new_name="new")
    assert result.leftover == ("cred/old/enable",)
    assert any("残った" in note and "cred/old/enable" in note for note in result.notes)
    assert all(PASSWORD not in note and ENABLE not in note for note in result.notes)
    assert [c.name for c in book.list()] == ["new"]  # 新しい名前の側は書けている
    assert (SERVICE, "cred/new/login") in memory_keyring.items and (SERVICE, "cred/new/enable") in memory_keyring.items


def test_a_devices_json_write_failure_during_a_rename_restores_everything(book, paths, memory_keyring, monkeypatch):
    book.add("old", "admin", AUTH_PASSWORD, PASSWORD)
    _save_devices_using(paths[1], sw1="old")
    before = paths[0].read_text("utf-8")

    def broken(path, devices):
        raise DevicesFileError("devices.json: 書けません（テストで起こした失敗）")

    monkeypatch.setattr("commandpilot.settings.credentials.book.save_devices", broken)
    with pytest.raises(CredentialsFileError, match="名前は変わっていません"):
        book.update("old", new_name="new")
    assert paths[0].read_text("utf-8") == before  # 一覧は元のまま
    assert _keyring_keys(memory_keyring) == {"cred/old/login"}  # 書いた新しい名前は消した
    assert load_devices(paths[1]).devices[0].credential == "old"


def test_a_keyring_failure_while_copying_for_a_rename_changes_nothing(book, paths, memory_keyring):
    book.add("old", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    before = paths[0].read_text("utf-8")
    memory_keyring.fail_on = {"cred/new/enable"}
    memory_keyring.fail_on_ops = {"set"}
    with pytest.raises(KeyringUnavailable):
        book.update("old", new_name="new")
    assert paths[0].read_text("utf-8") == before
    assert _keyring_keys(memory_keyring) == {"cred/old/login", "cred/old/enable"}


def test_changing_only_the_username_does_not_touch_keyring(book, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD)
    memory_keyring.calls.clear()
    result = book.update("a", username="operator")
    assert result.credential.username == "operator" and memory_keyring.calls == []


def test_updating_an_unknown_name_is_refused(book):
    with pytest.raises(CredentialsInputError):
        book.update("none", username="x")


# ---- 消す前に、使っている機器の名前が出る ----


def test_devices_using_lists_the_devices_before_removal(book, paths):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD)
    book.add("b", "admin", AUTH_PASSWORD, "Fake-Other-Pass-9")
    _save_devices_using(paths[1], x="a", y="A", z="b", w=None)
    assert book.devices_using("a") == ("x", "y")  # 大文字小文字を区別しない
    assert book.devices_using("none") == ()


def test_an_unreadable_devices_json_is_reported_not_taken_for_no_devices(book, paths):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD)
    paths[1].write_text("not json", encoding="utf-8")
    names, unchecked = book.devices_using_report("a")
    assert names == () and unchecked is not None and "確認できません" in unchecked and str(paths[1]) in unchecked
    assert book.devices_using("a") == ()  # 古い口は空を返す（確かめには使わない）
    paths[1].unlink()
    assert book.devices_using_report("a") == ((), None)  # 機器一覧が無いのは、使っている機器が無いこと
    assert CredentialBook(paths[0], None).devices_using_report("a") == ((), None)


# ---- 読む・既知の秘密 ----


def test_reading_secrets_returns_none_when_missing_and_fails_loudly_when_keyring_is_down(book, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD)
    assert book.read_secret("a", "login") == PASSWORD
    assert book.read_secret("a", "enable") is None
    with pytest.raises(ValueError):
        book.read_secret("a", "job_secret")
    memory_keyring.fail_on = {"cred/a/login"}
    with pytest.raises(KeyringUnavailable):
        book.read_secret("a", "login")


def test_known_secrets_replace_in_the_masking_gate(book, paths):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    book.add("j", "jump", AUTH_PASSWORD, "Fake-Jump-Pass-5")
    known = book.known_secrets("a")
    assert set(known) == {PASSWORD, ENABLE}
    text = f"login with {PASSWORD} and enable {ENABLE} done"
    masked = mask_text(text, known_secrets=known)
    assert PASSWORD not in masked.text and ENABLE not in masked.text
    # 踏み台の段の資格情報も含む
    devices = DeviceList(roots=[Folder("本社")], devices=[
        Device("jump1", "192.0.2.5", "ssh", 22, None, "utf-8", None, ("本社",), credential="j"),
        Device("core", "192.0.2.6", "ssh", 22, None, "utf-8", None, ("本社",), jump_hosts=("jump1",), credential="a"),
    ])
    for_device = book.known_secrets_for_device(devices, devices.find_device("core"))
    assert set(for_device) == {PASSWORD, ENABLE, "Fake-Jump-Pass-5"}
    assert book.known_secrets("none") == ()


def test_known_secrets_skip_what_keyring_cannot_read(book, memory_keyring):
    book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    memory_keyring.fail_on = {"cred/a/enable"}
    assert book.known_secrets("a") == (PASSWORD,)


# ---- ファイルの読み書き ----


def test_a_missing_file_is_an_empty_list_and_is_not_created(book, paths):
    assert book.list() == () and not paths[0].exists()


def test_the_file_is_round_trippable_and_has_no_unknown_fields(tmp_path: Path):
    items = [Credential("a", "admin", "password", None, True), Credential("日本語", "u\"x\\y", "key_file", "C:\\keys\\id", False)]
    path = tmp_path / "credentials.toml"
    save_credentials(path, items)
    assert load_credentials(path) == tuple(items)
    assert render_credentials(items).startswith('schema_version = "1"\n')


@pytest.mark.parametrize("text", [
    'schema_version = "2"\n',
    "schema_version = 1\n",
    'schema_version = "1"\nunknown = 1\n',
    'schema_version = "1"\n[[credential]]\nname = "a"\nusername = "u"\nauth = "password"\n',  # has_enable が無い
    'schema_version = "1"\n[[credential]]\nname = "a"\nusername = "u"\nauth = "password"\nhas_enable = false\nextra = 1\n',
    'schema_version = "1"\n[[credential]]\nname = "a"\nusername = "u"\nauth = "oauth"\nhas_enable = false\n',
    'schema_version = "1"\n[[credential]]\nname = "a/b"\nusername = "u"\nauth = "password"\nhas_enable = false\n',
    'schema_version = "1"\n[[credential]]\nname = "a"\nusername = "u"\nauth = "password"\nhas_enable = "no"\n',
    'schema_version = "1"\n[[credential]]\nname = "a"\nusername = "u"\nauth = "password"\nhas_enable = false\n'
    '[[credential]]\nname = "A"\nusername = "u"\nauth = "password"\nhas_enable = false\n',  # 大文字小文字だけの違いの重なり
    "not toml [[[",
])
def test_bad_files_are_errors_that_show_the_place_and_not_the_values(tmp_path: Path, text: str):
    path = tmp_path / "credentials.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(CredentialsFileError) as caught:
        load_credentials(path)
    assert str(path) in str(caught.value)


def test_error_messages_do_not_contain_values_from_the_file(tmp_path: Path):
    path = tmp_path / "credentials.toml"
    path.write_text('schema_version = "1"\n[[credential]]\nname = "秘密の名前/x"\nusername = "secret-user"\n'
                    'auth = "password"\nhas_enable = false\n', encoding="utf-8")
    with pytest.raises(CredentialsFileError) as caught:
        load_credentials(path)
    assert "secret-user" not in str(caught.value) and "秘密の名前" not in str(caught.value)


def test_duplicate_names_cannot_be_written(tmp_path: Path):
    with pytest.raises(CredentialsInputError):
        save_credentials(tmp_path / "c.toml", [Credential("a", "u", "password"), Credential("A", "u", "password")])


# ---- 例外・repr に秘密が入らない ----


def test_no_secret_in_errors_reprs_or_results(book, memory_keyring):
    created = book.add("a", "admin", AUTH_PASSWORD, PASSWORD, enable=ENABLE)
    assert PASSWORD not in repr(created) and ENABLE not in repr(created)
    assert PASSWORD not in repr(book.list()) and PASSWORD not in repr(book.update("a", username="x"))
    assert PASSWORD not in repr(SecretStore()) and PASSWORD not in repr(book)
    memory_keyring.fail_next = RuntimeError
    with pytest.raises(RuntimeError):
        book.set_secret("a", "Fake-New-Pass-4")  # keyring 以外の失敗はそのまま（文に秘密は入らない）
    assert replace(created, name="b").name == "b"
