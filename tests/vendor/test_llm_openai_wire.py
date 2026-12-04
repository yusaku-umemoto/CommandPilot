"""bearer の見出し(openai ライブラリ)の送り方と、Responses の形式のテスト(REQ-100 §8 の1・2・4〜6)。通信しない。

openai の SDK が使う HTTP ライブラリを疑似の通信に差し替え(tests/test_llm_openai_client.py と同じ)、送った URL・見出し・本文を見る。
openai が入っていなければ skip する。Claude の形式は送る1回の関数を差し替えて本文を見る。キー・接続先は架空の値。
"""

import importlib
import json

import pytest

from commandpilot.llm.clients import LLMResponseError, ThinkingParam, WireOptions
from commandpilot.llm.clients import anthropic_client
from commandpilot.llm.clients.openai_client import OpenAICompatibleClient, OpenAIResponsesClient

KEY = "TEST-KEY-1-0123456789-bearer"
QWEN = ThinkingParam("enable_thinking", True, False)
DEEPSEEK = ThinkingParam("thinking", {"type": "enabled"}, {"type": "disabled"})


@pytest.fixture
def mock_http():
    openai = pytest.importorskip("openai")
    default = getattr(openai, "DefaultHttpxClient", None)
    if default is None:
        pytest.skip("openai.DefaultHttpxClient が無い版")
    httpx = importlib.import_module(default.__mro__[1].__module__.split(".")[0])
    seen = []

    def make(handler):
        def record(request):
            seen.append(request)
            return handler(request)

        return default(transport=httpx.MockTransport(record))

    return httpx, make, seen


def chat_ok(httpx):
    def handler(request):
        body = {
            "id": "c",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "回答です"}}],
        }
        return httpx.Response(200, json=body)

    return handler


def responses_ok(httpx, *texts):
    def handler(request):
        content = [{"type": "output_text", "text": t, "annotations": []} for t in texts]
        output = [{"type": "message", "id": "msg_1", "role": "assistant", "status": "completed", "content": content}]
        body = {
            "id": "resp_1",
            "object": "response",
            "created_at": 0,
            "model": "m",
            "status": "completed",
            "output": output,
            "parallel_tool_calls": False,
            "tool_choice": "auto",
            "tools": [],
        }
        return httpx.Response(200, json=body)

    return handler


def chat(make, handler, **kw):
    return OpenAICompatibleClient(
        model="m", api_key=KEY, base_url="https://example.invalid/v1", max_retries=0, http_client=make(handler), **kw
    )


# --- Responses ---


def test_responses_posts_model_and_input_and_returns_output_text(mock_http):
    httpx, make, seen = mock_http
    client = OpenAIResponsesClient(
        model="m", api_key=KEY, base_url="https://example.invalid/v1", max_retries=0, http_client=make(responses_ok(httpx, "前半", "後半"))
    )
    assert client.ask("こんにちは") == "前半後半"
    [request] = seen
    assert str(request.url) == "https://example.invalid/v1/responses"
    assert json.loads(request.content) == {"model": "m", "input": "こんにちは"}
    assert request.headers["authorization"] == f"Bearer {KEY}" and "api-key" not in request.headers
    assert KEY not in repr(client)


def test_responses_without_output_text_is_a_response_error(mock_http):
    httpx, make, _ = mock_http
    client = OpenAIResponsesClient(model="m", api_key=KEY, max_retries=0, http_client=make(responses_ok(httpx)))
    with pytest.raises(LLMResponseError):
        client.ask("x")


def test_responses_with_max_tokens_and_query(mock_http):
    httpx, make, seen = mock_http
    wire = WireOptions(max_output_tokens=1000, query=(("api-version", "2024-10-21"),))
    client = OpenAIResponsesClient(
        model="m", api_key=KEY, base_url="https://example.invalid/openai/v1", max_retries=0, http_client=make(responses_ok(httpx, "ok")), wire=wire
    )
    client.ask("x")
    [request] = seen
    assert str(request.url) == "https://example.invalid/openai/v1/responses?api-version=2024-10-21"
    assert json.loads(request.content) == {"model": "m", "input": "x", "max_output_tokens": 1000}


# --- chat-completions(bearer) ---


