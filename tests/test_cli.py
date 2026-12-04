"""commandpilot-cli のテスト。入口の関数を直接呼ぶ。別プロセスは python -m の1回だけ。"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from commandpilot import __version__
from commandpilot.cli import main as cli_main
from commandpilot.cli.exit_codes import ExitCode
from commandpilot.cli.main import main
from commandpilot.settings.paths import ENV_DATA


def run(argv: list[str], data: Path | None = None):
    out, err = io.StringIO(), io.StringIO()
    environ = {ENV_DATA: str(data)} if data is not None else {}
    code = main(argv, environ=environ, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def test_exit_code_table():
    assert {c.name: int(c) for c in ExitCode} == {
        "OK": 0,
        "ANOMALY": 1,
        "REJECTED": 2,
        "NEEDS_HUMAN": 3,
        "INCOMPLETE": 4,
        "AWAITING_APPROVAL": 5,
        "INTERRUPTED": 130,
    }


def test_version():
    code, out, err = run(["--version"])
    assert code == 0
    assert out == f"CommandPilot {__version__}\n"
    assert err == ""


def test_version_json():
    code, out, _ = run(["--version", "--json"])
    assert code == 0
    assert out.count("\n") == 1
    assert json.loads(out) == {"product": "CommandPilot", "version": __version__}


def test_selfcheck_json_all_ok(tmp_path: Path):
    code, out, err = run(["selfcheck", "--json"], tmp_path / "root")
    assert code == 0
    assert err == ""
    data = json.loads(out)
    assert data["product"] == "CommandPilot"
    assert data["version"] == __version__
    assert data["ok"] is True
    assert [c["item"] for c in data["checks"]] == ["settings_dir", "data_dir", "config_file"]
    assert all(c["ok"] is True and c["detail"] for c in data["checks"])
    assert str(tmp_path / "root") in data["checks"][0]["detail"]
    assert "既定値" in data["checks"][2]["detail"]


def test_json_flag_before_subcommand(tmp_path: Path):
    code, out, _ = run(["--json", "selfcheck"], tmp_path)
    assert code == 0
    assert json.loads(out)["ok"] is True


def test_selfcheck_table(tmp_path: Path):
    code, out, _ = run(["selfcheck"], tmp_path)
    assert code == 0
    lines = out.splitlines()
    assert len(lines) == 4
    assert lines[0].split() == ["項目", "結果", "場所／理由"]
    assert all("OK" in line for line in lines[1:])
    assert str(tmp_path) in out


def test_selfcheck_broken_config_is_exit_1(tmp_path: Path):
    tmp_path.joinpath("config.toml").write_text('schema_version = "1"\nbogus = 1\n', encoding="utf-8")
    code, out, err = run(["selfcheck", "--json"], tmp_path)
    assert code == 1
    data = json.loads(out)
    assert data["ok"] is False
    by_item = {c["item"]: c for c in data["checks"]}
    assert by_item["config_file"]["ok"] is False
    assert "bogus" in by_item["config_file"]["detail"]
    assert by_item["data_dir"]["ok"] is True
    assert err != ""


def test_selfcheck_unwritable_data_dir_is_exit_1(tmp_path: Path):
    (tmp_path / "data").write_text("a file, not a folder")
    code, out, _ = run(["selfcheck", "--json"], tmp_path)
    assert code == 1
    by_item = {c["item"]: c for c in json.loads(out)["checks"]}
    assert by_item["data_dir"]["ok"] is False
    assert str(tmp_path / "data") in by_item["data_dir"]["detail"]
    assert by_item["settings_dir"]["ok"] is True


def test_selfcheck_table_shows_failure(tmp_path: Path):
    (tmp_path / "data").write_text("x")
    code, out, _ = run(["selfcheck"], tmp_path)
    assert code == 1
    assert "NG" in out


@pytest.mark.parametrize(
    "argv",
    [[], ["--json"], ["--bogus"], ["unknown"], ["selfcheck", "--bogus"], ["--version", "selfcheck"], ["selfcheck", "extra"]],
)
def test_usage_errors_are_exit_2(argv: list[str], tmp_path: Path):
    code, out, err = run(argv, tmp_path)
    assert code == 2
    assert out == ""
    assert err != ""


def test_keyboard_interrupt_is_130(monkeypatch, tmp_path: Path):
    def boom(_locations):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_main, "run_selfcheck", boom)
    code, out, err = run(["selfcheck"], tmp_path)
    assert code == 130
    assert out == ""
    assert err != ""


def test_python_dash_m_version():
    src = Path(__file__).resolve().parent.parent / "src"
    env = {**os.environ, "PYTHONPATH": str(src)}
    proc = subprocess.run(
        [sys.executable, "-m", "commandpilot.cli", "--version"],
        capture_output=True, text=True, env=env, timeout=60, check=False,
    )
    assert proc.returncode == 0
    assert proc.stdout == f"CommandPilot {__version__}\n"
