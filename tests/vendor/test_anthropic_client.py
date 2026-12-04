"""Claude の API(Anthropic Messages)を呼ぶ部品のテスト(REQ-41)。外のネットには出ない。

127.0.0.1 の空いた番号に http.server の偽のサーバーをスレッドで立てて確かめる(http は loopback なので許される)。
再試行の待ちは _sleep を差し替えて0秒にし、待った秒数だけを記録する。キーは架空の値。
"""

import json
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from commandpilot.llm.clients import (
    DEFAULT_ANTHROPIC_BASE_URL,
    AnthropicMessagesClient,
    LLMClient,
    LLMConnectionError,
    LLMResponseError,
)
from commandpilot.llm.clients import anthropic_client
from commandpilot.llm.clients.openai_client import DEFAULT_MAX_RETRIES, DEFAULT_TIMEOUT_SECONDS

MARKER = "sk-ant-MARKER-KEY-0123456789-b7e2"
MODEL = "claude-test-model"
PROXY_VARS = ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")


def ok_body(*texts: str) -> bytes:
    return json.dumps({"content": [{"type": "text", "text": t} for t in texts]}).encode("utf-8")


class FakeServer:
    """並べた応答を順に返し、届いた要求(メソッド・パス・ヘッダー・本文)を記録する。"""

    def __init__(self) -> None:
        self.responses: list[tuple[int, bytes, dict[str, str]]] = []
        self.requests: list[dict] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _handle(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                fake.requests.append(
                    {"method": self.command, "path": self.path, "headers": dict(self.headers.items()), "body": body}
                )
                status, payload, headers = fake.responses.pop(0) if fake.responses else (200, ok_body("ok"), {})
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_POST = _handle
            do_GET = _handle

            def log_message(self, format, *args):  # noqa: A002 - 黙らせる
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def reply(self, status: int, body: bytes = b"{}", headers: dict[str, str] | None = None) -> None:
        self.responses.append((status, body, headers or {}))

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch):
    """手元のプロキシ設定を通らないようにする(OS の設定も読まない)。"""
    for name in PROXY_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("NO_PROXY", "*")


@pytest.fixture
def waits(monkeypatch):
    recorded: list[float] = []
    monkeypatch.setattr(anthropic_client, "_sleep", recorded.append)
    return recorded


@pytest.fixture
def server():
    fake = FakeServer()
    yield fake
    fake.close()


@pytest.fixture
def second_server():
    fake = FakeServer()
    yield fake
    fake.close()


def make(server: FakeServer, **kwargs) -> AnthropicMessagesClient:
    kwargs.setdefault("base_url", server.url)
    kwargs.setdefault("timeout", 5)
    return AnthropicMessagesClient(model=MODEL, api_key=MARKER, **kwargs)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# --- 1. 送るもの ---


def test_sends_path_headers_and_body(server, waits):
    server.reply(200, ok_body("回答"))
    assert make(server).ask("差分を説明して: vlan 10 → vlan 20") == "回答"
    (got,) = server.requests
    assert got["method"] == "POST"
    assert got["path"] == "/v1/messages"
    headers = {k.lower(): v for k, v in got["headers"].items()}
    assert headers["x-api-key"] == MARKER
    assert headers["anthropic-version"] == "2023-06-01"
    assert headers["content-type"] == "application/json"
    assert json.loads(got["body"].decode("utf-8")) == {
        "model": MODEL,
        "max_tokens": 4096,
        "messages": [{"role": "user", "content": "差分を説明して: vlan 10 → vlan 20"}],
    }
    assert "差分を説明して".encode() in got["body"]  # \uXXXX に逃がさず UTF-8 のまま届く


def test_max_tokens_can_be_changed(server, waits):
    make(server, max_tokens=123).ask("x")
    assert json.loads(server.requests[0]["body"])["max_tokens"] == 123


def test_trailing_slash_of_base_url_gives_the_same_path(server, waits):
    make(server, base_url=server.url + "/").ask("x")
    assert server.requests[0]["path"] == "/v1/messages"


# --- 2. 回答 ---


def test_joins_text_blocks_and_ignores_others(server, waits):
    body = {
        "content": [
            {"type": "text", "text": "前半。"},
            {"type": "tool_use", "id": "t1", "name": "n", "input": {}},
            {"type": "text", "text": "後半。"},
        ]
    }
    server.reply(200, json.dumps(body).encode())
    assert make(server).ask("x") == "前半。後半。"


