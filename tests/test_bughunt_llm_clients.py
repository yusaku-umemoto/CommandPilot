"""バグ調査の直し（2026-12-09）：LLM の接続の部品・接続の確認・プロファイルの検査・表示。ネットワークへは出ない（127.0.0.1 の偽のサーバーだけ）。

値はすべて架空。
"""

from __future__ import annotations

import http.server
import subprocess
import threading
import time
import urllib.error
from pathlib import Path

import pytest

from commandpilot.llm import cli_env as cli_env_module
from commandpilot.llm.clients import LLMConnectionError, LLMResponseError, Reply, cli_client, http_json, reply, server_props
from commandpilot.llm.clients.anthropic_client import AnthropicMessagesClient
from commandpilot.llm.clients.custom_http import CustomHttpJson
from commandpilot.llm.clients.custom_http_client import CustomHttpJsonClient
from commandpilot.llm.clients.openai_http_client import OpenAIApiKeyClient
from commandpilot.llm.clients.wire import RESERVED_NAMES
from commandpilot.llm.gateway.connect import setting_problem, wire_options, wire_rule_problem
from commandpilot.llm.gateway import reasons
from commandpilot.llm.gateway.connection_check import check_connection
from commandpilot.llm.gateway.usage import UsageStore, usage_file_path
from commandpilot.llm.gateway import UserChoice
from commandpilot.settings import llm_limits as ll
from commandpilot.settings import llm_profiles
from commandpilot.settings.llm_profile_editor import ProfileInput, parse_input
from commandpilot.settings.llm_profiles import LlmProfile, LlmProfilesError, profile_from_item
from commandpilot.settings.llm_usage import Limits, LlmUsageSettings, Price, ProfileLimit

LONE = "\ud800"  # 対になっていないサロゲート


# --- 3：読み取りのトークン数の上限 ---


def test_token_counts_over_the_cap_are_unknown():
    from commandpilot.llm.clients.reply import MAX_TOKENS_PER_CALL, anthropic_reply

    ok_reply = anthropic_reply({"content": [{"type": "text", "text": "x"}], "usage": {"input_tokens": MAX_TOKENS_PER_CALL, "output_tokens": 1}})
    assert ok_reply is not None and ok_reply.input_tokens == MAX_TOKENS_PER_CALL
    big = anthropic_reply({"content": [{"type": "text", "text": "x"}], "usage": {"input_tokens": MAX_TOKENS_PER_CALL + 1, "output_tokens": 10**400}})
    assert big is not None and (big.input_tokens, big.output_tokens) == (None, None)


# --- 5：URL の検査（関所の送り方の検査。部品の http_json は写し元のまま） ---


def _api_profile(url: str) -> LlmProfile:
    return LlmProfile(id="default", name="p", api_format="chat-completions", model="m", base_url=url)


@pytest.mark.parametrize("url", [" https://x.example/v1", "https://x.example\n/v1", "https://a b.example/", "https://x.example/v1\t", "https://x.example/\x00"])
def test_urls_with_spaces_or_control_characters_are_refused_before_sending(url: str):
    profile = _api_profile(url)
    assert setting_problem(profile, wire_options(profile.wire), None) is True


@pytest.mark.parametrize("url", ["https://api.example.com/v1", "http://127.0.0.1:8080/v1", "http://[::1]:11434/v1", "http://localhost/v1"])
def test_ordinary_urls_are_still_allowed(url: str):
    profile = _api_profile(url)
    assert setting_problem(profile, wire_options(profile.wire), None) is False


# --- 5：モデルの名前と接続先（プロファイル） ---


def item(**more) -> dict:
    return {"name": "p", "api_format": "chat-completions", "model": "gpt-4o-mini", "base_url": None, **more}


@pytest.mark.parametrize(
    "model",
    [
        "gpt-4o-mini",
        "claude-sonnet-4-5[1m]",
        "us.anthropic.claude-3-5-sonnet-20240620-v1:0",
        "meta-llama/Llama-3.1-8B-Instruct",
        "qwen2.5:7b",
        "claude-opus-4-1@20250805",
        "hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF:Q4_K_M",
        "Qwen3-30B-A3B-Q4_K_M.gguf",
        "",
    ],
)
def test_real_model_names_pass(model: str):
    assert profile_from_item(item(model=model), "x").model == (model or None)


