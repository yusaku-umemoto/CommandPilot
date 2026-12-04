"""作業の記録の退避：往復と監査ログ（REQ-61）。export → delete（manifest つき）→ import で、消せた物の中身が元と同じに戻る。値はすべて架空。"""

from __future__ import annotations

import json
from pathlib import Path

from commandpilot.safety.audit import verify_audit_log
from tests.pilot_call.records_helpers import (
    ZIP_NAME,
    Env,
    env,  # noqa: F401 - fixture
    read_zip,
    work_records,
)


def test_export_delete_import_gives_back_the_same_content(env: Env):
    paths = env.standard()
    original = {name: (path.read_bytes()) for name, path in paths.items() if name != "audit"}
    code, lines, err, out = env.export()
    assert code == 0
    manifest = env.tmp / "manifest.json"
    manifest.write_bytes(read_zip(env.out / ZIP_NAME)[1]["manifest.json"])

    code, lines, err, out = env.delete(manifest=manifest)
    assert work_records(lines)["deleted"] == 5
    gone = [name for name in ("finished", "unknown_closed", "pilot", "raw", "events")]
    assert not any(paths[name].exists() for name in gone)

    code, lines, err, out = env.import_zip(env.out / ZIP_NAME)
    assert code == 0, lines
    table = work_records(lines)
    assert table["restored"] == 5 + 1  # 消せた5つ ＋ 監査ログの写し（restored の下）
    assert table["same"] == 4 and table["renamed"] == 0 and table["skipped"] == 0  # 残っていた作業記録4つは同じ中身のまま
    for name in gone:
        assert paths[name].read_bytes() == original[name]
    for name, content in original.items():
        assert paths[name].read_bytes() == content
    assert verify_audit_log(env.audit).status == "ok"


def test_the_restored_files_can_be_exported_and_deleted_again(env: Env):
    paths = env.standard()
    env.export()
    manifest = env.tmp / "manifest.json"
    manifest.write_bytes(read_zip(env.out / ZIP_NAME)[1]["manifest.json"])
    env.delete(manifest=manifest)
    env.import_zip(env.out / ZIP_NAME)
    again = env.tmp / "again"
    again.mkdir()
    code, lines, err, out = env.export(again)
    assert code == 0
    manifest2 = env.tmp / "manifest2.json"
    manifest2.write_bytes(read_zip(again / ZIP_NAME)[1]["manifest.json"])
    code, lines, err, out = env.delete(manifest=manifest2)
    assert work_records(lines)["deleted"] == 5 and not paths["finished"].exists()


def test_a_changed_copy_is_numbered_on_import_and_the_new_file_is_never_overwritten(env: Env):
    paths = env.standard()
    env.export()
    manifest = env.tmp / "manifest.json"
    manifest.write_bytes(read_zip(env.out / ZIP_NAME)[1]["manifest.json"])
    env.delete(manifest=manifest)
    paths["finished"].write_text("後から同じ名前でできた別の記録\n", encoding="utf-8")
    code, lines, err, out = env.import_zip(env.out / ZIP_NAME)
    assert paths["finished"].read_text(encoding="utf-8") == "後から同じ名前でできた別の記録\n"
    assert work_records(lines)["renamed"] == 1 and code == 1
    assert (paths["finished"].parent / f"{paths['finished'].stem} (2).jsonl").exists()


# --- 監査ログ（4つの操作のたびに1行） ---


def test_each_of_the_four_operations_adds_exactly_one_audit_line(env: Env):
    env.standard()
    rows_before = len(env.audit_rows())
    env.call("records-list")
    assert len(env.audit_rows()) == rows_before + 1
    env.export()
    assert len(env.audit_rows()) == rows_before + 2
    manifest = env.tmp / "manifest.json"
    manifest.write_bytes(read_zip(env.out / ZIP_NAME)[1]["manifest.json"])
    env.delete(manifest=manifest)
    assert len(env.audit_rows()) == rows_before + 3
    env.import_zip(env.out / ZIP_NAME)
    assert len(env.audit_rows()) == rows_before + 4
    rows = env.records_rows()
    assert [row["payload"]["operation"] for row in rows] == ["records-list", "records-export", "records-delete", "records-import"]
    assert verify_audit_log(env.audit).status == "ok"
    for row in rows:
        assert row["actor"]["entrance"] == "pilot_call"
        assert row["payload"]["caller"] == "PartsPilot" and row["payload"]["correlation_id"] == "PP-20261121-0001"
        assert row["task_id"] is None


def test_audit_lines_never_contain_file_names_or_paths(env: Env):
    paths = env.standard()
    env.untouchables()
    env.call("records-list")
    env.export()
    manifest = env.tmp / "manifest.json"
    manifest.write_bytes(read_zip(env.out / ZIP_NAME)[1]["manifest.json"])
    env.delete(manifest=manifest)
    env.import_zip(env.out / ZIP_NAME)
    text = "\n".join(json.dumps(row) for row in env.records_rows())
    for path in paths.values():
        if path.name != "audit.jsonl":
            assert path.name not in text and path.stem not in text
    assert str(env.tmp) not in text and "CommandPilot.zip" not in text and "T2026" not in text


def test_a_rejection_after_accepting_is_one_audit_line_with_the_code(env: Env):
    env.standard()
    (env.out / ZIP_NAME).write_bytes(b"keep")
    before = len(env.audit_rows())
    code, lines, err, out = env.export()
    assert code == 2
    rows = env.records_rows()
    assert len(env.audit_rows()) == before + 1
    assert rows[-1]["payload"]["outcome"] == "rejected" and rows[-1]["payload"]["error"] == "output_dir_invalid"


def test_a_request_refused_before_the_caller_is_known_writes_nothing(env: Env):
    env.standard()
    before = env.audit.read_bytes()
    document = env.request("records-list")
    document["schema_version"] = "2"
    code, lines, err, out = env.call("records-list", document)
    assert code == 2 and lines[-1]["code"] == "unsupported_schema_version"
    assert env.audit.read_bytes() == before


def test_a_broken_audit_chain_stops_every_operation_without_changing_anything(env: Env):
    paths = env.standard()
    with env.audit.open("ab") as handle:
        handle.write(b"torn line without newline")
    before = env.snapshot()
    for operation, document in (
        ("records-list", None),
        ("records-export", env.request("records-export", output_dir=str(env.out))),
        ("records-delete", env.request("records-delete", params={"method": "delete", "categories": ["work_records"]})),
    ):
        code, lines, err, out = env.call(operation, document)
        assert code == 2 and lines[-1]["code"] == "audit_log_unavailable", operation
        assert "accepted" not in [line["type"] for line in lines]
    assert all(path.exists() for path in paths.values())
    assert not (env.out / ZIP_NAME).exists()
    after = env.snapshot()
    assert {k: v for k, v in after.items() if not k.startswith("request-")} == {k: v for k, v in before.items() if not k.startswith("request-")}


def test_the_audit_row_for_an_empty_version_uses_null(env: Env):
    document = env.request("records-list")
    document["caller"] = {"product": "PartsPilot", "version": "", "correlation_id": "PP-1"}
    code, lines, err, out = env.call("records-list", document)
    assert code == 0 and env.records_rows()[-1]["payload"]["caller_version"] is None


def test_the_first_audit_line_is_written_when_the_log_does_not_exist_yet(env: Env):
    assert not env.audit.exists()
    code, lines, err, out = env.call("records-list")
    assert code == 0 and len(env.records_rows()) == 1 and verify_audit_log(Path(env.audit)).status == "ok"
