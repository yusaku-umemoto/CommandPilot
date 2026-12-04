"""ホスト鍵の確認（REQ-19・REQ-25）：偽の SSH サーバー（127.0.0.1）。

知らない鍵は指紋・合言葉つきで返し、人が「受け入れて接続」を押したときだけ記録して開く。違う鍵は両方の指紋・どの段か・打つ名前つきで断り、
人が「受け入れ直す」で機器の名前を打って一致したときだけ記録を差し替える（REQ-25）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from commandpilot.terminal.hostkeys import HostKeyInfo, sha256_fingerprint
from commandpilot.terminal.known_hosts import load_known_hosts
from commandpilot.terminal.link import host_key_info_from_pkey
from commandpilot.terminal.ssh_errors import ChangedHostKey, StageInfo, UnknownHostKey
from tests.gui.helpers import Rig
from tests.terminal.fake_ssh_hosts import PASSWORD, USERNAME, FakeSshHost, make_key


@pytest.fixture
def host():
    server = FakeSshHost()
    yield server
    server.close()


@pytest.fixture
def rig(tmp_path: Path, host):
    r = Rig(tmp_path)
    yield r
    r.close()


def ssh_params(host: FakeSshHost, **extra) -> dict:
    return {"kind": "ssh", "host": "127.0.0.1", "port": str(host.port), "username": USERNAME, "password": PASSWORD,
            "columns": 80, "rows": 24, **extra}


def first_unknown(rig: Rig, host: FakeSshHost) -> dict:
    result = rig.api.connect(ssh_params(host))
    assert result["ok"] is False and result["code"] == "host_key_unknown"
    return result


def test_an_unknown_key_returns_fingerprint_host_port_stage_and_a_passcode(rig, host):
    result = first_unknown(rig, host)
    expected = host_key_info_from_pkey(host.host_key)
    assert result["fingerprint"] == expected.fingerprint and result["fingerprint"].startswith("SHA256:")
    assert result["key_type"] == expected.key_type
    assert (result["host"], result["port"], result["target"]) == ("127.0.0.1", host.port, f"127.0.0.1:{host.port}")
    assert (result["stage"]["index"], result["stage"]["count"]) == (1, 1)
    assert result["passcode"] and "初めて" in result["message"]
    assert host.auth_log == []  # 認証は試されず、パスワードも送られていない
    assert not rig.known_hosts.exists()  # 返しただけでは記録しない
    assert not rig.log_directory.exists() or list(rig.log_directory.iterdir()) == []  # 端末ログも作らない


def test_accepting_records_the_key_and_opens(rig, host):
    first = first_unknown(rig, host)
    result = rig.api.accept_and_connect(ssh_params(host), first["passcode"], first["fingerprint"])
    assert result["ok"] is True and result["kind"] == "ssh" and result["raw_log"]
    records = load_known_hosts(rig.known_hosts)
    record = records.get(f"127.0.0.1:{host.port}")
    assert record is not None and record.fingerprint == first["fingerprint"]
    assert host.auth_log  # このときに初めて認証が試された
    assert len(list(rig.log_directory.iterdir())) == 2
    rig.api.disconnect(result["generation"])
    again = rig.api.connect(ssh_params(host))  # 2回目は聞かない
    assert again["ok"] is True


def test_the_password_is_not_kept_in_python(rig, host):
    first = first_unknown(rig, host)
    assert PASSWORD not in repr(vars(rig.api)) and PASSWORD not in repr(first)
    pending = next(iter(rig.api._pending.values()))
    assert PASSWORD not in repr(vars(pending)) and PASSWORD not in str(pending.unknown())
    result = rig.api.accept_and_connect(ssh_params(host), first["passcode"], first["fingerprint"])
    assert result["ok"] and PASSWORD not in repr(vars(rig.api)) and PASSWORD not in repr(result)
    assert PASSWORD not in repr(vars(rig.session))


def reachable(root: object) -> list[object]:
    """`root` から参照をたどって届くものを全部集める（型・モジュール・関数の先へは進まない）。"""
    import gc
    import types

    seen: dict[int, object] = {}
    stack = [root]
    while stack:
        obj = stack.pop()
        if id(obj) in seen or isinstance(obj, (type, types.ModuleType, types.FunctionType, types.BuiltinFunctionType)):
            continue
        seen[id(obj)] = obj
        stack.extend(gc.get_referents(obj))
    return list(seen.values())


def test_the_pending_confirmation_keeps_no_exception_traceback_or_password(rig, host):
    """確認待ちから参照をたどって届くものに、例外・呼び出しの記録・フレームが無く、パスワードの文字も無い。"""
    import types

    first_unknown(rig, host)
    assert len(rig.api._pending) == 1
    pending = next(iter(rig.api._pending.values()))
    found = reachable(pending)
    assert not [o for o in found if isinstance(o, (BaseException, types.TracebackType, types.FrameType))]
    assert not [o for o in found if isinstance(o, str) and PASSWORD in o]
    assert not [o for o in found if isinstance(o, (bytes, bytearray)) and PASSWORD.encode() in o]
    # 受け入れのために作り直した例外も、投げていないので呼び出しの記録が付いていない
    rebuilt = pending.unknown()
    assert rebuilt.__traceback__ is None and rebuilt.__context__ is None and rebuilt.__cause__ is None
    assert rebuilt.fingerprint == pending.fingerprint


def test_the_reachability_check_can_see_a_password_kept_by_an_exception():
    """上の検査が、例外の呼び出しの記録に残ったパスワードを見つけられること（検査の検査）。"""

    def holder(password: str) -> None:
        raise RuntimeError("x")

    try:
        holder("Secret-Value-1")
    except RuntimeError as exc:
        kept = exc
    import types

    found = reachable(kept)
    assert any(isinstance(o, types.FrameType) for o in found)
    assert any(isinstance(o, str) and o == "Secret-Value-1" for o in found)


@pytest.mark.parametrize("which", ["passcode", "fingerprint"])
def test_a_wrong_passcode_or_fingerprint_does_not_record(rig, host, which):
    first = first_unknown(rig, host)
    passcode, fingerprint = first["passcode"], first["fingerprint"]
    if which == "passcode":
        passcode = "wrong-passcode"
    else:
        fingerprint = sha256_fingerprint(b"other key")
    result = rig.api.accept_and_connect(ssh_params(host), passcode, fingerprint)
    assert result["ok"] is False and result["code"] == "accept_invalid"
    assert not rig.known_hosts.exists() and host.auth_log == []
    # 合言葉は1回だけ。失敗の後は、正しい合言葉でも受け入れられない
    retry = rig.api.accept_and_connect(ssh_params(host), first["passcode"], first["fingerprint"])
    assert retry["ok"] is False and retry["code"] == "accept_invalid" and not rig.known_hosts.exists()


def test_two_confirmations_can_wait_at_the_same_time_and_each_passcode_works_once(rig, host):
    """REQ-20：複数のタブが同時に確認待ちになれる。合言葉ごとに覚え、それぞれ1回だけ使える。"""
    old = first_unknown(rig, host)
    new = first_unknown(rig, host)
    assert old["passcode"] != new["passcode"] and len(rig.api._pending) == 2
    first = rig.api.accept_and_connect(ssh_params(host), old["passcode"], old["fingerprint"])
    assert first["ok"] is True and len(rig.api._pending) == 1
    other = rig.api.accept_and_connect(ssh_params(host), new["passcode"], new["fingerprint"])
    assert other["ok"] is True and not rig.api._pending
    assert first["generation"] != other["generation"]
    again = rig.api.accept_and_connect(ssh_params(host), old["passcode"], old["fingerprint"])
    assert again["ok"] is False and again["code"] == "accept_invalid"  # 同じ合言葉は2回使えない


def test_the_pending_confirmations_are_capped_and_the_oldest_is_dropped(rig, host):
    from commandpilot.gui.bridge import MAX_PENDING

    first = first_unknown(rig, host)
    others = [first_unknown(rig, host) for _ in range(MAX_PENDING)]
    assert len(rig.api._pending) == MAX_PENDING
    kept = rig.api.accept_and_connect(ssh_params(host), others[-1]["passcode"], others[-1]["fingerprint"])
    assert kept["ok"] is True  # 古いものを捨てても、新しいものは受け入れられる
    dropped = rig.api.accept_and_connect(ssh_params(host), first["passcode"], first["fingerprint"])
    assert dropped["ok"] is False and dropped["code"] == "accept_invalid"


def test_accepting_without_a_prior_confirmation_is_refused(rig, host):
    result = rig.api.accept_and_connect(ssh_params(host), "anything", sha256_fingerprint(b"x"))
    assert result["ok"] is False and result["code"] == "accept_invalid" and not rig.known_hosts.exists()
    assert host.connections == 0  # 機器へはつないでいない


def test_cancelling_drops_the_passcode(rig, host):
    first = first_unknown(rig, host)
    assert rig.api.cancel_host_key(first["passcode"]) == {"ok": True}
    assert not rig.api._pending
    result = rig.api.accept_and_connect(ssh_params(host), first["passcode"], first["fingerprint"])
    assert result["ok"] is False and result["code"] == "accept_invalid" and not rig.known_hosts.exists()


def test_a_changed_target_between_confirmation_and_accept_is_refused(rig, host):
    first = first_unknown(rig, host)
    result = rig.api.accept_and_connect(ssh_params(host, username="someone-else"), first["passcode"], first["fingerprint"])
    assert result["ok"] is False and result["code"] == "accept_invalid" and "接続先" in result["message"]
    assert not rig.known_hosts.exists()


def test_a_changed_key_is_refused_with_both_fingerprints_and_only_the_replace_door(rig, host):
    first = first_unknown(rig, host)
    accepted = rig.api.accept_and_connect(ssh_params(host), first["passcode"], first["fingerprint"])
    assert accepted["ok"]
    rig.api.disconnect(accepted["generation"])
    old = host_key_info_from_pkey(host.host_key)
    host.replace_host_key(make_key("ecdsa"))
    new = host_key_info_from_pkey(host.host_key)
    logged = len(host.auth_log)
    result = rig.api.connect(ssh_params(host))
    assert result["ok"] is False and result["code"] == "host_key_changed"
    assert result["expected_fingerprint"] == old.fingerprint and result["actual_fingerprint"] == new.fingerprint
    assert result["known_hosts"] == str(rig.known_hosts) and (result["host"], result["port"]) == ("127.0.0.1", host.port)
    assert "passcode" not in result  # 「知らない鍵」の受け入れの口は無い（受け入れ直しは replace_passcode。下のテスト）
    assert result["replace_available"] is True and result["new_fingerprint"] == new.fingerprint
    assert len(host.auth_log) == logged  # 断った後、認証は試されない
    # 受け入れの呼び出しをしても、記録は変わらない
    forced = rig.api.accept_and_connect(ssh_params(host), "x", new.fingerprint)
    assert forced["ok"] is False
    stored = json.loads(rig.known_hosts.read_text("utf-8"))
    assert old.fingerprint in json.dumps(stored) and new.fingerprint not in json.dumps(stored)


def test_a_broken_record_file_is_a_failure_with_the_location_and_does_not_accept(rig, host):
    rig.known_hosts.parent.mkdir(parents=True)
    rig.known_hosts.write_text("{ not json", "utf-8")
    result = rig.api.connect(ssh_params(host))
    assert result["ok"] is False and result["code"] == "known_hosts_error" and str(rig.known_hosts) in result["message"]
    assert host.connections == 0


def test_login_failure_comes_back_as_a_message_and_empty_password_is_not_kept(rig, host):
    first = first_unknown(rig, host)
    accepted = rig.api.accept_and_connect(ssh_params(host), first["passcode"], first["fingerprint"])
    assert accepted["ok"]
    rig.api.disconnect(accepted["generation"])
    result = rig.api.connect(ssh_params(host, password="wrong"))
    assert result["ok"] is False and result["code"] == "login_failed" and result["message"]
    assert "wrong" not in repr(result) and PASSWORD not in repr(result)


def test_the_stage_of_a_jump_host_is_shown(tmp_path):
    """踏み台のとき、どの段かを返り値に入れる（段の情報を持つ例外から返り値を作る）。"""
    blob = b"jump key"
    info = HostKeyInfo("ssh-ed25519", "AAAA", sha256_fingerprint(blob))
    stage = StageInfo(1, 2, "jump1", "192.0.2.10:22")

    def opener(target, **kwargs):
        raise UnknownHostKey(stage, info, "jump1")

    rig = Rig(tmp_path, opener=opener)
    try:
        result = rig.api.connect({"kind": "ssh", "host": "192.0.2.20", "username": "u", "password": "x"})
    finally:
        rig.close()
    assert result["code"] == "host_key_unknown"
    assert (result["stage"]["index"], result["stage"]["count"], result["stage"]["device"]) == (1, 2, "jump1")
    assert "1/2段目" in result["stage"]["label"] and "jump1" in result["stage"]["label"]
    assert (result["host"], result["port"]) == ("192.0.2.10", 22) and result["fingerprint"] == info.fingerprint


def test_an_ipv6_stage_target_is_split_into_host_and_port(tmp_path):
    info = HostKeyInfo("ssh-ed25519", "AAAA", sha256_fingerprint(b"v6"))
    stage = StageInfo(1, 1, "[2001:db8::1]:2222", "[2001:db8::1]:2222")

    def opener(target, **kwargs):
        raise UnknownHostKey(stage, info, None)

    rig = Rig(tmp_path, opener=opener)
    try:
        result = rig.api.connect({"kind": "ssh", "host": "2001:db8::1", "port": "2222", "username": "u"})
    finally:
        rig.close()
    assert (result["host"], result["port"]) == ("2001:db8::1", 2222)


def test_the_next_stage_asks_again_after_an_accept(tmp_path):
    """受け入れて開き直したとき、次の段がまた「知らない鍵」なら、もう一度確認を出す（合言葉は新しい）。"""
    calls: list[str] = []
    accepted_path = tmp_path / "data" / "known_hosts.json"
    infos = [host_key_info_from_pkey(make_key("ed25519")), host_key_info_from_pkey(make_key("ed25519"))]

    def opener(target, *, known_hosts, **kwargs):
        stage = StageInfo(len(calls) + 1, 2, f"hop{len(calls) + 1}", f"192.0.2.{10 + len(calls)}:22")
        info = infos[len(calls)]
        calls.append(stage.device)
        raise UnknownHostKey(stage, info, stage.device)

    rig = Rig(tmp_path, opener=opener)
    try:
        params = {"kind": "ssh", "host": "192.0.2.99", "username": "u"}
        first = rig.api.connect(params)
        second = rig.api.accept_and_connect(params, first["passcode"], first["fingerprint"])
    finally:
        rig.close()
    assert first["code"] == second["code"] == "host_key_unknown"
    assert first["passcode"] != second["passcode"] and first["fingerprint"] != second["fingerprint"]
    assert second["stage"]["index"] == 2
    recorded = load_known_hosts(accepted_path)
    assert recorded.get("192.0.2.10:22") is not None  # 1段目は記録され、2段目はまだ
    assert recorded.get("192.0.2.11:22") is None


# ---- 監査ログ（REQ-24）：受け入れると host_key_accepted が1行増える ----


def audit_lines(rig: Rig) -> list[dict]:
    if not rig.audit_file.exists():
        return []
    return [json.loads(line) for line in rig.audit_file.read_text("utf-8").splitlines()]


def test_accepting_adds_exactly_one_host_key_accepted_line(rig, host):
    from commandpilot.safety.audit import verify_audit_log

    assert audit_lines(rig) == []
    first = first_unknown(rig, host)
    assert audit_lines(rig) == []  # 確認を出しただけでは書かない
    result = rig.api.accept_and_connect(ssh_params(host), first["passcode"], first["fingerprint"])
    assert result["ok"] is True
    lines = audit_lines(rig)
    assert len(lines) == 1
    line = lines[0]
    assert line["kind"] == "host_key_accepted" and line["actor"]["entrance"] == "gui" and line["actor"]["os_user"]
    assert line["payload"] == {"target": f"127.0.0.1:{host.port}", "key_type": first["key_type"],
                               "fingerprint": first["fingerprint"], "device": None, "source": None}  # source は取り込みのときだけ（REQ-32）
    assert line["seq"] == "1" and line["task_id"] is None and re.search(r"[+-]\d\d:\d\d$", line["at"])  # タイムゾーン付き
    assert verify_audit_log(rig.audit_file).status == "ok"
    assert PASSWORD not in rig.audit_file.read_text("utf-8")  # 秘密は入らない


def test_accepting_the_same_key_again_does_not_add_a_line(rig, host):
    first = first_unknown(rig, host)
    accepted = rig.api.accept_and_connect(ssh_params(host), first["passcode"], first["fingerprint"])
    assert accepted["ok"] and len(audit_lines(rig)) == 1
    rig.api.disconnect(accepted["generation"])
    again = rig.api.connect(ssh_params(host))  # 記録がある：確認は出ない
    assert again["ok"] is True and len(audit_lines(rig)) == 1
    rig.api.disconnect(again["generation"])
    # 同じ鍵がすでに記録されているところへ、もう一度受け入れの呼び出しが来ても、行は増えない（記録も変わらない）
    stale = rig.api.accept_and_connect(ssh_params(host), "x", first["fingerprint"])
    assert stale["ok"] is False and len(audit_lines(rig)) == 1


def test_a_wrong_passcode_adds_no_line(rig, host):
    first = first_unknown(rig, host)
    result = rig.api.accept_and_connect(ssh_params(host), "wrong-passcode", first["fingerprint"])
    assert result["ok"] is False and audit_lines(rig) == []


def test_when_the_audit_log_cannot_be_written_the_key_is_not_recorded(tmp_path, host):
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    rig = Rig(tmp_path, audit_file=blocker / "audit" / "audit.jsonl")  # 親がファイルなので書けない
    try:
        first = first_unknown(rig, host)
        result = rig.api.accept_and_connect(ssh_params(host), first["passcode"], first["fingerprint"])
    finally:
        rig.close()
    assert result["ok"] is False and result["code"] == "audit_error"
    assert str(blocker) in result["message"] and "SSH ホストキーは登録していません" in result["message"]
    assert not rig.known_hosts.exists()  # ホスト鍵の記録も書かない
    assert host.auth_log == []  # 認証も試していない


def test_when_the_last_audit_line_is_broken_the_key_is_not_recorded(rig, host):
    rig.audit_file.parent.mkdir(parents=True)
    rig.audit_file.write_bytes(b"{this is not a record}\n")
    first = first_unknown(rig, host)
    result = rig.api.accept_and_connect(ssh_params(host), first["passcode"], first["fingerprint"])
    assert result["ok"] is False and result["code"] == "audit_error" and "SSH ホストキーは登録していません" in result["message"]
    assert not rig.known_hosts.exists()
    assert rig.audit_file.read_bytes() == b"{this is not a record}\n"  # 追記もしない


def test_an_api_without_an_audit_file_refuses_to_accept(tmp_path, host):
    rig = Rig(tmp_path, audit_file=None)
    try:
        first = first_unknown(rig, host)
        result = rig.api.accept_and_connect(ssh_params(host), first["passcode"], first["fingerprint"])
    finally:
        rig.close()
    assert result["ok"] is False and result["code"] == "audit_unavailable"
    assert not rig.known_hosts.exists() and host.auth_log == []


def test_the_two_stage_accept_writes_one_line_per_accepted_key(tmp_path):
    """踏み台：段ごとに、受け入れた鍵の分だけ行が増える（受け入れていない段の行は無い）。"""
    calls: list[str] = []
    infos = [host_key_info_from_pkey(make_key("ed25519")), host_key_info_from_pkey(make_key("ed25519"))]

    def opener(target, *, known_hosts, **kwargs):
        stage = StageInfo(len(calls) + 1, 2, f"hop{len(calls) + 1}", f"192.0.2.{10 + len(calls)}:22")
        info = infos[len(calls)]
        calls.append(stage.device)
        raise UnknownHostKey(stage, info, stage.device)

    rig = Rig(tmp_path, opener=opener)
    try:
        params = {"kind": "ssh", "host": "192.0.2.99", "username": "u"}
        first = rig.api.connect(params)
        rig.api.accept_and_connect(params, first["passcode"], first["fingerprint"])
        lines = audit_lines(rig)
    finally:
        rig.close()
    assert [(item["payload"]["target"], item["payload"]["device"]) for item in lines] == [("192.0.2.10:22", "hop1")]


# ---- 受け入れ直し（REQ-25）：古い鍵と新しい鍵の指紋を並べ、機器の名前を打って一致したときだけ差し替える ----


def accepted_then_changed(rig: Rig, host: FakeSshHost):
    """受け入れて記録してから、機器の鍵を変える。(古い鍵, 新しい鍵) を返す。"""
    first = first_unknown(rig, host)
    accepted = rig.api.accept_and_connect(ssh_params(host), first["passcode"], first["fingerprint"])
    assert accepted["ok"]
    rig.api.disconnect(accepted["generation"])
    old = host_key_info_from_pkey(host.host_key)
    host.replace_host_key(make_key("ecdsa"))
    return old, host_key_info_from_pkey(host.host_key)


def changed_result(rig: Rig, host: FakeSshHost) -> dict:
    result = rig.api.connect(ssh_params(host))
    assert result["ok"] is False and result["code"] == "host_key_changed"
    return result


def test_the_changed_key_offers_both_fingerprints_the_stage_and_the_name_to_type(rig, host):
    old, new = accepted_then_changed(rig, host)
    result = changed_result(rig, host)
    assert result["replace_available"] is True and result["replace_passcode"]
    assert (result["old_fingerprint"], result["new_fingerprint"]) == (old.fingerprint, new.fingerprint)
    assert (result["old_key_type"], result["new_key_type"]) == (old.key_type, new.key_type)
    assert result["type_name"] == f"127.0.0.1:{host.port}"  # その場で打つ接続は、ホスト:ポート
    assert (result["stage"]["index"], result["stage"]["count"]) == (1, 1)
    assert host.auth_log.count("password") == 1  # 断ったあとの認証はない（受け入れたときの1回だけ）


def test_a_wrong_name_does_not_replace_and_the_right_name_replaces_and_connects(rig, host):
    old, new = accepted_then_changed(rig, host)
    offer = changed_result(rig, host)
    logged = len(host.auth_log)
    wrong = rig.api.replace_and_connect(ssh_params(host), offer["replace_passcode"], "wrong-name")
    assert wrong["ok"] is False and wrong["code"] == "replace_name_mismatch" and wrong["remaining"] == 2
    assert wrong["discarded"] is False and len(host.auth_log) == logged
    assert load_known_hosts(rig.known_hosts).get(f"127.0.0.1:{host.port}").fingerprint == old.fingerprint  # type: ignore[union-attr]
    assert audit_lines(rig)[-1]["kind"] == "host_key_accepted"  # 差し替えの記録は書いていない
    typed = f"  {offer['type_name'].upper()}  "  # 前後の空白と大文字・小文字は見ない
    result = rig.api.replace_and_connect(ssh_params(host), offer["replace_passcode"], typed)
    assert result["ok"] is True and result["kind"] == "ssh"
    assert load_known_hosts(rig.known_hosts).get(f"127.0.0.1:{host.port}").fingerprint == new.fingerprint  # type: ignore[union-attr]
    line = audit_lines(rig)[-1]
    assert line["kind"] == "host_key_replaced" and line["actor"]["entrance"] == "gui"
    assert line["payload"] == {"target": f"127.0.0.1:{host.port}", "key_type": new.key_type, "fingerprint": new.fingerprint,
                               "old_key_type": old.key_type, "old_fingerprint": old.fingerprint, "device": None,
                               "stage": offer["stage"]["label"]}
    from commandpilot.safety.audit import verify_audit_log

    assert verify_audit_log(rig.audit_file).status == "ok"
    rig.api.disconnect(result["generation"])
    assert rig.api.connect(ssh_params(host))["ok"] is True  # 差し替えたので、次からは聞かない
    reuse = rig.api.replace_and_connect(ssh_params(host), offer["replace_passcode"], offer["type_name"])
    assert reuse["ok"] is False and reuse["code"] == "replace_invalid"  # 合言葉は1回だけ


def test_the_third_wrong_name_discards_the_confirmation(rig, host):
    old, _ = accepted_then_changed(rig, host)
    offer = changed_result(rig, host)
    remaining = [rig.api.replace_and_connect(ssh_params(host), offer["replace_passcode"], f"x{i}") for i in range(3)]
    assert [r["remaining"] for r in remaining] == [2, 1, 0]
    assert [r["discarded"] for r in remaining] == [False, False, True]
    right = rig.api.replace_and_connect(ssh_params(host), offer["replace_passcode"], offer["type_name"])
    assert right["ok"] is False and right["code"] == "replace_invalid"  # 捨てたあとは、正しい名前でも差し替えない
    assert load_known_hosts(rig.known_hosts).get(f"127.0.0.1:{host.port}").fingerprint == old.fingerprint  # type: ignore[union-attr]


def test_a_wrong_passcode_discards_every_pending_confirmation(rig, host):
    old, _ = accepted_then_changed(rig, host)
    first, second = changed_result(rig, host), changed_result(rig, host)
    assert first["replace_passcode"] != second["replace_passcode"] and len(rig.api._replace_pending) == 2
    bad = rig.api.replace_and_connect(ssh_params(host), "wrong-passcode", second["type_name"])
    assert bad["ok"] is False and bad["code"] == "replace_invalid" and not rig.api._replace_pending
    good = rig.api.replace_and_connect(ssh_params(host), second["replace_passcode"], second["type_name"])
    assert good["ok"] is False and good["code"] == "replace_invalid"
    assert load_known_hosts(rig.known_hosts).get(f"127.0.0.1:{host.port}").fingerprint == old.fingerprint  # type: ignore[union-attr]


def test_a_changed_target_between_the_offer_and_the_replace_is_refused(rig, host):
    old, _ = accepted_then_changed(rig, host)
    offer = changed_result(rig, host)
    result = rig.api.replace_and_connect(ssh_params(host, username="someone-else"), offer["replace_passcode"], offer["type_name"])
    assert result["ok"] is False and result["code"] == "replace_invalid" and "接続先" in result["message"]
    assert load_known_hosts(rig.known_hosts).get(f"127.0.0.1:{host.port}").fingerprint == old.fingerprint  # type: ignore[union-attr]


def test_cancelling_the_offer_drops_it(rig, host):
    accepted_then_changed(rig, host)
    offer = changed_result(rig, host)
    assert rig.api.cancel_host_key(offer["replace_passcode"]) == {"ok": True} and not rig.api._replace_pending
    result = rig.api.replace_and_connect(ssh_params(host), offer["replace_passcode"], offer["type_name"])
    assert result["ok"] is False and result["code"] == "replace_invalid"


def test_the_replace_door_needs_strings(rig, host):
    assert rig.api.replace_and_connect(ssh_params(host), None, "x")["code"] == "invalid_input"  # type: ignore[arg-type]
    assert rig.api.replace_and_connect(ssh_params(host), "p", None)["code"] == "invalid_input"  # type: ignore[arg-type]
    assert rig.api.replace_and_connect({"kind": "ssh"}, "p", "x")["code"] == "invalid_input"


def test_when_the_audit_log_cannot_be_written_the_key_is_not_replaced(rig, host, monkeypatch):
    from commandpilot.safety.audit import AuditError

    old, _ = accepted_then_changed(rig, host)
    offer = changed_result(rig, host)

    def boom(kind, **fields):
        raise AuditError("write_failed", "監査ログに書けません")

    monkeypatch.setattr(rig.api._audit, "record", boom)
    result = rig.api.replace_and_connect(ssh_params(host), offer["replace_passcode"], offer["type_name"])
    assert result["ok"] is False and result["code"] == "audit_error" and "再登録していません" in result["message"]
    assert load_known_hosts(rig.known_hosts).get(f"127.0.0.1:{host.port}").fingerprint == old.fingerprint  # type: ignore[union-attr]


def test_an_api_without_an_audit_file_refuses_to_replace(tmp_path, host):
    rig = Rig(tmp_path, audit_file=None)
    try:
        first = first_unknown(rig, host)
        # 監査ログが無いと受け入れもできないので、記録だけ先に作って、鍵を変える
        from tests.terminal.fake_ssh_hosts import record_host_key

        record_host_key(rig.known_hosts, host)
        host.replace_host_key(make_key("ecdsa"))
        offer = changed_result(rig, host)
        result = rig.api.replace_and_connect(ssh_params(host), offer["replace_passcode"], offer["type_name"])
        assert first["code"] == "host_key_unknown"
    finally:
        rig.close()
    assert result["ok"] is False and result["code"] == "audit_unavailable"


def test_a_key_that_could_not_be_fetched_again_offers_no_replace(tmp_path):
    stage = StageInfo(1, 1, "core1", "192.0.2.10:22")

    def opener(target, **kwargs):
        raise ChangedHostKey(stage, expected_fingerprint="SHA256:" + "A" * 43, actual_fingerprint="SHA256:" + "B" * 43,
                             known_hosts=Path("known_hosts.json"))

    rig = Rig(tmp_path, opener=opener)
    try:
        result = rig.api.connect({"kind": "ssh", "host": "192.0.2.10", "username": "u", "password": "x"})
    finally:
        rig.close()
    assert result["code"] == "host_key_changed" and result["replace_available"] is False
    assert "replace_passcode" not in result and "再接続してください" in result["message"]


def test_a_jump_stage_is_shown_and_its_device_name_is_the_name_to_type(tmp_path):
    new_info = host_key_info_from_pkey(make_key("ed25519"))
    stage = StageInfo(1, 2, "jump1", "192.0.2.10:22")

    def opener(target, **kwargs):
        raise ChangedHostKey(stage, expected_fingerprint="SHA256:" + "A" * 43, actual_fingerprint=new_info.fingerprint,
                             known_hosts=Path("known_hosts.json"), host_key=new_info, device_name="jump1",
                             expected_key_type="ssh-ed25519")

    rig = Rig(tmp_path, opener=opener)
    try:
        result = rig.api.connect({"kind": "ssh", "host": "192.0.2.20", "username": "u", "password": "x"})
    finally:
        rig.close()
    assert result["code"] == "host_key_changed" and result["replace_available"] is True
    assert (result["stage"]["index"], result["stage"]["count"], result["stage"]["device"]) == (1, 2, "jump1")
    assert "1/2段目" in result["stage"]["label"] and result["type_name"] == "jump1"


def test_the_replace_door_is_not_in_the_cli_and_the_screen_door_is_public(rig):
    from commandpilot.gui.bridge import PUBLIC_NAMES

    assert "replace_and_connect" in PUBLIC_NAMES and hasattr(rig.api, "replace_and_connect")
