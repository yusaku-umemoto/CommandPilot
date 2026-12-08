"""AI の問いに利用者が答えた値を、編集・複製の新しい値として、依頼の文と同じに数える（決定者 2026-12-08。画面で試して見つけた）。

「sample-sw01 を複製して」→ AI が「新しい名前は？」と選択肢で聞く → 選ぶと「依頼の文にありません」と断られていた。
選んだ選択肢・自由に書いた文は数える。問いの文（AI が書いた）・選ばなかった選択肢は数えない。LLM は偽、機器へは触れない。
機器の番号は AI に渡した一覧の番号（1 fw-osaka-01・2 ap-tokyo-01・3 core-sw01・4 core-sw02）。アドレスは 192.0.2.0/24 だけ。
"""

from __future__ import annotations

import pytest

from tests.gui.register_support import RegWorld, act, reply

SW1 = 3


@pytest.fixture
def world(tmp_path):
    made: list[RegWorld] = []

    def make(**options):
        item = RegWorld(tmp_path / f"w{len(made)}", **options)
        made.append(item)
        return item

    yield make
    for item in made:
        item.close()


def ask_then(w: RegWorld, question: dict, second: dict) -> list[str]:
    """1回目は問い、2回目は操作を返す偽の AI。呼ばれた文を返す。"""
    calls: list[str] = []

    def answer(prompt: str):
        calls.append(prompt)
        return reply("ask", questions=[question]) if len(calls) == 1 else reply(actions=[second])

    w.brain.respond["app_action"] = answer
    return calls


NAME_QUESTION = {"text": "複製の新しい名前は core-sw09 にしますか", "choices": ["core-sw03", "core-sw01-copy"], "recommended": 1}


def test_a_name_the_user_picked_from_the_choices_is_used_for_the_copy(world):
    w = world()
    pane = w.pane()
    calls = ask_then(w, NAME_QUESTION, act("duplicate_device", devices=[SW1], new_name="core-sw03"))
    assert w.start(pane, "core-sw01 を複製して")["ok"] is True
    question = w.wait_ask(pane, "ai_question")
    assert w.answer(pane, question, [{"choice": 1}])["ok"] is True
    table = w.wait_ask(pane, "edit_table")
    assert table["problem"] == "" and table["rows"] and table["rows"][0]["error"] == ""
    assert w.device_list().find_device("core-sw03") is None  # ［実行］を押すまで、何も書かない
    assert w.answer(pane, table, {"action": "run", "rows": [table["rows"][0]["index"]], "dest": None})["ok"] is True
    w.finished(pane)
    assert w.device_list().find_device("core-sw03") is not None and len(calls) == 2


def test_a_name_the_user_wrote_freely_is_used_too(world):
    w = world()
    pane = w.pane()
    ask_then(w, NAME_QUESTION, act("duplicate_device", devices=[SW1], new_name="core-sw77"))
    w.start(pane, "core-sw01 を複製して")
    question = w.wait_ask(pane, "ai_question")
    assert w.answer(pane, question, [{"other": "core-sw77"}])["ok"] is True
    table = w.wait_ask(pane, "edit_table")
    assert table["problem"] == "" and table["rows"][0]["error"] == ""


@pytest.mark.parametrize("new_name", ["core-sw01-copy", "core-sw09"])  # 選ばなかった選択肢・問いの文にだけある名前
def test_a_name_only_in_an_unpicked_choice_or_in_the_question_text_is_still_refused(world, new_name):
    w = world()
    pane = w.pane()
    ask_then(w, NAME_QUESTION, act("duplicate_device", devices=[SW1], new_name=new_name))
    w.start(pane, "core-sw01 を複製して")
    question = w.wait_ask(pane, "ai_question")
    assert w.answer(pane, question, [{"choice": 1}])["ok"] is True
    w.finished(pane)
    assert w.asks(pane, "edit_table") == [] and any(f"「{new_name}」は依頼の文にありません" in line for line in w.lines(pane))
    assert w.device_list().find_device(new_name) is None
