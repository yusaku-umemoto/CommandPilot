"""設定の窓の「AI」タブの口（gui/bridge.py の ``llm_*``。中身は gui/llm_settings.py。REQ-57 A-3・B-3）。画面は開かない。値は架空。偽の保管庫。

見る：窓を開いただけではファイルを作らない／保存していない変更があるときの確かめ・断り／3択の書き換えの確かめ／待っていない答えを断る／
使用中・最後の1つの削除を断る／プロファイルを消すとキーも消える／キーの返り値・知らせにキーが入らない／CLI の場所の窓／役割の設定の保存。
"""

from __future__ import annotations

import inspect
import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from commandpilot.gui.ai_pane import AiHooks
from commandpilot.gui.bridge import PUBLIC_NAMES, Api
from commandpilot.settings import llm_profiles as lp
from commandpilot.settings.config import load_config
from commandpilot.settings.paths import Locations
from tests.gui.helpers import Rig

KEY = "sk-TEST-KEY-0123456789-WXYZ"
NEW_KEY = "sk-TEST-KEY-NEW-9876543210-ABCD"
DOORS = (
    "llm_profiles_view", "llm_profile_select", "llm_profile_save", "llm_profile_add", "llm_profile_duplicate", "llm_profile_delete",
    "llm_profile_use", "llm_profile_answer", "llm_key_save", "llm_key_delete", "llm_key_check", "llm_check", "llm_choose_cli", "llm_roles_save",
    "llm_limits_save",
)


class Vault:
    def __init__(self, store: dict | None = None) -> None:
        self.store = dict(store or {})

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, value):
        self.store[(service, username)] = value

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


@dataclass
class Item:
    rig: Rig
    api: Api
    root: Path
    vault: Vault
    chosen: list[str]

    @property
    def file(self) -> Path:
        return self.root / "llm-profiles.json"

    def names(self) -> list[str]:
        loaded = lp.load_profiles(self.file)
        return [p.name for p in loaded.profiles] if loaded is not None else []

    def key_of(self, profile_id: str):
        return self.vault.store.get((f"CommandPilot/LLM/{profile_id}/APIKey", "api_key"))

    def view(self, selected: str | None = None) -> dict:
        return self.api.llm_profiles_view(selected)["view"]

    def save_key(self, profile_id: str, key: str) -> dict:
        """キーを保存する。控えが無い（保存済みか分からない）ときの「置き換えます」の確かめには、札つきで答える（REQ-69）。"""
        result = self.api.llm_key_save(profile_id, key)
        if result.get("confirm") is not None:
            result = self.api.llm_key_save(profile_id, key, result["confirm"]["token"])
        return result

    def typed(self, profile_id: str = "default", **more) -> dict:
        """画面の入力欄の今の値（保存した値のまま。more で書き換える）。"""
        editor = self.view(profile_id)["editor"]
        base = {"name": editor["name"], "api_format": editor["api_format"], "model": editor["model"], "base_url": editor["base_url"],
                "wire": dict(editor["wire"])}
        base.update(more)
        return base

    def seed(self) -> str:
        """default（既定）と、足した1件（OpenAI）を作る。足した1件の id を返す。"""
        added = self.api.llm_profile_add("default", self.typed(), "openai")
        assert added["ok"] and added["message_ok"]
        return added["view"]["selected_id"]


@pytest.fixture
def item(tmp_path: Path):
    root = tmp_path / "settings"
    locations = Locations(root, root / "config.toml", tmp_path / "data")
    vault = Vault()
    chosen: list[str] = []
    rig = Rig(
        tmp_path, locations=locations, config_file=locations.config_file, profiles_file=root / "llm-profiles.json",
        ai_hooks=AiHooks(key_loader=lambda: vault, start_thread=False), cli_chooser=lambda current: chosen.pop() if chosen else None,
    )
    yield Item(rig, rig.api, root, vault, chosen)
    rig.close()


# --- 口 ---


def test_the_fifteen_doors_are_public_methods_and_listed_in_the_public_names():
    for name in DOORS:
        assert name in PUBLIC_NAMES and callable(getattr(Api, name)) and not name.startswith("_")
    assert len(PUBLIC_NAMES) == 138 and len(set(PUBLIC_NAMES)) == 138


def test_nothing_else_of_the_llm_part_is_public():
    exposed = {name for name, value in vars(Api).items() if callable(value) and not name.startswith("_")}
    assert exposed == set(PUBLIC_NAMES)


# --- 開いただけでは書かない ---


