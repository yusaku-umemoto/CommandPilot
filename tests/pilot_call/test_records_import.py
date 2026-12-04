"""作業の記録の退避：records-import（REQ-61）。値はすべて架空。ZIP の中の名前は信用しないデータとして扱う。"""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from commandpilot.terminal.logs.pairs import find_pairs
from tests.pilot_call.records_helpers import (
    TASK_FINISHED,
    Env,
    env,  # noqa: F401 - fixture
    result_of,
    sha256,
    work_records,
    write_zip,
)

TASK_NAME = f"data/tasks/{TASK_FINISHED}.jsonl"
TASK_BODY = b'{"seq":1,"type":"request_received","device":"core1"}\n{"seq":2,"type":"task_finished"}\n'
CONNECT = {"at": "2026-11-21T09:30:00.000+09:00", "kind": "connect", "device_name": "core1", "method": "ssh", "host": "192.0.2.10",
           "port": 22, "encoding": "utf-8", "raw_log": "20261121-093000_core1_ssh.log", "timezone": "+09:00"}
EVENTS_BODY = (json.dumps(CONNECT) + "\n").encode("utf-8")
RAW_BODY = "架空の出力\n".encode()
PAIR = {"data/logs/20261121-093000_core1_ssh.log": RAW_BODY, "data/logs/20261121-093000_core1_ssh.events.jsonl": EVENTS_BODY}


def zip_of(env: Env, files: dict[str, bytes], **kwargs) -> Path:
    return write_zip(env.tmp / "part.zip", files, **kwargs)


def counts(lines) -> dict[str, int]:
    return {key: work_records(lines)[key] for key in ("restored", "same", "renamed", "skipped")}


def test_import_restores_to_the_original_places(env: Env):
    part = zip_of(env, {TASK_NAME: TASK_BODY, **PAIR})
    code, lines, err, out = env.import_zip(part)
    assert code == 0, (lines, err)
    assert result_of(lines)["outcome"] == "ok"
    assert counts(lines) == {"restored": 3, "same": 0, "renamed": 0, "skipped": 0}
    assert (env.tasks / f"{TASK_FINISHED}.jsonl").read_bytes() == TASK_BODY
    assert (env.logs / "20261121-093000_core1_ssh.log").read_bytes() == RAW_BODY
    assert (env.logs / "20261121-093000_core1_ssh.events.jsonl").read_bytes() == EVENTS_BODY


def test_import_the_same_content_is_left_as_it_is(env: Env):
    part = zip_of(env, {TASK_NAME: TASK_BODY, **PAIR})
    env.import_zip(part)
    before = env.snapshot(env.data, skip=("audit/",))
    code, lines, err, out = env.import_zip(part)
    assert code == 0 and counts(lines) == {"restored": 0, "same": 3, "renamed": 0, "skipped": 0}
    assert env.snapshot(env.data, skip=("audit/", "records.lock")) == {k: v for k, v in before.items() if k != "records.lock"}


def test_import_a_different_content_is_numbered_and_the_existing_file_stays(env: Env):
    existing = env.raw_task(f"{TASK_FINISHED}.jsonl", b'{"seq":1,"type":"other"}\n')
    part = zip_of(env, {TASK_NAME: TASK_BODY})
    code, lines, err, out = env.import_zip(part)
    assert code == 1 and result_of(lines)["outcome"] == "review"
    assert counts(lines) == {"restored": 0, "same": 0, "renamed": 1, "skipped": 0}
    assert existing.read_bytes() == b'{"seq":1,"type":"other"}\n'
    assert (env.tasks / f"{TASK_FINISHED} (2).jsonl").read_bytes() == TASK_BODY
    # もう一度戻すと、空いている次の番号
    env.raw_task(f"{TASK_FINISHED} (2).jsonl", b"other (2)\n")
    code, lines, err, out = env.import_zip(part)
    assert (env.tasks / f"{TASK_FINISHED} (3).jsonl").read_bytes() == TASK_BODY
    assert existing.read_bytes() == b'{"seq":1,"type":"other"}\n'


