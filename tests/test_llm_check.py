"""``commandpilot-cli llm check``。偽のサーバー（127.0.0.1）・偽の CLI・偽の保管庫だけを使う。実機・実際の LLM には触れない。

終了コード：0 つながった／1 送ったが失敗した／2 送らなかった（プロファイルやキーが無いなど）。
送る文は固定の1行だけ。結果と標準出力・標準エラーに、キー・接続先・応答の中身・API のエラーの文を出さない。
"""

from __future__ import annotations

import io
import json
import socket
from pathlib import Path

import pytest

from commandpilot import __version__
from commandpilot.cli import main as cli_main
from commandpilot.cli.main import main
from commandpilot.llm import check as llm_check
from commandpilot.llm.check import CheckResult, ProfileInfo
from commandpilot.llm.clients.wire import DEFAULT_WIRE
from commandpilot.llm.gateway import CONNECTION_CHECK_PROMPT, CUSTOM_COST_NOTICE, build_client
from commandpilot.llm.gateway import connection_check as gateway_connection_check
from commandpilot.settings import llm_keys
from commandpilot.settings.llm_profiles import LlmProfile
from commandpilot.settings.paths import ENV_DATA
from tests.fake_llm_server import ANSWER_TEXT, CUSTOM_PATH
from tests.test_llm_keys import MemoryKeyring

KEY = "TEST-KEY-CHECK-0123456789-c3"
MODEL = "test-model-1"
OUTPUT_MARKER = "CLI-OUTPUT-MARKER-77aa"
CLI_ID = "11111111111111111111111111111111"
LAB_ID = "22222222222222222222222222222222"


# --- 部品 ---


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "root"


@pytest.fixture
def vault(monkeypatch) -> MemoryKeyring:
    """偽の保管庫。default のプロファイルのキーが入っている。"""
    keyring = MemoryKeyring({("CommandPilot/LLM/default/APIKey", "api_key"): KEY})
    monkeypatch.setattr(llm_keys, "_load_keyring", lambda: keyring)
    return keyring


def write_profiles(root: Path, *profiles: dict, active: str = "default") -> Path:
    path = root / "llm-profiles.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"schema_version": 1, "active": active, "profiles": list(profiles)}
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def item(api_format: str, server=None, **more) -> dict:
    """プロファイル1件。server があれば、その URL に向ける。"""
    base = {"id": "default", "name": "既定", "api_format": api_format, "model": MODEL, "base_url": None}
    if api_format in ("chat-completions", "responses"):
        base["base_url"] = f"{server.url}/v1" if server else None
    elif api_format == "anthropic-messages":
        base["base_url"] = server.url if server else None
    elif api_format == "custom-http-json":
        base["custom"] = {
            "url": f"{server.url}{CUSTOM_PATH}" if server else "https://example.invalid/ask",
            "auth": "bearer",
            "headers": {},
            "body": {"model": "{{model}}", "input": "{{prompt}}"},
            "answer_path": "result.text",
        }
    return {**base, **more}


# 形式ごとのプロファイル（openai の SDK を使う bearer の2つは、openai が入っていないと失敗して見える）
HTTP_CASES = {
    "chat-completions-bearer": lambda s: item("chat-completions", s),
    "chat-completions-api-key": lambda s: item("chat-completions", s, auth_header="api-key"),
    "responses-bearer": lambda s: item("responses", s),
    "responses-api-key": lambda s: item("responses", s, auth_header="api-key"),
    "anthropic-messages": lambda s: item("anthropic-messages", s),
    "custom-http-json": lambda s: item("custom-http-json", s),
}
# openai を使わない形式（openai が入っていなくても流れる）
NO_SDK_CASES = ["chat-completions-api-key", "responses-api-key", "anthropic-messages", "custom-http-json"]


def sent_prompt(request) -> str:
    body = request.json
    if "messages" in body:
        return body["messages"][0]["content"]
    return body["input"]