@pytest.mark.parametrize(
    "body",
    [
        json.dumps({"content": []}).encode(),
        json.dumps({"content": [{"type": "tool_use", "id": "t1"}]}).encode(),
        json.dumps({"content": [{"type": "text", "text": 1}]}).encode(),
        json.dumps({"id": "msg_1"}).encode(),
        json.dumps({"content": "text"}).encode(),
        json.dumps(["content"]).encode(),
        b"not json",
        b"\xff\xfe",
    ],
)
def test_wrong_shapes_are_response_errors(server, waits, body):
    server.reply(200, body)
    with pytest.raises(LLMResponseError) as info:
        make(server).ask("x")
    assert info.value.status_code is None
    assert len(server.requests) == 1  # 形の違いは再試行しない


# --- 3. エラーの対応 ---


@pytest.mark.parametrize("status", [401, 404])
def test_http_errors_carry_the_status_code(server, waits, status):
    server.reply(status, b'{"type":"error"}')
    with pytest.raises(LLMResponseError) as info:
        make(server).ask("x")
    assert info.value.status_code == status
    assert len(server.requests) == 1
    assert waits == []


def test_unreachable_port_is_a_connection_error(waits):
    client = AnthropicMessagesClient(model=MODEL, api_key=MARKER, base_url=f"http://127.0.0.1:{free_port()}")
    with pytest.raises(LLMConnectionError):
        client.ask("x")
    assert waits == [1, 2]  # 接続の失敗は再試行する(既定の2回)


# --- 4. 再試行 ---


def test_retries_529_then_succeeds(server, waits):
    server.reply(529)
    server.reply(529)
    server.reply(200, ok_body("通った"))
    assert make(server).ask("x") == "通った"
    assert len(server.requests) == 3
    assert waits == [1, 2]


# 429 は送り直さない(REQ-230 / ADR-0168 決定6。1回で終わることは test_req230_clients.py)
@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_other_temporary_statuses_are_retried(server, waits, status):
    server.reply(status)
    server.reply(200, ok_body("ok"))
    assert make(server).ask("x") == "ok"
    assert len(server.requests) == 2


def test_no_retry_when_max_retries_is_zero(server, waits):
    server.reply(529)
    with pytest.raises(LLMResponseError) as info:
        make(server, max_retries=0).ask("x")
    assert info.value.status_code == 529
    assert len(server.requests) == 1
    assert waits == []


def test_401_is_not_retried(server, waits):
    server.reply(401)
    server.reply(200, ok_body("ok"))
    with pytest.raises(LLMResponseError):
        make(server, max_retries=3).ask("x")
    assert len(server.requests) == 1


def test_wait_is_capped_at_eight_seconds(server, waits):
    for _ in range(6):
        server.reply(529)
    with pytest.raises(LLMResponseError) as info:
        make(server, max_retries=5).ask("x")
    assert info.value.status_code == 529
    assert len(server.requests) == 6
    assert waits == [1, 2, 4, 8, 8]


# --- 5. リダイレクト ---


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect_is_not_followed(server, second_server, waits, status):
    server.reply(status, b"", {"Location": second_server.url + "/v1/messages"})
    with pytest.raises(LLMResponseError) as info:
        make(server).ask("x")
    assert info.value.status_code == status
    assert len(server.requests) == 1
    assert second_server.requests == []  # リダイレクト先にキーが届かない


# --- 6. https 以外を断る ---


@pytest.fixture
def no_network(monkeypatch):
    """名前解決と接続を、呼ばれたら記録して失敗する偽物にする。"""
    calls: list[tuple] = []

    def fake_getaddrinfo(host, *args, **kwargs):
        calls.append(("getaddrinfo", host))
        raise socket.gaierror("blocked in test")

    def fake_connect(self, address):
        calls.append(("connect", address))
        raise OSError("blocked in test")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", fake_connect)
    return calls


@pytest.mark.parametrize(
    "base_url", ["http://example.invalid", "ftp://example.invalid", "example.invalid", "http://", "https://"]
)
def test_non_https_is_refused_before_sending(no_network, waits, base_url):
    client = AnthropicMessagesClient(model=MODEL, api_key=MARKER, base_url=base_url)
    with pytest.raises(LLMConnectionError):
        client.ask("x")
    assert no_network == []
    assert waits == []  # 断るときは再試行しない


def test_http_to_localhost_is_allowed(server, waits):
    port = server.httpd.server_address[1]
    assert make(server, base_url=f"http://localhost:{port}").ask("x") == "ok"
    assert len(server.requests) == 1


def test_default_base_url_is_anthropic_over_https(no_network, waits):
    assert DEFAULT_ANTHROPIC_BASE_URL == "https://api.anthropic.com"
    client = AnthropicMessagesClient(model=MODEL, api_key=MARKER, max_retries=0)
    with pytest.raises(LLMConnectionError):
        client.ask("x")
    assert no_network[0] == ("getaddrinfo", "api.anthropic.com")


# --- 7. キーを出さない ---


