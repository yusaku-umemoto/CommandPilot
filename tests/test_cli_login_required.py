"""手元の CLI のログインが無い・切れたときに、接続テストと調査の理由で「ログインし直す」と分かるようにする（2026-11-30）。

CLI の出力・エラー出力の文面は例外にも結果にも入れず、ログインの形に当たったかだけを見る。
"""

from __future__ import annotations

import json

import pytest

from commandpilot.llm import check as llm_check
from commandpilot.llm.cli_env import cli_env
from commandpilot.llm.clients import CliClient, LLMLoginRequired, LLMResponseError
from commandpilot.llm.gateway import reasons
from commandpilot.llm.gateway.connect import classify_error

LOGIN_TEXT = (
    "Failed to authenticate: this login reached its time limit and cannot be renewed. "
    "Run `claude auth login` to sign in again"
)
MARKER = "OUTPUT-MARKER-77"


def client(fake_cli, kind: str = "claude-code-cli") -> CliClient:
    return CliClient(kind=kind, env=cli_env(), cli_path=str(fake_cli.path))


def test_a_login_error_on_stdout_is_login_required_without_the_text(fake_cli):
    fake_cli.set(stdout=LOGIN_TEXT + " " + MARKER, exit=1)  # Claude Code 2.1.318 は認証の失敗を標準出力に書く
    with pytest.raises(LLMLoginRequired) as caught:
        client(fake_cli).ask("1+1は？")
    assert isinstance(caught.value, LLMResponseError)  # 今までの受け手は、今までどおり応答の誤りとして受けられる
    assert MARKER not in str(caught.value) and "authenticate" not in str(caught.value)
    assert caught.value.__context__ is None or MARKER not in str(caught.value.__context__)


def test_the_short_not_logged_in_form_is_also_found(fake_cli):
    fake_cli.set(stdout="Not logged in · Please run /login\n", exit=1)
    with pytest.raises(LLMLoginRequired):
        client(fake_cli).ask("1+1は？")


def test_stderr_is_still_not_read(fake_cli):
    fake_cli.set(stdout="", stderr=LOGIN_TEXT, exit=1)  # エラー出力は読まない（写し元の決まり）
    with pytest.raises(LLMResponseError) as caught:
        client(fake_cli).ask("1+1は？")
    assert not isinstance(caught.value, LLMLoginRequired)


def test_other_errors_stay_a_plain_response_error(fake_cli):
    fake_cli.set(stdout=MARKER, stderr="error: something else went wrong " + MARKER, exit=3)
    with pytest.raises(LLMResponseError) as caught:
        client(fake_cli).ask("1+1は？")
    assert not isinstance(caught.value, LLMLoginRequired)


def test_the_stream_path_finds_the_login_error_in_the_result(fake_cli):
    result = {"type": "result", "subtype": "success", "is_error": True, "result": LOGIN_TEXT}
    fake_cli.set(stdout=json.dumps(result) + "\n", exit=1)
    with pytest.raises(LLMLoginRequired):
        client(fake_cli).ask_stream("1+1は？", lambda text: None)


def test_the_reason_and_the_texts():
    assert classify_error(LLMLoginRequired()).reason == reasons.CLI_LOGIN
    assert reasons.CLI_LOGIN in reasons.FAILED_REASONS
    text = llm_check.reason_text(reasons.CLI_LOGIN, True, "Claude Code CLI")
    assert "Claude Code CLI" in text and "claude auth login" in text
    assert "ログイン" in llm_check.human_detail(reasons.CLI_LOGIN)
    assert "bad_response" not in llm_check.human_detail(reasons.BAD_RESPONSE)
    assert llm_check.human_detail("中止されました") == "中止されました"