def test_opening_the_tab_reads_only_and_never_creates_a_file_or_a_folder(item: Item):
    result = item.api.llm_profiles_view()
    assert result["ok"] and not item.root.exists()
    view = result["view"]
    assert view["profiles_saved"] is False and [row["name"] for row in view["profiles"]] == ["既定（まだ保存していません）"]
    assert view["editor"]["saved"] is False and view["editor"]["name"] == "既定" and view["selected_id"] == "default"
    assert not item.root.exists()
    item.api.llm_profiles_view("default")
    item.api.llm_profiles_view("no-such-id")
    assert not item.root.exists()


@pytest.mark.parametrize("mode,shown", [("persistent", False), ("file", True), ("memory", True)])
def test_the_one_line_about_where_the_profiles_are_saved_is_shown_only_in_the_file_and_memory_modes(item: Item, mode: str, shown: bool):
    item.api._storage_state = lambda: {"mode": mode}  # type: ignore[method-assign]
    note = item.view()["storage_note"]
    assert bool(note) is shown
    if shown:
        assert note == "LLM のプロファイルは、保存モードにかかわらず設定フォルダの llm-profiles.json に保存します（API キーは OS の認証情報ストア）"
    item.api.llm_profile_add("default", item.typed(), "openai")
    assert item.file.is_file()  # どのモードでも、手元の設定のフォルダの llm-profiles.json に書く


def test_the_view_carries_the_tables_the_screen_needs(item: Item):
    view = item.view()
    assert view["format_fields"]["claude-code-cli"][:3] == ["cli_path", "timeout_seconds", "cli_effort"] and view["default_template"] == "custom"
    assert [c["label"] for c in view["choices"]["template"]][0] == "OpenAI" and len(view["choices"]["template"]) == 10
    assert [c["value"] for c in view["choices"]["format"]] == list(lp.API_FORMATS) and view["base_url_hints"]["chat-completions"] == "既定（https://api.openai.com/v1）"
    assert view["key"]["text"] == "保存済みか不明（使用時に確認します）" and view["key_shown"] is True and "名前 CommandPilot/LLM/default/APIKey" in view["key_note"]
    assert view["storage_note"] == ""  # ①のときは出さない
    assert view["roles"]["error"] == "" and view["roles"]["note"]


# --- 新規・保存 ---


def test_add_creates_the_first_default_and_the_new_profile_and_selects_it(item: Item):
    result = item.api.llm_profile_add("default", item.typed(), "deepseek")
    assert result["ok"] and result["focus"] == "name" and item.names() == ["既定", "DeepSeek"]
    assert result["view"]["selected_id"] != "default" and result["view"]["editor"]["base_url"] == "https://api.deepseek.com"
    assert result["view"]["editor"]["wire"]["max_tokens_name"] == "max_tokens" and result["view"]["editor"]["wire"]["thinking_name"] == "thinking"
    assert "追加しました" in result["message"]


def test_save_with_only_the_model_changed_writes_without_a_question(item: Item):
    item.seed()
    result = item.api.llm_profile_save("default", item.typed(model="gpt-test"))
    assert result["ok"] and "confirm" not in result and result["message"] == "プロファイル「既定」を保存しました"
    assert lp.load_profiles(item.file).get("default").model == "gpt-test" and result["view"]["editor"]["model"] == "gpt-test"


def test_the_first_save_without_a_file_makes_default_named_kizon(item: Item):
    result = item.api.llm_profile_save("default", item.typed(model="gpt-first"))
    assert result["ok"] and item.names() == ["既定"] and lp.load_profiles(item.file).get("default").model == "gpt-first"


def test_save_with_a_changed_name_asks_the_three_way_question_and_writes_nothing_yet(item: Item):
    item.seed()
    before = item.file.read_bytes()
    result = item.api.llm_profile_save("default", item.typed(name="書き換えた名前"))
    confirm = result["confirm"]
    assert confirm["kind"] == "overwrite" and confirm["body"] == "「既定」を書き換えますか？"
    assert [c["value"] for c in confirm["choices"]] == ["new", "overwrite", "cancel"]
    assert [c["label"] for c in confirm["choices"]] == ["新しいプロファイルとして保存", "書き換える", "キャンセル"]
    assert confirm["focus"] == "new"  # 最初のフォーカスは1つ目
    assert item.file.read_bytes() == before


