"""REQ-64：LLM に届く文は、画面の言葉を直しても今のまま変わらない。

- ``flows/llm_notice_texts.py`` は、直す前の文の写し（``tests/fixtures/req64/llm_notice_texts.json``）と1字も違わない
- 偽の LLM と偽の端末で調査を動かし、断られた知らせ・LLM に渡さなかったときの調査メモが、今の文のままであること
- 画面の分類名・フラグ名（新しい言葉）が、LLM への入力に入っていないこと
- 判定役・部品の指示文のコードが、分類名・フラグ名の定義を読んでいないこと
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from commandpilot.flows import llm_notice_texts
from commandpilot.flows import progress as pg
from commandpilot.safety.classify import CATEGORY_LABELS, MARK_LABELS, Category, Mark
from commandpilot.safety.gate import llm_flag, reasons
from tests.flows.investigate_support import Brain, flow_profile, make_flow_world, plan, sent_commands, sufficient

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((ROOT / "tests" / "fixtures" / "req64" / "llm_notice_texts.json").read_text(encoding="utf-8"))

BASE = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}}


def scripts(**more) -> dict:
    return {**BASE, **more}


@pytest.fixture
def worlds(tmp_path):
    made = []

    def make(**kw):
        world = make_flow_world(tmp_path / f"w{len(made)}", **kw)
        made.append(world)
        return world

    yield make
    for world in made:
        world.device.close()


def all_prompts(w) -> str:
    return "\n".join(content for _part, sources in w.brain.calls for content in sources.values())


# ---- 写しが今の文と1字も違わない ----


def test_the_refusal_texts_match_the_copy_made_before_the_change():
    assert set(llm_notice_texts.REFUSAL_TEXTS) == set(FIXTURE["refusal"])
    for code, texts in FIXTURE["refusal"].items():
        assert llm_notice_texts.REFUSAL_TEXTS[code] == (texts["title"], texts["explanation"]), code


def test_the_withheld_texts_match_the_copy_made_before_the_change():
    assert llm_notice_texts.WITHHELD_TEXTS == FIXTURE["withheld"]


def test_every_gate_reason_and_withheld_code_has_a_copy():
    assert set(reasons.REASONS) <= set(llm_notice_texts.REFUSAL_TEXTS)
    assert {llm_flag.SECRET_FILE, llm_flag.PASSWORD_SCREEN, llm_flag.NO_FOLDER_PERMISSION, llm_flag.ADHOC_CONNECTION} == set(llm_notice_texts.WITHHELD_TEXTS)


# ---- 調査の流れ：LLM に届く文は今のまま、画面と作業記録は新しい文 ----


def test_a_refused_command_gives_the_next_step_the_old_wording_and_the_step_record_the_new_one(worlds):
    brain = Brain(plans=[plan("tail -f /var/log/messages"), plan("tail -n 200 /var/log/messages"), sufficient()])
    w = worlds(brain=brain, scripts=scripts(**{"tail -n 200 /var/log/messages": {"output": "m\r\n"}}))
    outcome = w.run()
    old_title, old_explanation = FIXTURE["refusal"]["never_ends"]["title"], FIXTURE["refusal"]["never_ends"]["explanation"]
    notice = brain.of("next_step")[1]["前の案への知らせ"]
    assert f"送ろうとしたコマンドは断られました（送っていません）：{old_title}。{old_explanation}" in notice
    refused = [step for step in outcome.steps if step.sent == pg.REFUSED]
    assert [step.reason for step in refused] == [reasons.REASONS["never_ends"].title]  # 画面に出る1手の記録は、画面の表（新しい文）から取る
    assert "tail -f /var/log/messages" not in sent_commands(w.device)


def test_a_withheld_output_note_keeps_the_old_wording_in_the_memo_and_the_record_uses_the_screen_text(worlds):
    brain = Brain(plans=[plan("cat /etc/shadow"), sufficient()])
    w = worlds(brain=brain, scripts=scripts(**{"cat /etc/shadow": {"output": "root:$6$abcdefghij$verylonghashvalue:19000:0:99999:7:::\r\n"}}))
    w.run()
    old = FIXTURE["withheld"][llm_flag.SECRET_FILE]
    memo = brain.of("next_step")[1]["調査メモ"]
    assert old in memo and "verylonghashvalue" not in all_prompts(w)
    recorded = w.of("output_withheld")[0]["reasons"]
    assert recorded == [llm_flag._TEXTS[llm_flag.SECRET_FILE]]  # 作業記録は、画面の文（新しい文）


def test_a_base_info_withheld_note_keeps_the_old_wording(worlds):
    brain = Brain(plans=[sufficient()])
    w = worlds(brain=brain, profile=flow_profile(base_info=("cat /etc/shadow",)), scripts={"cat /etc/shadow": {"output": "root:$6$abc$hashvaluehere:1:::\r\n"}})
    w.run()
    memo = brain.of("next_step")[0]["調査メモ"]
    assert f"（LLM に渡さない出力のため入れていません：{FIXTURE['withheld'][llm_flag.SECRET_FILE]}）" in memo


def test_the_new_category_and_flag_names_never_reach_the_llm(worlds):
    brain = Brain(plans=[plan("tail -f /var/log/messages"), plan("cat /etc/shadow"), plan("df -h"), sufficient()])
    w = worlds(brain=brain, scripts=scripts(**{"cat /etc/shadow": {"output": "root:x\r\n"}, "df -h": {"output": "Filesystem\r\n"}}))
    w.run()
    prompts = all_prompts(w)
    assert CATEGORY_LABELS[Category.UNKNOWN] == "分類不明"
    assert CATEGORY_LABELS[Category.READ] == "参照系" and MARK_LABELS[Mark.HEAVY_READ] == "高負荷の参照系"  # REQ-82：「読み取り」を「参照系」に揃えた
    for label in (CATEGORY_LABELS[Category.UNKNOWN], CATEGORY_LABELS[Category.READ], MARK_LABELS[Mark.EXTERNAL_SEND], MARK_LABELS[Mark.HEAVY_READ], MARK_LABELS[Mark.NEVER_ENDS]):  # 画面の言葉に変えた名前
        assert label not in prompts, label


# ---- LLM への指示文のコードは、分類名・フラグ名の定義を読まない ----


@pytest.mark.parametrize("path", ["src/commandpilot/flows/read_judge_port.py", *sorted(str(p.relative_to(ROOT)) for p in (ROOT / "src/commandpilot/parts").rglob("*.py")), *sorted(str(p.relative_to(ROOT)) for p in (ROOT / "src/commandpilot/fragments").rglob("*.py"))])
def test_the_llm_side_code_does_not_read_the_screen_labels(path):
    source = (ROOT / path).read_text(encoding="utf-8")
    assert not re.search(r"CATEGORY_LABELS|MARK_LABELS|\.label\b", source), path
