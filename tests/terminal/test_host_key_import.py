"""取り込みでホスト鍵の記録を足す口（REQ-32。ADR-0027 決定6）：手元に無いホスト:ポートだけを足し、違う鍵は書き換えず、手元だけの記録は消さない。値はすべて架空。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.terminal.host_key_accept import add_imported_host_keys
from commandpilot.terminal.known_hosts import KnownHostsError, load_known_hosts
from tests.transfer_support import Home, make_record


@pytest.fixture
def known(tmp_path: Path) -> Path:
    return tmp_path / "data" / "known_hosts.json"


def put(path: Path, *records) -> None:
    from tests.transfer_support import write_known_hosts
    from commandpilot.terminal.known_hosts import KnownHosts

    write_known_hosts(path, KnownHosts({r.target: r for r in records}))


def test_only_the_records_missing_from_the_local_file_are_added(known: Path):
    have = make_record("192.0.2.10:22", device="core1")
    put(known, have)
    new = make_record("192.0.2.11:22", device="core2")
    seen: list[str] = []
    result = add_imported_host_keys(known, {have.target: have, new.target: new}, audit=lambda record: seen.append(record.target))
    assert [r.target for r in result.added] == ["192.0.2.11:22"] and result.same == ("192.0.2.10:22",) and result.different == ()
    assert seen == ["192.0.2.11:22"]  # 同じ鍵の記録には、監査ログを書かない
    assert set(load_known_hosts(known).hosts) == {"192.0.2.10:22", "192.0.2.11:22"}


def test_a_different_key_is_never_replaced_and_is_reported(known: Path):
    local = make_record("192.0.2.10:22", "ed25519", "core1")
    put(known, local)
    other = make_record("192.0.2.10:22", "rsa", "core1")
    before = known.read_bytes()
    audited: list[str] = []
    result = add_imported_host_keys(known, {other.target: other}, audit=lambda record: audited.append(record.target))
    assert known.read_bytes() == before and audited == []
    assert result.added == () and [(a.fingerprint, b.fingerprint) for a, b in result.different] == [(local.fingerprint, other.fingerprint)]
    assert load_known_hosts(known).get("192.0.2.10:22").fingerprint == local.fingerprint  # type: ignore[union-attr]


def test_a_record_only_in_the_local_file_is_kept(known: Path):
    only_local = make_record("203.0.113.40:22", device="local-only")
    put(known, only_local)
    new = make_record("192.0.2.11:22")
    add_imported_host_keys(known, {new.target: new}, audit=lambda record: None)
    assert set(load_known_hosts(known).hosts) == {"203.0.113.40:22", "192.0.2.11:22"}
    add_imported_host_keys(known, {}, audit=lambda record: None)  # 空を取り込んでも消えない
    assert set(load_known_hosts(known).hosts) == {"203.0.113.40:22", "192.0.2.11:22"}


def test_the_audit_log_is_written_for_each_record_before_the_file_is_written(known: Path):
    one, two = make_record("192.0.2.10:22"), make_record("192.0.2.11:22")
    states: list[set[str]] = []

    def audit(record) -> None:
        states.append(set(load_known_hosts(known).hosts))  # 監査を呼んだ時点で、この記録はまだ書かれていない（書くのは、監査ログに書けた記録を1回でまとめて）

    add_imported_host_keys(known, {one.target: one, two.target: two}, audit=audit)
    assert states == [set(), set()]
    assert set(load_known_hosts(known).hosts) == {"192.0.2.10:22", "192.0.2.11:22"}


def test_many_records_are_written_in_one_go(known: Path, monkeypatch):
    from commandpilot.terminal import host_key_accept

    writes: list[int] = []
    original = host_key_accept._write
    monkeypatch.setattr(host_key_accept, "_write", lambda path, known_hosts: (writes.append(len(known_hosts.hosts)), original(path, known_hosts))[1])
    base = make_record("192.0.2.10:22")
    imported = {f"192.0.2.{i}:22": make_record(f"192.0.2.{i}:22") for i in range(1, 60)}
    assert base.target and len(add_imported_host_keys(known, imported, audit=lambda record: None).added) == 59
    assert writes == [59]  # 件数に比例して書き直さない


def test_a_failing_audit_stops_and_that_record_is_not_written(known: Path):
    one, two = make_record("192.0.2.10:22"), make_record("192.0.2.11:22")

    def audit(record) -> None:
        if record.target == two.target:
            raise RuntimeError("audit failed")

    with pytest.raises(RuntimeError):
        add_imported_host_keys(known, {one.target: one, two.target: two}, audit=audit)
    assert set(load_known_hosts(known).hosts) == {"192.0.2.10:22"}  # 監査に書けた分だけ書いてある


def test_a_broken_local_file_is_refused_and_not_touched(known: Path):
    known.parent.mkdir(parents=True)
    known.write_text("{broken", encoding="utf-8")
    new = make_record("192.0.2.11:22")
    with pytest.raises(KnownHostsError):
        add_imported_host_keys(known, {new.target: new}, audit=lambda record: None)
    assert known.read_text("utf-8") == "{broken"


def test_the_file_keeps_the_same_shape_and_the_accepted_time(known: Path):
    new = make_record("192.0.2.11:22", device="core2")
    add_imported_host_keys(known, {new.target: new}, audit=lambda record: None)
    data = json.loads(known.read_text("utf-8"))
    assert data["schema_version"] == "1" and data["hosts"]["192.0.2.11:22"]["device"] == "core2"
    assert data["hosts"]["192.0.2.11:22"]["accepted_at"] == new.accepted_at.isoformat()


def test_there_is_no_door_that_replaces_a_key_in_the_import_module():
    """取り込みの口は、違う鍵を書き換えない（書き換える口は replace_host_key だけ）。ここでは、取り込みの口の定義の中で差し替えに当たる処理（replace・上書き）を呼ばない。"""
    import ast

    from tests.test_import_rules import SRC_ROOT

    tree = ast.parse((SRC_ROOT / "commandpilot" / "terminal" / "host_key_accept.py").read_text("utf-8"))
    door = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "add_imported_host_keys")
    called = {n.func.id if isinstance(n.func, ast.Name) else n.func.attr for n in ast.walk(door) if isinstance(n, ast.Call)}
    assert "replace_host_key" not in called and "accept_host_key" not in called
    assert Home  # tests.transfer_support を import できる（架空の値の作り方を共有している）
