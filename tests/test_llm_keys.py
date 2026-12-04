"""API キーを OS の資格情報保管から読む（settings/llm_keys.py）。

偽の保管庫（メモリの表）を使うので、keyring が入っていなくても流れる。実際の保管庫には触らない。キーは架空の値。
"""

from __future__ import annotations

import sys

import pytest

from commandpilot.settings import llm_keys
from commandpilot.settings.llm_keys import FOUND, MISSING, UNAVAILABLE, KeyResult, read_api_key, service_name
from commandpilot.settings.secret_index import SecretIndex

KEY = "TEST-KEY-VAULT-0123456789-k1"
PROFILE_ID = "0123456789abcdef0123456789abcdef"


class MemoryKeyring:
    """keyring の get_password だけを持つ偽物。呼ばれた (service, username) を記録する。"""

    def __init__(self, store: dict[tuple[str, str], object] | None = None) -> None:
        self.store = store or {}
        self.calls: list[tuple[str, str]] = []

    def get_password(self, service: str, username: str):
        self.calls.append((service, username))
        return self.store.get((service, username))


def test_the_service_and_username_follow_adr_0005():
    assert llm_keys.SERVICE_TEMPLATE == "CommandPilot/LLM/{profile_id}/APIKey"
    assert llm_keys.USERNAME == "api_key"
    assert service_name(PROFILE_ID) == f"CommandPilot/LLM/{PROFILE_ID}/APIKey"
    assert service_name("default") == "CommandPilot/LLM/default/APIKey"


def test_reads_the_key_with_that_name_only():
    vault = MemoryKeyring({(f"CommandPilot/LLM/{PROFILE_ID}/APIKey", "api_key"): KEY, ("CommandPilot/LLM/default/APIKey", "api_key"): "other"})
    result = read_api_key(PROFILE_ID, loader=lambda: vault)
    assert result.status == FOUND and result.found and result.key == KEY
    assert vault.calls == [(f"CommandPilot/LLM/{PROFILE_ID}/APIKey", "api_key")]


def test_a_key_stored_under_another_name_is_not_read():
    vault = MemoryKeyring({("DriftPilot/LLM/default/APIKey", "api_key"): KEY, ("CommandPilot/LLM/default/APIKey", "other"): KEY})
    assert read_api_key("default", loader=lambda: vault) == KeyResult(MISSING)


@pytest.mark.parametrize("value", [None, "", "   ", "\n"])
def test_no_key_or_an_empty_key_is_missing(value):
    vault = MemoryKeyring({("CommandPilot/LLM/default/APIKey", "api_key"): value})
    result = read_api_key("default", loader=lambda: vault)
    assert result.status == MISSING and not result.found and result.key is None


def test_a_non_string_value_is_missing():
    vault = MemoryKeyring({("CommandPilot/LLM/default/APIKey", "api_key"): b"bytes"})
    assert read_api_key("default", loader=lambda: vault).status == MISSING


def test_the_key_is_returned_as_stored():
    vault = MemoryKeyring({("CommandPilot/LLM/default/APIKey", "api_key"): f"{KEY}\n"})
    assert read_api_key("default", loader=lambda: vault).key == f"{KEY}\n"  # 形の検査は送る側（llm check）がする


def test_a_vault_that_raises_is_unavailable_and_leaks_nothing():
    class Locked:
        def get_password(self, service, username):
            raise RuntimeError(f"vault is locked {KEY}")

    result = read_api_key("default", loader=lambda: Locked())
    assert result == KeyResult(UNAVAILABLE) and result.key is None
    assert KEY not in repr(result)


def test_a_loader_that_cannot_load_keyring_is_unavailable():
    def no_keyring():
        raise ImportError("No module named 'keyring'")

    assert read_api_key("default", loader=no_keyring).status == UNAVAILABLE


def test_without_the_keyring_package_it_is_unavailable(monkeypatch):
    monkeypatch.setitem(sys.modules, "keyring", None)  # import keyring が ImportError になる
    assert read_api_key("default").status == UNAVAILABLE


def test_the_default_loader_reads_keyring_lazily(monkeypatch):
    vault = MemoryKeyring({("CommandPilot/LLM/default/APIKey", "api_key"): KEY})
    monkeypatch.setitem(sys.modules, "keyring", vault)
    assert read_api_key("default").key == KEY


def test_the_key_is_not_in_the_repr_of_the_result():
    assert KEY not in repr(KeyResult(FOUND, KEY))


def test_importing_the_module_does_not_import_keyring():
    import subprocess

    code = "import sys; sys.modules['keyring'] = None; import commandpilot.settings.llm_keys"
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=root, env={"PYTHONPATH": str(root / "src")}, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


# --- 入れる・消す・見せ方（REQ-57 A-2）。偽の保管庫（メモリの表）。キーは架空 ---


