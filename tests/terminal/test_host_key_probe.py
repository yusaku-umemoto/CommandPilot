"""段をたどるホスト鍵の確かめ（REQ-34。terminal/ssh_open.py の ``probe_host_keys``）と、記録を消す口（``remove_host_key``）。偽の SSH サーバーは 127.0.0.1。値はすべて架空。

- 記録の無い段・記録と違う段を、最初の1つだけ見つける。全部の段が記録済みなら None
- 踏み台の段は、記録した鍵でつないでログインして次へ進む。最後の機器はログインせず、鍵交換だけ（シェルも開かず、何も送らない）
- 記録した鍵の種類を先に並べて鍵交換する（機器が複数の種類の鍵を持っても、種類の違いを「違う鍵」と取り違えない）
- 開いた分は、見つけたときも失敗したときも全部閉じる
- 記録を消す口：見せた指紋と同じときだけ、先に監査を呼んでから消す
"""

from __future__ import annotations

import json
from pathlib import Path

import paramiko
import pytest

from commandpilot.terminal.host_key_accept import remove_host_key
from commandpilot.terminal.known_hosts import KnownHostsError, load_known_hosts
from commandpilot.terminal.link import fetch_ssh_host_key, host_key_info_from_pkey
from commandpilot.terminal.ssh_errors import ChangedHostKey, StageLoginFailed, UnknownHostKey
from commandpilot.terminal.ssh_open import SshPrompts, SshTarget, probe_host_keys
from tests.terminal.fake_ssh_hosts import PASSWORD, USERNAME, FakeSshHost, make_key, no_audit, record_host_key


@pytest.fixture
def known(tmp_path: Path) -> Path:
    return tmp_path / "data" / "known_hosts.json"


@pytest.fixture
def servers():
    made: list[FakeSshHost] = []

    def build(**options) -> FakeSshHost:
        server = FakeSshHost(**options)
        made.append(server)
        return server

    yield build
    for server in made:
        server.close()


def chain(jump: FakeSshHost, inner: FakeSshHost) -> SshTarget:
    hop = SshTarget("127.0.0.1", USERNAME, port=jump.port, name="jump1")
    return SshTarget("127.0.0.1", USERNAME, port=inner.port, name="inner", jumps=(hop,))


def prompts(answer: str | None = PASSWORD) -> SshPrompts:
    return SshPrompts(password=lambda stage: answer)


def single(server: FakeSshHost, name: str = "solo") -> SshTarget:
    return SshTarget("127.0.0.1", USERNAME, port=server.port, name=name)


# ---- 見つける ----
def test_a_single_device_with_no_record_is_found_as_unknown_and_nothing_is_sent(servers, known):
    host = servers()
    found = probe_host_keys(single(host), known_hosts=known)
    assert isinstance(found, UnknownHostKey)
    assert found.host_key == host_key_info_from_pkey(host.host_key) and found.device_name == "solo"
    assert (found.stage.index, found.stage.count) == (1, 1)
    assert host.auth_log == [] and host.pty_requests == [] and bytes(host.received) == b""
    assert host.wait_for(lambda: host.active_transports() == 0)


def test_a_recorded_device_with_the_same_key_is_none_and_is_not_logged_in(servers, known):
    host = servers()
    record_host_key(known, host, device="solo")
    assert probe_host_keys(single(host), known_hosts=known) is None
    assert host.auth_log == [] and host.pty_requests == []  # 最後の機器にはログインしない
    assert host.wait_for(lambda: host.active_transports() == 0)


def test_a_recorded_device_with_a_different_key_is_found_as_changed_with_the_new_key(servers, known):
    host = servers()
    record_host_key(known, host, device="solo")
    old = host_key_info_from_pkey(host.host_key)
    host.replace_host_key(make_key("ecdsa"))
    new = host_key_info_from_pkey(host.host_key)
    found = probe_host_keys(single(host), known_hosts=known)
    assert isinstance(found, ChangedHostKey)
    assert found.expected_fingerprint == old.fingerprint and found.actual_fingerprint == new.fingerprint
    assert found.host_key == new and found.expected_key_type == old.key_type and found.device_name == "solo"
    assert found.known_hosts == known
    assert host.auth_log == [] and host.pty_requests == []


def test_the_found_exceptions_are_returned_not_raised_and_hold_no_traceback(servers, known):
    host = servers()
    found = probe_host_keys(single(host), known_hosts=known)
    assert found is not None and found.__traceback__ is None


