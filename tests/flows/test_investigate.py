"""調査の流れ（REQ-38。flows/investigate.py）：止める条件・1手の結果の扱い・LLM に渡す出力・基本情報・作業記録・終了コード。

偽の端末（機器）＋偽の LLM だけを使う（本物の機器・LLM・外のネットワークには接続しない）。値はすべて架空。
"""

from __future__ import annotations

import threading

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.flows.human import (
    CONTINUE_ALL_DUPLICATE,
    CONTINUE_NO_NEW_FACTS,
    CONTINUE_REPLAN_AGAIN,
    CONTINUE_ROUND_LIMIT,
    ContinueQuestion,
    LimitQuestion,
    NoHuman,
)
from commandpilot.llm.gateway import reasons as llm_reasons
from commandpilot.safety.gate import port
from commandpilot.safety.gate.llm_flag import LlmFlag
from commandpilot.safety.gate.run_result import LineOutcome, RunResult, RunStatus
from commandpilot.settings.config import ApprovalStage
from tests.flows.investigate_support import (
    ASK,
    Brain,
    flow_profile,
    make_flow_world,
    plan,
    sent_commands,
    sufficient,
)
from tests.safety.gate.fake_device import signal
from tests.safety.gate.support import FakeHuman
from tests.terminal.fakes import wait_until

SECRET_LINE = "enable secret 5 $1$abcd$fakehashfakehashfake"  # 架空の秘密の形の文
BASE = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}}


def scripts(**more) -> dict:
    return {**BASE, **more}


@pytest.fixture
def worlds(tmp_path):
    made = []

    def make(**kw):
        sub = tmp_path / f"w{len(made)}"
        world = make_flow_world(sub, **kw)
        made.append(world)
        return world

    yield make
    for world in made:
        world.device.close()


def all_prompts(w) -> str:
    """偽の LLM に送られた文の全部（区切りの中身をつなげたもの）。"""
    return "\n".join(content for _part, sources in w.brain.calls for content in sources.values())


# ---- ① 十分で止まる ----


def test_it_stops_when_the_next_step_says_enough_with_the_condition_numbers(worlds):
    brain = Brain(plans=[plan("df -h"), sufficient(1, 2)])
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": "Filesystem Size\r\n/dev/sda1 40G\r\n"}}))
    outcome = w.run()
    assert outcome.exit_code == 0 and outcome.end_kind == flow.END_COMPLETED
    assert outcome.stop_reason == flow.STOP_SUFFICIENT and outcome.condition_ids == ("C1", "C2")
    assert brain.parts() == ["intake", "next_step", "read_output", "next_step", "report"]
    assert sent_commands(w.device) == ["hostname", "uname -a", "df -h"]
    assert outcome.report is not None and outcome.report.made_by == "llm"
    assert [step.phase for step in outcome.steps] == ["base_info", "base_info", "investigate"]
    assert all(step.sent == pg.SENT and step.result == pg.RESULT_DONE for step in outcome.steps)
    stopped = w.of("flow_stopped")
    assert len(stopped) == 1 and stopped[0]["reason"] == flow.STOP_SUFFICIENT


