"""REQ-69：設定の窓の AI タブ・認証情報のタブ・機器の窓を、開く・選ぶ・閉じるを繰り返しても、OS の認証情報ストアの「読む」が1回も呼ばれない。

画面は開かない（Api を直接呼ぶ）。偽の保管庫は2つ：LLM の API キー（AiHooks の key_loader。呼ばれた操作を記録する）と、
機器の認証情報（conftest のメモリの keyring。``calls`` に記録される）。値は架空。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.gui.ai_pane import AiHooks
from commandpilot.settings.paths import Locations
from commandpilot.settings.secret_index import INDEX_NAME, SecretIndex
from tests.gui.helpers import Rig
from tests.gui.test_bridge_devices import device, write_list

PASSWORD = "Fake-Cred-Pass-1"
ENABLE = "Fake-Enable-Pass-3"
LONG_KEY = "AB-0123456789-abcdefghij-WXYZ"
SERVICE = "CommandPilot-dev"


class Vault:
    """偽の API キーの保管庫。呼ばれた操作を記録する。"""

    def __init__(self) -> None:
        self.store: dict = {}
        self.calls: list[tuple[str, str, str]] = []

    def get_password(self, service, username):
        self.calls.append(("get", service, username))
        return self.store.get((service, username))

    def set_password(self, service, username, value):
        self.calls.append(("set", service, username))
        self.store[(service, username)] = value

    def delete_password(self, service, username):
        self.calls.append(("delete", service, username))
        self.store.pop((service, username), None)

    def reads(self) -> list:
        return [call for call in self.calls if call[0] == "get"]


@pytest.fixture
def world(tmp_path: Path):
    root = tmp_path / "settings"
    locations = Locations(root, root / "config.toml", tmp_path / "data")
    vault = Vault()
    write_list(tmp_path, [device("sw1", "ssh", "192.0.2.10", 22, credential="core"), device("sw2", "ssh", "192.0.2.11", 22)])
    rig = Rig(tmp_path, locations=locations, config_file=locations.config_file, profiles_file=root / "llm-profiles.json",
              credentials_file=root / "credentials.toml", devices_file=root / "devices.json",
              ai_hooks=AiHooks(key_loader=lambda: vault, start_thread=False))
    yield rig, vault, root
    rig.close()


def seed(rig: Rig, vault: Vault) -> tuple[str, str]:
    """プロファイル2件（キーあり・キーなし）と資格情報2件を、保存の口で作る。2件のプロファイルの id を返す。"""
    api = rig.api
    typed = api.llm_profiles_view()["view"]["editor"]
    base = {"name": typed["name"], "api_format": typed["api_format"], "model": typed["model"], "base_url": typed["base_url"], "wire": typed["wire"]}
    added = api.llm_profile_add("default", base, "openai")
    assert added["ok"]
    other = added["view"]["selected_id"]
    first = api.llm_key_save("default", LONG_KEY)
    assert first["confirm"]["kind"] == "key_replace"  # 控えが無いので「保存されている場合は置き換えます」と確かめる（キーは読まない）
    assert vault.reads() == []
    assert api.llm_key_save("default", LONG_KEY, first["confirm"]["token"])["message_ok"]
    assert api.credentials_add({"name": "core", "username": "admin", "auth": "password", "secret": PASSWORD, "enable": ENABLE})["ok"]
    assert api.credentials_add({"name": "plain", "username": "ops", "auth": "password", "secret": PASSWORD})["ok"]
    return "default", other


def test_opening_and_choosing_in_the_tabs_never_reads_a_key(world, memory_keyring):
    rig, vault, root = world
    default_id, other_id = seed(rig, vault)
    vault.calls.clear()
    memory_keyring.calls.clear()
    for _ in range(4):  # 開く・選ぶ・閉じるを繰り返す
        for selected in (None, other_id, default_id):
            assert rig.api.llm_profiles_view(selected)["ok"]
            assert rig.api.llm_profile_select(selected or default_id, {**_typed(rig, selected or default_id)}, other_id)["ok"]
        assert rig.api.credentials_list()["ok"]
        assert rig.api.device_tree()["ok"]
        for name in ("sw1", "sw2", ""):
            assert rig.api.device_detail(name)["ok"]
        assert rig.api.locations_view()["ok"]
    assert vault.calls == [] and memory_keyring.calls == []  # 「読む」はもちろん、書きも無い（表示のためだけの読みが無い）


def _typed(rig: Rig, profile_id: str) -> dict:
    editor = rig.api.llm_profiles_view(profile_id)["view"]["editor"]
    return {"name": editor["name"], "api_format": editor["api_format"], "model": editor["model"], "base_url": editor["base_url"],
            "wire": dict(editor["wire"])}


def test_the_views_show_the_noted_states(world, memory_keyring):
    rig, vault, root = world
    default_id, other_id = seed(rig, vault)
    view = rig.api.llm_profiles_view(default_id)["view"]
    assert view["key"]["status"] == "saved" and view["key"]["text"] == "保存済み …WXYZ"
    view = rig.api.llm_profiles_view(other_id)["view"]
    assert view["key"]["status"] == "missing" and view["key"]["text"] == "未設定"  # この版で作ったプロファイルには、キーがあるはずは無い
    rows = {row["id"]: row for row in view["profiles"]}
    assert rows[other_id]["has_key"] is False  # 一覧に「キー未設定」の印が出る
    assert rows[default_id]["has_key"] is True
    SecretIndex.in_dir(root).forget("CommandPilot/LLM/default/APIKey", "api_key")  # 控えが無い（この版より前に保存した鍵）と、「不明」で印は出さない
    view = rig.api.llm_profiles_view(default_id)["view"]
    assert view["key"]["status"] == "unknown" and view["key"]["text"] == "保存済みか不明（使用時に確認します）"
    assert {row["id"]: row for row in view["profiles"]}[default_id]["has_key"] is True
    listed = {row["name"]: row for row in rig.api.credentials_list()["credentials"]}
    assert listed["core"]["password_text"] == "保存済み" and listed["core"]["enable_text"] == "保存済み"
    assert listed["plain"]["password_text"] == "保存済み" and listed["plain"]["enable_text"] == "なし"
    assert listed["core"]["secrets"] == {"login": "saved", "enable": "saved"}
    assert PASSWORD not in str(listed) and ENABLE not in str(listed)
    assert "unknown_note" in rig.api.credentials_list()


def test_the_check_doors_read_only_that_one_key(world, memory_keyring):
    rig, vault, root = world
    default_id, other_id = seed(rig, vault)
    (root / INDEX_NAME).unlink()  # この版より前に保存した鍵：控えが無い
    assert rig.api.llm_profiles_view(default_id)["view"]["key"]["status"] == "unknown"
    assert rig.api.credentials_list()["credentials"][0]["password_text"] == "不明"
    vault.calls.clear()
    memory_keyring.calls.clear()

    result = rig.api.llm_key_check(default_id)
    assert result["ok"] and result["message_ok"] and result["message"] == "API キーを確認しました：保存済み …WXYZ"
    assert result["view"]["key"]["text"] == "保存済み …WXYZ" and LONG_KEY not in str(result)
    assert vault.reads() == [("get", "CommandPilot/LLM/default/APIKey", "api_key")]  # その1つだけ
    assert memory_keyring.calls == []

    result = rig.api.credentials_check("core")
    assert result["ok"] and "ログインのパスワード：保存済み" in result["message"] and "enable パスワード：保存済み" in result["message"]
    assert result["credential"]["password_text"] == "保存済み" and PASSWORD not in str(result) and ENABLE not in str(result)
    assert sorted(call[2] for call in memory_keyring.calls) == ["cred/core/enable", "cred/core/login"]  # plain は読まない
    assert all(call[0] == "get" for call in memory_keyring.calls)
    listed = {row["name"]: row for row in rig.api.credentials_list()["credentials"]}
    assert listed["core"]["password_text"] == "保存済み" and listed["plain"]["password_text"] == "不明"  # 読んでいない分は、分からないのまま


def test_a_mismatch_shows_after_the_check(world, memory_keyring):
    rig, vault, root = world
    default_id, _ = seed(rig, vault)
    vault.store.clear()  # ほかのアプリで消した
    assert rig.api.llm_profiles_view(default_id)["view"]["key"]["status"] == "saved"  # 表示は控えのまま（読まない）
    assert rig.api.llm_key_check(default_id)["view"]["key"]["text"] == "未設定"
    memory_keyring.items.clear()
    assert rig.api.credentials_check("core")["credential"]["password_text"] == "未設定"


def test_the_check_doors_refuse_bad_input(world):
    rig, vault, root = world
    default_id, _ = seed(rig, vault)
    assert rig.api.llm_key_check("none")["message_ok"] is False
    assert rig.api.llm_key_check(3)["ok"] is False  # type: ignore[arg-type]
    assert rig.api.credentials_check("none")["ok"] is False
    assert rig.api.credentials_check(3)["ok"] is False  # type: ignore[arg-type]


def test_a_cli_format_profile_has_nothing_to_check(world):
    rig, vault, root = world
    default_id, _ = seed(rig, vault)
    typed = _typed(rig, default_id)
    added = rig.api.llm_profile_add(default_id, typed, "claude-code-cli")
    cli_id = added["view"]["selected_id"]
    vault.calls.clear()
    result = rig.api.llm_key_check(cli_id)
    assert result["message_ok"] is False and vault.calls == []


def test_a_profile_made_by_add_duplicate_or_save_as_new_starts_as_unset_without_reading(world):
    rig, vault, root = world
    default_id, _ = seed(rig, vault)
    vault.calls.clear()
    typed = _typed(rig, default_id)
    ids = [
        rig.api.llm_profile_add(default_id, typed, "deepseek")["view"]["selected_id"],
        rig.api.llm_profile_duplicate(default_id, typed)["view"]["selected_id"],
    ]
    # 3択の「新しいプロファイルとして保存」（名前を変えて保存 → 新しい id）
    changed = {**typed, "name": "別名で保存"}
    asked = rig.api.llm_profile_save(default_id, changed)
    if asked.get("confirm") is not None:
        done = rig.api.llm_profile_answer(asked["confirm"]["token"], "new", changed)
        ids.append(done["view"]["selected_id"])
    assert len(set(ids)) == len(ids) >= 3 and default_id not in ids
    for profile_id in ids:
        view = rig.api.llm_profiles_view(profile_id)["view"]
        assert view["key"]["status"] == "missing" and view["key"]["text"] == "未設定"
        assert {row["id"]: row for row in view["profiles"]}[profile_id]["has_key"] is False
        # 初めてのキーの保存で、「保存されている場合は置き換えます」とは聞かない
        saved = rig.api.llm_key_save(profile_id, LONG_KEY)
        assert saved.get("confirm") is None and saved["message_ok"] is True
        assert rig.api.llm_profiles_view(profile_id)["view"]["key"]["text"] == "保存済み …WXYZ"
    assert vault.reads() == []  # 足す・複製する・保存するどれも、キーを読まない
    assert rig.api.llm_profiles_view(default_id)["view"]["key"]["status"] == "saved"  # 既定は元のまま


def test_the_default_profile_stays_unknown_until_checked_when_no_note_exists(world):
    rig, vault, root = world
    assert rig.api.llm_profiles_view("default")["view"]["key"]["status"] == "unknown"  # 前の版で保存した鍵があるかもしれない
    first = rig.api.llm_key_save("default", LONG_KEY)
    assert first["confirm"]["kind"] == "key_replace"