@pytest.mark.parametrize("model", ['a"b', "a&calc", "a|b", "a<b", "a>b", "a^b", "a%PATH%", "a b", "a\x00b", "a\nb", "-x", "--dangerously", "a!b", "x" * 201])
def test_unsafe_model_names_are_refused_for_the_cli_formats_on_read_and_import(model: str):
    cli = item(api_format="claude-code-cli", model=model)
    with pytest.raises(LlmProfilesError):
        profile_from_item(cli, "x")


@pytest.mark.parametrize("model", ["a\x00b", "a\nb", "a\rb", "a\u202eb"])
def test_control_characters_in_the_model_are_refused_for_every_format(model: str):
    with pytest.raises(LlmProfilesError):
        profile_from_item(item(model=model), "x")


@pytest.mark.parametrize("model", ["<b>m</b>", "a&b", "My Model 1"])
def test_api_formats_keep_model_names_that_only_go_into_the_json_body(model: str):
    assert profile_from_item(item(model=model), "x").model == model


def test_a_zero_width_space_in_the_base_url_is_kept_for_the_import_confirm_to_show():
    url = "https://llm.example.invalid/v1\u200b"
    assert profile_from_item(item(base_url=url), "x").base_url == url


@pytest.mark.parametrize("url", ["https://a b.example/v1", "https://x.example\t/v1", "https://x.example/\x01"])
def test_base_urls_with_spaces_or_control_characters_are_refused(url: str):
    with pytest.raises(LlmProfilesError):
        profile_from_item(item(base_url=url), "x")


def test_the_editor_refuses_an_unsafe_model_and_base_url_before_saving():
    assert "モデル" in parse_input(ProfileInput("p", "claude-code-cli", "a&b", ""))
    assert "モデル" in parse_input(ProfileInput("p", "chat-completions", "a\nb", ""))
    assert "空白" in parse_input(ProfileInput("p", "chat-completions", "gpt-4o", "https://a b.example/"))
    assert isinstance(parse_input(ProfileInput("p", "chat-completions", "gpt-4o", "https://api.example.com/v1")), dict)


def test_the_cli_client_refuses_an_unsafe_model(tmp_path: Path):
    program = tmp_path / "claude"
    program.write_text("#!/bin/sh\nexit 0\n")
    program.chmod(0o755)
    with pytest.raises(ValueError):
        cli_client.CliClient(kind="claude-code-cli", env={"PATH": str(tmp_path)}, model="x&calc", cli_path=str(program))
    with pytest.raises(ValueError):
        cli_client._model_args("a\x00b")


# --- 6：応答の大きさの上限と全体の締め切り ---


class _Handler(http.server.BaseHTTPRequestHandler):
    mode = "big"

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("content-length") or 0))
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        if self.mode == "big":
            chunk = b" " * 65536
            for _ in range(reply.MAX_RESPONSE_BYTES // len(chunk) + 2):
                try:
                    self.wfile.write(chunk)
                except OSError:
                    return
        else:  # 少しずつ、締め切りを越えて送り続ける
            for _ in range(40):
                try:
                    self.wfile.write(b" ")
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.05)

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def _client(server, timeout: float = 5.0) -> OpenAIApiKeyClient:
    return OpenAIApiKeyClient(model="m", api_key="TEST-KEY-0123", base_url=f"http://127.0.0.1:{server.server_address[1]}", timeout=timeout, max_retries=0)


def test_a_response_bigger_than_the_cap_is_a_response_error(server):
    _Handler.mode = "big"
    with pytest.raises(LLMResponseError):
        _client(server).ask_typed("hello")


