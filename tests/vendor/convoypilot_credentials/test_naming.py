"""写した名前の決まりのテスト（ConvoyPilot の tests/credentials/test_naming_values.py のうち、写した部分）。

期待値を CommandPilot の名前（service・広げた文字）に直した。種別の組・名前の判定・keyring の service と username を見る。
一時の秘密（job・otp・ftp）と LLM のキーの名前・保存する値の検査（check_secret_value）は写していないので、そのテストも写さない。
"""

from __future__ import annotations

import sys

import pytest

from commandpilot.settings.credentials.naming import (
    ANSWER_TYPES,
    CREDENTIAL_TYPES,
    DEVICE_BOUND_TYPES,
    INDEXED_TYPES,
    USERNAME_TYPES,
    check_ref,
    credential_username,
    is_valid_ref,
    keyring_service,
    ref_key,
)

# ---- 種別


def test_type_tuples():
    # 写し元の8つのうち、job_secret（一時の秘密）は写していない
    assert CREDENTIAL_TYPES == ("login", "enable", "admin", "ssh_key_passphrase", "jump_login",
                                "console_server_login", "config_secret")
    assert INDEXED_TYPES == CREDENTIAL_TYPES
    assert DEVICE_BOUND_TYPES == ("login", "enable", "admin", "ssh_key_passphrase", "jump_login",
                                  "console_server_login")
    assert ANSWER_TYPES == ("login", "enable", "admin")
    assert USERNAME_TYPES == ("login", "jump_login", "console_server_login")


# ---- 参照名（写し元は小文字の英数字と . _ - の64文字まで。CommandPilot は日本語・大文字も許す）


@pytest.mark.parametrize("ref", ["example-admin", "default", "a", "0.x_y-z", "a" * 64, "本社コア用", "コア_1", "Upper", "々a"])
def test_valid_refs(ref):
    assert is_valid_ref(ref)


@pytest.mark.parametrize("ref", ["Bad Name", "-x", ".x", "_x", "a" * 65, "", "a/b", "a\tb", "a\nb", "a\x00", "job:ftp-password",
                                 None, 5, "ｆｕｌｌ"])
def test_invalid_refs(ref):
    assert not is_valid_ref(ref)


def test_check_ref_puts_the_name_in_nfkc_form():
    assert check_ref("ｆｕｌｌ") == "full"
    assert check_ref("  本社コア用 ") == "本社コア用"
    for bad in ("a/b", "a" * 65, "x\ty", "", "-x", 3):
        with pytest.raises(ValueError):
            check_ref(bad)


def test_the_error_does_not_contain_the_name():
    with pytest.raises(ValueError) as caught:
        check_ref("秘密の名前/x")
    assert "秘密の名前" not in str(caught.value)


def test_ref_key_ignores_case():
    assert ref_key("Core") == ref_key("core") and ref_key("本社") != ref_key("支社")


# ---- keyring の service と username


def test_keyring_service(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert keyring_service() == "CommandPilot-dev"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert keyring_service() == "CommandPilot"


def test_the_service_is_not_convoypilots():
    """ADR-0005 決定5：ConvoyPilot と keyring の名前を分ける（共有しない）。"""
    assert "Convoy" not in keyring_service()


def test_credential_username():
    assert credential_username("example-admin", "enable") == "cred/example-admin/enable"
    assert credential_username("本社コア用", "login") == "cred/本社コア用/login"
    assert credential_username("default", "config_secret") == "cred/default/config_secret"
    for ref in ("Bad Name", "-x", "a" * 65, "a/b"):
        with pytest.raises(ValueError):
            credential_username(ref, "enable")
    with pytest.raises(ValueError):
        credential_username("example-admin", "job_secret")
