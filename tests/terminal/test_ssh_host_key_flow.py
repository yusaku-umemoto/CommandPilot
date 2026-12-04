"""SSH のホスト鍵の確かめの流れ（REQ-17。ADR-0013 決定1）。偽の SSH サーバー（127.0.0.1）。値はすべて架空。

記録なし：つながずに（鍵交換だけで）鍵を取り「知らない鍵」＋指紋で返す／人が受け入れる口を通すと開ける／2回目は聞かない／
鍵が変わったら両方の指紋つきで断る（差し替える口は無い）／記録が壊れていればつなぐ前にエラー。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.terminal.errors import HostKeyMismatch
from commandpilot.terminal.host_key_accept import accept_host_key
from commandpilot.terminal.known_hosts import KnownHostsError, load_known_hosts
from commandpilot.terminal.link import host_key_info_from_pkey
from commandpilot.terminal.session import SshTarget, open_session
from commandpilot.terminal.ssh_errors import ChangedHostKey, UnknownHostKey
from tests.terminal.fake_ssh_hosts import PASSWORD, USERNAME, FakeSshHost, make_key, no_audit
from tests.terminal.fakes import Collector, wait_until


@pytest.fixture
def host():
    server = FakeSshHost()
    yield server
    server.close()


@pytest.fixture
def known(tmp_path: Path) -> Path:
    return tmp_path / "data" / "known_hosts.json"


def target_of(server: FakeSshHost, **kwargs) -> SshTarget:
    return SshTarget("127.0.0.1", USERNAME, port=server.port, name=kwargs.pop("name", "core1"), **kwargs)


def open_it(server: FakeSshHost, known: Path, **kwargs):
    return open_session(target_of(server), password=PASSWORD, known_hosts=known, **kwargs)


def test_first_connection_returns_the_unknown_key_with_its_fingerprint_and_does_not_authenticate(host, known):
    with pytest.raises(UnknownHostKey) as caught:
        open_it(host, known)
    exc = caught.value
    expected = host_key_info_from_pkey(host.host_key)
    assert exc.host_key == expected
    assert exc.fingerprint == expected.fingerprint and expected.fingerprint in str(exc)
    assert exc.target == f"127.0.0.1:{host.port}"
    assert exc.device_name == "core1"
    assert (exc.stage.index, exc.stage.count) == (1, 1)
    assert isinstance(exc, HostKeyMismatch) and exc.actual_fingerprint == expected.fingerprint
    assert exc.expected_fingerprint is None
    assert host.auth_log == []  # 認証は試されない（パスワードも送られていない）
    assert not known.exists()  # 返しただけでは記録しない
    assert host.wait_for(lambda: host.active_transports() == 0)  # 取るための接続は閉じている


def test_after_the_person_accepts_the_session_opens_and_works(host, known):
    with pytest.raises(UnknownHostKey) as caught:
        open_it(host, known)
    record = accept_host_key(known, caught.value, audit=no_audit)  # 人が受け入れる口
    assert record.target == f"127.0.0.1:{host.port}" and record.device == "core1"
    session = open_it(host, known)
    log = Collector()
    session.add_receiver("log", log)
    session.start()
    try:
        host.send(b"login: ")
        assert wait_until(lambda: log.text == "login: ")
        session.send_keys("show version\r")
        assert host.wait_for(lambda: bytes(host.received) == b"show version\r")
    finally:
        session.close()
    assert host.auth_log[-1] == "password"


def test_the_second_connection_opens_without_asking(host, known):
    with pytest.raises(UnknownHostKey) as caught:
        open_it(host, known)
    accept_host_key(known, caught.value, audit=no_audit)
    for _ in range(2):
        session = open_it(host, known)  # 例外なし
        session.close()
    assert host.connections == 3  # 取る1回＋開く2回（余計な接続はしない）


@pytest.mark.parametrize("kind", ["ed25519", "ecdsa", "rsa"])
def test_the_recorded_key_type_is_used_for_each_host_key_type(tmp_path: Path, kind: str):
    server = FakeSshHost(host_key=make_key(kind))
    known = tmp_path / "known_hosts.json"
    try:
        with pytest.raises(UnknownHostKey) as caught:
            open_it(server, known)
        assert caught.value.host_key.key_type == {"ed25519": "ssh-ed25519", "ecdsa": "ecdsa-sha2-nistp256",
                                                  "rsa": "ssh-rsa"}[kind]
        accept_host_key(known, caught.value, audit=no_audit)
        session = open_it(server, known)
        session.close()
    finally:
        server.close()


@pytest.mark.parametrize("new_kind", ["ecdsa", "ed25519", "rsa"])
def test_a_changed_key_is_refused_with_both_fingerprints_and_the_file_location(host, known, new_kind):
    """記録の鍵と同じ種類で作り直しても、違う種類に変えても、断る。"""
    with pytest.raises(UnknownHostKey) as caught:
        open_it(host, known)
    accept_host_key(known, caught.value, audit=no_audit)
    old = host_key_info_from_pkey(host.host_key)
    host.replace_host_key(make_key(new_kind))
    new = host_key_info_from_pkey(host.host_key)
    assert new.fingerprint != old.fingerprint
    logged = len(host.auth_log)
    with pytest.raises(ChangedHostKey) as changed:
        open_it(host, known)
    exc = changed.value
    assert exc.expected_fingerprint == old.fingerprint and exc.actual_fingerprint == new.fingerprint
    text = str(exc)
    assert old.fingerprint in text and new.fingerprint in text
    assert str(known) in text and f'"127.0.0.1:{host.port}"' in text
    assert "機器のホストキーが正当に変更された場合は" in text and "画面の［ホストキーを再登録］で" in text and "項目を消す" not in text
    assert (exc.stage.index, exc.stage.count) == (1, 1)
    assert len(host.auth_log) == logged  # 断ったあと認証は試されていない
    assert load_known_hosts(known).get(f"127.0.0.1:{host.port}").fingerprint == old.fingerprint  # type: ignore[union-attr]


def test_the_refusal_has_no_way_to_replace_and_a_hand_edit_restarts_the_check(host, known):
    with pytest.raises(UnknownHostKey) as caught:
        open_it(host, known)
    accept_host_key(known, caught.value, audit=no_audit)
    host.replace_host_key(make_key("ecdsa"))
    with pytest.raises(ChangedHostKey) as changed:
        open_it(host, known)
    # 受け入れる口に「今の鍵」を渡しても、記録を差し替えない
    replay = UnknownHostKey(changed.value.stage, host_key_info_from_pkey(host.host_key), "core1")
    with pytest.raises(KnownHostsError):
        accept_host_key(known, replay, audit=no_audit)
    # 利用者が手でその項目を消すと、次の接続で「知らない鍵」から確かめ直せる
    data = json.loads(known.read_text(encoding="utf-8"))
    del data["hosts"][f"127.0.0.1:{host.port}"]
    known.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(UnknownHostKey) as again:
        open_it(host, known)
    accept_host_key(known, again.value, audit=no_audit)
    open_it(host, known).close()


def test_a_broken_record_file_is_an_error_before_connecting(host, known):
    known.parent.mkdir(parents=True)
    known.write_text("{こわれ", encoding="utf-8")
    with pytest.raises(KnownHostsError):
        open_it(host, known)
    assert host.connections == 0  # つなぐ前にエラー
    assert known.read_text(encoding="utf-8") == "{こわれ"


def test_a_record_for_another_port_does_not_count(host, known):
    with pytest.raises(UnknownHostKey) as caught:
        open_it(host, known)
    accept_host_key(known, caught.value, audit=no_audit)
    other = FakeSshHost()
    try:
        with pytest.raises(UnknownHostKey):  # 別のポートは別の機器（1つのホスト:ポートに1つの鍵）
            open_it(other, known)
    finally:
        other.close()


def test_an_unnamed_target_uses_host_and_port_as_the_device_name(host, known):
    target = SshTarget("127.0.0.1", USERNAME, port=host.port)
    with pytest.raises(UnknownHostKey) as caught:
        open_session(target, password=PASSWORD, known_hosts=known)
    assert caught.value.device_name is None
    assert caught.value.stage.device == f"127.0.0.1:{host.port}"
    accept_host_key(known, caught.value, audit=no_audit)
    assert load_known_hosts(known).get(f"127.0.0.1:{host.port}").device is None  # type: ignore[union-attr]


def test_an_unreachable_host_is_unreachable_not_unknown(known):
    import socket

    from commandpilot.terminal.errors import Unreachable

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with pytest.raises(Unreachable):
        open_session(SshTarget("127.0.0.1", USERNAME, port=port, name="gone"), password=PASSWORD, known_hosts=known)
