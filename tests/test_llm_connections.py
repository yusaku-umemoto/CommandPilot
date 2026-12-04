"""HTTP の4形式（chat-completions・responses・anthropic-messages・custom-http-json）の送り方と受け方。

127.0.0.1 の偽のサーバーに実際に送り、届いたパス・認証の見出し・本文（モデル・文）と、答えの取り出しを確かめる。
chat-completions と responses は、bearer（openai の SDK）と api-key（標準ライブラリの HTTP の部品）の両方を見る。
openai が入っていなければ、飛ばさず失敗として見える（入っていないことに気づけるように）。キー・文はすべて架空。
"""

from __future__ import annotations

import sys

import pytest

from commandpilot.llm.clients import (
    AnthropicMessagesClient,
    CustomHttpJsonClient,
    LLMResponseError,
    OpenAIApiKeyClient,
    OpenAICompatibleClient,
    OpenAIResponsesClient,
    WireOptions,
)
from commandpilot.llm.clients.anthropic_client import ANTHROPIC_VERSION
from commandpilot.llm.clients.custom_http import CustomHttpJson
from tests.fake_llm_server import ANSWER_TEXT, CUSTOM_PATH

KEY = "TEST-KEY-CONN-0123456789-a1"
PROMPT = "接続の試験です。OK とだけ答えてください。"
MODEL = "test-model-1"


def only(server):
    assert len(server.requests) == 1
    return server.requests[0]


# --- chat-completions ---


def test_chat_completions_bearer_uses_the_sdk(llm_server):
    client = OpenAICompatibleClient(model=MODEL, api_key=KEY, base_url=f"{llm_server.url}/v1", max_retries=0)
    assert client.ask(PROMPT) == ANSWER_TEXT
    request = only(llm_server)
    assert request.method == "POST" and request.path == "/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}" and "api-key" not in request.headers
    assert request.json["model"] == MODEL
    assert request.json["messages"] == [{"role": "user", "content": PROMPT}]
    assert KEY not in repr(client)


def test_chat_completions_api_key_header_uses_the_http_part(llm_server):
    client = OpenAIApiKeyClient(
        model=MODEL, api_key=KEY, base_url=f"{llm_server.url}/v1", api_format="chat-completions", max_retries=0
    )
    assert client.ask(PROMPT) == ANSWER_TEXT
    request = only(llm_server)
    assert request.path == "/v1/chat/completions"
    assert request.headers["api-key"] == KEY and "authorization" not in request.headers
    assert request.json == {"model": MODEL, "messages": [{"role": "user", "content": PROMPT}]}
    assert KEY not in repr(client)


def test_chat_completions_api_key_header_adds_the_query(llm_server):
    wire = WireOptions(query=(("api-version", "2024-10-21"),))
    client = OpenAIApiKeyClient(
        model=MODEL, api_key=KEY, base_url=f"{llm_server.url}/openai/deployments/d", wire=wire, max_retries=0
    )
    client.ask(PROMPT)
    assert only(llm_server).path == "/openai/deployments/d/chat/completions?api-version=2024-10-21"


# --- responses ---


def test_responses_bearer_uses_the_sdk(llm_server):
    client = OpenAIResponsesClient(model=MODEL, api_key=KEY, base_url=f"{llm_server.url}/v1", max_retries=0)
    assert client.ask(PROMPT) == ANSWER_TEXT
    request = only(llm_server)
    assert request.path == "/v1/responses"
    assert request.headers["authorization"] == f"Bearer {KEY}" and "api-key" not in request.headers
    assert request.json == {"model": MODEL, "input": PROMPT}


def test_responses_api_key_header_uses_the_http_part(llm_server):
    client = OpenAIApiKeyClient(
        model=MODEL, api_key=KEY, base_url=f"{llm_server.url}/v1", api_format="responses", max_retries=0
    )
    assert client.ask(PROMPT) == ANSWER_TEXT
    request = only(llm_server)
    assert request.path == "/v1/responses"
    assert request.headers["api-key"] == KEY and "authorization" not in request.headers
    assert request.json == {"model": MODEL, "input": PROMPT}


# --- anthropic-messages ---


def test_anthropic_messages(llm_server):
    client = AnthropicMessagesClient(model=MODEL, api_key=KEY, base_url=llm_server.url, max_retries=0)
    assert client.ask(PROMPT) == ANSWER_TEXT
    request = only(llm_server)
    assert request.path == "/v1/messages"
    assert request.headers["x-api-key"] == KEY and "authorization" not in request.headers
    assert request.headers["anthropic-version"] == ANTHROPIC_VERSION
    assert request.json["model"] == MODEL
    assert request.json["messages"] == [{"role": "user", "content": PROMPT}]
    assert request.json["max_tokens"] == 4096
    assert KEY not in repr(client)


# --- custom-http-json ---


def custom(llm_server, auth: str) -> CustomHttpJson:
    return CustomHttpJson(
        url=f"{llm_server.url}{CUSTOM_PATH}",
        auth=auth,
        headers=(("x-lab-header", "lab"),),
        body={"model": "{{model}}", "input": {"text": "{{prompt}}"}},
        answer_path="result.text",
    )


