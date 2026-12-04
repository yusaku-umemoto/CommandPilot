"""作業の記録の退避：records-delete（REQ-61）。値はすべて架空。ごみ箱・プロセスの確かめは偽物に差し替える。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from commandpilot.safety.audit import verify_audit_log
from commandpilot.tasks.trash import TrashSystem
from tests.pilot_call.records_helpers import (
    TASK_BROKEN,
    TASK_FINISHED,
    TASK_PILOT,
    TASK_UNFINISHED,
    TASK_UNKNOWN,
    TASK_UNKNOWN_CLOSED,
    ZIP_NAME,
    Env,
    FakeMac,
    FakeProcesses,
    FakeWindows,
    env,  # noqa: F401 - fixture
    read_zip,
    result_of,
    use_processes,
    use_trash,
    work_records,
)

DELETABLE = ("finished", "unknown_closed", "pilot", "raw", "events")
KEPT = {"audit": "audit_log", "unknown": "delivery_unknown", "sending_only": "delivery_unknown",
        "unfinished": "unfinished_task", "broken": "unreadable_record"}


def export_then(env: Env) -> Path:
    code, lines, err, out = env.export()
    assert code == 0, (lines, err)
    manifest = env.tmp / "manifest.json"
    manifest.write_bytes(read_zip(env.out / ZIP_NAME)[1]["manifest.json"])
    return manifest


# --- manifest の中で同じ物だけを消す ---


def test_delete_with_manifest_removes_only_the_deletable_files(env: Env):
    paths = env.standard()
    manifest = export_then(env)
    code, lines, err, out = env.delete(manifest=manifest)
    assert code == 1, (lines, err)  # 残した物があるので review
    assert result_of(lines)["outcome"] == "review"
    for name in DELETABLE:
        assert not paths[name].exists(), name
    for name in KEPT:
        assert paths[name].exists(), name
    table = work_records(lines)
    assert table["deleted"] == 5
    assert table["kept"] == {"count": 5, "codes": {"audit_log": 1, "delivery_unknown": 2, "unfinished_task": 1, "unreadable_record": 1}}
    assert (table["in_use"], table["trash_unavailable"], table["changed"]) == (0, 0, 0)


def test_delete_everything_deletable_is_ok_with_exit_0(env: Env):
    env.task(TASK_FINISHED, "task_finished")
    env.pair("20261121-093000_core1_ssh")
    env.audit_lines()
    # 監査ログは消さずに残すので、監査ログがあれば review。無ければ ok
    env.audit.unlink()
    manifest = export_then(env)
    code, lines, err, out = env.delete(manifest=manifest)
    assert code == 0 and result_of(lines)["outcome"] == "ok"
    assert work_records(lines)["deleted"] == 3
    assert not any(env.tasks.glob("*.jsonl")) and not any(env.logs.glob("*"))


def test_files_created_after_the_export_are_not_deleted(env: Env):
    paths = env.standard()
    manifest = export_then(env)
    newer = env.task("T20261121-120000-zz99", "task_finished")
    newer_pair = env.pair("20261121-120000_new_ssh")
    code, lines, err, out = env.delete(manifest=manifest)
    assert newer.exists() and all(path.exists() for path in newer_pair)
    assert work_records(lines)["deleted"] == 5
    assert not paths["finished"].exists()


def test_files_changed_after_the_export_are_not_deleted_and_counted_as_changed(env: Env):
    paths = env.standard()
    manifest = export_then(env)
    with paths["finished"].open("ab") as handle:  # 書き出した後に追記された
        handle.write(b'{"type":"memo_added"}\n')
    other = paths["pilot"]
    other.write_bytes(other.read_bytes().replace(b"core1", b"core2"))  # 同じ大きさで中身が違う
    code, lines, err, out = env.delete(manifest=manifest)
    assert paths["finished"].exists() and paths["pilot"].exists()
    table = work_records(lines)
    assert table["changed"] == 2 and table["deleted"] == 3


def test_a_changed_log_file_keeps_its_partner_too(env: Env):
    paths = env.standard()
    manifest = export_then(env)
    with paths["raw"].open("ab") as handle:  # 生ログに追記された
        handle.write("続きの出力\n".encode())
    code, lines, err, out = env.delete(manifest=manifest)
    assert paths["raw"].exists() and paths["events"].exists()  # 組は両方残す
    assert work_records(lines)["changed"] == 2


def test_a_file_in_the_manifest_that_is_gone_is_not_counted(env: Env):
    paths = env.standard()
    manifest = export_then(env)
    paths["finished"].unlink()
    code, lines, err, out = env.delete(manifest=manifest)
    assert work_records(lines)["deleted"] == 4


def test_a_tampered_manifest_hash_means_changed(env: Env):
    paths = env.standard()
    manifest = export_then(env)
    document = json.loads(manifest.read_text(encoding="utf-8"))
    for entry in document["files"]:
        if entry["path"].endswith(paths["finished"].name):
            entry["sha256"] = "0" * 64
    manifest.write_text(json.dumps(document), encoding="utf-8")
    code, lines, err, out = env.delete(manifest=manifest)
    assert paths["finished"].exists() and work_records(lines)["changed"] == 1


# --- 残す・使用中 ---


def test_audit_log_is_never_deleted_and_the_chain_stays_valid(env: Env):
    env.standard()
    before = env.audit.read_bytes()
    code, lines, err, out = env.delete(categories=["work_records"])
    assert env.audit.exists() and env.audit.read_bytes().startswith(before)
    assert verify_audit_log(env.audit).status == "ok"


def test_delivery_unknown_and_unfinished_are_kept_with_codes(env: Env):
    paths = env.standard()
    code, lines, err, out = env.delete(categories=["work_records"])
    for name in KEPT:
        assert paths[name].exists()
    assert work_records(lines)["kept"]["codes"] == {"audit_log": 1, "delivery_unknown": 2, "unfinished_task": 1, "unreadable_record": 1}


def test_a_closed_record_with_delivery_unknown_and_a_pilot_call_record_are_deleted(env: Env):
    paths = env.standard()
    env.delete(categories=["work_records"])
    assert not paths["unknown_closed"].exists() and not paths["pilot"].exists()


def test_delete_with_categories_only_removes_the_present_targets(env: Env):
    paths = env.standard()
    code, lines, err, out = env.delete(categories=["work_records"])
    assert code == 1
    assert work_records(lines)["deleted"] == 5
    assert paths["stray"].exists() and paths["stray_text"].exists()  # 利用者のファイルにはさわらない


def write_marker(env: Env, pid: int, files: list[str]) -> Path:
    marker = env.data / "in-use" / f"{pid}.json"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"schema": "commandpilot.in-use", "schema_version": "1", "pid": pid,
                                  "started_at": "2026-11-21T09:00:00+09:00", "files": files}), encoding="utf-8")
    return marker


def test_files_in_a_running_marker_are_kept_as_in_use(env: Env, monkeypatch: pytest.MonkeyPatch):
    paths = env.standard()
    marker = write_marker(env, 4242, ["data/tasks/" + paths["finished"].name, "data/logs/" + paths["raw"].name])
    use_processes(monkeypatch, FakeProcesses(4242))
    code, lines, err, out = env.delete(categories=["work_records"])
    assert paths["finished"].exists() and paths["raw"].exists() and paths["events"].exists()  # 組は両方残す
    table = work_records(lines)
    assert table["in_use"] == 3 and table["deleted"] == 2  # 作業記録1・組2が使用中。残りの消せる物（閉じた・呼び出しを終えた）は消える
    assert marker.exists()  # 印のファイルは消さない
    assert code == 1


def test_an_unfinished_record_in_a_running_marker_is_in_use_not_kept(env: Env, monkeypatch: pytest.MonkeyPatch):
    """使用中の印に載っている物は、残す判定より先に in_use にする（いま動いている作業の記録は、終わりの記録がまだ無い）。"""
    paths = env.standard()
    write_marker(env, 4242, ["data/tasks/" + paths["unfinished"].name])
    use_processes(monkeypatch, FakeProcesses(4242))
    code, lines, err, out = env.delete(categories=["work_records"])
    table = work_records(lines)
    assert table["in_use"] == 1 and table["kept"]["codes"].get("unfinished_task") is None
    code, lines, err, out = env.call("records-list")
    assert work_records(lines)["in_use_count"] == 1 and paths["unfinished"].exists()


def test_a_stale_marker_is_ignored_and_not_deleted(env: Env, monkeypatch: pytest.MonkeyPatch):
    paths = env.standard()
    marker = write_marker(env, 4242, ["data/tasks/" + paths["finished"].name])
    use_processes(monkeypatch, FakeProcesses())  # 動いているプロセスは無い
    code, lines, err, out = env.delete(categories=["work_records"])
    assert not paths["finished"].exists()
    assert work_records(lines)["in_use"] == 0
    assert marker.exists()


def test_a_broken_marker_is_ignored(env: Env, monkeypatch: pytest.MonkeyPatch):
    paths = env.standard()
    marker = env.data / "in-use" / "4242.json"
    marker.parent.mkdir(parents=True)
    marker.write_text("not json", encoding="utf-8")
    use_processes(monkeypatch, FakeProcesses(4242))
    code, lines, err, out = env.delete(categories=["work_records"])
    assert not paths["finished"].exists() and marker.exists()


def test_a_running_marker_also_protects_a_log_outside_the_data_folder(env: Env, monkeypatch: pytest.MonkeyPatch):
    custom = env.set_log_dir(env.tmp / "elsewhere" / "logs")
    raw, events = env.pair("20261121-100000_sw_ssh", custom)
    write_marker(env, 7, ["logs/" + raw.name])
    use_processes(monkeypatch, FakeProcesses(7))
    code, lines, err, out = env.delete(categories=["work_records"])
    assert raw.exists() and events.exists() and work_records(lines)["in_use"] == 2


# --- ごみ箱 ---


def test_trash_moves_files_when_the_system_supports_it(env: Env, monkeypatch: pytest.MonkeyPatch):
    paths = env.standard()
    mac = FakeMac()
    use_trash(monkeypatch, TrashSystem("darwin", mac=mac))
    code, lines, err, out = env.delete("trash", categories=["work_records"])
    assert len(mac.calls) == 5 and work_records(lines)["deleted"] == 5
    assert not paths["finished"].exists()


def windows_system(shell: FakeWindows) -> TrashSystem:
    return TrashSystem("win32", windows=shell, windows_root=lambda path: "C:\\")


def test_trash_on_windows_passes_the_three_checks_and_the_nuke_warning_flag(env: Env, monkeypatch: pytest.MonkeyPatch):
    paths = env.standard()
    shell = FakeWindows()
    use_trash(monkeypatch, windows_system(shell))
    code, lines, err, out = env.delete("trash", categories=["work_records"])
    assert work_records(lines)["deleted"] == 5 and not paths["finished"].exists()
    operations = [flags for name, flags in shell.calls if name == "operation"]
    assert len(operations) == 5 and all(flags & 0x4000 and flags & 0x0040 for flags in operations)  # FOF_WANTNUKEWARNING・FOF_ALLOWUNDO


@pytest.mark.parametrize("shell", [FakeWindows(drive=4), FakeWindows(query=False), FakeWindows(aborted=True)])
def test_trash_on_windows_with_a_failed_check_moves_nothing(env: Env, monkeypatch: pytest.MonkeyPatch, shell: FakeWindows):
    paths = env.standard()
    use_trash(monkeypatch, windows_system(shell))
    code, lines, err, out = env.delete("trash", categories=["work_records"])
    assert code == 1 and work_records(lines)["deleted"] == 0 and work_records(lines)["trash_unavailable"] == 5
    assert all(path.exists() for path in paths.values())
    if shell.drive != 3 or not shell.query:
        assert not [name for name, _ in shell.calls if name == "operation"]  # 移す口は呼ばれない


@pytest.mark.parametrize("system", [TrashSystem("darwin", mac=FakeMac(ok=False, error_code=3328)), TrashSystem("darwin", mac=FakeMac(missing=True)),
                                    TrashSystem("linux")])
def test_trash_unavailable_never_deletes_for_good(env: Env, monkeypatch: pytest.MonkeyPatch, system: TrashSystem):
    paths = env.standard()
    use_trash(monkeypatch, system)
    code, lines, err, out = env.delete("trash", categories=["work_records"])
    assert code == 1
    table = work_records(lines)
    assert table["deleted"] == 0 and table["trash_unavailable"] >= 1
    for path in paths.values():
        assert path.exists()


def test_trash_unavailable_on_a_pair_leaves_both_files(env: Env, monkeypatch: pytest.MonkeyPatch):
    paths = env.standard()
    use_trash(monkeypatch, TrashSystem("darwin", mac=FakeMac(ok=False, error_code=3328)))
    code, lines, err, out = env.delete("trash", categories=["work_records"])
    assert paths["raw"].exists() and paths["events"].exists()
    assert work_records(lines)["trash_unavailable"] == 5  # 消せる物すべて（組は2つ）


# --- OS が断った ---


def refuse_unlink(monkeypatch: pytest.MonkeyPatch, *refused: Path) -> None:
    real = os.unlink

    def unlink(path, *args, **kwargs):
        if Path(path) in refused:
            raise PermissionError(13, "Permission denied")
        return real(path, *args, **kwargs)

    monkeypatch.setattr("commandpilot.flows.pilot_records.os.unlink", unlink)


def test_an_os_refusal_is_counted_as_in_use_and_the_rest_continues(env: Env, monkeypatch: pytest.MonkeyPatch):
    paths = env.standard()
    refuse_unlink(monkeypatch, paths["finished"])
    code, lines, err, out = env.delete(categories=["work_records"])
    assert code == 1 and result_of(lines)["outcome"] == "review"
    table = work_records(lines)
    assert table["in_use"] == 1 and table["deleted"] == 4
    assert paths["finished"].exists() and not paths["pilot"].exists()
    assert paths["finished"].name not in out + err


def test_an_os_refusal_on_the_raw_log_keeps_the_events_file(env: Env, monkeypatch: pytest.MonkeyPatch):
    paths = env.standard()
    refuse_unlink(monkeypatch, paths["raw"])
    code, lines, err, out = env.delete(categories=["work_records"])
    assert paths["raw"].exists() and paths["events"].exists()
    assert work_records(lines)["in_use"] == 2


def test_an_os_refusal_from_the_trash_is_counted_as_in_use(env: Env, monkeypatch: pytest.MonkeyPatch):
    paths = env.standard()
    use_trash(monkeypatch, TrashSystem("darwin", mac=FakeMac(ok=False, error_code=513)))
    code, lines, err, out = env.delete("trash", categories=["work_records"])
    assert work_records(lines)["in_use"] >= 1 and work_records(lines)["trash_unavailable"] == 0
    assert paths["finished"].exists()


# --- さわらない物 ---


def test_settings_known_hosts_llm_usage_and_the_vault_are_not_touched(env: Env, memory_keyring):
    env.standard()
    untouched = env.untouchables()
    before = {name: (path.read_bytes(), path.stat().st_mtime_ns) for name, path in untouched.items()}
    (env.root / "webview").mkdir()
    (env.root / "webview" / "cache.tmp").write_bytes(b"x")
    manifest = export_then(env)
    code, lines, err, out = env.delete(manifest=manifest)
    env.delete(categories=["work_records"])
    for name, path in untouched.items():
        assert (path.read_bytes(), path.stat().st_mtime_ns) == before[name], name
    assert (env.root / "webview" / "cache.tmp").read_bytes() == b"x"
    assert memory_keyring.calls == []  # 保管庫の口は呼ばれない
    assert not [name for name in os.listdir(env.root) if name not in {"settings-note.toml", "devices.json", "llm-profiles.json", "backup",
                                                                      "data", "webview"}]


def test_user_files_with_log_names_are_not_deleted(env: Env):
    paths = env.standard()
    env.delete(categories=["work_records"])
    assert paths["stray"].read_text(encoding="utf-8") == "利用者の別のログ\n"
    assert paths["stray_text"].exists()


def test_a_log_directory_outside_data_only_loses_commandpilot_logs(env: Env):
    custom = env.set_log_dir(env.tmp / "elsewhere" / "logs")
    raw, events = env.pair("20261121-100000_sw_ssh", custom)
    (custom / "mine.log").write_text("利用者のログ\n", encoding="utf-8")
    default_raw, default_events = env.pair("20261121-110000_default_ssh")
    code, lines, err, out = env.delete(categories=["work_records"])
    assert not raw.exists() and not events.exists()
    assert (custom / "mine.log").exists()
    assert default_raw.exists() and default_events.exists()  # 今の設定の場所の外


def test_delete_on_an_empty_data_folder_is_ok(env: Env):
    code, lines, err, out = env.delete(categories=["work_records"])
    assert code == 0 and work_records(lines)["deleted"] == 0


def test_unknown_category_in_delete_is_skipped_and_nothing_is_deleted(env: Env):
    paths = env.standard()
    code, lines, err, out = env.delete(categories=["app_logs"])
    categories = result_of(lines)["summary"]["categories"]
    assert categories == {"app_logs": {"status": "skipped", "code": "category_not_supported"}}
    assert all(path.exists() for path in paths.values())


# --- 依頼の誤り・manifest の誤り ---


def test_delete_requires_a_method_and_a_manifest_or_categories(env: Env):
    for params in ({}, {"method": "erase", "categories": ["work_records"]}, {"method": "delete"}, {"method": "delete", "categories": []}):
        code, lines, err, out = env.call("records-delete", env.request("records-delete", params=params))
        assert code == 2 and lines[-1]["code"] == "request_invalid", params


def test_a_missing_manifest_is_input_not_found(env: Env):
    env.standard()
    code, lines, err, out = env.delete(manifest=env.tmp / "nothing.json")
    assert code == 2 and lines[-1]["code"] == "input_not_found"
    assert [line["type"] for line in lines] == ["error"]


@pytest.mark.parametrize("body", [b"not json", b"[]", json.dumps({"schema": "x"}).encode(),
                                  json.dumps({"schema": "pilot.records-part", "schema_version": "1", "product": "OtherPilot", "files": []}).encode(),
                                  json.dumps({"schema": "pilot.records-part", "schema_version": 1, "product": "CommandPilot", "files": []}).encode(),
                                  json.dumps({"schema": "pilot.records-part", "schema_version": "1", "product": "CommandPilot",
                                              "files": [{"path": "data/tasks/x.jsonl"}]}).encode()])
def test_a_wrong_manifest_is_input_invalid_and_deletes_nothing(env: Env, body: bytes):
    paths = env.standard()
    manifest = env.tmp / "manifest.json"
    manifest.write_bytes(body)
    code, lines, err, out = env.delete(manifest=manifest)
    assert code == 2 and lines[-1]["code"] == "input_invalid"
    assert all(path.exists() for path in paths.values())


def test_a_manifest_path_is_only_a_key_never_a_location(env: Env):
    """manifest の path から場所を作らない。データのフォルダの外を指す名前を書いても、その場所のファイルは消えない。"""
    victim = env.tmp / "victim.jsonl"
    victim.write_text("守る\n", encoding="utf-8")
    paths = env.standard()
    document = {"schema": "pilot.records-part", "schema_version": "1", "product": "CommandPilot", "files": [
        {"path": "../../victim.jsonl", "category": "work_records", "size": 3, "sha256": "0" * 64},
        {"path": str(victim), "category": "work_records", "size": 3, "sha256": "0" * 64},
        {"path": "data/tasks/../../../victim.jsonl", "category": "work_records", "size": 3, "sha256": "0" * 64}]}
    manifest = env.tmp / "manifest.json"
    manifest.write_text(json.dumps(document), encoding="utf-8")
    code, lines, err, out = env.delete(manifest=manifest)
    assert victim.exists() and all(path.exists() for path in paths.values())
    assert work_records(lines)["deleted"] == 0


def test_manifest_and_categories_together_use_both(env: Env):
    paths = env.standard()
    manifest = export_then(env)
    code, lines, err, out = env.delete(manifest=manifest, categories=["work_records"])
    assert work_records(lines)["deleted"] == 5 and not paths["finished"].exists()


# --- 監査ログ・標準出力 ---


def test_delete_writes_one_audit_line_without_file_names(env: Env):
    paths = env.standard()
    before = len(env.audit_rows())
    code, lines, err, out = env.delete(categories=["work_records"])
    rows = env.audit_rows()
    assert len(rows) == before + 1
    row = rows[-1]
    assert row["kind"] == "records_operation" and row["actor"]["entrance"] == "pilot_call"
    payload = row["payload"]
    assert payload["caller"] == "PartsPilot" and payload["caller_version"] == "0.5.0" and payload["correlation_id"] == "PP-20261121-0001"
    assert payload["operation"] == "records-delete" and payload["outcome"] == "review" and payload["error"] is None
    counts = payload["counts"]["work_records"]
    assert counts["deleted"] == 5 and counts["kept_audit_log"] == 1 and counts["kept_delivery_unknown"] == 2
    assert counts["kept_unfinished_task"] == 1 and counts["kept_unreadable_record"] == 1
    text = env.audit.read_text(encoding="utf-8")
    for path in paths.values():
        assert path.stem not in text.replace("audit", "") or path.name == "audit.jsonl"
    assert "T20261121" not in json.dumps(payload) and ".log" not in json.dumps(payload)
    assert verify_audit_log(env.audit).status == "ok"


def test_delete_standard_output_and_error_have_no_file_names(env: Env, monkeypatch: pytest.MonkeyPatch):
    paths = env.standard()
    refuse_unlink(monkeypatch, paths["finished"])
    code, lines, err, out = env.delete(categories=["work_records"])
    for path in paths.values():
        assert path.name not in out and path.name not in err
    assert "T2026" not in out + err and "data/" not in out and str(env.data) not in out + err


def test_stopped_by_caller_stops_between_files(env: Env, monkeypatch: pytest.MonkeyPatch):
    env.standard()
    class Closed:
        def __init__(self, stream) -> None:
            pass

        def start(self) -> None:
            pass

        def is_closed(self) -> bool:
            return True

    import io

    from commandpilot.cli.main import main
    from commandpilot.settings.paths import ENV_DATA
    from tests.pilot_call.helpers import lines_of

    request_file = env.tmp / "request.json"
    request_file.write_text(json.dumps(env.request("records-delete", params={"method": "delete", "categories": ["work_records"]})), encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    code = main(["pilot-call", "records-delete", "--request", str(request_file)], environ={ENV_DATA: str(env.root)}, stdout=out, stderr=err,
                stdin=io.StringIO(""), stdin_watch_factory=Closed)
    rows = lines_of(out.getvalue())
    assert code == 130 and rows[-1]["code"] == "stopped_by_caller"
    assert env.records_rows()[-1]["payload"]["outcome"] == "stopped"
