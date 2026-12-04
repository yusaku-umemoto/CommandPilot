"""REQ-69：``commandpilot-cli llm key check``（そのプロファイルの API キー1つだけを読んで、保存済みかを見る）。偽の保管庫。キーは架空。

終了コード：0 確かめた／1 OS の認証情報ストアやプロファイルのファイルを読めない／2 プロファイルが無い・id の形が違う。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from commandpilot.cli import llm_key_cmd
from commandpilot.cli.main import main
from commandpilot.settings import llm_keys
from commandpilot.settings.paths import ENV_DATA
from commandpilot.settings.secret_index import SecretIndex
from tests.test_llm_keys import PROFILE_ID, SERVICE, MemoryKeyring

LONG_KEY = "AB-0123456789-abcdefghij-WXYZ"
OTHER_ID = "fedcba9876543210fedcba9876543210"
CLI_ID = "11111111111111111111111111111111"


@pytest.fixture
def vault(monkeypatch) -> MemoryKeyring:
    keyring = MemoryKeyring({(SERVICE, "api_key"): LONG_KEY, (llm_keys.service_name(OTHER_ID), "api_key"): "other-key-0123456789"})
    monkeypatch.setattr(llm_keys, "_load_keyring", lambda: keyring)
    return keyring


def write_profiles(root: Path, *items: dict, active: str = PROFILE_ID) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "llm-profiles.json").write_text(
        json.dumps({"schema_version": 1, "active": active, "profiles": list(items)}, ensure_ascii=False), encoding="utf-8")


def item(profile_id: str, name: str, api_format: str = "chat-completions") -> dict:
    return {"id": profile_id, "name": name, "api_format": api_format, "model": "test-model-1", "base_url": None}


def run(root: Path, *argv: str):
    out, err = io.StringIO(), io.StringIO()
    code = main(["llm", "key", "check", *argv], environ={ENV_DATA: str(root)}, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def test_it_reads_only_the_active_profile_key_and_makes_the_note(tmp_path: Path, vault: MemoryKeyring):
    write_profiles(tmp_path, item(PROFILE_ID, "既定"), item(OTHER_ID, "予備"))
    code, out, err = run(tmp_path)
    assert code == 0 and err == ""
    assert "既定（" + PROFILE_ID + "）" in out and "保存済み …WXYZ" in out
    assert LONG_KEY not in out and vault.calls == [(SERVICE, "api_key")]  # 値は出さない・その1つだけ読む
    note = SecretIndex.in_dir(tmp_path).lookup(SERVICE, "api_key")
    assert note.saved and note.tail == "WXYZ"
    assert SecretIndex.in_dir(tmp_path).lookup(llm_keys.service_name(OTHER_ID), "api_key") is None


def test_profile_selects_another_one(tmp_path: Path, vault: MemoryKeyring):
    write_profiles(tmp_path, item(PROFILE_ID, "既定"), item(OTHER_ID, "予備"))
    code, out, _ = run(tmp_path, "--profile", OTHER_ID)
    assert code == 0 and "予備" in out and vault.calls == [(llm_keys.service_name(OTHER_ID), "api_key")]


def test_missing_key_is_reported_and_the_note_follows(tmp_path: Path, vault: MemoryKeyring):
    write_profiles(tmp_path, item(PROFILE_ID, "既定"))
    vault.store.clear()
    code, out, _ = run(tmp_path)
    assert code == 0 and "未設定" in out
    assert SecretIndex.in_dir(tmp_path).lookup(SERVICE, "api_key").saved is False


def test_json_has_the_state_and_no_key(tmp_path: Path, vault: MemoryKeyring):
    write_profiles(tmp_path, item(PROFILE_ID, "既定"))
    code, out, _ = run(tmp_path, "--json")
    assert code == 0 and out.count("\n") == 1 and LONG_KEY not in out
    assert json.loads(out) == {"profile": {"id": PROFILE_ID, "name": "既定", "api_format": "chat-completions"},
                               "key": {"status": "saved", "text": "保存済み …WXYZ", "tail": "WXYZ"}}


def test_a_cli_format_does_not_use_a_key_and_exits_0(tmp_path: Path, vault: MemoryKeyring):
    write_profiles(tmp_path, item(CLI_ID, "CLI", "claude-code-cli"), active=CLI_ID)
    code, out, _ = run(tmp_path)
    assert code == 0 and llm_key_cmd.CLI_FORMAT_NOTE in out and vault.calls == []
    code, out, _ = run(tmp_path, "--json")
    assert code == 0 and json.loads(out)["key"]["status"] == "not_used"


def test_exit_codes_for_missing_profiles_and_unreadable_places(tmp_path: Path, vault: MemoryKeyring):
    assert run(tmp_path)[0] == 2  # プロファイルのファイルが無い
    write_profiles(tmp_path, item(PROFILE_ID, "既定"))
    code, out, err = run(tmp_path, "--profile", OTHER_ID)
    assert code == 2 and out == "" and "ありません" in err
    code, out, err = run(tmp_path, "--profile", "NOT-AN-ID")
    assert code == 2 and "形が違います" in err
    (tmp_path / "llm-profiles.json").write_text("not json {{{", encoding="utf-8")
    code, out, err = run(tmp_path)
    assert code == 1 and out == ""
    assert vault.calls == []


def test_an_unavailable_vault_exits_1_without_the_key(tmp_path: Path, monkeypatch):
    write_profiles(tmp_path, item(PROFILE_ID, "既定"))

    class Locked:
        def get_password(self, service, username):
            raise RuntimeError(LONG_KEY)

    monkeypatch.setattr(llm_keys, "_load_keyring", lambda: Locked())
    code, out, err = run(tmp_path)
    assert code == 1 and LONG_KEY not in out + err and "使えません" in out


def test_the_usage_errors_list_the_new_subcommand(tmp_path: Path):
    out, err = io.StringIO(), io.StringIO()
    assert main(["llm"], environ={ENV_DATA: str(tmp_path)}, stdout=out, stderr=err) == 2 and "check・key" in err.getvalue()
    err = io.StringIO()
    assert main(["llm", "key"], environ={ENV_DATA: str(tmp_path)}, stdout=io.StringIO(), stderr=err) == 2 and "llm key のサブコマンド" in err.getvalue()
