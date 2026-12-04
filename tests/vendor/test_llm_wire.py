"""送り方の値(llm_analyzer/wire.py)のテスト(REQ-100 §8 の4〜7)。通信しない。値は架空。"""

import pytest

from commandpilot.llm.clients.wire import (
    LIMIT_NAMES,
    RESERVED_NAMES,
    ThinkingParam,
    WireOptions,
    chat_text,
    extra_body,
    is_keylike,
    name_words,
    parse_json_text,
    responses_text,
    wire_problem,
    with_query,
)

QWEN = ThinkingParam("enable_thinking", True, False)
DEEPSEEK = ThinkingParam("thinking", {"type": "enabled"}, {"type": "disabled"})


# --- 送る URL ---


def test_urls_are_not_rebuilt():
    assert with_query("https://example.invalid/openai/v1/chat/completions", ()) == (
        "https://example.invalid/openai/v1/chat/completions"
    )
    assert with_query("https://example.invalid/openai/deployments/d/chat/completions", (("api-version", "2024-10-21"),)) == (
        "https://example.invalid/openai/deployments/d/chat/completions?api-version=2024-10-21"
    )
    assert with_query("https://example.invalid/v1/responses", (("a", "1"), ("b", "x y"))) == (
        "https://example.invalid/v1/responses?a=1&b=x+y"
    )


# --- 送る上限と置き換え ---


def test_max_tokens_default_names_per_format():
    wire = WireOptions(max_output_tokens=1000)
    assert extra_body("chat-completions", wire) == {"max_completion_tokens": 1000}
    assert extra_body("responses", wire) == {"max_output_tokens": 1000}
    assert extra_body("anthropic-messages", wire) == {}  # Claude は max_tokens に使う(部品の中)


def test_wire_names_replace_the_name_only():
    wire = WireOptions(max_output_tokens=1000, max_tokens_name="max_tokens")
    assert extra_body("chat-completions", wire) == {"max_tokens": 1000}
    assert extra_body("responses", wire) == {"max_tokens": 1000}


def test_no_limit_sends_no_name():
    for api_format in ("chat-completions", "responses", "anthropic-messages"):
        assert extra_body(api_format, WireOptions()) == {}
        assert extra_body(api_format, WireOptions(max_tokens_name="max_tokens")) == {}


@pytest.mark.parametrize("name", sorted(RESERVED_NAMES))
def test_reserved_names_cannot_be_targets(name):
    assert wire_problem(WireOptions(max_tokens_name=name)) == ("wire_names", "reserved")
    assert wire_problem(WireOptions(thinking_param=ThinkingParam(name, 1, 0))) == ("thinking_param", "reserved")


def test_the_thinking_name_cannot_be_a_target():
    wire = WireOptions(max_tokens_name="enable_thinking", thinking_param=QWEN)
    assert wire_problem(wire) == ("wire_names", "reserved")


LIMITS = ("max_tokens", "max_completion_tokens", "max_output_tokens")


@pytest.mark.parametrize("name", LIMITS)
def test_limit_names_cannot_be_the_thinking_name(name):
    # REQ-108 §4: 形式に関係なく、送る上限の名前は thinking の送る名前に使えない(上限の値を黙って上書きしない)
    assert wire_problem(WireOptions(thinking_param=ThinkingParam(name, 1, 0))) == ("thinking_param", "reserved")
    wire = WireOptions(max_output_tokens=1000, thinking="on", thinking_param=ThinkingParam(name, 1, 0))
    assert wire_problem(wire) == ("thinking_param", "reserved")


@pytest.mark.parametrize("name", LIMITS)
def test_limit_names_can_still_be_targets(name):
    # 置き換え先には今までどおり使える(Qwen・DeepSeek のひな形は max_tokens)
    assert wire_problem(WireOptions(max_output_tokens=1000, max_tokens_name=name)) is None
    assert wire_problem(WireOptions(max_tokens_name=name, thinking_param=QWEN)) is None
    assert wire_problem(WireOptions(max_tokens_name=name, thinking_param=DEEPSEEK)) is None


def test_limit_names_are_the_three():
    assert LIMIT_NAMES == set(LIMITS)
    assert not LIMIT_NAMES & RESERVED_NAMES  # 置き換え先の決まり(RESERVED_NAMES)は変えない


