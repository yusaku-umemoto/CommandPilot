"""作業の記録の退避：capabilities・records-list・records-export（REQ-61）。値はすべて架空。"""

from __future__ import annotations

import json
import re
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

from commandpilot.pilot_call.capabilities import capabilities
from tests.pilot_call.records_helpers import (
    TASK_BROKEN,
    TASK_FINISHED,
    TASK_PILOT,
    TASK_SENDING_ONLY,
    TASK_UNFINISHED,
    TASK_UNKNOWN,
    TASK_UNKNOWN_CLOSED,
    ZIP_NAME,
    Env,
    env,  # noqa: F401 - fixture
    read_zip,
    result_of,
    sha256,
    work_records,
)

OPERATIONS = ("records-list", "records-export", "records-delete", "records-import")


# --- capabilities ---


def test_capabilities_has_the_four_operations_with_work_records_only():
    operations = capabilities()["operations"]
    for name in OPERATIONS:
        assert operations[name] == {"protocol_versions": [1], "kind": "task", "llm": ["off"], "categories": ["work_records"]}
    assert set(operations) == set(OPERATIONS)  # 機器の調査（investigate）は公開版に無い（ADR-0045）


@pytest.mark.parametrize("operation", OPERATIONS)
def test_llm_allowed_is_refused_with_llm_not_supported(env: Env, operation: str):
    document = env.request(operation, llm="allowed", inputs=[{"role": "part", "path": str(env.tmp / "x.zip")}] if operation == "records-import" else None,
                           output_dir=str(env.out), params={"method": "delete", "categories": ["work_records"]})
    if document.get("inputs") is None:
        document.pop("inputs", None)
    code, lines, err, out = env.call(operation, document)
    assert code == 2
    assert lines == [{"type": "error", "code": "llm_not_supported", "message": lines[0]["message"]}]
    assert env.records_rows() == []  # 受け付ける前に断った依頼は、監査ログに書かない


# --- records-list ---


def test_list_counts_bytes_deletable_and_kept_per_category(env: Env):
    paths = env.standard()
    sizes = {name: path.stat().st_size for name, path in paths.items()}  # 呼ぶ前の大きさ（呼ぶと監査ログが1行増える）
    code, lines, err, out = env.call("records-list")
    assert code == 0 and err == ""
    assert [line["type"] for line in lines] == ["accepted", "result"]
    assert lines[0] == {"type": "accepted", "correlation_id": "PP-20261121-0001"}
    result = result_of(lines)
    assert result["outcome"] == "ok" and result["files"] == []
    table = work_records(lines)
    tasks = [paths[name] for name in ("finished", "unknown", "unknown_closed", "unfinished", "pilot", "sending_only", "broken")]
    pair = [paths["raw"], paths["events"]]
    everything = [*tasks, *pair, paths["audit"]]
    names = [name for name, path in paths.items() if path in everything]
    assert table["count"] == len(everything)
    assert table["bytes"] == sum(sizes[name] for name in names)
    # 消せる：終わった作業・記録を閉じた作業・呼び出しを終えた記録・端末ログの組（2つ）
    assert table["deletable_count"] == 5
    # 残す：監査ログ・送れたか不明が2つ（終わっていても閉じていない／「送ります」だけ）・終わっていない・読めない
    assert table["kept_count"] == 5
    assert table["in_use_count"] == 0
    assert table["count"] == table["deletable_count"] + table["kept_count"] + table["in_use_count"]
    assert isinstance(table["where"], str) and table["where"]
    assert str(env.data) not in table["where"] and str(env.root) not in table["where"]


def test_list_does_not_count_other_files(env: Env):
    paths = env.standard()
    env.untouchables()
    (env.tasks / "T20261121-093000-a1b2.lock").write_bytes(b"")
    (env.tasks / "notes.jsonl").write_text("{}\n", encoding="utf-8")
    code, lines, err, out = env.call("records-list")
    assert work_records(lines)["count"] == 7 + 2 + 1  # 作業記録7・組2・監査ログ1。利用者の .log・.txt・.lock・設定は数えない
    assert paths["stray"].exists()


def test_list_changes_nothing_except_the_audit_log(env: Env):
    env.standard()
    env.untouchables()
    before = env.snapshot(skip=("root/data/audit/",))
    audit_before = env.audit.read_bytes()
    code, lines, err, out = env.call("records-list")
    assert code == 0
    assert env.snapshot(skip=("root/data/audit/", "request-")) == {k: v for k, v in before.items() if not k.startswith("request-")}
    assert env.audit.read_bytes().startswith(audit_before)  # 監査ログは1行増えるだけ（前の行は変わらない）


def test_list_unknown_category_is_skipped_not_refused(env: Env):
    env.standard()
    code, lines, err, out = env.call("records-list", params={"categories": ["work_records", "app_logs"]})
    assert code == 0
    categories = result_of(lines)["summary"]["categories"]
    assert categories["app_logs"] == {"status": "skipped", "code": "category_not_supported"}
    assert categories["work_records"]["count"] > 0


