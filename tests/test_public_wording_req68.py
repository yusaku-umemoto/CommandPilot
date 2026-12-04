"""REQ-68：画面・CLI の説明・README に、まだ無い「変更の流れ（機器の設定を変える AI）」を約束する文が残っていない（静的なテスト）。

今できるのは調べるだけ。「設定変更」「変更の流れ」「変更作業」などの語が、画面の文（index.html・terminal.js・画面の Python）・CLI のヘルプの出力・
README・pyproject.toml の説明に無いことを確かめる。アプリ自身の設定を変える意味の「設定を変更」「設定を変える」は対象にしない。
"""

from __future__ import annotations

import argparse
import tomllib
from pathlib import Path

import commandpilot
from commandpilot.cli.main import _build_parser
from commandpilot.gui.bridge import STAGE_CHOICES

ROOT = Path(__file__).resolve().parent.parent
GUI = ROOT / "src" / "commandpilot" / "gui"

# 機器の設定を変える流れ（まだ無い）を約束する語。小文字にして探す
PROMISE_WORDS = ("設定変更", "変更の流れ", "変更作業", "変更フロー", "configuration change", "configuration-change", "config change flow")


def _hits(text: str) -> list[str]:
    lowered = text.lower()
    return [word for word in PROMISE_WORDS if word.lower() in lowered]


def _help_texts(parser: argparse.ArgumentParser) -> list[str]:
    texts = [parser.format_help()]
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                texts.extend(_help_texts(child))
    return texts


def test_the_screen_files_do_not_promise_a_change_flow():
    files = [GUI / "static" / "index.html", GUI / "static" / "terminal.js", *sorted(GUI.glob("*.py"))]
    found = {str(path.relative_to(ROOT)): _hits(path.read_text(encoding="utf-8")) for path in files}
    assert {name: words for name, words in found.items() if words} == {}


def test_the_cli_help_does_not_promise_a_change_flow():
    help_text = "\n".join(_help_texts(_build_parser()))
    assert "commandpilot-cli" in help_text
    assert _hits(help_text) == []


def test_the_readme_and_the_package_descriptions_do_not_promise_a_change_flow():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert _hits(pyproject["project"]["description"]) == []
    for path in [ROOT / "README.md", ROOT / "README.ja.md", *sorted((ROOT / "guide").rglob("*.md"))]:
        assert _hits(path.read_text(encoding="utf-8")) == [], path
    assert _hits(commandpilot.__doc__ or "") == []


def test_the_approval_stage_texts_match_what_the_product_does_now():
    """承認モード「自動」の説明は、「今の AI は調べるだけ」と「それでも変更と分類されたコマンドは承認なしで送られる」の両方を言う。"""
    by_value = {stage["value"]: stage["description"] for stage in STAGE_CHOICES}
    auto = by_value["auto"]
    assert "調べるだけ" in auto and "承認なしで送信" in auto and "変更と分類された" in auto
    assert _hits(" ".join(by_value.values())) == []
