"""監査ログ（safety/audit/）：kind の表・秘密の欄・鎖・追記だけであること（REQ-24。ADR-0022 決定2）。値はすべて架空。"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import commandpilot.safety.audit as audit_package
from commandpilot.safety.audit import (
    AUDIT_KINDS,
    ENTRANCES,
    KINDS,
    AuditError,
    AuditLog,
    audit_head,
    read_audit_log,
    verify_audit_log,
)
from commandpilot.safety.audit.kinds import is_secret_field_name

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "commandpilot"
JST = timezone(timedelta(hours=9))
FP = "SHA256:" + "B" * 43

# kind ごとの、表に合う欄の例（架空）
VALID = {
    "host_key_accepted": {"target": "192.0.2.10:22", "key_type": "ssh-ed25519", "fingerprint": FP, "device": "sw-1"},
    "host_key_replaced": {"target": "192.0.2.10:22", "key_type": "ssh-ed25519", "fingerprint": FP,
                          "old_key_type": "ssh-rsa", "old_fingerprint": "SHA256:" + "C" * 43},
    "host_key_auto_accepted": {"target": "192.0.2.10:22", "key_type": "ssh-ed25519", "fingerprint": FP,
                               "old_key_type": "ssh-rsa", "old_fingerprint": "SHA256:" + "C" * 43},
    "protected_setting_changed": {"place": "config.toml", "setting": "must_approve", "before": "all", "after": "off"},
    # REQ-84：コマンドの分類の上書きを変えた記録（前と後は決まった形の JSON 文字列の並び。変更の行つき）
    "rule_override_changed": {"place": "rules:linux", "setting": "overrides", "before": [], "after": ["{\"os\":\"linux\"}"], "os": "linux",
                              "changes": [{"action": "add", "file": "linux.yaml", "section": "change", "item": "apt・apt-get", "original": "change", "new": "read",
                                           "ident": "0123456789abcdef", "weakening": True}]},
    "protected_setting_manual_edit_found": {"place": "devices.json", "setting": "auto_allow", "saved": "inherit",
                                            "found": True},
    "device_placed": {"device": "core1", "folder": "東京/本社", "source": "import"},
    "folder_moved": {"old_path": "東京/本社", "new_path": "大阪/本社"},  # REQ-30
    # REQ-32：設定の書き出し・取り込み（ファイルは名前だけ。中身・合言葉は入れない）
    "config_exported": {"file": "backup.cpconf", "contents": ["devices", "credentials"], "encrypted": True},
    "devices_imported": {"added": 2, "changed": 0, "folders_added": 1, "skipped": 0},
    "config_imported": {"file": "backup.cpconf", "contents": ["devices", "credentials"], "encrypted": True,
                         "backup": "config-20261117-090000.cpconf"},
    # REQ-33：設定の覚え方（ファイルは名前だけ。中身・合言葉は入れない）
    "storage_mode_changed": {"before": "persistent", "after": "file", "local_removed": False, "file": "settings.cpconf"},
    "storage_file_loaded": {"file": "settings.cpconf", "contents": ["devices", "credentials"], "encrypted": True},
    "storage_file_written": {"file": "settings.cpconf", "contents": ["devices", "credentials"], "encrypted": True,
                             "reason": "change"},
    # REQ-34：ホスト鍵の記録を消した（CLI の hostkeys remove。画面には無い操作）
    "host_key_removed": {"target": "192.0.2.10:22", "key_type": "ssh-ed25519", "fingerprint": FP, "device": "sw-1"},
    # REQ-42：AI の1手の承認の答え（コマンドの文は入れない。ハッシュと分類だけ）と、接続先の確認
    "command_approval": {"device": "core1", "hostname": "core-sw01.example.local", "binding_hash": "a" * 64, "approved": True,
                         "stage": "semi_auto", "unit": "per_step", "lines": ["change", "read+heavy_read"], "subject": "command",
                         "batch": True, "must_off": ["危険"]},
    "target_checked": {"device": "core1", "result": "match", "phase": "before", "prompt_host": "core-sw01",
                       "registered_host": "core-sw01.example.local"},
    # REQ-61：作業の記録の退避の4つの操作（件数の表だけ。ファイルの名前は入れない）
    "records_operation": {"caller": "PartsPilot", "caller_version": "0.1.0", "correlation_id": "PP-20261121-0001",
                          "operation": "records-delete", "outcome": "review", "error": None,
                          "counts": {"work_records": {"deleted": 3, "kept_audit_log": 1}}},
    # REQ-75：AI が自分で検索した案件資料の箇所を部品へ渡す前の記録（検索の言葉・案件・出典・文字数・SHA-256 だけ。本文は入れない）
    "rag_documents_found": {"phase": "intake", "number": 1, "terms": ["core-sw01", "IP アドレス"], "cases": ["架空案件A"], "mode": "masked",
                            "documents": [{"case": "架空案件A", "source": "net.xlsx / Net / A1:C3", "chars": 120, "sha256": "b" * 64, "secret_cells": 1}]},
    # REQ-72：資料の送信の記録（名前・SHA-256・件数と送り先だけ。本文・画像・パスは入れない）
    "llm_attachments_sent": {"documents": [{"name": "設計.pdf", "sha256": "a" * 64, "chars": 120, "sections": 3}],
                             "mode": "masked", "images_sent": False, "image_count": 0,
                             "destinations": [{"part": "intake", "profile_id": "default", "model": "m1"}]},
    # REQ-80：接続欄から直接つないだシリアルで「シリアル」フォルダの決まりを当てた記録（ポート・速さ・プロンプトの名前・フォルダ・機種。画面だけ）
    "direct_serial_policy_applied": {"device": "C1000（シリアル COM3）", "port": "COM3", "baud": 9600, "prompt_name": "C1000",
                                     "folder": "シリアル", "platform": "cisco-ios"},
    # REQ-96：AI の欄から頼まれたアプリの操作を、行う前と、人が接続の一覧で選んだ後に書く記録（画面だけ）。依頼の文は伏せ字の後。認証情報の欄は無い
    "ai_app_action": {"phase": "before", "request": "core-sw01 につないで", "op": "connect", "category": "B", "target": "devices=1 count=one", "devices": [],
                      "outcome": "planned"},
}
# 決めた入口（回答2）
ALLOWED = {
    "host_key_accepted": {"gui", "cli"},  # REQ-32：設定の取り込みで足した記録（CLI でも、人が TTY で確かめたあと）
    "host_key_replaced": {"gui", "cli"},  # REQ-34：CLI の hostkeys replace（人が TTY で機器の名前を打ったあと）
    "host_key_auto_accepted": {"gui", "cli"},
    "protected_setting_changed": {"gui", "cli"},  # REQ-32：設定の取り込みを CLI で TTY の確認のあとに行うとき
    "rule_override_changed": {"gui", "cli"},  # REQ-84：分類の上書きは、画面と、人が TTY で確かめたあとの CLI だけ
    "protected_setting_manual_edit_found": {"gui", "cli", "pilot_call"},
    "device_placed": {"gui", "cli"},  # REQ-25：画面と CLI（取り込み）
    "folder_moved": {"gui", "cli"},  # REQ-30：フォルダを別のフォルダの中へ移した記録。人が確かめる操作（画面の窓か、CLI の TTY）
    "host_key_removed": {"cli"},  # REQ-34：画面にこの操作は無いので CLI だけ
    "config_exported": {"gui", "cli"},  # REQ-32
    "config_imported": {"gui", "cli"},  # REQ-32
    "devices_imported": {"gui", "cli"},  # 機器一覧の取り込み（件数だけ）
    "storage_mode_changed": {"gui", "cli"},  # REQ-33
    "storage_file_loaded": {"gui", "cli"},  # REQ-33
    "storage_file_written": {"gui", "cli"},  # REQ-33
    "command_approval": {"gui", "cli"},  # REQ-42：承認は人だけ。画面と CLI だけ（シリーズの他のソフトの入口からは書けない）
    "target_checked": {"gui", "cli", "pilot_call"},  # REQ-42：接続先の確認は全部の入口
    "records_operation": {"pilot_call"},  # REQ-61：作業の記録の退避は、シリーズの他のソフトからの呼び出しだけ
    "rag_documents_found": {"gui", "cli"},  # REQ-75：AI が検索した案件資料を部品へ渡す前の記録。画面と CLI（flow run investigate も検索する）
    "direct_serial_policy_applied": {"gui"},  # REQ-80：直接つないだシリアルは画面（接続欄）だけ
    "ai_app_action": {"gui"},  # REQ-96：AI の欄のアプリの操作は画面だけ（CLI・pilot_call・TTY でない CLI からは書けない）
    "llm_attachments_sent": {"gui", "cli"},  # REQ-72：資料を LLM へ送ることの記録は、確認の画面がある画面と、端末で人が yes と打った後の CLI だけ（REQ-74）
}


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "data" / "audit" / "audit.jsonl"


def make(path: Path, entrance: str = "gui", **options) -> AuditLog:
    return AuditLog(path, entrance=entrance, **options)


def lines(path: Path) -> list[str]:
    return path.read_bytes().decode("utf-8").split("\n")[:-1]


# ---- kind の表 ----


def test_the_kinds_are_the_ones_in_the_requests():
    assert AUDIT_KINDS == ("host_key_accepted", "host_key_replaced", "host_key_auto_accepted",
                           "protected_setting_changed", "rule_override_changed", "protected_setting_manual_edit_found", "device_placed",
                           "folder_moved", "config_exported", "config_imported", "devices_imported", "storage_mode_changed",
                           "storage_file_loaded", "storage_file_written", "host_key_removed", "command_approval", "target_checked",
                           "records_operation", "rag_documents_found", "llm_attachments_sent", "direct_serial_policy_applied", "ai_app_action")  # REQ-96 で ai_app_action を足した
    assert set(VALID) == set(KINDS) == set(ALLOWED)
    assert ENTRANCES == ("gui", "cli", "pilot_call")


@pytest.mark.parametrize("kind", AUDIT_KINDS)
@pytest.mark.parametrize("entrance", ENTRANCES)
def test_every_kind_is_writable_only_from_its_entrances(tmp_path: Path, kind: str, entrance: str):
    """表の全部の組み合わせ：決めた入口からは書け、それ以外の入口からは entrance_not_allowed になって行が増えない。"""
    path = tmp_path / "audit" / "audit.jsonl"
    log = make(path, entrance)
    if entrance in ALLOWED[kind]:
        record = log.record(kind, **VALID[kind])
        assert record.entrance == entrance and record.seq == 1
        assert len(lines(path)) == 1
    else:
        with pytest.raises(AuditError) as caught:
            log.record(kind, **VALID[kind])
        assert caught.value.code == "entrance_not_allowed"
        assert not path.exists()  # 行もファイルも増えない


def test_a_refused_entrance_adds_no_line_to_an_existing_log(path: Path):
    make(path, "gui").record("host_key_accepted", **VALID["host_key_accepted"])
    before = path.read_bytes()
    with pytest.raises(AuditError):
        make(path, "pilot_call").record("host_key_auto_accepted", **VALID["host_key_auto_accepted"])
    assert path.read_bytes() == before


def test_the_message_of_a_refused_entrance_names_the_allowed_ones_only(path: Path):
    with pytest.raises(AuditError) as caught:
        make(path, "pilot_call").record("protected_setting_changed", **VALID["protected_setting_changed"])
    assert "gui" in str(caught.value) and "cli" in str(caught.value) and "protected_setting_changed" in str(caught.value)
    assert "pilot_call は" not in str(caught.value).split("（")[0]


def test_an_unknown_entrance_is_refused_when_the_log_is_made(path: Path):
    with pytest.raises(AuditError) as caught:
        AuditLog(path, entrance="mcp_client")
    assert caught.value.code == "entrance_not_allowed"


def test_an_unknown_kind_is_refused(path: Path):
    with pytest.raises(AuditError) as caught:
        make(path).record("approval_granted", target="x")
    assert caught.value.code == "unknown_kind" and not path.exists()


def test_the_optional_device_is_written_as_null_when_left_out(path: Path):
    fields = {k: v for k, v in VALID["host_key_accepted"].items() if k != "device"}
    record = make(path).record("host_key_accepted", **fields)
    assert record.payload["device"] is None
    assert verify_audit_log(path).status == "ok"


def test_setting_values_may_be_text_bool_int_null_or_a_list_of_text(path: Path):
    log = make(path)
    for value in ("all", True, False, 3, None, ["p1", "p2"], ("p1",)):
        log.record("protected_setting_changed", place="config.toml", setting="x", before=value, after=value)
    assert verify_audit_log(path).records == 7


@pytest.mark.parametrize("fields, name", [
    ({"target": ""}, "target"),  # 空の文字
    ({"target": 5}, "target"),
    ({"device": 5}, "device"),
    ({"fingerprint": None}, "fingerprint"),
])
def test_a_wrong_type_is_payload_invalid_and_the_message_has_no_value(path: Path, fields: dict, name: str):
    with pytest.raises(AuditError) as caught:
        make(path).record("host_key_accepted", **{**VALID["host_key_accepted"], **fields})
    assert caught.value.code == "payload_invalid" and name in str(caught.value)
    assert not path.exists()


@pytest.mark.parametrize("value", [{"nested": "dict"}, [1, 2], object(), 1.5])
def test_nested_or_odd_setting_values_are_refused(path: Path, value):
    with pytest.raises(AuditError) as caught:
        make(path).record("protected_setting_changed", place="p", setting="s", before=value, after="x")
    assert caught.value.code == "payload_invalid" and not path.exists()


def test_an_unknown_field_or_a_missing_required_field_is_payload_invalid(path: Path):
    log = make(path)
    with pytest.raises(AuditError) as extra:
        log.record("host_key_accepted", **VALID["host_key_accepted"], note="x")
    assert extra.value.code == "payload_invalid" and "note" in str(extra.value)
    fields = {k: v for k, v in VALID["host_key_accepted"].items() if k != "fingerprint"}
    with pytest.raises(AuditError) as missing:
        log.record("host_key_accepted", **fields)
    assert missing.value.code == "payload_invalid" and "fingerprint" in str(missing.value)
    assert not path.exists()


def test_task_id_must_be_text_or_none(path: Path):
    with pytest.raises(TypeError):
        make(path).record("host_key_accepted", task_id=5, **VALID["host_key_accepted"])  # type: ignore[arg-type]
    assert not path.exists()
    record = make(path).record("host_key_accepted", task_id="task-1", **VALID["host_key_accepted"])
    assert record.task_id == "task-1" and json.loads(lines(path)[0])["task_id"] == "task-1"


# ---- 秘密の欄 ----


@pytest.mark.parametrize("name", [
    "password", "enable_password", "api-key", "API_KEY", "token", "access_token", "secret", "client-secret",
    "passphrase", "passwd", "private_key", "apikey", "pass", "pw", "pwd", "key", "enable", "Password", "ENABLE",
])
def test_a_secret_field_is_refused_and_no_line_is_written(path: Path, name: str):
    value = "Fake-Secret-Value-9"
    with pytest.raises(AuditError) as caught:
        make(path).record("host_key_accepted", **VALID["host_key_accepted"], **{name: value})
    assert caught.value.code == "secret_field"
    assert name in str(caught.value) and value not in str(caught.value)  # 欄名だけで、値は文に入らない
    assert not path.exists()


def test_the_secret_check_comes_before_the_other_checks(path: Path):
    """表に無い欄・型の誤り・入口の誤りがあっても、秘密の欄名があれば誤りの種類は secret_field。"""
    with pytest.raises(AuditError) as caught:
        make(path, "pilot_call").record("host_key_accepted", password="x", target=5, nothing_else=1)
    assert caught.value.code == "secret_field"


@pytest.mark.parametrize("name", ["key_type", "old_key_type", "fingerprint", "old_fingerprint", "target", "device",
                                  "place", "setting", "before", "after", "saved", "found", "stage", "in_device_list", "folder",
                                  "source", "port", "baud", "prompt_name", "platform"])
def test_the_real_field_names_are_not_taken_for_secrets(name: str):
    assert not is_secret_field_name(name)


def test_no_field_name_in_the_table_is_secret_looking():
    for spec in KINDS.values():
        for name in (*spec.required, *spec.optional):
            assert not is_secret_field_name(name), name


# ---- 行の中身 ----


def test_every_line_has_a_timezone_a_user_and_an_entrance(path: Path):
    for entrance, kind in (("gui", "host_key_accepted"), ("cli", "host_key_auto_accepted"),
                           ("pilot_call", "protected_setting_manual_edit_found")):
        make(path, entrance).record(kind, **VALID[kind])
    for text in lines(path):
        item = json.loads(text)
        moment = datetime.fromisoformat(item["at"])
        assert moment.utcoffset() is not None  # タイムゾーン付き
        assert re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}[+-]\d\d:\d\d$", item["at"])
        assert item["actor"]["os_user"] and item["actor"]["entrance"] in ENTRANCES
    assert [json.loads(t)["actor"]["entrance"] for t in lines(path)] == ["gui", "cli", "pilot_call"]


def test_the_clock_and_the_user_can_be_replaced_and_are_written(path: Path):
    log = make(path, now=lambda: datetime(2026, 11, 16, 10, 0, tzinfo=JST), os_user=lambda: "operator-a")
    record = log.record("host_key_accepted", **VALID["host_key_accepted"])
    assert record.at == "2026-11-16T10:00:00.000+09:00" and record.os_user == "operator-a"


def test_the_default_user_is_the_os_user(path: Path):
    import getpass

    record = make(path).record("host_key_accepted", **VALID["host_key_accepted"])
    assert record.os_user == getpass.getuser()


def test_when_the_os_user_cannot_be_read_it_is_unknown(path: Path, monkeypatch: pytest.MonkeyPatch):
    import getpass

    def fail() -> str:
        raise OSError("no user")

    monkeypatch.setattr(getpass, "getuser", fail)
    assert make(path).record("host_key_accepted", **VALID["host_key_accepted"]).os_user == "unknown"


def test_a_clock_without_a_timezone_is_a_value_error_and_nothing_is_written(path: Path):
    log = make(path, now=lambda: datetime(2026, 11, 16, 10, 0))
    with pytest.raises(ValueError):
        log.record("host_key_accepted", **VALID["host_key_accepted"])
    assert not path.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="権限の数字は Windows では意味が違う")
def test_the_file_is_private_to_the_user(path: Path):
    make(path).record("host_key_accepted", **VALID["host_key_accepted"])
    assert (path.stat().st_mode & 0o777) == 0o600


def test_non_ascii_text_is_written_as_it_is(path: Path):
    make(path).record("host_key_accepted", **{**VALID["host_key_accepted"], "device": "本社-核心スイッチ"})
    assert "本社-核心スイッチ" in path.read_text(encoding="utf-8")
    assert verify_audit_log(path).status == "ok"


def test_read_audit_log_returns_the_lines_without_checking_hashes(path: Path):
    log = make(path)
    log.record("host_key_accepted", **VALID["host_key_accepted"])
    log.record("protected_setting_changed", **VALID["protected_setting_changed"])
    reading = read_audit_log(path)
    assert [(e.line, e.seq, e.kind, e.entrance) for e in reading.entries] == [
        (1, 1, "host_key_accepted", "gui"), (2, 2, "protected_setting_changed", "gui")]
    assert reading.entries[0].payload["fingerprint"] == FP and reading.unreadable_lines == ()
    assert read_audit_log(path.parent / "none.jsonl").entries == ()


def test_read_audit_log_reports_the_unreadable_lines(path: Path):
    make(path).record("host_key_accepted", **VALID["host_key_accepted"])
    with open(path, "ab") as handle:
        handle.write(b"not json\n")
    reading = read_audit_log(path)
    assert len(reading.entries) == 1 and reading.unreadable_lines == (2,)


# ---- 鎖が壊れているとき・書けないとき ----


@pytest.mark.parametrize("damage", [
    pytest.param(lambda data: data[:-1], id="no-final-newline"),
    pytest.param(lambda data: data + b"{not json\n", id="garbage-line"),
    pytest.param(lambda data: data + b"\n", id="blank-line"),
    pytest.param(lambda data: data.replace(b"sw-1", b"sw-2"), id="last-line-rewritten"),
    pytest.param(lambda data: data + b"\xff\xfe\n", id="not-utf8"),
])
def test_a_broken_last_line_stops_appending(path: Path, damage):
    log = make(path)
    log.record("host_key_accepted", **VALID["host_key_accepted"])
    path.write_bytes(damage(path.read_bytes()))
    before = path.read_bytes()
    with pytest.raises(AuditError) as caught:
        log.record("host_key_accepted", **VALID["host_key_accepted"])
    assert caught.value.code == "chain_broken" and str(path) in str(caught.value)
    assert path.read_bytes() == before  # 追記しない


def test_an_empty_existing_file_starts_the_chain(path: Path):
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    assert make(path).record("host_key_accepted", **VALID["host_key_accepted"]).seq == 1


def test_an_unwritable_place_is_write_failed_with_the_place_and_the_reason(tmp_path: Path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    target = blocker / "audit" / "audit.jsonl"
    with pytest.raises(AuditError) as caught:
        make(target).record("host_key_accepted", **VALID["host_key_accepted"])
    assert caught.value.code == "write_failed"
    assert str(target) in str(caught.value) and "（" in str(caught.value)  # 場所と理由


def test_a_directory_in_place_of_the_file_is_an_error_not_a_crash(path: Path):
    path.mkdir(parents=True)
    with pytest.raises(AuditError) as caught:
        make(path).record("host_key_accepted", **VALID["host_key_accepted"])
    assert caught.value.code in ("write_failed", "read_failed")
    with pytest.raises(AuditError):
        verify_audit_log(path)


# ---- 同時に書く ----

_WRITER = (
    "import sys\n"
    "from pathlib import Path\n"
    "from commandpilot.safety.audit import AuditLog\n"
    "log = AuditLog(Path(sys.argv[1]), entrance='gui')\n"
    "for i in range(int(sys.argv[2])):\n"
    "    log.record('host_key_accepted', target=f'192.0.2.{i % 250 + 1}:22', key_type='ssh-ed25519',"
    " fingerprint='SHA256:' + 'D' * 43)\n"
)


def test_threads_and_processes_writing_at_once_keep_one_chain(path: Path):
    path.parent.mkdir(parents=True)
    env = {"PYTHONPATH": str(ROOT / "src"), "PATH": os.environ.get("PATH", "")}
    procs = [subprocess.Popen([sys.executable, "-I", "-c", _WRITER, str(path), "15"], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(3)]
    errors: list[BaseException] = []

    def work() -> None:
        try:
            log = make(path)
            for i in range(15):
                log.record("host_key_accepted", **{**VALID["host_key_accepted"], "device": f"t-{i}"})
        except BaseException as exc:  # noqa: BLE001 - 失敗を集めて、下で見せる
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    for proc in procs:
        out, err = proc.communicate(timeout=120)
        assert proc.returncode == 0, err.decode()
    assert errors == []
    result = verify_audit_log(path)
    assert (result.status, result.records) == ("ok", 90)
    seqs = [int(json.loads(t)["seq"]) for t in lines(path)]
    assert seqs == list(range(1, 91))  # 重ならず、抜けない


# ---- 限界（最後の行を消したとき）----


def test_deleting_the_last_line_is_not_found_by_the_chain_alone(path: Path):
    """限界：鎖だけでは、最後の行（何行でも）を消したことは見つけられない。別に控えた最後のハッシュ（expect_head）で見つける。"""
    log = make(path)
    records = [log.record("host_key_accepted", **{**VALID["host_key_accepted"], "device": f"d{i}"}) for i in range(5)]
    path.write_bytes(("\n".join(lines(path)[:4]) + "\n").encode("utf-8"))  # 5行目を消す
    assert verify_audit_log(path).status == "ok"  # 見つけられない
    assert verify_audit_log(path, expect_head=records[4].hash).expect_found is False  # 控えがあれば見つかる
    assert verify_audit_log(path, expect_head=records[3].hash).expect_found is True
    path.write_bytes(("\n".join(lines(path)[:1]) + "\n").encode("utf-8"))  # 何行でも同じ
    assert verify_audit_log(path).status == "ok"
    assert verify_audit_log(path, expect_head=records[4].hash).expect_found is False
    path.unlink()  # ファイルごと消しても同じ
    assert verify_audit_log(path).status == "ok"


def test_the_next_record_after_a_deleted_last_line_continues_from_the_remaining_chain(path: Path):
    log = make(path)
    for i in range(3):
        log.record("host_key_accepted", **{**VALID["host_key_accepted"], "device": f"d{i}"})
    path.write_bytes(("\n".join(lines(path)[:2]) + "\n").encode("utf-8"))
    assert log.record("host_key_accepted", **VALID["host_key_accepted"]).seq == 3
    assert verify_audit_log(path).status == "ok"
    head = audit_head(path)
    assert head is not None and head.seq == 3


# ---- verify が見つける壊れ方の種類 ----


def _five(path: Path) -> None:
    log = make(path)
    for i in range(5):
        log.record("host_key_accepted", **{**VALID["host_key_accepted"], "device": f"d{i}"})


def test_verify_kinds_of_damage(path: Path):
    _five(path)
    good = lines(path)

    def put(items: list[str], final_newline: bool = True) -> None:
        path.write_bytes(("\n".join(items) + ("\n" if final_newline else "")).encode("utf-8"))

    put([*good[:2], "{not json", *good[3:]])
    assert _found(path) == (3, "unreadable")
    put([*good[:2], "", *good[3:]])
    assert _found(path) == (3, "unreadable")
    put([*good[:2], json.dumps(json.loads(good[2])["payload"]), *good[3:]])
    assert _found(path) == (3, "unreadable")  # 項目が足りない
    put([*good[:2], good[2].replace(",", ", ", 1), *good[3:]])
    assert _found(path) == (3, "not_canonical")  # 空白を足しただけ
    put([*good[:2], good[2].replace(json.loads(good[2])["hash"], "0" * 64), *good[3:]])
    assert _found(path) == (3, "hash_mismatch")  # hash の欄だけ
    put([*good[:2], good[2].replace(json.loads(good[2])["prev_hash"], "1" * 64), *good[3:]])
    assert _found(path) == (3, "hash_mismatch")  # prev_hash の欄だけ
    put(good, final_newline=False)
    assert _found(path) == (5, "incomplete")
    put(good)
    assert verify_audit_log(path).status == "ok"


def _found(path: Path) -> tuple[int | None, str | None]:
    result = verify_audit_log(path)
    assert result.status == "broken"
    return result.first_broken_line, result.broken_kind


def test_a_one_character_rewrite_in_the_middle_is_found_on_that_line(path: Path):
    _five(path)
    text = path.read_text(encoding="utf-8")
    first = text.index('"device":"d2"') + len('"device":"d')
    path.write_text(text[:first] + "3" + text[first + 1:], encoding="utf-8")  # 3行目の d2 を d3 に（1文字）
    assert _found(path) == (3, "hash_mismatch")


def test_a_deleted_middle_line_is_found_at_the_line_after_the_gap(path: Path):
    _five(path)
    items = lines(path)
    del items[1]
    path.write_bytes(("\n".join(items) + "\n").encode("utf-8"))
    assert _found(path) == (2, "seq_gap")


# ---- 追記だけ（ソースの検査）----

AUDIT_DIR = SRC / "safety" / "audit"
FORBIDDEN_CALLS = ("truncate", "unlink", "remove", "rmtree", "rename", "ftruncate", "write_text", "write_bytes",
                   "rmdir", "utime", "chmod")
FORBIDDEN_DOTTED = ("os.replace", "shutil.move", "os.rename", "os.remove", "os.unlink")  # 文字の replace と区別するため、モジュール名つきで見る


def _source_calls(tree: ast.AST) -> list[tuple[str, int]]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                found.append((f"{func.value.id}.{func.attr}", node.lineno))
            found.append((name, node.lineno))
    return found


def test_the_audit_folder_has_no_way_to_rewrite_or_delete_the_file():
    for source in sorted(AUDIT_DIR.glob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for name, line in _source_calls(tree):
            assert name not in (*FORBIDDEN_CALLS, *FORBIDDEN_DOTTED), f"{source.name}:{line} {name}"
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "open" and len(node.args) > 1:
                mode = node.args[1]
                if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
                    assert not set(mode.value) & {"w", "+"} or mode.value == "a+b", f"{source.name}:{node.lineno} {mode.value}"
                    # a+b は隣の ``audit.lock``（ロックだけ。中身は書かない）にだけ使う
                    if mode.value == "a+b":
                        assert source.name == "audit.py"
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in ("O_TRUNC", "O_RDWR"):
                raise AssertionError(f"{source.name}:{node.lineno} {node.attr}")


def test_the_one_file_open_for_writing_is_append_only():
    text = (AUDIT_DIR / "audit.py").read_text(encoding="utf-8")
    assert text.count("os.open(") == 1 and "O_WRONLY | os.O_APPEND | os.O_CREAT" in text
    assert text.count('open(lock_path, "a+b")') == 1  # ロックのファイルだけ


def test_the_public_names_have_no_delete_or_rewrite():
    for name in audit_package.__all__:
        assert not re.search(r"delete|remove|update|rewrite|truncate|purge|clear|edit|modify|erase", name, re.I), name
    members = [n for n in dir(AuditLog) if not n.startswith("_")]
    assert sorted(members) == ["entrance", "path", "record"]


def test_the_cli_writes_only_the_device_placed_record():
    """CLI が監査ログに書くのは、取り込み（devices import）で足した機器の置き場所（device_placed。REQ-25）だけ。
    監査ログを見るコマンド（audit list・verify）の部品は書く口を使わない。"""
    source = (SRC / "cli" / "render_audit.py").read_text(encoding="utf-8")
    main = (SRC / "cli" / "main.py").read_text(encoding="utf-8")
    assert "AuditLog" not in source and ".record(" not in source
    assert main.count(".record(") == 2 and 'log.record("device_placed"' in main and 'log.record("devices_imported"' in main
    assert main.count("AuditLog") == 2  # import と作る所だけ（取り込みの置き場所の記録の中）


# ---- 依存の向き ----


def test_no_terminal_file_imports_the_safety_layer():
    """端末の層は安全の層（監査ログ）を知らない（依存の向きは安全 → 端末。逆向きの import をしない）。"""
    for source in sorted((SRC / "terminal").rglob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
                if node.level:  # 相対の import（terminal から safety へ ..safety）
                    names = ["." * node.level + (node.module or "")]
                    names += [f"{names[0]}.{alias.name}" for alias in node.names]
            for name in names:
                assert "commandpilot.safety" not in name and not re.match(r"^\.+safety", name), f"{source.name}: {name}"


def test_the_audit_package_does_not_import_the_screen_the_cli_or_the_terminal():
    for source in sorted(AUDIT_DIR.glob("*.py")):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not re.match(r"commandpilot\.(gui|cli|terminal|parts|flows|tools)\b", node.module), node.module


# ---- わざと書き換えられた行でも落ちない（読めない行・壊れた行として扱う）----


def _dump(obj: dict) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _evil_line(kind: str, good_line: str) -> bytes:
    if kind == "huge-seq":  # 5000 桁の通し番号（正準形のまま）
        return _dump({**json.loads(good_line), "seq": "9" * 5000}).encode("ascii")
    if kind == "deep-nesting":  # 20万段の入れ子の配列だけの行
        return b"[" * 200_000 + b"]" * 200_000
    if kind == "deep-payload":  # 形は合うが、payload の入れ子が深すぎる行
        obj = json.loads(good_line)
        return (_dump({**obj, "payload": {"x": "@@"}}).replace('"@@"', "[" * 5000 + "]" * 5000)).encode("ascii")
    # 対になっていないサロゲート（JSON としては読める）
    obj = json.loads(good_line)
    return _dump({**obj, "payload": {**obj["payload"], "device": "\ud800"}}).encode("ascii")


EVIL = ["huge-seq", "deep-nesting", "deep-payload", "lone-surrogate"]
EXPECTED_KIND = {"huge-seq": "unreadable", "deep-nesting": "unreadable", "deep-payload": "not_canonical",
                 "lone-surrogate": "not_canonical"}


def _with_evil(path: Path, kind: str, *, position: int) -> list[bytes]:
    """5行書いたあと、position 行目（1始まり）を kind の行に置き換える。"""
    log = make(path)
    for i in range(5):
        log.record("host_key_accepted", **{**VALID["host_key_accepted"], "device": f"d{i}"})
    items = path.read_bytes().split(b"\n")[:-1]
    items[position - 1] = _evil_line(kind, items[position - 1].decode("utf-8"))
    path.write_bytes(b"\n".join(items) + b"\n")
    return items


@pytest.mark.parametrize("kind", EVIL)
@pytest.mark.parametrize("position", [3, 5])
def test_verify_names_the_line_of_an_evil_line_instead_of_crashing(path: Path, kind: str, position: int):
    _with_evil(path, kind, position=position)
    result = verify_audit_log(path, expect_head="sha256:" + "f" * 64)
    assert result.status == "broken" and result.first_broken_line == position
    assert result.broken_kind in ("unreadable", "not_canonical")
    if kind in ("huge-seq", "deep-nesting"):
        assert result.broken_kind == "unreadable"
    assert result.records == 5 and result.expect_found is False


def test_a_nesting_close_to_the_limit_is_found_without_crashing(path: Path):
    log = make(path)
    for i in range(3):
        log.record("host_key_accepted", **{**VALID["host_key_accepted"], "device": f"d{i}"})
    items = path.read_bytes().split(b"\n")[:-1]
    obj = json.loads(items[1])
    obj["payload"] = {"x": "@@"}
    items[1] = _dump(obj).replace('"@@"', "[" * 990 + "]" * 990).encode("ascii")
    path.write_bytes(b"\n".join(items) + b"\n")
    result = verify_audit_log(path)
    assert result.status == "broken" and result.first_broken_line == 2
    assert read_audit_log(path).unreadable_lines == (2,)  # 深すぎる入れ子は、一覧では読めない行


@pytest.mark.parametrize("kind", EVIL)
def test_read_audit_log_lists_an_evil_line_as_unreadable_instead_of_crashing(path: Path, kind: str):
    _with_evil(path, kind, position=3)
    reading = read_audit_log(path)
    assert reading.unreadable_lines == (3,)
    assert [entry.line for entry in reading.entries] == [1, 2, 4, 5]


@pytest.mark.parametrize("kind", EVIL)
def test_a_last_evil_line_stops_appending_with_chain_broken(path: Path, kind: str):
    _with_evil(path, kind, position=5)
    before = path.read_bytes()
    with pytest.raises(AuditError) as caught:
        make(path).record("host_key_accepted", **VALID["host_key_accepted"])
    assert caught.value.code == "chain_broken"
    assert path.read_bytes() == before  # 追記しない
    with pytest.raises(AuditError) as head:
        audit_head(path)
    assert head.value.code == "chain_broken"


# ---- REQ-25：device_placed と、ホスト鍵の記録の省ける欄 ----


def test_stage_and_in_device_list_are_optional_and_default_to_null(path: Path):
    log = make(path)
    replaced = log.record("host_key_replaced", **VALID["host_key_replaced"])
    assert replaced.payload["stage"] is None and "in_device_list" not in replaced.payload
    auto = log.record("host_key_auto_accepted", **VALID["host_key_auto_accepted"])
    assert auto.payload["stage"] is None and auto.payload["in_device_list"] is None
    full = log.record("host_key_auto_accepted", **VALID["host_key_auto_accepted"], device="core1",
                      stage="1/2段目（jump1・192.0.2.10:22）", in_device_list=False)
    assert full.payload["in_device_list"] is False and full.payload["device"] == "core1"
    with_stage = log.record("host_key_replaced", **VALID["host_key_replaced"], stage="2/2段目（core1・192.0.2.20:22）")
    assert with_stage.payload["stage"].startswith("2/2段目")


@pytest.mark.parametrize("value", ["yes", 1, ["x"]])
def test_in_device_list_must_be_a_boolean_or_null(path: Path, value):
    with pytest.raises(AuditError) as caught:
        make(path).record("host_key_auto_accepted", **VALID["host_key_auto_accepted"], in_device_list=value)
    assert caught.value.code == "payload_invalid"


def test_in_device_list_is_not_a_field_of_host_key_replaced(path: Path):
    with pytest.raises(AuditError) as caught:
        make(path).record("host_key_replaced", **VALID["host_key_replaced"], in_device_list=True)
    assert caught.value.code == "payload_invalid"


@pytest.mark.parametrize("entrance, ok", [("gui", True), ("cli", True), ("pilot_call", False)])
def test_device_placed_is_written_from_the_screen_and_the_cli_only(path: Path, entrance: str, ok: bool):
    if ok:
        record = make(path, entrance).record("device_placed", **VALID["device_placed"])
        assert record.payload == VALID["device_placed"]
    else:
        with pytest.raises(AuditError) as caught:
            make(path, entrance).record("device_placed", **VALID["device_placed"])
        assert caught.value.code == "entrance_not_allowed"


def test_requested_by_is_an_optional_field_of_the_register_records_and_old_records_without_it_still_verify(path: Path):
    """REQ-97：AI から頼まれた登録・戻しの記録だけに ``requested_by``（値は ai）が付く。欄が無い記録（昔の記録・画面や CLI の記録）も、そのまま検証に通る。"""
    log = make(path)
    plain = log.record("device_placed", **VALID["device_placed"])
    assert "requested_by" not in plain.payload  # 省けば欄は作らない
    by_ai = log.record("device_placed", **VALID["device_placed"], requested_by="ai")
    assert by_ai.payload["requested_by"] == "ai"
    changed = log.record("protected_setting_changed", **VALID["protected_setting_changed"])
    assert "requested_by" not in changed.payload
    changed_by_ai = log.record("protected_setting_changed", **VALID["protected_setting_changed"], requested_by="ai")
    assert changed_by_ai.payload["requested_by"] == "ai"
    assert verify_audit_log(path).status == "ok" and verify_audit_log(path).records == 4  # 欄のある記録と無い記録が混ざっていても、鎖はつながる
    assert [row.payload.get("requested_by") for row in read_audit_log(path).entries] == [None, "ai", None, "ai"]


@pytest.mark.parametrize("value", [1, ["ai"], True])
def test_requested_by_must_be_text_or_null(path: Path, value):
    with pytest.raises(AuditError) as caught:
        make(path).record("device_placed", **VALID["device_placed"], requested_by=value)
    assert caught.value.code == "payload_invalid"


@pytest.mark.parametrize("kind", ["host_key_accepted", "config_exported", "command_approval"])  # REQ-98：folder_moved は印（requested_by）を受けるようになった（test_audit_log_req98.py）
def test_requested_by_is_not_a_field_of_the_other_kinds(path: Path, kind: str):
    with pytest.raises(AuditError) as caught:
        make(path).record(kind, **VALID[kind], requested_by="ai")
    assert caught.value.code == "payload_invalid"


@pytest.mark.parametrize("entrance, ok", [("gui", True), ("cli", True), ("pilot_call", False)])
def test_folder_moved_is_written_from_the_screen_and_the_cli_only(path: Path, entrance: str, ok: bool):
    """REQ-30・REQ-34：フォルダを別のフォルダの中へ移した記録は、画面と CLI（TTY で確かめたあと）から書ける（シリーズの他のソフトの入口からは断る）。"""
    if ok:
        record = make(path, entrance).record("folder_moved", **VALID["folder_moved"])
        assert record.payload == VALID["folder_moved"]
    else:
        with pytest.raises(AuditError) as caught:
            make(path, entrance).record("folder_moved", **VALID["folder_moved"])
        assert caught.value.code == "entrance_not_allowed"
    assert (path.exists() and len(lines(path)) == 1) is ok


def test_folder_moved_needs_both_paths_and_takes_no_other_field(path: Path):
    for missing in ("old_path", "new_path"):
        fields = {k: v for k, v in VALID["folder_moved"].items() if k != missing}
        with pytest.raises(AuditError) as caught:
            make(path).record("folder_moved", **fields)
        assert caught.value.code == "payload_invalid"
    with pytest.raises(AuditError) as caught:
        make(path).record("folder_moved", **VALID["folder_moved"], device="core1")
    assert caught.value.code == "payload_invalid"
    with pytest.raises(AuditError) as caught:
        make(path).record("folder_moved", old_path="", new_path="大阪/本社")  # 空の文字は断る
    assert caught.value.code == "payload_invalid"


@pytest.mark.parametrize("entrance, ok", [("gui", False), ("cli", True), ("pilot_call", False)])
def test_host_key_removed_is_written_from_the_cli_only(path: Path, entrance: str, ok: bool):
    """REQ-34：ホスト鍵の記録を消した記録は、CLI（hostkeys remove。人が TTY で機器の名前を打ったあと）だけが書く。画面にこの操作は無い。"""
    if ok:
        record = make(path, entrance).record("host_key_removed", **VALID["host_key_removed"])
        assert record.payload == VALID["host_key_removed"]
    else:
        with pytest.raises(AuditError) as caught:
            make(path, entrance).record("host_key_removed", **VALID["host_key_removed"])
        assert caught.value.code == "entrance_not_allowed"
    assert (path.exists() and len(lines(path)) == 1) is ok


def test_host_key_removed_takes_target_key_type_and_fingerprint_and_may_omit_the_device(path: Path):
    fields = {k: v for k, v in VALID["host_key_removed"].items() if k != "device"}
    record = make(path, "cli").record("host_key_removed", **fields)
    assert record.payload == {**fields, "device": None}
    for missing in ("target", "key_type", "fingerprint"):
        short = {k: v for k, v in VALID["host_key_removed"].items() if k != missing}
        with pytest.raises(AuditError) as caught:
            make(path, "cli").record("host_key_removed", **short)
        assert caught.value.code == "payload_invalid"
    with pytest.raises(AuditError) as caught:
        make(path, "cli").record("host_key_removed", **VALID["host_key_removed"], stage="1/1段目")
    assert caught.value.code == "payload_invalid"
    with pytest.raises(AuditError) as caught:
        make(path, "cli").record("host_key_removed", **VALID["host_key_removed"], key_base64="AAAA")  # 鍵そのものは入れない
    assert caught.value.code == "secret_field" or caught.value.code == "payload_invalid"


def test_host_key_replaced_may_be_written_from_the_cli_with_a_stage(path: Path):
    record = make(path, "cli").record("host_key_replaced", **VALID["host_key_replaced"], device="core1",
                                      stage="2/2段目（core1・192.0.2.10:22）")
    assert record.entrance == "cli" and record.payload["stage"].startswith("2/2段目")


def test_device_placed_needs_all_three_fields(path: Path):
    for missing in ("device", "folder", "source"):
        fields = {k: v for k, v in VALID["device_placed"].items() if k != missing}
        with pytest.raises(AuditError) as caught:
            make(path).record("device_placed", **fields)
        assert caught.value.code == "payload_invalid"
