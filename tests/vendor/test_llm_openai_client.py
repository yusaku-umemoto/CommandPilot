"""既定の接続の実装(OpenAI 互換)のテスト。通信しない。DriftPilot（73f3faf）の同名のテストからの写し。

写し元との違い(vendor.toml の local_changes と同じ):
- 比較の実行（run_compare）・DriftPilot の設定・pyproject の llm extra・CLI の比較を通す試験は写さない（DriftPilot だけの部分）
- run_compare を通していた試験は、接続の部品を直接呼ぶ形にして、キーが例外・ログに残らないことを確かめる
- openai の実物を使う検査は、openai が入っていなければ skip する（疑似の通信で、キーがどこにも出ないことを見る）
"""

import importlib
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from commandpilot.llm.clients import LLMClientUnavailable, LLMConnectionError, LLMResponseError
from commandpilot.llm.clients.openai_client import DEFAULT_BASE_URL, OpenAICompatibleClient

ROOT = Path(__file__).resolve().parents[2]
MARKER = "sk-MARKER-KEY-0123456789-a3f9"

# --- openai が無いとき ---


def test_without_openai_the_client_is_unavailable(monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", None)  # import openai が ImportError になる
    with pytest.raises(LLMClientUnavailable) as info:
        OpenAICompatibleClient(model="m", api_key=MARKER)
    assert MARKER not in str(info.value) and MARKER not in repr(info.value)
    assert "driftpilot" not in str(info.value).lower()  # DriftPilot の入れ方の案内は出さない


def test_clients_do_not_import_openai_at_import_time():
    """どの接続の部品も、openai が無くても読み込める(openai は client を作るときだけ読む)。"""
    code = (
        "import sys, pkgutil, importlib\n"
        "sys.modules['openai'] = None\n"
        "import commandpilot.llm.clients as pkg\n"
        "names = [m.name for m in pkgutil.walk_packages(pkg.__path__, 'commandpilot.llm.clients.')]\n"
        "for name in names:\n"
        "    importlib.import_module(name)\n"
        "assert sys.modules['openai'] is None\n"
        "print(len(names))\n"
    )
    full_env = dict(os.environ)
    full_env["PYTHONPATH"] = str(ROOT / "src")
    full_env["PYTHONUTF8"] = "1"
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=full_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert int(result.stdout.strip()) >= 10


# --- openai の実物と疑似の通信(openai が入っているときだけ) ---


@pytest.fixture
def mock_http():
    """openai の SDK が使う HTTP ライブラリの疑似の通信。handler を差し替えて応答を決める。"""
    openai = pytest.importorskip("openai")
    default = getattr(openai, "DefaultHttpxClient", None)
    if default is None:
        pytest.skip("openai.DefaultHttpxClient が無い版")
    # SDK が使う HTTP ライブラリ(httpx 系)を、SDK のクラスの親から引く
    httpx = importlib.import_module(default.__mro__[1].__module__.split(".")[0])
    seen = []

    def make(handler):
        def record(request):
            seen.append(request)
            return handler(request)

        return default(transport=httpx.MockTransport(record))

    return openai, httpx, make, seen


def _chat_ok(httpx):
    def handler(request):
        body = {
            "id": "c1",
            "object": "chat.completion",
            "created": 0,
            "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "回答です"}}],
        }
        return httpx.Response(200, json=body)

    return handler


def test_ask_sends_the_prompt_with_the_given_key_and_base_url(mock_http, monkeypatch):
    import json

    openai, httpx, make, seen = mock_http
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-openai-env")
    monkeypatch.setenv("OPENAI_BASE_URL", "http://wrong.invalid/v1")
    client = OpenAICompatibleClient(
        model="m", api_key=MARKER, base_url="http://127.0.0.1:9/v1", max_retries=0, http_client=make(_chat_ok(httpx))
    )
    assert client.ask("こんにちは") == "回答です"
    [request] = seen
    assert request.url.host == "127.0.0.1" and request.headers["authorization"] == f"Bearer {MARKER}"
    assert json.loads(request.content)["messages"] == [{"role": "user", "content": "こんにちは"}]
    assert MARKER not in repr(client)


def test_default_base_url_is_explicit(mock_http, monkeypatch):
    openai, httpx, make, seen = mock_http
    monkeypatch.setenv("OPENAI_BASE_URL", "http://wrong.invalid/v1")
    OpenAICompatibleClient(model="m", api_key=MARKER, max_retries=0, http_client=make(_chat_ok(httpx))).ask("x")
    assert str(seen[0].url).startswith(DEFAULT_BASE_URL)


def test_401_with_the_key_in_the_body_leaves_no_trace(mock_http, caplog):
    """認証エラーの応答本文にキーが載っても、例外にもエラーの文にもログにも残さない(掃除の関数が無い既定)。"""
    openai, httpx, make, _ = mock_http
    caplog.set_level(logging.DEBUG)

    def handler(request):
        return httpx.Response(401, json={"error": {"message": f"Incorrect API key provided: {MARKER}", "code": "invalid_api_key"}})

    client = OpenAICompatibleClient(model="m", api_key=MARKER, max_retries=0, http_client=make(handler))
    with pytest.raises(LLMResponseError) as info:
        client.ask("x")
    exc = info.value
    assert exc.status_code == 401 and MARKER not in str(exc) and MARKER not in repr(exc)
    assert exc.__cause__ is None and exc.__suppress_context__
    assert exc.api_error is None or exc.api_error.message is None  # 掃除の関数が無いので、エラーの文は出ない
    assert MARKER not in repr(exc.api_error) and MARKER not in caplog.text


def test_connection_failure_maps_to_connection_error(mock_http):
    openai, httpx, make, _ = mock_http

    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    client = OpenAICompatibleClient(model="m", api_key=MARKER, max_retries=0, http_client=make(handler))
    with pytest.raises(LLMConnectionError) as info:
        client.ask("x")
    assert MARKER not in str(info.value) and MARKER not in repr(info.value)


def test_success_logs_no_key(mock_http, caplog):
    openai, httpx, make, _ = mock_http
    caplog.set_level(logging.DEBUG)
    client = OpenAICompatibleClient(model="m", api_key=MARKER, max_retries=0, http_client=make(_chat_ok(httpx)))
    assert client.ask("x") == "回答です" and client.model_name == "m"
    assert MARKER not in caplog.text
