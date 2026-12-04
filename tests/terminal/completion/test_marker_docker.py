"""終わりの目印を、本物のシェルで確かめる（ADR-0011 の T3。REQ-35）。

- Docker（``device`` の印。既定では流れない）：bash・zsh・sh（dash）・BusyBox のコンテナに ``docker exec -it`` の端末を開き、
  目印を付けて ``true``・``false``・``grep x /dev/null`` を送って、終了コード 0・1・1 が取れることと、bash の履歴に
  目印つきの行がどう残るかを確かめる。結果は docs/notes/completion-marker-docker.md に書く。
- 手元のシェル（既定で流れる）：同じ確かめを、この計算機の bash・zsh・sh で行い、擬似端末の道具が合っていることを保つ。

流さない場合：Windows（擬似端末が無い）、docker が無い、Docker が動いていない、イメージが手元に無い。
試験の中でイメージは取りに行かない。イメージは環境変数で差し替えられる（下の ``IMAGES``）。
流し方：``.venv/bin/python -m pytest -m device tests/terminal/completion/test_marker_docker.py -s``
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass

import pytest

from tests.terminal.completion.pty_driver import PtyShell

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="擬似端末（pty）が無い")

COMMANDS = (("true", 0), ("false", 1), ("grep x /dev/null", 1))


@dataclass(frozen=True)
class Target:
    kind: str  # 目印の側に伝えるシェルの種類
    image: str
    shell_argv: tuple[str, ...]
    history: bool = False


def _image(name: str, default: str) -> str:
    return os.environ.get(f"COMMANDPILOT_TEST_IMAGE_{name}", default)


IMAGES = {
    "bash": Target("bash", _image("BASH", "bash:5.2"), ("bash", "--norc", "--noprofile", "-i"), history=True),
    "zsh": Target("zsh", _image("ZSH", "zshusers/zsh:5.9"), ("zsh", "-f", "-i")),
    "dash": Target("sh", _image("DASH", "debian:bookworm-slim"), ("/bin/sh", "-i")),
    "busybox": Target("busybox", _image("BUSYBOX", "busybox:1.36"), ("sh", "-i")),
}


def _check_all(shell: PtyShell, kind: str) -> None:
    for command, expected in COMMANDS:
        outcome = shell.run(command, kind)
        assert outcome.exit_code == expected, (command, outcome)
        assert "\x1b]7701" not in outcome.shown  # 合図は画面へ渡す文字に残らない


# ---- 手元のシェル（既定で流れる）


def _local_env(history_file: str) -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.path.dirname(history_file), "TERM": "xterm",
            "HISTFILE": history_file, "PS1": "$ "}


@pytest.mark.parametrize(
    ("kind", "argv"),
    [
        ("bash", ("bash", "--norc", "--noprofile", "-i")),
        ("zsh", ("zsh", "-f", "-i")),
        ("sh", ("sh", "-i")),
    ],
)
def test_the_marker_gives_the_exit_code_in_a_local_shell(kind, argv):
    path = shutil.which(argv[0])
    if path is None:
        pytest.skip(f"{argv[0]} が無い")
    with tempfile.TemporaryDirectory() as home:
        shell = PtyShell((path, *argv[1:]), env=_local_env(os.path.join(home, "history")))
        try:
            _check_all(shell, kind)
        finally:
            shell.close()


# ---- Docker（device の印）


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
    target: Target = request.param
    _docker_ready()
    _image_present(target.image)
    name = f"commandpilot-marker-{secrets.token_hex(4)}"
    started = subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", name, "--entrypoint", "sleep", target.image, "600"],
        capture_output=True,
    )
    if started.returncode != 0:
        pytest.skip(f"コンテナを起動できない: {started.stderr.decode(errors='replace')[:200]}")
    try:
        yield name, target
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


@pytest.mark.device
@pytest.mark.parametrize("container", list(IMAGES.values()), ids=list(IMAGES), indirect=True)
def test_the_marker_gives_the_exit_code_in_a_docker_shell(container):
    name, target = container
    argv = ["docker", "exec", "-it", "-e", "HISTFILE=/tmp/commandpilot-history", "-e", "TERM=xterm", name, *target.shell_argv]
    shell = PtyShell(argv)
    try:
        _check_all(shell, target.kind)
        if target.history:
            outcome = shell.run("history", target.kind)
            print(f"\n--- {target.kind}: history の出力（目印つきの行の残り方）---\n{outcome.shown}\n---")
            assert outcome.exit_code == 0
            # 履歴には、目印つきの行が、送った文字のまま残る（目印の部分も履歴に入る）
            assert "commandpilot-end" in outcome.shown
    finally:
        shell.close()
