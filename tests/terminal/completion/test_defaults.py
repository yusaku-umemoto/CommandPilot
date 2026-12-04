"""既定値は defaults.py の1か所だけにある（REQ-35 の回答：既定値は部品の中に1か所だけ置く）。"""

from __future__ import annotations

import ast
import inspect
import re
from pathlib import Path

from commandpilot.terminal.completion import CommandWatch, defaults
from commandpilot.terminal.completion.pager import PagerCounter

FOLDER = Path(__file__).resolve().parents[3] / "src" / "commandpilot" / "terminal" / "completion"
# 写したファイルと defaults.py 以外（CommandPilot が書いたファイル）に、同じ数を書かない
COPIED = {"prompt.py", "types.py", "rules_spec.py", "words.py", "defaults.py"}
NUMBERS = {(int, 500), (int, 30), (float, 30.0), (float, 3.0), (float, 1.0)}


def test_the_decided_values():
    assert defaults.STALL_SECONDS == 1.0 and defaults.STALL_SECONDS_SERIAL == 3.0
    assert defaults.LONG_STALL_SECONDS == 30.0
    assert defaults.PAGER_PAGE_LIMIT == 500
    assert defaults.AUTO_ANSWER_BY_ACTOR == {"ai": True, "human": False}
    assert defaults.DEFAULT_SHELL == "bash" and defaults.MARKER_SHELLS == {"bash", "zsh", "sh", "busybox"}
    assert defaults.MARKER_ID_BYTES * 2 == 8  # 8桁の16進
    assert re.search(defaults.INTERRUPT_PATTERN, "%LINK-3-UPDOWN: Interface x, changed state to down")


def test_the_numbers_are_not_written_in_the_other_files():
    for path in sorted(FOLDER.glob("*.py")):
        if path.name in COPIED:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                assert (type(node.value), node.value) not in NUMBERS, f"{path.name}:{node.lineno} {node.value!r}"


def test_the_argument_defaults_come_from_defaults_py():
    watch_args = inspect.signature(CommandWatch.__init__).parameters
    assert watch_args["long_stall_seconds"].default == defaults.LONG_STALL_SECONDS
    assert watch_args["page_limit"].default == defaults.PAGER_PAGE_LIMIT
    assert watch_args["stall_seconds"].default is None  # つなぎ方から決める
    assert watch_args["interrupt_pattern"].default == defaults.INTERRUPT_PATTERN
    assert inspect.signature(PagerCounter.__init__).parameters["page_limit"].default == defaults.PAGER_PAGE_LIMIT


def test_defaults_py_does_not_import_the_rest_of_the_part():
    tree = ast.parse((FOLDER / "defaults.py").read_text(encoding="utf-8"))
    imported = [
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module
    ]
    assert not [name for name in imported if name.startswith("commandpilot")]
