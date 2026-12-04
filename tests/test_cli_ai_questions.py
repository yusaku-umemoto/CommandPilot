"""CLI の AI の質問（REQ-73。ADR-0038 決定4）：端末では問いと番号つきの選択肢を出して番号か文字で答えを受け、端末でないときは聞かずに止めて問いを結果に入れる。

端末の入力・出力は偽の入れ物（StringIO・FakeTty）。LLM は偽の接続だけ。値はすべて架空。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from commandpilot.cli.ask_tty import TtyHuman
from commandpilot.cli.main import main
from commandpilot.flows.human import ASK_BEFORE, ASK_DURING, AiAnswer, AiQuestionSet, AskedQuestion
from commandpilot.settings.paths import ENV_DATA
from tests.flows.helpers import ASK as LOGS_ASK
from tests.flows.helpers import LOG_0930, LOG_1000, blocks_of, brain, dump, part_of
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.test_cli_flow_investigate import investigate, rigs, make_rig  # noqa: F401  (rigs は fixture)

QUESTION = AskedQuestion("どの時間帯のログを見ますか？", ("今朝", "昨晩", "先週"), 2)
SECOND = AskedQuestion("範囲は？", ("この機器だけ", "全部"), None)


def asked(*questions: AskedQuestion, phase: str = ASK_BEFORE, number: int = 1) -> AiQuestionSet:
    return AiQuestionSet(phase, number, questions or (QUESTION,))


def tty(typed: str) -> tuple[TtyHuman, io.StringIO]:
    err = io.StringIO()
    return TtyHuman(io.StringIO(typed), err), err


# --- 端末で答える ---


def test_the_tty_shows_the_question_with_numbered_choices_the_recommendation_and_the_other_choice():
    human, err = tty("2\n")
    assert human.ask_ai_questions(asked()) == (AiAnswer(choice=2),)
    text = err.getvalue()
    assert "AI からの質問（調べる前。1回目）" in text and "問い1：どの時間帯のログを見ますか？" in text
    assert "1. 今朝" in text and "2. 昨晩（おすすめ）" in text and "3. 先週" in text and "4. その他（自由に書く）" in text
    assert "番号以外の文字を入力すると、その文が「その他」の答えになります" in text


def test_the_tty_labels_the_phase_for_the_middle_of_the_investigation():
    human, err = tty("1\n")
    human.ask_ai_questions(asked(phase=ASK_DURING, number=2))
    assert "AI からの質問（調べている途中。2回目）" in err.getvalue()


def test_a_number_in_range_is_the_chosen_number():
    for typed, number in (("1\n", 1), ("3\n", 3), (" 2 \n", 2)):
        human, _ = tty(typed)
        assert human.ask_ai_questions(asked()) == (AiAnswer(choice=number),)


def test_a_text_that_is_not_a_number_is_the_other_answer():
    human, _ = tty("先々週の火曜日\n")
    assert human.ask_ai_questions(asked()) == (AiAnswer(other="先々週の火曜日"),)


def test_a_full_width_digit_is_text_not_a_number():
    human, _ = tty("２\n")
    assert human.ask_ai_questions(asked()) == (AiAnswer(other="２"),)


def test_typing_the_number_of_the_other_choice_asks_for_the_free_text():
    human, err = tty("4\n先々週の火曜日\n")
    assert human.ask_ai_questions(asked()) == (AiAnswer(other="先々週の火曜日"),)
    assert "その他の答え（自由に書いてください）" in err.getvalue()


def test_an_out_of_range_number_an_empty_line_and_a_control_character_ask_again():
    for typed in ("9\n2\n", "0\n2\n", "\n2\n", "\x07\n2\n", "\x1b[31m\n2\n"):
        human, err = tty(typed)
        assert human.ask_ai_questions(asked()) == (AiAnswer(choice=2),), repr(typed)
        assert "もう一度入力してください" in err.getvalue()


def test_a_too_long_text_asks_again():
    human, _ = tty("あ" * 501 + "\n1\n")
    assert human.ask_ai_questions(asked()) == (AiAnswer(choice=1),)
    human, _ = tty("あ" * 500 + "\n")
    assert human.ask_ai_questions(asked()) == (AiAnswer(other="あ" * 500),)


def test_after_three_failed_tries_it_is_no_answer():
    human, _ = tty("9\n\n0\n1\n")  # 3回聞き直しても決まらない（4つ目の入力は読まない）
    assert human.ask_ai_questions(asked()) is None


def test_the_end_of_input_is_no_answer_at_once():
    human, _ = tty("")
    assert human.ask_ai_questions(asked()) is None
    human, _ = tty("1\n")  # 2つ目の問いの前で入力が終わる
    assert human.ask_ai_questions(asked(QUESTION, SECOND)) is None


def test_several_questions_are_asked_one_by_one_and_all_answers_are_returned():
    human, err = tty("1\nこの機器と隣\n")
    assert human.ask_ai_questions(asked(QUESTION, SECOND)) == (AiAnswer(choice=1), AiAnswer(other="この機器と隣"))
    assert "問い1：どの時間帯のログを見ますか？" in err.getvalue() and "問い2：範囲は？" in err.getvalue()


def test_the_display_fixes_invisible_characters():
    human, err = tty("1\n")
    human.ask_ai_questions(asked(AskedQuestion("色\x1b[31m付き", ("A\u202eB", "C"), None)))
    text = err.getvalue()
    assert "\x1b" not in text and "\u202e" not in text


# --- 端末でない：聞かずに止めて、問いを結果に入れる ---


def asks_intake_at_first(prompt: str):
    return None


def device_brain() -> Brain:
    def intake(prompt: str) -> dict:
        sources = blocks_of(prompt)
        if "利用者の答え" in sources:
            return {"purpose": "502 の原因を調べる", "conditions": ["昨晩の 502 の原因が分かる"], "kind": "investigate", "questions": []}
        return {"purpose": "", "conditions": [], "kind": "investigate", "questions": [{"text": QUESTION.text, "choices": list(QUESTION.choices), "recommended": 2}]}

    return Brain(plans=[plan("ss -tlnp"), sufficient(1)], respond={"intake": intake})


def test_flow_investigate_without_a_tty_stops_with_3_and_puts_the_question_in_the_json(rigs, tmp_path):
    rig = rigs(tmp_path, brain=device_brain())
    code, out, err = rig.run(investigate("--json"))
    assert code == 3
    data = json.loads(out)
    result = data["result"]
    assert result["ai_questions"] == [{"text": QUESTION.text, "choices": list(QUESTION.choices), "recommended": 2}]
    assert result["ai_question_phase"] == "before" and result["stop_reason"] == "ai_question" and result["end_kind"] == "needs_human"
    assert "AI が質問しましたが、答えを得られませんでした" in err and "1. 今朝" in err and "その他（自由に書く）" in err
    assert rig.sent_lines() == []  # 機器へは何も送っていない


def test_flow_investigate_human_text_lists_the_question_on_the_error_stream(rigs, tmp_path):
    rig = rigs(tmp_path, brain=device_brain())
    code, out, err = rig.run(investigate())
    assert code == 3 and "【結論】" in out and "答えを得られなかったため調べていません" in out
    assert "AI の質問に答えを得られなかったため止めました（終了コード 3）" in err


def test_flow_investigate_with_a_tty_asks_on_the_terminal_and_goes_on_with_the_typed_answer(rigs, tmp_path):
    rig = rigs(tmp_path, brain=device_brain(), scripts={"ss -tlnp": {"output": "LISTEN 0 511 0.0.0.0:80\r\n"}})
    code, out, err = rig.run(investigate("--json"), tty=True, typed="2\n")
    assert code == 0, err
    assert json.loads(out)["result"]["conditions"][0]["text"] == "昨晩の 502 の原因が分かる"
    assert "AI からの質問（調べる前。1回目）" in err and "2. 昨晩（おすすめ）" in err
    assert "ai_questions" not in json.loads(out)["result"]  # 答えを得られたので、待っていた問いは無い
    assert "【進み具合】AI が質問しました" in err or "AI が質問しました" in err


def test_flow_investigate_with_a_tty_and_no_typed_answer_stops_with_3(rigs, tmp_path):
    rig = rigs(tmp_path, brain=device_brain())
    code, out, err = rig.run(investigate("--json"), tty=True, typed="")
    assert code == 3 and json.loads(out)["result"]["ai_questions"]


# --- ログだけの調査 ---


def logs_run(argv: list[str], root: Path, *, human=None):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, environ={ENV_DATA: str(root)}, stdout=out, stderr=err, human=human)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def logs_server(llm_server):
    from tests.test_cli_logs_investigate import write_profile

    def respond(prompt: str) -> str:
        if part_of(prompt) != "intake":
            return brain(prompt)
        sources = blocks_of(prompt)
        if "利用者の答え" in sources:
            return dump({"purpose": "502 の原因を調べる", "conditions": ["昨晩の 502 の原因が分かる"], "kind": "investigate", "questions": []})
        return dump({"purpose": "", "conditions": [], "kind": "investigate",
                     "questions": [{"text": QUESTION.text, "choices": list(QUESTION.choices), "recommended": 2}]})

    llm_server.respond_with(respond)
    return llm_server, write_profile


def logs_argv() -> list[str]:
    return ["logs", "investigate", str(LOG_1000), str(LOG_0930), "--ask", LOGS_ASK, "--profile", "default", "--confirm", "--json"]


def test_logs_investigate_without_a_tty_stops_with_3_and_puts_the_question_in_the_json(tmp_path, logs_server):
    server, write_profile = logs_server
    root = tmp_path / "root"
    write_profile(root, server)
    code, out, err = logs_run(logs_argv(), root)
    assert code == 3
    result = json.loads(out)["result"]
    assert result["ai_questions"] == [{"text": QUESTION.text, "choices": list(QUESTION.choices), "recommended": 2}]
    assert "AI が質問しましたが、答えを得られませんでした" in err and "AI の質問に答えを得られなかったため、ログを読まずに止めました（終了コード 3）" in err


def test_logs_investigate_with_a_tty_asks_and_goes_on_with_the_typed_answer(tmp_path, logs_server):
    server, write_profile = logs_server
    root = tmp_path / "root"
    write_profile(root, server)
    human, asked_err = tty("2\n")
    code, out, err = logs_run(logs_argv(), root, human=human)
    assert code == 0, err
    result = json.loads(out)["result"]
    assert "ai_questions" not in result and result["criteria_results"][0]["text"] == "昨晩の 502 の原因が分かる"
    assert "2. 昨晩（おすすめ）" in asked_err.getvalue()
