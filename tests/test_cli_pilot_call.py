"""``commandpilot-cli pilot-call`` の capabilities と、使い方の誤り（REQ-29・REQ-43）。値はすべて架空。

機器の調査を頼まれる ``investigate`` は公開版に無い（ADR-0045）。呼ばれたら ``operation_not_supported``。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from commandpilot import __version__
from tests.pilot_call.helpers import run_cli, write_request

REPO_SRC = Path(__file__).resolve().parent.parent / "src"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "root"


# --- capabilities ---


def test_capabilities_is_exactly_one_json_line(root: Path):
    code, out, err = run_cli(["pilot-call", "capabilities"], root)
    assert code == 0 and err == ""
    assert out.endswith("\n") and out.count("\n") == 1
    assert json.loads(out) == {
        "product": "CommandPilot",
        "version": __version__,
        "operations": {
            # REQ-61：作業の記録の退避の4つの操作（LLM は使わない）
            **{
                name: {"protocol_versions": [1], "kind": "task", "llm": ["off"], "categories": ["work_records"]}
                for name in ("records-list", "records-export", "records-delete", "records-import")
            },
        },
    }


def run_module(*args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(REPO_SRC), "PYTHONIOENCODING": "ascii", "PYTHONUTF8": "0"}
    return subprocess.run([sys.executable, "-m", "commandpilot.cli", *args], capture_output=True, env=env, timeout=60)


def test_capabilities_in_a_separate_process_is_one_utf8_line():
    done = run_module("pilot-call", "capabilities")
    assert done.returncode == 0
    text = done.stdout.decode("utf-8")
    assert text.endswith("\n") and "\r" not in text and text.count("\n") == 1
    assert json.loads(text)["product"] == "CommandPilot"


def test_capabilities_writes_nothing_to_standard_error_in_a_separate_process():
    done = run_module("pilot-call", "capabilities")
    assert done.returncode == 0 and done.stderr == b""


@pytest.mark.parametrize(
    "args",
    [["pilot-call"], ["pilot-call", "records-list"], ["pilot-call", "capabilities", "extra"], ["pilot-call", "--request", "x.json"]],
)
def test_a_usage_error_prints_a_request_invalid_line_in_utf8_and_exits_2(args: list[str]):
    done = run_module(*args)
    assert done.returncode == 2
    [line] = done.stdout.decode("utf-8").splitlines()
    data = json.loads(line)
    assert data["type"] == "error" and data["code"] == "request_invalid" and data["message"]
    assert done.stderr  # 使い方は標準エラーにも出る


@pytest.mark.parametrize("operation", ["investigate", "probe", "foo", "nothing", "compare"])
def test_an_operation_this_cli_does_not_have_is_operation_not_supported(tmp_path: Path, operation: str):
    request_file = write_request(tmp_path / "request.json", {"schema": "pilot.call-request"})
    done = run_module("pilot-call", operation, "--request", str(request_file))
    assert done.returncode == 2
    [line] = done.stdout.decode("utf-8").splitlines()
    data = json.loads(line)
    assert data["type"] == "error" and data["code"] == "operation_not_supported" and data["message"]
    assert operation not in data["message"]  # 値は文に入れない
    assert done.stderr  # 使い方は標準エラーにも出る


def test_an_unknown_operation_without_other_arguments_is_operation_not_supported():
    done = run_module("pilot-call", "nothing")
    assert done.returncode == 2
    [line] = done.stdout.decode("utf-8").splitlines()
    assert json.loads(line)["code"] == "operation_not_supported"
    assert done.stderr