def test_import_a_log_pair_with_a_different_content_gets_the_same_number(env: Env):
    env.logs.mkdir(parents=True)
    (env.logs / "20261121-093000_core1_ssh.log").write_bytes(b"different\n")
    part = zip_of(env, PAIR)
    code, lines, err, out = env.import_zip(part)
    assert counts(lines) == {"restored": 0, "same": 0, "renamed": 2, "skipped": 0}
    assert (env.logs / "20261121-093000_core1_ssh (2).log").read_bytes() == RAW_BODY
    assert (env.logs / "20261121-093000_core1_ssh (2).events.jsonl").read_bytes() == EVENTS_BODY
    assert (env.logs / "20261121-093000_core1_ssh.log").read_bytes() == b"different\n"
    # 番号をつけた組は、次の list の対象になる（戻した写しを二度と消せなくならない）
    pairs = find_pairs(env.logs)
    assert [pair.stem for pair in pairs] == ["20261121-093000_core1_ssh (2)"]
    code, lines, err, out = env.call("records-list")
    assert work_records(lines)["count"] == 2 + 1  # 組の2つ＋ import が書いた監査ログ


def test_import_restores_the_missing_half_of_a_pair_and_keeps_the_same_half(env: Env):
    env.logs.mkdir(parents=True)
    (env.logs / "20261121-093000_core1_ssh.events.jsonl").write_bytes(EVENTS_BODY)  # 組の片方だけが残っている
    code, lines, err, out = env.import_zip(zip_of(env, PAIR))
    assert counts(lines) == {"restored": 1, "same": 1, "renamed": 0, "skipped": 0}
    assert (env.logs / "20261121-093000_core1_ssh.log").read_bytes() == RAW_BODY


def test_renamed_task_is_a_target_of_the_next_list(env: Env):
    env.raw_task(f"{TASK_FINISHED}.jsonl", b"other\n")
    env.import_zip(zip_of(env, {TASK_NAME: TASK_BODY}))
    code, lines, err, out = env.call("records-list")
    assert work_records(lines)["count"] == 2 + 1  # 作業記録の2つ＋ import が書いた監査ログ


# --- 信用しない名前 ---


@pytest.mark.parametrize("name", [
    "/etc/passwd", "/data/tasks/" + TASK_FINISHED + ".jsonl", "C:/Windows/x.jsonl", "C:\\x\\" + TASK_FINISHED + ".jsonl",
    "data/tasks/../../escape.jsonl", "../escape.jsonl", "data/../" + TASK_FINISHED + ".jsonl", "data//tasks/" + TASK_FINISHED + ".jsonl",
    "data\\tasks\\" + TASK_FINISHED + ".jsonl", "data/tasks/./" + TASK_FINISHED + ".jsonl", "data/tasks/" + TASK_FINISHED + ".jsonl\x00.txt",
    "data/tasks/notes.jsonl", "data/tasks/sub/" + TASK_FINISHED + ".jsonl", "data/known_hosts.json", "data/llm-usage.json",
    "settings/config.toml", "config.toml", "data/logs/user.txt", "data/other/20261121-093000_core1_ssh.log", "data/tasks/" + TASK_FINISHED + ".lock",
    "logs/sub/20261121-093000_core1_ssh.log",
])
def test_import_does_not_restore_unsafe_or_outside_names(env: Env, name: str):
    part = zip_of(env, {name: TASK_BODY})
    code, lines, err, out = env.import_zip(part)
    assert code == 1, (name, lines)
    assert counts(lines) == {"restored": 0, "same": 0, "renamed": 0, "skipped": 1}
    assert set(env.snapshot(env.data)) <= {"audit/audit.jsonl", "audit/audit.lock", "records.lock"}  # 何も戻っていない
    assert not (env.tmp / "escape.jsonl").exists() and not (env.root / "escape.jsonl").exists()


