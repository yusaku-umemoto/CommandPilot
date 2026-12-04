"""既定の接続の実装(OpenAI 互換)と、`llm` extra が無いときの振る舞いのテスト。通信しない。

openai の実物を使う検査は、openai が入っていなければ skip する(疑似の通信で、キーがどこにも出ないことを見る)。
openai が無い状態は、sys.modules の差し替えと、別プロセスの両方で確かめる。
"""

import importlib
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from driftpilot.core import CompareRequest, SideInput, run_compare
from driftpilot.llm_analyzer import LLMClientUnavailable, LLMConnectionError, LLMResponseError, LlmRequest
from driftpilot.llm_analyzer.openai_client import DEFAULT_BASE_URL, OpenAICompatibleClient
from driftpilot.llm_settings import LlmSettings, build_request
from driftpilot.storage import to_plain

ROOT = Path(__file__).resolve().parents[1]
MARKER = "sk-MARKER-KEY-0123456789-a3f9"
BEFORE = "hostname r1\ninterface Gi1\n switchport access vlan 10\n"
AFTER = BEFORE.replace("vlan 10", "vlan 20")


def req() -> CompareRequest:
    return CompareRequest(SideInput(BEFORE, "b"), SideInput(AFTER, "a"))


# --- openai が無いとき ---


def test_without_openai_the_client_is_unavailable_and_compare_completes(monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", None)  # import openai が ImportError になる
    with pytest.raises(LLMClientUnavailable):
        OpenAICompatibleClient(model="m", api_key=MARKER)
    request = build_request(LlmSettings(model="m", api_key=MARKER))
    assert request.unavailable == "client_unavailable"
    outcome = run_compare(req(), llm=request)
    assert outcome.status == "difference" and outcome.llm.reason == "client_unavailable"


def test_driftpilot_does_not_import_openai_at_import_time():
    """llm extra を入れなくても、どのモジュールも読み込める(openai は client を作るときだけ読む)。"""
    code = (
        "import sys, pkgutil, importlib\n"
        "sys.modules['openai'] = None\n"
        "import driftpilot\n"
        "names = [m.name for m in pkgutil.walk_packages(driftpilot.__path__, 'driftpilot.') if not m.name.endswith('__main__')]\n"
        "for name in names:\n"
        "    importlib.import_module(name)\n"
        "assert sys.modules['openai'] is None\n"
        "print(len(names))\n"
    )
    result = _run_python(code)
    assert result.returncode == 0, result.stderr
    assert int(result.stdout.strip()) > 30


def test_cli_compare_with_llm_works_without_openai(tmp_path):
    """別プロセスで openai を消し、--llm を付けても比較が完走して理由が残ることを見る。"""
    home, work = tmp_path / "home", tmp_path / "work"
    work.mkdir()
    (work / "a.txt").write_text(BEFORE, encoding="utf-8")
    (work / "b.txt").write_text(AFTER, encoding="utf-8")
    code = (
        "import sys\n"
        "sys.modules['openai'] = None\n"
        "from driftpilot.llm_settings import user_config_path\n"
        "p = user_config_path()\n"
        "p.parent.mkdir(parents=True)\n"
        "p.write_text('[llm]\\nmodel = \"m\"\\n', encoding='utf-8')\n"
        "from driftpilot.cli import main\n"
        "sys.exit(main(['compare', 'a.txt', 'b.txt', '--llm', '--format', 'json']))\n"
    )
    env = {"HOME": str(home), "APPDATA": str(home / "AppData"), "XDG_CONFIG_HOME": str(home / ".config"), "DRIFTPILOT_LLM_API_KEY": MARKER}
    result = _run_python(code, cwd=work, env=env)
    assert result.returncode == 1, result.stderr
    data = json.loads(result.stdout)
    assert data["status"] == "difference" and data["llm"]["reason"] == "client_unavailable"
    assert MARKER not in result.stdout + result.stderr


def _run_python(code: str, *, cwd: Path | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    full_env = {k: v for k, v in os.environ.items() if k not in ("DRIFTPILOT_LLM_API_KEY",)}
    full_env["PYTHONPATH"] = str(ROOT / "src")
    full_env.update(env or {})
    # 子の文字コードを固定する。親も UTF-8 で読む(ADR-0023 決定4)
    full_env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=cwd or ROOT,
        env=full_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )


def test_pyproject_declares_the_llm_extra():
    import tomllib

    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extras = data["project"]["optional-dependencies"]
    assert [d for d in extras["llm"] if d.startswith("openai")]
    assert "keyring>=25.7,<26" in extras["llm"]  # API キーの OS の保管庫(REQ-34)
    assert not [d for d in data["project"]["dependencies"] if d.startswith("keyring")]  # 必須の依存にはしない
    assert not [d for d in data["project"]["dependencies"] if d.startswith(("openai", "langchain"))]
    assert not [d for group in extras.values() for d in group if d.startswith("langchain")]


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
    """認証エラーの応答本文にキーが載っても、例外にも結果にもログにも残さない。"""
    openai, httpx, make, _ = mock_http
    caplog.set_level(logging.DEBUG)

    def handler(request):
        return httpx.Response(401, json={"error": {"message": f"Incorrect API key provided: {MARKER}", "code": "invalid_api_key"}})

    client = OpenAICompatibleClient(model="m", api_key=MARKER, max_retries=0, http_client=make(handler))
    with pytest.raises(LLMResponseError) as info:
        client.ask("x")
    assert info.value.status_code == 401 and MARKER not in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__
    outcome = run_compare(req(), llm=LlmRequest(client=OpenAICompatibleClient(model="m", api_key=MARKER, max_retries=0, http_client=make(handler))))
    assert outcome.llm.reason == "api_error" and outcome.llm.detail["status_code"] == 401
    assert MARKER not in json.dumps(to_plain(outcome), ensure_ascii=False, default=str)
    assert MARKER not in caplog.text


def test_connection_failure_maps_to_connection_error(mock_http):
    openai, httpx, make, _ = mock_http

    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    client = OpenAICompatibleClient(model="m", api_key=MARKER, max_retries=0, http_client=make(handler))
    with pytest.raises(LLMConnectionError):
        client.ask("x")
    outcome = run_compare(req(), llm=LlmRequest(client=client))
    assert outcome.status == "difference" and outcome.llm.reason == "connection_error"


def test_success_through_core_logs_no_key(mock_http, caplog):
    openai, httpx, make, _ = mock_http
    caplog.set_level(logging.DEBUG)
    client = OpenAICompatibleClient(model="m", api_key=MARKER, max_retries=0, http_client=make(_chat_ok(httpx)))
    outcome = run_compare(req(), llm=LlmRequest(client=client))
    assert outcome.llm.status == "done" and outcome.llm.answer == "回答です" and outcome.llm.model == "m"
    assert MARKER not in caplog.text and MARKER not in json.dumps(to_plain(outcome), ensure_ascii=False, default=str)
