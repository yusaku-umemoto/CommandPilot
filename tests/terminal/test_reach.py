"""接続の失敗の見分け（REQ-67。ADR-0036 決定1・2）と、TCP の接続の待ち（自動で試すときだけ段ごとに5秒）。

「届かない」だけが、経路 B（今の機器からの乗り込み）へ進んでよい。それ以外は止めて人に聞く。値はすべて架空。127.0.0.1 の偽のサーバーだけを使う。
"""

from __future__ import annotations

import errno
import socket
from dataclasses import replace
from pathlib import Path

import paramiko
import pytest
from paramiko.ssh_exception import BadHostKeyException, ChannelException, IncompatiblePeer, NoValidConnectionsError

from commandpilot.terminal import reach
from commandpilot.terminal.connect_text import describe_connect_error
from commandpilot.terminal.errors import HostKeyMismatch, LoginFailed, Unreachable
from commandpilot.terminal.link import CONNECT_TIMEOUT
from commandpilot.terminal.reach import Reach, classify_reach, make_reach, reach_of
from commandpilot.terminal.session import SshTarget, TelnetTarget, open_session
from commandpilot.terminal.ssh_errors import ChangedHostKey, StageInfo, StageLoginFailed, StageUnreachable, UnknownHostKey
from commandpilot.terminal.ssh_open import SshPrompts
from tests.terminal.fake_ssh_hosts import USERNAME, FakeSshHost, record_host_key

STAGE = StageInfo(1, 1, "core1", "192.0.2.10:22")


def chained(outer: BaseException, inner: BaseException) -> BaseException:
    """`outer` の元の例外が `inner`（`raise outer from inner` と同じ鎖）。"""
    outer.__cause__ = inner
    return outer


def wrapped(inner: BaseException) -> Unreachable:
    """写し元の `map_establish_error` が作る形（「接続できない」の Unreachable を、元の例外から作る）。"""
    return chained(Unreachable("connect_failed", f"接続できない（{type(inner).__name__}）"), inner)


# ---- 届かない ----


@pytest.mark.parametrize(
    ("inner", "reason"),
    [
        (TimeoutError("timed out"), "timeout"),
        (socket.timeout("timed out"), "timeout"),
        (ConnectionRefusedError(errno.ECONNREFUSED, "refused"), "refused"),
        (OSError(errno.ECONNREFUSED, "refused"), "refused"),
        (OSError(errno.ENETUNREACH, "Network is unreachable"), "no_route"),
        (OSError(errno.EHOSTUNREACH, "No route to host"), "no_route"),
        (OSError(errno.EHOSTDOWN, "Host is down"), "no_route"),
        (socket.gaierror(socket.EAI_NONAME, "Name or service not known"), "dns"),
        (ChannelException(2, "Connect failed"), "forward_connect_failed"),
        (paramiko.SSHException("Timeout opening channel."), "timeout"),
    ],
)
def test_unreachable_failures_may_go_to_route_b(inner, reason):
    result = classify_reach(wrapped(inner))
    assert result == Reach(reason, True)
    assert result.unreachable and result.text


def test_a_bare_oserror_without_wrapper_is_classified_too():
    assert classify_reach(ConnectionRefusedError(errno.ECONNREFUSED, "refused")) == Reach("refused", True)


def test_no_valid_connections_is_split_by_its_inner_errors():
    refused = NoValidConnectionsError({("192.0.2.10", 22): ConnectionRefusedError(errno.ECONNREFUSED, "refused")})
    assert classify_reach(wrapped(refused)) == Reach("refused", True)
    timeout = NoValidConnectionsError({("192.0.2.10", 22): TimeoutError("timed out")})
    assert classify_reach(wrapped(timeout)) == Reach("timeout", True)
    no_route = NoValidConnectionsError({("192.0.2.10", 22): OSError(errno.EHOSTUNREACH, "No route to host")})
    assert classify_reach(wrapped(no_route)) == Reach("no_route", True)


def test_no_valid_connections_with_an_unknown_inner_error_is_not_unreachable():
    odd = NoValidConnectionsError({("192.0.2.10", 22): OSError(errno.EPERM, "Operation not permitted")})
    assert classify_reach(wrapped(odd)) == Reach("other", False)