def test_import_does_not_restore_symlinks(env: Env):
    part = zip_of(env, {TASK_NAME: b"/etc/passwd"}, symlinks=[TASK_NAME])
    code, lines, err, out = env.import_zip(part)
    assert counts(lines)["skipped"] == 1 and counts(lines)["restored"] == 0
    assert not (env.tasks / f"{TASK_FINISHED}.jsonl").exists()


def test_import_does_not_write_through_an_existing_symlink(env: Env):
    env.tasks.mkdir(parents=True)
    outside = env.tmp / "outside.jsonl"
    outside.write_bytes(b"keep\n")
    (env.tasks / f"{TASK_FINISHED}.jsonl").symlink_to(outside)
    code, lines, err, out = env.import_zip(zip_of(env, {TASK_NAME: TASK_BODY}))
    assert outside.read_bytes() == b"keep\n"
    assert counts(lines)["renamed"] == 1  # リンクは「中身が違う物」として並べる
    assert (env.tasks / f"{TASK_FINISHED} (2).jsonl").read_bytes() == TASK_BODY


def test_import_skips_entries_that_do_not_match_the_manifest(env: Env):
    body = TASK_BODY
    manifest = {"schema": "pilot.records-part", "schema_version": "1", "product": "CommandPilot", "files": [
        {"path": TASK_NAME, "category": "work_records", "size": len(body) + 1, "sha256": hashlib.sha256(body).hexdigest()}]}
    code, lines, err, out = env.import_zip(zip_of(env, {TASK_NAME: body}, manifest=manifest))
    assert counts(lines)["skipped"] == 1 and not (env.tasks / f"{TASK_FINISHED}.jsonl").exists()
    manifest["files"][0]["size"] = len(body)
    manifest["files"][0]["sha256"] = "f" * 64
    code, lines, err, out = env.import_zip(zip_of(env, {TASK_NAME: body}, manifest=manifest))
    assert counts(lines)["skipped"] == 1 and not (env.tasks / f"{TASK_FINISHED}.jsonl").exists()  # 合わなければ作ったファイルも消す
    assert not list(env.tasks.glob("*")) if env.tasks.exists() else True


def test_import_does_not_restore_entries_missing_from_the_manifest_or_the_zip(env: Env):
    manifest = {"schema": "pilot.records-part", "schema_version": "1", "product": "CommandPilot", "files": [
        {"path": TASK_NAME, "category": "work_records", "size": 1, "sha256": "a" * 64}]}
    path = env.tmp / "part.zip"
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("manifest.json", json.dumps(manifest))
        bundle.writestr("data/tasks/T20261121-000000-zzzz.jsonl", "not in the manifest\n")
    code, lines, err, out = env.import_zip(path)
    assert counts(lines) == {"restored": 0, "same": 0, "renamed": 0, "skipped": 1}  # manifest にあるが ZIP に無い
    assert not (env.tasks / "T20261121-000000-zzzz.jsonl").exists()  # ZIP にあるが manifest に無い


@pytest.mark.filterwarnings("ignore:Duplicate name")
def test_import_rejects_two_entries_with_the_same_name(env: Env):
    path = env.tmp / "part.zip"
    manifest = {"schema": "pilot.records-part", "schema_version": "1", "product": "CommandPilot", "files": [
        {"path": TASK_NAME, "category": "work_records", "size": len(TASK_BODY), "sha256": hashlib.sha256(TASK_BODY).hexdigest()}]}
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("manifest.json", json.dumps(manifest))
        bundle.writestr(TASK_NAME, TASK_BODY)
        bundle.writestr(TASK_NAME, TASK_BODY)
    code, lines, err, out = env.import_zip(path)
    assert counts(lines)["skipped"] == 1 and counts(lines)["restored"] == 0


def test_import_does_not_restore_a_log_that_is_not_a_confirmed_pair(env: Env):
    stray = {"data/logs/mine.log": "利用者のログ\n".encode(), "data/logs/20261121-093000_core1_ssh.log": RAW_BODY}  # 組の②が無い・名前に合う②も無い
    code, lines, err, out = env.import_zip(zip_of(env, stray))
    assert counts(lines)["restored"] == 0 and counts(lines)["skipped"] == 2
    assert not env.logs.exists() or not list(env.logs.glob("*"))


