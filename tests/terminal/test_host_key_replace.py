"""ホスト鍵の差し替えの口（REQ-25。ADR-0027 決定6）。偽の SSH サーバー（127.0.0.1）。値はすべて架空。

違う鍵の例外が「今の鍵そのもの」と機器名を持つ／記録の指紋が古い指紋と違えば断る／監査が失敗したら書かない／差し替えると次から開ける。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from commandpilot.terminal.host_key_accept import accept_host_key, replace_host_key
from commandpilot.terminal.known_hosts import KnownHost, KnownHostsError, load_known_hosts
from commandpilot.terminal.link import host_key_info_from_pkey
from commandpilot.terminal.session import SshTarget, open_session
from commandpilot.terminal.ssh_errors import ChangedHostKey, StageInfo, UnknownHostKey
from tests.terminal.fake_ssh_hosts import PASSWORD, USERNAME, FakeSshHost, make_key, no_audit


@pytest.fixture
def host():
    server = FakeSshHost()
    yield server
    server.close()


@pytest.fixture
def known(tmp_path: Path) -> Path:
    return tmp_path / "data" / "known_hosts.json"


def open_it(server: FakeSshHost, known: Path, name: str = "core1"):
    target = SshTarget("127.0.0.1", USERNAME, port=server.port, name=name)
    return open_session(target, password=PASSWORD, known_hosts=known)


def record_then_change(host: FakeSshHost, known: Path, new_kind: str = "ecdsa") -> ChangedHostKey:
    """記録してから、機器の鍵を変えて、断られた例外を返す。"""
    with pytest.raises(UnknownHostKey) as first:
        open_it(host, known)
    accept_host_key(known, first.value, audit=no_audit)
    host.replace_host_key(make_key(new_kind))
    with pytest.raises(ChangedHostKey) as changed:
        open_it(host, known)
    return changed.value


def test_the_changed_key_exception_holds_the_new_key_itself_and_the_device_name(host, known):
    old = host_key_info_from_pkey(host.host_key)
    exc = record_then_change(host, known)
    new = host_key_info_from_pkey(host.host_key)
    assert exc.host_key == new  # 見せる指紋と差し替える鍵が同じ（鍵そのもの）
    assert exc.actual_fingerprint == new.fingerprint == exc.host_key.fingerprint
    assert exc.expected_fingerprint == old.fingerprint and exc.expected_key_type == old.key_type
    assert exc.device_name == "core1" and exc.target == f"127.0.0.1:{host.port}"
    assert (exc.stage.index, exc.stage.count) == (1, 1)


def test_the_refusal_still_does_not_authenticate_even_when_it_fetches_the_key_again(host, known):
    with pytest.raises(UnknownHostKey) as first:
        open_it(host, known)
    accept_host_key(known, first.value, audit=no_audit)
    host.replace_host_key(make_key("ecdsa"))
    logged = len(host.auth_log)
    with pytest.raises(ChangedHostKey):
        open_it(host, known)
    assert len(host.auth_log) == logged
    assert host.wait_for(lambda: host.active_transports() == 0)  # 取り直すための接続も閉じている


def test_the_message_points_to_the_screen_door_not_to_hand_editing(host, known):
    text = str(record_then_change(host, known))
    assert "ホストキーを再登録" in text and "項目を消す" not in text and "手で" not in text


def test_replacing_writes_the_new_key_and_audit_gets_old_and_new(host, known):
    old = host_key_info_from_pkey(host.host_key)
    exc = record_then_change(host, known)
    moment = datetime(2026, 11, 16, 10, 0, tzinfo=timezone.utc)
    seen: list[tuple[KnownHost, KnownHost]] = []
    record = replace_host_key(known, exc, audit=lambda have, new: seen.append((have, new)), now=lambda: moment)
    new = host_key_info_from_pkey(host.host_key)
    assert [(h.fingerprint, n.fingerprint) for h, n in seen] == [(old.fingerprint, new.fingerprint)]
    assert (seen[0][0].key_type, seen[0][1].key_type) == (old.key_type, new.key_type)
    assert record.fingerprint == new.fingerprint and record.device == "core1" and record.accepted_at == moment
    stored = load_known_hosts(known).get(f"127.0.0.1:{host.port}")
    assert stored == record
    session = open_it(host, known)  # 次からは聞かずに開ける
    session.close()


def test_the_audit_runs_before_the_file_is_written_and_a_failure_keeps_the_old_record(host, known):
    old = host_key_info_from_pkey(host.host_key)
    exc = record_then_change(host, known)
    before = known.read_bytes()

    def failing(have: KnownHost, new: KnownHost) -> None:
        assert known.read_bytes() == before  # 呼ばれた時点では、まだ書いていない
        raise RuntimeError("監査に書けない")

    with pytest.raises(RuntimeError):
        replace_host_key(known, exc, audit=failing)
    assert known.read_bytes() == before
    assert load_known_hosts(known).get(f"127.0.0.1:{host.port}").fingerprint == old.fingerprint  # type: ignore[union-attr]


def test_a_record_that_changed_since_the_refusal_is_not_replaced(host, known):
    exc = record_then_change(host, known)
    data = json.loads(known.read_text("utf-8"))
    other = host_key_info_from_pkey(make_key("rsa"))
    data["hosts"][f"127.0.0.1:{host.port}"].update(
        {"key_type": other.key_type, "key_base64": other.key_base64, "fingerprint": other.fingerprint})
    known.write_text(json.dumps(data), "utf-8")  # 断ったあとで、記録が別の鍵に変わった
    before = known.read_bytes()
    called: list[bool] = []
    with pytest.raises(KnownHostsError):
        replace_host_key(known, exc, audit=lambda have, new: called.append(True))
    assert known.read_bytes() == before and called == []


def test_a_missing_record_is_not_replaced(host, known):
    exc = record_then_change(host, known)
    data = json.loads(known.read_text("utf-8"))
    data["hosts"].clear()
    known.write_text(json.dumps(data), "utf-8")
    with pytest.raises(KnownHostsError):
        replace_host_key(known, exc, audit=lambda have, new: None)


def test_an_exception_without_a_fetched_key_cannot_replace(known, tmp_path):
    exc = ChangedHostKey(StageInfo(1, 1, "core1", "192.0.2.10:22"), expected_fingerprint="SHA256:" + "A" * 43,
                         actual_fingerprint="SHA256:" + "B" * 43, known_hosts=known)
    assert exc.host_key is None
    with pytest.raises(KnownHostsError):
        replace_host_key(known, exc, audit=lambda have, new: None)
    assert not known.exists()


def test_replacing_twice_is_harmless_and_the_second_does_not_audit(host, known):
    exc = record_then_change(host, known)
    replace_host_key(known, exc, audit=lambda have, new: None)
    called: list[bool] = []
    again = replace_host_key(known, exc, audit=lambda have, new: called.append(True))
    assert called == [] and again.fingerprint == host_key_info_from_pkey(host.host_key).fingerprint


def test_only_a_changed_key_exception_is_accepted(known):
    with pytest.raises(TypeError):
        replace_host_key(known, object(), audit=lambda have, new: None)  # type: ignore[arg-type]


def test_the_accept_door_still_refuses_to_replace(host, known):
    exc = record_then_change(host, known)
    replay = UnknownHostKey(exc.stage, exc.host_key, "core1")  # type: ignore[arg-type]
    with pytest.raises(KnownHostsError):
        accept_host_key(known, replay, audit=no_audit)
