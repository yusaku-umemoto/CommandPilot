"""pywebview を入れていなくても、`commandpilot.gui` の起動以外のモジュールと、端末を開く処理が import できる（REQ-19）。"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
PACKAGE = SRC / "commandpilot"

CODE = """
import sys
sys.modules["webview"] = None  # pywebview を入れていない状態（import すると ImportError になる）
import importlib
names = sys.argv[1:]
for name in names:
    importlib.import_module(name)
loaded = sorted(n for n in sys.modules if n == "webview" or n.startswith("webview."))
assert loaded == ["webview"] and sys.modules["webview"] is None, loaded
print("ok", len(names))
"""


def modules_of(folder: str) -> list[str]:
    return sorted(
        ".".join(path.relative_to(SRC).with_suffix("").parts)
        for path in (PACKAGE / folder).glob("*.py") if path.name != "__main__.py"
    )


def run_without_webview(modules: list[str], tmp_path: Path) -> subprocess.CompletedProcess:
    # -I：作業フォルダの中の同名ファイルを読まない。src だけを探し先に足す
    return subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); sys.argv[1:] = sys.argv[2:]\n" + CODE,
                           str(SRC), *modules], cwd=tmp_path, capture_output=True, text=True, timeout=120)


def test_every_gui_module_including_the_launcher_imports_without_pywebview(tmp_path):
    modules = [m for m in modules_of("gui")]
    assert "commandpilot.gui.launch" in modules and "commandpilot.gui.bridge" in modules
    done = run_without_webview([*modules, "commandpilot.terminal.open_terminal"], tmp_path)
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("ok")


def test_importing_the_launcher_does_not_load_webview(tmp_path):
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import commandpilot.gui.launch, commandpilot.gui.bridge; "
            "assert 'webview' not in sys.modules, 'webview が読まれている'; print('ok')")
    done = subprocess.run([sys.executable, "-I", "-c", code, str(SRC)], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr


def test_webview_is_imported_only_inside_the_launch_function():
    """pywebview を読むのは `launch.run` の中の1か所だけ。ほかのモジュールは読まない（モジュールの先頭でも読まない）。"""
    found: list[tuple[str, str]] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text("utf-8"))
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                if isinstance(child, (ast.Import, ast.ImportFrom)):
                    names = [a.name for a in child.names] if isinstance(child, ast.Import) else [child.module or ""]
                    if any(n == "webview" or n.startswith("webview.") for n in names):
                        owner = parent.name if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)) else "<module>"
                        found.append((path.relative_to(PACKAGE).as_posix(), owner))
    assert found == [("gui/launch.py", "run")]
