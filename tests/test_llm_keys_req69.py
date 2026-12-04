"""REQ-69：LLM の API キーを、表示のためだけには読まない（settings/llm_keys.py・llm_profile_editor.py・llm/）。

偽の保管庫（呼ばれた操作を記録する）を使う。実際の保管庫には触らない。キーは架空の値で、公開の書き出しの確かめに当たる頭（``sk-`` など）は使わない。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.settings import llm_keys
from commandpilot.settings import llm_profile_editor as ed
from commandpilot.settings.llm_profiles import CHAT_COMPLETIONS, CODEX_CLI, DEFAULT_PROFILE_ID
from commandpilot.settings.secret_index import INDEX_NAME, SecretIndex
from tests.test_llm_keys import KEY, PROFILE_ID, SERVICE, WritableKeyring

LONG_KEY = "AB-0123456789-abcdefghij-WXYZ"
OTHER_ID = "fedcba9876543210fedcba9876543210"


def write_profiles(folder: Path, *profiles: dict, active: str = PROFILE_ID) -> Path:
    path = folder / "llm-profiles.json"
    path.write_text(json.dumps({"schema_version": 1, "active": active, "profiles": list(profiles)}, ensure_ascii=False), encoding="utf-8")
    return path


def profile(profile_id: str, name: str, api_format: str = CHAT_COMPLETIONS) -> dict:
    return {"id": profile_id, "name": name, "api_format": api_format, "model": "test-model-1", "base_url": None}


def service_of(profile_id: str) -> str:
    return llm_keys.service_name(profile_id)


# ---- 使うとき（読む）に、読んだ結果で控えを直す ----


def test_reading_repairs_the_note_with_the_tail_and_only_when_it_changes(tmp_path: Path):
    index = SecretIndex.in_dir(tmp_path)
    vault = WritableKeyring({(SERVICE, "api_key"): LONG_KEY})
    found = llm_keys.read_api_key(PROFILE_ID, loader=lambda: vault, index=index)
    assert found.found
    entry = index.lookup(SERVICE, "api_key")
    assert entry.saved and entry.tail == "WXYZ"
    mtime = (tmp_path / INDEX_NAME).stat().st_mtime_ns
    llm_keys.read_api_key(PROFILE_ID, loader=lambda: vault, index=index)
    assert (tmp_path / INDEX_NAME).stat().st_mtime_ns == mtime  # 同じ状態なら書かない
    vault.store.clear()  # ほかのアプリで消した
    assert llm_keys.read_api_key(PROFILE_ID, loader=lambda: vault, index=index).status == llm_keys.MISSING
    assert index.lookup(SERVICE, "api_key").saved is False  # 食い違いは、使うときに直る
    assert llm_keys.key_display(PROFILE_ID, index=index, loader=lambda: vault).text == "未設定"


def test_an_unavailable_vault_leaves_the_note_alone(tmp_path: Path):
    index = SecretIndex.in_dir(tmp_path)
    index.record_saved(SERVICE, "api_key", tail="WXYZ")

    def broken():
        raise RuntimeError("locked")

    assert llm_keys.read_api_key(PROFILE_ID, loader=broken, index=index).status == llm_keys.UNAVAILABLE
    assert index.lookup(SERVICE, "api_key").saved is True


def test_read_without_an_index_changes_nothing_on_disk(tmp_path: Path):
    vault = WritableKeyring({(SERVICE, "api_key"): LONG_KEY})
    assert llm_keys.read_api_key(PROFILE_ID, loader=lambda: vault).found
    assert list(tmp_path.iterdir()) == []


# ---- 確かめる：その1つだけ読む ----


def test_check_reads_that_one_key_and_makes_the_note(tmp_path: Path):
    index = SecretIndex.in_dir(tmp_path)
    vault = WritableKeyring({(SERVICE, "api_key"): LONG_KEY, (service_of(OTHER_ID), "api_key"): "other-key-0123456789"})
    assert llm_keys.key_display(PROFILE_ID, index=index, loader=lambda: vault).status == "unknown"
    shown = llm_keys.check_api_key(PROFILE_ID, index=index, loader=lambda: vault)
    assert shown.saved and shown.text == "保存済み …WXYZ"
    assert vault.calls == [(SERVICE, "api_key")]  # その1つだけ。ほかのプロファイルは読まない
    assert llm_keys.key_display(PROFILE_ID, index=index, loader=lambda: vault).text == "保存済み …WXYZ"
    assert llm_keys.key_display(OTHER_ID, index=index, loader=lambda: vault).status == "unknown"  # 読んでいない分は、分からないのまま
    assert LONG_KEY not in (tmp_path / INDEX_NAME).read_text("utf-8")


def test_check_says_missing_or_unavailable(tmp_path: Path):
    index = SecretIndex.in_dir(tmp_path)
    assert llm_keys.check_api_key(PROFILE_ID, index=index, loader=lambda: WritableKeyring()).text == "未設定"
    assert index.lookup(SERVICE, "api_key").saved is False

    def broken():
        raise RuntimeError(KEY)

    shown = llm_keys.check_api_key(PROFILE_ID, index=index, loader=broken)
    assert shown.status == "unavailable" and KEY not in shown.text


# ---- 保存・削除で控えが変わる ----


def test_save_notes_the_tail_and_a_short_key_has_none(tmp_path: Path):
    index = SecretIndex.in_dir(tmp_path)
    vault = WritableKeyring()
    assert llm_keys.save_api_key(PROFILE_ID, f" {LONG_KEY}\n", loader=lambda: vault, index=index).ok
    assert index.lookup(SERVICE, "api_key").tail == "WXYZ"
    assert llm_keys.save_api_key(PROFILE_ID, "a" * 9, loader=lambda: vault, index=index).ok  # 置き換え：12文字未満は末尾も書かない
    assert index.lookup(SERVICE, "api_key").tail is None and index.lookup(SERVICE, "api_key").saved
    text = (tmp_path / INDEX_NAME).read_text("utf-8")
    assert LONG_KEY not in text and "a" * 9 not in text and vault.calls == []  # 秘密の値は入らない・保存で読まない


def test_a_refused_or_failed_save_changes_nothing(tmp_path: Path):
    index = SecretIndex.in_dir(tmp_path)
    assert not llm_keys.save_api_key(PROFILE_ID, "short", loader=lambda: WritableKeyring(), index=index).ok
    assert not llm_keys.save_api_key(PROFILE_ID, LONG_KEY, loader=lambda: WritableKeyring(fail_on="set"), index=index).ok
    assert index.entries() == ()


def test_delete_notes_missing(tmp_path: Path):
    index = SecretIndex.in_dir(tmp_path)
    vault = WritableKeyring({(SERVICE, "api_key"): LONG_KEY})
    index.record_saved(SERVICE, "api_key", tail="WXYZ")
    assert llm_keys.delete_api_key(PROFILE_ID, loader=lambda: vault, index=index).ok
    assert index.lookup(SERVICE, "api_key").saved is False and vault.calls == []
    assert llm_keys.key_display(PROFILE_ID, index=index, loader=lambda: vault).text == "未設定"


def test_a_failed_delete_keeps_the_note(tmp_path: Path):
    index = SecretIndex.in_dir(tmp_path)
    index.record_saved(SERVICE, "api_key", tail="WXYZ")
    vault = WritableKeyring({(SERVICE, "api_key"): LONG_KEY}, fail_on="delete")
    assert not llm_keys.delete_api_key(PROFILE_ID, loader=lambda: vault, index=index).ok
    assert index.lookup(SERVICE, "api_key").saved is True


def test_deleting_a_profile_removes_its_note_entry_too(tmp_path: Path):
    path = write_profiles(tmp_path, profile(PROFILE_ID, "既定"), profile(OTHER_ID, "予備"))
    index = SecretIndex.in_dir(tmp_path)
    vault = WritableKeyring()
    llm_keys.save_api_key(OTHER_ID, LONG_KEY, loader=lambda: vault, index=index)
    llm_keys.save_api_key(PROFILE_ID, LONG_KEY, loader=lambda: vault, index=index)
    action = ed.delete_selected(path, OTHER_ID, key_loader=lambda: vault)
    assert action.ok
    assert index.lookup(service_of(OTHER_ID), "api_key") is None and index.lookup(SERVICE, "api_key") is not None
    assert (service_of(OTHER_ID), "api_key") not in vault.store
    assert OTHER_ID not in (tmp_path / INDEX_NAME).read_text("utf-8")  # 名前を残さない


# ---- 画面の表示は、キーを読まない ----


def test_the_profiles_view_never_reads_the_keys_however_often_it_is_built(tmp_path: Path):
    path = write_profiles(tmp_path, profile(PROFILE_ID, "既定"), profile(OTHER_ID, "予備"), profile("11111111111111111111111111111111", "CLI", CODEX_CLI))
    index = SecretIndex.in_dir(tmp_path)
    vault = WritableKeyring()
    llm_keys.save_api_key(PROFILE_ID, LONG_KEY, loader=lambda: vault, index=index)
    vault.calls.clear()
    vault.ops.clear()
    for selected in (None, OTHER_ID, PROFILE_ID, None, OTHER_ID):
        view = ed.profiles_view(path, selected=selected, key_loader=lambda: vault)
        assert view.error is None
    assert vault.calls == [] and vault.ops == []  # 開く・選ぶを繰り返しても、1回も読まない
    view = ed.profiles_view(path, selected=PROFILE_ID, key_loader=lambda: vault)
    assert view.key.text == "保存済み …WXYZ"
    by_id = {row.id: row for row in view.profiles}
    assert by_id[PROFILE_ID].has_key is True  # 保存済み：印なし
    assert by_id[OTHER_ID].has_key is True  # 分からない：「キー未設定」の印は出さない
    assert by_id["11111111111111111111111111111111"].has_key is True  # CLI の形式は印なし
    assert ed.profiles_view(path, selected=OTHER_ID, key_loader=lambda: vault).key.status == "unknown"
    index.record_missing(service_of(OTHER_ID), "api_key")
    view = ed.profiles_view(path, selected=OTHER_ID, key_loader=lambda: vault)
    assert {row.id: row.has_key for row in view.profiles}[OTHER_ID] is False  # 未設定のときだけ「キー未設定」の印
    assert view.key.text == "未設定" and vault.calls == []


def test_the_replace_confirm_does_not_read_the_key(tmp_path: Path):
    path = write_profiles(tmp_path, profile(PROFILE_ID, "業務用"))
    index = SecretIndex.in_dir(tmp_path)
    vault = WritableKeyring()
    assert ed.key_replace_confirm(path, PROFILE_ID, key_loader=lambda: vault) == "「業務用」のキーが保存されている場合は置き換えます。保存しますか？"
    llm_keys.save_api_key(PROFILE_ID, LONG_KEY, loader=lambda: vault, index=index)
    assert ed.key_replace_confirm(path, PROFILE_ID, key_loader=lambda: vault) == "「業務用」のキー（末尾 WXYZ）を置き換えますか？"
    llm_keys.delete_api_key(PROFILE_ID, loader=lambda: vault, index=index)
    assert ed.key_replace_confirm(path, PROFILE_ID, key_loader=lambda: vault) is None
    assert vault.calls == []


def test_an_unavailable_vault_is_still_shown_as_unavailable(tmp_path: Path):
    path = write_profiles(tmp_path, profile(PROFILE_ID, "既定"))

    def broken():
        raise ImportError("keyring")

    view = ed.profiles_view(path, key_loader=broken)
    assert view.key.status == "unavailable"


# ---- 使うとき：その1つだけ読んで、控えが直る ----


def test_the_gateway_reads_only_the_profile_it_sends_to_and_repairs_the_note(tmp_path: Path):
    from tests.test_gateway import CHOICE, Env, ask, request
    from commandpilot.llm.gateway import DataBlock

    env = Env(tmp_path / "root")
    env.write_profiles(
        {"id": "default", "name": "既定", "api_format": "chat-completions", "model": "test-model-1", "base_url": None},
        {"id": OTHER_ID, "name": "予備", "api_format": "chat-completions", "model": "test-model-1", "base_url": None},
    )
    env.vault.calls.clear()
    from commandpilot.llm.gateway import Answered
    from commandpilot.llm.clients import Reply

    env.client.replies.append(Reply(text='{"status":"ok","count":3}'))
    result = ask(env, request(DataBlock("show log", "line 1\n")), permission=CHOICE)
    assert isinstance(result, Answered)
    assert env.vault.calls and {call for call in env.vault.calls} == {("CommandPilot/LLM/default/APIKey", "api_key")}  # 予備のキーは読まない
    note = SecretIndex.in_dir(tmp_path / "root").lookup("CommandPilot/LLM/default/APIKey", "api_key")
    assert note is not None and note.saved  # 使うときに分かって、控えができた


def test_can_send_repairs_the_note_for_that_profile_only(tmp_path: Path):
    from tests.test_gateway import CHOICE, Env

    env = Env(tmp_path / "root")
    env.vault.calls.clear()
    assert env.gateway().can_send("default", CHOICE) is None
    assert {call for call in env.vault.calls} == {("CommandPilot/LLM/default/APIKey", "api_key")}
    assert SecretIndex.in_dir(tmp_path / "root").lookup("CommandPilot/LLM/default/APIKey", "api_key").saved is True
    env.vault.store.clear()  # ほかのアプリで消した
    assert env.gateway().can_send("default", CHOICE) == "key_missing"
    assert SecretIndex.in_dir(tmp_path / "root").lookup("CommandPilot/LLM/default/APIKey", "api_key").saved is False


def test_llm_check_preparation_reads_one_key_and_repairs_the_note(tmp_path: Path, monkeypatch):
    from commandpilot.llm import check as llm_check
    from commandpilot.settings.paths import ENV_DATA, resolve_locations

    locations = resolve_locations(environ={ENV_DATA: str(tmp_path)})
    write_profiles(tmp_path, profile(PROFILE_ID, "既定"), profile(OTHER_ID, "予備"))
    vault = WritableKeyring({(SERVICE, "api_key"): LONG_KEY, (service_of(OTHER_ID), "api_key"): "other-key-0123456789"})
    plan = llm_check.prepare_check(locations, PROFILE_ID, key_loader=lambda: vault)
    assert plan.refused is None
    assert vault.calls == [(SERVICE, "api_key")]
    assert SecretIndex.in_dir(tmp_path).lookup(SERVICE, "api_key").tail == "WXYZ"
    assert SecretIndex.in_dir(tmp_path).lookup(service_of(OTHER_ID), "api_key") is None


def test_the_default_profile_id_is_unchanged():
    assert DEFAULT_PROFILE_ID == "default"
