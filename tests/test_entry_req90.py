"""入口（REQ-90 §4）：配る形の画面の入口（packaging/entry_gui.py）の `--apply-update`、画面の起動の引数（gui/launch.py）、CLI は入れ替えをしないこと、
配る zip の直下に settings・data・_update を入れない確かめ（packaging/check_dist.py）。

本物の画面（pywebview）は開かない。入れ替えは動かさない（入口が呼ぶ先は偽物か、断られる plan.json）。
"""

from __future__ import annotations

import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

from commandpilot.gui import launch
from tests.test_packaging_req68 import APP, run_check, windows_files

ROOT = Path(__file__).resolve().parent.parent
ENTRY_GUI = ROOT / "packaging" / "entry_gui.py"
ENTRY_CLI = ROOT / "packaging" / "entry_cli.py"


def run_entry(argv: list[str]) -> object:
    """入口のファイルを `__main__` として動かし、SystemExit の値を返す（終わらなければ None）。"""
    old = sys.argv
    sys.argv = ["entry_gui.py", *argv]
    try:
        runpy.run_path(str(ENTRY_GUI), run_name="__main__")
    except SystemExit as exc:
        return exc.code
    finally:
        sys.argv = old
    return None


def test_entry_gui_calls_the_apply_side_only_for_exactly_apply_update_and_a_path(monkeypatch, tmp_path):
    from commandpilot.update import apply

    calls: list[object] = []
    monkeypatch.setattr(apply, "main", lambda plan: calls.append(plan) or 0)
    seen: list[object] = []
    monkeypatch.setattr(launch, "main", lambda *args: seen.append(args) or 5)
    assert run_entry(["--apply-update", str(tmp_path / "plan.json")]) == 0
    assert calls == [str(tmp_path / "plan.json")] and seen == []
    assert run_entry(["--apply-update", str(tmp_path / "plan.json"), "extra"]) == 5  # 引数がちょうどでなければ画面（入れ替えない）
    assert run_entry(["--apply-update"]) == 5
    assert run_entry([]) == 5
    assert calls == [str(tmp_path / "plan.json")]


@pytest.mark.parametrize("argv", [["--update-started", "x"], ["--update-failed", "y"], ["--other"]])
def test_entry_gui_opens_the_screen_for_the_other_arguments(monkeypatch, argv):
    from commandpilot.update import apply

    monkeypatch.setattr(apply, "main", lambda plan: pytest.fail("入れ替える側を呼んではいけない"))
    monkeypatch.setattr(launch, "main", lambda *args: 9)
    assert run_entry(argv) == 9