def test_the_first_save_of_a_new_profile_does_not_ask_and_a_later_rename_asks_again(item: Item):
    """REQ-81 件18：［新規作成］で作ったプロファイルの初めての［保存］は、そのプロファイルの編集として保存する（3択を出さない）。"""
    item.seed()
    created = item.api.llm_profile_add("default", item.typed(), "openai")["view"]["selected_id"]
    first = item.api.llm_profile_save(created, item.typed(created, name="私の OpenAI", model="gpt-mine"))
    assert first["ok"] and first["message_ok"] and "confirm" not in first
    saved = lp.load_profiles(item.file).get(created)
    assert saved.name == "私の OpenAI" and saved.model == "gpt-mine"
    assert len([n for n in item.names() if n == "私の OpenAI"]) == 1  # 置き換えでも別の1件でもなく、同じ1件の編集
    again = item.api.llm_profile_save(created, item.typed(created, name="もう一度変えた名前"))
    assert again["confirm"]["kind"] == "overwrite"  # 一度保存した後に名前を変えると、今までどおり聞く


def test_a_failed_first_save_keeps_the_new_profile_fresh_and_a_duplicate_is_not_fresh(item: Item):
    item.seed()
    created = item.api.llm_profile_add("default", item.typed(), "openai")["view"]["selected_id"]
    clash = item.api.llm_profile_save(created, item.typed(created, name="既定"))  # 名前が重なる → 入力の誤りで保存されない
    assert clash["ok"] and not clash["message_ok"] and "confirm" not in clash
    ok = item.api.llm_profile_save(created, item.typed(created, name="別の名前"))
    assert ok["message_ok"] and "confirm" not in ok
    copy = item.api.llm_profile_duplicate(created, item.typed(created))["view"]["selected_id"]
    renamed = item.api.llm_profile_save(copy, item.typed(copy, name="複製を改名"))
    assert renamed["confirm"]["kind"] == "overwrite"  # 複製は今のまま（初めての保存でも聞く）


@pytest.mark.parametrize("change", [{"name": "別の名前"}, {"api_format": "responses"}, {"base_url": "https://example.invalid/v1"}])
def test_name_format_or_destination_changes_ask_and_overwrite_writes(item: Item, change: dict):
    item.seed()
    asked = item.api.llm_profile_save("default", item.typed(**change))["confirm"]
    typed = item.typed(**change)
    done = item.api.llm_profile_answer(asked["token"], "overwrite", typed)
    assert done["ok"] and done["message_ok"] and "confirm" not in done
    profile = lp.load_profiles(item.file).get("default")
    assert {"name": profile.name, "api_format": profile.api_format, "base_url": profile.base_url}[next(iter(change))] == next(iter(change.values()))


def test_save_as_new_keeps_the_source_and_cancel_writes_nothing(item: Item):
    item.seed()
    typed = item.typed(name="別の名前", model="m-new")
    asked = item.api.llm_profile_save("default", typed)["confirm"]
    cancelled = item.api.llm_profile_answer(asked["token"], "cancel", typed)
    assert cancelled == {"ok": True} and item.names() == ["既定", "OpenAI"]
    asked = item.api.llm_profile_save("default", typed)["confirm"]
    done = item.api.llm_profile_answer(asked["token"], "new", typed)
    assert done["ok"] and item.names() == ["既定", "OpenAI", "別の名前"] and lp.load_profiles(item.file).get("default").model is None
    assert done["view"]["selected_id"] != "default"  # 新しいプロファイルを選ぶ


def test_input_mistakes_are_told_before_the_question_and_keep_the_typed_values(item: Item):
    item.seed()
    before = item.file.read_bytes()
    result = item.api.llm_profile_save("default", item.typed(name="別の名前", base_url="https://example.invalid/v1?x=1"))
    assert "confirm" not in result and result["message_ok"] is False and "view" not in result  # 入れた値は残す（view を返さない）
    assert "? と # は書けません" in result["message"]
    taken = item.api.llm_profile_save("default", item.typed(name="openai"))
    assert "confirm" not in taken and "既にあります" in taken["message"] and taken["message_ok"] is False
    assert item.file.read_bytes() == before


