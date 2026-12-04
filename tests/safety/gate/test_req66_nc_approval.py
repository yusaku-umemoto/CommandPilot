"""REQ-66：宛先とポート1つの ``nc -z`` は、承認必須「外部への送信」がオンでも承認なしで送る（決定者 2026-11-22）。

ポートの範囲の形は、分類は読み取りだが、承認必須「外部への送信」の対象のまま。手動の段階と AI 用のシェルの理由は今までどおり。値は架空。
"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import Mark
from commandpilot.safety.gate import approval
from commandpilot.safety.gate.port import ApprovalQuestion
from commandpilot.settings.config import ApprovalStage
from commandpilot.settings.devices import model
from tests.safety.classify.support import run
from tests.safety.gate.support import FakeHuman, judge, make_gate

MANUAL, SEMI, AUTO = ApprovalStage.MANUAL, ApprovalStage.SEMI_AUTO, ApprovalStage.AUTO
ALL_ON = dict.fromkeys(model.MUST_APPROVE_ITEMS, True)
ONE = "nc -zv 192.0.2.1 5432"
RANGE = "nc -z -w 3 host 1-1024"


@pytest.mark.parametrize("stage", [SEMI, AUTO])
def test_a_single_port_check_needs_no_approval_even_with_every_must_approve_on(stage):
    need = approval.decide(stage, [run(ONE)], ALL_ON)
    assert need.required is False and need.reasons == ()


def test_the_manual_stage_still_asks_and_the_reason_is_not_the_external_send():
    need = approval.decide(MANUAL, [run(ONE)], ALL_ON)
    assert need.required is True
    assert [reason.code for reason in need.reasons] == ["stage_manual"]


@pytest.mark.parametrize("stage", [SEMI, AUTO])
def test_a_port_range_check_asks_for_the_external_send_reason(stage):
    need = approval.decide(stage, [run(RANGE)], ALL_ON)
    assert need.required is True
    assert [reason.code for reason in need.reasons] == ["must_outbound"]


@pytest.mark.parametrize("stage", [SEMI, AUTO])
def test_a_port_range_check_needs_no_approval_when_the_outbound_must_approve_is_off(stage):
    must = {**ALL_ON, model.APPROVE_OUTBOUND: False}
    assert approval.decide(stage, [run(RANGE)], must).required is False


def test_the_ai_shell_reason_still_asks_for_a_single_port_check():
    need = approval.decide(SEMI, [run(ONE)], ALL_ON, ai_shell_reason="確かめが通りませんでした")
    assert need.required is True and [reason.code for reason in need.reasons] == [approval.AI_SHELL_MANUAL]


def test_the_mark_is_kept_for_the_record_and_other_lines_in_a_batch_are_unchanged():
    line = run(ONE)
    assert line.has(Mark.EXTERNAL_SEND) and line.port_probe
    need = approval.decide(SEMI, [line, run("scp f 192.0.2.1:/tmp/f")], ALL_ON)
    assert need.required is True and all(reason.text.startswith("2行目：") for reason in need.reasons)  # 1行目（nc -z）の理由は無い
    assert "must_outbound" in [reason.code for reason in need.reasons]


def test_other_outbound_commands_still_ask_in_semi_auto():
    for command in ("curl http://192.0.2.5/", "scp f 192.0.2.1:/tmp/f", "nc host 80","nc -z host 80 | grep x", "nc -z host 80 < file"):
        assert approval.decide(SEMI, [run(command)], ALL_ON).required is True, command  # 最後の2つは例外に入れない形


# ---- 送信ゲートを通して（偽の端末・既定のフォルダ）----


def test_through_the_gate_a_single_port_check_is_sent_without_asking_in_the_default_folder():
    human = FakeHuman()
    gate, _, _ = make_gate(human, stage=SEMI)
    result = judge(gate, ONE)
    assert result.ready and human.approvals_asked == 0
    assert result.lines[0].category.value == "read"
    assert Mark.EXTERNAL_SEND in result.lines[0].marks
    assert any("宛先とポート1つを調べるだけの nc -z" in reason.text for reason in result.lines[0].reasons)


def test_through_the_gate_a_port_range_check_asks_a_human():
    human = FakeHuman()
    gate, _, _ = make_gate(human, stage=SEMI)
    result = judge(gate, RANGE)
    assert result.ready and human.approvals_asked == 1
    (question,) = human.of_type(ApprovalQuestion)
    assert any("外部への送信" in text for text in question.need_reasons)


def test_through_the_gate_the_manual_stage_asks_for_a_single_port_check():
    human = FakeHuman()
    gate, _, _ = make_gate(human, stage=MANUAL)
    judge(gate, ONE)
    assert human.approvals_asked == 1


# ---- 偽の端末へ実際に送る ----


def test_a_fake_terminal_receives_the_single_port_check_without_asking_and_the_range_after_asking(make_device_world):
    from commandpilot.safety.gate.run_result import RunStatus
    from commandpilot.safety.gate.step import SendMode, Step

    w = make_device_world(stage=SEMI)
    w.device.script(ONE, output="Connection to 192.0.2.1 5432 port [tcp/postgresql] succeeded!\r\n")
    w.device.script(RANGE, output="done\r\n")
    first = w.run(Step("core1", (ONE,), SendMode.WAIT, wait_seconds=5))
    assert first.status is RunStatus.FINISHED and w.human.approvals_asked == 0
    second = w.run(Step("core1", (RANGE,), SendMode.WAIT, wait_seconds=5))
    assert second.status is RunStatus.FINISHED and w.human.approvals_asked == 1
