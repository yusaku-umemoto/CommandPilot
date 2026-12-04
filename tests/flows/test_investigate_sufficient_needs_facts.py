"""調査の流れ（REQ-56）：調査メモに事実が1つも無いうちの「十分」は、1回だけ断って確かめのコマンドを打たせる。

偽の端末（機器）＋偽の LLM だけを使う。値はすべて架空（アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows.human import CONTINUE_ROUND_LIMIT, ContinueQuestion
from tests.flows.investigate_support import Brain, flow_profile, make_flow_world, plan, sent_commands, sufficient
from tests.safety.gate.support import FakeHuman

SCRIPTS = {
    "hostname": {"output": "web01\r\n"},
    "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"},
    "df -h": {"output": "/dev/sda1 20G 19G 1G 95% /\r\n"},
    "uptime": {"output": " 10:00:00 up 3 days\r\n"},
}
NOTICE_HEAD = "調査メモに番号付きの事実がまだありません。基本情報で見えたことを確かめるコマンドを打ってから判断してください"
NOTICE_TAIL = "（報告の根拠は、調査メモの事実からしか引けません）"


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


def notices(world) -> list[str]:
    return [block.get("前の案への知らせ", "") for block in world.brain.of("next_step")]


def test_a_sufficient_with_no_facts_is_refused_once_then_the_command_makes_a_fact_and_the_report_cites_it(worlds):
    brain = Brain(plans=[sufficient(1), plan("df -h"), sufficient(1)])
    w = worlds(brain=brain, scripts=SCRIPTS)
    outcome = w.run()
    assert len(brain.of("next_step")) == 3
    first, second, third = notices(w)
    assert NOTICE_HEAD not in first
    assert NOTICE_HEAD in second and NOTICE_TAIL in second
    assert NOTICE_HEAD not in third
    assert sent_commands(w.device) == ["hostname", "uname -a", "df -h"]
    assert outcome.exit_code == 0 and outcome.stop_reason == flow.STOP_SUFFICIENT and outcome.rounds == 3
    assert outcome.report is not None and [item.command for item in outcome.report.evidence] == ["df -h"]
    refused = w.of("sufficient_refused")
    assert len(refused) == 1 and refused[0]["reason"] == "no_facts" and refused[0]["round"] == 1


def test_a_second_sufficient_with_still_no_facts_is_accepted(worlds):
    brain = Brain(plans=[sufficient(1), sufficient(1, 2)])
    w = worlds(brain=brain, scripts=SCRIPTS)
    outcome = w.run()
    assert len(brain.of("next_step")) == 2  # 3回目は呼ばれない
    assert NOTICE_HEAD in notices(w)[1]
    assert sent_commands(w.device) == ["hostname", "uname -a"]
    assert outcome.exit_code == 0 and outcome.stop_reason == flow.STOP_SUFFICIENT and outcome.rounds == 2
    assert len(outcome.condition_ids) == 2  # 受け付けた周の番号（1・2）を使う。断った周の番号は覚えない
    assert len(w.of("sufficient_refused")) == 1
    assert outcome.report is not None


def test_a_sufficient_after_a_fact_is_accepted_at_once(worlds):
    brain = Brain(plans=[plan("df -h"), sufficient(1)])
    w = worlds(brain=brain, scripts=SCRIPTS)
    outcome = w.run()
    assert len(brain.of("next_step")) == 2
    assert all(NOTICE_HEAD not in text for text in notices(w))
    assert w.of("sufficient_refused") == []
    assert outcome.exit_code == 0 and outcome.stop_reason == flow.STOP_SUFFICIENT and outcome.rounds == 2


def test_the_refusal_notice_is_given_once_and_the_next_round_gets_only_its_own_notice(worlds):
    # 「十分」の答えには、案から外した理由は付かない（コマンドを出さないため）。断った周の知らせは、次の周の1回だけ。その次の周は、その周の知らせだけになる
    brain = Brain(plans=[sufficient(1), plan("df -h\nuptime", "df -h"), sufficient(1)])
    w = worlds(brain=brain, scripts=SCRIPTS)
    outcome = w.run()
    first, second, third = notices(w)
    assert NOTICE_HEAD in second and first == ""
    assert NOTICE_HEAD not in third and "改行" in third  # 外した理由（改行を含む案）は、その周の知らせとして返る
    assert outcome.rounds == 3 and sent_commands(w.device) == ["hostname", "uname -a", "df -h"]


def test_a_refused_round_counts_toward_the_round_limit(worlds):
    brain = Brain(plans=[sufficient(1), plan("df -h"), plan("uptime")])
    human = FakeHuman()
    w = worlds(brain=brain, human=human, profile=flow_profile(max_rounds=2), scripts=SCRIPTS)
    outcome = w.run()
    assert [q.kind for q in human.of_type(ContinueQuestion)] == [CONTINUE_ROUND_LIMIT]  # 断った周も1周に数える
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_ROUND_LIMIT and outcome.rounds == 2
    assert sent_commands(w.device) == ["hostname", "uname -a", "df -h"]


def test_a_refused_round_does_not_count_as_a_round_without_new_facts(worlds):
    # 断った周のあとに、事実が出ない周（df -h から事実が出ない）が1回だけなら、「2周続けて新しい事実が出ない」の問いは出ない。
    # 断った周を「事実が出ない周」に数えると、2周目で2周続いたことになって問いが出る
    brain = Brain(plans=[sufficient(1), plan("df -h"), sufficient(1)], facts={"df -h": []})
    human = FakeHuman()
    w = worlds(brain=brain, human=human, scripts=SCRIPTS)
    outcome = w.run()
    assert human.of_type(ContinueQuestion) == []
    assert outcome.exit_code == 0 and outcome.stop_reason == flow.STOP_SUFFICIENT and outcome.rounds == 3
    assert len(brain.of("next_step")) == 3 and len(w.of("sufficient_refused")) == 1  # 事実は0件のまま、断るのは1回だけなので3周目の「十分」は受け付ける
