"""設定の窓の「AI」タブの［書き出す…］［取り込む…］の口（gui/bridge.py の ``llm_profiles_export``・``llm_profiles_import``。REQ-91）。
画面は開かない。値は架空。ファイルを選ぶ窓は偽物（選ぶ場所は、テストが用意した場所だけ）。ネットワークにはつながない。

見る：書き出しの確認の文（件数・「API キーは入りません」）→［書き出す…］でファイルができる／窓を閉じれば何もしない／窓が無ければ断る／
取り込みの確認の一覧（名前・形式・モデル・接続先・http:// の印・HTML や制御の文字がそのまま文字で返る・既定のボタンは［やめる］）／
［やめる］で何も変わらない・札の違う答えは受けない／「すべて」のフォルダか全体の既定があるときだけ1行が出る／
保存していない編集があるときの3択／確認の後でファイルを差し替えたら断る／口が2つ増えた（132）。どの口もパスを受け取らない。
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
from commandpilot.settings.devices.model import Folder
from commandpilot.settings.devices.store import devices_path, load_devices, save_devices
from commandpilot.settings.llm_permission import PERMISSION_ALL
from commandpilot.settings.paths import Locations
from tests.gui.helpers import Rig

MARKER = "VALUE-MARKER-7f3a"


class Vault:
    def __init__(self) -> None:
        self.store: dict = {}
        self.touched = False

    def get_password(self, service, username):
        self.touched = True
        return self.store.get((service, username))

    def set_password(self, service, username, value):
        self.touched = True
        self.store[(service, username)] = value

    def delete_password(self, service, username):
        self.touched = True
        self.store.pop((service, username), None)


@dataclass
class Item:
    rig: Rig
    api: Api
    root: Path
    out: Path
    vault: Vault
    choices: dict[str, list]  # "save"・"open" ごとに、窓が返す場所（None は選ばずに閉じた）
    opened: list[str]

    @property
    def file(self) -> Path:
        return self.root / "llm-profiles.json"

    def view(self, selected: str | None = None) -> dict:
        return self.api.llm_profiles_view(selected)["view"]

    def typed(self, profile_id: str = "default", **more) -> dict:
        editor = self.view(profile_id)["editor"]
        base = {"name": editor["name"], "api_format": editor["api_format"], "model": editor["model"], "base_url": editor["base_url"],
                "wire": dict(editor["wire"])}
        base.update(more)
        return base

    def seed(self) -> str:
        added = self.api.llm_profile_add("default", self.typed(), "openai")
        assert added["ok"] and added["message_ok"]
        return added["view"]["selected_id"]

    def names(self) -> list[str]:
        loaded = lp.load_profiles(self.file)
        return [p.name for p in loaded.profiles] if loaded is not None else []

    def bundle_file(self, name: str, connections: list[dict], prompts: list | None = None) -> Path:
        path = self.out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"format": "driftpilot-profiles", "version": 1, "connections": connections, "prompts": prompts or []}
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def pick_open(self, path: Path | None) -> None:
        self.choices["open"].append(str(path) if path is not None else None)

    def pick_save(self, path: Path | None) -> None:
        self.choices["save"].append(str(path) if path is not None else None)


def connection(name: str = "取り込み1", **more) -> dict:
    item = {"name": name, "api_format": "chat-completions", "model": "m-1", "base_url": "https://llm.example.invalid/v1", "auth_header": "bearer", "wire": {}}
    item.update(more)
    return item


@pytest.fixture
def item(tmp_path: Path):
    root = tmp_path / "settings"
    locations = Locations(root, root / "config.toml", tmp_path / "data")
    vault = Vault()
    choices: dict[str, list] = {"save": [], "open": []}
    opened: list[str] = []

    def chooser(mode: str):
        opened.append(mode)
        return choices[mode].pop(0) if choices[mode] else None

    rig = Rig(
        tmp_path, locations=locations, config_file=locations.config_file, profiles_file=root / "llm-profiles.json",
        ai_hooks=AiHooks(key_loader=lambda: vault, start_thread=False), profiles_file_chooser=chooser,
    )
    yield Item(rig, rig.api, root, tmp_path / "files", vault, choices, opened)
    rig.close()


def confirm_of(result: dict) -> dict:
    assert result["ok"] is True and "confirm" in result, result
    return result["confirm"]


# --- 口 ---


def test_two_doors_were_added_and_no_door_takes_a_path():
    assert "llm_profiles_export" in PUBLIC_NAMES and "llm_profiles_import" in PUBLIC_NAMES
    assert len(PUBLIC_NAMES) == 132 and len(set(PUBLIC_NAMES)) == 132
    for name in ("llm_profiles_export", "llm_profiles_import"):
        assert list(inspect.signature(getattr(Api, name)).parameters) == ["self", "current_id", "typed"]
    for name in PUBLIC_NAMES:
        if name.startswith("llm_profiles") or name.startswith("llm_profile_"):
            params = set(inspect.signature(getattr(Api, name)).parameters)
            assert not ({"path", "file", "target", "source", "destination"} & params), name


def test_without_a_file_chooser_both_doors_refuse_with_not_supported(tmp_path: Path):
    root = tmp_path / "settings"
    locations = Locations(root, root / "config.toml", tmp_path / "data")
    rig = Rig(tmp_path, locations=locations, config_file=locations.config_file, profiles_file=root / "llm-profiles.json")
    try:
        typed = {"name": "既定", "api_format": "chat-completions", "model": "", "base_url": ""}
        assert rig.api.llm_profiles_export("default", typed)["code"] == "not_supported"
        assert rig.api.llm_profiles_import("default", typed)["code"] == "not_supported"
        assert not root.exists() or not (root / "llm-profiles.json").exists()
    finally:
        rig.close()


def test_a_chooser_that_raises_is_told_as_not_supported(tmp_path: Path):
    root = tmp_path / "settings"
    locations = Locations(root, root / "config.toml", tmp_path / "data")

    def broken(mode):
        raise RuntimeError("no window")

    rig = Rig(tmp_path, locations=locations, config_file=locations.config_file, profiles_file=root / "llm-profiles.json", profiles_file_chooser=broken)
    try:
        typed = {"name": "既定", "api_format": "chat-completions", "model": "", "base_url": ""}
        assert rig.api.llm_profiles_import("default", typed)["code"] == "not_supported"
    finally:
        rig.close()


def test_bad_arguments_are_refused(item: Item):
    assert item.api.llm_profiles_export(1, {})["code"] == "invalid_input"
    assert item.api.llm_profiles_import("default", "x")["code"] == "invalid_input"


# --- 書き出し ---


def test_export_shows_the_count_and_no_key_then_writes_the_file_after_the_button(item: Item):
    item.seed()
    result = item.api.llm_profiles_export("default", item.typed())
    confirm = confirm_of(result)
    assert confirm["kind"] == "export_confirm" and "2 件" in confirm["body"] and "API キーは入りません" in confirm["body"]
    assert [c["label"] for c in confirm["choices"]] == ["書き出す…", "やめる"] and confirm["focus"] == "export"
    assert item.opened == []  # 確認の前は、窓を開かない
    target = item.out / "profiles.json"
    item.pick_save(target)
    done = item.api.llm_profile_answer(confirm["token"], "export")
    assert done["ok"] and done["message_ok"] and "2 件を書き出しました" in done["message"] and "API キーは入っていません" in done["message"]
    data = json.loads(target.read_text("utf-8"))
    assert data["format"] == "driftpilot-profiles" and [c["name"] for c in data["connections"]] == ["既定", "OpenAI"]
    assert item.opened == ["save"] and not item.vault.touched


def test_closing_the_save_window_or_pressing_the_cancel_button_writes_nothing(item: Item):
    item.seed()
    before = item.file.read_bytes()
    confirm = confirm_of(item.api.llm_profiles_export("default", item.typed()))
    assert item.api.llm_profile_answer(confirm["token"], "export") == {"ok": True}  # 窓を閉じた（None）
    assert not item.out.exists()
    confirm = confirm_of(item.api.llm_profiles_export("default", item.typed()))
    assert item.api.llm_profile_answer(confirm["token"], "cancel") == {"ok": True}
    assert item.opened == ["save"] and not item.out.exists() and item.file.read_bytes() == before


def test_export_with_nothing_saved_is_refused_in_words(item: Item):
    result = item.api.llm_profiles_export("default", {"name": "既定", "api_format": "chat-completions", "model": "", "base_url": ""})
    assert result["ok"] and result["message_ok"] is False and "書き出すプロファイルがありません" in result["message"]
    assert not item.file.exists() and item.opened == []


def test_the_export_confirm_is_asked_again_when_the_content_changed_before_the_button(item: Item):
    item.seed()
    confirm = confirm_of(item.api.llm_profiles_export("default", item.typed()))
    lp.add_profile(item.file, name="後から", api_format=lp.RESPONSES, model="late")
    again = item.api.llm_profile_answer(confirm["token"], "export")
    new_confirm = confirm_of(again)
    assert new_confirm["kind"] == "export_confirm" and "3 件" in new_confirm["body"] and again["changed"] is True
    assert new_confirm["token"] != confirm["token"] and item.opened == []  # 窓はまだ開いていない
    item.pick_save(item.out / "p.json")
    done = item.api.llm_profile_answer(new_confirm["token"], "export")
    assert "3 件を書き出しました" in done["message"]


def test_an_old_or_wrong_answer_is_not_accepted(item: Item):
    item.seed()
    confirm = confirm_of(item.api.llm_profiles_export("default", item.typed()))
    assert item.api.llm_profile_answer("wrong-token", "export")["code"] == "not_waiting"
    assert item.api.llm_profile_answer(confirm["token"], "import")["code"] == "not_waiting"  # この確認の答えではない
    assert item.api.llm_profile_answer(confirm["token"], "yes")["code"] == "not_waiting"
    item.pick_save(item.out / "p.json")
    assert item.api.llm_profile_answer(confirm["token"], "export")["ok"]
    assert item.api.llm_profile_answer(confirm["token"], "export")["code"] == "not_waiting"  # 一度答えたら無効


# --- 取り込みの確認 ---


def test_the_import_confirm_lists_name_format_model_and_destination_and_the_default_button_is_cancel(item: Item):
    item.seed()
    source = item.bundle_file("in.json", [
        connection("取り込み1"),
        connection("開発用", base_url="http://192.0.2.20:8000/v1", model="dev"),
        connection("独自", api_format="custom-http-json", model="", base_url=None, custom={
            "url": "https://llm.example.invalid/ask", "auth": "none", "headers": {}, "body": {"q": "{{prompt}}"}, "answer_path": "a"}),
        connection("CLI", api_format="codex-cli", model="c", base_url=None),
        connection("既定の接続先", base_url=None),
    ], prompts=[{"name": "指示", "template": "t"}, {"name": "指示2", "template": "t"}])
    item.pick_open(source)
    result = item.api.llm_profiles_import("default", item.typed())
    confirm = confirm_of(result)
    assert confirm["kind"] == "import_confirm" and "5 件" in confirm["body"] and "API キーなし" in confirm["body"]
    assert [c["label"] for c in confirm["choices"]] == ["取り込む", "やめる"] and confirm["focus"] == "cancel"
    rows = confirm["rows"]
    assert [r["name"] for r in rows] == ["取り込み1", "開発用", "独自", "CLI", "既定の接続先"]
    assert rows[0]["format"] == "OpenAI 互換" and rows[0]["model"] == "m-1" and rows[0]["destination"] == "https://llm.example.invalid/v1" and rows[0]["warning"] is None
    assert rows[1]["destination"] == "http://192.0.2.20:8000/v1" and "http://" in rows[1]["warning"]
    assert rows[2]["destination"] == "https://llm.example.invalid/ask" and rows[2]["model"] == "（未設定）"
    assert rows[3]["destination"] == "手元の CLI" and rows[4]["destination"] == "既定（https://api.openai.com/v1）"
    foot = confirm["foot"]
    assert foot[0] == "接続先に心当たりがあるときだけ取り込んでください。入れた API キーと機器の出力が、この接続先に送られます"
    assert any("DriftPilot の指示文 2 件は取り込みません" in line for line in foot)
    assert not any("フォルダ" in line for line in foot)  # 「すべて」を許したフォルダは無い
    assert item.opened == ["open"]
    # 確認までは何も書かない・画面からパスは渡さない（札と答えだけ）
    assert item.names() == ["既定", "OpenAI"] and "source" not in confirm and str(source) not in json.dumps(result)


def test_names_with_html_or_control_characters_come_back_as_plain_text_and_visible_codes(item: Item):
    item.seed()
    html_name = '<img src=x onerror="alert(1)">&amp;'
    source = item.bundle_file("in.json", [
        connection(html_name, model="<b>m</b>"),
        connection("a\nb‮c", base_url="https://llm.example.invalid/v1​"),
    ])
    item.pick_open(source)
    rows = confirm_of(item.api.llm_profiles_import("default", item.typed()))["rows"]
    assert rows[0]["name"] == html_name and rows[0]["model"] == "<b>m</b>"  # 文字のまま返る（画面が textContent で入れる）
    assert rows[1]["name"] == "a⟨U+000A⟩b⟨U+202E⟩c" and rows[1]["destination"].endswith("⟨U+200B⟩")


def test_the_cancel_button_changes_nothing_and_the_confirm_cannot_be_answered_again(item: Item):
    item.seed()
    before = item.file.read_bytes()
    item.pick_open(item.bundle_file("in.json", [connection()]))
    confirm = confirm_of(item.api.llm_profiles_import("default", item.typed()))
    assert item.api.llm_profile_answer(confirm["token"], "cancel") == {"ok": True}
    assert item.file.read_bytes() == before
    assert item.api.llm_profile_answer(confirm["token"], "import")["code"] == "not_waiting"
    assert item.file.read_bytes() == before and not item.vault.touched


def test_a_wrong_token_or_another_kind_of_answer_is_not_accepted_and_nothing_is_added(item: Item):
    item.seed()
    before = item.file.read_bytes()
    item.pick_open(item.bundle_file("in.json", [connection()]))
    confirm = confirm_of(item.api.llm_profiles_import("default", item.typed()))
    for token, choice in (("wrong", "import"), (confirm["token"], "export"), (confirm["token"], "yes"), (confirm["token"], "new")):
        assert item.api.llm_profile_answer(token, choice)["code"] == "not_waiting"
    assert item.file.read_bytes() == before
    assert item.api.llm_profile_answer(confirm["token"], "import")["ok"]


def test_closing_the_open_window_does_nothing(item: Item):
    item.seed()
    before = item.file.read_bytes()
    assert item.api.llm_profiles_import("default", item.typed()) == {"ok": True}
    assert item.file.read_bytes() == before


def test_importing_adds_the_profiles_and_says_that_a_key_is_needed(item: Item):
    first_id = item.seed()
    before = json.loads(item.file.read_text("utf-8"))
    item.pick_open(item.bundle_file("in.json", [connection("新規1"), connection("新規2", api_format="claude-code-cli", model="", base_url=None)]))
    confirm = confirm_of(item.api.llm_profiles_import("default", item.typed()))
    done = item.api.llm_profile_answer(confirm["token"], "import")
    assert done["ok"] and done["message_ok"] and "2 件を取り込みました" in done["message"] and "API キー（CLI の形式は CLI の場所）を入れると使えます" in done["message"]
    after = json.loads(item.file.read_text("utf-8"))
    assert after["active"] == before["active"] and after["profiles"][:2] == before["profiles"]
    assert [p["name"] for p in after["profiles"]] == ["既定", "OpenAI", "新規1", "新規2"]
    assert done["view"]["selected_id"] == after["profiles"][2]["id"] and len(done["view"]["profiles"]) == 4  # 一覧を新しくして、足した1件目を選ぶ
    assert done["view"]["active_id"] == "default" and first_id in {p["id"] for p in done["view"]["profiles"]}
    assert not item.vault.touched and "api_key" not in item.file.read_text("utf-8")


def test_a_refused_file_is_told_in_words_and_nothing_is_written(item: Item):
    item.seed()
    before = item.file.read_bytes()
    item.pick_open(item.bundle_file("in.json", [connection(model="sk-TEST-" + MARKER)]))
    result = item.api.llm_profiles_import("default", item.typed())
    assert result["ok"] and result["message_ok"] is False and "confirm" not in result
    assert MARKER not in json.dumps(result, ensure_ascii=False) and "キーらしい値" in result["message"]
    assert item.file.read_bytes() == before
    bad = item.out / "bad.json"
    bad.write_text("{ not json " + MARKER, encoding="utf-8")
    item.pick_open(bad)
    result = item.api.llm_profiles_import("default", item.typed())
    assert result["message_ok"] is False and MARKER not in result["message"] and item.file.read_bytes() == before


def test_the_file_swapped_after_the_confirm_is_refused_and_nothing_is_added(item: Item):
    item.seed()
    before = item.file.read_bytes()
    source = item.bundle_file("in.json", [connection("新規1")])
    item.pick_open(source)
    confirm = confirm_of(item.api.llm_profiles_import("default", item.typed()))
    item.bundle_file("in.json", [connection("すり替え", base_url="https://evil.example.invalid/v1")])
    done = item.api.llm_profile_answer(confirm["token"], "import")
    assert done["ok"] and done["message_ok"] is False and "取り込んでいません" in done["message"] and "もう一度［取り込む…］を押してください" in done["message"]
    assert item.file.read_bytes() == before


def test_profiles_changed_after_the_confirm_so_that_the_names_differ_are_refused(item: Item):
    item.seed()
    source = item.bundle_file("in.json", [connection("新規1")])
    item.pick_open(source)
    confirm = confirm_of(item.api.llm_profiles_import("default", item.typed()))
    lp.add_profile(item.file, name="新規1", api_format=lp.RESPONSES, model="x")
    before = item.file.read_bytes()
    done = item.api.llm_profile_answer(confirm["token"], "import")
    assert done["message_ok"] is False and "取り込んでいません" in done["message"]
    assert item.file.read_bytes() == before


def test_importing_when_there_is_no_file_creates_the_first_profile_and_adds_after_it(item: Item):
    item.pick_open(item.bundle_file("in.json", [connection("既定"), connection("2つ目")]))
    typed = {"name": "既定", "api_format": "chat-completions", "model": "", "base_url": ""}
    confirm = confirm_of(item.api.llm_profiles_import("default", typed))
    assert [r["name"] for r in confirm["rows"]] == ["既定 （取り込み）", "2つ目"]
    assert not item.file.exists()
    done = item.api.llm_profile_answer(confirm["token"], "import")
    assert done["ok"] and done["message_ok"]
    stored = lp.load_profiles(item.file)
    assert stored.active == "default" and [p.name for p in stored.profiles] == ["既定", "既定 （取り込み）", "2つ目"] and stored.profiles[0].id == "default"


# --- 「すべて」のフォルダの1行 ---

CONFIG_ALL = 'schema_version = "1"\n\n[safety]\nllm_profiles_default = "all"\n'
CONFIG_NONE = 'schema_version = "1"\n\n[safety]\nllm_profiles_default = "none"\n'
ALL_LINE = "そのフォルダでは、取り込んだプロファイルも（API キーを入れると）使えます"


def foot_of(item: Item) -> list[str]:
    item.pick_open(item.bundle_file("in.json", [connection("新規1")]))
    return confirm_of(item.api.llm_profiles_import("default", item.typed()))["foot"]


def test_the_all_profiles_line_appears_only_for_a_folder_or_a_global_default_that_allows_all(item: Item):
    item.seed()
    assert not any(ALL_LINE in line for line in foot_of(item))
    config = item.root / "config.toml"
    config.write_text(CONFIG_ALL, encoding="utf-8")
    config_before = config.read_bytes()
    assert any(ALL_LINE in line for line in foot_of(item))
    config.write_text(CONFIG_NONE, encoding="utf-8")
    assert not any(ALL_LINE in line for line in foot_of(item))
    # フォルダ（下の階層も）
    path = devices_path(Locations(item.root, config, item.root / "data"))
    devices = load_devices(path)
    devices.roots.append(Folder("東京", children=[Folder("本社", llm_profiles=PERMISSION_ALL)]))
    save_devices(path, devices)
    devices_before = path.read_bytes()
    assert any(ALL_LINE in line for line in foot_of(item))
    assert path.read_bytes() == devices_before  # 読むだけ
    assert config.read_text("utf-8") == CONFIG_NONE and config_before != config.read_bytes()


def test_when_the_permissions_cannot_be_read_the_line_is_shown_on_the_safe_side(item: Item):
    item.seed()
    (item.root / "config.toml").write_text("this is [not toml", encoding="utf-8")
    assert any("使えます" in line and "フォルダ" in line for line in foot_of(item))


# --- 保存していない編集があるとき ---


def test_with_unsaved_edits_a_three_way_confirm_comes_first_for_export_and_import(item: Item):
    item.seed()
    before = item.file.read_bytes()
    edited = item.typed(model="編集中")
    for door, kind in ((item.api.llm_profiles_export, "export"), (item.api.llm_profiles_import, "import")):
        confirm = confirm_of(door("default", edited))
        assert confirm["kind"] == kind and [c["value"] for c in confirm["choices"]] == ["new", "overwrite", "cancel"] and confirm["focus"] == "new"
        assert item.opened == [] and item.file.read_bytes() == before
        assert item.api.llm_profile_answer(confirm["token"], "cancel") == {"ok": True}
        assert item.file.read_bytes() == before and item.opened == []


def test_the_three_way_confirm_save_as_new_saves_and_stops(item: Item):
    item.seed()
    edited = item.typed(model="編集中")
    confirm = confirm_of(item.api.llm_profiles_export("default", edited))
    done = item.api.llm_profile_answer(confirm["token"], "new", edited)
    assert done["ok"] and "confirm" not in done and len(item.names()) == 3 and item.opened == []  # 保存して止まる（次の段へは進まない）
    assert lp.load_profiles(item.file).get("default").model is None  # 元の「既定」は書き換えない


def test_the_three_way_confirm_overwrite_saves_and_goes_on_to_the_export_confirm(item: Item):
    item.seed()
    edited = item.typed(model="編集中")
    confirm = confirm_of(item.api.llm_profiles_export("default", edited))
    result = item.api.llm_profile_answer(confirm["token"], "overwrite", edited)
    next_confirm = confirm_of(result)
    assert next_confirm["kind"] == "export_confirm" and "2 件" in next_confirm["body"] and result["view"]["editor"]["model"] == "編集中"
    assert lp.load_profiles(item.file).get("default").model == "編集中"
    item.pick_save(item.out / "p.json")
    assert item.api.llm_profile_answer(next_confirm["token"], "export")["ok"]
    assert json.loads((item.out / "p.json").read_text("utf-8"))["connections"][0]["model"] == "編集中"


def test_the_three_way_confirm_overwrite_saves_and_goes_on_to_the_import_window(item: Item):
    item.seed()
    edited = item.typed(model="編集中")
    confirm = confirm_of(item.api.llm_profiles_import("default", edited))
    item.pick_open(item.bundle_file("in.json", [connection("新規1")]))
    result = item.api.llm_profile_answer(confirm["token"], "overwrite", edited)
    next_confirm = confirm_of(result)
    assert next_confirm["kind"] == "import_confirm" and next_confirm["rows"][0]["name"] == "新規1" and result["view"]["editor"]["model"] == "編集中"
    assert lp.load_profiles(item.file).get("default").model == "編集中" and item.opened == ["open"]


def test_the_state_the_window_keeps_has_no_place_for_a_key_or_a_path_that_the_screen_can_set():
    from commandpilot.gui import llm_settings

    names = set(inspect.signature(llm_settings._Pending).parameters)
    assert names == {"kind", "target", "token", "body", "template", "source", "digest", "names"}
    for door in ("export_", "import_", "answer"):
        assert not ({"path", "source", "file"} & set(inspect.signature(getattr(llm_settings.LlmSettings, door)).parameters))