def test_list_with_only_an_unknown_category_returns_only_the_skip(env: Env):
    env.standard()
    code, lines, err, out = env.call("records-list", params={"categories": ["temp_outputs"]})
    assert result_of(lines)["summary"]["categories"] == {"temp_outputs": {"status": "skipped", "code": "category_not_supported"}}


def test_list_with_no_data_returns_zero(env: Env):
    code, lines, err, out = env.call("records-list")
    assert code == 0
    table = work_records(lines)
    assert (table["count"], table["bytes"], table["deletable_count"], table["kept_count"]) == (0, 0, 0, 0)


def test_list_uses_the_configured_terminal_log_directory(env: Env):
    custom = env.set_log_dir(env.tmp / "elsewhere" / "logs")
    env.pair("20261121-100000_sw_ssh", custom)
    env.pair("20261121-110000_default_ssh")  # 既定の場所（今の設定の場所ではないので、数えない）
    code, lines, err, out = env.call("records-list")
    table = work_records(lines)
    assert table["count"] == 2
    assert "設定した" in table["where"]


def test_a_broken_config_file_is_settings_invalid_and_changes_nothing(env: Env):
    env.standard()
    (env.root / "config.toml").write_text("[comfort\nbroken", encoding="utf-8")
    before = env.snapshot()
    code, lines, err, out = env.call("records-list")
    assert code == 2
    assert lines[-1]["type"] == "error" and lines[-1]["code"] == "settings_invalid"
    after = env.snapshot()
    after_rows = len(env.records_rows())
    assert after_rows == 1  # 受け付けた後の断りは、rejected で1行書く
    assert env.records_rows()[0]["payload"]["outcome"] == "rejected"
    assert {k: v for k, v in after.items() if not k.startswith(("root/data/audit/", "request-"))} == {
        k: v for k, v in before.items() if not k.startswith(("root/data/audit/", "request-"))}


# --- records-export ---


def test_export_writes_one_zip_with_manifest_and_files(env: Env):
    paths = env.standard()
    code, lines, err, out = env.export()
    assert code == 0, (lines, err)
    result = result_of(lines)
    assert result["files"] == [str(env.out / ZIP_NAME)]
    assert sorted(path.name for path in env.out.iterdir()) == [ZIP_NAME]
    manifest, contents = read_zip(env.out / ZIP_NAME)
    assert manifest["schema"] == "pilot.records-part"
    assert manifest["schema_version"] == "1"  # 文字
    assert manifest["product"] == "CommandPilot"
    assert isinstance(manifest["version"], str) and manifest["version"]
    created = datetime.fromisoformat(manifest["created_at"])
    assert created.utcoffset() is not None and manifest["created_at"].count(":") >= 3 and "." not in manifest["created_at"]
    names = {entry["path"] for entry in manifest["files"]}
    assert set(contents) == names | {"manifest.json"}
    assert "data/tasks/" + paths["finished"].name in names
    assert "data/logs/" + paths["raw"].name in names and "data/logs/" + paths["events"].name in names
    assert "data/audit/audit.jsonl" in names  # 監査ログの写し
    for entry in manifest["files"]:
        assert set(entry) >= {"path", "category", "size", "sha256"}
        assert entry["category"] == "work_records"
        assert isinstance(entry["size"], int) and not isinstance(entry["size"], bool)
        assert re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
        assert entry["size"] == len(contents[entry["path"]])
        assert entry["sha256"] == __import__("hashlib").sha256(contents[entry["path"]]).hexdigest()
    table = work_records(lines)
    assert table["count"] == len(names) and table["bytes"] == sum(entry["size"] for entry in manifest["files"])


def test_export_includes_kept_and_unfinished_records_as_copies(env: Env):
    paths = env.standard()
    code, lines, err, out = env.export()
    manifest, contents = read_zip(env.out / ZIP_NAME)
    for name in ("unknown", "unfinished", "broken"):
        assert contents["data/tasks/" + paths[name].name] == paths[name].read_bytes()


def test_export_keeps_the_originals(env: Env):
    env.standard()
    before = env.snapshot(env.data)
    code, lines, err, out = env.export()
    assert code == 0
    after = env.snapshot(env.data, skip=("audit/", "records.lock"))  # 排他のロックのファイルは、書き出しが作る
    assert after == {k: v for k, v in before.items() if not k.startswith("audit/")}
    assert (env.audit.read_bytes()).startswith(before["audit/audit.jsonl"][0])


def test_export_does_not_include_stray_files_or_other_names(env: Env):
    paths = env.standard()
    env.untouchables()
    (env.tasks / "notes.jsonl").write_text("{}\n", encoding="utf-8")
    code, lines, err, out = env.export()
    manifest, contents = read_zip(env.out / ZIP_NAME)
    joined = " ".join(contents)
    for forbidden in ("user-notes", "memo.txt", "notes.jsonl", "known_hosts", "llm-usage", "devices", "profiles", "backup", ".lock", "settings-note"):
        assert forbidden not in joined
    assert paths["stray"].exists()