def test_an_answer_with_nothing_waiting_a_wrong_token_or_a_wrong_choice_is_refused_and_writes_nothing(item: Item):
    item.seed()
    before = item.file.read_bytes()
    typed = item.typed(name="別の名前")
    assert item.api.llm_profile_answer("0" * 16, "overwrite", typed)["code"] == "not_waiting"  # 何も待っていない
    asked = item.api.llm_profile_save("default", typed)["confirm"]
    assert item.api.llm_profile_answer("0" * 16, "overwrite", typed)["code"] == "not_waiting"  # 札が違う
    assert item.api.llm_profile_answer(asked["token"], "yes", typed)["code"] == "not_waiting"  # この確かめの答えではない
    assert item.file.read_bytes() == before
    ok = item.api.llm_profile_answer(asked["token"], "overwrite", typed)
    assert ok["ok"] and ok["message_ok"]
    again = item.api.llm_profile_answer(asked["token"], "overwrite", typed)  # 札は1回だけ
    assert again["code"] == "not_waiting"


def test_a_new_question_replaces_the_old_one_and_the_old_token_stops_working(item: Item):
    item.seed()
    first = item.api.llm_profile_save("default", item.typed(name="一つ目"))["confirm"]
    second = item.api.llm_profile_save("default", item.typed(name="二つ目"))["confirm"]
    assert first["token"] != second["token"]
    assert item.api.llm_profile_answer(first["token"], "overwrite", item.typed(name="一つ目"))["code"] == "not_waiting"
    assert item.names() == ["既定", "OpenAI"]


def test_the_answer_to_a_three_way_question_needs_the_typed_values(item: Item):
    item.seed()
    asked = item.api.llm_profile_save("default", item.typed(name="別の名前"))["confirm"]
    assert item.api.llm_profile_answer(asked["token"], "overwrite", None)["code"] == "invalid_input"
    assert item.names() == ["既定", "OpenAI"]


# --- 別のプロファイルを選ぶ ---


def test_selecting_another_profile_without_changes_just_switches(item: Item):
    other = item.seed()
    result = item.api.llm_profile_select("default", item.typed(), other)
    assert result["ok"] and "confirm" not in result and result["view"]["selected_id"] == other


def test_selecting_another_profile_with_unsaved_changes_asks_and_yes_discards(item: Item):
    other = item.seed()
    result = item.api.llm_profile_select("default", item.typed(model="打ちかけ"), other)
    confirm = result["confirm"]
    assert confirm["kind"] == "discard" and confirm["body"] == "保存していない変更があります。変更を捨てて、別のプロファイルを選びますか？"
    assert [c["value"] for c in confirm["choices"]] == ["yes", "no"] and confirm["focus"] == "no"
    kept = item.api.llm_profile_answer(confirm["token"], "no")
    assert kept == {"ok": True} and "view" not in kept
    confirm = item.api.llm_profile_select("default", item.typed(model="打ちかけ"), other)["confirm"]
    moved = item.api.llm_profile_answer(confirm["token"], "yes")
    assert moved["view"]["selected_id"] == other and lp.load_profiles(item.file).get("default").model is None  # 捨てた（書かない）


# --- 新規作成・複製の前の3択 ---


def test_add_and_duplicate_with_unsaved_changes_ask_the_three_way_question_first(item: Item):
    item.seed()
    typed = item.typed(model="打ちかけ")
    for call in (lambda: item.api.llm_profile_add("default", typed, "qwen"), lambda: item.api.llm_profile_duplicate("default", typed)):
        confirm = call()["confirm"]
        assert confirm["body"] == "「既定」を書き換えますか？" and confirm["focus"] == "new" and len(confirm["choices"]) == 3
        assert item.api.llm_profile_answer(confirm["token"], "cancel", typed) == {"ok": True}
    assert item.names() == ["既定", "OpenAI"]


def test_overwrite_then_add_saves_the_typed_values_and_adds_the_template(item: Item):
    item.seed()
    typed = item.typed(model="打ちかけ")
    confirm = item.api.llm_profile_add("default", typed, "qwen")["confirm"]
    done = item.api.llm_profile_answer(confirm["token"], "overwrite", typed)
    assert done["ok"] and lp.load_profiles(item.file).get("default").model == "打ちかけ" and item.names()[-1] == "Qwen"
    assert done["focus"] == "name"


def test_save_as_new_from_the_add_question_does_not_also_add(item: Item):
    item.seed()
    typed = item.typed(model="打ちかけ")
    confirm = item.api.llm_profile_add("default", typed, "qwen")["confirm"]
    done = item.api.llm_profile_answer(confirm["token"], "new", typed)
    assert done["ok"] and item.names() == ["既定", "OpenAI", "既定 のコピー"]  # 「新規作成」「複製」は重ねない