def test_it_finds_the_first_unknown_stage_only_and_does_not_go_on_to_the_next(servers, known):
    jump, inner = servers(relay=True), servers()
    found = probe_host_keys(chain(jump, inner), known_hosts=known, prompts=prompts())
    assert isinstance(found, UnknownHostKey) and found.stage.index == 1 and found.device_name == "jump1"
    assert jump.auth_log == [] and inner.connections == 0  # 踏み台にログインする前に止まる


def test_a_jump_stage_is_logged_in_to_and_the_next_stage_key_is_fetched_through_it(servers, known):
    jump, inner = servers(relay=True), servers()
    record_host_key(known, jump, device="jump1")
    found = probe_host_keys(chain(jump, inner), known_hosts=known, prompts=prompts())
    assert isinstance(found, UnknownHostKey) and found.stage.index == 2 and found.device_name == "inner"
    assert found.host_key == host_key_info_from_pkey(inner.host_key)
    assert "password" in jump.auth_log and ("127.0.0.1", inner.port) in jump.forwards
    assert inner.auth_log == [] and inner.pty_requests == [] and jump.pty_requests == []  # シェルは開かない
    for server in (jump, inner):
        assert server.wait_for(lambda s=server: s.active_transports() == 0)  # 開いた分は全部閉じている


def test_all_recorded_stages_return_none(servers, known):
    jump, inner = servers(relay=True), servers()
    record_host_key(known, jump, device="jump1")
    record_host_key(known, inner, device="inner")
    assert probe_host_keys(chain(jump, inner), known_hosts=known, prompts=prompts()) is None
    assert inner.auth_log == [] and inner.pty_requests == []
    for server in (jump, inner):
        assert server.wait_for(lambda s=server: s.active_transports() == 0)


def test_a_changed_jump_stage_is_found_as_changed_before_any_login(servers, known):
    jump, inner = servers(relay=True), servers()
    record_host_key(known, jump, device="jump1")
    jump.replace_host_key(make_key("ecdsa"))
    found = probe_host_keys(chain(jump, inner), known_hosts=known, prompts=prompts())
    assert isinstance(found, ChangedHostKey) and found.stage.index == 1 and found.device_name == "jump1"
    assert found.host_key == host_key_info_from_pkey(jump.host_key)
    assert jump.auth_log == [] and inner.connections == 0


def test_a_failed_jump_login_raises_a_stage_error_and_closes_everything(servers, known):
    jump, inner = servers(relay=True), servers()
    record_host_key(known, jump, device="jump1")
    with pytest.raises(StageLoginFailed) as raised:
        probe_host_keys(chain(jump, inner), known_hosts=known, prompts=prompts("wrong-password"))
    assert raised.value.stage.index == 1 and "wrong-password" not in str(raised.value)
    assert jump.wait_for(lambda: jump.active_transports() == 0) and inner.connections == 0


def test_no_answer_for_the_jump_password_fails_the_login_without_opening_a_shell(servers, known):
    jump, inner = servers(relay=True), servers()
    record_host_key(known, jump, device="jump1")
    with pytest.raises(StageLoginFailed):
        probe_host_keys(chain(jump, inner), known_hosts=known, prompts=prompts(None))
    assert jump.pty_requests == []


def test_a_broken_known_hosts_file_stops_before_connecting(servers, known):
    host = servers()
    known.parent.mkdir(parents=True, exist_ok=True)
    known.write_text("not json", "utf-8")
    with pytest.raises(KnownHostsError):
        probe_host_keys(single(host), known_hosts=known)
    assert host.connections == 0


# ---- 記録した鍵の種類を先に並べる ----
def test_the_recorded_key_type_is_offered_first_so_a_second_key_type_is_not_taken_for_a_change(servers, known):
    """機器が ed25519 と ecdsa の両方を持つとき、記録が ecdsa なら、ecdsa で比べる（先に並べないと ed25519 を取って「違う鍵」になる）。"""
    host = servers()
    ed, ec = make_key("ed25519"), make_key("ecdsa")
    # 鍵交換のとき、サーバーが選べる種類を2つにする（同じサーバーを、鍵を2つ持つ形で立てる）
    import paramiko as pm

    original = pm.Transport.add_server_key

    def both(self, key):  # サーバー側の Transport に、ほかの種類の鍵も足す
        original(self, key)
        if key is host.host_key and not getattr(self, "_extra_added", False):
            self._extra_added = True
            original(self, ec if key is ed else ed)

    host.replace_host_key(ed)
    try:
        pm.Transport.add_server_key = both  # type: ignore[method-assign]
        record_host_key(known, FakeSshHostAdapter(host, ec), device="solo")  # 記録は ecdsa
        assert probe_host_keys(single(host), known_hosts=known) is None  # ecdsa を先に求めるので、同じ鍵（None）
    finally:
        pm.Transport.add_server_key = original  # type: ignore[method-assign]


