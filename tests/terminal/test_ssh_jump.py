"""多段の踏み台（REQ-17。ADR-0007 決定2）。偽の SSH サーバーを3台（127.0.0.1）立てる。値はすべて架空。

踏み台役のサーバーは `direct-tcpip` を受けて次のサーバーへつなぐ。各段で、その段の認証とホスト鍵の確かめを行う。
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.terminal.errors import LoginFailed, Unreachable
from commandpilot.terminal.host_key_accept import accept_host_key
from commandpilot.terminal.link import SshHop
from commandpilot.terminal.session import SshTarget, open_session
from commandpilot.terminal.ssh_errors import ChangedHostKey, StageLoginFailed, StageUnreachable, UnknownHostKey
from commandpilot.terminal.ssh_open import MAX_JUMPS, SshPrompts, check_ssh_chain
from tests.terminal.fake_ssh_hosts import USERNAME, FakeSshHost, make_key, no_audit, record_host_key
from tests.terminal.fakes import Collector, wait_until

PW_ONE = "Jump-Pass-One"
PW_TWO = "Jump-Pass-Two"
PW_DEVICE = "Device-Pass-Three"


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
def known(tmp_path: Path) -> Path:
    return tmp_path / "known_hosts.json"


def hop(host: FakeSshHost, name: str, **kwargs) -> SshTarget:
    return SshTarget("127.0.0.1", USERNAME, port=host.port, name=name, **kwargs)


def chain(device: FakeSshHost, *jumps: tuple[FakeSshHost, str]) -> SshTarget:
    return replace(hop(device, "core1"), jumps=tuple(hop(h, n) for h, n in jumps))


def prompts_for(passwords: dict[int, str], asked: list[int] | None = None) -> SshPrompts:
    def password(stage) -> str:
        if asked is not None:
            asked.append(stage.index)
        return passwords[stage.index]

    return SshPrompts(password=password)


def three(servers):
    bastion1 = servers(relay=True, password=PW_ONE)
    bastion2 = servers(relay=True, password=PW_TWO)
    device = servers(password=PW_DEVICE)
    return bastion1, bastion2, device


def record_all(known: Path, *pairs: tuple[FakeSshHost, str]) -> None:
    for host, name in pairs:
        record_host_key(known, host, device=name)


# ---- 通す ----


def test_two_jumps_and_a_device_pass_typing_and_receiving(servers, known):
    b1, b2, device = three(servers)
    record_all(known, (b1, "bastion01"), (b2, "bastion02"), (device, "core1"))
    asked: list[int] = []
    session = open_session(chain(device, (b1, "bastion01"), (b2, "bastion02")), password=PW_DEVICE, known_hosts=known,
                           prompts=prompts_for({1: PW_ONE, 2: PW_TWO}, asked))
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    try:
        device.send(b"core1# ")
        assert wait_until(lambda: log.text == "core1# ")
        session.send_keys("show version\r")
        assert device.wait_for(lambda: bytes(device.received) == b"show version\r")
        assert session.kind == "ssh"
    finally:
        session.close()
    assert asked == [1, 2]  # 踏み台の段のパスワードは段ごとに聞く（機器の段は password の引数）
    assert b1.forwards == [("127.0.0.1", b2.port)]
    assert b2.forwards == [("127.0.0.1", device.port)]
    assert device.forwards == []
    for host in (b1, b2, device):
        assert host.auth_log == ["password"]  # 各段で、その段の認証
    assert device.pty_requests == [("xterm-256color", 80, 24)]  # 端末を開くのは機器だけ
    assert b1.pty_requests == [] and b2.pty_requests == []


def test_one_jump_and_a_device_pass(servers, known):
    bastion = servers(relay=True, password=PW_ONE)
    device = servers(password=PW_DEVICE)
    record_all(known, (bastion, "bastion01"), (device, "core1"))
    session = open_session(chain(device, (bastion, "bastion01")), password=PW_DEVICE, known_hosts=known,
                           prompts=prompts_for({1: PW_ONE}))
    session.start()
    try:
        session.send_keys("x")
        assert device.wait_for(lambda: bytes(device.received) == b"x")
    finally:
        session.close()
    assert bastion.forwards == [("127.0.0.1", device.port)]


def test_each_stage_can_use_its_own_public_key(servers, known, tmp_path: Path):
    key_path = tmp_path / "id_jump"
    key = make_key("ed25519", key_path)
    bastion = servers(relay=True, methods=("publickey",), authorized_keys=[key])
    device = servers(password=PW_DEVICE)
    record_all(known, (bastion, "bastion01"), (device, "core1"))
    target = replace(hop(device, "core1"), jumps=(hop(bastion, "bastion01", key_file=str(key_path)),))
    session = open_session(target, password=PW_DEVICE, known_hosts=known)
    session.close()
    assert bastion.auth_log == ["publickey"]
    assert device.auth_log == ["password"]


def test_closing_closes_every_stage(servers, known):
    b1, b2, device = three(servers)
    record_all(known, (b1, "bastion01"), (b2, "bastion02"), (device, "core1"))
    session = open_session(chain(device, (b1, "bastion01"), (b2, "bastion02")), password=PW_DEVICE, known_hosts=known,
                           prompts=prompts_for({1: PW_ONE, 2: PW_TWO}))
    session.start()
    assert all(h.active_transports() >= 1 for h in (b1, b2, device))
    session.close()
    for host in (b1, b2, device):
        assert host.wait_for(lambda h=host: h.active_transports() == 0), "段が閉じていない"


def test_the_link_closes_the_device_first_and_the_jumps_in_reverse_order(servers, known):
    b1, b2, device = three(servers)
    record_all(known, (b1, "bastion01"), (b2, "bastion02"), (device, "core1"))
    session = open_session(chain(device, (b1, "bastion01"), (b2, "bastion02")), password=PW_DEVICE, known_hosts=known,
                           prompts=prompts_for({1: PW_ONE, 2: PW_TWO}))
    link = session._channel.link
    order: list[str] = []
    upstream = link._upstream
    assert len(upstream) == 2 and all(isinstance(item, SshHop) for item in upstream)
    names = {id(upstream[0]): "bastion01", id(upstream[1]): "bastion02"}
    for item in upstream:
        original = item.close
        item.close = lambda item=item, original=original: (order.append(names[id(item)]), original())[1]  # type: ignore[method-assign]
    link.close()
    assert order == ["bastion02", "bastion01"]  # 機器 → 踏み台の逆順
    session.close()


# ---- どの段か ----


def test_an_unknown_key_at_the_second_stage_names_the_stage_and_the_device(servers, known):
    b1, b2, device = three(servers)
    record_all(known, (b1, "bastion01"), (device, "core1"))  # 2段目の記録だけ無い
    target = chain(device, (b1, "bastion01"), (b2, "bastion02"))
    with pytest.raises(UnknownHostKey) as caught:
        open_session(target, password=PW_DEVICE, known_hosts=known, prompts=prompts_for({1: PW_ONE, 2: PW_TWO}))
    exc = caught.value
    assert (exc.stage.index, exc.stage.count) == (2, 3)
    assert exc.device_name == "bastion02" and exc.stage.device == "bastion02"
    assert exc.target == f"127.0.0.1:{b2.port}"
    assert "2/3段目" in str(exc) and "bastion02" in str(exc)
    assert b1.auth_log == ["password"]  # 1段目は、そこを通るために認証している
    assert b2.auth_log == [] and device.connections == 0  # 2段目は認証しない・3段目へは進まない
    assert b1.forwards == [("127.0.0.1", b2.port)]
    for host in (b1, b2):
        assert host.wait_for(lambda h=host: h.active_transports() == 0)  # 開いた分は全部閉じている


def test_accepting_each_unknown_key_in_turn_then_opening(servers, known):
    b1, b2, device = three(servers)
    target = chain(device, (b1, "bastion01"), (b2, "bastion02"))
    seen: list[int] = []
    for _ in range(3):
        with pytest.raises(UnknownHostKey) as caught:
            open_session(target, password=PW_DEVICE, known_hosts=known, prompts=prompts_for({1: PW_ONE, 2: PW_TWO}))
        seen.append(caught.value.stage.index)
        accept_host_key(known, caught.value, audit=no_audit)  # 人が受け入れる口
    assert seen == [1, 2, 3]
    session = open_session(target, password=PW_DEVICE, known_hosts=known, prompts=prompts_for({1: PW_ONE, 2: PW_TWO}))
    session.close()


def test_a_changed_key_at_the_second_stage_names_the_stage(servers, known):
    b1, b2, device = three(servers)
    record_all(known, (b1, "bastion01"), (b2, "bastion02"), (device, "core1"))
    b2.replace_host_key(make_key("ed25519"))
    with pytest.raises(ChangedHostKey) as caught:
        open_session(chain(device, (b1, "bastion01"), (b2, "bastion02")), password=PW_DEVICE, known_hosts=known,
                     prompts=prompts_for({1: PW_ONE, 2: PW_TWO}))
    exc = caught.value
    assert (exc.stage.index, exc.stage.count, exc.stage.device) == (2, 3, "bastion02")
    assert exc.expected_fingerprint != exc.actual_fingerprint
    assert f'"127.0.0.1:{b2.port}"' in str(exc) and str(known) in str(exc)
    assert b2.auth_log == [] and device.connections == 0


def test_a_changed_key_at_the_device_stage_names_the_last_stage(servers, known):
    b1, b2, device = three(servers)
    record_all(known, (b1, "bastion01"), (b2, "bastion02"), (device, "core1"))
    device.replace_host_key(make_key("ecdsa"))
    with pytest.raises(ChangedHostKey) as caught:
        open_session(chain(device, (b1, "bastion01"), (b2, "bastion02")), password=PW_DEVICE, known_hosts=known,
                     prompts=prompts_for({1: PW_ONE, 2: PW_TWO}))
    assert (caught.value.stage.index, caught.value.stage.count, caught.value.stage.device) == (3, 3, "core1")
    assert device.auth_log == []


@pytest.mark.parametrize(("wrong", "expected_stage"), [(1, 1), (2, 2)])
def test_a_login_failure_in_a_middle_stage_names_the_stage(servers, known, wrong: int, expected_stage: int):
    b1, b2, device = three(servers)
    record_all(known, (b1, "bastion01"), (b2, "bastion02"), (device, "core1"))
    passwords = {1: PW_ONE, 2: PW_TWO}
    passwords[wrong] = "Wrong-Pass-77"
    with pytest.raises(LoginFailed) as caught:
        open_session(chain(device, (b1, "bastion01"), (b2, "bastion02")), password=PW_DEVICE, known_hosts=known,
                     prompts=prompts_for(passwords))
    exc = caught.value
    assert isinstance(exc, StageLoginFailed) and exc.stage.index == expected_stage and exc.stage.count == 3
    assert f"{expected_stage}/3段目" in str(exc)
    assert "Wrong-Pass-77" not in str(exc) and "Wrong-Pass-77" not in repr(exc)
    assert device.connections == 0  # 機器の段へは進んでいない
    assert b2.connections == (0 if expected_stage == 1 else 1)


def test_a_login_failure_at_the_device_names_the_last_stage(servers, known):
    b1, b2, device = three(servers)
    record_all(known, (b1, "bastion01"), (b2, "bastion02"), (device, "core1"))
    with pytest.raises(StageLoginFailed) as caught:
        open_session(chain(device, (b1, "bastion01"), (b2, "bastion02")), password="Wrong-Pass-77", known_hosts=known,
                     prompts=prompts_for({1: PW_ONE, 2: PW_TWO}))
    assert caught.value.stage.index == 3 and caught.value.stage.device == "core1"
    for host in (b1, b2, device):
        assert host.wait_for(lambda h=host: h.active_transports() == 0)


def test_a_jump_that_will_not_forward_is_unreachable_at_the_next_stage(servers, known):
    bastion = servers(relay=False, password=PW_ONE)
    device = servers(password=PW_DEVICE)
    record_all(known, (bastion, "bastion01"), (device, "core1"))
    with pytest.raises(Unreachable) as caught:
        open_session(chain(device, (bastion, "bastion01")), password=PW_DEVICE, known_hosts=known,
                     prompts=prompts_for({1: PW_ONE}))
    assert isinstance(caught.value, StageUnreachable) and caught.value.stage.index == 2
    assert device.connections == 0
    assert bastion.wait_for(lambda: bastion.active_transports() == 0)


def test_the_next_stage_being_down_is_unreachable_with_its_stage(servers, known):
    bastion = servers(relay=True, password=PW_ONE)
    device = servers(password=PW_DEVICE)
    record_all(known, (bastion, "bastion01"), (device, "core1"))
    device.close()  # 機器が落ちている
    with pytest.raises(Unreachable) as caught:
        open_session(chain(device, (bastion, "bastion01")), password=PW_DEVICE, known_hosts=known,
                     prompts=prompts_for({1: PW_ONE}))
    assert isinstance(caught.value, StageUnreachable) and caught.value.stage.index == 2
    assert bastion.wait_for(lambda: bastion.active_transports() == 0)


def test_the_first_stage_being_down_is_unreachable_at_stage_one(servers, known):
    bastion = servers(relay=True)
    device = servers()
    record_all(known, (bastion, "bastion01"), (device, "core1"))
    bastion.close()
    with pytest.raises(StageUnreachable) as caught:
        open_session(chain(device, (bastion, "bastion01")), password=PW_DEVICE, known_hosts=known,
                     prompts=prompts_for({1: PW_ONE}))
    assert caught.value.stage.index == 1 and caught.value.reason == "connect_failed"


def test_a_single_stage_failure_reports_stage_one_of_one(servers, known):
    device = servers(password=PW_DEVICE)
    record_all(known, (device, "core1"))
    with pytest.raises(StageLoginFailed) as caught:
        open_session(hop(device, "core1"), password="Wrong-Pass-77", known_hosts=known)
    assert (caught.value.stage.index, caught.value.stage.count) == (1, 1)


# ---- 並びの確かめ（つなぐ前に ValueError） ----


def make_chain(count: int, *, names: list[str] | None = None) -> SshTarget:
    jumps = tuple(
        SshTarget(f"192.0.2.{10 + i}", USERNAME, name=(names[i] if names else f"bastion{i + 1:02d}"))
        for i in range(count)
    )
    return SshTarget("198.51.100.1", USERNAME, name="core1", jumps=jumps)


def test_up_to_five_jumps_are_accepted():
    hops = check_ssh_chain(make_chain(MAX_JUMPS))
    assert len(hops) == MAX_JUMPS + 1 and hops[-1].name == "core1"
    assert MAX_JUMPS == 5


def test_six_jumps_are_a_value_error():
    with pytest.raises(ValueError):
        check_ssh_chain(make_chain(MAX_JUMPS + 1))


@pytest.mark.parametrize("names", [["bastion01", "bastion01"], ["bastion01", "BASTION01"], ["core1", "bastion02"],
                                   ["bastion01", "Core1"]])
def test_the_same_device_twice_is_a_value_error(names):
    """踏み台どうしの重なりも、機器自身が踏み台に入っているのも（名前は大文字小文字を区別しない）。"""
    with pytest.raises(ValueError):
        check_ssh_chain(make_chain(2, names=names))


def test_the_same_address_twice_is_a_value_error():
    target = SshTarget("192.0.2.1", USERNAME, name="core1",
                       jumps=(SshTarget("192.0.2.1", USERNAME, name="other"),))
    with pytest.raises(ValueError):
        check_ssh_chain(target)


def test_a_jump_with_its_own_jumps_is_a_value_error():
    inner = SshTarget("192.0.2.9", USERNAME, name="inner")
    nested = SshTarget("192.0.2.10", USERNAME, name="bastion01", jumps=(inner,))
    with pytest.raises(ValueError):
        check_ssh_chain(SshTarget("198.51.100.1", USERNAME, name="core1", jumps=(nested,)))


@pytest.mark.parametrize("value", [-1, True, 1.5, "30"])
def test_a_bad_keepalive_is_a_value_error(value):
    with pytest.raises(ValueError):
        check_ssh_chain(SshTarget("192.0.2.1", USERNAME, keepalive_seconds=value))  # type: ignore[arg-type]


def test_a_bad_chain_is_a_value_error_before_connecting(servers, known):
    bastion = servers(relay=True)
    device = servers()
    record_all(known, (bastion, "bastion01"), (device, "core1"))
    target = replace(hop(device, "core1"), jumps=(hop(bastion, "bastion01"), hop(bastion, "Bastion01")))
    with pytest.raises(ValueError):
        open_session(target, password=PW_DEVICE, known_hosts=known)
    assert bastion.connections == 0 and device.connections == 0


def test_a_passwordless_jump_without_a_prompt_function_fails_at_stage_one(servers, known):
    b1, b2, device = three(servers)
    record_all(known, (b1, "bastion01"), (b2, "bastion02"), (device, "core1"))
    with pytest.raises(StageLoginFailed) as caught:
        open_session(chain(device, (b1, "bastion01"), (b2, "bastion02")), password=PW_DEVICE, known_hosts=known)
    assert caught.value.stage.index == 1 and "試せる方式がなかった" in str(caught.value)