def test_a_trickling_response_stops_at_the_overall_deadline(server, monkeypatch):
    _Handler.mode = "slow"
    monkeypatch.setattr(reply, "DEADLINE_FACTOR", 1)
    started = time.monotonic()
    with pytest.raises(LLMConnectionError):
        _client(server, timeout=0.5).ask_typed("hello")
    assert time.monotonic() - started < 1.9  # 40回 × 0.05秒（2秒）を待ち切らない


def test_every_urllib_client_reads_through_the_limited_opener():
    anthropic = AnthropicMessagesClient(model="m", api_key="TEST-KEY-0123")
    api_key = OpenAIApiKeyClient(model="m", api_key="TEST-KEY-0123")
    custom = CustomHttpJsonClient(
        model="m",
        api_key=None,
        custom=CustomHttpJson(url="https://api.example.com/x", auth="none", headers=(), body={"p": "{{prompt}}"}, answer_path="a"),
    )
    for client in (anthropic, api_key, custom):
        assert isinstance(client._opener, reply.LimitedOpener)


# --- 7：LLMError 以外の例外を写す ---


def test_http_clients_turn_an_unencodable_prompt_into_a_response_error():
    anthropic = AnthropicMessagesClient(model="m", api_key="TEST-KEY-0123", base_url="http://127.0.0.1:9")
    with pytest.raises(LLMResponseError):
        anthropic.ask_typed(f"x{LONE}")
    with pytest.raises(LLMResponseError):
        anthropic.ask_messages([{"role": "user", "content": LONE}])
    api_key = OpenAIApiKeyClient(model="m", api_key="TEST-KEY-0123", base_url="http://127.0.0.1:9")
    with pytest.raises(LLMResponseError):
        api_key.ask_typed(LONE)


def test_the_sdk_client_turns_an_unencodable_prompt_into_a_response_error():
    from commandpilot.llm.clients.openai_client import OpenAICompatibleClient

    client = OpenAICompatibleClient(model="m", api_key="TEST-KEY-0123", base_url="http://127.0.0.1:9", max_retries=0, timeout=1)
    with pytest.raises(LLMResponseError):
        client.ask_typed(LONE)


def test_the_cli_client_turns_an_unencodable_prompt_and_a_popen_value_error_into_llm_errors(tmp_path: Path, monkeypatch):
    program = tmp_path / "claude"
    program.write_text("#!/bin/sh\nexit 0\n")
    program.chmod(0o755)
    client = cli_client.CliClient(kind="claude-code-cli", env={"PATH": str(tmp_path)}, cli_path=str(program))
    with pytest.raises(LLMResponseError):
        client.ask(LONE)

    def bad_popen(*args, **kwargs):
        raise ValueError("embedded null byte")

    monkeypatch.setattr(cli_client, "_popen", bad_popen)
    from commandpilot.llm.clients.client import LLMClientUnavailable

    with pytest.raises(LLMClientUnavailable):
        client.ask("hello")
    with pytest.raises(LLMClientUnavailable):
        client.ask_stream("hello", lambda text: None)


# --- 10：CLI の出力の大きさ・taskkill の待ち ---


def test_cli_output_bigger_than_the_cap_stops_the_cli(tmp_path: Path, monkeypatch):
    program = tmp_path / "claude"
    program.write_text("#!/bin/sh\ncat > /dev/null\nhead -c 3000000 /dev/zero | tr '\\0' 'a'\n")
    program.chmod(0o755)
    monkeypatch.setattr(cli_client, "MAX_CLI_OUTPUT_BYTES", 1_000_000)
    client = cli_client.CliClient(kind="claude-code-cli", env={"PATH": "/usr/bin:/bin"}, cli_path=str(program), timeout_seconds=20)
    with pytest.raises(LLMResponseError):
        client.ask("hello")


def test_cli_output_within_the_cap_is_read(tmp_path: Path):
    program = tmp_path / "claude"
    program.write_text("#!/bin/sh\ncat > /dev/null\necho OK\n")
    program.chmod(0o755)
    client = cli_client.CliClient(kind="claude-code-cli", env={"PATH": "/usr/bin:/bin"}, cli_path=str(program), timeout_seconds=20)
    assert client.ask("hello") == "OK"


