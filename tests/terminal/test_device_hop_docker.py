"""AI が1台目の Linux から2台目へ ssh で乗り込んで調べ、戻る流れを、本物の Linux（Docker）で確かめる（REQ-65。印 ``lab``。既定では流れない）。

- 実験室のイメージ（``lab/docker``。既定は ``commandpilot-lab-ubuntu:2``。環境変数 ``COMMANDPILOT_TEST_IMAGE_LAB`` で差し替え）で、Docker の中だけのネットワーク
  （``--internal``：外へ出られない）に2台を立てる。2台目は、この試験の中だけ、パスワードで入れるように起動する（入口のスクリプトに引数を渡して設定してから sshd を起動）。
- 1台目へは、擬似端末で ``docker exec`` を開き、それを本物の端末のセッション・ゲートにつなぐ（試験用の ``PtyLink``）。
- 偽の LLM の台本で調べる：乗り込む → ``uname -n`` と ``uptime`` → 戻る。確かめること：自動ログインで入れる・行き先のまっさらな sh が通る・行き先の名前で確かめる・元のプロンプトへ戻る。
- Telnet は手元に無いので試さない。Windows では流さない（擬似端末が無い）。

流さない場合：Windows・docker が無い・Docker が動いていない・イメージが手元に無い（**試験の中でイメージは取りに行かない**）。
流し方：``.venv/bin/python -m pytest -m lab tests/terminal/test_device_hop_docker.py -s``
"""

from __future__ import annotations

import os
import secrets
import select
import shutil
import struct
import subprocess
import sys
import time

import pytest

pytestmark = [pytest.mark.lab, pytest.mark.skipif(sys.platform == "win32", reason="擬似端末（pty）が無い")]

IMAGE = os.environ.get("COMMANDPILOT_TEST_IMAGE_LAB", "commandpilot-lab-ubuntu:2")
USER = "labuser"
PASSWORD = "pw-fake-123"  # 架空（この試験の中だけのコンテナ）
SRC_PROMPT = f"{USER}@hop-src:~$ "
SRC_NAME = "hop-src"
DEST_NAME = "hop-dest"


def _docker_ready() -> None:
    if shutil.which("docker") is None:
        pytest.skip("docker が無い")
    try:
        done = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        pytest.skip("Docker が動いていない")
    if done.returncode != 0:
        pytest.skip("Docker が動いていない")


def _image_present() -> None:
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode != 0:
        pytest.skip(f"イメージが手元に無い（取りに行かない）: {IMAGE}")


def _run(*args: str, check: bool = True, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, check=check, timeout=timeout)


@pytest.fixture
def two_machines():
    """Docker の中だけのネットワークに、1台目（sleep）と2台目（パスワードで入れる sshd）を立てる。終わったら全部消す。"""
    _docker_ready()
    _image_present()
    token = secrets.token_hex(3)
    network = f"commandpilot-hop-{token}"
    names = {SRC_NAME: f"{SRC_NAME}-{token}", DEST_NAME: f"{DEST_NAME}-{token}"}
    created: list[str] = []
    try:
        made = _run("network", "create", "--internal", network, check=False)
        if made.returncode != 0:
            pytest.skip(f"ネットワークを作れない: {made.stderr.decode(errors='replace')[:200]}")
        created.append("network")
        setup = (
            f"echo '{USER}:{PASSWORD}' | chpasswd && "
            "sed -i -e 's/^PasswordAuthentication .*/PasswordAuthentication yes/' -e 's/^AuthenticationMethods .*/AuthenticationMethods password/' /etc/ssh/sshd_config && "
            "mkdir -p /run/sshd && rm -f /etc/ssh/ssh_host_* && ssh-keygen -q -t ed25519 -N '' -f /etc/ssh/ssh_host_ed25519_key && "
            "exec /usr/sbin/sshd -D -e"
        )
        dest = _run(
            "run", "-d", "--rm", "--network", network, "--name", names[DEST_NAME], "--network-alias", DEST_NAME, "--hostname", DEST_NAME,
            IMAGE, "/bin/sh", "-c", setup, check=False,
        )
        if dest.returncode != 0:
            pytest.skip(f"2台目を起動できない: {dest.stderr.decode(errors='replace')[:200]}")
        src = _run(
            "run", "-d", "--rm", "--network", network, "--name", names[SRC_NAME], "--network-alias", SRC_NAME, "--hostname", SRC_NAME,
            IMAGE, "sleep", "900", check=False,
        )
        if src.returncode != 0:
            pytest.skip(f"1台目を起動できない: {src.stderr.decode(errors='replace')[:200]}")
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            ready = _run("exec", names[SRC_NAME], "sh", "-c", f"nc -z {DEST_NAME} 22", check=False)
            if ready.returncode == 0:
                break
            time.sleep(0.5)
        else:
            pytest.skip("2台目の sshd が立ち上がらない")
        _run("exec", "-u", USER, names[SRC_NAME], "sh", "-c", f"mkdir -p ~/.ssh && ssh-keyscan -t ed25519 {DEST_NAME} >> ~/.ssh/known_hosts 2>/dev/null")
        yield names
    finally:
        for name in names.values():
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        subprocess.run(["docker", "network", "rm", network], capture_output=True)


