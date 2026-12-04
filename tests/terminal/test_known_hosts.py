"""ホスト鍵の記録 known_hosts.json と、人が受け入れる口（REQ-17）。値はすべて架空。鍵はテストの中で作る。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from commandpilot.terminal.host_key_accept import accept_host_key
from commandpilot.terminal.hostkeys import HostKeyInfo, sha256_fingerprint
from commandpilot.terminal.known_hosts import KnownHostsError, load_known_hosts
from commandpilot.terminal.link import host_key_info_from_pkey
from commandpilot.terminal.ssh_errors import StageInfo, UnknownHostKey
from tests.terminal.fake_ssh_hosts import make_key, no_audit

JST = timezone(timedelta(hours=9))
TARGET = "192.0.2.10:22"


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "data" / "known_hosts.json"


def unknown(info: HostKeyInfo, target: str = TARGET, device: str | None = "core1") -> UnknownHostKey:
    return UnknownHostKey(StageInfo(1, 1, device or target, target), info, device)


def info_of(kind: str) -> HostKeyInfo:
    return host_key_info_from_pkey(make_key(kind))


def test_a_missing_file_means_no_record(path: Path):
    known = load_known_hosts(path)
    assert known.get(TARGET) is None
    assert not path.exists()  # 読むだけではファイルを作らない


def test_accepting_records_every_field_with_a_timezone(path: Path):
    info = info_of("ed25519")
    moment = datetime(2026, 11, 16, 9, 30, tzinfo=JST)
    record = accept_host_key(path, unknown(info), audit=no_audit, now=lambda: moment)
    assert (record.target, record.key_type, record.key_base64, record.fingerprint, record.device) == (
        TARGET, info.key_type, info.key_base64, info.fingerprint, "core1")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema_version"] == "1"
    assert data["hosts"][TARGET] == {
        "key_type": "ssh-ed25519",
        "key_base64": info.key_base64,
        "fingerprint": info.fingerprint,
        "accepted_at": "2026-11-16T09:30:00+09:00",
        "device": "core1",
    }
    loaded = load_known_hosts(path).get(TARGET)
    assert loaded is not None and loaded.accepted_at == moment and loaded.accepted_at.utcoffset() == timedelta(hours=9)
    assert loaded.info() == info


def test_the_default_time_has_a_timezone_and_a_device_may_be_null(path: Path):
    accept_host_key(path, unknown(info_of("ecdsa"), device=None), audit=no_audit)
    loaded = load_known_hosts(path).get(TARGET)
    assert loaded is not None and loaded.device is None
    assert loaded.accepted_at.utcoffset() is not None


def test_one_record_per_host_and_port_and_other_targets_are_kept(path: Path):
    first, second = info_of("ed25519"), info_of("rsa")
    accept_host_key(path, unknown(first, "192.0.2.10:22"), audit=no_audit)
    accept_host_key(path, unknown(second, "192.0.2.10:2222"), audit=no_audit)
    known = load_known_hosts(path)
    assert set(known.hosts) == {"192.0.2.10:22", "192.0.2.10:2222"}
    assert known.get("192.0.2.10:22").info() == first  # type: ignore[union-attr]
    assert known.get("192.0.2.10:2222").info() == second  # type: ignore[union-attr]


def test_accepting_the_same_key_again_changes_nothing(path: Path):
    info = info_of("ed25519")
    first = accept_host_key(path, unknown(info), audit=no_audit, now=lambda: datetime(2026, 1, 1, tzinfo=timezone.utc))
    before = path.read_bytes()
    again = accept_host_key(path, unknown(info), audit=no_audit, now=lambda: datetime(2026, 2, 2, tzinfo=timezone.utc))
    assert again == first
    assert path.read_bytes() == before


def test_accepting_a_different_key_is_refused_and_does_not_replace(path: Path):
    old, new = info_of("ed25519"), info_of("ed25519")
    accept_host_key(path, unknown(old), audit=no_audit)
    before = path.read_bytes()
    with pytest.raises(KnownHostsError) as caught:
        accept_host_key(path, unknown(new), audit=no_audit)
    assert path.read_bytes() == before
    assert "再登録はしません" in str(caught.value)
    assert load_known_hosts(path).get(TARGET).fingerprint == old.fingerprint  # type: ignore[union-attr]


def test_accepting_needs_the_unknown_host_key_exception(path: Path):
    with pytest.raises(TypeError):
        accept_host_key(path, info_of("ed25519"), audit=no_audit)  # type: ignore[arg-type]
    assert not path.exists()


def test_a_naive_time_is_refused(path: Path):
    with pytest.raises(ValueError):
        accept_host_key(path, unknown(info_of("ed25519")), audit=no_audit, now=lambda: datetime(2026, 1, 1))
    assert not path.exists()


def test_no_temporary_file_is_left_behind(path: Path):
    accept_host_key(path, unknown(info_of("ed25519")), audit=no_audit)
    assert [p.name for p in path.parent.iterdir()] == ["known_hosts.json"]


# ---- 壊れた記録 ----


def _good(info: HostKeyInfo) -> dict:
    return {"key_type": info.key_type, "key_base64": info.key_base64, "fingerprint": info.fingerprint,
            "accepted_at": "2026-11-16T09:00:00+09:00", "device": None}


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _file(host: dict) -> dict:
    return {"schema_version": "1", "hosts": {TARGET: host}}


def test_a_good_hand_written_file_reads(path: Path):
    info = info_of("ed25519")
    _write(path, _file(_good(info)))
    assert load_known_hosts(path).get(TARGET).info() == info  # type: ignore[union-attr]


def test_a_broken_file_is_an_error_not_an_empty_record(path: Path):
    _write(path, "{ここは壊れている")
    with pytest.raises(KnownHostsError) as caught:
        load_known_hosts(path)
    assert str(path) in str(caught.value)


def test_a_non_utf8_file_is_an_error(path: Path):
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(KnownHostsError):
        load_known_hosts(path)


@pytest.mark.parametrize("data", [
    [],
    {"hosts": {}},
    {"schema_version": "2", "hosts": {}},
    {"schema_version": 1, "hosts": {}},
    {"schema_version": "1"},
    {"schema_version": "1", "hosts": []},
    {"schema_version": "1", "hosts": {}, "extra": 1},
])
def test_the_outer_frame_is_checked(path: Path, data):
    _write(path, data)
    with pytest.raises(KnownHostsError):
        load_known_hosts(path)


def test_an_unknown_or_missing_field_is_an_error(path: Path):
    info = info_of("ed25519")
    unknown_field = {**_good(info), "note": "x"}
    _write(path, _file(unknown_field))
    with pytest.raises(KnownHostsError) as caught:
        load_known_hosts(path)
    assert "note" in str(caught.value) and "知らない欄" in str(caught.value)
    missing = _good(info)
    del missing["accepted_at"]
    _write(path, _file(missing))
    with pytest.raises(KnownHostsError) as caught:
        load_known_hosts(path)
    assert "accepted_at" in str(caught.value) and "ありません" in str(caught.value)


def test_a_wrong_type_is_an_error(path: Path):
    info = info_of("ed25519")
    for key, value in (("device", 5), ("key_type", ""), ("fingerprint", 3), ("key_base64", None)):
        _write(path, _file({**_good(info), key: value}))
        with pytest.raises(KnownHostsError):
            load_known_hosts(path)


def test_a_fingerprint_that_does_not_match_the_key_is_an_error(path: Path):
    info, other = info_of("ed25519"), info_of("ed25519")
    _write(path, _file({**_good(info), "fingerprint": other.fingerprint}))
    with pytest.raises(KnownHostsError) as caught:
        load_known_hosts(path)
    assert "fingerprint" in str(caught.value)


def test_a_bad_fingerprint_shape_is_an_error(path: Path):
    info = info_of("ed25519")
    _write(path, _file({**_good(info), "fingerprint": "MD5:aa:bb"}))
    with pytest.raises(KnownHostsError):
        load_known_hosts(path)


def test_a_key_type_that_does_not_match_the_key_is_an_error(path: Path):
    info = info_of("ed25519")
    _write(path, _file({**_good(info), "key_type": "ssh-rsa"}))
    with pytest.raises(KnownHostsError):
        load_known_hosts(path)


def test_a_bad_base64_is_an_error(path: Path):
    info = info_of("ed25519")
    _write(path, _file({**_good(info), "key_base64": "これは base64 ではない"}))
    with pytest.raises(KnownHostsError):
        load_known_hosts(path)


def test_the_blob_and_fingerprint_agree_with_the_openssh_form():
    info = info_of("ed25519")
    import base64

    assert sha256_fingerprint(base64.b64decode(info.key_base64)) == info.fingerprint


@pytest.mark.parametrize("stamp", ["2026-11-16T09:00:00", "2026-11-16", "昨日", ""])
def test_an_accepted_at_without_a_timezone_or_not_a_time_is_an_error(path: Path, stamp: str):
    info = info_of("ed25519")
    _write(path, _file({**_good(info), "accepted_at": stamp}))
    with pytest.raises(KnownHostsError):
        load_known_hosts(path)


def test_errors_do_not_contain_the_values_in_the_file(path: Path):
    info = info_of("ed25519")
    _write(path, _file({**_good(info), "device": "秘密の機器名-xyz", "fingerprint": "SHA256:" + "A" * 43}))
    with pytest.raises(KnownHostsError) as caught:
        load_known_hosts(path)
    text = str(caught.value)
    assert info.key_base64 not in text and "秘密の機器名-xyz" not in text and "A" * 43 not in text


def test_an_unwritable_place_is_an_error(tmp_path: Path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(KnownHostsError):
        accept_host_key(blocker / "known_hosts.json", unknown(info_of("ed25519")), audit=no_audit)


def test_a_broken_existing_file_stops_accepting_and_is_not_overwritten(path: Path):
    _write(path, "{こわれ")
    with pytest.raises(KnownHostsError):
        accept_host_key(path, unknown(info_of("ed25519")), audit=no_audit)
    assert path.read_text(encoding="utf-8") == "{こわれ"


# ---- 監査ログの関数（audit。REQ-24） ----


def test_accepting_a_new_key_calls_audit_once_before_the_file_is_written(path: Path):
    info = info_of("ed25519")
    calls: list = []

    def audit(record):
        calls.append((record, path.exists()))  # 呼ばれた時点では、まだ書いていない

    record = accept_host_key(path, unknown(info), audit=audit)
    assert len(calls) == 1
    assert calls[0] == (record, False)
    assert record.fingerprint == info.fingerprint and record.target == TARGET


def test_the_same_key_again_does_not_call_audit(path: Path):
    info = info_of("ed25519")
    accept_host_key(path, unknown(info), audit=no_audit)
    calls: list = []
    again = accept_host_key(path, unknown(info), audit=calls.append)
    assert calls == [] and again.fingerprint == info.fingerprint


def test_a_different_key_is_refused_without_calling_audit(path: Path):
    accept_host_key(path, unknown(info_of("ed25519")), audit=no_audit)
    before = path.read_text(encoding="utf-8")
    calls: list = []
    with pytest.raises(KnownHostsError):
        accept_host_key(path, unknown(info_of("ecdsa")), audit=calls.append)
    assert calls == [] and path.read_text(encoding="utf-8") == before


def test_when_audit_fails_nothing_is_written_and_the_error_comes_out_as_it_is(path: Path):
    class Boom(Exception):
        pass

    def audit(record):
        raise Boom("監査ログに書けません")

    with pytest.raises(Boom):
        accept_host_key(path, unknown(info_of("ed25519")), audit=audit)
    assert not path.exists()


def test_when_audit_fails_an_existing_file_is_not_changed(path: Path):
    accept_host_key(path, unknown(info_of("ed25519"), "192.0.2.10:22"), audit=no_audit)
    before = path.read_bytes()

    def audit(record):
        raise RuntimeError("x")

    with pytest.raises(RuntimeError):
        accept_host_key(path, unknown(info_of("ecdsa"), "192.0.2.20:22"), audit=audit)
    assert path.read_bytes() == before


def test_audit_is_a_required_argument(path: Path):
    with pytest.raises(TypeError):
        accept_host_key(path, unknown(info_of("ed25519")))  # type: ignore[call-arg]
    assert not path.exists()
