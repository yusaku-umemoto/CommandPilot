"""プロファイルの送り方の値・ひな形・wx の画面との互換のテスト(REQ-100 §8 の8・9・11、§3・§4・§5・§7)。

llm-profiles.json の新しい欄の読み書き、client の選び分け、Azure の <リソース名> の扱い、screen_model の変換を見る。
wx は読まない。保管庫は conftest.py のメモリの保管庫。通信しない(client は作るだけか、偽物に差し替える)。値はすべて架空。
"""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from driftpilot.cli import main
from driftpilot.core import CompareRequest, SideInput, run_compare
from driftpilot.key_store import USERNAME
from driftpilot.llm_analyzer import (
    AnthropicMessagesClient,
    ConnectionCheckResult,
    OpenAIApiKeyClient,
    ThinkingParam,
    WireOptions,
    anthropic_client,
    openai_client,
)
from driftpilot.llm_profiles import (
    LlmProfile,
    add_profile,
    duplicate_profile,
    load_profiles,
    update_profile,
)
from driftpilot.llm_analyzer.look_rules import LookRulesClient
from driftpilot.llm_settings import (
    ENV_KEY_PREFIX,
    LlmSettings,
    SettingsError,
    build_request,
    load_settings,
    prepare_connection_check,
    user_config_path,
)
from driftpilot.messages import PLACEHOLDER_BASE_URL, llm_check_result, llm_reason, profile_added
from driftpilot.screen_model import settings_model
from driftpilot.screen_model.settings_model import (
    PROFILE_TEMPLATES,
    ProfileEditor,
    ProfileWireText,
    add_new_profile,
    editor_changed,
    kept_input,
    parse_wire_text,
    save_selected,
    settings_view,
    wire_text,
)

MARKER = "VALUE-MARKER-7f3a"  # 文に出てはいけない架空の値
KEY = "TEST-KEY-1"
OTHER_ID = "0123456789abcdef0123456789abcdef"
DEFAULT = {"id": "default", "name": "既定", "api_format": "chat-completions", "model": "gpt-test-model", "base_url": None}
FULL = {
    "id": OTHER_ID,
    "name": "Azure-Lab",
    "api_format": "chat-completions",
    "model": "lab-deployment",
    "base_url": "https://example.invalid/openai/deployments/d",
    "auth_header": "api-key",
    "max_output_tokens": 1000,
    "wire_names": {"max_output_tokens": "max_tokens"},
    "thinking": "on",
    "thinking_param": {"name": "thinking", "on": {"type": "enabled"}, "off": {"type": "disabled"}},
    "query": {"api-version": "2024-10-21"},
}
FULL_WIRE = WireOptions(
    max_output_tokens=1000,
    max_tokens_name="max_tokens",
    thinking="on",
    thinking_param=ThinkingParam("thinking", {"type": "enabled"}, {"type": "disabled"}),
    query=(("api-version", "2024-10-21"),),
)


@pytest.fixture
def where(tmp_path):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    return {"home": home, "cwd": work, "platform": "darwin", "env": {}}


def profiles_file(where) -> Path:
    return where["home"] / "Library" / "Application Support" / "DriftPilot" / "llm-profiles.json"