def run(argv: list[str], root: Path, *, environ: dict[str, str] | None = None):
    out, err = io.StringIO(), io.StringIO()
    env = {ENV_DATA: str(root), **(environ or {})}
    code = main(argv, environ=env, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def assert_clean(out: str, err: str, server=None) -> None:
    """標準出力・標準エラーに、キー・応答の中身・API のエラーの文・接続先が無い。"""
    text = out + err
    for secret in (KEY, ANSWER_TEXT, "bad-key-message", OUTPUT_MARKER):
        assert secret not in text
    if server is not None:
        # 「:ポート番号」だけで見ると、偽のサーバーがたまたま 60000 番のとき "max_input_chars":60000 に当たる
        port = server.url.rsplit(":", 1)[1]
        assert server.url not in text and f"127.0.0.1:{port}" not in text and f"localhost:{port}" not in text


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# --- 送る文 ---


def test_the_prompt_is_the_fixed_driftpilot_line():
    # DriftPilot（73f3faf）connection_check.py の CONNECTION_CHECK_PROMPT と一字一句同じ
    assert CONNECTION_CHECK_PROMPT == "This is a connection test. Reply with the single word OK."


def test_the_gateway_entry_sends_only_the_fixed_prompt():
    """送る文の入口は関所の llm check 用の入口の1つだけ。ask に渡す値は、固定の1行に伏せ字を当てたものだけ。"""
    import re

    source = Path(gateway_connection_check.__file__).read_text(encoding="utf-8")
    # REQ-62：応答のトークン数を見るため、送る口は ask_typed（型なし）。応答の文は残さない
    assert re.findall(r"\.ask_typed\(([^)]*)\)", source) == ["sent_text, None"]
    assert re.findall(r"\.ask\(([^)]*)\)", source) == []
    assert re.findall(r"sent_text = (.*)", source) == ["mask_text(CONNECTION_CHECK_PROMPT, secrets).text"]
    assert "ask_stream" not in source


def test_check_module_does_not_import_the_clients_and_sends_nothing_itself():
    """llm/check.py は接続の部品を import せず、自分では何も送らない（ADR-0004。関所の入口を呼ぶだけ）。"""
    source = Path(llm_check.__file__).read_text(encoding="utf-8")
    assert "llm.clients" not in source and ".ask(" not in source and "CliClient" not in source
    assert "check_connection(" in source


# --- 0：つながった ---


@pytest.mark.parametrize("case", NO_SDK_CASES)
def test_connected_exits_0_and_sends_the_prompt_once(case, root, vault, llm_server):
    write_profiles(root, HTTP_CASES[case](llm_server))
    code, out, err = run(["llm", "check"], root)
    assert code == 0, (out, err)
    [request] = llm_server.requests  # 1回だけ
    assert sent_prompt(request) == CONNECTION_CHECK_PROMPT
    assert vault.calls == [("CommandPilot/LLM/default/APIKey", "api_key")]
    assert "OK" in out
    # 料金を数えない接続（custom-http-json）だけ、標準エラーに知らせが出る
    assert err.strip() == (CUSTOM_COST_NOTICE if case == "custom-http-json" else "")
    assert_clean(out, err, llm_server)


@pytest.mark.parametrize("case", ["chat-completions-bearer", "responses-bearer"])
def test_connected_exits_0_with_the_sdk(case, root, vault, llm_server):
    write_profiles(root, HTTP_CASES[case](llm_server))
    code, out, err = run(["llm", "check"], root)
    assert code == 0, (out, err)
    [request] = llm_server.requests
    assert sent_prompt(request) == CONNECTION_CHECK_PROMPT
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert_clean(out, err, llm_server)


def test_custom_http_json_without_auth_does_not_read_the_vault(root, vault, llm_server):
    profile = item("custom-http-json", llm_server)
    profile["custom"]["auth"] = "none"
    write_profiles(root, profile)
    code, out, err = run(["llm", "check"], root)
    assert code == 0, (out, err)
    assert vault.calls == []
    assert not {"authorization", "api-key", "x-api-key"} & set(llm_server.requests[0].headers)


def test_the_active_profile_is_used_and_profile_option_picks_another(root, vault, llm_server):
    other = item("anthropic-messages", llm_server, id=LAB_ID, name="Lab")
    vault.store[(f"CommandPilot/LLM/{LAB_ID}/APIKey", "api_key")] = "TEST-KEY-LAB-0123456789"
    write_profiles(root, item("chat-completions", llm_server, auth_header="api-key"), other, active="default")
    assert run(["llm", "check"], root)[0] == 0
    assert llm_server.requests[-1].path == "/v1/chat/completions"
    assert run(["llm", "check", "--profile", LAB_ID], root)[0] == 0
    assert llm_server.requests[-1].path == "/v1/messages"
    assert llm_server.requests[-1].headers["x-api-key"] == "TEST-KEY-LAB-0123456789"


# --- 1：送ったが失敗した（送り直さない） ---


@pytest.mark.parametrize("status", [500, 502, 503, 529])
def test_server_error_exits_1_without_retrying(status, root, vault, llm_server):
    llm_server.reply(status, {"error": {"message": "bad-key-message"}})
    llm_server.reply(200)  # 送り直したら、これが使われてしまう
    write_profiles(root, item("anthropic-messages", llm_server))
    code, out, err = run(["llm", "check", "--json"], root)
    assert code == 1
    assert len(llm_server.requests) == 1
    data = json.loads(out)
    assert (data["ok"], data["sent"], data["reason"], data["status_code"]) == (False, True, "api_error", status)
    assert_clean(out, err, llm_server)


@pytest.mark.parametrize("case", NO_SDK_CASES)
def test_401_exits_1_and_shows_the_status_code_only(case, root, vault, llm_server):
    llm_server.reply(401, {"error": {"message": f"bad-key-message {KEY}", "code": "invalid_api_key"}})
    write_profiles(root, HTTP_CASES[case](llm_server))
    code, out, err = run(["llm", "check"], root)
    assert code == 1
    assert "401" in out and len(llm_server.requests) == 1
    assert "送りましたが失敗しました" in err
    assert_clean(out, err, llm_server)


def test_401_with_the_sdk_exits_1(root, vault, llm_server):
    llm_server.reply(401, {"error": {"message": f"bad-key-message {KEY}", "code": "invalid_api_key"}})
    write_profiles(root, item("chat-completions", llm_server))
    code, out, err = run(["llm", "check"], root)
    assert code == 1 and "401" in out
    assert_clean(out, err, llm_server)


@pytest.mark.parametrize("status", [307, 308])
@pytest.mark.parametrize("case", list(HTTP_CASES))
def test_a_redirect_exits_1_and_the_prompt_is_sent_once(case, status, root, vault, llm_server):
    """転送の応答（307・308）には従わない。POST は1回だけで、転送先へ送り直さず、終了コードは 1。"""
    llm_server.reply(status, b"", {"Location": f"{llm_server.url}/redirected"})
    write_profiles(root, HTTP_CASES[case](llm_server))
    code, out, err = run(["llm", "check", "--json"], root)
    assert code == 1, (out, err)
    assert len(llm_server.requests) == 1
    data = json.loads(out)
    assert (data["ok"], data["sent"], data["reason"], data["status_code"]) == (False, True, "api_error", status)
    assert_clean(out, err, llm_server)


def test_429_shows_the_wait_seconds(root, vault, llm_server):
    llm_server.reply(429, {"error": {"message": "bad-key-message"}}, {"retry-after": "30"})
    write_profiles(root, item("anthropic-messages", llm_server))
    code, out, err = run(["llm", "check", "--json"], root)
    assert code == 1 and len(llm_server.requests) == 1
    data = json.loads(out)
    assert (data["status_code"], data["retry_after"]) == (429, 30)
    assert_clean(out, err, llm_server)


def test_cannot_connect_exits_1(root, vault):
    port = free_port()  # 閉じた番号
    profile = item("anthropic-messages")
    profile["base_url"] = f"http://127.0.0.1:{port}"
    write_profiles(root, profile)
    code, out, err = run(["llm", "check", "--json"], root)
    assert code == 1
    data = json.loads(out)
    assert (data["sent"], data["reason"], data["status_code"]) == (True, "connection_error", None)
    assert f"{port}" not in out + err


def test_empty_answer_exits_1(root, vault, llm_server):
    llm_server.reply(200, {"content": [{"type": "text", "text": ""}]})
    write_profiles(root, item("anthropic-messages", llm_server))
    code, out, err = run(["llm", "check", "--json"], root)
    assert code == 1 and json.loads(out)["reason"] == "empty_answer"


def test_a_malformed_answer_exits_1(root, vault, llm_server):
    llm_server.reply(200, {"unexpected": True})
    write_profiles(root, item("anthropic-messages", llm_server))
    code, out, _ = run(["llm", "check", "--json"], root)
    assert code == 1 and json.loads(out)["reason"] == "bad_response"


# --- 2：送らなかった ---


def not_sent(root: Path, *, reason: str, argv: tuple[str, ...] = ("llm", "check"), environ=None, server=None):
    code, out, err = run([*argv, "--json"], root, environ=environ)
    assert code == 2, (out, err)
    data = json.loads(out)
    assert (data["ok"], data["sent"], data["reason"]) == (False, False, reason)
    assert "送りませんでした" in err
    assert_clean(out, err, server)
    if server is not None:
        assert server.requests == []  # 1回も送っていない
    return data


def test_no_profiles_file_exits_2(root, vault):
    data = not_sent(root, reason="profiles_missing")
    assert data["profile"] is None


def test_unreadable_profiles_file_exits_2_and_says_where(root, vault):
    root.mkdir(parents=True)
    (root / "llm-profiles.json").write_text("{ not json " + KEY, encoding="utf-8")
    code, out, err = run(["llm", "check", "--json"], root)
    assert code == 2 and json.loads(out)["reason"] == "profiles_invalid"
    assert "llm-profiles.json" in err and "JSON" in err
    assert_clean(out, err)


def test_unknown_api_format_exits_2(root, vault):
    write_profiles(root, item("grpc"))
    not_sent(root, reason="profiles_invalid")


def test_unknown_profile_id_exits_2(root, vault, llm_server):
    write_profiles(root, item("anthropic-messages", llm_server))
    not_sent(root, reason="profile_not_found", argv=("llm", "check", "--profile", LAB_ID), server=llm_server)


def test_missing_key_exits_2(root, monkeypatch, llm_server):
    keyring = MemoryKeyring()  # 保管庫は使えるが、キーが入っていない
    monkeypatch.setattr(llm_keys, "_load_keyring", lambda: keyring)
    write_profiles(root, item("anthropic-messages", llm_server))
    data = not_sent(root, reason="key_missing", server=llm_server)
    assert data["profile"]["id"] == "default"


def test_empty_key_exits_2(root, vault, llm_server):
    vault.store[("CommandPilot/LLM/default/APIKey", "api_key")] = ""
    write_profiles(root, item("anthropic-messages", llm_server))
    not_sent(root, reason="key_missing", server=llm_server)


def test_vault_unavailable_exits_2(root, monkeypatch, llm_server):
    def broken():
        raise ImportError("no keyring")

    monkeypatch.setattr(llm_keys, "_load_keyring", broken)
    write_profiles(root, item("anthropic-messages", llm_server))
    not_sent(root, reason="key_vault_unavailable", server=llm_server)


def test_key_with_a_newline_exits_2_without_sending(root, vault, llm_server):
    vault.store[("CommandPilot/LLM/default/APIKey", "api_key")] = f"{KEY}\n"
    write_profiles(root, item("anthropic-messages", llm_server))
    not_sent(root, reason="key_invalid", server=llm_server)


@pytest.mark.parametrize("api_format", ["chat-completions", "responses", "anthropic-messages"])
def test_missing_model_exits_2(api_format, root, vault, llm_server):
    write_profiles(root, item(api_format, llm_server, model=""))
    data = not_sent(root, reason="model_missing", server=llm_server)
    assert data["profile"]["model"] is None


def test_missing_model_for_custom_http_json_exits_2(root, vault, llm_server):
    write_profiles(root, item("custom-http-json", llm_server, model=""))
    not_sent(root, reason="model_missing", server=llm_server)


SETTING_CASES = {
    "plain http to a non-loopback host": lambda s: item("anthropic-messages", s, base_url="http://example.invalid"),
    "reserved name for the token limit": lambda s: item(
        "chat-completions", s, auth_header="api-key", max_output_tokens=10, wire_names={"max_output_tokens": "model"}
    ),
    "key-like query name": lambda s: item("chat-completions", s, auth_header="api-key", query={"api_key": "x"}),
    "thinking name that overwrites the limit": lambda s: item(
        "chat-completions", s, thinking_param={"name": "max_tokens", "on": 1, "off": 0}
    ),
    "custom with a key-like header": lambda s: {
        **item("custom-http-json", s),
        "custom": {**item("custom-http-json", s)["custom"], "headers": {"x-secret": "v"}},
    },
    "custom without the prompt mark": lambda s: {
        **item("custom-http-json", s),
        "custom": {**item("custom-http-json", s)["custom"], "body": {"model": "{{model}}"}},
    },
    "custom with a plain http url": lambda s: {
        **item("custom-http-json", s),
        "custom": {**item("custom-http-json", s)["custom"], "url": "http://example.invalid/ask"},
    },
}


@pytest.mark.parametrize("name", list(SETTING_CASES))
def test_a_rule_breaking_setting_exits_2_without_sending(name, root, vault, llm_server):
    write_profiles(root, SETTING_CASES[name](llm_server))
    not_sent(root, reason="setting_invalid", server=llm_server)
    assert vault.calls == []  # キーを読む前に断る


def test_env_suffix_is_accepted_but_the_environment_is_never_read(root, monkeypatch, llm_server):
    keyring = MemoryKeyring()
    monkeypatch.setattr(llm_keys, "_load_keyring", lambda: keyring)
    profile = item("anthropic-messages", llm_server, env_suffix="LAB")
    write_profiles(root, profile)
    environ = {
        "DRIFTPILOT_LLM_API_KEY_LAB": KEY,
        "DRIFTPILOT_LLM_API_KEY": KEY,
        "OPENAI_API_KEY": KEY,
        "ANTHROPIC_API_KEY": KEY,
        "COMMANDPILOT_LLM_API_KEY_LAB": KEY,
    }
    data = not_sent(root, reason="key_missing", environ=environ, server=llm_server)
    assert data["profile"]["id"] == "default"
    assert keyring.calls == [("CommandPilot/LLM/default/APIKey", "api_key")]  # 保管庫だけを見た


def test_env_suffix_with_the_key_in_the_vault_still_sends_the_vault_key(root, vault, llm_server):
    write_profiles(root, item("anthropic-messages", llm_server, env_suffix="LAB"))
    code, out, err = run(["llm", "check"], root, environ={"DRIFTPILOT_LLM_API_KEY_LAB": "TEST-KEY-FROM-ENV-999"})
    assert code == 0, (out, err)
    assert llm_server.requests[0].headers["x-api-key"] == KEY


# --- 偽の CLI（Claude Code・Codex）。キーは読まず、道具を止めて呼ぶ ---


def cli_item(kind: str, fake_cli, **more) -> dict:
    return {
        "id": "default",
        "name": "CLI",
        "api_format": kind,
        "model": "",
        "base_url": None,
        "cli_path": str(fake_cli.path),
        **more,
    }


def cli_answer(fake_cli, kind: str, text: str = "OK") -> None:
    if kind == "codex-cli":
        fake_cli.set(answer_file=text, stdout=f"progress {OUTPUT_MARKER}")
    else:
        fake_cli.set(stdout=text, stderr=OUTPUT_MARKER)


@pytest.mark.parametrize("kind", ["codex-cli", "claude-code-cli"])
def test_cli_formats_exit_0_without_reading_the_vault(kind, root, vault, fake_cli):
    cli_answer(fake_cli, kind)
    write_profiles(root, cli_item(kind, fake_cli))
    environ = {"OPENAI_API_KEY": KEY, "ANTHROPIC_API_KEY": KEY, "DRIFTPILOT_LLM_API_KEY_LAB": KEY}
    code, out, err = run(["llm", "check"], root, environ=environ)
    assert code == 0, (out, err)
    assert vault.calls == []  # 保管庫を読まない
    record = fake_cli.record()
    assert record["stdin"] == CONNECTION_CHECK_PROMPT
    assert record["keys"] == []  # キーの環境変数は CLI に渡らない
    assert_clean(out, err)


def test_claude_is_called_with_the_tools_stopped(root, vault, fake_cli):
    cli_answer(fake_cli, "claude-code-cli")
    write_profiles(root, cli_item("claude-code-cli", fake_cli))
    assert run(["llm", "check"], root)[0] == 0
    args = fake_cli.record()["args"]
    assert args[args.index("--tools") + 1] == "" and "--safe-mode" in args


def test_codex_is_called_with_the_sandbox_and_shell_stopped(root, vault, fake_cli):
    cli_answer(fake_cli, "codex-cli")
    write_profiles(root, cli_item("codex-cli", fake_cli))
    assert run(["llm", "check"], root)[0] == 0
    args = fake_cli.record()["args"]
    assert args[args.index("--sandbox") + 1] == "read-only"
    assert args[args.index("--disable") + 1] == "shell_tool" and "--ignore-user-config" in args


def test_cli_effort_is_passed_to_the_cli(root, vault, fake_cli):
    cli_answer(fake_cli, "claude-code-cli")
    write_profiles(root, cli_item("claude-code-cli", fake_cli, cli_effort="high", model="cli-model-1"))
    assert run(["llm", "check"], root)[0] == 0
    args = fake_cli.record()["args"]
    assert args[args.index("--effort") + 1] == "high" and args[args.index("--model") + 1] == "cli-model-1"


@pytest.mark.parametrize("kind", ["codex-cli", "claude-code-cli"])
def test_cli_failing_exits_1_and_hides_its_output(kind, root, vault, fake_cli):
    fake_cli.set(stdout=OUTPUT_MARKER, stderr=OUTPUT_MARKER, answer_file=OUTPUT_MARKER, exit=3)
    write_profiles(root, cli_item(kind, fake_cli))
    code, out, err = run(["llm", "check"], root)
    assert code == 1
    assert_clean(out, err)


def test_cli_not_found_exits_2(root, vault, tmp_path):
    write_profiles(root, {**cli_item("claude-code-cli", type("F", (), {"path": tmp_path / "no-such-cli"})())})
    not_sent(root, reason="client_unavailable")


def test_cli_timeouts(fake_cli):
    """時間の上限・cli_effort のどちらも無ければ 60 秒、cli_effort だけなら 300 秒、時間の上限があればそれ。"""

    def timeout_of(**more) -> float:
        profile = LlmProfile(id="default", name="cli", api_format="claude-code-cli", cli_path=str(fake_cli.path), **more)
        return build_client(profile, DEFAULT_WIRE, None, None, {})._timeout

    assert timeout_of() == 60
    assert timeout_of(cli_effort="high") == 300
    assert timeout_of(timeout_seconds=120) == 120
    assert timeout_of(timeout_seconds=120, cli_effort="high") == 120


# --- 表示の形 ---


def test_json_shape_on_success(root, vault, llm_server):
    write_profiles(root, item("anthropic-messages", llm_server))
    code, out, err = run(["llm", "check", "--json"], root)
    assert code == 0 and err == "" and out.count("\n") == 1
    data = json.loads(out)
    limits = data.pop("profile_limits")  # REQ-62：縛り方・単価・読める量など（下で中身を見る）
    assert data == {
        "product": "CommandPilot",
        "version": __version__,
        "ok": True,
        "sent": True,
        "reason": "ok",
        "profile": {"id": "default", "name": "既定", "api_format": "anthropic-messages", "model": MODEL},
        "status_code": None,
        "retry_after": None,
    }
    # 偽のサーバーの既定の答えにはトークン数が無い → 確かめた結果は「返らない」。費用・トークンは選べず、回数と縛らないだけ
    assert limits["profile_id"] == "default" and limits["tokens"]["reported"] is False and limits["tokens"]["source"] == "checked"
    assert [c["kind"] for c in limits["choices"] if c["available"]] == ["calls", "none"]
    assert limits["limit_kind"] == "calls"


def test_json_before_the_command_is_accepted_too(root, vault, llm_server):
    write_profiles(root, item("anthropic-messages", llm_server))
    code, out, _ = run(["--json", "llm", "check"], root)
    assert code == 0 and json.loads(out)["ok"] is True


def test_table_shape(root, vault, llm_server):
    write_profiles(root, item("anthropic-messages", llm_server))
    code, out, err = run(["llm", "check"], root)
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert any("プロファイル" in line and "既定（default）" in line for line in lines)
    assert any("形式" in line and "anthropic-messages" in line for line in lines)
    assert any("モデル" in line and MODEL in line for line in lines)
    assert any("送信" in line and "した" in line for line in lines)
    assert any("結果" in line and "OK" in line for line in lines)


def test_the_check_does_not_create_folders_or_files(root, vault):
    code, _, _ = run(["llm", "check"], root)
    assert code == 2 and not root.exists()


# --- 入口 ---


def test_llm_without_a_subcommand_is_rejected_with_2(root):
    code, out, err = run(["llm"], root)
    assert code == 2 and out == "" and "check" in err


def test_profile_option_needs_a_value(root):
    code, out, err = run(["llm", "check", "--profile"], root)
    assert code == 2 and out == ""


def test_interrupt_exits_130(root, monkeypatch):
    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_main, "run_llm_check", interrupted)
    code, out, err = run(["llm", "check"], root)
    assert code == 130 and "中断" in err


