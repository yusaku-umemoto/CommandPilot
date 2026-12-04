"""設定の窓の「AI」タブの「LLM のプロファイル」欄の決まり（settings/llm_profile_editor.py。REQ-57 A-3）。値は架空。画面は開かない。

見る：形式ごとに出す欄（DriftPilot の FORMAT_FIELDS と同じ）／ひな形10個の中身／作る名前／3択が要る条件・保存していない変更／削除を断る理由／
``http://`` の警告／CLI の形式でキーの欄を出さない／入力の確かめ（誤りの文に値が入らない）／操作（保存・別のプロファイルとして保存・新規・複製・削除・使う）。

DriftPilot の写し（third_party_src）の settings_model.py・messages.py は **読み込まずに** 構文だけ解いて、表と文言が同じことを確かめる
（写しは直さない・製品から import しない）。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from commandpilot.llm import check as llm_check
from commandpilot.llm.clients import custom_http
from commandpilot.settings import llm_keys
from commandpilot.settings import llm_profile_editor as ed
from commandpilot.settings import llm_profiles as lp
from commandpilot.settings.llm_profile_editor import ProfileInput, ProfileWireText
from commandpilot.settings.secret_index import SecretIndex

ROOT = Path(__file__).resolve().parents[1]
DRIFT = ROOT / "third_party_src" / "driftpilot-3eaf224" / "src" / "driftpilot"
MARKER = "VALUE-MARKER-7f3a"


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "settings" / "llm-profiles.json"


class Vault:
    """偽の保管庫（get・set・delete）。"""

    def __init__(self, store=None) -> None:
        self.store = dict(store or {})

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, value):
        self.store[(service, username)] = value

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


def typed(**more) -> ProfileInput:
    base = {"name": "既定", "api_format": "chat-completions", "model": "", "base_url": "", "wire": ProfileWireText()}
    base.update(more)
    return ProfileInput(**base)


def checks() -> ed.Checks:
    return llm_check.profile_checks()


# --- DriftPilot の写しと同じ表（構文だけ解く。import しない）---

_CONSTANTS = {
    "CHAT_COMPLETIONS": "chat-completions", "RESPONSES": "responses", "ANTHROPIC_MESSAGES": "anthropic-messages",
    "CUSTOM_HTTP_JSON": "custom-http-json", "CODEX_CLI": "codex-cli", "CLAUDE_CODE_CLI": "claude-code-cli",
    "AUTH_BEARER": "bearer", "AUTH_API_KEY": "api-key",
}


def _assignments(source: Path) -> dict[str, ast.expr]:
    tree = ast.parse(source.read_text(encoding="utf-8"))
    found: dict[str, ast.expr] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            found[node.targets[0].id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            found[node.target.id] = node.value
    return found


def _evaluate(node: ast.expr, namespace: dict) -> object:
    """タプル・辞書・文字・関数の呼び出し（名前は渡した表のものだけ）の式を、組み込みの関数なしで評価する。"""
    return eval(compile(ast.Expression(node), "<driftpilot-copy>", "eval"), {"__builtins__": {}}, namespace)  # noqa: S307 - 写しの表の式だけ


def _wire_tuple(max_output_tokens=None, max_tokens_name=None, thinking="off", thinking_param=None, query=()):
    return (max_output_tokens, max_tokens_name, thinking, thinking_param, tuple(query))


def drift_format_fields() -> dict[str, tuple[str, ...]]:
    assigned = _assignments(DRIFT / "screen_model" / "settings_model.py")
    namespace = dict(_CONSTANTS)
    for name in ("_OPENAI_FIELDS", "CUSTOM_TEXT_FIELDS", "CLI_TEXT_FIELDS", "FORMAT_FIELDS"):
        namespace[name] = _evaluate(assigned[name], namespace)
    return namespace["FORMAT_FIELDS"]


def drift_templates() -> dict[str, tuple]:
    settings_model = _assignments(DRIFT / "screen_model" / "settings_model.py")
    messages = _assignments(DRIFT / "messages.py")
    namespace = dict(_CONSTANTS)
    namespace["SMS_AZURE_BASE_URL_EXAMPLE"] = ast.literal_eval(messages["SMS_AZURE_BASE_URL_EXAMPLE"])
    namespace["DEFAULT_WIRE"] = _wire_tuple()
    namespace["WireOptions"] = _wire_tuple
    namespace["ThinkingParam"] = lambda name, on, off: (name, on, off)

    def template(api_format, base_url, auth_header="bearer", wire=None):
        return (api_format, base_url, auth_header, wire if wire is not None else _wire_tuple())

    namespace["ProfileTemplate"] = template
    return _evaluate(settings_model["PROFILE_TEMPLATES"], namespace)


def our_templates() -> dict[str, tuple]:
    def wire(w: lp.WireSetting) -> tuple:
        param = None if w.thinking_param is None else (w.thinking_param.name, w.thinking_param.on, w.thinking_param.off)
        return (w.max_output_tokens, w.max_tokens_name, w.thinking, param, tuple(w.query))

    return {key: (t.api_format, t.base_url, t.auth_header, wire(t.wire)) for key, t in ed.PROFILE_TEMPLATES.items()}


def test_the_format_fields_are_the_same_as_driftpilots_except_the_custom_definition_file_buttons():
    drift = {fmt: tuple(name for name in fields if name != "custom_file") for fmt, fields in drift_format_fields().items()}
    assert ed.FORMAT_FIELDS == drift  # 「定義の書き出し・読み込み」(custom_file)は作らない（依頼書のやらないこと）
    assert "custom_file" in drift_format_fields()["custom-http-json"]  # 差の理由が、写しの側に本当にあること


def test_the_ten_templates_have_the_same_contents_and_order_as_driftpilots():
    drift = drift_templates()
    assert list(ed.PROFILE_TEMPLATES) == list(drift) and our_templates() == drift
    assert len(ed.PROFILE_TEMPLATES) == 10 and ed.DEFAULT_TEMPLATE == "custom"


def test_the_template_names_formats_and_choices_are_the_same_as_driftpilots():
    messages = _assignments(DRIFT / "messages.py")
    for ours, theirs in (
        (ed.PROFILE_TEMPLATE_LABEL, "PROFILE_TEMPLATE_LABEL"), (ed.API_FORMAT_SHORT, "API_FORMAT_SHORT"),
        (ed.API_FORMAT_CHOICE, "API_FORMAT_CHOICE"), (ed.AUTH_HEADER_CHOICE, "AUTH_HEADER_CHOICE"),
        (ed.THINKING_CHOICE, "THINKING_CHOICE"),
    ):
        assert dict(ours) == ast.literal_eval(messages[theirs]), theirs
    # REQ-64：「送らない」を「送信しない」に直した（DriftPilot の文とは、この1語だけ違う）
    drift_auth = dict(ast.literal_eval(messages["CUSTOM_AUTH_CHOICE"]))
    assert {**dict(ed.CUSTOM_AUTH_CHOICE), "none": drift_auth["none"]} == drift_auth
    assert dict(ed.CUSTOM_AUTH_CHOICE)["none"] == "なし（キーを送信しない）"
    assert [label for _key, label in ed.TEMPLATE_CHOICES] == [
        "OpenAI", "OpenAI Responses", "Azure OpenAI", "Claude（Anthropic）", "Qwen", "DeepSeek", "ローカル AI", "Codex CLI", "Claude Code CLI", "独自 API"
    ]


def test_the_custom_auth_choices_follow_the_connection_part():
    assert ed.CUSTOM_AUTHS == custom_http.CUSTOM_AUTHS and set(ed.CUSTOM_AUTH_CHOICE) == set(custom_http.CUSTOM_AUTHS)


def test_the_messages_that_the_screen_shows_are_the_same_as_driftpilots_except_the_wording_of_the_title():
    messages = _assignments(DRIFT / "messages.py")
    for ours, theirs in (
        (ed.PROFILE_DISCARD_CHANGES, "PROFILE_DISCARD_CHANGES"), (ed.PROFILE_SAVE_FIRST, "PROFILE_SAVE_FIRST"),
        (ed.PROFILE_SAVE_AS_NEW, "PROFILE_SAVE_AS_NEW"),
        (ed.PROFILE_OVERWRITE, "PROFILE_OVERWRITE"), (ed.PROFILE_UNSAVED_DEFAULT, "PROFILE_UNSAVED_DEFAULT"),
        (ed.PROFILE_MARK_NO_KEY, "PROFILE_MARK_NO_KEY"),
        (ed.PROFILE_EDIT_TITLE, "PROFILE_EDIT_TITLE"), (ed.PROFILE_KEY_BOX, "PROFILE_KEY_BOX"), (ed.CLI_LOGIN_NOTE, "SETTINGS_NOTE_CLI_LOGIN"),
    ):
        assert ours == ast.literal_eval(messages[theirs]), theirs
    # REQ-64：「利用者」「送り先」などを標準の言葉に直した（DriftPilot の文とは、言葉だけ違う）
    assert ed.CODEX_CONFIG_NOTE == "ユーザーの ~/.codex/config.toml は読み込みません。送信先は Codex CLI のログイン時の既定です"
    assert "config.toml" in ast.literal_eval(messages["CODEX_CONFIG_NOTE"])
    # REQ-81 件32：「使用中」「使用中です」を「既定」「既定です」に直した（保存の値 active は変えない）
    assert ed.PROFILE_MARK_IN_USE == "既定" and ed.PROFILE_ALREADY_IN_USE == "既定です"
    assert ast.literal_eval(messages["PROFILE_MARK_IN_USE"]) == "使用中" and ast.literal_eval(messages["PROFILE_ALREADY_IN_USE"]) == "使用中です"
    assert ed.PROFILES_TITLE == "LLM のプロファイル" and ast.literal_eval(messages["PROFILES_TITLE"]) == "AI プロファイル"  # 言い換え


def test_the_formats_show_the_fields_that_the_table_says():
    assert "api_key" in ed.format_fields_of("chat-completions") and "auth_header" in ed.format_fields_of("responses")
    assert "auth_header" not in ed.format_fields_of("anthropic-messages") and "thinking" in ed.format_fields_of("anthropic-messages")
    assert "base_url" not in ed.format_fields_of("custom-http-json") and "custom_url" in ed.format_fields_of("custom-http-json")
    for cli in ("codex-cli", "claude-code-cli"):
        fields = ed.format_fields_of(cli)
        assert {"cli_path", "timeout_seconds", "cli_effort", "cli_login_note"} <= set(fields)
        assert not {"base_url", "api_key", "max_output_tokens", "thinking", "query"} & set(fields)
    assert "codex_note" in ed.format_fields_of("codex-cli") and "codex_note" not in ed.format_fields_of("claude-code-cli")


def test_the_key_box_is_not_shown_for_the_cli_formats():
    assert ed.key_box_shown("chat-completions") and ed.key_box_shown("custom-http-json") and ed.key_box_shown("anthropic-messages")
    assert not ed.key_box_shown("codex-cli") and not ed.key_box_shown("claude-code-cli")


# --- 名前 ---


def test_new_profile_names_count_up_and_template_names_use_the_label(path: Path):
    first = ed.add_new_profile(path)  # ファイルが無ければ、最初の1件（既定）も作る
    assert first.ok and first.message == "プロファイル「新しいプロファイル」を追加しました。名前・形式・モデルを入れて「保存」を押してください"
    second = ed.add_new_profile(path)
    assert "「新しいプロファイル 2」" in second.message
    assert "「OpenAI」" in ed.add_new_profile(path, "openai").message and "「OpenAI 2」" in ed.add_new_profile(path, "openai").message
    assert [p.name for p in lp.load_profiles(path).profiles] == ["既定", "新しいプロファイル", "新しいプロファイル 2", "OpenAI", "OpenAI 2"]
    assert not ed.add_new_profile(path, "no-such-template").ok


def test_a_new_profile_from_a_template_has_no_model_and_the_template_values(path: Path):
    action = ed.add_new_profile(path, "deepseek")
    profile = lp.load_profiles(path).get(action.select_id)
    assert profile.model is None and profile.base_url == "https://api.deepseek.com"
    assert profile.wire.max_tokens_name == "max_tokens" and profile.wire.thinking_param.name == "thinking"
    azure_id = ed.add_new_profile(path, "azure-openai").select_id
    azure = lp.load_profiles(path).get(azure_id)
    assert azure.auth_header == "api-key" and "<リソース名>" in azure.base_url


def test_duplicate_names_count_up_and_the_copy_gets_no_key(path: Path):
    lp.create_first(path)
    vault = Vault({("CommandPilot/LLM/default/APIKey", "api_key"): "TEST-KEY-0123456789"})
    one = ed.duplicate_selected(path, "default")
    two = ed.duplicate_selected(path, "default")
    assert one.ok and one.message == "プロファイル「既定 のコピー」を作りました。API キーは写していません" and "「既定 のコピー 2」" in two.message
    assert ("CommandPilot/LLM/%s/APIKey" % one.select_id, "api_key") not in vault.store  # キーは写さない（保管庫に触らない）
    assert not ed.duplicate_selected(path, "f" * 32).ok


# --- 保存していない変更・3択 ---


def test_editor_changed_compares_trimmed_values_and_the_wire_texts(path: Path):
    lp.create_first(path)
    editor = ed.profiles_view(path).editor
    assert not ed.editor_changed(editor, typed(name="  既定  ", model="  ", base_url=" "))
    assert ed.editor_changed(editor, typed(model="gpt-x")) and ed.editor_changed(editor, typed(name="別"))
    assert ed.editor_changed(editor, typed(wire=ProfileWireText(max_output_tokens="10")))
    assert not ed.editor_changed(editor, typed(wire=ProfileWireText(query="\n\n")))  # 空の行は比べない
    assert not ed.editor_changed(None, typed(name="何でも"))


def test_the_unsaved_stand_in_default_is_not_a_change_until_something_is_typed(path: Path):
    view = ed.profiles_view(path)
    assert not path.exists() and view.profiles_saved is False and [r.name for r in view.profiles] == ["既定（まだ保存していません）"]
    assert not ed.editor_changed(view.editor, typed())
    assert ed.editor_changed(view.editor, typed(model="m"))


def test_the_three_way_question_is_needed_when_name_format_or_destination_change(path: Path):
    lp.create_first(path)
    editor = ed.profiles_view(path).editor
    assert not ed.overwrite_needs_confirm(editor, typed(model="gpt-y"))  # モデルだけなら要らない
    assert ed.overwrite_needs_confirm(editor, typed(name="別の名前"))
    assert ed.overwrite_needs_confirm(editor, typed(name="既定".swapcase() + "X"))
    assert ed.overwrite_needs_confirm(editor, typed(api_format="responses"))
    assert ed.overwrite_needs_confirm(editor, typed(base_url="https://example.invalid/v1"))
    assert not ed.overwrite_needs_confirm(editor, typed(base_url="   "))  # 前後の空白は比べない
    assert not ed.overwrite_needs_confirm(ed.profiles_view(path.with_name("none.json")).editor, typed(name="新しい名前"))  # まだ保存していないなら要らない


def test_the_destination_that_matters_depends_on_the_format(path: Path):
    lp.create_first(path)
    lp.update_profile(path, "default", api_format="custom-http-json", custom=lp.CustomSetting(
        "https://example.invalid/a", "bearer", (), {"q": "{{prompt}}"}, "a.b"))
    editor = ed.profiles_view(path).editor
    same = ProfileWireText(**{**editor.wire.values(), "custom_headers": "x-a: 1"})  # 見出しを変えても、送り先でなければ要らない
    assert not ed.overwrite_needs_confirm(editor, typed(name=editor.name, api_format="custom-http-json", wire=same))
    moved = ProfileWireText(**{**editor.wire.values(), "custom_url": "https://example.invalid/b"})
    assert ed.overwrite_needs_confirm(editor, typed(name=editor.name, api_format="custom-http-json", wire=moved))
    lp.update_profile(path, "default", api_format="claude-code-cli", cli_path="/opt/a/claude")
    editor = ed.profiles_view(path).editor
    assert not ed.overwrite_needs_confirm(editor, typed(name=editor.name, api_format="claude-code-cli", base_url="https://x.invalid",
                                                       wire=ProfileWireText(cli_path="/opt/a/claude")))  # CLI は接続先を見ない
    assert ed.overwrite_needs_confirm(editor, typed(name=editor.name, api_format="claude-code-cli", wire=ProfileWireText(cli_path="/opt/b/claude")))


def test_the_overwrite_question_text_names_the_saved_name():
    assert ed.profile_overwrite_confirm("業務用") == "「業務用」を書き換えますか？"
    assert (ed.PROFILE_SAVE_AS_NEW, ed.PROFILE_OVERWRITE) == ("新しいプロファイルとして保存", "書き換える")


# --- 削除 ---


def test_delete_is_refused_for_the_active_profile_and_the_last_one_with_driftpilots_sentences(path: Path):
    lp.create_first(path)
    assert ed.delete_refusal(ed.profiles_view(path), "default") == "最後のプロファイルは削除できません"
    other = ed.add_new_profile(path).select_id
    view = ed.profiles_view(path)
    assert ed.delete_refusal(view, "default") == (
        "既定のプロファイルは削除できません。先に別のプロファイルを選んで［既定にする］を押してください")
    assert ed.delete_refusal(view, other) is None
    assert ed.delete_refusal(ed.profiles_view(path.with_name("none.json")), "default") == "最後のプロファイルは削除できません"


def test_the_delete_question_says_the_key_in_the_vault_is_deleted_too():
    text = ed.profile_delete_confirm("業務用", "Mac キーチェーン")
    assert text == "プロファイル「業務用」を削除しますか？\nMac キーチェーンに保存した、このプロファイルの API キーも削除します"


def test_delete_removes_the_profile_and_its_key(path: Path):
    lp.create_first(path)
    other = ed.add_new_profile(path).select_id
    service = f"CommandPilot/LLM/{other}/APIKey"
    vault = Vault({(service, "api_key"): "TEST-KEY-0123456789", ("CommandPilot/LLM/default/APIKey", "api_key"): "TEST-KEY-9999999999"})
    action = ed.delete_selected(path, other, key_loader=lambda: vault)
    assert action.ok and action.message == "プロファイル「新しいプロファイル」を削除しました" and action.select_id == "default"
    assert (service, "api_key") not in vault.store and ("CommandPilot/LLM/default/APIKey", "api_key") in vault.store
    assert lp.load_profiles(path).get(other) is None


def test_delete_refuses_the_active_and_the_last_without_touching_the_vault(path: Path):
    lp.create_first(path)
    vault = Vault({("CommandPilot/LLM/default/APIKey", "api_key"): "TEST-KEY-0123456789"})
    assert not ed.delete_selected(path, "default", key_loader=lambda: vault).ok
    ed.add_new_profile(path)
    assert not ed.delete_selected(path, "default", key_loader=lambda: vault).ok  # 使用中
    assert ("CommandPilot/LLM/default/APIKey", "api_key") in vault.store


def test_delete_says_so_when_the_key_could_not_be_deleted_but_the_profile_is_gone(path: Path):
    lp.create_first(path)
    other = ed.add_new_profile(path).select_id

    def broken():
        raise RuntimeError("no vault")

    action = ed.delete_selected(path, other, key_loader=broken)
    assert not action.ok and "削除しましたが" in action.message and lp.load_profiles(path).get(other) is None


# --- 使う ---


def test_use_changes_active_and_an_active_one_says_it_is_in_use_without_writing(path: Path):
    lp.create_first(path)
    other = ed.add_new_profile(path).select_id
    before = path.read_bytes()
    assert ed.use_selected(path, "default").message == "既定です" and path.read_bytes() == before
    done = ed.use_selected(path, other)
    assert done.ok and done.message == "「新しいプロファイル」を既定にしました" and lp.load_profiles(path).active == other
    assert not ed.use_selected(path, "f" * 32).ok


def test_use_on_the_unsaved_stand_in_does_not_create_the_file(path: Path):
    assert ed.use_selected(path, "default").message == "既定です" and not path.exists()


# --- 保存 ---


def test_save_writes_the_typed_values_and_an_empty_model_is_unset(path: Path):
    lp.create_first(path)
    action = ed.save_selected(path, "default", typed(model="  gpt-test  ", base_url=" https://example.invalid/v1 "), checks())
    assert action.ok and action.message == "プロファイル「既定」を保存しました"
    profile = lp.load_profiles(path).get("default")
    assert profile.model == "gpt-test" and profile.base_url == "https://example.invalid/v1"
    ed.save_selected(path, "default", typed(model=" ", base_url=""), checks())
    profile = lp.load_profiles(path).get("default")
    assert profile.model is None and profile.base_url is None


def test_the_first_save_without_a_file_makes_default_and_saves_into_it(path: Path):
    action = ed.save_selected(path, "default", typed(model="gpt-first"), checks())
    assert action.ok and lp.load_profiles(path).get("default").model == "gpt-first" and lp.load_profiles(path).get("default").name == "既定"
    assert not ed.save_selected(path.with_name("x.json"), "f" * 32, typed(), checks()).ok  # ファイルが無いときは、見せかけの default しか書けない


def test_save_refuses_an_empty_or_repeated_name_without_writing(path: Path):
    lp.create_first(path)
    other = ed.add_new_profile(path).select_id
    before = path.read_bytes()
    assert ed.save_selected(path, other, typed(name="  "), checks()).message == "名前を入れてください。保存していません"
    taken = ed.save_selected(path, other, typed(name="既定".upper()), checks())
    assert taken.message == "「既定」という名前のプロファイルは既にあります（大文字・小文字は区別しません）。保存していません"
    assert path.read_bytes() == before


def test_save_refuses_wrong_inputs_and_the_messages_never_contain_the_values(path: Path):
    lp.create_first(path)
    cases = [
        typed(base_url=f"https://example.invalid/v1?k={MARKER}"),
        typed(base_url=f"https://{MARKER}:{MARKER}@example.invalid/v1"),
        typed(wire=ProfileWireText(max_output_tokens=f"{MARKER}")),
        typed(wire=ProfileWireText(max_output_tokens="0")),
        typed(wire=ProfileWireText(thinking_name="thinking", thinking_on=f"{{{MARKER}", thinking_off="false")),
        typed(wire=ProfileWireText(query=f"{MARKER}")),
        typed(wire=ProfileWireText(query=f"a=1\na={MARKER}")),
        typed(wire=ProfileWireText(max_tokens_name="model")),  # 予約された名前
        typed(wire=ProfileWireText(thinking_name="api_key", thinking_on="true", thinking_off="false")),  # キーらしい名前
        typed(api_format="claude-code-cli", wire=ProfileWireText(timeout_seconds=f"-{MARKER}")),
        typed(api_format="claude-code-cli", wire=ProfileWireText(cli_effort=MARKER)),
        typed(api_format="custom-http-json", wire=ProfileWireText(custom_url=f"http://{MARKER}.invalid/x", custom_body='{"q": "{{prompt}}"}',
                                                                  answer_path="a.b")),
        typed(api_format="custom-http-json", wire=ProfileWireText(custom_url="https://example.invalid/x", custom_body=f"[{MARKER}",
                                                                  answer_path="a.b")),
        typed(api_format="custom-http-json", wire=ProfileWireText(custom_url="https://example.invalid/x", custom_body='{"q": "{{prompt}}"}',
                                                                  answer_path="a.b", custom_headers=f"x-lab {MARKER}")),
        typed(api_format="custom-http-json", wire=ProfileWireText(custom_url="https://example.invalid/x", custom_body='{"q": "{{prompt}}"}',
                                                                  answer_path="a.b", custom_headers=f"Authorization: {MARKER}")),
    ]
    before = path.read_bytes()
    for case in cases:
        action = ed.save_selected(path, "default", case, checks())
        assert not action.ok and action.message.endswith("保存していません"), case
        assert MARKER not in action.message, action.message
        assert ed.input_problem(path, "default", case, checks()) == action.message
    assert path.read_bytes() == before


def test_the_error_names_the_field_and_the_line_but_not_the_value():
    problem = ed.parse_input(typed(wire=ProfileWireText(query="a=1\nbad-line-without-equal")), checks())
    assert problem == "クエリパラメーターの 2 行目が キー=値 の形ではありません。保存していません"
    problem = ed.parse_input(
        typed(api_format="custom-http-json", wire=ProfileWireText(custom_url="https://example.invalid/x", custom_body='{"q": "{{prompt}}"}',
                                                                  answer_path="a.b", custom_headers="x-a: 1\nx-a: 2")), checks())
    assert problem == "固定ヘッダーの 2 行目の名前は、前の行と同じです（大文字・小文字は区別しません）。保存していません"


def test_save_keeps_the_custom_definition_when_the_format_is_changed_and_the_cli_fields_only_for_cli(path: Path):
    lp.create_first(path)
    custom = ProfileWireText(custom_url="https://example.invalid/a", custom_body='{"q": "{{prompt}}"}', answer_path="a.b", custom_headers="x-lab: 1")
    assert ed.save_selected(path, "default", typed(api_format="custom-http-json", model="m", wire=custom), checks()).ok
    stored = lp.load_profiles(path).get("default").custom
    assert stored.url == "https://example.invalid/a" and stored.headers == (("x-lab", "1"),) and stored.body == {"q": "{{prompt}}"}
    editor = ed.profiles_view(path).editor
    assert editor.wire.custom_headers == "x-lab: 1" and '"q"' in editor.wire.custom_body  # 欄の文字に戻る
    assert ed.save_selected(path, "default", typed(api_format="chat-completions", wire=ProfileWireText()), checks()).ok
    assert lp.load_profiles(path).get("default").custom == stored  # 形式を変えても定義は残る（使わない）
    cli = ProfileWireText(cli_path=" /opt/lab/claude ", timeout_seconds="45", cli_effort="high")
    assert ed.save_selected(path, "default", typed(api_format="claude-code-cli", wire=cli), checks()).ok
    saved = lp.load_profiles(path).get("default")
    assert (saved.cli_path, saved.timeout_seconds, saved.cli_effort) == ("/opt/lab/claude", 45, "high")
    assert ed.save_selected(path, "default", typed(api_format="chat-completions", wire=ProfileWireText(cli_effort="high")), checks()).ok
    assert lp.load_profiles(path).get("default").cli_effort is None  # CLI でない形式では Thinking（深さ）は書かない


def test_save_as_new_adds_a_new_profile_and_leaves_the_source_and_its_key_alone(path: Path):
    lp.create_first(path)
    vault = Vault({("CommandPilot/LLM/default/APIKey", "api_key"): "TEST-KEY-0123456789"})
    before = lp.load_profiles(path).get("default")
    action = ed.save_as_new(path, "default", typed(name="既定", model="m-new", base_url="https://example.invalid/v1"), checks())
    assert action.ok and action.select_id != "default"
    assert lp.load_profiles(path).get("default") == before  # 元は変えない
    new = lp.load_profiles(path).get(action.select_id)
    assert new.name == "既定 のコピー" and new.model == "m-new"  # 名前が元と同じなら「のコピー」
    assert ("CommandPilot/LLM/default/APIKey", "api_key") in vault.store and ("CommandPilot/LLM/%s/APIKey" % action.select_id, "api_key") not in vault.store
    again = ed.save_as_new(path, "default", typed(name="既定"), checks())
    assert lp.load_profiles(path).get(again.select_id).name == "既定 のコピー 2"
    named = ed.save_as_new(path, "default", typed(name="全く別の名前"), checks())
    assert lp.load_profiles(path).get(named.select_id).name == "全く別の名前"
    clash = ed.save_as_new(path, "default", typed(name="全く別の名前"), checks())
    assert not clash.ok and "既にあります" in clash.message  # ほかのプロファイルと重なるときは断る


# --- http:// の警告 ---


def test_an_http_destination_gets_a_warning_and_https_and_cli_do_not():
    assert ed.http_warning("chat-completions", "https://example.invalid/v1") is None
    assert ed.http_warning("chat-completions", "") is None
    warning = ed.http_warning("chat-completions", "http://localhost:11434/v1")
    assert warning == ed.HTTP_WARNING and "http://" in warning and "暗号化" in warning
    remote = ed.http_warning("anthropic-messages", "HTTP://llm-gw01.example.invalid:8000")
    assert remote.startswith(ed.HTTP_WARNING) and ed.HTTP_REMOTE_NOTE in remote  # localhost 以外は、今の版の制限も添える
    assert ed.http_warning("custom-http-json", "", "http://127.0.0.1:9000/ask") == ed.HTTP_WARNING
    assert ed.http_warning("custom-http-json", "http://x.invalid", "https://example.invalid/ask") is None  # custom は送り先を見る
    assert ed.http_warning("claude-code-cli", "http://x.invalid") is None


# --- 一覧の行・画面に渡す値 ---


def test_the_list_row_says_the_format_in_use_and_no_key_and_cli_has_no_no_key_mark(path: Path):
    lp.create_first(path)
    cli = ed.add_new_profile(path, "claude-code-cli").select_id
    vault = Vault()
    assert llm_keys.save_api_key("default", "TEST-KEY-0123456789", loader=lambda: vault, index=SecretIndex.beside(path)).ok  # 控えは保存の口が書く（REQ-69）
    view = ed.profiles_view(path, key_loader=lambda: vault)
    rows = {row.id: row for row in view.profiles}
    assert rows["default"].detail == "OpenAI 互換 · 既定" and rows["default"].has_key and rows["default"].in_use
    assert rows[cli].detail == "Claude Code CLI" and rows[cli].has_key  # CLI はキーを使わないので「キー未設定」を出さない
    assert llm_keys.delete_api_key("default", loader=lambda: vault, index=SecretIndex.beside(path)).ok
    view = ed.profiles_view(path, key_loader=lambda: Vault())
    assert {row.id: row.detail for row in view.profiles}["default"] == "OpenAI 互換 · 既定 · キー未設定"
    assert view.profiles[0].title == "▶ 既定" and view.profiles[1].title == "   Claude Code CLI"


def test_the_view_returns_the_key_state_text_and_never_the_key(path: Path):
    lp.create_first(path)
    secret = "sk-" + "z" * 24 + "WXYZ"
    vault = Vault()
    assert llm_keys.save_api_key("default", secret, loader=lambda: vault, index=SecretIndex.beside(path)).ok
    view = ed.profiles_view(path, key_loader=lambda: vault, platform="darwin")
    assert view.key.text == "保存済み …WXYZ" and secret not in repr(view) and "sk-" not in repr(view.key)
    assert view.key_note == f"保存先：Mac キーチェーン・名前 CommandPilot/LLM/default/APIKey。保存・削除のあと、入力欄は空になります"


def test_the_selected_profile_is_the_active_one_unless_another_is_asked_for(path: Path):
    lp.create_first(path)
    other = ed.add_new_profile(path).select_id
    assert ed.profiles_view(path).selected_id == "default"
    assert ed.profiles_view(path, selected=other).selected_id == other and ed.profiles_view(path, selected=other).editor.in_use is False
    assert ed.profiles_view(path, selected="f" * 32).selected_id == "default"  # 一覧に無ければ使用中のもの


def test_a_broken_file_gives_an_error_view_without_a_value(path: Path):
    path.parent.mkdir(parents=True)
    path.write_text("not json " + MARKER, encoding="utf-8")
    view = ed.profiles_view(path)
    assert view.error and MARKER not in view.error and view.profiles == () and view.editor is None
    assert ed.delete_refusal(view, "default").startswith("設定を読めません")


def test_the_base_url_hint_shows_the_default_only_for_the_formats_that_have_one():
    assert ed.base_url_hint("chat-completions") == "既定（https://api.openai.com/v1）"
    assert ed.base_url_hint("anthropic-messages") == "既定（https://api.anthropic.com）"
    assert ed.base_url_hint("custom-http-json") == "" and ed.base_url_hint("codex-cli") == ""


def test_the_wire_text_round_trips_through_the_file(path: Path):
    lp.create_first(path)
    wire = ProfileWireText(
        auth_header="api-key", max_output_tokens="256", max_tokens_name="max_tokens", thinking="on", thinking_name="enable_thinking",
        thinking_on="true", thinking_off="false", query="api-version=2024-10-21\nx=y",
    )
    assert ed.save_selected(path, "default", typed(model="m", wire=wire), checks()).ok
    back = ed.profiles_view(path).editor.wire
    assert back.normalized() == wire.normalized()
    assert (back.thinking_on, back.thinking_off, back.query) == ("true", "false", "api-version=2024-10-21\nx=y")


def test_an_unknown_format_is_refused_with_a_sentence():
    refused = ed.parse_input(typed(api_format="nope"), checks())
    assert isinstance(refused, str) and refused.endswith("保存していません")


def test_wire_text_from_a_screen_table_ignores_unknown_names_and_non_text():
    parsed = ed.wire_text_from({"query": "a=1", "unknown": "x", "thinking": 5, "max_output_tokens": "9"})
    assert parsed.query == "a=1" and parsed.max_output_tokens == "9" and parsed.thinking == "off"
    assert ed.wire_text_from("not a table") == ProfileWireText()


def test_key_replace_confirm_uses_the_profile_name_and_the_last_four_characters(path: Path):
    lp.create_first(path)
    vault = Vault()
    index = SecretIndex.beside(path)
    assert llm_keys.save_api_key("default", "sk-" + "q" * 20 + "WXYZ", loader=lambda: vault, index=index).ok
    assert ed.key_replace_confirm(path, "default", key_loader=lambda: vault) == "「既定」のキー（末尾 WXYZ）を置き換えますか？"
    assert llm_keys.delete_api_key("default", loader=lambda: vault, index=index).ok
    assert ed.key_replace_confirm(path, "default", key_loader=lambda: vault) is None  # 控えが「未設定」：確かめない


def test_profile_exists_knows_the_unsaved_default(path: Path):
    assert ed.profile_exists(path, "default") and not ed.profile_exists(path, "f" * 32)
    lp.create_first(path)
    assert ed.profile_exists(path, "default") and not ed.profile_exists(path, "f" * 32)
    assert llm_keys.service_name("default") == "CommandPilot/LLM/default/APIKey"