def test_export_names_a_log_outside_the_data_folder_with_logs_prefix(env: Env):
    custom = env.set_log_dir(env.tmp / "elsewhere" / "logs")
    raw, events = env.pair("20261121-100000_sw_ssh", custom)
    env.pair("20261121-110000_default_ssh")  # 既定の場所の物は、今の設定の場所ではない
    (custom / "stranger.log").write_text("別のログ\n", encoding="utf-8")
    code, lines, err, out = env.export()
    manifest, contents = read_zip(env.out / ZIP_NAME)
    assert sorted(contents) == ["logs/" + events.name, "logs/" + raw.name, "manifest.json"] or sorted(contents) == sorted(
        ["logs/" + raw.name, "logs/" + events.name, "manifest.json"])


def test_export_names_a_custom_log_directory_inside_data_with_data_prefix(env: Env):
    custom = env.set_log_dir(env.data / "my-logs")
    raw, events = env.pair("20261121-100000_sw_ssh", custom)
    code, lines, err, out = env.export()
    manifest, contents = read_zip(env.out / ZIP_NAME)
    assert {entry["path"] for entry in manifest["files"]} == {"data/my-logs/" + raw.name, "data/my-logs/" + events.name}


def test_export_standard_output_has_no_file_names(env: Env):
    paths = env.standard()
    code, lines, err, out = env.export()
    for path in paths.values():
        assert path.name not in out and path.name not in err
        assert path.stem not in out
    stripped = out.replace(str(env.out / ZIP_NAME), "")
    assert "T2026" not in stripped and "audit.jsonl" not in stripped and ".events" not in stripped


def test_export_refuses_when_the_zip_already_exists(env: Env):
    env.standard()
    (env.out / ZIP_NAME).write_bytes(b"keep")
    code, lines, err, out = env.export()
    assert code == 2
    assert lines == [{"type": "error", "code": "output_dir_invalid", "message": lines[0]["message"]}]  # accepted の前に断る
    assert (env.out / ZIP_NAME).read_bytes() == b"keep"


def test_export_refuses_a_missing_output_dir(env: Env):
    code, lines, err, out = env.export(env.tmp / "missing")
    assert code == 2 and lines[-1]["code"] == "output_dir_invalid"


def test_export_allows_a_non_empty_output_dir(env: Env):
    env.standard()
    (env.out / "from-another-pilot.zip").write_bytes(b"x")
    code, lines, err, out = env.export()
    assert code == 0
    assert sorted(path.name for path in env.out.iterdir()) == [ZIP_NAME, "from-another-pilot.zip"]


def test_export_with_only_an_unknown_category_writes_no_zip_and_is_review(env: Env):
    env.standard()
    code, lines, err, out = env.export(categories=["app_logs"])
    assert code == 1
    assert result_of(lines)["files"] == []
    assert not (env.out / ZIP_NAME).exists()


def test_export_unreadable_file_is_skipped_and_counted(env: Env, monkeypatch: pytest.MonkeyPatch):
    paths = env.standard()
    import os as os_module

    real_open = os_module.open

    def refuse(path, flags, *args, **kwargs):
        if Path(path) == paths["finished"]:
            raise PermissionError(13, "Permission denied")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr("commandpilot.flows.pilot_records.os.open", refuse)
    code, lines, err, out = env.export()
    assert code == 1
    assert result_of(lines)["outcome"] == "review"
    assert work_records(lines)["skipped"] == 1
    manifest, contents = read_zip(env.out / ZIP_NAME)
    assert "data/tasks/" + paths["finished"].name not in contents
    assert paths["finished"].name not in out


def test_export_zip_is_a_valid_zip64_archive_with_private_permissions(env: Env):
    env.standard()
    env.export()
    path = env.out / ZIP_NAME
    assert zipfile.is_zipfile(path)
    assert (path.stat().st_mode & 0o777) == 0o600
    with zipfile.ZipFile(path) as bundle:
        assert bundle.testzip() is None
        assert bundle.namelist()[-1] == "manifest.json"  # 最後に入れる


def test_export_manifest_matches_the_files_read_once(env: Env):
    paths = env.standard()
    env.export()
    manifest, contents = read_zip(env.out / ZIP_NAME)
    entry = next(item for item in manifest["files"] if item["path"] == "data/tasks/" + paths["finished"].name)
    assert entry["sha256"] == sha256(paths["finished"]) and entry["size"] == paths["finished"].stat().st_size


def test_export_kept_files_do_not_change_the_audit_chain(env: Env):
    env.standard()
    env.export()
    from commandpilot.safety.audit import verify_audit_log

    assert verify_audit_log(env.audit).status == "ok"
    assert json.loads(read_zip(env.out / ZIP_NAME)[1]["data/audit/audit.jsonl"].splitlines()[0])["kind"] == "folder_moved"
