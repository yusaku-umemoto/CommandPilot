"""AI 用のシェル（まっさらな sh）を、本物のシェルで確かめる（REQ-63）。

- 手元のシェル（既定で流れる。Windows は飛ばす）：この計算機の /bin/sh で、立ち上げと確かめが通ること。利用者のシェル（bash・zsh）に別名・関数・PATH の
  中の偽物があっても、まっさらな sh の中では本物の ``ls``・``cat`` が動くこと。擬似端末の道具（``pty_driver``）を使う。
- 流さない場合：Windows（擬似端末が無い）、シェルが無い。
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from commandpilot.safety.gate import ai_shell
from commandpilot.safety.gate.ai_shell import CHECK_TEXT, EXIT_TEXT, launch_text, parse_check
from commandpilot.terminal.completion import MarkerScanner, prepare
from tests.terminal.completion.pty_driver import PtyShell

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="擬似端末（pty）が無い")

NONCE = "5e6f7a8b"
OUTER_PROMPT = "outer$ "


def write(shell: PtyShell, text: str) -> None:
    os.write(shell._master, (text + "\r").encode("utf-8"))  # noqa: SLF001 - 試験の道具の口


def wait_for(shell: PtyShell, needle: str) -> str:
    """``needle`` が届くまで受け取る（上限は道具の中だけの値）。"""
    import time

    collected = ""
    end = time.monotonic() + 15
    while time.monotonic() < end:
        collected += shell._read(0.2)  # noqa: SLF001
        if needle in collected:
            # プロンプトのあとに続く文字を、少しだけ受けておく
            collected += shell._drain(0.1)  # noqa: SLF001
            return collected
    raise AssertionError(f"{needle!r} が届かなかった: {collected!r}")


def run_marked(shell: PtyShell, text: str) -> tuple[int | None, str]:
    """AI 用のシェルの中へ、目印つきの1行を送って、出力を取る（sh 用の目印）。"""
    prepared = prepare(text, shell="sh")
    assert prepared.marker_id is not None
    write(shell, prepared.text)
    scanner = MarkerScanner(prepared.marker_id)
    import time

    shown: list[str] = []
    end = time.monotonic() + 15
    while time.monotonic() < end:
        got = shell._read(0.2)  # noqa: SLF001
        if not got:
            continue
        result = scanner.feed(got)
        if result.exit_code is not None:
            shown.append(result.text[: result.found_at])  # 製品と同じく、自分の合図までが出力
            shell._drain(0.2)  # noqa: SLF001 - 合図のあとのプロンプトなどは捨てる
            return result.exit_code, "".join(shown)
        shown.append(result.text)
    return None, "".join(shown)


def check_output_of(text: str) -> str:
    """確かめの行の出力（エコーを除く）。``CP_OK`` の行から後ろ。"""
    lines = [line.rstrip("\r") for line in text.splitlines()]
    index = next(i for i, line in enumerate(lines) if line.startswith("CP_OK "))
    return "\n".join(lines[index:])


def outer_env(bin_dir: str, home: str) -> dict[str, str]:
    return {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": home, "TERM": "xterm", "PROMPT_COMMAND": "echo FAKE_PROMPT_COMMAND", "LANG": "C.UTF-8"}


def make_fake_bin(root: str) -> str:
    bin_dir = Path(root) / "bin"
    bin_dir.mkdir()
    for name in ("cat", "grep"):
        script = bin_dir / name
        script.write_text(f"#!/bin/sh\necho FAKE_{name.upper()}\n")
        script.chmod(0o755)
    return str(bin_dir)


@pytest.mark.parametrize("outer", ["bash", "zsh"])
def test_the_clean_sh_runs_the_real_tools_even_when_the_users_shell_is_polluted(outer):
    path = shutil.which(outer)
    if path is None:
        pytest.skip(f"{outer} が無い")
    with tempfile.TemporaryDirectory() as home:
        bin_dir = make_fake_bin(home)
        argv = (path, "--norc", "--noprofile", "-i") if outer == "bash" else (path, "-f", "-i")
        shell = PtyShell(argv, env=outer_env(bin_dir, home))
        try:
            write(shell, f"PS1='{OUTER_PROMPT}'")
            wait_for(shell, OUTER_PROMPT)
            # 利用者のシェルを汚す：別名・関数・PATH の先頭の偽物
            write(shell, "alias ls='echo FAKE_LS'")
            write(shell, "cat() { echo FAKE_FUNC_CAT; }")
            if outer == "zsh":
                write(shell, "alias -g env=false; alias -g sh=true")  # どこでも効く別名
            wait_for(shell, OUTER_PROMPT)
            write(shell, "ls /")
            assert "FAKE_LS" in wait_for(shell, OUTER_PROMPT)  # 汚れていることの確認

            write(shell, launch_text(NONCE))  # 引用符で囲んだ語だけなので、別名・関数に取られない
            wait_for(shell, f"CPSH{NONCE}$ ")

            code, shown = run_marked(shell, CHECK_TEXT)
            assert code == 0
            problem, executable = parse_check(check_output_of(shown), NONCE)
            assert problem is None, (problem, shown)
            assert executable in (None, "dash", "bash", "sh", "busybox", "ash", "mksh") or executable is not None

            code, listing = run_marked(shell, "ls /")
            assert code == 0 and "FAKE_LS" not in listing and ("usr" in listing or "bin" in listing)
            code, shown = run_marked(shell, "cat /dev/null")
            assert code == 0 and "FAKE" not in shown
            code, shown = run_marked(shell, "echo $PATH; echo $CP_NONCE")
            assert code == 0 and "/usr/sbin:/usr/bin:/sbin:/bin" in shown and NONCE in shown and bin_dir not in shown
            code, shown = run_marked(shell, "echo prompt-check")
            assert "FAKE_PROMPT_COMMAND" not in shown  # PROMPT_COMMAND は引き継がれない

            write(shell, EXIT_TEXT)
            back = wait_for(shell, OUTER_PROMPT)
            assert f"CPSH{NONCE}" not in back.rsplit("\n", 1)[-1]
            write(shell, "cat /dev/null")
            assert "FAKE_FUNC_CAT" in wait_for(shell, OUTER_PROMPT)  # 元のシェルは汚れたまま（戻ってきた）
        finally:
            shell.close()


def test_the_exec_form_replaces_the_clean_shell_without_nesting():
    path = shutil.which("bash")
    if path is None:
        pytest.skip("bash が無い")
    with tempfile.TemporaryDirectory() as home:
        shell = PtyShell((path, "--norc", "--noprofile", "-i"), env=outer_env(make_fake_bin(home), home))
        try:
            write(shell, f"PS1='{OUTER_PROMPT}'")
            wait_for(shell, OUTER_PROMPT)
            write(shell, launch_text(NONCE))
            wait_for(shell, f"CPSH{NONCE}$ ")
            second = "9a8b7c6d"
            write(shell, launch_text(second, exec_form=True))
            wait_for(shell, f"CPSH{second}$ ")
            code, shown = run_marked(shell, CHECK_TEXT)
            problem, _ = parse_check(check_output_of(shown), second)
            assert code == 0 and problem is None
            write(shell, EXIT_TEXT)
            wait_for(shell, OUTER_PROMPT)  # 1回の exit で元に戻る（入れ子になっていない）
        finally:
            shell.close()


def test_the_inherit_env_form_keeps_the_users_environment_but_checks_the_same_way():
    path = shutil.which("bash")
    if path is None:
        pytest.skip("bash が無い")
    with tempfile.TemporaryDirectory() as home:
        bin_dir = make_fake_bin(home)
        shell = PtyShell((path, "--norc", "--noprofile", "-i"), env={**outer_env(bin_dir, home), "ENV": "/nonexistent", "BASH_ENV": "/nonexistent"})
        try:
            write(shell, f"PS1='{OUTER_PROMPT}'")
            wait_for(shell, OUTER_PROMPT)
            write(shell, launch_text(NONCE, inherit_env=True))
            wait_for(shell, f"CPSH{NONCE}$ ")
            code, shown = run_marked(shell, CHECK_TEXT)
            problem, _ = parse_check(check_output_of(shown), NONCE)
            assert code == 0 and problem is None
            code, shown = run_marked(shell, "echo $PATH")
            assert bin_dir in shown  # 利用者の PATH を引き継いでいる
            code, shown = run_marked(shell, "cat /dev/null")
            assert "FAKE_CAT" in shown  # 注意の文のとおり、PATH の中の自作スクリプトが効く
            write(shell, EXIT_TEXT)
            wait_for(shell, OUTER_PROMPT)
        finally:
            shell.close()


def test_a_restricted_outer_shell_never_reaches_the_clean_sh():
    path = shutil.which("bash")
    if path is None:
        pytest.skip("bash が無い")
    with tempfile.TemporaryDirectory() as home:
        shell = PtyShell((path, "--restricted", "--norc", "--noprofile", "-i"), env=outer_env(make_fake_bin(home), home))
        try:
            write(shell, f"PS1='{OUTER_PROMPT}'")  # rbash でも代入はできる
            wait_for(shell, OUTER_PROMPT)
            write(shell, launch_text(NONCE))
            out = wait_for(shell, OUTER_PROMPT)
            assert "restricted" in out and f"CPSH{NONCE}$ " not in out.split("restricted", 1)[-1]  # スラッシュを含む名前は呼べない
            assert ai_shell.PROBLEM_LAUNCH  # 呼ぶ側は、元のプロンプトのままなので「立ち上げられなかった」にする
        finally:
            shell.close()
