"""llm-profiles.json を読む型（settings/llm_profiles.py）。

形は DriftPilot と同じ（ADR-0018 決定2）。例は DriftPilot のテストの例と同じ形で、値は架空。
誤りの文は場所と欄の名前だけで、ファイルの中の値を含まないことも確かめる。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.llm.clients import cli_client, custom_http, wire
from commandpilot.settings import llm_profiles as lp
from commandpilot.settings.llm_profiles import (
    LlmProfilesError,
    ThinkingParamSetting,
    WireSetting,
    is_env_suffix,
    is_limit,
    is_profile_id,
    load_profiles,
    profiles_path,
)
from commandpilot.settings.paths import Locations

OTHER_ID = "0123456789abcdef0123456789abcdef"
THIRD_ID = "fedcba9876543210fedcba9876543210"
MARKER = "VALUE-MARKER-7f3a"  # 文に出てはいけない架空の値

DEFAULT = {"id": "default", "name": "既定", "api_format": "chat-completions", "model": "gpt-test-model", "base_url": None}
FULL = {  # Azure の全部の欄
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
CUSTOM = {
    "id": THIRD_ID,
    "name": "Custom-Lab",
    "api_format": "custom-http-json",
    "model": "custom-model",
    "base_url": None,
    "custom": {
        "url": "https://example.invalid/v1/ask",
        "auth": "bearer",
        "headers": {"x-lab-header": "lab"},
        "body": {"model": "{{model}}", "input": "{{prompt}}"},
        "answer_path": "result.text",
    },
}
CLI = {
    "id": "11111111111111111111111111111111",
    "name": "Claude-CLI",
    "api_format": "claude-code-cli",
    "model": "",
    "base_url": None,
    "cli_path": "/opt/test/claude",
    "timeout_seconds": 120,
    "cli_effort": "high",
}
LAB = {**DEFAULT, "id": "22222222222222222222222222222222", "name": "Lab-Env", "env_suffix": "LAB"}


def write(tmp_path: Path, *profiles: dict, active: str = "default", **top) -> Path:
    path = tmp_path / "settings" / "llm-profiles.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"schema_version": 1, "active": active, "profiles": list(profiles), **top}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def error_of(path: Path) -> str:
    with pytest.raises(LlmProfilesError) as info:
        load_profiles(path)
    return str(info.value)


# --- DriftPilot の形の例が読める ---


def test_default_profile(tmp_path):
    loaded = load_profiles(write(tmp_path, DEFAULT))
    assert loaded is not None and loaded.active == "default"
    [profile] = loaded.profiles
    assert (profile.id, profile.name, profile.api_format) == ("default", "既定", "chat-completions")
    assert profile.model == "gpt-test-model" and profile.base_url is None
    assert profile.auth_header == "bearer" and profile.wire == WireSetting()
    assert profile.custom is None and profile.cli_path is None and profile.timeout_seconds is None
    assert profile.env_suffix is None and profile.cli_effort is None
    assert loaded.active_profile is profile and loaded.get("default") is profile and loaded.get("nope") is None


def test_azure_profile_with_every_wire_field(tmp_path):
    loaded = load_profiles(write(tmp_path, DEFAULT, FULL))
    profile = loaded.get(OTHER_ID)
    assert profile.base_url == "https://example.invalid/openai/deployments/d" and profile.auth_header == "api-key"
    assert profile.wire == WireSetting(
        max_output_tokens=1000,
        max_tokens_name="max_tokens",
        thinking="on",
        thinking_param=ThinkingParamSetting("thinking", {"type": "enabled"}, {"type": "disabled"}),
        query=(("api-version", "2024-10-21"),),
    )


def test_custom_http_json_profile(tmp_path):
    custom = load_profiles(write(tmp_path, DEFAULT, CUSTOM)).get(THIRD_ID).custom
    assert custom.url == "https://example.invalid/v1/ask" and custom.auth == "bearer"
    assert custom.headers == (("x-lab-header", "lab"),)
    assert custom.body == {"model": "{{model}}", "input": "{{prompt}}"} and custom.answer_path == "result.text"


def test_cli_profile(tmp_path):
    profile = load_profiles(write(tmp_path, DEFAULT, CLI)).get(CLI["id"])
    assert profile.api_format == "claude-code-cli" and profile.model is None  # 空はモデル未設定
    assert (profile.cli_path, profile.timeout_seconds, profile.cli_effort) == ("/opt/test/claude", 120, "high")


def test_env_suffix_is_accepted_and_kept(tmp_path):
    loaded = load_profiles(write(tmp_path, DEFAULT, LAB))
    assert loaded.get(LAB["id"]).env_suffix == "LAB"


def test_unknown_fields_are_skipped(tmp_path):
    path = write(tmp_path, {**DEFAULT, "future_field": {"a": 1}}, future_top=1)
    assert load_profiles(path).profiles[0].id == "default"


def test_the_active_profile_can_be_another_one(tmp_path):
    loaded = load_profiles(write(tmp_path, DEFAULT, FULL, active=OTHER_ID))
    assert loaded.active_profile.name == "Azure-Lab"


# --- 無いファイル・読めないファイル ---


def test_missing_file_is_none(tmp_path):
    assert load_profiles(tmp_path / "settings" / "llm-profiles.json") is None


def test_not_json(tmp_path):
    path = tmp_path / "llm-profiles.json"
    path.write_text("{ not json " + MARKER, encoding="utf-8")
    message = error_of(path)
    assert "JSON" in message and MARKER not in message


def test_not_utf8(tmp_path):
    path = tmp_path / "llm-profiles.json"
    path.write_bytes(b'{"schema_version": 1, "x": "\xff\xfe"}')
    assert "UTF-8" in error_of(path)


def test_a_directory_is_unreadable(tmp_path):
    folder = tmp_path / "llm-profiles.json"
    folder.mkdir()
    assert "読めません" in error_of(folder)


@pytest.mark.parametrize("text", ["[]", "1", '"x"', "null"])
def test_top_level_must_be_an_object(tmp_path, text):
    path = tmp_path / "llm-profiles.json"
    path.write_text(text, encoding="utf-8")
    assert "一番外" in error_of(path)


@pytest.mark.parametrize("version", [None, 0, 2, "1", 1.0, True])
def test_schema_version_must_be_1(tmp_path, version):
    path = write(tmp_path, DEFAULT)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["schema_version"] = version
    path.write_text(json.dumps(data), encoding="utf-8")
    assert "schema_version" in error_of(path)


@pytest.mark.parametrize("profiles", [None, [], {}, "x"])
def test_profiles_must_be_a_non_empty_list(tmp_path, profiles):
    path = tmp_path / "llm-profiles.json"
    path.write_text(json.dumps({"schema_version": 1, "active": "default", "profiles": profiles}), encoding="utf-8")
    assert "profiles" in error_of(path)


@pytest.mark.parametrize("active", [None, "", "nope", OTHER_ID, 1])
def test_active_must_be_one_of_the_profiles(tmp_path, active):
    assert "active" in error_of(write(tmp_path, DEFAULT, active=active))


# --- 知らない形式と、各欄の決まり（文に場所と欄の名前だけが出て、値は出ない） ---


def test_unknown_api_format_is_an_error_with_the_place_and_field_only(tmp_path):
    message = error_of(write(tmp_path, {**DEFAULT, "api_format": MARKER}))
    assert "profiles[0]" in message and "api_format" in message
    assert MARKER not in message
    for name in lp.API_FORMATS:  # 選べる形式の名前は文に出る
        assert name in message


def test_unknown_api_format_in_the_second_profile_names_its_index(tmp_path):
    message = error_of(write(tmp_path, DEFAULT, {**FULL, "api_format": "grpc"}))
    assert "profiles[1]" in message and "grpc" not in message


BAD_FIELDS = [
    ("id", "Not-An-Id"),
    ("id", "ABCDEF0123456789ABCDEF0123456789"),  # 大文字は誤り
    ("id", 5),
    ("name", ""),
    ("name", "   "),
    ("name", 1),
    ("api_format", None),
    ("model", None),
    ("model", 5),
    ("base_url", ""),
    ("base_url", 5),
    ("base_url", "https://example.invalid/v1?api-version=1"),
    ("base_url", "https://example.invalid/v1#frag"),
    ("base_url", "https://user:pw-" + MARKER + "@example.invalid/v1"),
    ("base_url", "https://" + MARKER + "@example.invalid/v1"),
    ("auth_header", "basic"),
    ("auth_header", None),
    ("max_output_tokens", 0),
    ("max_output_tokens", -5),
    ("max_output_tokens", True),
    ("max_output_tokens", "100"),
    ("max_output_tokens", 1.5),
    ("wire_names", {"other": "x"}),
    ("wire_names", {"max_output_tokens": ""}),
    ("wire_names", {"max_output_tokens": 5}),
    ("wire_names", []),
    ("thinking", "maybe"),
    ("thinking_param", {"name": "t"}),
    ("thinking_param", {"name": "", "on": 1, "off": 0}),
    ("thinking_param", {"name": "t", "on": 1, "off": 0, "extra": 1}),
    ("thinking_param", "x"),
    ("query", {"": "v"}),
    ("query", {"k": 5}),
    ("query", []),
    ("cli_path", ""),
    ("cli_path", 5),
    ("timeout_seconds", 0),
    ("timeout_seconds", True),
    ("timeout_seconds", "60"),
    ("cli_effort", "high"),  # CLI でない形式には書けない
    ("env_suffix", "lab"),  # 小文字は誤り
    ("env_suffix", ""),
    ("env_suffix", "A" * 41),
    ("env_suffix", "A-B"),
    ("env_suffix", 5),
]


@pytest.mark.parametrize(("field", "value"), BAD_FIELDS)
def test_bad_field_is_an_error_naming_the_field(tmp_path, field, value):
    message = error_of(write(tmp_path, {**DEFAULT, field: value}))
    assert "profiles[0]" in message and field in message
    assert MARKER not in message


@pytest.mark.parametrize(
    ("api_format", "effort"),
    [("claude-code-cli", "none"), ("claude-code-cli", 5), ("codex-cli", "xhigh"), ("codex-cli", "max")],
)
def test_cli_effort_must_be_in_the_list_of_that_format(tmp_path, api_format, effort):
    message = error_of(write(tmp_path, {**CLI, "api_format": api_format, "cli_effort": effort}))
    assert "cli_effort" in message


def test_cli_effort_values_by_format(tmp_path):
    for api_format, efforts in lp.CLI_EFFORTS.items():
        for effort in efforts:
            item = {**CLI, "api_format": api_format, "cli_effort": effort}
            assert load_profiles(write(tmp_path, item, active=CLI["id"])).profiles[0].cli_effort == effort


@pytest.mark.parametrize(
    "custom",
    [
        None,
        {},
        {"url": "u"},
        {**CUSTOM["custom"], "extra": 1},
        {**CUSTOM["custom"], "headers": {"x": 1}},
        {**CUSTOM["custom"], "headers": []},
        {**CUSTOM["custom"], "url": 5},
        {**CUSTOM["custom"], "auth": None},
        {**CUSTOM["custom"], "answer_path": 5},
        {**CUSTOM["custom"], "body": "text"},
    ],
)
def test_bad_custom_definition(tmp_path, custom):
    message = error_of(write(tmp_path, {**CUSTOM, "custom": custom}, active=CUSTOM["id"]))
    assert "profiles[0].custom" in message


def test_custom_http_json_needs_a_definition(tmp_path):
    item = {k: v for k, v in CUSTOM.items() if k != "custom"}
    assert "custom" in error_of(write(tmp_path, item, active=CUSTOM["id"]))


def test_a_definition_on_another_format_is_kept_not_used(tmp_path):
    item = {**DEFAULT, "custom": CUSTOM["custom"]}
    assert load_profiles(write(tmp_path, item)).profiles[0].custom is not None


@pytest.mark.parametrize("item_text", ["[]", "5", "null", '"x"'])
def test_a_profile_must_be_an_object(tmp_path, item_text):
    path = tmp_path / "llm-profiles.json"
    path.write_text(
        '{"schema_version": 1, "active": "default", "profiles": [' + item_text + "]}", encoding="utf-8"
    )
    assert "profiles[0]" in error_of(path)


# --- 重複 ---


def test_duplicate_id(tmp_path):
    message = error_of(write(tmp_path, DEFAULT, {**FULL, "id": "default"}))
    assert "profiles[1].id" in message


@pytest.mark.parametrize("other", ["既定", "  既定  ", "ABC"])
def test_duplicate_name_ignores_case_and_surrounding_spaces(tmp_path, other):
    first = {**DEFAULT, "name": other.strip().casefold() if other == "ABC" else "既定"}
    second = {**FULL, "name": other}
    assert "profiles[1].name" in error_of(write(tmp_path, first, second))


def test_duplicate_env_suffix(tmp_path):
    message = error_of(write(tmp_path, LAB, {**FULL, "env_suffix": "LAB"}))
    assert "profiles[1].env_suffix" in message


# --- 置き場所・形の判定・接続の部品との一致 ---


def test_profiles_path_is_directly_under_the_settings_folder(tmp_path):
    locations = Locations(tmp_path / "s", tmp_path / "s" / "config.toml", tmp_path / "d")
    assert profiles_path(locations) == tmp_path / "s" / "llm-profiles.json"
    assert not (tmp_path / "s").exists()  # フォルダは作らない


@pytest.mark.parametrize("value", ["default", OTHER_ID])
def test_profile_id_forms(value):
    assert is_profile_id(value)


@pytest.mark.parametrize("value", ["", "Default", "0123", OTHER_ID.upper(), OTHER_ID + "0", None, 5])
def test_not_profile_id_forms(value):
    assert not is_profile_id(value)


def test_env_suffix_and_limit_forms():
    assert is_env_suffix("LAB") and is_env_suffix("A_1") and is_env_suffix("X" * 40)
    assert not is_env_suffix("lab") and not is_env_suffix("") and not is_env_suffix("X" * 41)
    assert is_limit(1) and is_limit(60)
    assert not is_limit(0) and not is_limit(True) and not is_limit("1") and not is_limit(1.0)


def test_values_match_the_connection_parts():
    """settings は接続の部品を import できないので、同じ値を持つ。ずれたらここで気づく。"""
    assert lp.CHAT_COMPLETIONS == wire.CHAT_COMPLETIONS
    assert lp.RESPONSES == wire.RESPONSES
    assert lp.ANTHROPIC_MESSAGES == wire.ANTHROPIC_MESSAGES
    assert lp.CUSTOM_HTTP_JSON == custom_http.CUSTOM_HTTP_JSON
    assert lp.CODEX_CLI == cli_client.CODEX_CLI and lp.CLAUDE_CODE_CLI == cli_client.CLAUDE_CODE_CLI
    assert lp.CLI_FORMATS == cli_client.CLI_FORMATS
    assert lp.CLI_EFFORTS == cli_client.CLI_EFFORTS
    assert lp.AUTH_BEARER == wire.AUTH_BEARER and lp.AUTH_API_KEY == wire.AUTH_API_KEY
    assert lp.AUTH_HEADERS == wire.AUTH_HEADERS
    assert lp.THINKING_OFF == wire.THINKING_OFF and lp.THINKING_ON == wire.THINKING_ON
    assert lp.THINKING_VALUES == wire.THINKING_VALUES
    assert lp.MAX_OUTPUT_TOKENS == wire.MAX_OUTPUT_TOKENS
    assert lp.CUSTOM_FIELDS == custom_http.CUSTOM_FIELDS
    assert lp.API_FORMATS == (
        "chat-completions",
        "responses",
        "anthropic-messages",
        "custom-http-json",
        "codex-cli",
        "claude-code-cli",
    )
    assert lp.SCHEMA_VERSION == 1 and lp.PROFILES_NAME == "llm-profiles.json"