def test_the_cause_chain_is_followed_through_context_too():
    try:
        try:
            raise TimeoutError("timed out")
        except TimeoutError:
            raise Unreachable("connect_failed", "接続できない（OSError）") from None  # __context__ に残る
    except Unreachable as exc:
        assert classify_reach(exc) == Reach("timeout", True)


# ---- それ以外（止めて人に聞く） ----


def test_an_unknown_host_key_is_not_unreachable():
    key = paramiko.ECDSAKey.generate()
    from commandpilot.terminal.link import host_key_info_from_pkey

    assert classify_reach(UnknownHostKey(STAGE, host_key_info_from_pkey(key), "core1")) == Reach("host_key_unknown", False)


def test_a_changed_host_key_is_not_unreachable(tmp_path: Path):
    changed = ChangedHostKey(STAGE, expected_fingerprint="SHA256:aaa", actual_fingerprint="SHA256:bbb",
                             known_hosts=tmp_path / "known_hosts.json")
    assert classify_reach(changed) == Reach("host_key_changed", False)
    assert classify_reach(wrapped(BadHostKeyException("192.0.2.10", paramiko.ECDSAKey.generate(),
                                                       paramiko.ECDSAKey.generate()))) == Reach("host_key_changed", False)
    assert classify_reach(HostKeyMismatch("x", expected_fingerprint="a", actual_fingerprint="b")) == Reach("host_key_changed", False)
    assert classify_reach(HostKeyMismatch("x")) == Reach("host_key_unknown", False)


def test_a_failed_login_is_not_unreachable():
    assert classify_reach(LoginFailed("認証に失敗した")) == Reach("auth", False)
    assert classify_reach(StageLoginFailed(STAGE, "認証に失敗した")) == Reach("auth", False)
    assert classify_reach(wrapped(paramiko.AuthenticationException("bad"))) == Reach("auth", False)


def test_a_key_exchange_mismatch_is_not_unreachable():
    assert classify_reach(wrapped(IncompatiblePeer("Incompatible ssh peer (no acceptable kex algorithm)"))) == Reach("kex", False)


def test_no_banner_is_not_unreachable_even_when_it_wraps_a_timeout():
    plain = paramiko.SSHException("Error reading SSH protocol banner")
    assert classify_reach(wrapped(plain)) == Reach("banner", False)
    inside = chained(paramiko.SSHException("Error reading SSH protocol banner"), socket.timeout("timed out"))
    assert classify_reach(wrapped(inside)) == Reach("banner", False)  # 時間切れを包んでいても、届かないには入れない


def test_a_forward_that_the_jump_refused_is_not_unreachable():
    prohibited = ChannelException(1, "Administratively prohibited")
    assert classify_reach(wrapped(prohibited)) == Reach("forward_prohibited", False)


def test_an_unknown_failure_is_not_unreachable():
    assert classify_reach(wrapped(RuntimeError("?"))) == Reach("other", False)
    assert classify_reach(ValueError("x")) == Reach("other", False)
    assert classify_reach(Unreachable("com_port_busy", "シリアルポートを開けない")) == Reach("other", False)


def test_the_first_prompt_missing_is_a_stop_reason():
    assert make_reach(reach.NO_PROMPT) == Reach("no_prompt", False)


def test_every_reason_has_a_text_and_the_two_groups_do_not_overlap():
    assert set(reach.REASON_TEXTS) == set(reach.UNREACHABLE_REASONS) | set(reach.STOP_REASONS)
    assert not set(reach.UNREACHABLE_REASONS) & set(reach.STOP_REASONS)
    assert all(make_reach(name).unreachable for name in reach.UNREACHABLE_REASONS)
    assert not any(make_reach(name).unreachable for name in reach.STOP_REASONS)


# ---- 段の例外が理由を持つ（元の鎖を捨てた後でも） ----


def test_a_stage_exception_carries_its_reach_even_without_the_chain():
    carried = StageUnreachable(STAGE, "connect_failed", "x", reach=Reach("timeout", True))
    assert carried.__cause__ is None
    assert reach_of(carried) == Reach("timeout", True)
    assert classify_reach(carried) == Reach("timeout", True)


