"""AI 用のシェル（まっさらな sh）を、本物の Linux（Docker）で確かめる（REQ-63。印 ``lab``。既定では流れない）。

- Ubuntu：利用者の ``.bashrc`` に別名・関数・``~/bin`` の偽物・``PROMPT_COMMAND`` を仕込み、まっさらな sh の中で ``ls``・``cat``・``grep`` が本物になること。
- zsh（``zshusers/zsh:5.9``）・busybox（``busybox:1.36``）：立ち上げと確かめが通ること。
- RHEL 系・Alpine では確かめていない（この試験の対象外）。

流さない場合：Windows（擬似端末が無い）、docker が無い、Docker が動いていない、イメージが手元に無い（**試験の中でイメージは取りに行かない**）。
イメージは環境変数で差し替えられる：``COMMANDPILOT_TEST_IMAGE_UBUNTU``（既定は ``ubuntu:24.04``）・``..._ZSH``・``..._BUSYBOX``。
流し方：``.venv/bin/python -m pytest -m lab tests/terminal/test_ai_shell_docker.py -s``
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys

import pytest

from commandpilot.safety.gate.ai_shell import CHECK_TEXT, EXIT_TEXT, launch_text, parse_check
from tests.terminal.completion.pty_driver import PtyShell
from tests.terminal.test_ai_shell_real import NONCE, check_output_of, run_marked, wait_for, write

pytestmark = [pytest.mark.lab, pytest.mark.skipif(sys.platform == "win32", reason="擬似端末（pty）が無い")]

OUTER_PROMPT = "outer$ "
BASHRC = """\
alias ls='echo FAKE_LS'
alias cat='echo FAKE_ALIAS_CAT'
grep() { echo FAKE_FUNC_GREP; }
export PATH="$HOME/bin:$PATH"
PROMPT_COMMAND='echo FAKE_PROMPT_COMMAND'
"""


def _image(name: str, default: str) -> str:
    return os.environ.get(f"COMMANDPILOT_TEST_IMAGE_{name}", default)


def _docker_ready() -> None:
    if shutil.which("docker") is None:
        pytest.skip("docker が無い")
    try:
        done = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip("Docker が動いていない")
    if done.returncode != 0:
        pytest.skip("Docker が動いていない")


def _image_present(image: str) -> None:
    if subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode != 0:
        pytest.skip(f"イメージが手元に無い（取りに行かない）: {image}")


@pytest.fixture
def container(request):
    image = request.param
    _docker_ready()
    _image_present(image)
    name = f"commandpilot-aishell-{secrets.token_hex(4)}"
    started = subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "--entrypoint", "sleep", image, "600"], capture_output=True)
    if started.returncode != 0:
        pytest.skip(f"コンテナを起動できない: {started.stderr.decode(errors='replace')[:200]}")
    try:
        yield name
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def _exec(name: str, *args: str) -> None:
    subprocess.run(["docker", "exec", name, *args], capture_output=True, check=True)


def _launch_and_check(shell: PtyShell) -> None:
    write(shell, launch_text(NONCE))
    wait_for(shell, f"CPSH{NONCE}$ ")
    code, shown = run_marked(shell, CHECK_TEXT)
    assert code == 0, shown
    problem, executable = parse_check(check_output_of(shown), NONCE)
    assert problem is None, (problem, executable, shown)


@pytest.mark.parametrize("container", [_image("UBUNTU", "ubuntu:24.04")], indirect=True, ids=["ubuntu"])
def test_the_clean_sh_gives_the_real_tools_in_ubuntu_even_with_a_polluted_bashrc(container):
    name = container
    _exec(name, "bash", "-c", "mkdir -p /root/bin && printf '#!/bin/sh\\necho FAKE_BIN_CAT\\n' > /root/bin/cat && chmod +x /root/bin/cat")
    _exec(name, "bash", "-c", f"cat > /root/.bashrc <<'EOF'\n{BASHRC}EOF")
    shell = PtyShell(["docker", "exec", "-it", "-e", "HOME=/root", "-e", "TERM=xterm", name, "bash", "-i"])
    try:
        write(shell, f"PS1='{OUTER_PROMPT}'")
        wait_for(shell, OUTER_PROMPT)
        write(shell, "ls /; cat /etc/hostname; grep x /dev/null")
        polluted = wait_for(shell, OUTER_PROMPT)
        assert "FAKE_LS" in polluted and "FAKE_ALIAS_CAT" in polluted and "FAKE_FUNC_GREP" in polluted  # 利用者のシェルは汚れている

        _launch_and_check(shell)
        code, shown = run_marked(shell, "ls /")
        assert code == 0 and "FAKE_LS" not in shown and "etc" in shown
        code, shown = run_marked(shell, "cat /etc/hostname")
        assert code == 0 and "FAKE" not in shown
        code, shown = run_marked(shell, "grep x /dev/null")
        assert code == 1 and "FAKE" not in shown  # 本物の grep（見つからなければ終了コード1）
        code, shown = run_marked(shell, "command -v cat")
        assert code == 0 and "/root/bin" not in shown
        code, shown = run_marked(shell, "echo done")
        assert "FAKE_PROMPT_COMMAND" not in shown
        write(shell, EXIT_TEXT)
        wait_for(shell, OUTER_PROMPT)
    finally:
        shell.close()


@pytest.mark.parametrize(
    ("container", "argv"),
    [
        (_image("ZSH", "zshusers/zsh:5.9"), ("zsh", "-f", "-i")),
        (_image("BUSYBOX", "busybox:1.36"), ("sh", "-i")),
    ],
    indirect=["container"],
    ids=["zsh", "busybox"],
)
def test_launch_and_check_pass_in_zsh_and_busybox(container, argv):
    shell = PtyShell(["docker", "exec", "-it", "-e", "HOME=/root", "-e", "TERM=xterm", container, *argv])
    try:
        write(shell, f"PS1='{OUTER_PROMPT}'")
        wait_for(shell, OUTER_PROMPT)
        _launch_and_check(shell)
        write(shell, EXIT_TEXT)
        wait_for(shell, OUTER_PROMPT)
    finally:
        shell.close()