def test_the_record_follows_the_flow_in_order_and_ends_with_the_report(worlds):
    w = worlds(brain=Brain(plans=[plan("df -h"), sufficient()]), scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    w.run()
    kinds = w.kinds()
    order = ["request_received", "device_info_collected", "plan_made", "memo_added", "flow_stopped", "report_issued", "task_finished"]
    positions = [kinds.index(kind) for kind in order]
    assert positions == sorted(positions)
    assert kinds[-1] == "task_finished" and w.of("task_finished")[0]["exit_code"] == 0
    assert w.of("request_received")[0]["device"] == "core1" and w.of("request_received")[0]["ask"] == ASK
    assert {"part_called", "part_answered", "command_sent", "gate_judged"} <= set(kinds)


def test_the_progress_goes_through_the_six_sections_in_order(worlds):
    w = worlds(brain=Brain(plans=[plan("df -h"), sufficient()]), scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    w.run()
    sections = [pg.section_of(item) for item in w.progress.items]
    assert sections[0] == pg.SECTION_REQUEST and sections[-1] == pg.SECTION_REPORT
    assert pg.SECTION_STATE in sections and sections.count(pg.SECTION_PROGRESS) == 3
    steps = w.progress.of(pg.StepProgress)
    assert [step.command for step in steps] == ["hostname", "uname -a", "df -h"]
    assert steps[0].log_file == "log-core1.raw.log" and steps[0].log_chars is not None  # 端末ログの位置
    request = w.progress.of(pg.RequestProgress)[-1]
    assert request.kind == "investigate" and request.purpose and len(request.conditions) == 2


# ---- ② 2周続けて新しい事実が出ない ----


def two_idle_rounds(**kw):
    same = [("同じ事実", "x")]
    brain = Brain(plans=[plan("echo a"), plan("echo b"), plan("echo c"), sufficient()], facts={"echo a": same, "echo b": same, "echo c": same})
    return brain


def test_two_rounds_without_a_new_fact_ask_and_stop_when_the_answer_is_no(worlds):
    human = FakeHuman()
    w = worlds(brain=two_idle_rounds(), human=human, scripts=scripts(**{"echo a": {"output": "x\r\n"}, "echo b": {"output": "x\r\n"}, "echo c": {"output": "x\r\n"}}))
    outcome = w.run()
    questions = human.of_type(ContinueQuestion)
    assert [q.kind for q in questions] == [CONTINUE_NO_NEW_FACTS]
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_NO_NEW_FACTS and outcome.end_kind == flow.END_NEEDS_HUMAN
    assert sent_commands(w.device)[-1] == "echo c" and outcome.report is not None and outcome.report.made_by == "llm"
    assert [r["type"] for r in w.records() if r["type"].startswith("human_")] == ["human_asked", "human_answered"]
    assert w.of("human_answered")[0]["answer"] == "stop"


def test_a_continue_answer_resets_the_count_and_the_flow_goes_on(worlds):
    human = FakeHuman(continue_answer=True)
    w = worlds(brain=two_idle_rounds(), human=human, scripts=scripts(**{"echo a": {"output": "x\r\n"}, "echo b": {"output": "x\r\n"}, "echo c": {"output": "x\r\n"}}))
    outcome = w.run()
    assert len(human.of_type(ContinueQuestion)) == 1
    assert outcome.exit_code == 0 and outcome.stop_reason == flow.STOP_SUFFICIENT


def test_a_repeated_fact_is_not_added_twice_and_is_not_counted_as_new(worlds):
    brain = Brain(plans=[plan("echo a"), plan("echo b"), sufficient()], facts={"echo a": [("同じ 事実", "x")], "echo b": [("  同じ   事実 ", "x")]})
    w = worlds(brain=brain, scripts=scripts(**{"echo a": {"output": "x\r\n"}, "echo b": {"output": "x\r\n"}}))
    w.run()
    assert len(w.of("memo_added")) == 1
    last_memo = brain.of("next_step")[-1]["調査メモ"]
    assert last_memo.count("同じ 事実") == 1


# ---- ③ 同じコマンド ----


def test_the_same_command_is_refused_before_sending_and_an_all_same_plan_asks(worlds):
    human = FakeHuman()
    brain = Brain(plans=[plan("df -h"), plan("df  -h"), sufficient()])
    w = worlds(brain=brain, human=human, scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    outcome = w.run()
    assert sent_commands(w.device).count("df -h") == 1  # 前後の空白をそろえた文で同じものは、送らない
    assert [q.kind for q in human.of_type(ContinueQuestion)] == [CONTINUE_ALL_DUPLICATE]
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_ALL_DUPLICATE


def test_a_base_info_command_counts_as_tried(worlds):
    human = FakeHuman()
    w = worlds(brain=Brain(plans=[plan("hostname")]), human=human, scripts=scripts())
    w.run()
    assert sent_commands(w.device) == ["hostname", "uname -a"]
    assert [q.kind for q in human.of_type(ContinueQuestion)] == [CONTINUE_ALL_DUPLICATE]


def test_after_a_continue_answer_the_refused_duplicates_are_told_to_the_next_step(worlds):
    human = FakeHuman(continue_answer=True)
    brain = Brain(plans=[plan("df -h"), plan("df -h"), sufficient()])
    w = worlds(brain=brain, human=human, scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    outcome = w.run()
    notice = brain.of("next_step")[2]["前の案への知らせ"]
    assert "df -h" in notice and "前に打ったので省きました" in notice
    assert outcome.exit_code == 0 and sent_commands(w.device).count("df -h") == 1


def test_a_plan_with_a_new_and_an_old_command_sends_only_the_new_one(worlds):
    brain = Brain(plans=[plan("df -h"), plan("df -h", "free -m"), sufficient()])
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": "x\r\n"}, "free -m": {"output": "y\r\n"}}))
    w.run()
    assert sent_commands(w.device) == ["hostname", "uname -a", "df -h", "free -m"]
    assert "前に打ったので省きました" in brain.of("next_step")[2]["前の案への知らせ"]


# ---- ④ 回数の上限 ----


def distinct_plans(count: int):
    commands = [f"echo r{i}" for i in range(count)]
    brain = Brain(plans=[plan(command) for command in commands] + [sufficient()], facts={c: [(f"{c} の事実", "x")] for c in commands})
    return brain, {c: {"output": "x\r\n"} for c in commands}


def test_the_round_limit_asks_and_stops_when_the_answer_is_no(worlds):
    brain, device_scripts = distinct_plans(5)
    human = FakeHuman()
    w = worlds(brain=brain, human=human, profile=flow_profile(max_rounds=2), scripts=scripts(**device_scripts))
    outcome = w.run()
    assert [q.kind for q in human.of_type(ContinueQuestion)] == [CONTINUE_ROUND_LIMIT]
    assert human.of_type(ContinueQuestion)[0].rounds == 2
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_ROUND_LIMIT and outcome.rounds == 2
    assert sent_commands(w.device) == ["hostname", "uname -a", "echo r0", "echo r1"]


def test_a_continue_answer_allows_max_rounds_more_rounds(worlds):
    brain, device_scripts = distinct_plans(4)
    human = FakeHuman(continue_answer=True)
    w = worlds(brain=brain, human=human, profile=flow_profile(max_rounds=2), scripts=scripts(**device_scripts))
    outcome = w.run()
    assert len(human.of_type(ContinueQuestion)) == 2  # 2周ごと（続けた後、また2周）
    assert outcome.exit_code == 0 and outcome.stop_reason == flow.STOP_SUFFICIENT and outcome.rounds == 5


def test_nobody_to_ask_means_stop_and_report_with_exit_3(worlds):
    brain, device_scripts = distinct_plans(5)
    w = worlds(brain=brain, human=NoHuman(), profile=flow_profile(max_rounds=2), scripts=scripts(**device_scripts))
    outcome = w.run()
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_ROUND_LIMIT and "確認できる人がいない" in outcome.stop_text
    assert w.of("human_asked") == [] and outcome.report is not None


# ---- ⑤ トークンの上限（関所の上限） ----


def test_the_gateway_limit_asks_the_limit_question_and_makes_a_report_by_code(worlds):
    human = FakeHuman()
    w = worlds(brain=Brain(plans=[plan("df -h"), plan("free -m")]), human=human, per_task=3, scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    outcome = w.run()
    questions = human.of_type(LimitQuestion)
    assert len(questions) >= 1 and questions[0].limit == llm_reasons.LIMIT_PER_TASK and questions[0].can_wait is False
    assert outcome.exit_code == 3 and outcome.end_kind == flow.END_LIMIT and outcome.stop_reason == flow.STOP_LLM_LIMIT
    assert outcome.report is not None and outcome.report.made_by == "code" and outcome.report.stopped_by_limit is True
    assert outcome.limit is not None


def test_the_gateway_limit_without_a_person_stops_without_asking(worlds):
    w = worlds(brain=Brain(plans=[plan("df -h")]), human=NoHuman(), per_task=2, scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    outcome = w.run()
    assert outcome.exit_code == 3 and outcome.report.made_by == "code"
    assert w.of("human_asked") == []


# ---- 1手の結果の扱い ----


def test_an_unexpected_result_is_read_and_the_rest_of_the_plan_is_dropped(worlds):
    brain = Brain(plans=[plan("cat /nonexistent", "df -h", "uptime"), sufficient()])
    w = worlds(brain=brain, scripts=scripts(**{"cat /nonexistent": {"output": "cat: /nonexistent: No such file\r\n", "exit_code": 1}}))
    outcome = w.run()
    assert sent_commands(w.device) == ["hostname", "uname -a", "cat /nonexistent"]  # 残りは送らない
    assert "read_output" in brain.parts()  # 出力は読む
    notice = brain.of("next_step")[1]["前の案への知らせ"]
    assert "想定外" in notice and "df -h" in notice
    assert outcome.exit_code == 0 and outcome.end_kind == flow.END_COMPLETED  # 調べるコマンドの失敗では 1 にしない（決定者の決定 2026-11-19）
    unexpected = [step for step in outcome.steps if step.result == pg.RESULT_UNEXPECTED]
    assert [step.command for step in unexpected] == ["cat /nonexistent"]


def test_a_refused_command_sends_nothing_and_its_reason_goes_to_the_next_step(worlds):
    human = FakeHuman()
    brain = Brain(plans=[plan("tail -f /var/log/messages"), plan("tail -n 200 /var/log/messages"), sufficient()])
    w = worlds(brain=brain, human=human, scripts=scripts(**{"tail -n 200 /var/log/messages": {"output": "m\r\n"}}))
    outcome = w.run()
    assert "tail -f /var/log/messages" not in sent_commands(w.device)
    notice = brain.of("next_step")[1]["前の案への知らせ"]
    assert "終わらない" in notice and "tail -n 200" in notice  # 理由と、回数を付けた形の例
    assert human.approvals_asked == 0  # 終わらない形は、承認でも通さない（人にも聞かない）
    refused = [step for step in outcome.steps if step.sent == pg.REFUSED]
    assert [step.command for step in refused] == ["tail -f /var/log/messages"]
    assert outcome.exit_code == 0 and sent_commands(w.device)[-1] == "tail -n 200 /var/log/messages"


def test_a_refused_command_counts_as_tried(worlds):
    human = FakeHuman()
    brain = Brain(plans=[plan("tail -f /var/log/messages"), plan("tail -f /var/log/messages")])
    w = worlds(brain=brain, human=human, scripts=scripts())
    outcome = w.run()
    assert [q.kind for q in human.of_type(ContinueQuestion)] == [CONTINUE_ALL_DUPLICATE]  # 同じコマンドの数に入る
    assert outcome.exit_code == 3


def test_the_same_replan_reason_twice_asks(worlds):
    human = FakeHuman()
    brain = Brain(plans=[plan("tail -f /var/log/a"), plan("tail -f /var/log/b"), sufficient()])
    w = worlds(brain=brain, human=human, scripts=scripts())
    outcome = w.run()
    assert [q.kind for q in human.of_type(ContinueQuestion)] == [CONTINUE_REPLAN_AGAIN]  # 1回目は聞かず、2回目は聞く
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_REPLAN_AGAIN


def test_failed_commands_do_not_count_as_replans(worlds):
    """コマンドの失敗（終了コードのエラー）は情報として次の一手へ渡し、何回続いても「続けますか」を聞かない（決定者の決定 2026-11-18）。"""
    human = FakeHuman()
    brain = Brain(plans=[plan("systemctl status app"), plan("journalctl -u app -n 50"), plan("ls /etc/app"), sufficient()])
    failing = {
        "systemctl status app": {"output": "-bash: systemctl: command not found\r\n", "exit_code": 127},
        "journalctl -u app -n 50": {"output": "-bash: journalctl: command not found\r\n", "exit_code": 127},
        "ls /etc/app": {"output": "ls: cannot access '/etc/app': No such file or directory\r\n", "exit_code": 2},
    }
    w = worlds(brain=brain, human=human, scripts=scripts(**failing))
    outcome = w.run()
    assert CONTINUE_REPLAN_AGAIN not in [q.kind for q in human.of_type(ContinueQuestion)]
    assert outcome.stop_reason == flow.STOP_SUFFICIENT and outcome.report is not None
    assert sent_commands(w.device)[-3:] == ["systemctl status app", "journalctl -u app -n 50", "ls /etc/app"]
    assert "想定外" in brain.of("next_step")[1]["前の案への知らせ"]  # 失敗は次の一手に知らせる


def test_the_next_step_gets_the_original_ask(worlds):
    """依頼の文を、そのまま次の一手へ渡す（前提を落とさない。次の一手の版 3）。"""
    brain = Brain(plans=[sufficient()])
    w = worlds(brain=brain, scripts=scripts())
    w.run()
    assert brain.of("next_step")[0]["依頼の文"] == ASK


def test_a_different_replan_reason_does_not_ask(worlds):
    human = FakeHuman(continue_answer=True)
    brain = Brain(plans=[plan("tail -f /var/log/a"), plan("echo a\u200bb"), sufficient()])
    w = worlds(brain=brain, human=human, scripts=scripts())
    outcome = w.run()
    assert CONTINUE_REPLAN_AGAIN not in [q.kind for q in human.of_type(ContinueQuestion)]  # 終わらない形と、見えない文字は、別の理由（2周事実が無いための問いは別）
    assert outcome.exit_code == 0
    assert "見えない文字" in brain.of("next_step")[2]["前の案への知らせ"]


def test_the_prompt_change_drops_the_rest_and_replans(worlds):
    brain = Brain(plans=[plan("su-ish", "df -h"), sufficient()])
    w = worlds(brain=brain, scripts=scripts(**{"su-ish": {"output": "x\r\n", "prompt": "other-sw02# "}}))
    outcome = w.run()
    assert sent_commands(w.device) == ["hostname", "uname -a", "su-ish"]
    assert "プロンプト" in brain.of("next_step")[1]["前の案への知らせ"]
    assert any(step.run_status == "changed" for step in outcome.steps)
    assert "df -h" not in sent_commands(w.device)


def test_awaiting_approval_stops_before_the_line_with_exit_5_and_still_reports(worlds):
    human = FakeHuman(approval=None)  # 承認を聞けない（人がいない）
    w = worlds(brain=Brain(plans=[plan("touch /tmp/x")]), human=human, scripts=scripts())
    outcome = w.run()
    assert outcome.exit_code == 5 and outcome.end_kind == flow.END_AWAITING_APPROVAL and outcome.stop_reason == flow.STOP_AWAITING_APPROVAL
    assert "touch /tmp/x" not in sent_commands(w.device)
    assert outcome.report is not None and any("touch /tmp/x" in text for text in [outcome.stop_text])
    assert [step.sent for step in outcome.steps if step.command == "touch /tmp/x"] == [pg.AWAITING_APPROVAL]


def test_a_declined_approval_is_a_refusal_that_goes_back_to_the_next_step(worlds):
    human = FakeHuman(approval=port.ApprovalChoice.DECLINE)
    brain = Brain(plans=[plan("touch /tmp/x"), sufficient()])
    w = worlds(brain=brain, human=human, scripts=scripts())
    outcome = w.run()
    assert "touch /tmp/x" not in sent_commands(w.device)
    assert "断" in brain.of("next_step")[1]["前の案への知らせ"]
    assert outcome.exit_code == 0


def test_an_approved_change_is_sent_only_after_a_human_answers_yes(worlds):
    human = FakeHuman()
    w = worlds(brain=Brain(plans=[plan("touch /tmp/x"), sufficient()]), human=human, scripts=scripts(**{"touch /tmp/x": {"output": ""}}))
    outcome = w.run()
    assert human.approvals_asked == 1 and "touch /tmp/x" in sent_commands(w.device)
    assert outcome.exit_code == 0
    assert [p.answer for p in w.progress.of(pg.ApprovalProgress)] == ["approve"]


def test_a_handed_over_prompt_stops_with_exit_3(worlds):
    w = worlds(brain=Brain(plans=[plan("df -h")]), scripts=scripts(**{"df -h": {"chunks": ["df -h\r\n[sudo] password for admin: "]}}))
    outcome = w.run()
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_NEEDS_HUMAN
    assert "read_output" not in w.brain.parts()  # パスワードの画面は読み取りに渡さない


def test_a_send_unknown_line_stops_without_sending_again_and_exits_1(worlds):
    def lose_connection(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\n")
        device.end()

    human = FakeHuman()
    w = worlds(brain=Brain(plans=[plan("df -h"), plan("df -h")]), human=human, scripts=scripts(**{"df -h": {"handler": lose_connection}}))
    outcome = w.run()
    assert sent_commands(w.device).count("df -h") == 1  # 送り直さない
    assert outcome.exit_code == 1 and outcome.end_kind == flow.END_SEND_UNKNOWN and outcome.stop_reason == flow.STOP_SEND_UNKNOWN
    assert outcome.report is not None and "read_output" not in w.brain.parts()
    assert [step.sent for step in outcome.steps if step.command == "df -h"] == [pg.UNKNOWN]


# ---- 続けて送るまとまり ----


def test_a_batch_is_sent_as_one_step_and_read_once(worlds):
    brain = Brain(plans=[plan("echo a", "echo b", "echo c", together=True), sufficient()])
    w = worlds(brain=brain, scripts=scripts(**{"echo a": {"output": "a\r\n"}, "echo b": {"output": "b\r\n"}, "echo c": {"output": "c\r\n"}}))
    outcome = w.run()
    assert sent_commands(w.device)[2:] == ["echo a", "echo b", "echo c"]
    reads = brain.of("read_output")
    assert len(reads) == 1 and reads[0]["コマンド"] == "echo a ; echo b ; echo c"  # まとまりの出力は1回の読み取りで読む
    assert outcome.exit_code == 0 and len([s for s in outcome.steps if s.phase == "investigate"]) == 3


def test_a_plan_that_is_not_together_is_sent_one_by_one_and_read_each(worlds):
    brain = Brain(plans=[plan("echo a", "echo b"), sufficient()])
    w = worlds(brain=brain, scripts=scripts(**{"echo a": {"output": "a\r\n"}, "echo b": {"output": "b\r\n"}}))
    w.run()
    assert [read["コマンド"] for read in brain.of("read_output")] == ["echo a", "echo b"]


def test_a_batch_stopped_midway_is_judged_by_the_lines_not_the_status(worlds):
    """途中で中止されたまとまり：送った1行目だけを打ったコマンドとして残し、止める（3）。"""
    brain = Brain(plans=[plan("echo a", "echo b", "echo c", together=True)])
    w = worlds(brain=brain, line_delay_ms=500, scripts=scripts(**{c: {"output": "x\r\n"} for c in ("echo b", "echo c")}))

    def first_line(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\nx\r\n" + (signal(marker, 0) if marker else "") + device.prompt)
        threading.Timer(0.1, device.session.send_ctrl_c).start()  # 1行目のあと、行の間で中止

    w.device.script("echo a", handler=first_line)
    outcome = w.run()
    assert sent_commands(w.device)[2:] == ["echo a"]
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_NEEDS_HUMAN
    batch = [step for step in outcome.steps if step.phase == "investigate"]
    assert [(step.command, step.sent) for step in batch] == [("echo a", pg.SENT), ("echo b", pg.NOT_SENT), ("echo c", pg.NOT_SENT)]
    assert wait_until(lambda: b"\x03" in w.device.link.sent_bytes)


def fake_run(monkeypatch, result: RunResult):
    calls: list[object] = []

    def run_step(gate, link, step, *, management=None):  # noqa: ANN001
        calls.append(step)
        return result

    monkeypatch.setattr(flow, "run_step", run_step)
    return calls


def lines(*tickets: str, commands=("echo a", "echo b", "echo c")) -> tuple[LineOutcome, ...]:
    return tuple(LineOutcome(raw=command, text=command, marker_id=None, skip_reason=None, ticket=ticket) for command, ticket in zip(commands, tickets, strict=False))


def test_an_unknown_line_in_a_batch_stops_at_once_even_if_the_status_says_finished(worlds, monkeypatch):
    w = worlds(brain=Brain(plans=[plan("echo a", "echo b", "echo c", together=True), plan("echo a")]), profile=flow_profile(base_info=("hostname",)), scripts=scripts())
    real = flow.run_step
    state = {"n": 0}
    calls: list[object] = []

    def run_step(gate, link, step, *, management=None):  # noqa: ANN001
        state["n"] += 1
        if state["n"] == 1:
            return real(gate, link, step, management=management)  # 基本情報は本物
        calls.append(step)
        return RunResult(RunStatus.FINISHED, "core1", lines=lines("sent", "unknown", "dropped"), output="x", llm=LlmFlag(True))

    monkeypatch.setattr(flow, "run_step", run_step)
    outcome = w.run()
    assert len(calls) == 1  # 送り直さない（次の案へ進まない）
    assert outcome.exit_code == 1 and outcome.stop_reason == flow.STOP_SEND_UNKNOWN and outcome.end_kind == flow.END_SEND_UNKNOWN
    assert "read_output" not in w.brain.parts()
    assert outcome.report is not None


def test_a_batch_with_a_sent_line_and_a_dropped_line_keeps_only_the_sent_one(worlds, monkeypatch):
    w = worlds(brain=Brain(plans=[plan("echo a", "echo b", together=True)]), profile=flow_profile(base_info=("hostname",)), scripts=scripts())
    real = flow.run_step
    state = {"n": 0}

    def run_step(gate, link, step, *, management=None):  # noqa: ANN001
        state["n"] += 1
        if state["n"] == 1:
            return real(gate, link, step, management=management)
        return RunResult(RunStatus.HANDED_OVER, "core1", lines=lines("sent", "dropped", commands=("echo a", "echo b")), output="x", llm=LlmFlag(True))

    monkeypatch.setattr(flow, "run_step", run_step)
    outcome = w.run()
    assert outcome.exit_code == 3
    memo = w.brain.of("report")[0]["調査メモ"]
    assert "echo a" in memo.split("【打ったコマンド】")[1] and "echo b" not in memo.split("【打ったコマンド】")[1]


# ---- LLM に渡す出力 ----


def test_an_output_with_the_secret_file_mark_is_not_given_to_the_output_reader(worlds):
    brain = Brain(plans=[plan("cat /etc/shadow"), sufficient()])
    w = worlds(brain=brain, scripts=scripts(**{"cat /etc/shadow": {"output": "root:$6$abcdefghij$verylonghashvalue:19000:0:99999:7:::\r\n"}}))
    outcome = w.run()
    assert "cat /etc/shadow" in sent_commands(w.device)
    assert "read_output" not in brain.parts()  # 渡さない
    assert "verylonghashvalue" not in all_prompts(w)
    withheld = w.of("output_withheld")
    assert len(withheld) == 1 and withheld[0]["phase"] == "investigate" and withheld[0]["reasons"]
    memo = brain.of("next_step")[1]["調査メモ"]
    assert "LLM に渡さなかった" in memo and "/etc/shadow" in memo
    assert [step.withheld for step in outcome.steps if step.command == "cat /etc/shadow"] == [True]
    assert outcome.exit_code == 0


def test_the_withheld_note_is_not_counted_as_a_new_fact(worlds):
    brain = Brain(plans=[plan("cat /etc/shadow"), plan("cat /etc/gshadow"), plan("cat /etc/sudoers.d/x"), sufficient()])
    human = FakeHuman()
    w = worlds(brain=brain, human=human, scripts=scripts(**{"cat /etc/shadow": {"output": "a\r\n"}, "cat /etc/gshadow": {"output": "b\r\n"}}))
    w.run()
    assert [q.kind for q in human.of_type(ContinueQuestion)] == [CONTINUE_NO_NEW_FACTS]  # 「渡さなかった」の書き込みは数えない


def test_a_folder_without_llm_permission_gets_no_read_and_no_gate_judge(worlds):
    w = worlds(brain=Brain(plans=[plan("df -h")]), llm_permission=False, scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    outcome = w.run()
    assert outcome.exit_code == 1 or outcome.report is None or "read_output" not in w.brain.parts()
    assert "read_output" not in w.brain.parts() and "read_judge" not in w.brain.parts()


def test_a_secret_form_in_the_output_is_masked_before_it_reaches_the_llm(worlds):
    brain = Brain(plans=[plan("df -h"), sufficient()], facts={"df -h": [("設定の行がある", SECRET_LINE)]})
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": f"{SECRET_LINE}\r\nok\r\n"}}))
    outcome = w.run()
    assert "$1$abcd$fakehashfakehashfake" not in all_prompts(w)
    assert "$1$abcd$fakehashfakehashfake" not in str(outcome.report) and "$1$abcd$fakehashfakehashfake" not in str(w.records())


# ---- 基本情報 ----


def test_base_info_goes_in_the_memo_before_the_first_next_step(worlds):
    brain = Brain(plans=[sufficient()])
    w = worlds(brain=brain, scripts=scripts())
    w.run()
    memo = brain.of("next_step")[0]["調査メモ"]
    assert "【機器の基本情報】" in memo and "hostname: web01" in memo and "uname -a: Linux web01 6.1.0 x86_64" in memo
    assert brain.of("next_step")[0]["出す数の上限"] == "3"  # N は profiles の値
    assert w.of("device_info_collected")[0]["items"] == [{"key": "hostname", "chars": 5}, {"key": "uname -a", "chars": 24}] or len(w.of("device_info_collected")[0]["items"]) == 2


def test_a_long_base_info_item_is_cut_to_400_plus_600_with_the_omitted_lines(worlds):
    long_output = "".join(f"line {i:04d} " + "x" * 20 + "\r\n" for i in range(200))
    brain = Brain(plans=[sufficient()])
    w = worlds(brain=brain, profile=flow_profile(base_info=("df -h",)), scripts={"df -h": {"output": long_output}})
    w.run()
    memo = brain.of("next_step")[0]["調査メモ"]
    assert "（中略：" in memo and "line 0000" in memo and "line 0199" in memo and "line 0100" not in memo
    value = memo.split("df -h:")[1].split("【わかった事実】")[0]
    assert len(value) < 1_300


def test_cut_for_memo_keeps_short_text_and_cuts_long_text_by_lines():
    assert flow.cut_for_memo("a\nb\n") == "a\nb\n"
    text = "".join(f"{i:03d} " + "y" * 20 + "\n" for i in range(100))
    cut = flow.cut_for_memo(text)
    assert cut.startswith("000 ") and cut.rstrip().endswith("y" * 20) and "（中略：" in cut and len(cut) < 1_100
    head, rest = cut.split("（中略：")
    assert len(head) <= 400 and len(rest.split("\n", 1)[1]) <= 600
    one_line = "z" * 5_000
    assert len(flow.cut_for_memo(one_line)) < 1_100


def test_a_base_info_secret_is_masked_before_it_reaches_the_llm(worlds):
    brain = Brain(plans=[sufficient()])
    w = worlds(brain=brain, profile=flow_profile(base_info=("uname -a",)), scripts={"uname -a": {"output": f"{SECRET_LINE}\r\n"}})
    w.run()
    assert "$1$abcd$fakehashfakehashfake" not in all_prompts(w)


def test_a_base_info_output_with_the_secret_mark_is_not_put_in_the_memo(worlds):
    brain = Brain(plans=[sufficient()])
    w = worlds(brain=brain, profile=flow_profile(base_info=("cat /etc/shadow",)), scripts={"cat /etc/shadow": {"output": "root:$6$abc$hashvaluehere:1:::\r\n"}})
    outcome = w.run()
    memo = brain.of("next_step")[0]["調査メモ"]
    assert "LLM に渡さない出力のため入れていません" in memo and "hashvaluehere" not in all_prompts(w)
    assert w.of("output_withheld")[0]["phase"] == "base_info" and outcome.exit_code == 0


def test_a_base_info_command_that_fails_is_noted_and_the_flow_goes_on(worlds):
    brain = Brain(plans=[sufficient()])
    w = worlds(brain=brain, scripts={"hostname": {"output": "web01\r\n"}})  # uname -a は台本に無く、127 で終わる
    outcome = w.run()
    assert outcome.exit_code == 4 and outcome.end_kind == flow.END_INCOMPLETE  # 基本情報が1つ取れなかった（未実施が残った）。異常の 1 にはしない（2026-11-19）
    assert any("uname -a" in text for text in outcome.report.unknowns)
    assert "hostname: web01" in brain.of("next_step")[0]["調査メモ"]


# ---- 判定役とのつなぎ ----


def test_a_command_the_list_does_not_know_is_judged_and_a_read_answer_sends_it_without_asking(worlds):
    human = FakeHuman()
    brain = Brain(plans=[plan("lsns"), sufficient()], judge={"lsns": "read"})
    w = worlds(brain=brain, human=human, scripts=scripts(lsns={"output": "NS TYPE\r\n"}))
    outcome = w.run()
    assert "lsns" in sent_commands(w.device) and human.approvals_asked == 0
    step = next(s for s in outcome.steps if s.command == "lsns")
    assert step.category == "read" and step.llm_judgment and "LLM が「参照系」と判定" in step.llm_judgment
    judge_calls = brain.of("read_judge")
    assert len(judge_calls) == 1 and set(judge_calls[0]) == {"コマンド", "機種"} and judge_calls[0]["機種"] == "linux"
    judged = w.of("read_judged")
    assert len(judged) == 1 and judged[0]["verdict"] == "read" and judged[0]["list_candidate"] is True and judged[0]["model"]
    progress = [p for p in w.progress.of(pg.StepProgress) if p.command == "lsns"][0]
    assert progress.llm_judgment


def test_a_judge_that_says_unknown_makes_the_gate_ask_a_human(worlds):
    human = FakeHuman()
    brain = Brain(plans=[plan("lsns"), sufficient()], judge={"lsns": "unknown"})
    w = worlds(brain=brain, human=human, scripts=scripts(lsns={"output": "NS\r\n"}))
    outcome = w.run()
    assert human.approvals_asked == 1 and outcome.exit_code == 0


def test_the_judge_never_sees_device_output_or_the_request(worlds):
    brain = Brain(plans=[plan("df -h"), plan("lsns"), sufficient()], judge={"lsns": "read"})
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": "SECRET-OUTPUT-MARK\r\n"}, "lsns": {"output": "NS\r\n"}}))
    w.run()
    judge_text = "\n".join(content for sources in brain.of("read_judge") for content in sources.values())
    assert "SECRET-OUTPUT-MARK" not in judge_text and "502" not in judge_text and "web01" not in judge_text


# ---- 依頼の整理・次の一手・報告 ----


def test_a_change_request_is_investigated_only_and_the_report_says_so(worlds):
    brain = Brain(plans=[sufficient()], intake_kind="change")
    w = worlds(brain=brain, scripts=scripts())
    outcome = w.run(ask="nginx を再起動してください")
    assert outcome.exit_code == 0 and outcome.report.intro == flow.CHANGE_INTRO
    assert "機器は何も変えていません" in outcome.report.intro


def test_an_intake_answer_that_does_not_fit_ends_with_exit_1_and_no_report(worlds):
    brain = Brain(respond={"intake": lambda prompt: "決まった形ではない答え"})
    w = worlds(brain=brain, scripts=scripts())
    outcome = w.run()
    assert outcome.exit_code == 1 and outcome.report is None and outcome.reason == flow.REASON_INTAKE_FAILED
    assert sent_commands(w.device) == []  # 機器へは何も送らない
    assert w.of("task_finished")[0]["exit_code"] == 1


def test_an_empty_ask_is_rejected_with_exit_2(worlds):
    w = worlds(scripts=scripts())
    outcome = w.run(ask="   ")
    assert outcome.exit_code == 2 and sent_commands(w.device) == [] and w.brain.calls == []


def test_a_bad_condition_number_in_enough_stops_with_exit_3(worlds):
    w = worlds(brain=Brain(plans=[sufficient(9)]), scripts=scripts())
    outcome = w.run()
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_NUMBER
    assert outcome.report is not None


def test_a_report_that_does_not_fit_is_made_by_code_with_exit_3(worlds):
    w = worlds(brain=Brain(plans=[sufficient()], report_fail=True), scripts=scripts())
    outcome = w.run()
    assert outcome.exit_code == 3 and outcome.report.made_by == "code" and outcome.stop_reason == flow.REASON_REPORT_FAILED


def test_more_commands_than_n_are_dropped_and_noted(worlds):
    brain = Brain(plans=[plan("echo 1", "echo 2", "echo 3", "echo 4"), sufficient()])
    w = worlds(brain=brain, profile=flow_profile(batch_size=2), scripts=scripts(**{"echo 1": {"output": "1\r\n"}, "echo 2": {"output": "2\r\n"}}))
    outcome = w.run()
    assert sent_commands(w.device)[2:] == ["echo 1", "echo 2"]
    assert any("上限（2）を超える案を出した" in text for text in outcome.report.unknowns)


def test_a_multiline_command_in_the_plan_is_dropped_before_the_gate_and_told(worlds):
    brain = Brain(plans=[plan("echo a\necho b", "df -h"), sufficient()])
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    w.run()
    assert sent_commands(w.device)[2:] == ["df -h"]
    assert "改行" in brain.of("next_step")[1]["前の案への知らせ"]


# ---- 作業記録・中断 ----


def test_a_record_that_cannot_be_written_stops_with_exit_1_and_sends_nothing_after(worlds):
    w = worlds(brain=Brain(plans=[plan("df -h")]), scripts=scripts(**{"df -h": {"output": "x\r\n"}}))
    original = w.task.append

    def append(kind, fields):  # noqa: ANN001
        if kind == "command_proposed":
            raise OSError("書けない")
        return original(kind, fields)

    w.task.append = append  # type: ignore[method-assign]
    outcome = w.run()
    assert outcome.exit_code == 1 and outcome.report is None
    assert sent_commands(w.device) == []  # 作業記録に書けなければ、送らずに止める


def test_the_flow_record_failing_is_exit_1(worlds):
    w = worlds(brain=Brain(plans=[sufficient()]), scripts=scripts())
    original = w.task.append

    def append(kind, fields):  # noqa: ANN001
        if kind == "plan_made":
            raise OSError("書けない")
        return original(kind, fields)

    w.task.append = append  # type: ignore[method-assign]
    outcome = w.run()
    assert outcome.exit_code == 1 and outcome.stop_reason == flow.STOP_RECORD


def test_ctrl_c_writes_the_interruption_and_sends_nothing_more(worlds):
    def interrupt(prompt):  # noqa: ANN001
        raise KeyboardInterrupt

    brain = Brain(respond={"next_step": interrupt})
    w = worlds(brain=brain, scripts=scripts())
    with pytest.raises(KeyboardInterrupt):
        w.run()
    assert sent_commands(w.device) == ["hostname", "uname -a"]  # 基本情報のあと、何も送らない
    finished = w.of("task_finished")
    assert finished and finished[-1]["stop_reason"] == flow.STOP_INTERRUPTED and finished[-1]["exit_code"] == 130


def test_the_record_does_not_hold_the_secret_form(worlds):
    brain = Brain(plans=[plan("df -h"), sufficient()], facts={"df -h": [(SECRET_LINE, SECRET_LINE)]})
    w = worlds(brain=brain, scripts=scripts(**{"df -h": {"output": f"{SECRET_LINE}\r\n"}}))
    w.run()
    assert "$1$abcd$fakehashfakehashfake" not in w.task.path.read_text(encoding="utf-8")


def test_the_flow_never_gives_an_approval_argument_to_the_gate():
    import inspect

    names = set(inspect.signature(flow.run_investigate).parameters)
    assert not names & {"approved", "approval", "confirmed", "classification", "judgment", "read_result"}
    assert {"human", "progress", "link"} <= names  # 承認は人に聞く口から。知らせの口とつなぎは入口が受け取る