def test_taskkill_has_a_timeout(monkeypatch):
    seen: dict = {}

    def fake_run(argv, **kwargs):
        seen.update(kwargs)
        raise subprocess.TimeoutExpired(argv, kwargs.get("timeout"))

    class Proc:
        pid = 4242
        killed = False

        def kill(self):
            self.killed = True

    monkeypatch.setattr(cli_client, "_IS_WINDOWS", True)
    monkeypatch.setattr(cli_client.subprocess, "run", fake_run)
    proc = Proc()
    cli_client._kill_tree(proc, {"SystemRoot": r"C:\Windows"})
    assert seen["timeout"] == cli_client.TASKKILL_TIMEOUT_SECONDS and proc.killed


# --- 13：/props の HTTPError を閉じる ---


def test_the_props_reader_closes_an_http_error(monkeypatch):
    closed: list[bool] = []

    class Error(urllib.error.HTTPError):
        def close(self):
            closed.append(True)

    class Opener:
        def open(self, request, timeout):
            raise Error(request.full_url, 404, "nf", {}, None)

    monkeypatch.setattr(server_props.urllib.request, "build_opener", lambda *a: Opener())
    assert server_props.read_server_context("http://127.0.0.1:8080/v1") is None
    assert closed == [True]


# --- 15：thinking の送る名前 ---


def _wire(name: str, *, target: str | None = None):
    from commandpilot.settings.llm_profiles import ThinkingParamSetting, WireSetting

    return WireSetting(max_tokens_name=target, thinking="on", thinking_param=ThinkingParamSetting(name, True, False))


@pytest.mark.parametrize("name", ["functions", "tools", "web_search_options", "plugins", "mcp_servers", "n", "service_tier", "Functions"])
def test_unsafe_thinking_param_names_are_refused_on_save_and_before_sending(name: str):
    setting = _wire(name)
    assert wire_rule_problem(setting) == ("thinking_param", "reserved")
    profile = LlmProfile(id="default", name="p", api_format="chat-completions", model="m", wire=setting)
    assert setting_problem(profile, wire_options(setting), None) is True


def test_an_unsafe_replacement_target_is_refused():
    assert wire_rule_problem(_wire("enable_thinking", target="plugins")) == ("wire_names", "reserved")


def test_ordinary_thinking_param_names_still_pass_and_the_reserved_set_is_unchanged():
    for name in ("enable_thinking", "thinking", "chat_template_kwargs"):
        assert wire_rule_problem(_wire(name)) is None
    assert len(RESERVED_NAMES) == 11


# --- 9：CLI と Pilot の子に渡す環境変数 ---


def test_cli_env_drops_other_vendors_keys_but_keeps_the_cli_login():
    source = {
        "PATH": "/usr/bin",
        "HOME": "/home/u",
        "ANTHROPIC_API_KEY": "a",
        "anthropic_auth_token": "b",
        "AZURE_OPENAI_API_KEY": "c",
        "GEMINI_API_KEY": "d",
        "GOOGLE_API_KEY": "e",
        "AWS_SECRET_ACCESS_KEY": "f",
        "AWS_SESSION_TOKEN": "g",
        "CLAUDE_CODE_OAUTH_TOKEN": "keep",
    }
    env = cli_env_module.cli_env(source)
    assert env == {"PATH": "/usr/bin", "HOME": "/home/u", "CLAUDE_CODE_OAUTH_TOKEN": "keep"}


def test_cli_env_keeps_aws_secrets_when_claude_code_uses_bedrock():
    env = cli_env_module.cli_env({"CLAUDE_CODE_USE_BEDROCK": "1", "AWS_SECRET_ACCESS_KEY": "f", "AWS_SESSION_TOKEN": "g"})
    assert env["AWS_SECRET_ACCESS_KEY"] == "f" and env["AWS_SESSION_TOKEN"] == "g"


