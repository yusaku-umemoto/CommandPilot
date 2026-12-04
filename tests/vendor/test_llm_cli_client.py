"""手元の CLI を呼ぶ接続の実装(cli_client.CliClient)。DriftPilot（73f3faf）の同名のテストからの写し。

写し元との違い: DriftPilot の設定の部品（cli_env・_default_factory）の代わりに、llm/cli_env.py と llm/check.py の部品の作り方を使う。

本物の CLI は呼ばない。conftest.py の偽の CLI(一時フォルダに作る Python のスクリプト)を cli_path で指す。
偽の CLI は、届いた引数・作業フォルダ・標準入力・キーの環境変数の名前を記録する。値はすべて架空。
"""

import os
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

from commandpilot.llm.clients import (
    CLI_DEFAULT_MODEL,
    CliClient,
    LLMClientUnavailable,
    LLMConnectionError,
    LLMResponseError,
    cli_client,
)
from commandpilot.llm.check import build_client
from commandpilot.llm.cli_env import CLI_KEY_ENV_NAMES, cli_env
from commandpilot.llm.clients.wire import DEFAULT_WIRE
from commandpilot.settings.llm_profiles import LlmProfile

KINDS = ["codex-cli", "claude-code-cli"]
PROMPT = "差分を読んでください\n- hostname <secret:1>\n+ hostname edge-test-01\n"
ANSWER = "ANSWER-FROM-FAKE-CLI 変更は1件です"
OUTPUT_MARKER = "CLI-OUTPUT-MARKER-5e1d"  # CLI の出力・エラー出力に出す目印(例外に入ってはいけない)


def make_client(fake_cli, kind: str, **kw) -> CliClient:
    return CliClient(kind=kind, env=cli_env(), cli_path=str(fake_cli.path), **kw)


def answer_ok(fake_cli, kind: str) -> None:
    """回答を返す振る舞い。Codex は回答のファイルに書き、標準出力には途中経過を出す。Claude は標準出力に出す。"""
    if kind == "codex-cli":
        fake_cli.set(answer_file=f"  {ANSWER}\n", stdout=f"progress {OUTPUT_MARKER}\n", stderr=OUTPUT_MARKER)
    else:
        fake_cli.set(stdout=f"  {ANSWER}\n", stderr=OUTPUT_MARKER)


def assert_no_output_in(exc: BaseException) -> None:
    """例外の文・repr・つながった例外のどれにも、CLI の出力の目印と文が無い。"""
    assert exc.__cause__ is None and exc.__context__ is None
    for text in (str(exc), repr(exc), repr(exc.args)):
        assert OUTPUT_MARKER not in text and PROMPT not in text and ANSWER not in text


# --- 1. 文は標準入力で届き、引数に入らない ---


@pytest.mark.parametrize("kind", KINDS)
def test_prompt_arrives_on_stdin_and_not_in_the_arguments(fake_cli, kind):
    answer_ok(fake_cli, kind)
    assert make_client(fake_cli, kind).ask(PROMPT) == ANSWER
    record = fake_cli.record()
    assert record["stdin"] == PROMPT  # UTF-8 のまま届く
    assert not any(line in arg for arg in record["args"] for line in PROMPT.splitlines() if line)


# --- 2. 動く場所は毎回新しい一時フォルダで、終わった後に消えている ---