# --- 関所の内側へ移した（REQ-04）：回数の数え上げ・上限・custom の知らせ ---


def usage_calls(root: Path) -> list[float]:
    return json.loads((root / "data" / "llm-usage.json").read_text(encoding="utf-8"))["calls"]


def test_llm_check_is_counted_in_the_pc_wide_calls_and_writes_no_task_record(root, vault, llm_server):
    write_profiles(root, item("anthropic-messages", llm_server))
    assert run(["llm", "check"], root)[0] == 0 and run(["llm", "check"], root)[0] == 0
    assert len(usage_calls(root)) == 2
    assert not (root / "data" / "tasks").exists()  # 作業ではないので作業記録は書かない
    month = json.loads((root / "data" / "llm-usage.json").read_text(encoding="utf-8"))["months"]
    assert [m["cost_yen"] for m in month.values()] == [0.0]  # 月の金額は見ない・足さない


def test_the_sixth_check_in_a_minute_is_not_sent_and_exits_2_with_the_limit(root, vault, llm_server):
    write_profiles(root, item("anthropic-messages", llm_server))
    # 1分の回数は、llm-usage.toml に書いたときだけ効く（既定は無し。REQ-62）
    (root / "llm-usage.toml").write_text('schema_version = "1"\n[limits]\nper_minute = 5\n', encoding="utf-8")
    for _ in range(5):
        assert run(["llm", "check"], root)[0] == 0
    code, out, err = run(["llm", "check", "--json"], root)
    assert code == 2 and len(llm_server.requests) == 5  # 6回目は送らない
    data = json.loads(out)
    assert (data["ok"], data["sent"], data["reason"]) == (False, False, "limit_reached")
    assert data["limit"] == {"name": "per_minute", "value": 5, "current": 5}
    assert "送りませんでした" in err and "1分あたりの回数" in err and "上限 5" in err and "今 5" in err
    assert_clean(out, err, llm_server)
    code, out, err = run(["llm", "check"], root)
    assert code == 2 and any("上限" in line and "5" in line for line in out.splitlines())


