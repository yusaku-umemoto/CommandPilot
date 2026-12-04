"""設定の取り込み（REQ-93 の3）：認証情報の名前の大文字・小文字だけが違うときに、保存済みのパスワードを失わない。

保管庫は3つで試す：大文字・小文字を区別する（Mac）、区別しない（単純な形）、Windows の資格情報マネージャー（keyring の Windows の部品と同じ置き方）。
値はすべて架空。
"""

from __future__ import annotations

from pathlib import Path

import keyring
import keyring.errors
import pytest

from commandpilot.safety.transfer import importing
from commandpilot.safety.transfer.common import TransferError
from commandpilot.settings.credentials.book import Credential, load_credentials, save_credentials
from commandpilot.settings.secret_index import SecretIndex
from commandpilot.settings.storage.indexed_secrets import IndexedSecretStore
from commandpilot.settings.transfer import bundle as bundles
from tests.test_config_import import apply, export, prepare
from tests.transfer_support import Home
from tests.vendor.convoypilot_credentials.helpers import MemoryKeyring

OLD = "Fake-Old-Pass-1"
OLD_ENABLE = "Fake-Old-Enable-2"
NEW = "Fake-New-Pass-3"


class FoldingKeyring(MemoryKeyring):
    """名前の大文字・小文字を区別しない保管庫。"""

    def get_password(self, service, username):
        return super().get_password(service, username.casefold())

    def set_password(self, service, username, password):
        super().set_password(service, username.casefold(), password)

    def delete_password(self, service, username):
        super().delete_password(service, username.casefold())


class WindowsLikeKeyring(MemoryKeyring):
    """keyring の Windows の部品（WinVaultKeyring）と同じ置き方。最後に入れた1件は service の名前、ほかは ``username@service``。
    置き場所の名前は大文字・小文字を区別せず、中のユーザー名は区別する。"""

    def __init__(self) -> None:
        super().__init__()
        self.slots: dict[str, tuple[str, str]] = {}

    def _find(self, service, username):
        found = self.slots.get(service.casefold())
        if found is None or found[0] != username:
            found = self.slots.get(f"{username}@{service}".casefold())
        return found

    def get_password(self, service, username):
        found = self._find(service, username)
        return found[1] if found else None

    def set_password(self, service, username, password):
        before = self.slots.get(service.casefold())
        if before is not None:
            self.slots[f"{before[0]}@{service}".casefold()] = before
        self.slots[service.casefold()] = (username, password)

    def delete_password(self, service, username):
        deleted = False
        for target in (service, f"{username}@{service}"):
            found = self.slots.get(target.casefold())
            if found is not None and found[0] == username:
                del self.slots[target.casefold()]
                deleted = True
        if not deleted:
            raise keyring.errors.PasswordDeleteError(service)


@pytest.fixture(params=[MemoryKeyring, FoldingKeyring, WindowsLikeKeyring])
def vault(request):
    before = keyring.get_keyring()
    backend = request.param()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(before)


def home(root: Path, name: str, *, username: str = "netops", enable: bool = True, secrets: dict[str, str] | None = None) -> Home:
    made = Home(root)
    made.credentials_file.parent.mkdir(parents=True, exist_ok=True)
    made.store = IndexedSecretStore(made.store.service, SecretIndex.beside(made.credentials_file))
    save_credentials(made.credentials_file, (Credential(name, username, "password", None, enable),))
    for kind, value in (secrets or {}).items():
        made.store.set(f"cred/{name}/{kind}", value)
    return made


def saved_names(h: Home) -> set[str]:
    return {e.username for e in h.store.index.entries() if e.saved}


def run(source: Home, target: Home, kinds=bundles.DEFAULT_KINDS):
    return apply(target, prepare(target, export(source, kinds)))


def test_a_file_without_passwords_keeps_the_saved_ones_under_the_new_spelling(vault, tmp_path: Path):
    target = home(tmp_path / "b", "Admin", secrets={"login": OLD, "enable": OLD_ENABLE})
    outcome = run(home(tmp_path / "a", "admin"), target)
    assert [c.name for c in load_credentials(target.credentials_file)] == ["admin"]
    assert target.store.get("cred/admin/login") == OLD and target.store.get("cred/admin/enable") == OLD_ENABLE
    assert outcome.missing_passwords == ()
    assert saved_names(target) == {"cred/admin/login", "cred/admin/enable"}
    if type(vault) is MemoryKeyring:
        assert target.store.get("cred/Admin/login") is None  # 古い書き方の秘密を残さない


def test_passwords_in_the_file_survive_the_removal_of_the_old_spelling(vault, tmp_path: Path):
    target = home(tmp_path / "b", "Admin", secrets={"login": OLD, "enable": OLD_ENABLE})
    run(home(tmp_path / "a", "admin", secrets={"login": NEW}), target, bundles.ALL_KINDS)
    assert target.store.get("cred/admin/login") == NEW  # ファイルの値
    assert target.store.get("cred/admin/enable") == OLD_ENABLE  # ファイルに無い分は引き継ぐ
    for kind in ("login", "enable"):  # 消したら、前の値は出てこない
        target.store.delete(f"cred/admin/{kind}")
        assert target.store.get(f"cred/admin/{kind}") is None