@pytest.mark.parametrize("kind", KINDS)
def test_runs_in_a_new_temporary_folder_that_is_removed(fake_cli, kind, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    answer_ok(fake_cli, kind)
    client = make_client(fake_cli, kind)
    client.ask(PROMPT)
    first = Path(fake_cli.record()["cwd"]).resolve()
    assert first.parent == Path(tempfile.gettempdir()).resolve()
    assert first.name.startswith("driftpilot-cli-")
    assert first != tmp_path.resolve() and tmp_path.resolve() not in first.parents
    assert not first.exists()
    client.ask(PROMPT)
    second = Path(fake_cli.record()["cwd"]).resolve()
    assert second != first and not second.exists()
    if kind == "codex-cli":
        args = fake_cli.record()["args"]
        assert Path(args[args.index("--cd") + 1]).resolve() == second
        assert Path(args[args.index("--output-last-message") + 1]).resolve().parent == second


# --- 3. キーの環境変数は CLI に渡らない(ほかの環境は引き継ぐ) ---


@pytest.mark.parametrize("kind", KINDS)
def test_key_environment_variables_are_not_passed(fake_cli, kind, monkeypatch):
    for name in CLI_KEY_ENV_NAMES:
        monkeypatch.setenv(name, "TEST-KEY-VALUE-1")
    if os.name != "nt":  # Windows の環境変数は大文字・小文字を区別しない
        monkeypatch.setenv("openai_api_key", "TEST-KEY-VALUE-2")
    monkeypatch.setenv("DRIFTPILOT_TEST_KEEP", "kept")
    answer_ok(fake_cli, kind)
    profile = LlmProfile(id="default", name="cli", api_format=kind, cli_path=str(fake_cli.path))
    client = build_client(profile, DEFAULT_WIRE, None, None, None)  # llm check と同じ作り方（環境変数は今のもの）
    client.ask(PROMPT)
    record = fake_cli.record()
    assert record["keys"] == []
    assert record["keep"] == "kept"  # CLI のログインの情報のため、今の環境は引き継ぐ


def test_key_names_are_the_three_and_the_per_profile_prefix():
    # CommandPilot の一覧: 写し元の3つに加え、DRIFTPILOT_LLM_API_KEY_ で始まる名前も除く（漏れない側。大文字小文字を区別しない）
    assert CLI_KEY_ENV_NAMES == ("DRIFTPILOT_LLM_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")
    env = {
        "PATH": "/bin",
        "OPENAI_API_KEY": "x",
        "Anthropic_Api_Key": "y",
        "DRIFTPILOT_LLM_API_KEY": "z",
        "driftpilot_llm_api_key_lab": "w",
        "HOME": "/h",
    }
    assert cli_env(env) == {"PATH": "/bin", "HOME": "/h"}


def test_client_keeps_no_key(fake_cli):
    client = CliClient(kind="claude-code-cli", env=cli_env(), cli_path=str(fake_cli.path), api_key="TEST-KEY-VALUE-3")
    assert "TEST-KEY-VALUE-3" not in repr(vars(client))
    assert repr(client) == f"CliClient(model={CLI_DEFAULT_MODEL!r})"


# --- 4. 引数の形と回答の取り方 ---


def test_codex_arguments_and_answer_from_the_last_message_file(fake_cli):
    answer_ok(fake_cli, "codex-cli")
    assert make_client(fake_cli, "codex-cli").ask(PROMPT) == ANSWER  # 標準出力の途中経過は使わない
    args = fake_cli.record()["args"]
    work = args[args.index("--cd") + 1]
    assert args == [
        "exec",
        "-",
        "--sandbox",
        "read-only",
        "--skip-git-repo-check",
        "--ephemeral",
        "--cd",
        work,
        "--output-last-message",
        str(Path(work) / "answer.txt"),
        "--ignore-user-config",
        "--disable",
        "shell_tool",
    ]


def test_claude_arguments_and_answer_from_stdout(fake_cli):
    answer_ok(fake_cli, "claude-code-cli")
    assert make_client(fake_cli, "claude-code-cli").ask(PROMPT) == ANSWER
    args = fake_cli.record()["args"]
    assert args == [
        "-p",
        "--output-format",
        "text",
        "--tools",
        "",
        "--no-session-persistence",
        "--strict-mcp-config",
        "--safe-mode",
    ]
    assert args[args.index("--tools") + 1] == ""


@pytest.mark.parametrize("kind", KINDS)
def test_model_is_passed_only_when_set(fake_cli, kind):
    answer_ok(fake_cli, kind)
    with_model = make_client(fake_cli, kind, model="test-model-1")
    with_model.ask(PROMPT)
    assert fake_cli.record()["args"][-2:] == ["--model", "test-model-1"]
    assert with_model.model_name == "test-model-1"
    without = make_client(fake_cli, kind)
    without.ask(PROMPT)
    assert "--model" not in fake_cli.record()["args"]
    assert without.model_name == CLI_DEFAULT_MODEL == "CLI の既定のモデル"


# --- 5. 失敗の分類。どの例外にも CLI の出力の文面が入らない ---


@pytest.mark.parametrize("kind", KINDS)
def test_non_zero_exit_is_a_response_error(fake_cli, kind):
    fake_cli.set(stdout=OUTPUT_MARKER, stderr=f"error {OUTPUT_MARKER}", answer_file=ANSWER, exit=3)
    with pytest.raises(LLMResponseError) as info:
        make_client(fake_cli, kind).ask(PROMPT)
    assert info.value.status_code is None
    assert_no_output_in(info.value)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("empty", ["", "  \n\t\n"])
def test_empty_answer_is_a_response_error(fake_cli, kind, empty):
    if kind == "codex-cli":
        fake_cli.set(answer_file=empty, stdout=OUTPUT_MARKER)
    else:
        fake_cli.set(stdout=empty, stderr=OUTPUT_MARKER)
    with pytest.raises(LLMResponseError) as info:
        make_client(fake_cli, kind).ask(PROMPT)
    assert_no_output_in(info.value)


def test_codex_without_the_answer_file_is_a_response_error(fake_cli):
    fake_cli.set(stdout=f"{ANSWER} {OUTPUT_MARKER}")  # 標準出力に回答らしい文があっても使わない
    with pytest.raises(LLMResponseError) as info:
        make_client(fake_cli, "codex-cli").ask(PROMPT)
    assert_no_output_in(info.value)


@pytest.mark.parametrize("kind", KINDS)
def test_timeout_stops_the_cli_with_its_children(fake_cli, kind):
    fake_cli.set(kind="sleep", stdout=OUTPUT_MARKER)
    client = make_client(fake_cli, kind, timeout_seconds=1)
    started = time.monotonic()
    with pytest.raises(LLMConnectionError) as info:
        client.ask(PROMPT)
    assert time.monotonic() - started < 20  # 時間の上限で戻る(孫のプロセスの終わりを待たない)
    assert_no_output_in(info.value)
    time.sleep(0.3)
    before = fake_cli.ticks()
    assert before > 0  # 孫のプロセスは動いていた
    time.sleep(0.5)
    assert fake_cli.ticks() == before  # 孫のプロセスも止まっている


def test_cli_path_that_does_not_exist_is_unavailable(tmp_path):
    with pytest.raises(LLMClientUnavailable):
        CliClient(kind="codex-cli", env=cli_env(), cli_path=str(tmp_path / "no-such-cli"))


@pytest.mark.parametrize("kind", KINDS)
def test_cli_not_on_path_is_unavailable(tmp_path, kind):
    empty = tmp_path / "empty-path"
    empty.mkdir()
    with pytest.raises(LLMClientUnavailable):
        CliClient(kind=kind, env={**cli_env(), "PATH": str(empty)})


def test_cli_found_on_the_path_by_its_name(fake_cli, tmp_path):
    folder = tmp_path / "bin"
    folder.mkdir()
    name = "claude.cmd" if os.name == "nt" else "claude"
    target = folder / name
    target.write_bytes(fake_cli.path.read_bytes())
    target.chmod(0o755)
    client = CliClient(kind="claude-code-cli", env={**cli_env(), "PATH": str(folder)})
    assert client._program == os.path.abspath(target)


def test_cli_that_disappears_before_asking_is_unavailable(fake_cli):
    client = make_client(fake_cli, "claude-code-cli")
    fake_cli.path.unlink()
    with pytest.raises(LLMClientUnavailable) as info:
        client.ask(PROMPT)
    assert info.value.__context__ is None and info.value.__cause__ is None


def test_relative_cli_path_is_made_absolute(fake_cli, monkeypatch):
    monkeypatch.chdir(fake_cli.path.parent)
    answer_ok(fake_cli, "claude-code-cli")
    client = CliClient(kind="claude-code-cli", env=cli_env(), cli_path=f".{os.sep}{fake_cli.path.name}")
    assert Path(client._program).is_absolute()
    assert client.ask(PROMPT) == ANSWER  # 一時フォルダで動かしても見つかる


def test_keyboard_interrupt_stops_the_cli_and_is_raised(fake_cli, monkeypatch):
    seen: list[subprocess.Popen] = []

    def interrupted(process, data, timeout):
        assert fake_cli.wait_started()  # 偽の CLI が動き始めてから
        seen.append(process)
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_client, "_communicate", interrupted)
    with pytest.raises(KeyboardInterrupt):
        make_client(fake_cli, "claude-code-cli").ask(PROMPT)
    assert seen and seen[0].returncode is not None  # 止めて、終わるのを待った
    assert not fake_cli.has_record()  # 文は渡していない


