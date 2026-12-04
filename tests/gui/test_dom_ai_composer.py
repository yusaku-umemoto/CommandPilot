"""送信した依頼文を入力欄に残さないこと（dom_scenarios/ai_composer.js）。窓は開かない。"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.gui.test_dom_behavior import NODE, assert_scenario_check_fails, run_scenario

pytestmark = pytest.mark.skipif(NODE is None, reason="node が無い")
NAME = "ai_composer"


def test_the_sent_ask_is_cleared_and_an_empty_ask_cannot_be_sent():
    assert run_scenario(NAME) == {"ok": True}


@pytest.mark.parametrize(
    ("line", "broken"),
    [
        ("if (ai.draft.startsWith(sent)) ai.draft", "if (false) ai.draft"),
        ("$('ai-start').disabled = ai.draft.trim() === '' ||", "$('ai-start').disabled ="),
    ],
)
def test_breaking_a_rule_is_noticed(tmp_path: Path, line: str, broken: str):
    assert_scenario_check_fails(NAME, tmp_path, line, broken)