def write_profiles(path: Path, *profiles: dict, active: str = "default") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"schema_version": 1, "active": active, "profiles": list(profiles)}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def items(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["profiles"]


def put_in_vault(memory_keyring, profile_id: str, value: str = KEY) -> None:
    if memory_keyring is None:
        pytest.skip("keyring が入っていない")
    memory_keyring.store[(f"DriftPilot/LLM/{profile_id}/APIKey", USERNAME)] = value


class Recording:
    """client の代わり。作られたときの引数だけを記録する(通信しない)。"""

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    @property
    def model_name(self):
        return self.kwargs["model"]

    def ask(self, prompt):
        raise AssertionError("送らない")


@pytest.fixture
def recording(monkeypatch):
    fakes = {name: type(name, (Recording,), {}) for name in ("chat", "responses", "anthropic")}
    monkeypatch.setattr(openai_client, "OpenAICompatibleClient", fakes["chat"])
    monkeypatch.setattr(openai_client, "OpenAIResponsesClient", fakes["responses"])
    monkeypatch.setattr(anthropic_client, "AnthropicMessagesClient", fakes["anthropic"])
    return fakes


def settings(api_format="chat-completions", auth_header="bearer", wire=WireOptions(), base_url=None) -> LlmSettings:
    return LlmSettings(
        model="test-model",
        base_url=base_url,
        api_key=KEY,
        api_key_source="keyring",
        api_format=api_format,
        auth_header=auth_header,
        wire=wire,
    )


# --- 8. llm-profiles.json ---


def test_existing_file_without_the_fields_reads_defaults_and_sends_as_before(where, recording, memory_keyring):
    write_profiles(profiles_file(where), DEFAULT)
    put_in_vault(memory_keyring, "default")
    profile = load_profiles(profiles_file(where)).get("default")
    assert profile.auth_header == "bearer" and profile.wire == WireOptions()
    loaded = load_settings(**where)
    assert (loaded.auth_header, loaded.wire) == ("bearer", WireOptions())
    request = build_request(loaded)
    assert type(request.client) is LookRulesClient and type(request.client.inner) is recording["chat"]
    assert request.client.kwargs == {"model": "gpt-test-model", "api_key": KEY, "base_url": None}  # 今と同じ呼び方


def test_default_fields_are_not_written(where):
    path = write_profiles(profiles_file(where), DEFAULT)
    update_profile(path, "default", name="改名")
    assert list(items(path)[0]) == ["id", "name", "api_format", "model", "base_url"]
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 1


def test_new_fields_round_trip(where):
    path = write_profiles(profiles_file(where), DEFAULT)
    added = add_profile(
        path,
        name="Azure-Lab",
        api_format="chat-completions",
        model="lab-deployment",
        base_url="https://example.invalid/openai/deployments/d",
        auth_header="api-key",
        wire=FULL_WIRE,
    )
    item = items(path)[1]
    assert item == {**FULL, "id": added.id}
    assert list(item) == list(FULL)  # 欄の順
    again = load_profiles(path).get(added.id)
    assert again == added and again.wire == FULL_WIRE and again.auth_header == "api-key"


def test_unrelated_fields_are_kept_but_not_sent_and_survive_a_format_change(where):
    path = write_profiles(profiles_file(where), DEFAULT, {**FULL, "api_format": "anthropic-messages", "base_url": None})
    profile = load_profiles(path).get(OTHER_ID)
    request = build_request(settings("anthropic-messages", profile.auth_header, profile.wire))
    client = request.client.inner
    assert type(client) is AnthropicMessagesClient  # api-key でも Claude は x-api-key の部品
    assert "?" not in client._url  # 問い合わせの値は使わない
    assert client._extra == {"thinking": {"type": "enabled"}}  # 置き換えは使わない。thinking は使う
    assert client._max_tokens == 1000
    update_profile(path, OTHER_ID, api_format="chat-completions")
    update_profile(path, OTHER_ID, api_format="anthropic-messages")
    assert load_profiles(path).get(OTHER_ID).wire == FULL_WIRE
    assert {k: v for k, v in items(path)[1].items() if k not in ("base_url", "api_format")} == {
        k: v for k, v in FULL.items() if k not in ("base_url", "api_format")
    }


def test_duplicate_copies_the_new_fields(where, memory_keyring):
    path = write_profiles(profiles_file(where), DEFAULT, FULL)
    put_in_vault(memory_keyring, OTHER_ID)
    copy = duplicate_profile(path, OTHER_ID, name="Azure-Lab のコピー")
    assert (copy.auth_header, copy.wire) == ("api-key", FULL_WIRE)
    assert memory_keyring.store.get((f"DriftPilot/LLM/{copy.id}/APIKey", USERNAME)) is None  # キーは写さない


@pytest.mark.parametrize(
    "change, field",
    [
        ({"auth_header": "basic"}, "auth_header"),
        ({"auth_header": MARKER}, "auth_header"),
        ({"max_output_tokens": 0}, "max_output_tokens"),
        ({"max_output_tokens": True}, "max_output_tokens"),
        ({"max_output_tokens": "1000"}, "max_output_tokens"),
        ({"wire_names": {"temperature": MARKER}}, "wire_names"),
        ({"wire_names": {"max_output_tokens": ""}}, "wire_names"),
        ({"wire_names": [MARKER]}, "wire_names"),
        ({"thinking": "yes"}, "thinking"),
        ({"thinking_param": {"name": MARKER, "on": 1}}, "thinking_param"),
        ({"thinking_param": {"name": "", "on": 1, "off": 0}}, "thinking_param"),
        ({"thinking_param": MARKER}, "thinking_param"),
        ({"query": {"api-version": 1}}, "query"),
        ({"query": {"": MARKER}}, "query"),
        ({"query": [MARKER]}, "query"),
        ({"base_url": f"https://example.invalid/v1?api-version={MARKER}"}, "base_url"),
        ({"base_url": f"https://example.invalid/v1#{MARKER}"}, "base_url"),
        ({"wire_names": {"max_output_tokens": "model"}}, "wire_names"),
        ({"thinking_param": {"name": "messages", "on": 1, "off": 0}}, "thinking_param"),
        ({"wire_names": {"max_output_tokens": "thinking"}}, "wire_names"),  # thinking の送る名前とも重ねない
        ({"wire_names": {"max_output_tokens": "access_token"}}, "wire_names"),
        ({"thinking_param": {"name": "apiKey", "on": MARKER, "off": 0}}, "thinking_param"),
        ({"query": {"subscription-key": MARKER}}, "query"),
        # REQ-108 §4: 送る上限の名前は thinking の送る名前に使えない(置き換え先は別の名前にして、thinking の欄で断られることを見る)
        *[
            (
                {
                    "wire_names": {"max_output_tokens": "max_new_tokens"},
                    "thinking_param": {"name": name, "on": MARKER, "off": 0},
                },
                "thinking_param",
            )
            for name in ("max_tokens", "max_completion_tokens", "max_output_tokens")
        ],
    ],
)
def test_wrong_shapes_and_rules_are_settings_errors_without_values(where, change, field):
    path = write_profiles(profiles_file(where), DEFAULT, {**FULL, **change})
    with pytest.raises(SettingsError) as info:
        load_profiles(path)
    text = str(info.value)
    assert f"profiles[1].{field}" in text
    assert MARKER not in text


def test_rules_apply_whatever_the_format(where):
    path = write_profiles(
        profiles_file(where), DEFAULT, {**FULL, "api_format": "anthropic-messages", "query": {"x-api-key": MARKER}}
    )
    with pytest.raises(SettingsError, match=r"profiles\[1\]\.query"):
        load_profiles(path)


@pytest.mark.parametrize(
    "changes",
    [
        {"base_url": f"https://example.invalid/v1?api-version={MARKER}"},
        {"wire": WireOptions(max_tokens_name="model")},
        {"wire": WireOptions(query=(("api_key", MARKER),))},
        {"wire": WireOptions(thinking_param=ThinkingParam("Authorization", MARKER, 0))},
        {"wire": WireOptions(max_output_tokens=0)},
        {"auth_header": "basic"},
        *[
            {"wire": WireOptions(max_output_tokens=1000, thinking="on", thinking_param=ThinkingParam(name, MARKER, 0))}
            for name in ("max_tokens", "max_completion_tokens", "max_output_tokens")
        ],
    ],
)
def test_writing_checks_the_same_rules(where, changes):
    path = write_profiles(profiles_file(where), DEFAULT)
    before = path.read_bytes()
    with pytest.raises(SettingsError) as info:
        update_profile(path, "default", **changes)
    assert MARKER not in str(info.value)
    assert path.read_bytes() == before


@pytest.mark.parametrize("template", ["qwen", "deepseek"])
def test_limit_names_as_wire_names_targets_are_still_saved(where, template):
    """置き換え先に max_tokens を使うひな形の値(REQ-108 §4)は、書くときも読み直すときも通る。"""
    path = write_profiles(profiles_file(where), DEFAULT)
    wire = replace(EXPECTED_TEMPLATES[template][4], max_output_tokens=1000, thinking="on")
    update_profile(path, "default", wire=wire)
    assert items(path)[0]["wire_names"] == {"max_output_tokens": "max_tokens"}
    assert load_profiles(path).get("default").wire == wire


def test_config_toml_base_url_is_not_checked_for_question_marks(where, memory_keyring):
    """? # の決まりは llm-profiles.json の base_url だけ(config.toml の llm.base_url には効かせない)。"""
    config = where["home"] / "Library" / "Application Support" / "DriftPilot" / "config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('[llm]\nmodel = "m"\nbase_url = "https://example.invalid/v1?x=1"\n', encoding="utf-8")
    assert load_settings(**where).base_url == "https://example.invalid/v1?x=1"


# --- client の選び分け(§3) ---


def test_client_by_format_and_auth_header(recording):
    assert type(build_request(settings()).client.inner) is recording["chat"]
    assert type(build_request(settings("responses")).client.inner) is recording["responses"]
    assert type(build_request(settings("anthropic-messages", "api-key")).client.inner) is recording["anthropic"]
    for api_format in ("chat-completions", "responses"):
        client = build_request(settings(api_format, "api-key", base_url="https://example.invalid/openai/v1")).client.inner
        assert type(client) is OpenAIApiKeyClient
        assert client._api_format == api_format


def test_wire_is_passed_only_when_it_is_not_the_default(recording):
    plain = build_request(settings("responses")).client
    assert plain.kwargs == {"model": "test-model", "api_key": KEY, "base_url": None}
    wired = build_request(settings(wire=FULL_WIRE)).client
    assert wired.kwargs["wire"] == FULL_WIRE
    check = prepare_connection_check(settings(wire=FULL_WIRE))
    assert check.client.kwargs["wire"] == FULL_WIRE and check.client.kwargs["max_retries"] == 0


def test_api_key_client_from_settings_builds_the_url_with_the_query():
    client = build_request(
        settings("chat-completions", "api-key", FULL_WIRE, base_url="https://example.invalid/openai/deployments/d")
    ).client
    assert client._url == "https://example.invalid/openai/deployments/d/chat/completions?api-version=2024-10-21"
    assert client._extra == {"max_tokens": 1000, "thinking": {"type": "enabled"}}
    connection = prepare_connection_check(
        settings("chat-completions", "api-key", base_url="https://example.invalid/openai/v1")
    )
    assert connection.client._max_retries == 0


# --- 9. ひな形 ---


EXPECTED_TEMPLATES = {
    "openai": ("OpenAI", "chat-completions", "https://api.openai.com/v1", "bearer", WireOptions()),
    "openai-responses": ("OpenAI Responses", "responses", "https://api.openai.com/v1", "bearer", WireOptions()),
    "azure-openai": (
        "Azure OpenAI",
        "chat-completions",
        "https://<リソース名>.openai.azure.com/openai/v1",
        "api-key",
        WireOptions(),
    ),
    "anthropic": ("Claude（Anthropic）", "anthropic-messages", "https://api.anthropic.com", "bearer", WireOptions()),
    "qwen": (
        "Qwen",
        "chat-completions",
        "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        "bearer",
        WireOptions(max_tokens_name="max_tokens", thinking_param=ThinkingParam("enable_thinking", True, False)),
    ),
    "deepseek": (
        "DeepSeek",
        "chat-completions",
        "https://api.deepseek.com",
        "bearer",
        WireOptions(
            max_tokens_name="max_tokens",
            thinking_param=ThinkingParam("thinking", {"type": "enabled"}, {"type": "disabled"}),
        ),
    ),
    "local": ("ローカル AI", "chat-completions", "http://localhost:11434/v1", "bearer", WireOptions()),
    "codex-cli": ("Codex CLI", "codex-cli", None, "bearer", WireOptions()),
    "claude-code-cli": ("Claude Code CLI", "claude-code-cli", None, "bearer", WireOptions()),
    "custom": ("新しいプロファイル", "chat-completions", None, "bearer", WireOptions()),
}


def test_the_template_table_has_the_ten_in_order():
    assert list(PROFILE_TEMPLATES) == list(EXPECTED_TEMPLATES)
    assert settings_model.DEFAULT_TEMPLATE == "custom"
    assert [label for _, label in settings_model.TEMPLATE_CHOICES] == [
        "OpenAI",
        "OpenAI Responses",
        "Azure OpenAI",
        "Claude（Anthropic）",
        "Qwen",
        "DeepSeek",
        "ローカル AI",
        "Codex CLI",
        "Claude Code CLI",
        "独自 API",
    ]


@pytest.mark.parametrize("template", list(EXPECTED_TEMPLATES))
def test_adding_with_a_template_saves_the_expanded_values(where, template):
    write_profiles(profiles_file(where), DEFAULT)
    action = add_new_profile(template=template, **where)
    name, api_format, base_url, auth_header, wire = EXPECTED_TEMPLATES[template]
    assert action.ok and action.message == profile_added(name)
    profile = load_profiles(profiles_file(where)).get(action.select_id)
    assert (profile.name, profile.api_format, profile.model, profile.base_url) == (name, api_format, None, base_url)
    assert (profile.auth_header, profile.wire) == (auth_header, wire)


def test_template_names_get_numbers_when_they_overlap(where):
    write_profiles(profiles_file(where), DEFAULT)
    names = [add_new_profile(template="qwen", **where).message for _ in range(2)]
    add_new_profile(**where)
    profiles = load_profiles(profiles_file(where))
    assert profiles.names() == ["既定", "Qwen", "Qwen 2", "新しいプロファイル"]
    assert names == [profile_added("Qwen"), profile_added("Qwen 2")]


def test_unknown_template_is_refused(where):
    write_profiles(profiles_file(where), DEFAULT)
    before = profiles_file(where).read_bytes()
    with pytest.raises(SettingsError):
        add_new_profile(template="no-such", **where)
    assert profiles_file(where).read_bytes() == before


def test_template_values_can_be_changed_afterwards(where):
    write_profiles(profiles_file(where), DEFAULT)
    action = add_new_profile(template="azure-openai", **where)
    text = replace(wire_text(load_profiles(profiles_file(where)).get(action.select_id)), auth_header="bearer")
    saved = save_selected(action.select_id, "Azure OpenAI", "chat-completions", "dep", "https://lab.example.invalid/openai/v1", wire=text, **where)
    assert saved.ok
    profile = load_profiles(profiles_file(where)).get(action.select_id)
    assert (profile.auth_header, profile.base_url) == ("bearer", "https://lab.example.invalid/openai/v1")


# --- Azure の <リソース名> のままでは送らない ---


def placeholder_settings(**kw) -> LlmSettings:
    return settings("chat-completions", "api-key", base_url="https://<リソース名>.openai.azure.com/openai/v1", **kw)


def test_placeholder_base_url_is_not_sent_and_the_compare_completes():
    request = build_request(placeholder_settings(), client_factory=lambda **kw: pytest.fail("client を作らない"))
    assert request.client is None and request.unavailable == "placeholder_base_url"
    before = "hostname lab-sw1\ninterface Gi1\n switchport access vlan 10\n"
    outcome = run_compare(CompareRequest(SideInput(before, "b"), SideInput(before.replace("10", "20"), "a")), llm=request)
    assert outcome.status == "difference"
    assert outcome.llm.status == "skipped" and outcome.llm.reason == "placeholder_base_url"
    assert outcome.llm.transmitted is False
    assert llm_reason(outcome.llm) == PLACEHOLDER_BASE_URL == "接続先の <リソース名> を書き換えてください。送っていません"


def test_placeholder_connection_check_is_not_sent():
    result = prepare_connection_check(placeholder_settings(), client_factory=lambda **kw: pytest.fail("client を作らない"))
    assert result == ConnectionCheckResult("placeholder_base_url")
    assert not result.sent
    assert llm_check_result(result, config_path=Path("config.toml")) == PLACEHOLDER_BASE_URL


def test_placeholder_is_checked_after_the_model_and_the_key():
    assert build_request(replace(placeholder_settings(), model=None)).unavailable == "not_configured"
    assert build_request(replace(placeholder_settings(), api_key=None)).unavailable == "no_api_key"


def test_placeholder_in_config_toml_base_url_is_also_not_sent():
    request = build_request(replace(settings(), base_url="https://<リソース名>.example.invalid/v1"))
    assert request.unavailable == "placeholder_base_url"


@pytest.fixture
def cli_env(tmp_path, monkeypatch, memory_keyring):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("APPDATA", str(home / "AppData"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv(f"{ENV_KEY_PREFIX}LAB", KEY)  # プロファイルの環境変数(ADR-0077)
    monkeypatch.chdir(work)
    azure = {
        "id": "default",
        "name": "Azure",
        "api_format": "chat-completions",
        "model": "dep",
        "base_url": "https://<リソース名>.openai.azure.com/openai/v1",
        "auth_header": "api-key",
        "env_suffix": "LAB",
    }
    write_profiles(user_config_path().parent / "llm-profiles.json", azure)
    before = "hostname lab-sw1\ninterface Gi1\n switchport access vlan 10\n"
    (work / "a.txt").write_text(before, encoding="utf-8")
    (work / "b.txt").write_text(before.replace("vlan 10", "vlan 20"), encoding="utf-8")
    return work


def test_cli_compare_and_llm_check_do_not_send_with_the_placeholder(cli_env, capsys, monkeypatch):
    monkeypatch.setattr(OpenAIApiKeyClient, "ask", lambda self, prompt: pytest.fail("送らない"))
    plain = main(["compare", "a.txt", "b.txt", "--format", "json"])
    capsys.readouterr()
    code = main(["compare", "a.txt", "b.txt", "--format", "json", "--llm"])
    out = capsys.readouterr().out
    result = json.loads(out)
    assert code == plain  # 終了コードは変えない
    assert result["status"] == "difference"
    assert result["llm"]["status"] == "skipped" and result["llm"]["reason"] == "placeholder_base_url"
    assert KEY not in out
    code = main(["llm-check", "--yes"])
    captured = capsys.readouterr()
    assert code == 2
    assert PLACEHOLDER_BASE_URL in captured.err


# --- 11. wx の画面を壊さない ---


def test_wx_style_save_keeps_the_new_fields(where):
    path = write_profiles(profiles_file(where), DEFAULT, FULL)
    action = save_selected(OTHER_ID, "Azure-Lab2", "chat-completions", "dep-2", "https://example.invalid/openai/v1", **where)
    assert action.ok
    item = items(path)[1]
    assert (item["name"], item["model"], item["base_url"]) == ("Azure-Lab2", "dep-2", "https://example.invalid/openai/v1")
    for field in ("auth_header", "max_output_tokens", "wire_names", "thinking", "thinking_param", "query"):
        assert item[field] == FULL[field], field
    profile = load_profiles(path).get(OTHER_ID)
    assert (profile.auth_header, profile.wire) == ("api-key", FULL_WIRE)


def test_wx_style_save_with_a_question_mark_is_refused(where):
    path = write_profiles(profiles_file(where), DEFAULT)
    before = path.read_bytes()
    action = save_selected("default", "既定", "chat-completions", "m", f"https://example.invalid/v1?k={MARKER}", **where)
    assert not action.ok and MARKER not in action.message
    assert path.read_bytes() == before


def test_wx_style_editor_changed_and_kept_input_ignore_the_wire_fields(where):
    write_profiles(profiles_file(where), DEFAULT, FULL)
    editor = settings_view(selected=OTHER_ID, **where).editor
    assert editor.wire == wire_text(load_profiles(profiles_file(where)).get(OTHER_ID))
    typed = (editor.name, editor.api_format, editor.model, editor.base_url)
    assert not editor_changed(editor, *typed)
    assert kept_input(editor, editor, typed) is None
    changed = (editor.name + "x", editor.api_format, editor.model, editor.base_url)
    assert editor_changed(editor, *changed)
    assert kept_input(editor, editor, changed) == changed
    # 5つ目(送り方の欄)を渡したときだけ比べる
    other_wire = replace(editor.wire, max_output_tokens="2000")
    assert editor_changed(editor, *typed, other_wire)
    assert not editor_changed(editor, *typed, replace(editor.wire, query=f"\n  {editor.wire.query}  \n\n"))
    assert kept_input(editor, editor, (*typed, other_wire)) == (*typed, other_wire)


# --- 文字からプロファイルの値への変換(screen_model) ---


def test_wire_text_round_trip():
    profile = LlmProfile(OTHER_ID, "x", "chat-completions", auth_header="api-key", wire=FULL_WIRE)
    text = wire_text(profile)
    assert text == ProfileWireText(
        auth_header="api-key",
        max_output_tokens="1000",
        max_tokens_name="max_tokens",
        thinking="on",
        thinking_name="thinking",
        thinking_on='{"type": "enabled"}',
        thinking_off='{"type": "disabled"}',
        query="api-version=2024-10-21",
    )
    assert parse_wire_text(text) == ("api-key", FULL_WIRE)
    assert wire_text(LlmProfile("default", "d", "chat-completions")) == ProfileWireText()
    assert parse_wire_text(ProfileWireText()) == ("bearer", WireOptions())


def test_parse_wire_text_reads_lines_and_ignores_values_without_a_name():
    text = ProfileWireText(
        max_output_tokens=" 800 ",
        thinking="on",
        thinking_on="not json",  # 送る名前が空なので読まない
        query="\n a = 1 \n\nb=x=y\n",
    )
    assert parse_wire_text(text) == ("bearer", WireOptions(max_output_tokens=800, thinking="on", query=(("a", "1"), ("b", "x=y"))))


@pytest.mark.parametrize(
    "changes, expected",
    [
        ({"max_output_tokens": "abc"}, "送る上限は 1 以上の整数にしてください（空なら送りません）。保存していません"),
        ({"max_output_tokens": "0"}, "送る上限は 1 以上の整数にしてください（空なら送りません）。保存していません"),
        ({"max_output_tokens": "-5"}, "送る上限は 1 以上の整数にしてください（空なら送りません）。保存していません"),
        ({"thinking_name": "enable_thinking", "thinking_on": MARKER, "thinking_off": "false"}, "thinking の「ON の値（JSON）」を JSON として読めません。保存していません"),
        ({"thinking_name": "enable_thinking", "thinking_on": "true", "thinking_off": ""}, "thinking の「OFF の値（JSON）」を JSON として読めません。保存していません"),
        ({"max_tokens_name": "messages"}, "上限の送信名に、予約された名前（model・messages など）は使えません。保存していません"),
        ({"thinking_name": "stream", "thinking_on": "1", "thinking_off": "0"}, "thinking の送る名前に、予約された名前（model・messages など）は使えません。保存していません"),
        ({"max_tokens_name": "access_token"}, "上限の送信名に、キーらしい名前は書けません。キーは保管庫に保存してください。保存していません"),
        ({"query": f"subscription-key={MARKER}"}, "問い合わせの値のキーに、キーらしい名前は書けません。キーは保管庫に保存してください。保存していません"),
        ({"query": f"api-version=1\n{MARKER}"}, "問い合わせの値の 2 行目が キー=値 の形ではありません。保存していません"),
        ({"query": f"={MARKER}"}, "問い合わせの値の 1 行目のキーが空です。保存していません"),
        ({"query": "a=1\n\na=2"}, "問い合わせの値の 3 行目のキーは、前の行と同じです。保存していません"),
    ],
)
def test_parse_wire_text_refusals_name_the_field_only(changes, expected):
    result = parse_wire_text(replace(ProfileWireText(), **changes))
    assert result == expected
    assert MARKER not in result


def test_format_fields_table():
    # 接続先も表で出し入れする(custom-http-json は定義の URL に送るので出さない。REQ-101 §4.1)
    # 「API キー」の枠(api_key)も表で出し入れする(CLI の形式では出さない。REQ-102 §4.1)
    assert settings_model.FORMAT_FIELDS == {
        "chat-completions": ("base_url", "auth_header", "max_output_tokens", "max_tokens_name", "thinking", "query", "api_key"),
        "responses": ("base_url", "auth_header", "max_output_tokens", "max_tokens_name", "thinking", "query", "api_key"),
        "anthropic-messages": ("base_url", "max_output_tokens", "thinking", "api_key"),
        "custom-http-json": (
            "custom_url",
            "custom_auth",
            "custom_headers",
            "custom_body",
            "answer_path",
            "custom_file",
            "max_output_tokens",
            "api_key",
        ),
        # Thinking の深さ(cli_effort)は REQ-217 で足した(ADR-0157 決定12)
        "codex-cli": ("cli_path", "timeout_seconds", "cli_effort", "codex_note", "cli_login_note"),
        "claude-code-cli": ("cli_path", "timeout_seconds", "cli_effort", "cli_login_note"),
    }


def test_profile_editor_default_wire_is_empty():
    editor = ProfileEditor("default", "既定", "chat-completions", "", "", "", saved=False, in_use=True)
    assert editor.wire == ProfileWireText()
