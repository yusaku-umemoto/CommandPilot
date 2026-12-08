"""画面の JavaScript と Python の、AI の質問のカードのまわりの静的な確かめ（REQ-73）。

新しいコードに innerHTML・autofocus・focus() が無いこと。答えを送る口は今の1か所のまま。AI の質問の答えに照合値や「常に承認」を混ぜないこと。
"""

from __future__ import annotations

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "src" / "commandpilot" / "gui" / "static"
GUI = STATIC.parent
SOURCE = (STATIC / "terminal.js").read_text(encoding="utf-8")
START = "  // ---- AI の質問のカード（REQ-73。ADR-0038）"
END = "  const renderAiAsk = tab => {"


def card_source() -> str:
    """AI の質問のカードを作る部分（terminal.js のこの範囲だけが、この依頼で足したコード）。"""
    start = SOURCE.index(START)
    end = SOURCE.index(END, start)
    assert end > start
    return SOURCE[start:end]


def code_only(text: str) -> str:
    """行末のコメント（// 以降）を除いた中身。説明の文に出てくる語で、確かめが外れないようにする。"""
    return "\n".join(re.sub(r"//.*$", "", line) for line in text.splitlines())


def test_the_new_card_code_never_uses_innerhtml_autofocus_or_focus_calls():
    body = code_only(card_source())
    assert "innerHTML" not in body and "outerHTML" not in body and "insertAdjacentHTML" not in body
    assert "autofocus" not in body and ".focus(" not in body and "select(" not in body
    assert "aiEl(" in body  # 文字は textContent を使う部品（aiEl）で入れる


def test_the_render_function_for_asks_does_not_use_innerhtml_or_focus_either():
    start = SOURCE.index(END)
    end = SOURCE.index("  // ---- 報告", start)
    body = code_only(SOURCE[start:end])
    assert "innerHTML" not in body and "autofocus" not in body and ".focus(" not in body


def test_the_answer_is_still_sent_from_exactly_one_place_and_the_card_uses_it():
    assert SOURCE.count("api().ai_answer(") == 1
    assert "answerAi(tab, a, aiQuestionAnswerValue(a))" in card_source()
    # 承認の照合値は承認のときだけ付く（AI の質問の答えには付けない）
    # （REQ-97：照合値は aiAnswerBinding が決める。承認は binding_hash、LLM に送る内容の確認は［送る］だけ binding、AI の質問を含むほかの問いには付けない）
    binding = SOURCE[SOURCE.index("const aiAnswerBinding = (ask, value) =>"): SOURCE.index("const answerAi = async")]
    assert "if (ask.kind === 'approval') return ask.binding_hash;" in binding and "ai_question" not in binding and "return null;" in binding


def test_the_card_never_touches_the_always_approve_or_the_binding_hash():
    body = code_only(card_source())
    assert "binding_hash" not in body and "approve_always" not in body and "startAlways" not in body and "ai_always_plan" not in body


def test_the_card_only_acts_on_trusted_events():
    body = card_source()
    assert body.count("event.isTrusted") >= 4  # 選択肢・その他・書く欄・［答える］


def test_the_python_side_does_not_put_the_question_text_into_html():
    for name in ("ai_asker.py", "ai_view.py"):
        text = (GUI / name).read_text(encoding="utf-8")
        assert "innerHTML" not in text and "<script" not in text