def test_import_does_not_restore_an_events_file_whose_first_line_is_not_ours(env: Env):
    wrong = {"data/logs/20261121-093000_core1_ssh.events.jsonl": b'{"kind":"connect","raw_log":"another.log"}\n',
             "data/logs/20261121-093100_core1_ssh.events.jsonl": b"not json\n"}
    code, lines, err, out = env.import_zip(zip_of(env, wrong))
    assert counts(lines)["restored"] == 0 and counts(lines)["skipped"] == 2


def test_import_restores_a_log_to_the_configured_location_from_logs_prefix(env: Env):
    custom = env.set_log_dir(env.tmp / "elsewhere" / "logs")
    files = {"logs/20261121-093000_core1_ssh.log": RAW_BODY, "logs/20261121-093000_core1_ssh.events.jsonl": EVENTS_BODY}
    code, lines, err, out = env.import_zip(zip_of(env, files))
    assert counts(lines)["restored"] == 2
    assert (custom / "20261121-093000_core1_ssh.log").read_bytes() == RAW_BODY


def test_import_restores_to_a_log_directory_inside_data(env: Env):
    custom = env.set_log_dir(env.data / "my-logs")
    files = {"data/my-logs/20261121-093000_core1_ssh.log": RAW_BODY, "data/my-logs/20261121-093000_core1_ssh.events.jsonl": EVENTS_BODY}
    code, lines, err, out = env.import_zip(zip_of(env, files))
    assert counts(lines)["restored"] == 2 and (custom / "20261121-093000_core1_ssh.log").exists()


def test_import_unknown_categories_in_the_manifest_are_skipped(env: Env):
    manifest = {"schema": "pilot.records-part", "schema_version": "1", "product": "CommandPilot", "files": [
        {"path": "data/app.log", "category": "app_logs", "size": 1, "sha256": "a" * 64}]}
    code, lines, err, out = env.import_zip(zip_of(env, {"data/app.log": b"x"}, manifest=manifest))
    assert code == 1
    assert result_of(lines)["summary"]["categories"]["app_logs"]["skipped"] == 1


# --- ZIP 全体の誤り ---


def test_import_rejects_another_product(env: Env):
    manifest = {"schema": "pilot.records-part", "schema_version": "1", "product": "PartsPilot", "files": []}
    code, lines, err, out = env.import_zip(zip_of(env, {}, manifest=manifest))
    assert code == 2 and lines[-1]["code"] == "input_invalid"
    assert [line["type"] for line in lines] == ["error"]


@pytest.mark.parametrize("make", ["missing", "not_zip", "no_manifest", "bad_manifest", "bad_schema", "bad_version"])
def test_import_rejects_a_broken_zip(env: Env, make: str):
    path = env.tmp / "part.zip"
    if make == "not_zip":
        path.write_bytes(b"this is not a zip")
    elif make == "no_manifest":
        with zipfile.ZipFile(path, "w") as bundle:
            bundle.writestr("x.txt", "x")
    elif make == "bad_manifest":
        with zipfile.ZipFile(path, "w") as bundle:
            bundle.writestr("manifest.json", "{not json")
    elif make == "bad_schema":
        with zipfile.ZipFile(path, "w") as bundle:
            bundle.writestr("manifest.json", json.dumps({"schema": "x", "schema_version": "1", "product": "CommandPilot", "files": []}))
    elif make == "bad_version":
        with zipfile.ZipFile(path, "w") as bundle:
            bundle.writestr("manifest.json", json.dumps({"schema": "pilot.records-part", "schema_version": "2", "product": "CommandPilot", "files": []}))
    code, lines, err, out = env.import_zip(path)
    assert code == 2
    assert lines[-1]["code"] == ("input_not_found" if make == "missing" else "input_invalid")