def test_the_limits_come_from_llm_usage_toml_and_a_wrong_file_stops_the_check(root, vault, llm_server):
    write_profiles(root, item("anthropic-messages", llm_server))
    (root / "llm-usage.toml").write_text('schema_version = "1"\n[limits]\nper_minute = 1\n', encoding="utf-8")
    assert run(["llm", "check"], root)[0] == 0
    code, out, _ = run(["llm", "check", "--json"], root)
    assert code == 2 and json.loads(out)["limit"] == {"name": "per_minute", "value": 1, "current": 1}
    (root / "llm-usage.toml").write_text('schema_version = "1"\n[limits]\nper_minute = 0\n', encoding="utf-8")
    code, out, err = run(["llm", "check", "--json"], root)
    assert code == 2 and json.loads(out)["reason"] == "usage_settings_invalid"
    assert "llm-usage.toml" in err and "limits.per_minute" in err
    assert len(llm_server.requests) == 1


def test_a_broken_counting_file_stops_the_check_and_is_not_rebuilt(root, vault, llm_server):
    write_profiles(root, item("anthropic-messages", llm_server))
    path = root / "data" / "llm-usage.json"
    path.parent.mkdir(parents=True)
    path.write_text("{ broken", encoding="utf-8")
    code, out, err = run(["llm", "check", "--json"], root)
    assert code == 2 and json.loads(out)["reason"] == "usage_file_broken"
    assert "llm-usage.json" in err and llm_server.requests == []
    assert path.read_text(encoding="utf-8") == "{ broken"