# --- 動かし方(Mac は新しいセッション、Windows は窓を出さない新しいプロセスグループ・taskkill /F /T) ---


class FakeProcess:
    pid = 4321
    stdin = stdout = stderr = None

    def __init__(self) -> None:
        self.returncode = None
        self.killed = 0
        self.waited = 0

    def kill(self):
        self.killed += 1

    def wait(self):
        self.waited += 1
        self.returncode = -9
        return self.returncode


def capture_popen(monkeypatch) -> tuple[list[tuple[list[str], dict]], FakeProcess]:
    calls: list[tuple[list[str], dict]] = []
    process = FakeProcess()

    def fake(argv, **kw):
        calls.append((argv, kw))
        return process

    def timed_out(process, data, timeout):
        raise subprocess.TimeoutExpired("cli", timeout, output=OUTPUT_MARKER.encode())

    monkeypatch.setattr(cli_client, "_popen", fake)
    monkeypatch.setattr(cli_client, "_communicate", timed_out)
    return calls, process


@pytest.mark.parametrize("returncode", [0, 1])
def test_windows_uses_no_window_and_a_process_group_and_taskkill(fake_cli, monkeypatch, returncode):
    calls, process = capture_popen(monkeypatch)
    runs: list[tuple[list[str], dict]] = []

    def fake_run(argv, **kw):
        runs.append((argv, kw))
        return subprocess.CompletedProcess(argv, returncode)

    monkeypatch.setattr(cli_client, "_IS_WINDOWS", True)
    monkeypatch.setattr(cli_client.subprocess, "run", fake_run)
    env = {**cli_env(), "SystemRoot": r"C:\WinTest"}
    client = CliClient(kind="claude-code-cli", env=env, cli_path=str(fake_cli.path))
    with pytest.raises(LLMConnectionError) as info:
        client.ask(PROMPT)
    assert_no_output_in(info.value)
    argv, kw = calls[0]
    assert kw["creationflags"] == cli_client.CREATE_NO_WINDOW | cli_client.CREATE_NEW_PROCESS_GROUP == 0x08000200
    assert "start_new_session" not in kw and kw["shell"] is False
    assert PROMPT not in " ".join(argv)
    taskkill, kill_kw = runs[0]
    assert taskkill == [str(Path(r"C:\WinTest") / "System32" / "taskkill.exe"), "/F", "/T", "/PID", "4321"]
    assert kill_kw["creationflags"] == cli_client.CREATE_NO_WINDOW
    assert process.killed == (0 if returncode == 0 else 1)  # taskkill が失敗したら直接の子だけでも止める
    assert process.waited == 1


@pytest.mark.skipif(os.name == "nt", reason="プロセスグループのシグナルは Mac(POSIX)だけ")
def test_mac_uses_a_new_session_and_kills_the_group(fake_cli, monkeypatch):
    calls, process = capture_popen(monkeypatch)
    groups: list[tuple[int, int]] = []
    monkeypatch.setattr(cli_client, "_IS_WINDOWS", False)
    monkeypatch.setattr(cli_client.os, "killpg", lambda pid, sig: groups.append((pid, sig)), raising=False)
    client = CliClient(kind="codex-cli", env=cli_env(), cli_path=str(fake_cli.path))
    with pytest.raises(LLMConnectionError):
        client.ask(PROMPT)
    argv, kw = calls[0]
    assert kw["start_new_session"] is True and "creationflags" not in kw
    assert kw["shell"] is False and kw["stdin"] == subprocess.PIPE and kw["stderr"] == subprocess.DEVNULL
    assert kw["stdout"] == subprocess.DEVNULL  # Codex の回答はファイルから取る
    assert Path(kw["cwd"]).name.startswith("driftpilot-cli-")
    assert groups == [(4321, cli_client.signal.SIGKILL)] and process.waited == 1
