"""`command -v 名前`・`command -V 名前`（コマンドの場所を調べるだけ）は読み取り。後ろにコマンドを付けて動かす形は「わからない」のまま（決定者の決定 2026-11-19）。値はすべて架空。"""

from __future__ import annotations

import pytest

from tests.safety.classify.support import R, U, run


@pytest.mark.parametrize("line", ["command -v billing-app", "command -V ls", "command -v ls cat", "command -pv ls"])
def test_command_lookup_is_read(line: str) -> None:
    assert run(line).category == R


@pytest.mark.parametrize("line", ["command reboot", "command -p reboot", "command rm -rf /", "command", "command -v", "command -x ls"])
def test_command_that_runs_something_stays_unknown(line: str) -> None:
    assert run(line).category == U
