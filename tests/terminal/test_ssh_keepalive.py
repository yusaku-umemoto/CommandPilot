"""キープアライブ（REQ-17。ADR-0011 決定5：SSH と TCP の層だけ。端末へキーは送らない）。

SSH はトランスポートのキープアライブ（踏み台の各段も、その段の秒で）。0 は付けない。Telnet は TCP の `SO_KEEPALIVE`。
偽の SSH サーバー（127.0.0.1）。値はすべて架空。
"""

from __future__ import annotations

import socket
import time
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.terminal.link import KexCapturingTransport, TelnetLink
from commandpilot.terminal.link import ssh as ssh_module
from commandpilot.terminal.session import SshTarget, open_session
from tests.terminal.fake_ssh_hosts import PASSWORD, USERNAME, FakeSshHost, record_host_key


@pytest.fixture
def servers():
    hosts: list[FakeSshHost] = []

    def make(**kwargs) -> FakeSshHost:
        host = FakeSshHost(**kwargs)
        hosts.append(host)
        return host

    yield make
    for host in hosts:
        host.close()


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """`Transport.set_keepalive` が呼ばれた秒を、呼ばれた順に集める（本物の動きも残す）。"""
    calls: list[int] = []
    original = KexCapturingTransport.set_keepalive

    def recording(self, interval):  # noqa: ANN001, ANN202
        calls.append(interval)
        return original(self, interval)

    monkeypatch.setattr(KexCapturingTransport, "set_keepalive", recording)
    return calls


def target_of(host: FakeSshHost, name: str, **kwargs) -> SshTarget:
    return SshTarget("127.0.0.1", USERNAME, port=host.port, name=name, **kwargs)


def prepare(tmp_path: Path, *hosts: FakeSshHost) -> Path:
    known = tmp_path / "known_hosts.json"
    for index, host in enumerate(hosts):
        record_host_key(known, host, device=f"host{index}")
    return known


def test_the_default_is_thirty_seconds(servers, tmp_path: Path, spy):
    host = servers()
    session = open_session(target_of(host, "core1"), password=PASSWORD, known_hosts=prepare(tmp_path, host))
    session.close()
    assert spy == [30]
    assert SshTarget("192.0.2.1", USERNAME).keepalive_seconds == 30
    assert ssh_module.SSH_KEEPALIVE_SECONDS == 30


def test_the_seconds_are_set_on_the_transport(servers, tmp_path: Path, spy):
    host = servers()
    session = open_session(target_of(host, "core1", keepalive_seconds=45), password=PASSWORD,
                           known_hosts=prepare(tmp_path, host))
    session.close()
    assert spy == [45]


def test_zero_means_no_keepalive(servers, tmp_path: Path, spy):
    host = servers()
    session = open_session(target_of(host, "core1", keepalive_seconds=0), password=PASSWORD,
                           known_hosts=prepare(tmp_path, host))
    session.close()
    assert spy == []  # 設定されない


def test_each_stage_uses_its_own_seconds_and_zero_is_skipped_per_stage(servers, tmp_path: Path, spy):
    b1 = servers(relay=True, password="Jump-Pass-One")
    b2 = servers(relay=True, password="Jump-Pass-Two")
    device = servers()
    known = prepare(tmp_path, b1, b2, device)
    from commandpilot.terminal.ssh_open import SshPrompts

    target = replace(target_of(device, "core1", keepalive_seconds=20),
                     jumps=(target_of(b1, "bastion01", keepalive_seconds=10), target_of(b2, "bastion02", keepalive_seconds=0)))
    prompts = SshPrompts(password=lambda stage: {1: "Jump-Pass-One", 2: "Jump-Pass-Two"}[stage.index])
    session = open_session(target, password=PASSWORD, known_hosts=known, prompts=prompts)
    session.close()
    assert spy == [10, 20]  # 踏み台の1段目 10 秒・2段目は 0 でなし・機器 20 秒


def test_the_host_key_fetch_does_not_set_a_keepalive(servers, tmp_path: Path, spy):
    from commandpilot.terminal.ssh_errors import UnknownHostKey

    host = servers()
    with pytest.raises(UnknownHostKey):
        open_session(target_of(host, "core1"), password=PASSWORD, known_hosts=tmp_path / "known_hosts.json")
    assert spy == []


def test_keepalive_is_a_transport_request_and_no_key_reaches_the_terminal(servers, tmp_path: Path):
    host = servers()
    session = open_session(target_of(host, "core1", keepalive_seconds=1), password=PASSWORD,
                           known_hosts=prepare(tmp_path, host))
    session.start()
    try:
        host.wait_channel()
        assert host.wait_for(lambda: "keepalive@lag.net" in host.global_requests, timeout=4.0)
        time.sleep(0.2)
        assert bytes(host.received) == b""  # 端末へは何も送っていない
    finally:
        session.close()


def test_no_keepalive_request_is_sent_when_zero(servers, tmp_path: Path):
    host = servers()
    session = open_session(target_of(host, "core1", keepalive_seconds=0), password=PASSWORD,
                           known_hosts=prepare(tmp_path, host))
    session.start()
    try:
        host.wait_channel()
        time.sleep(1.5)
        assert host.global_requests == []
    finally:
        session.close()


def test_telnet_keeps_the_tcp_keepalive_option_on():
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    try:
        link = TelnetLink.open("127.0.0.1", listener.getsockname()[1])
        try:
            assert link.sock.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE) != 0
        finally:
            link.close()
    finally:
        listener.close()
