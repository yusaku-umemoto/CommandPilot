"""AI が別の機器を調べるときの道の選び方を、本物の Linux（Docker）で確かめる（REQ-67。印 ``lab``。既定では流れない）。

実験室のイメージ（``lab/docker``。既定は ``commandpilot-lab-ubuntu:2``。環境変数 ``COMMANDPILOT_TEST_IMAGE_LAB`` で差し替え）で、2台目を2通り立てる。

- **経路 A の2台目**：PC（この試験）から ``127.0.0.1`` の公開ポートで届く。外へ出られるネットワーク（通常のブリッジ）に置く（ポートを公開するため）。
  試験の中でも、外へは出ない（公開は 127.0.0.1 だけ）。
- **経路 B の2台目**：1台目と同じ内部のネットワーク（``--internal``）にだけいて、PC からは名前を引けない。経路 A は「名前を引けない」（届かない）で失敗し、
  今の機器（1台目）から乗り込む。
- ホストキーは、試験が人の代わりに受け入れて記録する（経路 A）。経路 B の2台目のキーは、1台目の ``known_hosts`` に先に入れる（ssh が聞かないように）。
- 2台目は、この試験の中だけパスワードで入れるように起動する。1台目へは擬似端末で ``docker exec`` を開き、本物の端末のセッション・ゲートにつなぐ
  （``test_device_hop_docker.py`` の ``PtyLink``・``RealDevice`` を使う）。LLM は偽の台本。

流さない場合：Windows・docker が無い・Docker が動いていない・イメージが手元に無い（**試験の中でイメージは取りに行かない**）。
流し方：``.venv/bin/python -m pytest -m lab tests/terminal/test_device_path_docker.py -s``
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import time

import pytest

from tests.terminal.test_device_hop_docker import (
    PASSWORD,
    USER,
    RealDevice,
    _docker_ready,
    _image_present,
    _run,
)

pytestmark = [pytest.mark.lab, pytest.mark.skipif(sys.platform == "win32", reason="擬似端末（pty）が無い")]

IMAGE = os.environ.get("COMMANDPILOT_TEST_IMAGE_LAB", "commandpilot-lab-ubuntu:2")
SRC_NAME = "path-src"
A_NAME = "path-dest-a"  # PC から 127.0.0.1 の公開ポートで届く
B_NAME = "path-dest-b"  # 1台目の中からだけ届く（PC からは名前を引けない）
SRC_PROMPT = f"{USER}@{SRC_NAME}:~$ "

SETUP = (
    f"echo '{USER}:{PASSWORD}' | chpasswd && "
    "sed -i -e 's/^PasswordAuthentication .*/PasswordAuthentication yes/' -e 's/^AuthenticationMethods .*/AuthenticationMethods password/' /etc/ssh/sshd_config && "
    "mkdir -p /run/sshd && rm -f /etc/ssh/ssh_host_* && ssh-keygen -q -t ed25519 -N '' -f /etc/ssh/ssh_host_ed25519_key && "
    "exec /usr/sbin/sshd -D -e"
)


@pytest.fixture
def machines():
    """1台目（内部のネットワークだけ）・経路 A の2台目（公開ポートつき）・経路 B の2台目（内部のネットワークだけ）を立てる。終わったら全部消す。"""
    _docker_ready()
    _image_present()
    token = secrets.token_hex(3)
    internal, outside = f"commandpilot-path-in-{token}", f"commandpilot-path-out-{token}"
    names = {key: f"{key}-{token}" for key in (SRC_NAME, A_NAME, B_NAME)}
    try:
        for network, extra in ((internal, ["--internal"]), (outside, [])):
            made = _run("network", "create", *extra, network, check=False)
            if made.returncode != 0:
                pytest.skip(f"ネットワークを作れない: {made.stderr.decode(errors='replace')[:200]}")
        dest_a = _run(
            "run", "-d", "--rm", "--network", outside, "-p", "127.0.0.1::22", "--name", names[A_NAME], "--hostname", A_NAME,
            IMAGE, "/bin/sh", "-c", SETUP, check=False,
        )
        dest_b = _run(
            "run", "-d", "--rm", "--network", internal, "--name", names[B_NAME], "--network-alias", B_NAME, "--hostname", B_NAME,
            IMAGE, "/bin/sh", "-c", SETUP, check=False,
        )
        src = _run(
            "run", "-d", "--rm", "--network", internal, "--name", names[SRC_NAME], "--network-alias", SRC_NAME, "--hostname", SRC_NAME,
            IMAGE, "sleep", "900", check=False,
        )
        for label, done in (("経路 A の2台目", dest_a), ("経路 B の2台目", dest_b), ("1台目", src)):
            if done.returncode != 0:
                pytest.skip(f"{label}を起動できない: {done.stderr.decode(errors='replace')[:200]}")
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if _run("exec", names[SRC_NAME], "sh", "-c", f"nc -z {B_NAME} 22", check=False).returncode == 0:
                break
            time.sleep(0.5)
        else:
            pytest.skip("経路 B の2台目の sshd が立ち上がらない")
        published = _run("port", names[A_NAME], "22/tcp", check=False).stdout.decode().strip().splitlines()
        if not published:
            pytest.skip("経路 A の2台目の公開ポートが分からない")
        port = int(published[0].rsplit(":", 1)[1])
        _run("exec", "-u", USER, names[SRC_NAME], "sh", "-c", f"mkdir -p ~/.ssh && ssh-keyscan -t ed25519 {B_NAME} >> ~/.ssh/known_hosts 2>/dev/null")
        yield names, port
    finally:
        for name in names.values():
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        for network in (internal, outside):
            subprocess.run(["docker", "network", "rm", network], capture_output=True)


def _world(tmp_path, monkeypatch, port: int, plans):  # noqa: ANN001, ANN202
    from commandpilot.settings.devices import model
    from commandpilot.settings.devices.model import DeviceList, Folder
    from tests.flows import investigate_support as support
    from tests.flows.investigate_support import Brain, make_flow_world
    from tests.safety.gate.support import make_device

    def devices(profile_id, **_ignored):
        prod = Folder("本番", llm_profiles=model.LlmPermission(model.LIST_MODE, (profile_id,)))
        return DeviceList(
            roots=[prod],
            devices=[
                make_device("core1", ("本番",), host="192.0.2.11", hostname=None, platform="linux", username=USER),
                make_device(A_NAME, ("本番",), host="127.0.0.1", port=port, hostname=A_NAME, platform="linux", username=USER),
                make_device(B_NAME, ("本番",), host=B_NAME, hostname=B_NAME, platform="linux", username=USER),
            ],
        )

    monkeypatch.setattr(support, "make_devices", lambda profile_id=support.FAKE_PROFILE_ID, **kw: devices(profile_id))
    return make_flow_world(tmp_path, brain=Brain(plans=plans)), devices(support.FAKE_PROFILE_ID)


def _opening(devices, tmp_path):  # noqa: ANN001, ANN202
    """経路 A の開く口（CLI と同じ ``CliHopOpening``）。ホストキーは、人の代わりにこの試験が受け入れて記録する。"""
    from commandpilot.cli.hop_open import CliHopOpening
    from commandpilot.terminal.host_key_accept import accept_host_key
    from commandpilot.terminal.open_terminal import LogSettings, open_terminal
    from commandpilot.terminal.ssh_errors import UnknownHostKey
    from commandpilot.tools import open_device as opening

    def accepting(target, **kwargs):  # noqa: ANN001, ANN003, ANN202
        try:
            return open_terminal(target, **kwargs)
        except UnknownHostKey as exc:
            accept_host_key(kwargs["known_hosts"], exc, audit=lambda host: None)
            return open_terminal(target, **kwargs)

    def opener(devices_, device, **kwargs):  # noqa: ANN001, ANN003, ANN202
        return opening.open_device(devices_, device, opener=accepting, **kwargs)

    args = dict(log_settings=LogSettings(tmp_path / "logs", timestamps=False), known_hosts=tmp_path / "known_hosts.json", book=None, ask_secret=lambda prompt: PASSWORD)
    return CliHopOpening(devices, opener=opener, open_args=args)


def _run_world(world, devices, opening, src_container):  # noqa: ANN001, ANN202
    from commandpilot.flows.hop_support import HopSupport
    from commandpilot.safety.classify import load_rules
    from commandpilot.safety.gate.hop import HopLogin

    world.device.close()  # 偽の機器は使わない。本物の1台目へ差し替える
    real = RealDevice(["docker", "exec", "-it", "-u", USER, "-e", f"HOME=/home/{USER}", "-e", "TERM=xterm", src_container, "bash", "--norc", "-i"])
    world.device = real
    real.session.send_keys(f"PS1='{SRC_PROMPT}'\r")
    real.wait_for_prompt(SRC_PROMPT)
    hop = HopSupport(
        rules_for=lambda device: load_rules(device.platform),
        login_for=lambda device: HopLogin(username=USER, read_password=lambda: PASSWORD),
        username_for=lambda device: device.username,
        can_type=False, find_open=opening.find_open, open_new=opening.open_new,
    )
    try:
        outcome = world.run(hop=hop)
    finally:
        opening.close_all()
    return real, outcome


def test_route_a_reaches_the_second_machine_from_the_pc_and_route_b_reaches_the_one_only_the_first_can_see(machines, tmp_path, monkeypatch):
    from tests.flows import investigate_support as support
    from tests.flows.investigate_support import plan
    from tests.flows.test_investigate_hop import leave_plan

    names, port = machines
    plans = [
        plan(f"ssh {A_NAME}"), plan("uname -n"), leave_plan(),  # 経路 A：PC から公開ポートで届く2台目
        plan(f"ssh {B_NAME}"), plan("uname -n"), leave_plan(),  # 経路 B：名前を引けない → 1台目から乗り込む
        support.sufficient(1, 2),
    ]
    world, devices = _world(tmp_path, monkeypatch, port, plans)
    opening = _opening(devices, tmp_path)
    real, outcome = _run_world(world, devices, opening, names[SRC_NAME])
    try:
        assert outcome.exit_code == 0, (outcome.stop_reason, outcome.detail)
        routes = world.of("hop_route")
        assert [row["route"] for row in routes] == ["tab", "in_session"]  # A は新しい接続・B は今の機器から
        assert routes[1]["route_failure"] == "dns"  # 経路 B の2台目は、PC から名前を引けないので「届かない」
        entered = world.of("hop_entered")
        assert [row["dest"] for row in entered] == [A_NAME, B_NAME] and all(row["accepted"] and row["target"] == "match" for row in entered)
        outputs = [row.get("output", "") for row in world.of("output_received")]
        assert any(A_NAME in text for text in outputs) and any(B_NAME in text for text in outputs)
        assert [row["ok"] for row in world.of("hop_left")] == [True, True]
        real.wait_for_prompt(SRC_PROMPT, timeout=10)  # 1台目のプロンプトへ戻っている
        assert PASSWORD not in str(world.records())
    finally:
        real.close()
