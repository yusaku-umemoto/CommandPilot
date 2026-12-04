"""127.0.0.1 に立てる偽の LLM のサーバー（テスト用）。外のネットワークには出ない。

届いた要求（メソッド・パス・ヘッダー・本文）を記録し、パスの終わりで形式を見分けて、成功の応答を返す。
``reply`` で、次の1回だけ決まった応答（エラーなど）を返せる。キー・文は架空の値。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

ANSWER_TEXT = "OK-FROM-FAKE-SERVER"
CUSTOM_PATH = "/custom/ask"  # custom-http-json の送り先の例（answer_path は result.text）


@dataclass(frozen=True)
class Received:
    method: str
    path: str
    headers: dict[str, str]  # 名前は小文字
    body: bytes

    @property
    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


def success_body(path: str) -> bytes:
    route = path.split("?", 1)[0]
    if route.endswith("/chat/completions"):
        data: Any = {
            "id": "c1",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": ANSWER_TEXT}}],
        }
    elif route.endswith("/responses"):
        content = [{"type": "output_text", "text": ANSWER_TEXT, "annotations": []}]
        data = {
            "id": "resp_1",
            "object": "response",
            "created_at": 0,
            "model": "m",
            "status": "completed",
            "output": [{"type": "message", "id": "msg_1", "role": "assistant", "status": "completed", "content": content}],
            "parallel_tool_calls": False,
            "tool_choice": "auto",
            "tools": [],
        }
    elif route.endswith("/messages"):
        data = {"content": [{"type": "text", "text": ANSWER_TEXT}]}
    else:
        data = {"result": {"text": ANSWER_TEXT}}
    return json.dumps(data).encode("utf-8")


def chat_body(text: str, *, finish: str = "stop", usage: tuple[int, int] | None = (10, 5)) -> dict[str, Any]:
    """chat.completions の応答（使用量・終わりの理由つき。usage が None なら使用量は付けない）。"""
    data: dict[str, Any] = {
        "id": "c1",
        "object": "chat.completion",
        "created": 0,
        "model": "m",
        "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": text}}],
    }
    if usage is not None:
        data["usage"] = {"prompt_tokens": usage[0], "completion_tokens": usage[1], "total_tokens": sum(usage)}
    return data


def responses_body(
    text: str, *, incomplete: str | None = None, usage: tuple[int, int] | None = (10, 5)
) -> dict[str, Any]:
    """responses の応答（incomplete に理由を渡すと、status が incomplete・incomplete_details.reason がその値）。"""
    content = [{"type": "output_text", "text": text, "annotations": []}]
    data: dict[str, Any] = {
        "id": "resp_1",
        "object": "response",
        "created_at": 0,
        "model": "m",
        "status": "completed" if incomplete is None else "incomplete",
        "output": [{"type": "message", "id": "msg_1", "role": "assistant", "status": "completed", "content": content}],
        "parallel_tool_calls": False,
        "tool_choice": "auto",
        "tools": [],
    }
    if incomplete is not None:
        data["incomplete_details"] = {"reason": incomplete}
    if usage is not None:
        data["usage"] = {"input_tokens": usage[0], "output_tokens": usage[1], "total_tokens": sum(usage)}
    return data


def anthropic_body(text: str, *, stop: str = "end_turn", usage: tuple[int, int] | None = (10, 5)) -> dict[str, Any]:
    """anthropic-messages の応答（stop_reason・usage つき）。"""
    data: dict[str, Any] = {"content": [{"type": "text", "text": text}], "stop_reason": stop}
    if usage is not None:
        data["usage"] = {"input_tokens": usage[0], "output_tokens": usage[1]}
    return data


class FakeLlmServer:
    def __init__(self) -> None:
        self.requests: list[Received] = []  # LLM へ送られた POST だけ（「LLM へは1回だけ送る」を確かめるテストが数える）
        self.get_requests: list[Received] = []  # GET（手元のサーバーの読める量 /props。REQ-62）は別に残す
        self.props: dict[str, Any] | None = None  # GET /props の答え。None なら 404
        self._queued: list[tuple[int, bytes, dict[str, str]]] = []
        self._responder: Callable[[str], str] | None = None
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                fake.requests.append(
                    Received(
                        self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, body
                    )
                )
                if fake._queued:
                    status, payload, headers = fake._queued.pop(0)
                elif fake._responder is not None:  # 届いた文（custom-http-json の input）から答えの文を作る
                    answer = fake._responder(json.loads(body.decode("utf-8")).get("input", ""))
                    status, payload, headers = 200, json.dumps({"result": {"text": answer}}).encode("utf-8"), {}
                else:
                    status, payload, headers = 200, success_body(self.path), {}
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self) -> None:  # noqa: N802
                fake.get_requests.append(
                    Received(self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, b"")
                )
                if self.path == "/props" and fake.props is not None:
                    status, payload = 200, json.dumps(fake.props).encode("utf-8")
                else:
                    status, payload = 404, b"{}"
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format, *args):  # noqa: A002 - 黙らせる
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, args=(0.05,), daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def reply(self, status: int, body: bytes | dict | str = b"{}", headers: dict[str, str] | None = None) -> None:
        """次の1回の応答を決める（順に並ぶ）。"""
        if isinstance(body, dict):
            body = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self._queued.append((status, body, headers or {}))

    def respond_with(self, responder: Callable[[str], str] | None) -> None:
        """届いた文（custom-http-json の input）を見て、答えの文を返す関数を決める（reply で順に並べた応答が先）。"""
        self._responder = responder

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)
