"""認証の待ち時間（REQ-20）：機器の段・踏み台の段の認証を 120 秒まで待つ（paramiko の既定は 30 秒）。偽の SSH サーバー（127.0.0.1）。"""

from __future__ import annotations

from pathlib import Path

import paramiko
import pytest

from commandpilot.gui.asker import ANSWER_TIMEOUT_SECONDS
from commandpilot.terminal.link.ssh import AUTH_TIMEOUT_SECONDS
from commandpilot.terminal.session import SshTarget, open_session
from commandpilot.terminal.ssh_open import SshPrompts
from tests.terminal.fake_ssh_hosts import PASSWORD, USERNAME, FakeSshHost, record_host_key


@pytest.fixture
def hosts():
    made: list[FakeSshHost] = []

    def make(**options) -> FakeSshHost:
        host = FakeSshHost(**options)
        made.append(host)
        return host

    yield make
    for host in made:
        host.close()


def test_the_auth_timeout_is_120_seconds_and_the_asker_waits_the_same_time():
    assert AUTH_TIMEOUT_SECONDS == 120
    assert ANSWER_TIMEOUT_SECONDS == AUTH_TIMEOUT_SECONDS  # 小さな窓で答えを待つ時間と、接続の部品の待ち時間は同じ


def test_the_device_stage_and_the_jump_stage_both_use_the_longer_wait(hosts, tmp_path: Path, monkeypatch):
    seen: list[float] = []
    original = paramiko.SSHClient.connect

    def spy(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        seen.append(self.get_transport().auth_timeout)  # 認証のときに効いていた待ち時間
        return result

    monkeypatch.setattr(paramiko.SSHClient, "connect", spy)
    target_host = hosts()
    jump_host = hosts(relay=True)
    known = tmp_path / "known_hosts.json"
    record_host_key(known, target_host, device="target")
    record_host_key(known, jump_host, device="jump")
    target = SshTarget(host="127.0.0.1", port=target_host.port, username=USERNAME, name="target",
                       jumps=(SshTarget(host="127.0.0.1", port=jump_host.port, username=USERNAME, name="jump"),))
    session = open_session(target, known_hosts=known, password=PASSWORD,
                           prompts=SshPrompts(password=lambda stage: PASSWORD))  # 踏み台の段のパスワードは聞く関数で渡す
    session.close()
    assert len(seen) == 2  # 踏み台の段と機器の段
    assert seen == [AUTH_TIMEOUT_SECONDS, AUTH_TIMEOUT_SECONDS]


def test_the_wait_applies_to_a_single_device_without_a_jump_host(hosts, tmp_path: Path):
    host = hosts()
    known = tmp_path / "known_hosts.json"
    record_host_key(known, host)
    session = open_session(SshTarget(host="127.0.0.1", port=host.port, username=USERNAME), known_hosts=known,
                           password=PASSWORD)
    try:
        transport = session._channel.link._client.get_transport()
        assert transport.auth_timeout == AUTH_TIMEOUT_SECONDS
    finally:
        session.close()