def test_overwrite_then_duplicate_copies_the_saved_profile(item: Item):
    item.seed()
    typed = item.typed(model="打ちかけ")
    confirm = item.api.llm_profile_duplicate("default", typed)["confirm"]
    done = item.api.llm_profile_answer(confirm["token"], "overwrite", typed)
    assert done["ok"] and item.names()[-1] == "既定 のコピー" and lp.load_profiles(item.file).get("default").model == "打ちかけ"
    assert lp.load_profiles(item.file).profiles[-1].model == "打ちかけ"


def test_duplicate_without_changes_makes_a_copy_with_no_key(item: Item):
    item.vault.store[("CommandPilot/LLM/default/APIKey", "api_key")] = KEY
    item.seed()
    result = item.api.llm_profile_duplicate("default", item.typed())
    assert result["ok"] and result["message"] == "プロファイル「既定 のコピー」を作りました。API キーは写していません"
    assert item.key_of(result["view"]["selected_id"]) is None and item.key_of("default") == KEY


# --- 削除 ---


def test_delete_refuses_the_active_and_the_last_profile_without_a_question(item: Item):
    item.api.llm_profile_save("default", item.typed(model="m"))
    last = item.api.llm_profile_delete("default")
    assert last["message"] == "最後のプロファイルは削除できません" and "confirm" not in last
    other = item.seed()
    active = item.api.llm_profile_delete("default")
    assert active["message"].startswith("既定のプロファイルは削除できません") and "confirm" not in active
    assert item.names() == ["既定", "OpenAI"] and other


def test_delete_asks_says_the_key_goes_too_and_yes_deletes_both(item: Item):
    other = item.seed()
    item.vault.store[(f"CommandPilot/LLM/{other}/APIKey", "api_key")] = KEY
    item.vault.store[("CommandPilot/LLM/default/APIKey", "api_key")] = KEY + "-default"
    confirm = item.api.llm_profile_delete(other)["confirm"]
    assert confirm["body"].startswith("プロファイル「OpenAI」を削除しますか？\n") and "API キーも削除します" in confirm["body"]
    assert item.names() == ["既定", "OpenAI"] and item.key_of(other) == KEY  # 確かめの前は何も消さない
    done = item.api.llm_profile_answer(confirm["token"], "yes")
    assert done["ok"] and done["message"] == "プロファイル「OpenAI」を削除しました" and item.names() == ["既定"]
    assert item.key_of(other) is None and item.key_of("default") == KEY + "-default"
    assert done["view"]["selected_id"] == "default"


def test_delete_answered_no_keeps_everything(item: Item):
    other = item.seed()
    confirm = item.api.llm_profile_delete(other)["confirm"]
    assert item.api.llm_profile_answer(confirm["token"], "no") == {"ok": True} and item.names() == ["既定", "OpenAI"]


# --- 使う ---


def test_use_switches_active_and_the_active_one_says_it_is_in_use(item: Item):
    other = item.seed()
    assert item.api.llm_profile_use("default", item.typed())["message"] == "既定です"
    done = item.api.llm_profile_use(other, item.typed(other))
    assert done["ok"] and done["message"] == "「OpenAI」を既定にしました" and lp.load_profiles(item.file).active == other
    assert done["view"]["active_id"] == other and done["view"]["editor"]["in_use"] is True
    assert any(row["in_use"] and row["id"] == other for row in done["view"]["profiles"])


def test_use_with_unsaved_changes_is_refused_with_the_save_first_sentence(item: Item):
    other = item.seed()
    result = item.api.llm_profile_use(other, item.typed(other, model="打ちかけ"))
    assert result["message"] == "保存していない変更があります。先に「保存」を押してください" and result["message_ok"] is False
    assert lp.load_profiles(item.file).active == "default"


# --- キー ---


def test_the_key_goes_to_the_vault_and_nothing_returned_contains_it(item: Item):
    item.seed()
    results = [
        item.save_key("default", KEY),
        item.api.llm_profiles_view("default"),
        item.api.llm_key_save("default", "short"),
        item.api.llm_key_save("default", "has space in it 123456"),
        item.api.llm_profile_select("default", item.typed(), "default"),
    ]
    first = results[0]
    assert first["ok"] and first["message_ok"] and first["clear_key"] is True and item.key_of("default") == KEY
    assert first["view"]["key"] == {"status": "saved", "text": "保存済み …WXYZ", "saved": True}
    for value in results:
        text = json.dumps(value, ensure_ascii=False)
        assert KEY not in text and "sk-TEST" not in text  # キーの頭も出さない（末尾4文字だけ）
    assert item.api.llm_key_save("default", "short")["message_ok"] is False
    assert [item.key_of(pid) for pid in ("default",)] == [KEY]  # 形の違うキーでは何も変えない