def test_repr_does_not_show_the_key():
    client = AnthropicMessagesClient(model=MODEL, api_key=MARKER)
    assert repr(client) == f"AnthropicMessagesClient(model={MODEL!r})"
    assert MARKER not in repr(client)
    assert MARKER not in str(client)


def test_error_body_with_the_key_does_not_reach_the_exception(server, waits):
    body = json.dumps({"type": "error", "error": {"message": f"invalid x-api-key {MARKER}"}}).encode()
    server.reply(401, body)
    with pytest.raises(LLMResponseError) as info:
        make(server).ask("x")
    exc = info.value
    assert exc.status_code == 401
    for text in (str(exc), repr(exc), repr(exc.args)):
        assert MARKER not in text
        assert "invalid" not in text
    assert exc.__cause__ is None
    assert exc.__context__ is None


def assert_no_key_in(exc: BaseException, marker: str) -> None:
    for text in (str(exc), repr(exc), repr(exc.args)):
        assert marker not in text
    assert exc.__cause__ is None
    assert exc.__context__ is None


@pytest.mark.parametrize(
    "api_key",
    [
        "FAKE-SECRET-MARKER\n",
        "FAKE-SECRET-MARKER\r\n",
        "FAKE-SECRET-MARKER\nX-Injected: 1",
        "FAKE-SECRET-MARKER\x00",
        "FAKE-SECRET-MARKER キー",
        " FAKE-SECRET-MARKER",
    ],
)
def test_key_that_cannot_be_a_header_is_refused_without_leaking(no_network, waits, api_key):
    client = AnthropicMessagesClient(model=MODEL, api_key=api_key, base_url="http://127.0.0.1:1", max_retries=0)
    with pytest.raises(LLMResponseError) as info:
        client.ask("x")
    assert type(info.value) is LLMResponseError
    assert info.value.status_code is None
    assert_no_key_in(info.value, "FAKE-SECRET-MARKER")
    assert no_network == []  # 送る前に断る
    assert waits == []


def test_key_with_newline_is_not_retried(no_network, waits):
    client = AnthropicMessagesClient(model=MODEL, api_key="FAKE-SECRET-MARKER\n", base_url="http://127.0.0.1:1")
    with pytest.raises(LLMResponseError):
        client.ask("x")
    assert waits == []


def test_value_error_while_sending_is_mapped_without_leaking(monkeypatch, waits):
    """送る前の検証をすり抜けても、urllib の ValueError(文面にキーが載る)を外に出さない。"""
    client = AnthropicMessagesClient(model=MODEL, api_key=MARKER, base_url="http://127.0.0.1:1")

    def raise_value_error(request, timeout=None):
        raise ValueError(f"Invalid header value {MARKER!r}")

    monkeypatch.setattr(client._opener, "open", raise_value_error)
    with pytest.raises(LLMResponseError) as info:
        client.ask("x")
    assert info.value.status_code is None
    assert_no_key_in(info.value, MARKER)
    assert waits == []


@pytest.mark.parametrize("port", ["99999", "abc", "-1"])
def test_bad_port_is_refused_before_sending(no_network, waits, port):
    client = AnthropicMessagesClient(model=MODEL, api_key=MARKER, base_url=f"http://127.0.0.1:{port}")
    with pytest.raises(LLMConnectionError) as info:
        client.ask("x")
    assert_no_key_in(info.value, MARKER)
    assert no_network == []
    assert waits == []


def test_connection_error_has_no_chained_exception(waits):
    client = AnthropicMessagesClient(
        model=MODEL, api_key=MARKER, base_url=f"http://127.0.0.1:{free_port()}", max_retries=0
    )
    with pytest.raises(LLMConnectionError) as info:
        client.ask("x")
    assert MARKER not in repr(info.value)
    assert info.value.__cause__ is None
    assert info.value.__context__ is None


# --- 8. 口の形と既定値 ---


def test_satisfies_llm_client():
    client = AnthropicMessagesClient(model=MODEL, api_key=MARKER)
    assert isinstance(client, LLMClient)
    assert client.model_name == MODEL


def test_defaults_match_openai_client():
    assert anthropic_client.DEFAULT_TIMEOUT_SECONDS == DEFAULT_TIMEOUT_SECONDS
    assert anthropic_client.DEFAULT_MAX_RETRIES == DEFAULT_MAX_RETRIES
    client = AnthropicMessagesClient(model=MODEL, api_key=MARKER)
    assert client._timeout == DEFAULT_TIMEOUT_SECONDS
    assert client._max_retries == DEFAULT_MAX_RETRIES


def test_works_without_truststore(monkeypatch, server, waits):
    monkeypatch.setitem(sys.modules, "truststore", None)  # import truststore が ImportError になる
    assert make(server).ask("x") == "ok"