@pytest.mark.parametrize(
    ("auth", "header", "value"),
    [("bearer", "authorization", f"Bearer {KEY}"), ("api-key", "api-key", KEY), ("x-api-key", "x-api-key", KEY)],
)
def test_custom_http_json_with_a_key(llm_server, auth, header, value):
    client = CustomHttpJsonClient(model=MODEL, api_key=KEY, custom=custom(llm_server, auth), max_retries=0)
    assert client.ask(PROMPT) == ANSWER_TEXT
    request = only(llm_server)
    assert request.method == "POST" and request.path == CUSTOM_PATH
    assert request.headers[header] == value
    assert request.headers["x-lab-header"] == "lab" and request.headers["content-type"] == "application/json"
    assert request.json == {"model": MODEL, "input": {"text": PROMPT}}
    assert KEY not in repr(client)


def test_custom_http_json_without_auth_sends_no_key(llm_server):
    client = CustomHttpJsonClient(model=MODEL, api_key=None, custom=custom(llm_server, "none"), max_retries=0)
    assert client.ask(PROMPT) == ANSWER_TEXT
    request = only(llm_server)
    assert not {"authorization", "api-key", "x-api-key"} & set(request.headers)


def test_custom_http_json_answer_missing_at_the_path_is_a_response_error(llm_server):
    llm_server.reply(200, {"other": 1})
    client = CustomHttpJsonClient(model=MODEL, api_key=KEY, custom=custom(llm_server, "bearer"), max_retries=0)
    with pytest.raises(LLMResponseError) as info:
        client.ask(PROMPT)
    assert info.value.status_code is None


def test_an_openai_without_responses_is_unavailable_not_an_attribute_error(monkeypatch):
    """Responses に対応していない古い openai（client.responses が無い）では、AttributeError ではなく「使えない」にする。"""
    import types

    class OldOpenAI:  # chat だけを持つ古い版の代わり
        def __init__(self, **kwargs) -> None:
            self.chat = object()

    old = types.SimpleNamespace(OpenAI=OldOpenAI, DefaultHttpxClient=lambda **kwargs: object())
    monkeypatch.setitem(sys.modules, "openai", old)
    from commandpilot.llm.clients import LLMClientUnavailable

    with pytest.raises(LLMClientUnavailable):
        OpenAIResponsesClient(model=MODEL, api_key=KEY, max_retries=0)
    OpenAICompatibleClient(model=MODEL, api_key=KEY, max_retries=0)  # chat-completions は影響なし


# --- リダイレクトには従わない（POST を送り直さない・キーを別の送り先へ渡さない） ---


def all_http_clients(llm_server) -> dict:
    return {
        "chat-completions-bearer": OpenAICompatibleClient(model=MODEL, api_key=KEY, base_url=f"{llm_server.url}/v1", max_retries=0),
        "responses-bearer": OpenAIResponsesClient(model=MODEL, api_key=KEY, base_url=f"{llm_server.url}/v1", max_retries=0),
        "chat-completions-api-key": OpenAIApiKeyClient(model=MODEL, api_key=KEY, base_url=f"{llm_server.url}/v1", max_retries=0),
        "responses-api-key": OpenAIApiKeyClient(
            model=MODEL, api_key=KEY, base_url=f"{llm_server.url}/v1", api_format="responses", max_retries=0
        ),
        "anthropic-messages": AnthropicMessagesClient(model=MODEL, api_key=KEY, base_url=llm_server.url, max_retries=0),
        "custom-http-json": CustomHttpJsonClient(model=MODEL, api_key=KEY, custom=custom(llm_server, "bearer"), max_retries=0),
    }


@pytest.mark.parametrize("status", [301, 302, 307, 308])
@pytest.mark.parametrize(
    "name",
    [
        "chat-completions-bearer",
        "responses-bearer",
        "chat-completions-api-key",
        "responses-api-key",
        "anthropic-messages",
        "custom-http-json",
    ],
)
def test_a_redirect_is_not_followed_and_the_request_is_sent_once(name, status, llm_server):
    client = all_http_clients(llm_server)[name]
    llm_server.reply(status, b"", {"Location": f"{llm_server.url}/redirected"})
    with pytest.raises(LLMResponseError) as info:
        client.ask(PROMPT)
    assert info.value.status_code == status
    assert len(llm_server.requests) == 1  # 転送先へ送り直していない
    assert all(request.path != "/redirected" for request in llm_server.requests)


# --- 受け方：エラー ---


def test_http_error_is_a_response_error_with_the_status_code_for_every_http_part(llm_server):
    clients = [
        OpenAICompatibleClient(model=MODEL, api_key=KEY, base_url=f"{llm_server.url}/v1", max_retries=0),
        OpenAIResponsesClient(model=MODEL, api_key=KEY, base_url=f"{llm_server.url}/v1", max_retries=0),
        OpenAIApiKeyClient(model=MODEL, api_key=KEY, base_url=f"{llm_server.url}/v1", max_retries=0),
        AnthropicMessagesClient(model=MODEL, api_key=KEY, base_url=llm_server.url, max_retries=0),
        CustomHttpJsonClient(model=MODEL, api_key=KEY, custom=custom(llm_server, "bearer"), max_retries=0),
    ]
    for client in clients:
        llm_server.reply(401, {"error": {"message": f"bad key {KEY}", "code": "invalid_api_key"}})
        with pytest.raises(LLMResponseError) as info:
            client.ask(PROMPT)
        assert info.value.status_code == 401
        assert KEY not in str(info.value) and KEY not in repr(info.value) and KEY not in repr(info.value.api_error)
    assert len(llm_server.requests) == len(clients)  # max_retries=0 なので、どれも1回だけ