def test_a_key_that_is_already_there_asks_before_replacing_and_the_second_call_with_the_token_replaces(item: Item):
    item.seed()
    item.save_key("default", KEY)
    asked = item.api.llm_key_save("default", NEW_KEY)
    confirm = asked["confirm"]
    assert confirm["kind"] == "key_replace" and confirm["body"] == "「既定」のキー（末尾 WXYZ）を置き換えますか？"
    assert NEW_KEY not in json.dumps(asked, ensure_ascii=False) and item.key_of("default") == KEY  # 1回目は入れない
    wrong = item.api.llm_key_save("default", NEW_KEY, "0" * 16)
    assert wrong.get("confirm", {}).get("kind") == "key_replace" and item.key_of("default") == KEY  # 札が違えば、また確かめる
    asked = item.api.llm_key_save("default", NEW_KEY)
    done = item.api.llm_key_save("default", NEW_KEY, asked["confirm"]["token"])
    assert done["ok"] and done["message_ok"] and item.key_of("default") == NEW_KEY and done["clear_key"] is True
    assert NEW_KEY not in json.dumps(done, ensure_ascii=False)
    again = item.api.llm_key_save("default", KEY, asked["confirm"]["token"])  # 札は1回だけ
    assert again.get("confirm") is not None and item.key_of("default") == NEW_KEY


def test_a_short_key_replace_question_has_no_tail(item: Item):
    item.seed()
    item.save_key("default", "a" * 10)
    confirm = item.api.llm_key_save("default", NEW_KEY)["confirm"]
    assert confirm["body"] == "「既定」のキーを置き換えますか？"


def test_an_unknown_state_asks_whether_a_key_may_already_be_there_without_reading_it(item: Item):
    item.seed()
    item.vault.store[("CommandPilot/LLM/default/APIKey", "api_key")] = "a" * 10  # この版より前に保存した鍵（控えが無い）
    confirm = item.api.llm_key_save("default", NEW_KEY)["confirm"]
    assert confirm["body"] == "「既定」のキーが保存されている場合は置き換えます。保存しますか？" and item.key_of("default") == "a" * 10


def test_declining_the_replacement_keeps_the_key_and_clears_the_field(item: Item):
    item.seed()
    item.save_key("default", KEY)
    asked = item.api.llm_key_save("default", NEW_KEY)["confirm"]
    declined = item.api.llm_profile_answer(asked["token"], "no")
    assert declined == {"ok": True, "clear_key": True} and item.key_of("default") == KEY
    assert item.api.llm_profile_answer(asked["token"], "no")["code"] == "not_waiting"


def test_key_delete_asks_and_yes_deletes_only_that_profiles_key(item: Item):
    other = item.seed()
    item.vault.store[(f"CommandPilot/LLM/{other}/APIKey", "api_key")] = KEY
    item.vault.store[("CommandPilot/LLM/default/APIKey", "api_key")] = KEY + "-d"
    asked = item.api.llm_key_delete(other)
    assert asked["confirm"]["kind"] == "key_delete" and "API キーを削除しますか" in asked["confirm"]["body"] and asked["clear_key"] is True
    assert item.key_of(other) == KEY
    done = item.api.llm_profile_answer(asked["confirm"]["token"], "yes")
    assert done["ok"] and item.key_of(other) is None and item.key_of("default") == KEY + "-d" and done["clear_key"] is True
    assert KEY not in json.dumps(done, ensure_ascii=False)
    refused = item.api.llm_profile_answer(asked["confirm"]["token"], "yes")
    assert refused["code"] == "not_waiting"


def test_keys_are_refused_for_a_profile_that_is_not_there_and_for_the_cli_formats(item: Item):
    item.seed()
    assert item.api.llm_key_save("f" * 32, KEY)["message_ok"] is False and item.vault.store == {}
    cli = item.api.llm_profile_add("default", item.typed(), "claude-code-cli")["view"]["selected_id"]
    refused = item.api.llm_key_save(cli, KEY)
    assert refused["message"] == "この形式は CLI のログインを使います。キーは使いません" and item.vault.store == {}
    assert item.api.llm_key_delete(cli)["message_ok"] is False
    assert item.view(cli)["key_shown"] is False and item.view(cli)["cli_login_note"] == "この形式は CLI のログインを使います。キーは使いません"
    assert item.view("default")["key_shown"] is True