def test_an_empty_password_is_carried_over_as_empty(vault, tmp_path: Path):
    target = home(tmp_path / "b", "Admin", enable=False)
    target.store.set_empty("cred/Admin/login")
    run(home(tmp_path / "a", "admin", enable=False), target)
    assert target.store.get("cred/admin/login") == ""


def test_another_username_does_not_get_the_old_password(vault, tmp_path: Path):
    target = home(tmp_path / "b", "Admin", secrets={"login": OLD, "enable": OLD_ENABLE})
    outcome = run(home(tmp_path / "a", "admin", username="someone-else"), target)
    for name in ("admin", "Admin"):
        assert target.store.get(f"cred/{name}/login") is None and target.store.get(f"cred/{name}/enable") is None
    assert [m.name for m in outcome.missing_passwords] == ["admin"] and saved_names(target) == set()


def test_the_enable_password_is_not_carried_over_when_the_file_has_none(vault, tmp_path: Path):
    target = home(tmp_path / "b", "Admin", secrets={"login": OLD, "enable": OLD_ENABLE})
    run(home(tmp_path / "a", "admin", enable=False), target)
    assert target.store.get("cred/admin/login") == OLD
    assert target.store.get("cred/admin/enable") is None and target.store.get("cred/Admin/enable") is None


def test_a_failed_read_changes_nothing(vault, tmp_path: Path, monkeypatch):
    target = home(tmp_path / "b", "Admin", secrets={"login": OLD, "enable": OLD_ENABLE})
    prepared = prepare(target, export(home(tmp_path / "a", "admin")))
    real = target.store.get

    def locked(username):
        if username == "cred/Admin/enable":
            raise importing.KeyringUnavailable(username, "locked")
        return real(username)

    with monkeypatch.context() as patch:
        patch.setattr(target.store, "get", locked)
        with pytest.raises(TransferError):
            apply(target, prepared)
    assert [c.name for c in load_credentials(target.credentials_file)] == ["Admin"]
    assert target.store.get("cred/Admin/login") == OLD and target.store.get("cred/Admin/enable") == OLD_ENABLE


def test_a_failed_write_of_the_list_keeps_the_old_password(vault, tmp_path: Path, monkeypatch):
    target = home(tmp_path / "b", "Admin", secrets={"login": OLD, "enable": OLD_ENABLE})
    prepared = prepare(target, export(home(tmp_path / "a", "admin")))

    def broken(path, items):
        raise importing.CredentialsFileError("書けません")

    monkeypatch.setattr(importing, "save_credentials", broken)
    with pytest.raises(TransferError):
        apply(target, prepared)
    assert [c.name for c in load_credentials(target.credentials_file)] == ["Admin"]
    assert target.store.get("cred/Admin/login") == OLD and target.store.get("cred/Admin/enable") == OLD_ENABLE


def test_a_failed_write_of_the_list_never_gives_the_old_user_someone_elses_password(vault, tmp_path: Path, monkeypatch):
    target = home(tmp_path / "b", "Admin", secrets={"login": OLD})
    prepared = prepare(target, export(home(tmp_path / "a", "Admin", username="someone-else", secrets={"login": NEW}), bundles.ALL_KINDS))

    def broken(path, items):
        raise importing.CredentialsFileError("書けません")

    monkeypatch.setattr(importing, "save_credentials", broken)
    with pytest.raises(TransferError):
        apply(target, prepared)
    assert load_credentials(target.credentials_file)[0].username == "netops"
    assert target.store.get("cred/Admin/login") != NEW


def test_a_leftover_secret_under_the_new_spelling_is_not_used(vault, tmp_path: Path):
    target = home(tmp_path / "b", "Admin", enable=False)
    target.store.set("cred/admin/login", "Fake-Leftover-9")
    if target.store.get("cred/Admin/login") is not None:
        pytest.skip("大文字・小文字を区別しない保管庫では、残りと今の値は同じもの")
    outcome = run(home(tmp_path / "a", "admin", enable=False), target)
    assert target.store.get("cred/admin/login") is None and [m.name for m in outcome.missing_passwords] == ["admin"]


@pytest.mark.parametrize("nth", range(1, 5))
def test_a_single_failure_after_the_list_is_written_does_not_lose_the_passwords(vault, tmp_path: Path, monkeypatch, nth: int):
    """一覧を書いた後の片付け（古い書き方を消す）の途中で、保管庫が1回だけ失敗しても、引き継いだパスワードは残る。"""
    target = home(tmp_path / "b", "Admin", secrets={"login": OLD, "enable": OLD_ENABLE})
    prepared = prepare(target, export(home(tmp_path / "a", "admin")))
    count = {"n": 0, "on": False}
    real_save = importing.save_credentials

    def save(path, items):
        real_save(path, items)
        count["on"] = True

    monkeypatch.setattr(importing, "save_credentials", save)
    for name in ("get", "set", "delete"):
        real = getattr(target.store, name)

        def flaky(*args, real=real):
            if count["on"]:
                count["n"] += 1
                if count["n"] == nth:
                    raise importing.KeyringUnavailable(str(args[0]), "busy")
            return real(*args)

        monkeypatch.setattr(target.store, name, flaky)
    with pytest.raises(TransferError):
        apply(target, prepared)
    count["on"] = False
    assert target.store.get("cred/admin/login") == OLD and target.store.get("cred/admin/enable") == OLD_ENABLE