def test_the_monthly_money_limit_and_missing_prices_do_not_stop_llm_check(root, vault, llm_server):
    write_profiles(root, item("anthropic-messages", llm_server))
    (root / "llm-usage.toml").write_text('schema_version = "1"\n[limits]\nmonthly_yen = 0\n', encoding="utf-8")  # 単価も無い
    assert run(["llm", "check"], root)[0] == 0


def test_the_check_is_masked_and_goes_through_the_gateway_entry(root, vault, llm_server):
    write_profiles(root, item("anthropic-messages", llm_server))
    assert run(["llm", "check"], root)[0] == 0
    assert sent_prompt(llm_server.requests[0]) == CONNECTION_CHECK_PROMPT  # 固定の1行は伏せ字で変わらない


def test_custom_http_json_shows_the_no_cost_notice_on_stderr_only(root, vault, llm_server):
    write_profiles(root, item("custom-http-json", llm_server))
    code, out, err = run(["llm", "check", "--json"], root)
    assert code == 0 and err.strip() == CUSTOM_COST_NOTICE and CUSTOM_COST_NOTICE not in out
    assert "cost_notice" not in json.loads(out)
    # 失敗のときも知らせは出る（失敗の知らせの後ろ）
    llm_server.reply(500, {"error": {"message": "x"}})
    code, out, err = run(["llm", "check"], root)
    assert code == 1 and "送りましたが失敗しました" in err and err.rstrip().endswith(CUSTOM_COST_NOTICE)