def test_reserved_names_are_the_eleven():
    assert RESERVED_NAMES == {
        "model",
        "messages",
        "input",
        "instructions",
        "system",
        "stream",
        "tools",
        "tool_choice",
        "response_format",
        "text",
        "reasoning",
    }


# --- thinking ---


def test_thinking_without_a_param_sends_nothing():
    assert extra_body("chat-completions", WireOptions(thinking="on")) == {}
    assert extra_body("anthropic-messages", WireOptions(thinking="on")) == {}


@pytest.mark.parametrize("api_format", ["chat-completions", "responses", "anthropic-messages"])
def test_thinking_qwen_and_deepseek(api_format):
    assert extra_body(api_format, WireOptions(thinking="on", thinking_param=QWEN)) == {"enable_thinking": True}
    assert extra_body(api_format, WireOptions(thinking="off", thinking_param=QWEN)) == {"enable_thinking": False}
    assert extra_body(api_format, WireOptions(thinking="on", thinking_param=DEEPSEEK)) == {"thinking": {"type": "enabled"}}
    assert extra_body(api_format, WireOptions(thinking="off", thinking_param=DEEPSEEK)) == {"thinking": {"type": "disabled"}}


def test_wire_options_with_json_values_can_be_hashed_and_compared():
    a = WireOptions(thinking_param=ThinkingParam("thinking", {"type": "enabled"}, {"type": "disabled"}))
    b = WireOptions(thinking_param=ThinkingParam("thinking", {"type": "enabled"}, {"type": "disabled"}))
    assert a == b and hash(a) == hash(b)
    assert a != WireOptions()


# --- キーらしい名前(語に分けて比べる) ---


@pytest.mark.parametrize(
    "name", ["max_tokens", "max_completion_tokens", "max_output_tokens", "api-version", "enable_thinking", "thinking", "keyword"]
)
def test_names_that_are_not_keylike(name):
    assert not is_keylike(name)


@pytest.mark.parametrize(
    "name",
    [
        "access_token",
        "x-api-key",
        "subscription-key",
        "apiKey",
        "APIKey",
        "api_key",
        "apikey",
        "API-KEY",
        "Authorization",
        "client_secret",
        "password",
        "Token",
        "my.secret.value",
    ],
)
def test_keylike_names(name):
    assert is_keylike(name)


def test_name_words():
    assert name_words("apiKey") == ["api", "Key"]
    assert name_words("APIKey") == ["API", "Key"]
    assert name_words("x-api-key") == ["x", "api", "key"]
    assert name_words("max_tokens") == ["max", "tokens"]


def test_keylike_names_in_each_field():
    assert wire_problem(WireOptions(query=(("subscription-key", "v"),))) == ("query", "keylike")
    assert wire_problem(WireOptions(thinking_param=ThinkingParam("api_key", 1, 0))) == ("thinking_param", "keylike")
    assert wire_problem(WireOptions(max_tokens_name="access_token")) == ("wire_names", "keylike")
    assert wire_problem(WireOptions(query=(("api-version", "2024-10-21"),))) is None
    assert wire_problem(WireOptions(max_tokens_name="max_tokens", thinking_param=QWEN)) is None


# --- 回答の取り出し ---


def test_responses_text_joins_output_text_of_messages_only():
    data = {
        "output": [
            {"type": "reasoning", "content": [{"type": "output_text", "text": "見ない"}]},
            {"type": "message", "content": [{"type": "output_text", "text": "A"}, {"type": "refusal", "refusal": "x"}]},
            {"type": "message", "content": [{"type": "output_text", "text": "B"}]},
        ]
    }
    assert responses_text(data) == "AB"
    for bad in ({}, {"output": []}, {"output": "x"}, [], None, {"output": [{"type": "message", "content": [{"type": "refusal"}]}]}):
        assert responses_text(bad) is None


def test_chat_text():
    assert chat_text({"choices": [{"message": {"content": "ok"}}]}) == "ok"
    for bad in ({}, {"choices": []}, {"choices": [{"message": {"content": None}}]}, None):
        assert chat_text(bad) is None


def test_parse_json_text():
    assert parse_json_text("true") == (True, True)
    assert parse_json_text('{"type": "enabled"}') == (True, {"type": "enabled"})
    for bad in ("", "tru", "{type: 1}", "NaN", "Infinity"):
        assert parse_json_text(bad) == (False, None)