class FakeSshHostAdapter:
    """``record_host_key`` に渡す、鍵を差し替えて見せる包み（port と host_key だけを持つ）。"""

    def __init__(self, host: FakeSshHost, key: paramiko.PKey) -> None:
        self.port = host.port
        self.host_key = key


def test_fetch_with_a_preferred_key_type_returns_that_type_when_the_server_has_it(servers):
    host = servers()
    import paramiko as pm

    ed, ec = make_key("ed25519"), make_key("ecdsa")
    host.replace_host_key(ed)
    original = pm.Transport.add_server_key

    def both(self, key):
        original(self, key)
        if key is ed and not getattr(self, "_extra_added", False):
            self._extra_added = True
            original(self, ec)

    try:
        pm.Transport.add_server_key = both  # type: ignore[method-assign]
        wanted = host_key_info_from_pkey(ec)
        assert fetch_ssh_host_key("127.0.0.1", host.port) == host_key_info_from_pkey(ed)  # 並べなければ、いつもの順（ed25519 が先）
        assert fetch_ssh_host_key("127.0.0.1", host.port, prefer_key_type=wanted.key_type) == wanted
        assert fetch_ssh_host_key("127.0.0.1", host.port, prefer_key_type=host_key_info_from_pkey(ed).key_type) == host_key_info_from_pkey(ed)
    finally:
        pm.Transport.add_server_key = original  # type: ignore[method-assign]


def test_a_preferred_key_type_the_server_does_not_have_does_not_break_the_exchange(servers):
    host = servers()
    assert fetch_ssh_host_key("127.0.0.1", host.port, prefer_key_type="ssh-rsa") == host_key_info_from_pkey(host.host_key)
    assert fetch_ssh_host_key("127.0.0.1", host.port, prefer_key_type="no-such-type") == host_key_info_from_pkey(host.host_key)


# ---- 記録を消す口 ----
def test_remove_host_key_deletes_the_record_after_calling_the_audit_first(servers, known):
    host = servers()
    record_host_key(known, host, device="solo")
    other = servers()
    record_host_key(known, other, device="other")
    target = f"127.0.0.1:{host.port}"
    shown = load_known_hosts(known).get(target)
    before = known.read_bytes()
    seen: list[bytes] = []

    def audit(record) -> None:
        seen.append(known.read_bytes())  # 呼ばれた時点では、まだ消していない
        assert record.target == target

    removed = remove_host_key(known, target, shown.fingerprint, audit=audit)
    assert removed == shown and seen == [before]
    left = load_known_hosts(known)
    assert left.get(target) is None and left.get(f"127.0.0.1:{other.port}") is not None  # ほかの記録は残る


def test_remove_host_key_with_a_failing_audit_keeps_the_record(servers, known):
    host = servers()
    record_host_key(known, host, device="solo")
    target = f"127.0.0.1:{host.port}"
    fingerprint = load_known_hosts(known).get(target).fingerprint
    before = known.read_bytes()

    def failing(record) -> None:
        raise RuntimeError("監査に書けない")

    with pytest.raises(RuntimeError):
        remove_host_key(known, target, fingerprint, audit=failing)
    assert known.read_bytes() == before


def test_remove_host_key_refuses_a_missing_or_changed_record(servers, known):
    host = servers()
    record_host_key(known, host, device="solo")
    target = f"127.0.0.1:{host.port}"
    shown = load_known_hosts(known).get(target)
    called: list[bool] = []
    before = known.read_bytes()
    with pytest.raises(KnownHostsError):
        remove_host_key(known, "192.0.2.99:22", shown.fingerprint, audit=lambda r: called.append(True))  # 記録が無い
    with pytest.raises(KnownHostsError):
        remove_host_key(known, target, "SHA256:" + "A" * 43, audit=lambda r: called.append(True))  # 見せた指紋と違う
    assert called == [] and known.read_bytes() == before


def test_removing_the_last_record_leaves_a_valid_empty_file(servers, known):
    host = servers()
    record_host_key(known, host, device="solo")
    target = f"127.0.0.1:{host.port}"
    remove_host_key(known, target, load_known_hosts(known).get(target).fingerprint, audit=no_audit)
    assert json.loads(known.read_text("utf-8")) == {"schema_version": "1", "hosts": {}}
    assert load_known_hosts(known).hosts == {}