def test_entry_gui_apply_update_does_not_load_the_screen(tmp_path):
    """別のプロセスで動かす。断られる plan.json（無い）でも、画面（pywebview・commandpilot.gui）は読み込まれず、終了コード 2（何もしなかった）。"""
    code = (
        "import runpy, sys\n"
        f"sys.argv = ['entry_gui.py', '--apply-update', {str(tmp_path / 'plan.json')!r}]\n"
        "result = None\n"
        "try:\n"
        f"    runpy.run_path({str(ENTRY_GUI)!r}, run_name='__main__')\n"
        "except SystemExit as exc:\n"
        "    result = exc.code\n"
        "loaded = [name for name in ('webview', 'commandpilot.gui', 'commandpilot.gui.launch', 'commandpilot.gui.bridge') if name in sys.modules]\n"
        "print(repr((result, loaded, 'commandpilot.update.apply' in sys.modules)))\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, cwd=str(tmp_path))
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == repr((2, [], True))
    assert not (tmp_path / "plan.json").exists() and sorted(p.name for p in tmp_path.iterdir()) == []


def test_the_cli_never_loads_the_apply_side():
    """CLI（commandpilot-cli）は入れ替えをしない。入れ替える処理・取ってくる処理・鍵は読み込まれず、入口にも `--apply-update` は無い。"""
    code = (
        "import sys\n"
        "import commandpilot.cli.main\n"
        "names = ('apply', 'prepare', 'download', 'keys', 'verify')\n"
        "print(repr([name for name in names if f'commandpilot.update.{name}' in sys.modules]))\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"
    cli_text = ENTRY_CLI.read_text(encoding="utf-8")
    assert "apply" not in cli_text and "update" not in cli_text
    for path in sorted((ROOT / "src" / "commandpilot" / "cli").rglob("*.py")):
        assert "commandpilot.update" not in path.read_text(encoding="utf-8"), path


def test_entry_gui_keeps_the_lines_the_packaging_tests_look_for():
    text = ENTRY_GUI.read_text(encoding="utf-8")
    assert "from commandpilot.gui.launch import main" in text and "sys.exit(main())" in text
    assert "from commandpilot.update import apply" in text  # 関数の中で読む（PyInstaller は関数の中の import もたどる）


# --- launch.main の起動の引数 ---


def test_the_launch_arguments_are_read_only_when_exactly_a_flag_and_a_value():
    assert launch.parse_launch_args(["--update-started", "/x/started-ok"]) == launch.UpdateLaunch(started="/x/started-ok")
    assert launch.parse_launch_args(["--update-failed", "/x/last-failed.log"]) == launch.UpdateLaunch(failed="/x/last-failed.log")
    for argv in ([], ["--update-started"], ["--update-started", "a", "b"], ["a", "--update-started"], ["--other", "x"], ["-q", "tests/x.py"]):
        assert launch.parse_launch_args(argv) == launch.UpdateLaunch()


def test_main_passes_the_launch_arguments_to_run_and_cleans_up_first_unless_started(monkeypatch):
    order: list[str] = []
    monkeypatch.setattr(launch, "_cleanup_stale", lambda: order.append("cleanup"))
    monkeypatch.setattr(launch, "prepare", lambda: order.append("prepare") or "startup")
    runs: list[tuple[object, launch.UpdateLaunch]] = []
    monkeypatch.setattr(launch, "run", lambda startup, **kw: runs.append((startup, kw["update_launch"])) or order.append("run"))
    assert launch.main(["--update-failed", "/x/last-failed.log"]) == 0
    assert order == ["cleanup", "prepare", "run"] and runs[-1] == ("startup", launch.UpdateLaunch(failed="/x/last-failed.log"))
    order.clear()
    assert launch.main([]) == 0
    assert order == ["cleanup", "prepare", "run"] and runs[-1][1] == launch.UpdateLaunch()
    order.clear()
    assert launch.main(["--update-started", "/x/started-ok"]) == 0
    assert order == ["prepare", "run"] and runs[-1][1] == launch.UpdateLaunch(started="/x/started-ok")  # 入れ替えの最中の控えを消さない


def test_main_without_arguments_reads_sys_argv(monkeypatch):
    monkeypatch.setattr(launch, "_cleanup_stale", lambda: None)
    monkeypatch.setattr(launch, "prepare", lambda: "startup")
    runs: list[launch.UpdateLaunch] = []
    monkeypatch.setattr(launch, "run", lambda startup, **kw: runs.append(kw["update_launch"]))
    monkeypatch.setattr(sys, "argv", ["CommandPilot", "--update-started", "/x/started-ok"])
    assert launch.main() == 0
    assert runs == [launch.UpdateLaunch(started="/x/started-ok")]


def test_the_cleanup_never_stops_the_screen(monkeypatch):
    from commandpilot.update import prepare as update_prepare

    def broken() -> list[Path]:
        raise OSError("消せない（架空）")

    monkeypatch.setattr(update_prepare, "cleanup_stale", broken)
    launch._cleanup_stale()  # 例外にならない


# --- 配る zip の直下（check_dist） ---


@pytest.mark.parametrize("name", ["settings", "data", "_update", "Data"])
@pytest.mark.parametrize("kind", ["file", "folder"])
def test_a_windows_zip_with_a_reserved_top_name_stops_the_check(tmp_path, name, kind):
    files = windows_files()
    files[f"{APP}/{name}/x.bin" if kind == "folder" else f"{APP}/{name}"] = "x"
    problems = run_check(tmp_path, "windows", files)
    assert any(name in problem and "settings・data・_update" in problem for problem in problems), problems


def test_the_same_names_deeper_in_a_windows_zip_are_fine(tmp_path):
    files = windows_files()
    files[f"{APP}/_internal/data/x.bin"] = "x"
    assert run_check(tmp_path, "windows", files) == []


def test_a_good_windows_zip_still_passes(tmp_path):
    assert run_check(tmp_path, "windows", windows_files()) == []


def test_the_plan_json_written_by_prepare_is_what_the_entry_reads(tmp_path):
    """入口が読む plan.json の形（キーの名前）は、準備が書く形と同じ（入れ替える側の read_plan が読める）。"""
    from commandpilot.update import apply

    assert set(apply._PLAN_KEYS) == {"from_version", "to_version", "kind", "target", "staging", "pid", "key"}
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"x": 1}), encoding="utf-8")
    with pytest.raises(apply.PlanError):
        apply.read_plan(plan)