def test_other_formats_show_no_notice(root, vault, llm_server):
    for api_format in ("anthropic-messages", "chat-completions"):
        write_profiles(root, item(api_format, llm_server, auth_header="api-key") if api_format == "chat-completions" else item(api_format, llm_server))
        assert run(["llm", "check"], root)[2] == ""


def test_exit_code_of_a_result():
    info = ProfileInfo("default", "既定", "chat-completions", "m")
    assert CheckResult(True, True, "ok", info).exit_code == 0
    assert CheckResult(False, True, "api_error", info, status_code=500).exit_code == 1
    assert CheckResult(False, False, "key_missing", info).exit_code == 2
    assert llm_check.NOT_SENT_REASONS.isdisjoint(llm_check.FAILED_REASONS)


def test_profile_checks_also_carries_the_two_key_like_rules_for_export_and_import():
    """REQ-91：書き出し・取り込みが使う「キーらしい名前」「認証らしい見出し」の検査が差し込まれ、接続のパーツの規則と同じ答えを返す。"""
    from commandpilot.llm.check import profile_checks
    from commandpilot.llm.clients.custom_http import is_keylike_header
    from commandpilot.llm.clients.wire import is_keylike

    checks = profile_checks()
    assert checks.wire is not None and checks.custom is not None
    assert checks.keylike_name is not None and checks.keylike_header is not None
    for name in ("api_key", "Authorization", "x-api-key", "model", "wire_names"):
        assert checks.keylike_name(name) == is_keylike(name)
    for name in ("Authorization", "X-Api-Key", "X-Team"):
        assert checks.keylike_header(name) == is_keylike_header(name)
