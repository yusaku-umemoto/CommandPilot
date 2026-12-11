"""パスワードなし（ユーザー名の後、Enter だけでログインする機器。Si-R の admin など。決定者 2026-12-09）。値はすべて架空。

- 空のパスワードは、打ち忘れと分けるため「パスワードなし」の印があるときだけ受け付ける（印が無い空は今までどおり断る）
- 保管庫には印（EMPTY_PASSWORD_MARK）を入れ、読むと空に戻る
- 自動ログインは、パスワードの合図で Enter だけ送る
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.settings.credentials.book import AUTH_KEY_FILE, AUTH_PASSWORD, CredentialBook, CredentialsInputError
from commandpilot.settings.credentials.errors import SecretValueRejected
from commandpilot.settings.credentials.store import EMPTY_PASSWORD_MARK
from tests.test_cli_credentials import SERVICE, SecretScript, run

PASSWORD = "Fake-Login-Pass-1"
LOGIN_KEY = (SERVICE, "cred/sir/login")


@pytest.fixture
def book(tmp_path: Path) -> CredentialBook:
    return CredentialBook(tmp_path / "credentials.toml", tmp_path / "devices.json")


def test_add_with_no_password_stores_the_mark_and_reads_back_empty(book, memory_keyring):
    book.add("sir", "admin", AUTH_PASSWORD, "", no_password=True)
    assert memory_keyring.items[LOGIN_KEY] == EMPTY_PASSWORD_MARK
    assert book.known_secrets("sir") == ()  # 空は伏せ字に渡さない（全部を伏せてしまわない）


def test_an_empty_password_without_the_mark_is_still_refused(book, memory_keyring):
    with pytest.raises(SecretValueRejected):
        book.add("sir", "admin", AUTH_PASSWORD, "")
    assert LOGIN_KEY not in memory_keyring.items


@pytest.mark.parametrize(("auth", "secret"), [(AUTH_PASSWORD, PASSWORD), (AUTH_KEY_FILE, None)])
def test_the_mark_is_only_for_an_empty_password_credential(book, memory_keyring, auth, secret):
    with pytest.raises(CredentialsInputError):
        book.add("sir", "admin", auth, secret, key_file="/home/user/.ssh/id_ed25519" if auth == AUTH_KEY_FILE else None,
                 no_password=True)


def test_set_secret_can_switch_to_no_password_and_back(book, memory_keyring):
    book.add("sir", "admin", AUTH_PASSWORD, PASSWORD)
    with pytest.raises(SecretValueRejected):
        book.set_secret("sir", None)
    book.set_secret("sir", None, no_password=True)
    assert memory_keyring.items[LOGIN_KEY] == EMPTY_PASSWORD_MARK
    book.set_secret("sir", PASSWORD)
    assert memory_keyring.items[LOGIN_KEY] == PASSWORD
    with pytest.raises(CredentialsInputError):
        book.set_secret("sir", None, enable=True, no_password=True)


# ---- 画面の口 ----


def test_the_screen_adds_no_password_only_with_the_checkbox(tmp_path: Path, memory_keyring):
    from tests.gui.test_bridge_credentials import Rig

    rig = Rig(tmp_path, credentials_file=tmp_path / "s" / "credentials.toml", devices_file=tmp_path / "s" / "devices.json")
    try:
        base = {"name": "sir", "username": "admin", "auth": "password", "key_file": "", "secret": "", "enable": ""}
        assert rig.api.credentials_add(dict(base))["ok"] is False
        assert rig.api.credentials_add({**base, "no_password": True})["ok"] is True
        assert memory_keyring.items[LOGIN_KEY] == EMPTY_PASSWORD_MARK
        assert rig.api.credentials_set_secret("sir", "password", PASSWORD)["ok"] is True
        assert rig.api.credentials_set_secret("sir", "no_password", "")["ok"] is True
        assert memory_keyring.items[LOGIN_KEY] == EMPTY_PASSWORD_MARK
    finally:
        rig.close()


# ---- CLI ----


def test_the_cli_asks_before_saving_an_empty_password(tmp_path: Path, memory_keyring):
    code, _, err = run(["credentials", "add", "sir"], tmp_path, typed="admin\n\nn\n", secrets=SecretScript("", ""))
    assert code != 0 and "何も書いていません" in err and LOGIN_KEY not in memory_keyring.items
    code, _, err = run(["credentials", "add", "sir"], tmp_path, typed="admin\n\ny\n", secrets=SecretScript("", ""))
    assert code == 0 and "追加しました：sir" in err
    assert memory_keyring.items[LOGIN_KEY] == EMPTY_PASSWORD_MARK


# ---- 自動ログイン（Telnet の偽のサーバー）----


def test_the_auto_login_sends_only_the_enter_for_no_password(tmp_path: Path):
    from commandpilot.terminal.login_watch import LoginSpec
    from tests.terminal.fake_login_server import FakeLoginServer
    from tests.terminal.fakes import wait_until
    from tests.terminal.login_rig import USERNAME, LoginRig

    server = FakeLoginServer(b"Si-R login: ", (b"Password: ", b"Si-R# "), hold_greeting=True)
    rig = LoginRig(tmp_path, server, LoginSpec(credential="sir", username=USERNAME, read_password=lambda: ""), kind="telnet",
                   login_options=None, release=False)
    try:
        server.release()
        # 偽のサーバーの「行」は空の行を数えないので、届いたバイトで見る（ユーザー名と Enter、その後に Enter だけ）
        assert wait_until(lambda: server.received_bytes().endswith(USERNAME.encode() + b"\r\r"))
        assert wait_until(lambda: rig.watch.auto_finished)
        assert rig.notices() == []
    finally:
        rig.close()
        server.close()