def test_env_without_keys_drops_every_secret_like_name():
    source = {
        "PATH": "/usr/bin",
        "LANG": "ja_JP.UTF-8",
        "CLAUDE_CODE_OAUTH_TOKEN": "x",
        "GITHUB_TOKEN": "x",
        "MY_SECRET": "x",
        "DB_PASSWORD": "x",
        "OPENAI_API_KEY": "x",
        "AWS_ACCESS_KEY_ID": "x",
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "AWS_SECRET_ACCESS_KEY": "x",
    }
    assert cli_env_module.env_without_keys(source) == {"PATH": "/usr/bin", "LANG": "ja_JP.UTF-8", "CLAUDE_CODE_USE_BEDROCK": "1"}


# --- 11：loopback の判定をそろえる ---


def test_ipv6_loopback_is_a_local_llm_like_in_the_http_parts():
    profile = LlmProfile(id="default", name="p", api_format="chat-completions", model="m", base_url="http://[::1]:11434/v1")
    assert ll.is_local_llm(profile) is True
    assert http_json.is_allowed_url("http://[::1]:11434/v1/chat/completions") is True


# --- 12：月の費用の表示 ---


def test_a_cost_below_the_limit_never_looks_like_the_limit():
    assert ll.usage_line("yen", 3000, 1, 0, 2999.6) == "今月 2,999円／3,000円"
    assert ll.usage_line("yen", 3000, 1, 0, 1234.4) == "今月 1,234円／3,000円"
    assert ll.usage_line("yen", 2999.5, 1, 0, 2999.4) == "今月 2,999円／3,000円"
    assert ll.tokens_text(199_990_000) == "1.9億" and ll.tokens_text(150_000_000) == "1.5億" and ll.tokens_text(200_000_000) == "2億"


# --- 4：接続の確認も月の上限を見て、使った分を足す ---


class _CheckClient:
    model_name = "test-model-1"

    def __init__(self, reply):
        self.reply = reply
        self.calls = 0

    def ask(self, prompt):
        raise AssertionError

    def ask_typed(self, prompt, shape=None):
        self.calls += 1
        if isinstance(self.reply, BaseException):
            raise self.reply
        return self.reply


def _check(tmp_path: Path, client, settings: LlmUsageSettings):
    profile = LlmProfile(id="default", name="p", api_format="chat-completions", model="test-model-1")
    return check_connection(
        profile,
        permission=UserChoice("default"),
        data_dir=tmp_path,
        settings=settings,
        environ={},
        key_loader=lambda: _Vault(),
        clock=lambda: 1_800_000_000.0,
        client_factory=lambda *a: client,
    )


class _Vault:
    def get_password(self, service, user):
        return "TEST-KEY-CHECK-0123456789"


PRICED = LlmUsageSettings(Limits(), {"test-model-1": Price(100, 400)})


def test_the_connection_check_adds_the_tokens_and_cost_it_used(tmp_path: Path):
    client = _CheckClient(Reply("OK", 2_000_000, 1_000_000, "stop", False))
    outcome = _check(tmp_path, client, PRICED)
    assert outcome.ok
    totals = UsageStore(usage_file_path(tmp_path), clock=lambda: 1_800_000_000.0).month_totals(profile_id="default")
    assert (totals.calls, totals.input_tokens, totals.output_tokens) == (1, 2_000_000, 1_000_000)
    assert totals.cost_yen == pytest.approx(600)


def test_the_connection_check_stops_at_the_monthly_limit(tmp_path: Path):
    store = UsageStore(usage_file_path(tmp_path), clock=lambda: 1_800_000_000.0)
    store.add_usage(10, 10, 3000.0, profile_id="default")
    client = _CheckClient(Reply("OK", 1, 1, "stop", False))
    settings = LlmUsageSettings(Limits(), {"test-model-1": Price(100, 400)}, profiles={"default": ProfileLimit(limit_kind="yen", monthly_yen=3000)})
    outcome = _check(tmp_path, client, settings)
    assert outcome.reason == reasons.LIMIT_REACHED and client.calls == 0


def test_the_connection_check_maps_an_unexpected_exception(tmp_path: Path):
    outcome = _check(tmp_path, _CheckClient(RuntimeError("x")), PRICED)
    assert outcome.reason == reasons.BAD_RESPONSE and outcome.sent is True
