"""静的な確かめ：``commandpilot``・``lab`` を import していない。外のライブラリは pypdfium2・PIL だけで、関数の中で import している。"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pilot_attachments

PACKAGE_DIR = Path(pilot_attachments.__file__).resolve().parent
ALLOWED_EXTERNAL = {"pypdfium2", "PIL"}


def python_files() -> list[Path]:
    files = sorted(p for p in PACKAGE_DIR.rglob("*.py") if "__pycache__" not in p.parts)
    assert len(files) >= 20
    return files


def imports(path: Path):
    """``(モジュール名の先頭, 相対か, 関数の中か, 行)`` を返す。"""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found = []

    def visit(node: ast.AST, inside_function: bool) -> None:
        for child in ast.iter_child_nodes(node):
            nested = inside_function or isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
            if isinstance(child, ast.Import):
                for alias in child.names:
                    found.append((alias.name.split(".")[0], False, nested, child.lineno))
            elif isinstance(child, ast.ImportFrom):
                top = (child.module or "").split(".")[0]
                found.append((top, child.level > 0, nested, child.lineno))
            visit(child, nested)

    visit(tree, False)
    return found


def test_does_not_import_the_product():
    for path in python_files():
        for top, relative, _inside, line in imports(path):
            assert top not in {"commandpilot", "lab", "tests"}, f"{path.name}:{line} が {top} を import している"
            if not relative and top == "pilot_attachments":
                continue


def test_only_stdlib_and_the_two_libraries_inside_functions():
    stdlib = set(sys.stdlib_module_names)
    for path in python_files():
        for top, relative, inside_function, line in imports(path):
            if relative or top == "pilot_attachments" or top in stdlib:
                continue
            assert top in ALLOWED_EXTERNAL, f"{path.name}:{line} 許していない外のライブラリ {top}"
            assert inside_function, f"{path.name}:{line} {top} は関数の中で import すること（無ければ dependency_missing にする）"


def test_the_two_libraries_are_really_used():
    used = {top for path in python_files() for top, _r, _i, _l in imports(path)}
    assert ALLOWED_EXTERNAL <= used


def test_package_is_importable_without_the_libraries():
    """読み込みだけでは pypdfium2・PIL を import しない（子プロセスの起動が軽く、無いときは使う所で断れる）。"""
    import subprocess

    code = (
        f"import sys; sys.path.insert(0, {str(PACKAGE_DIR.parent)!r}); sys.modules['pypdfium2'] = None; sys.modules['PIL'] = None\n"
        "import pilot_attachments; print(pilot_attachments.__version__)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.stdout.strip() == "1.0.0", done.stderr
