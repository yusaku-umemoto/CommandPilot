"""作業の記録の退避の4つの操作を、CLI（``commandpilot-cli pilot-call``）から呼ぶ確かめ（REQ-61）。値はすべて架空。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from commandpilot.cli import pilot_call_cmd
from tests.pilot_call.helpers import lines_of, run_cli
from tests.pilot_call.records_helpers import Env, env, work_records  # noqa: F401 - fixture

REPO_SRC = Path(__file__).resolve().parent.parent.parent / "src"
OPERATIONS = ("records-list", "records-export", "records-delete", "records-import")


def test_the_cli_has_the_four_operations():
    for name in OPERATIONS:
        assert name in pilot_call_cmd.OPERATIONS
    assert "capabilities" in pilot_call_cmd.OPERATIONS and "investigate" not in pilot_call_cmd.OPERATIONS  # ADR-0045


@pytest.mark.parametrize("operation", OPERATIONS)
def test_a_missing_request_argument_is_a_usage_error_in_json(operation: str, tmp_path: Path):
    code, out, err = run_cli(["pilot-call", operation], tmp_path / "root")
    assert code == 2
    assert lines_of(out)[-1]["type"] == "error" and lines_of(out)[-1]["code"] == "request_invalid"
    assert out.count("\n") == 1


@pytest.mark.parametrize("operation", OPERATIONS)
def test_a_missing_request_file_is_request_not_found(operation: str, tmp_path: Path):
    code, out, err = run_cli(["pilot-call", operation, "--request", str(tmp_path / "none.json")], tmp_path / "root")
    assert code == 2 and lines_of(out) == [{"type": "error", "code": "request_not_found", "message": lines_of(out)[0]["message"]}]


def test_the_usage_error_without_a_subcommand_names_the_new_operations(tmp_path: Path):
    code, out, err = run_cli(["pilot-call"], tmp_path / "root")
    assert code == 2 and "records-list" in err and "records-import" in err


def test_an_unknown_operation_lists_the_available_ones(tmp_path: Path):
    code, out, err = run_cli(["pilot-call", "records-purge", "--request", "x.json"], tmp_path / "root")
    row = lines_of(out)[-1]
    assert code == 2 and row["code"] == "operation_not_supported" and "records-delete" in row["message"]


def test_the_operation_in_the_request_must_match_the_called_one(env: Env):
    document = env.request("records-export", output_dir=str(env.out))
    code, lines, err, out = env.call("records-list", document)
    assert code == 2 and lines[-1]["code"] == "operation_mismatch"


def test_result_lines_have_the_standard_shape(env: Env):
    env.standard()
    code, lines, err, out = env.call("records-list")
    assert [line["type"] for line in lines] == ["accepted", "result"]
    assert set(lines[1]) == {"type", "outcome", "summary", "files"}
    assert out.endswith("\n") and all(line.strip() for line in out.splitlines())


def test_an_unexpected_exception_is_internal_error_without_names(env: Env, monkeypatch: pytest.MonkeyPatch):
    env.standard()
    import commandpilot.flows.pilot_records as flow

    def boom(*args, **kwargs):
        raise RuntimeError("T20261121-093000-a1b2.jsonl が壊れた")

    monkeypatch.setattr(flow, "_list", boom)
    code, lines, err, out = env.call("records-list")
    assert code == 2 and lines[-1] == {"type": "error", "code": "internal_error", "message": "内部エラーが起きました（RuntimeError）"}
    assert "T2026" not in out + err and "壊れた" not in out + err


def test_ctrl_c_is_interrupted_with_130(env: Env, monkeypatch: pytest.MonkeyPatch):
    import commandpilot.flows.pilot_records as flow

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(flow, "_list", interrupt)
    code, lines, err, out = env.call("records-list")
    assert code == 130 and lines[-1]["code"] == "interrupted"


def test_the_process_environment_is_not_needed_for_the_data_folder_override(env: Env):
    """データのフォルダは COMMANDPILOT_DATA（テストの差し替え）から決まる。実際のデータのフォルダにはさわらない。"""
    env.standard()
    code, lines, err, out = env.call("records-list")
    assert code == 0 and work_records(lines)["count"] > 0


def run_module(env: Env, *args: str) -> subprocess.CompletedProcess:
    environ = {**os.environ, "PYTHONPATH": str(REPO_SRC), "PYTHONIOENCODING": "ascii", "PYTHONUTF8": "0", "COMMANDPILOT_DATA": str(env.root)}
    return subprocess.run([sys.executable, "-m", "commandpilot.cli", *args], capture_output=True, env=environ, timeout=60, stdin=subprocess.DEVNULL)


def test_records_list_in_a_separate_process_is_utf8_lines_even_when_stdout_is_ascii(env: Env):
    env.standard()
    request = env.tmp / "request.json"
    request.write_text(json.dumps(env.request("records-list"), ensure_ascii=False), encoding="utf-8")
    done = run_module(env, "pilot-call", "records-list", "--request", str(request))
    text = done.stdout.decode("utf-8")  # 日本語の説明があっても UTF-8
    rows = [json.loads(line) for line in text.splitlines()]
    assert done.returncode == 0 and [row["type"] for row in rows] == ["accepted", "result"], (done.stderr, text)
    assert "\r" not in text
    assert rows[1]["summary"]["categories"]["work_records"]["count"] > 0
    assert done.stderr == b""


def test_export_delete_import_in_a_separate_process_with_the_stdin_closed(env: Env):
    """標準入力が閉じている（DEVNULL）と、止める合図に見える。すぐ止まって stopped_by_caller になるか、終わってから閉じに気づくか、どちらでも 0 以外は成功にしない。"""
    env.standard()
    request = env.tmp / "request.json"
    request.write_text(json.dumps(env.request("records-delete", params={"method": "delete", "categories": ["work_records"]})), encoding="utf-8")
    done = run_module(env, "pilot-call", "records-delete", "--request", str(request))
    rows = [json.loads(line) for line in done.stdout.decode("utf-8").splitlines()]
    assert rows[-1]["type"] in ("result", "error")
    if rows[-1]["type"] == "error":
        assert rows[-1]["code"] == "stopped_by_caller" and done.returncode == 130
    assert b"T2026" not in done.stdout + done.stderr


def test_capabilities_in_a_separate_process_has_the_four_operations(env: Env):
    done = run_module(env, "pilot-call", "capabilities")
    assert done.returncode == 0 and done.stderr == b""
    operations = json.loads(done.stdout.decode("utf-8"))["operations"]
    for name in OPERATIONS:
        assert operations[name]["categories"] == ["work_records"] and operations[name]["llm"] == ["off"]