def test_the_key_can_be_saved_for_the_unsaved_default_without_creating_the_profile_file(item: Item):
    done = item.save_key("default", KEY)
    assert done["ok"] and done["message_ok"] and item.key_of("default") == KEY and not item.file.exists()  # キーだけ保管庫へ（ファイルは作らない）


def test_the_key_never_lingers_as_an_attribute_of_the_objects(item: Item):
    item.seed()
    item.save_key("default", KEY)
    asked = item.api.llm_key_save("default", NEW_KEY)
    assert asked["confirm"]
    for owner in (item.api._llm, item.api._llm._pending):
        assert NEW_KEY not in repr(vars(owner)) and KEY not in repr(vars(owner))


# --- CLI の場所 ---


def test_choose_cli_returns_the_chosen_path_or_none_and_writes_nothing(item: Item):
    item.chosen.append("/opt/lab/claude")
    assert item.api.llm_choose_cli("") == {"ok": True, "path": "/opt/lab/claude"}
    assert item.api.llm_choose_cli("/x") == {"ok": True, "path": None}  # 選ばずに閉じた
    assert not item.root.exists()


def test_choose_cli_fails_when_there_is_no_window(tmp_path: Path):
    rig = Rig(tmp_path, locations=Locations(tmp_path / "s", tmp_path / "s" / "config.toml", tmp_path / "d"))
    try:
        assert rig.api.llm_choose_cli("")["ok"] is False
    finally:
        rig.close()


# --- 役割の設定 ---


def test_the_role_rows_come_from_the_part_tomls_and_leave_out_the_log_name_rule(item: Item):
    roles = item.view()["roles"]
    assert [row["role"] for row in roles["rows"]] == ["fast", "strong"]
    fast, strong = roles["rows"]
    assert fast["label"] == "fast（大量・単純な処理：依頼の整理・出力の解析・参照系判定）"
    assert strong["label"] == "strong（推論が必要な処理：次のコマンドの選定・レポート作成）"
    assert [(p["name"], p["label"], p["role"]) for p in roles["parts"]] == [
        ("intake", "依頼の整理", "fast"), ("read_output", "出力の解析", "fast"), ("read_judge", "参照系判定", "fast"),
        ("next_step", "次のコマンドの選定", "strong"), ("report", "レポート作成", "strong")]
    assert "ログ名の規則" not in json.dumps(roles, ensure_ascii=False).replace("ログ名の規則など", "")
    assert roles["note"] == "機器に関係しない処理（ログファイル名の作成など）では、役割ごとの設定を使わず、AI パネルで選択したプロファイルを使います"
    assert roles["main_option"] == "AI パネルで選択したプロファイル（既定）" and roles["part_default_option"] == "役割ごとの設定に従う（既定）"


def test_roles_save_writes_only_the_llm_table_of_config_toml(item: Item):
    other = item.seed()
    before = item.file.read_bytes()
    done = item.api.llm_roles_save({"fast": other, "strong": "default", "parts": {"report": other, "intake": ""}})
    assert done["ok"] and done["message"] == "役割ごとの設定を保存しました"
    config = load_config(item.root / "config.toml")
    assert (config.llm.fast_profile, config.llm.strong_profile, config.llm.part_profiles) == (other, "default", (("report", other),))
    assert item.file.read_bytes() == before  # llm-profiles.json は変えない
    roles = done["view"]["roles"]
    assert roles["rows"][0]["value"] == other and roles["parts"][4]["value"] == other and roles["choices"][1] == {"id": other, "name": "OpenAI"}


def test_roles_with_a_gone_profile_are_shown_as_missing_and_saved_back_unchanged(item: Item):
    item.seed()
    item.api.llm_roles_save({"fast": "f" * 32, "strong": "", "parts": {}})
    roles = item.view()["roles"]
    assert roles["rows"][0]["value"] == "f" * 32 and roles["rows"][0]["missing"] is True and roles["missing_label"] == "（見つかりません）"
    assert item.api.llm_roles_save({"fast": "f" * 32, "strong": "", "parts": {}})["ok"]  # 消えたプロファイルを指していても誤りにしない


def test_roles_save_refuses_bad_values_without_writing(item: Item):
    item.seed()
    for roles in (
        {"fast": "not-an-id", "strong": "", "parts": {}}, {"fast": "", "strong": "", "parts": {"next_step": "bad"}},
        {"fast": "", "strong": "", "parts": {"no_such_part": "default"}}, {"fast": "", "strong": "", "parts": {"log_name_rule": "default"}},
        {"fast": 5, "strong": "", "parts": {}}, "text", {"fast": "", "strong": "", "parts": []},
    ):
        result = item.api.llm_roles_save(roles)
        assert result["ok"] is False, roles
    assert not (item.root / "config.toml").exists()