def test_default_wire_sends_the_same_body_as_before(mock_http):
    httpx, make, seen = mock_http
    chat(make, chat_ok(httpx)).ask("x")
    [request] = seen
    assert str(request.url) == "https://example.invalid/v1/chat/completions"
    assert json.loads(request.content) == {"model": "m", "messages": [{"role": "user", "content": "x"}]}
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert "api-key" not in request.headers  # 選んだ見出しだけ


def test_max_tokens_uses_max_completion_tokens_by_default(mock_http):
    httpx, make, seen = mock_http
    chat(make, chat_ok(httpx), wire=WireOptions(max_output_tokens=1000)).ask("x")
    body = json.loads(seen[0].content)
    assert body["max_completion_tokens"] == 1000
    assert "max_tokens" not in body and "max_output_tokens" not in body


def test_wire_names_replace_the_max_tokens_name(mock_http):
    httpx, make, seen = mock_http
    chat(make, chat_ok(httpx), wire=WireOptions(max_output_tokens=1000, max_tokens_name="max_tokens")).ask("x")
    body = json.loads(seen[0].content)
    assert body["max_tokens"] == 1000
    assert "max_completion_tokens" not in body and "max_output_tokens" not in body


@pytest.mark.parametrize(
    ("param", "thinking", "expected"),
    [
        (QWEN, "on", ("enable_thinking", True)),
        (QWEN, "off", ("enable_thinking", False)),
        (DEEPSEEK, "on", ("thinking", {"type": "enabled"})),
        (DEEPSEEK, "off", ("thinking", {"type": "disabled"})),
    ],
)
def test_thinking_is_added_at_the_top_level(mock_http, param, thinking, expected):
    httpx, make, seen = mock_http
    chat(make, chat_ok(httpx), wire=WireOptions(thinking=thinking, thinking_param=param)).ask("x")
    body = json.loads(seen[0].content)
    name, value = expected
    assert body[name] == value


def test_thinking_on_without_a_param_sends_nothing(mock_http):
    httpx, make, seen = mock_http
    chat(make, chat_ok(httpx), wire=WireOptions(thinking="on")).ask("x")
    assert json.loads(seen[0].content) == {"model": "m", "messages": [{"role": "user", "content": "x"}]}


def test_old_azure_endpoint_keeps_the_path_and_adds_the_query(mock_http):
    httpx, make, seen = mock_http
    client = OpenAICompatibleClient(
        model="m",
        api_key=KEY,
        base_url="https://example.invalid/openai/deployments/d",
        max_retries=0,
        http_client=make(chat_ok(httpx)),
        wire=WireOptions(query=(("api-version", "2024-10-21"),)),
    )
    client.ask("x")
    assert str(seen[0].url) == "https://example.invalid/openai/deployments/d/chat/completions?api-version=2024-10-21"


# --- Claude の形式(見出しは x-api-key のまま。上限と thinking だけ) ---


@pytest.fixture
def sent(monkeypatch):
    calls = []

    def fake_send_once(opener, url, body, headers, timeout, parse, api_key=None):  # api_key は REQ-230(エラーの文を伏せる)
        calls.append({"url": url, "body": json.loads(body), "headers": headers})
        return "ok"

    monkeypatch.setattr(anthropic_client, "send_once", fake_send_once)
    return calls


def test_claude_default_body_is_unchanged(sent):
    anthropic_client.AnthropicMessagesClient(model="c", api_key=KEY).ask("x")
    assert sent[0]["body"] == {"model": "c", "max_tokens": 4096, "messages": [{"role": "user", "content": "x"}]}
    assert sent[0]["headers"]["x-api-key"] == KEY and "authorization" not in sent[0]["headers"]


@pytest.mark.parametrize(("thinking", "value"), [("on", True), ("off", False)])
def test_claude_uses_max_output_tokens_and_thinking(sent, thinking, value):
    wire = WireOptions(
        max_output_tokens=1000,
        max_tokens_name="max_tokens_x",  # Claude には使わない(置き換えは OpenAI 互換の2形式だけ)
        thinking=thinking,
        thinking_param=ThinkingParam("enable_thinking", True, False),
        query=(("api-version", "1"),),  # Claude には使わない
    )
    anthropic_client.AnthropicMessagesClient(model="c", api_key=KEY, wire=wire).ask("x")
    call = sent[0]
    assert call["body"] == {
        "model": "c",
        "max_tokens": 1000,
        "messages": [{"role": "user", "content": "x"}],
        "enable_thinking": value,
    }
    assert "?" not in call["url"]
