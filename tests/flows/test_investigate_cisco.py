"""調査の流れ：機種 cisco-ios の機器（REQ-48）。基本情報・次の一手への機種の受け渡し・エラーの形・判定役。

偽の端末（機器）＋偽の LLM だけを使う（本物の機器・LLM・外のネットワークには接続しない）。値はすべて架空（アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.profiles.loader import load_profile
from tests.flows.investigate_support import Brain, flow_profile, make_flow_world, plan, sent_commands, sufficient
from tests.safety.gate.support import FakeHuman

PROMPT = "R1# "
BASE_COMMANDS = ("terminal length 0", "show version")  # REQ-77：機器を見分ける情報だけ
BASE_SCRIPTS = {
    "terminal length 0": {"output": ""},
    "show version": {"output": "Cisco IOS Software, Version 15.9(3)M\r\nR1 uptime is 3 days\r\n"},
    "show ip interface brief": {"output": "Interface IP-Address Status\r\nGigabitEthernet0/1 192.0.2.1 up\r\n"},
    "show clock": {"output": "10:00:00.000 UTC Wed Nov 18 2026\r\n"},
}
INVALID = "% Invalid input detected at '^' marker.\r\n"


@pytest.fixture
def worlds(tmp_path):
    made = []

    def make(*, platform: str = "cisco-ios", **kw):
        sub = tmp_path / f"w{len(made)}"
        if platform == "cisco-ios":
            kw.setdefault("prompt", PROMPT)
            kw.setdefault("hostname", "R1.example.net")
            kw.setdefault("profile", load_profile("cisco-ios"))
            kw["scripts"] = {**BASE_SCRIPTS, **(kw.get("scripts") or {})}
        world = make_flow_world(sub, platform=platform, **kw)
        made.append(world)
        return world

    yield make
    for world in made:
        world.device.close()


def test_the_base_info_commands_are_sent_in_order_without_a_marker_and_go_into_the_memo(worlds):
    w = worlds(brain=Brain(plans=[sufficient(1, 2)]))
    outcome = w.run()
    assert outcome.exit_code == 0 and outcome.end_kind == flow.END_COMPLETED
    assert w.device.link.lines == list(BASE_COMMANDS)  # 目印（printf …）は付かない
    assert sent_commands(w.device) == list(BASE_COMMANDS)
    (row,) = w.of("device_info_collected")
    assert [item["key"] for item in row["items"]] == list(BASE_COMMANDS)
    memo = w.brain.of("next_step")[0]["調査メモ"]
    assert "Cisco IOS Software, Version 15.9(3)M" in memo and "GigabitEthernet0/1" not in memo  # IP の一覧は、依頼に要るときに次の一手が出す（REQ-77）


def test_the_base_info_commands_need_no_approval_and_no_judge(worlds):
    w = worlds(brain=Brain(plans=[sufficient(1, 2)]))
    w.run()
    assert w.human.approvals_asked == 0
    assert "read_judge" not in w.brain.parts()


def test_the_next_step_gets_the_cisco_ios_os_kind_and_a_linux_device_gets_linux(worlds):
    w = worlds(brain=Brain(plans=[plan("show logging"), sufficient(1, 2)]), scripts={"show logging": {"output": "Syslog logging: enabled\r\n"}})
    w.run()
    blocks = w.brain.of("next_step")
    assert [b["機種"] for b in blocks] == ["cisco-ios", "cisco-ios"]
    linux = worlds(platform="linux", brain=Brain(plans=[sufficient(1, 2)]), scripts={"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux\r\n"}})
    linux.run()
    assert [b["機種"] for b in linux.brain.of("next_step")] == ["linux", "linux"]  # 事実が無いうちの1周目の「十分」は断られる（REQ-56）


def test_a_sufficient_with_no_facts_is_refused_once_on_a_cisco_device_and_the_next_command_gives_the_evidence(worlds):
    """REQ-56：基本情報（機器を見分ける情報だけ。REQ-77）の出力からは事実が0件。1周目の「十分」は断られ、確かめのコマンドで事実が入る。"""
    brain = Brain(plans=[sufficient(1, 2), plan("show interfaces Vlan20"), sufficient(1, 2)])
    w = worlds(brain=brain, scripts={"show interfaces Vlan20": {"output": "Vlan20 is administratively down, line protocol is down\r\n"}})
    outcome = w.run()
    notices = [block.get("前の案への知らせ", "") for block in brain.of("next_step")]
    assert len(notices) == 3 and "調査メモに番号付きの事実がまだありません" in notices[1] and "調査メモに番号付きの事実がまだありません" not in notices[2]
    assert sent_commands(w.device) == [*BASE_COMMANDS, "show interfaces Vlan20"]
    assert outcome.exit_code == 0 and outcome.stop_reason == flow.STOP_SUFFICIENT and outcome.rounds == 3
    assert [item.command for item in outcome.report.evidence] == ["show interfaces Vlan20"]
    assert len(w.of("sufficient_refused")) == 1


def test_an_error_form_in_a_proposed_command_is_unexpected_and_the_notice_to_the_next_step_says_so(worlds):
    brain = Brain(plans=[plan("show foo", "show clock"), sufficient(1, 2)])
    w = worlds(brain=brain, scripts={"show foo": {"output": f"{INVALID}"}})
    outcome = w.run()
    assert sent_commands(w.device) == [*BASE_COMMANDS, "show foo"]  # 残りの案は送らない
    notice = brain.of("next_step")[1]["前の案への知らせ"]
    assert "想定外" in notice and "show clock" in notice
    assert outcome.exit_code == 0 and outcome.end_kind == flow.END_COMPLETED  # 調べるコマンドの失敗では 1 にしない（決定者の決定 2026-11-19）
    unexpected = [step for step in outcome.steps if step.result == pg.RESULT_UNEXPECTED]
    assert [step.command for step in unexpected] == ["show foo"]
    assert "read_output" in brain.parts()  # 出力は読む


def test_an_error_form_in_a_base_info_command_goes_into_the_things_not_known(worlds):
    w = worlds(brain=Brain(plans=[sufficient(1, 2)]), scripts={"terminal length 0": {"output": INVALID}})
    outcome = w.run()
    assert outcome.exit_code == 4 and outcome.end_kind == flow.END_INCOMPLETE  # 基本情報が1つ取れなかった（未実施が残った）。異常の 1 にはしない（2026-11-19）
    assert any("terminal length 0" in text for text in outcome.report.unknowns)
    memo = w.brain.of("next_step")[0]["調査メモ"]
    assert "show version" in memo and "Version 15.9(3)M" in memo


def test_a_command_outside_the_list_is_judged_with_cisco_ios_and_a_read_answer_is_sent_without_asking(worlds):
    brain = Brain(plans=[plan("dir flash:"), sufficient(1, 2)], judge={"dir flash:": "read"})
    w = worlds(brain=brain, scripts={"dir flash:": {"output": "Directory of flash:/\r\n"}})
    w.run()
    judged = brain.of("read_judge")
    assert judged == [{"コマンド": "dir flash:", "機種": "cisco-ios"}]
    assert sent_commands(w.device)[-1] == "dir flash:" and w.human.approvals_asked == 0
    (row,) = w.of("read_judged")
    assert row["command"] == "dir flash:" and row["verdict"] == "read" and row["part_version"] == "2"


def test_a_command_the_judge_does_not_call_a_read_asks_for_approval_in_the_semi_auto_stage(worlds):
    brain = Brain(plans=[plan("dir flash:"), sufficient(1, 2)], judge={"dir flash:": "unknown"})
    w = worlds(brain=brain, human=FakeHuman(approval=None), scripts={"dir flash:": {"output": "x\r\n"}})
    w.run()
    assert brain.of("read_judge") == [{"コマンド": "dir flash:", "機種": "cisco-ios"}]
    assert "dir flash:" not in sent_commands(w.device)


def test_the_same_flow_with_a_one_line_profile_works_for_the_cisco_list(worlds):
    w = worlds(brain=Brain(plans=[sufficient(1, 2)]), profile=flow_profile(base_info=("show clock",), name="cisco-ios"))
    outcome = w.run()
    assert outcome.exit_code == 0 and sent_commands(w.device) == ["show clock"]