class WritableKeyring(MemoryKeyring):
    """get・set・delete を持つ偽の保管庫。操作の記録（ops）と、失敗の差し込みができる。"""

    def __init__(self, store=None, *, fail_on: str | None = None, delete_keeps: bool = False) -> None:
        super().__init__(store)
        self.ops: list[str] = []
        self.fail_on = fail_on
        self.delete_keeps = delete_keeps

    def set_password(self, service: str, username: str, value: str) -> None:
        self.ops.append("set")
        if self.fail_on == "set":
            raise RuntimeError(f"vault said: {value}")  # 例外の本文にキーが入っても、文には出さない
        self.store[(service, username)] = value

    def delete_password(self, service: str, username: str) -> None:
        self.ops.append("delete")
        if self.fail_on == "delete":
            raise RuntimeError(f"vault said: {self.store.get((service, username))}")
        if not self.delete_keeps:
            self.store.pop((service, username), None)


NEW_KEY = "TEST-KEY-WRITE-9876543210-k2"
SERVICE = f"CommandPilot/LLM/{PROFILE_ID}/APIKey"


def test_save_puts_the_trimmed_key_under_the_adr_0005_name_and_returns_no_key():
    vault = WritableKeyring()
    result = llm_keys.save_api_key(PROFILE_ID, f"  {NEW_KEY}\n", loader=lambda: vault, platform="darwin")
    assert result.ok and vault.store == {(SERVICE, "api_key"): NEW_KEY}  # 前後の空白は落として入れる
    assert NEW_KEY not in result.message and "Mac キーチェーン" in result.message


@pytest.mark.parametrize("text", ["", "   ", "short", "a" * 7, "has space inside-1234", "tab\tinside-12345", "new\nline-1234567"])
def test_save_refuses_a_key_of_the_wrong_shape_without_touching_the_vault(text: str):
    vault = WritableKeyring()
    result = llm_keys.save_api_key(PROFILE_ID, text, loader=lambda: vault)
    assert not result.ok and vault.ops == [] and vault.store == {}
    assert llm_keys.validate_key(text) == result.message


def test_the_length_rule_is_8_to_2560_after_trimming_and_the_message_carries_only_the_length():
    assert llm_keys.validate_key("a" * 8) is None and llm_keys.validate_key("a" * 2560) is None
    assert llm_keys.validate_key("a" * 7) is not None and llm_keys.validate_key("a" * 2561) is not None
    message = llm_keys.validate_key("SECRET9")  # 7文字
    assert message is not None and "SECRET9" not in message and "7 文字" in message and "8〜2560" in message
    assert llm_keys.validate_key(" " + "a" * 8 + " ") is None  # 空白は落としてから数える


def test_save_refuses_a_badly_formed_profile_id():
    vault = WritableKeyring()
    for bad in ("../x", "DEFAULT", "g" * 32, ""):
        assert not llm_keys.save_api_key(bad, NEW_KEY, loader=lambda: vault).ok
        assert not llm_keys.delete_api_key(bad, loader=lambda: vault).ok
    assert vault.ops == []


def test_a_failure_message_has_only_the_exception_type_never_its_text():
    vault = WritableKeyring(fail_on="set")
    result = llm_keys.save_api_key(PROFILE_ID, NEW_KEY, loader=lambda: vault)
    assert not result.ok and "RuntimeError" in result.message and NEW_KEY not in result.message and "vault said" not in result.message


def test_save_reports_an_unavailable_vault():
    def broken():
        raise ImportError("keyring")

    result = llm_keys.save_api_key(PROFILE_ID, NEW_KEY, loader=broken)
    assert not result.ok and NEW_KEY not in result.message


def test_delete_removes_the_key_and_says_where():
    vault = WritableKeyring({(SERVICE, "api_key"): KEY, ("CommandPilot/LLM/default/APIKey", "api_key"): "other-key-1234"})
    result = llm_keys.delete_api_key(PROFILE_ID, loader=lambda: vault, platform="win32")
    assert result.ok and "Windows 資格情報マネージャー" in result.message
    assert (SERVICE, "api_key") not in vault.store and ("CommandPilot/LLM/default/APIKey", "api_key") in vault.store  # ほかのプロファイルのキーは残る


def test_delete_does_not_read_the_key_first_and_reads_once_only_when_the_delete_raises():
    # REQ-69：消す前に読まない。本物の keyring は、無いキーを消すと例外を出す。そのときだけ1回読んで決める
    class RaisesWhenMissing(WritableKeyring):
        def delete_password(self, service, username):
            self.ops.append("delete")
            if (service, username) not in self.store:
                raise RuntimeError("no such item")
            del self.store[(service, username)]

    vault = RaisesWhenMissing()
    result = llm_keys.delete_api_key(PROFILE_ID, loader=lambda: vault)
    assert result.ok and result.message == "保存されていません"
    assert vault.ops == ["delete"] and vault.calls == [(SERVICE, "api_key")]  # 読んだのは、例外の後の1回だけ

    stored = RaisesWhenMissing({(SERVICE, "api_key"): KEY})
    result = llm_keys.delete_api_key(PROFILE_ID, loader=lambda: stored)
    assert result.ok and stored.calls == [] and (SERVICE, "api_key") not in stored.store  # 消せたときは、1回も読まない


