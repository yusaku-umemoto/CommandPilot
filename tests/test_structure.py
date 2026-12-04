"""ADR-0004 決定1 のフォルダが揃っていて、各 __init__.py が説明文だけであることを確かめる。"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.dev_tree import dev_tree_only

PACKAGE_DIR = Path(__file__).resolve().parent.parent / "src" / "commandpilot"
PROTOTYPE_DIR = Path(__file__).resolve().parent.parent / "prototype" / "src" / "commandpilot"
FOLDERS = [
    "terminal", "safety", "llm", "parts", "fragments", "tools", "flows",
    "profiles", "tasks", "pilot_call", "settings", "gui", "cli", "update",
]


@pytest.mark.parametrize("folder", FOLDERS)
def test_folder_has_docstring_only_init(folder: str):
    init = PACKAGE_DIR / folder / "__init__.py"
    assert init.is_file()
    tree = ast.parse(init.read_text(encoding="utf-8"))
    assert len(tree.body) == 1
    node = tree.body[0]
    assert isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    doc = node.value.value
    assert isinstance(doc, str) and doc.strip()
    assert len(doc.strip().splitlines()) <= 2


def test_product_folders_are_exactly_the_adr_list():
    found = sorted(p.name for p in PACKAGE_DIR.iterdir() if p.is_dir() and p.name != "__pycache__")
    assert found == sorted(FOLDERS)


@dev_tree_only
def test_prototype_is_not_in_product_source():
    assert not (PACKAGE_DIR / "gui" / "app.py").exists()
    # REQ-13 で製品の terminal/session.py を作り直した。試作の session.py がそのまま置かれていないことを確かめる
    product = PACKAGE_DIR / "terminal" / "session.py"
    prototype = PROTOTYPE_DIR / "terminal" / "session.py"
    if product.exists():
        assert prototype.is_file()
        assert product.read_bytes() != prototype.read_bytes()