class PtyLink:
    """擬似端末で動くプロセスを、端末のセッションのリンクの形にする（試験の道具）。"""

    def __init__(self, argv: list[str]) -> None:
        import fcntl
        import pty
        import termios

        self._master, slave = pty.openpty()
        fcntl.ioctl(self._master, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        self._process = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, close_fds=True, start_new_session=True)
        os.close(slave)

    def recv(self) -> bytes:
        from commandpilot.terminal.link import LinkClosed

        ready, _, _ = select.select([self._master], [], [], 0.05)
        if not ready:
            if self._process.poll() is not None:
                raise LinkClosed("終わった")
            return b""
        try:
            data = os.read(self._master, 65536)
        except OSError:
            raise LinkClosed("終わった") from None
        if not data:
            raise LinkClosed("終わった")
        return data

    def send(self, data: bytes) -> None:
        os.write(self._master, data)

    def send_break(self) -> None:
        return None

    def set_dtr(self, on: bool) -> None:
        return None

    def set_rts(self, on: bool) -> None:
        return None

    def resize(self, width: int, height: int, *, notify: bool = True) -> None:
        return None

    def is_alive(self) -> bool:
        return self._process.poll() is None

    def close(self) -> None:
        import signal

        try:
            os.killpg(self._process.pid, signal.SIGHUP)
            self._process.wait(timeout=2)
        except Exception:  # noqa: BLE001 - 片づけ
            self._process.kill()
        try:
            os.close(self._master)
        except OSError:
            pass


class RealDevice:
    """流れに渡す「機器」：本物の端末のセッション・見えない画面・ゲートのつなぎを1つにまとめる（FakeDevice と同じ口：``gate_link``・``close``）。"""

    def __init__(self, argv: list[str]) -> None:
        from commandpilot.safety.gate.link import GateLink
        from commandpilot.terminal.screen import ScreenModel
        from commandpilot.terminal.session import RECEIVER_SCREEN_MODEL
        from tests.terminal.fakes import make_session

        self.link = PtyLink(argv)
        self.session, _, self.events = make_session(link=self.link, kind="telnet", start=False)
        self.screen = ScreenModel(80, 24)
        self.session.add_receiver(RECEIVER_SCREEN_MODEL, self.screen.feed)
        self.session.add_resize_handler(self.screen.resize)
        self.gate_link = GateLink(self.session, screen=self.screen, snapshot_seconds=3.0)
        self.session.start()

    def wait_for_prompt(self, prompt: str, timeout: float = 30.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = self.gate_link.screen_state()
            if state is not None and state.last_line.rstrip() == prompt.rstrip():
                return
            time.sleep(0.2)
        raise AssertionError(f"プロンプトが出ない: {prompt!r}")

    def close(self) -> None:
        self.gate_link.close()
        self.session.close()
        self.screen.close()
        self.link.close()


def test_the_ai_hops_from_the_first_machine_to_the_second_investigates_and_comes_back(two_machines, tmp_path, monkeypatch):
    from commandpilot.flows.hop_support import HopSupport
    from commandpilot.safety.classify import load_rules
    from commandpilot.safety.gate.hop import HopLogin
    from commandpilot.settings.devices import model
    from commandpilot.settings.devices.model import DeviceList, Folder
    from tests.flows import investigate_support as support
    from tests.flows.investigate_support import Brain, make_flow_world, plan
    from tests.flows.test_investigate_hop import leave_plan
    from tests.safety.gate.support import make_device

    def devices(profile_id, **_ignored):
        allowed = model.LlmPermission(model.LIST_MODE, (profile_id,))
        prod = Folder("本番", llm_profiles=allowed)
        return DeviceList(
            roots=[prod],
            devices=[
                make_device("core1", ("本番",), host="192.0.2.11", hostname=None, platform="linux", username=USER),
                make_device(DEST_NAME, ("本番",), host=DEST_NAME, hostname=DEST_NAME, platform="linux", username=USER),
            ],
        )

    monkeypatch.setattr(support, "make_devices", lambda profile_id=support.FAKE_PROFILE_ID, **kw: devices(profile_id))
    brain = Brain(plans=[plan(f"ssh {DEST_NAME}"), plan("uname -n"), plan("uptime"), leave_plan(), plan("uname -n"), support.sufficient(1, 2)])
    world = make_flow_world(tmp_path, brain=brain)
    world.device.close()  # 偽の機器は使わない。本物の1台目へ差し替える
    real = RealDevice(["docker", "exec", "-it", "-u", USER, "-e", f"HOME=/home/{USER}", "-e", "TERM=xterm", two_machines[SRC_NAME], "bash", "--norc", "-i"])
    world.device = real
    try:
        real.session.send_keys(f"PS1='{SRC_PROMPT}'\r")
        real.wait_for_prompt(SRC_PROMPT)
        hop = HopSupport(
            rules_for=lambda device: load_rules(device.platform),
            login_for=lambda device: HopLogin(username=USER, read_password=lambda: PASSWORD),
            username_for=lambda device: device.username,
            can_type=False,
        )
        outcome = world.run(hop=hop)
        assert outcome.exit_code == 0, (outcome.stop_reason, outcome.detail)
        entered = world.of("hop_entered")
        assert entered and entered[0]["dest"] == DEST_NAME and entered[0]["accepted"] is True and entered[0]["target"] == "match"  # 行き先の名前で確かめた
        assert [(row["what"], row["by"]) for row in world.of("hop_login")] == [("password", "auto")]  # 自動ログインで入れた
        started = world.of("ai_shell_started")
        assert [row["device"] for row in started] == ["core1", DEST_NAME]  # 行き先でも、まっさらな sh を立ち上げた
        assert all(row["passed"] for row in world.of("ai_shell_checked"))
        outputs = [row.get("output", "") for row in world.of("output_received")]
        assert any(DEST_NAME in text for text in outputs)  # 行き先で uname -n した（2台目の名前）
        assert world.of("hop_left")[0]["ok"] is True
        real.wait_for_prompt(SRC_PROMPT, timeout=10)  # 元のプロンプトへ戻っている
        assert PASSWORD not in str(world.records())
    finally:
        real.close()
