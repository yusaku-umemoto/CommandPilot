"""写した keyring の読み書き（store.py）のテスト。

写し元（ConvoyPilot 2e09088）には store.py だけを見るテストが無いので、CommandPilot が書いた（vendor.toml に書いた）。
keyring はメモリの backend（tests/conftest.py が差し替える）。
"""

from __future__ import annotations

import keyring.errors
import pytest

from commandpilot.settings.credentials.errors import KeyringUnavailable
from commandpilot.settings.credentials.store import EMPTY_PASSWORD_MARK, SecretStore

FAKE = "fake-Pass-1"


def test_set_then_get(memory_keyring):
    store = SecretStore()
    store.set("cred/x/login", FAKE)
    assert store.get("cred/x/login") == FAKE
    assert memory_keyring.items == {("CommandPilot-dev", "cred/x/login"): FAKE}


def test_get_returns_none_when_missing():
    assert SecretStore().get("cred/none/login") is None


def test_the_service_can_be_given():
    store = SecretStore("CommandPilot")
    store.set("u", FAKE)
    assert SecretStore("CommandPilot-dev").get("u") is None and store.get("u") == FAKE


def test_empty_password_is_stored_as_a_mark_and_read_back_as_empty(memory_keyring):
    store = SecretStore()
    store.set_empty("cred/x/login")
    assert memory_keyring.items[("CommandPilot-dev", "cred/x/login")] == EMPTY_PASSWORD_MARK
    assert store.get("cred/x/login") == ""
    assert "convoypilot" not in EMPTY_PASSWORD_MARK


def test_delete_returns_true_when_deleted_and_false_when_missing():
    store = SecretStore()
    store.set("cred/x/login", FAKE)
    assert store.delete("cred/x/login") is True
    assert store.get("cred/x/login") is None
    assert store.delete("cred/x/login") is False


@pytest.mark.parametrize("operation", ["get", "set", "delete"])
def test_keyring_failures_become_keyring_unavailable_without_the_value(memory_keyring, operation):
    store = SecretStore()
    store.set("cred/x/login", FAKE)
    memory_keyring.fail_next = keyring.errors.KeyringError
    call = {"get": lambda: store.get("cred/x/login"), "set": lambda: store.set("cred/x/login", FAKE),
            "delete": lambda: store.delete("cred/x/login")}[operation]
    with pytest.raises(KeyringUnavailable) as caught:
        call()
    text = str(caught.value)
    assert "cred/x/login" in text and "KeyringError" in text and FAKE not in text
    assert FAKE not in repr(caught.value)


def test_repr_has_no_secret():
    store = SecretStore()
    store.set("u", FAKE)
    assert FAKE not in repr(store)