def test_a_stage_exception_without_a_given_reach_is_classified_from_its_own_reason():
    assert StageUnreachable(STAGE, "connect_failed", "x").reach == Reach("other", False)
    assert reach_of(ValueError("x")) is None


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


def hop(host: FakeSshHost, name: str) -> SshTarget:
    return SshTarget("127.0.0.1", USERNAME, port=host.port, name=name)


def prompts_for(password: str) -> SshPrompts:
    return SshPrompts(password=lambda stage: password)


def test_the_first_stage_being_down_is_refused(servers, known):
    device = servers(password="Pass-1")
    record_host_key(known, device, device="core1")
    device.close()
    with pytest.raises(StageUnreachable) as caught:
        open_session(hop(device, "core1"), password="Pass-1", known_hosts=known)
    assert caught.value.reach == Reach("refused", True)
    assert caught.value.__cause__ is None  # 元の鎖は捨てている。理由は欄に残る
    assert classify_reach(caught.value) == Reach("refused", True)


def test_an_unknown_stage_down_is_refused_when_fetching_its_key(servers, known):
    device = servers()
    device.close()
    with pytest.raises(StageUnreachable) as caught:
        open_session(hop(device, "core1"), known_hosts=known)
    assert caught.value.reach == Reach("refused", True)


def test_a_jump_that_will_not_forward_is_a_stop_not_unreachable(servers, known):
    bastion = servers(relay=False, password="Pass-1")
    device = servers(password="Pass-2")
    record_host_key(known, bastion, device="bastion01")
    record_host_key(known, device, device="core1")
    target = replace(hop(device, "core1"), jumps=(hop(bastion, "bastion01"),))
    with pytest.raises(StageUnreachable) as caught:
        open_session(target, password="Pass-2", known_hosts=known, prompts=prompts_for("Pass-1"))
    assert caught.value.stage.index == 2
    assert caught.value.reach == Reach("forward_prohibited", False)


def test_a_next_stage_down_behind_a_jump_is_connect_failed_so_unreachable(servers, known):
    bastion = servers(relay=True, password="Pass-1")
    device = servers(password="Pass-2")
    record_host_key(known, bastion, device="bastion01")
    record_host_key(known, device, device="core1")
    device.close()
    target = replace(hop(device, "core1"), jumps=(hop(bastion, "bastion01"),))
    with pytest.raises(StageUnreachable) as caught:
        open_session(target, password="Pass-2", known_hosts=known, prompts=prompts_for("Pass-1"))
    assert caught.value.stage.index == 2
    assert caught.value.reach == Reach("forward_connect_failed", True)


def test_a_wrong_password_is_a_stop(servers, known):
    device = servers(password="Pass-1")
    record_host_key(known, device, device="core1")
    with pytest.raises(StageLoginFailed) as caught:
        open_session(hop(device, "core1"), password="Wrong-Pass-9", known_hosts=known)
    assert classify_reach(caught.value) == Reach("auth", False)


def test_telnet_refused_keeps_its_chain_so_it_is_unreachable():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]  # 閉じた後は誰も待ち受けていない
    with pytest.raises(Unreachable) as caught:
        open_session(TelnetTarget("127.0.0.1", port))
    assert classify_reach(caught.value) == Reach("refused", True)


# ---- 人が押す接続の文（動きは変えない。分かりやすくなってよい） ----


def test_the_text_for_forwarding_and_banner_failures_is_readable():
    assert "Connect failed" in describe_connect_error(wrapped(ChannelException(2, "Connect failed")))
    assert "転送を断りました" in describe_connect_error(wrapped(ChannelException(1, "Administratively prohibited")))
    assert "バナー" in describe_connect_error(wrapped(paramiko.SSHException("Error reading SSH protocol banner")))
    banner = chained(paramiko.SSHException("Error reading SSH protocol banner"), socket.timeout("timed out"))
    assert "バナー" in describe_connect_error(wrapped(banner))  # 時間切れを包んでいても、バナーの文
    assert "時間内" in describe_connect_error(wrapped(paramiko.SSHException("Timeout opening channel.")))