def test_the_warnings_of_unreadable_config_values_are_shown_in_the_roles_view(item: Item):
    item.root.mkdir(parents=True)
    (item.root / "config.toml").write_text(
        'schema_version = "1"\n[llm]\nfast_profile = "oops"\n[llm.part_profiles]\nno_such_part = "default"\nreport = "default"\n', encoding="utf-8")
    roles = item.view()["roles"]
    text = "\n".join(roles["warnings"])
    assert "fast_profile の値がプロファイルの id の形ではない" in text and "no_such_part" in text
    assert roles["rows"][0]["value"] == "" and roles["parts"][4]["value"] == "default"


def test_an_unreadable_config_toml_blocks_the_roles_save_but_not_the_profiles(item: Item):
    item.root.mkdir(parents=True)
    (item.root / "config.toml").write_text("this is = not [valid", encoding="utf-8")
    roles = item.view()["roles"]
    assert roles["error"].startswith("設定ファイルを読み込めません") and item.api.llm_roles_save({"fast": "", "strong": "", "parts": {}})["ok"] is False
    assert item.api.llm_profile_add("default", item.typed(), "openai")["ok"]  # プロファイルの登録は別の置き場


def test_a_broken_profiles_file_gives_an_error_in_the_view_and_refuses_the_operations(item: Item):
    item.root.mkdir(parents=True)
    item.file.write_text("broken " + KEY, encoding="utf-8")
    view = item.api.llm_profiles_view()["view"]
    assert view["error"] and KEY not in view["error"] and view["profiles"] == []
    typed = {"name": "x", "api_format": "chat-completions", "model": "", "base_url": "", "wire": {}}
    for result in (item.api.llm_profile_add("default", typed, "openai"), item.api.llm_profile_delete("default")):
        assert result.get("message_ok") is False
    assert item.file.read_text(encoding="utf-8") == "broken " + KEY  # 壊れたファイルは書き換えない


def test_bad_arguments_are_refused_as_invalid_input(item: Item):
    for call in (
        lambda: item.api.llm_profile_save(5, item.typed()), lambda: item.api.llm_profile_save("default", "text"),
        lambda: item.api.llm_profile_add("default", item.typed(), "no-such-template"),
        lambda: item.api.llm_profile_select("default", item.typed(), 5), lambda: item.api.llm_profile_answer(5, "yes"),
        lambda: item.api.llm_key_save("default", 5), lambda: item.api.llm_profile_delete(None),
    ):
        assert call()["code"] == "invalid_input"


def test_without_a_settings_folder_the_doors_refuse(tmp_path: Path):
    rig = Rig(tmp_path)
    try:
        assert rig.api.llm_profiles_view()["code"] == "no_settings" and rig.api.llm_roles_save({})["code"] == "no_settings"
    finally:
        rig.close()


def test_the_state_that_the_window_keeps_has_no_place_for_a_key():
    from commandpilot.gui import llm_settings

    assert set(inspect.signature(llm_settings._Pending).parameters) == {"kind", "target", "token", "body", "template", "source", "digest", "names"}  # 確かめ待ちの操作だけ（REQ-91：取り込むファイルの場所・ハッシュ・足す名前を足した。キーの置き場は無い）


def test_the_roles_text_names_the_ai_pane_profile_not_the_active_one():
    """役割ごとの欄の説明は、主のプロファイル（AI の欄で選んだもの・CLI の --profile）と言い、llm-profiles.json の active
    （「このプロファイルを使う」）とは言わない。選ぶ欄の文言・注記と同じ言い方。"""
    import re

    from commandpilot.gui import llm_settings

    html = (Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static" / "index.html").read_text("utf-8")
    start = html.index("<h3 class=\"cp-section-title\">役割ごとのプロファイル</h3>")
    section = re.sub(r"<[^>]+>", "", html[start:html.index("</section>", start)])
    assert "このプロファイルを使う" not in section
    assert "選択しない場合は、AI パネルで選択したプロファイルを使います" in section
    assert llm_settings.MAIN_OPTION == "AI パネルで選択したプロファイル（既定）" and "このプロファイルを使う" not in llm_settings.ROLES_NOTE