@pytest.mark.parametrize("inputs", [None, [], [{"role": "part", "path": "relative.zip"}], [{"role": "other", "path": "/tmp/x.zip"}],
                                    [{"role": "part", "path": "/tmp/a.zip"}, {"role": "part", "path": "/tmp/b.zip"}]])
def test_import_requires_exactly_one_part_input(env: Env, inputs):
    document = env.request("records-import")
    if inputs is not None:
        document["inputs"] = inputs
    code, lines, err, out = env.call("records-import", document)
    assert code == 2 and lines[-1]["code"] == "request_invalid"


# --- 監査ログ ---


def test_the_audit_log_in_the_zip_is_placed_in_restored_and_the_current_one_is_unchanged(env: Env):
    env.audit_lines(2)
    code, lines, err, out = env.export()
    zip_path = env.out / "CommandPilot.zip"
    copy_in_zip = zipfile.ZipFile(zip_path).read("data/audit/audit.jsonl")
    env.audit.unlink()
    env.audit_lines(1)  # 今の監査ログは、書き出した時とは別の中身
    current = env.audit.read_bytes()
    assert current != copy_in_zip
    code, lines, err, out = env.import_zip(zip_path)
    assert code == 0, lines
    restored = sorted((env.data / "audit" / "restored").glob("*-audit.jsonl"))
    assert len(restored) == 1 and restored[0].read_bytes() == copy_in_zip  # 人が読むための写し
    # 今の監査ログの前の行は変わらない（この操作の1行が追記されるだけ）
    assert env.audit.read_bytes().startswith(current)
    from commandpilot.safety.audit import verify_audit_log

    assert verify_audit_log(env.audit).status == "ok"  # 鎖は壊れない


def test_the_restored_audit_copy_gets_a_number_when_the_name_is_taken(env: Env):
    from datetime import datetime, timezone

    part = zip_of(env, {"data/audit/audit.jsonl": b'{"seq":"1"}\n'})
    import commandpilot.flows.pilot_records as flow

    fixed = datetime(2026, 11, 21, 9, 30, 0, tzinfo=timezone.utc)
    request_file = env.tmp / "request.json"
    request_file.write_text(json.dumps(env.request("records-import", inputs=[{"role": "part", "path": str(part)}])), encoding="utf-8")
    from commandpilot.pilot_call.records_request import read_records_request
    from commandpilot.settings.paths import resolve_locations

    locations = resolve_locations(environ={"COMMANDPILOT_DATA": str(env.root)})
    request = read_records_request(request_file, "records-import")
    for _ in range(2):
        outcome = flow.run_records(request, locations=locations, now=lambda: fixed)
        assert outcome.exit_code == 0
    names = sorted(path.name for path in (env.data / "audit" / "restored").iterdir())
    assert names == ["20261121-093000-audit (2).jsonl", "20261121-093000-audit.jsonl"]


def test_import_writes_one_audit_line_without_names(env: Env):
    part = zip_of(env, {TASK_NAME: TASK_BODY})
    code, lines, err, out = env.import_zip(part)
    rows = env.records_rows()
    assert len(rows) == 1
    payload = rows[0]["payload"]
    assert payload["operation"] == "records-import" and payload["counts"] == {
        "work_records": {"restored": 1, "same": 0, "renamed": 0, "skipped": 0}}
    assert TASK_FINISHED not in json.dumps(rows[0]) and "part.zip" not in json.dumps(rows[0])


def test_import_standard_output_has_no_file_names(env: Env):
    part = zip_of(env, {TASK_NAME: TASK_BODY, "../escape.jsonl": b"x", **PAIR})
    code, lines, err, out = env.import_zip(part)
    for forbidden in (TASK_FINISHED, "escape", "core1_ssh", "part.zip", ".events", "data/"):
        assert forbidden not in out + err
    assert sha256(env.tasks / f"{TASK_FINISHED}.jsonl") == hashlib.sha256(TASK_BODY).hexdigest()