def test_delete_fails_when_the_delete_raises_and_the_key_is_still_there():
    vault = WritableKeyring({(SERVICE, "api_key"): KEY}, fail_on="delete")
    result = llm_keys.delete_api_key(PROFILE_ID, loader=lambda: vault)
    assert not result.ok and KEY not in result.message and vault.calls == [(SERVICE, "api_key")]


def test_delete_failure_message_has_only_the_exception_type():
    vault = WritableKeyring({(SERVICE, "api_key"): KEY}, fail_on="delete")
    result = llm_keys.delete_api_key(PROFILE_ID, loader=lambda: vault)
    assert not result.ok and "RuntimeError" in result.message and KEY not in result.message and "vault said" not in result.message


def _saved_display(tmp_path, key):
    """キーを保存の口で入れ、表示を取る（表示は控えだけから作る。保管庫は読まない）。戻り値：（表示, 保管庫）。"""
    vault = WritableKeyring()
    index = SecretIndex.in_dir(tmp_path)
    assert llm_keys.save_api_key(PROFILE_ID, key, loader=lambda: vault, index=index).ok
    vault.calls.clear()
    shown = llm_keys.key_display(PROFILE_ID, index=index, loader=lambda: vault)
    assert vault.calls == []  # 表示のためにキーを読まない
    return shown, vault


def test_the_display_shows_only_the_last_four_characters_of_a_long_key(tmp_path):
    shown, _ = _saved_display(tmp_path, "AB-" + "x" * 20 + "WXYZ")
    assert shown.saved and shown.tail == "WXYZ" and shown.text == "保存済み …WXYZ"
    assert "AB-" not in shown.text and "x" * 4 not in shown.text  # 頭と途中は出さない


def test_a_key_shorter_than_12_characters_shows_no_tail_at_all(tmp_path):
    for key in ("a" * 8, "a" * 11):
        shown, _ = _saved_display(tmp_path, key)
        assert shown.saved and shown.tail is None and shown.text == "保存済み"
    shown, _ = _saved_display(tmp_path, "a" * 12)
    assert shown.tail == "aaaa"  # 12 文字からは末尾4文字


def test_the_display_says_unset_unknown_or_unavailable_and_never_carries_the_key(tmp_path):
    index = SecretIndex.in_dir(tmp_path)
    empty = WritableKeyring()
    assert llm_keys.key_display(PROFILE_ID, index=index, loader=lambda: empty).status == "unknown"  # 控えが無い
    assert llm_keys.key_display(PROFILE_ID, index=index, loader=lambda: empty).text == "保存済みか不明（使用時に確認します）"
    assert llm_keys.key_display(PROFILE_ID, index=None, loader=lambda: empty).status == "unknown"
    index.record_missing(SERVICE, "api_key")
    assert llm_keys.key_display(PROFILE_ID, index=index, loader=lambda: empty).text == "未設定"
    assert empty.calls == []

    def broken():
        raise RuntimeError(KEY)

    shown = llm_keys.key_display(PROFILE_ID, index=index, loader=broken)
    assert shown.status == "unavailable" and KEY not in shown.text and KEY not in repr(shown)
    shown, _ = _saved_display(tmp_path, KEY)
    assert KEY not in repr(shown) and KEY not in str(shown.text) and KEY not in str(shown.__dict__)


def test_the_replace_question_names_the_profile_and_only_the_last_four_characters(tmp_path):
    shown, _ = _saved_display(tmp_path, "AB-" + "y" * 20 + "WXYZ")
    assert llm_keys.replace_confirm_text("業務用", shown) == "「業務用」のキー（末尾 WXYZ）を置き換えますか？"
    shown, _ = _saved_display(tmp_path, "a" * 9)
    assert llm_keys.replace_confirm_text("業務用", shown) == "「業務用」のキーを置き換えますか？"
    index = SecretIndex.in_dir(tmp_path / "other")
    unknown = llm_keys.key_display(PROFILE_ID, index=index, loader=lambda: WritableKeyring())
    assert llm_keys.replace_confirm_text("業務用", unknown) == "「業務用」のキーが保存されている場合は置き換えます。保存しますか？"
    index = SecretIndex.in_dir(tmp_path)
    index.record_missing(SERVICE, "api_key")
    missing = llm_keys.key_display(PROFILE_ID, index=index, loader=lambda: WritableKeyring())
    assert llm_keys.replace_confirm_text("業務用", missing) is None


def test_the_store_note_is_one_line_with_the_store_name_and_the_service_name():
    note = llm_keys.store_note(PROFILE_ID, "darwin")
    assert note.startswith(f"保存先：Mac キーチェーン・名前 {SERVICE}") and "\n" not in note
    assert llm_keys.store_name("win32") == "Windows 資格情報マネージャー" and llm_keys.store_name("linux") == "OS の認証情報ストア"


def test_the_module_keeps_no_key_in_any_module_attribute():
    vault = WritableKeyring()
    llm_keys.save_api_key(PROFILE_ID, NEW_KEY, loader=lambda: vault)
    for value in vars(llm_keys).values():
        assert value != NEW_KEY and NEW_KEY not in repr(value)