def test_the_text_for_the_old_failures_is_unchanged():
    assert "応答がありません" in describe_connect_error(wrapped(TimeoutError()))
    assert "接続を断られました" in describe_connect_error(wrapped(ConnectionRefusedError(errno.ECONNREFUSED, "x")))
    assert describe_connect_error(RuntimeError("?")) == "接続できない（RuntimeError）"


# ---- TCP の接続の待ち ----


class TimeoutRecorder:
    """`socket.create_connection` の代わり。渡された待ちを覚えて、時間切れにする。"""

    def __init__(self) -> None:
        self.timeouts: list[float] = []

    def __call__(self, address, timeout=None, **kwargs):  # noqa: ANN001, ANN003, ANN204
        self.timeouts.append(timeout)
        raise TimeoutError("timed out")


def test_the_connect_timeout_defaults_to_ten_seconds():
    assert CONNECT_TIMEOUT == 10


def test_telnet_uses_the_default_wait_when_not_given_and_the_given_wait_when_given(monkeypatch):
    recorder = TimeoutRecorder()
    monkeypatch.setattr("commandpilot.terminal.link.telnet.socket.create_connection", recorder)
    monkeypatch.setattr("commandpilot.terminal.session.RETRY_WAIT_SECONDS", 0)
    for kwargs in ({}, {"connect_timeout": 5.0}):
        with pytest.raises(Unreachable) as caught:
            open_session(TelnetTarget("192.0.2.10", 23), **kwargs)
        assert classify_reach(caught.value) == Reach("timeout", True)
    assert recorder.timeouts == [CONNECT_TIMEOUT, 5.0]


def test_ssh_fetching_an_unknown_key_uses_the_given_wait(monkeypatch, known):
    recorder = TimeoutRecorder()
    monkeypatch.setattr("commandpilot.terminal.link.hostkey.socket.create_connection", recorder)
    target = SshTarget("192.0.2.10", USERNAME, name="core1")
    for kwargs in ({}, {"connect_timeout": 5.0}):
        with pytest.raises(StageUnreachable) as caught:
            open_session(target, known_hosts=known, **kwargs)
        assert caught.value.reach == Reach("timeout", True)
    assert recorder.timeouts == [CONNECT_TIMEOUT, 5.0]


def test_ssh_with_a_recorded_key_gives_the_wait_to_paramiko_connect(monkeypatch, servers, known):
    device = servers(password="Pass-1")
    record_host_key(known, device, device="core1")
    seen: list[float] = []
    real = paramiko.SSHClient.connect

    def spy(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        seen.append(kwargs["timeout"])
        return real(self, *args, **kwargs)

    monkeypatch.setattr(paramiko.SSHClient, "connect", spy)
    for kwargs in ({}, {"connect_timeout": 5.0}):
        session = open_session(hop(device, "core1"), password="Pass-1", known_hosts=known, **kwargs)
        session.close()
    assert seen == [CONNECT_TIMEOUT, 5.0]


def test_every_stage_of_a_jump_chain_uses_the_given_wait(monkeypatch, servers, known):
    bastion = servers(relay=True, password="Pass-1")
    device = servers(password="Pass-2")
    record_host_key(known, bastion, device="bastion01")
    record_host_key(known, device, device="core1")
    seen: list[float] = []
    real = paramiko.SSHClient.connect

    def spy(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        seen.append(kwargs["timeout"])
        return real(self, *args, **kwargs)

    forwarded: list[float | None] = []
    real_open_channel = paramiko.Transport.open_channel

    def open_channel_spy(self, kind, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        forwarded.append(kwargs.get("timeout"))
        return real_open_channel(self, kind, *args, **kwargs)

    monkeypatch.setattr(paramiko.SSHClient, "connect", spy)
    monkeypatch.setattr(paramiko.Transport, "open_channel", open_channel_spy)
    target = replace(hop(device, "core1"), jumps=(hop(bastion, "bastion01"),))
    session = open_session(target, password="Pass-2", known_hosts=known, prompts=prompts_for("Pass-1"), connect_timeout=5.0)
    session.close()
    assert seen == [5.0, 5.0]
    assert 5.0 in forwarded
