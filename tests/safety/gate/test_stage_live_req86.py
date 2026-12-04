"""承認モードを実行中の作業にすぐ効かせる（REQ-86。ADR-0042 決定3 と 2026-11-29 の注記。safety/gate/gate.py と flows/investigate.py）。

送信ゲートに「今の承認モードを読み直す口」（``stage_reader``）を渡すと、1つのコマンドの判定のたびに1回だけ読み、次のコマンドの判定から新しいモードに従う。
- 手動 → 半自動にすると、次の読み取りは承認なしで送り、記録に変わったことが残る。半自動 → 手動にすると、次の読み取りで承認が要る
- 承認の画面が出ている間にモードを自動へ下げても、その画面は残り、人が答えるまで送らない（出す前のモードのまま答える）。次のコマンドから新しいモード
- モードを読めないときは、作業の始めの値と最後に読めた値のうち、厳しいほうを使う
- 読み直しの口が無いときは、今と同じに動く（作業の始めの値のまま）
承認の決まり（分類と段階の表・必ず承認）は変わらない。変わるのは、どの時点のモードで判定するかだけ。値は架空。
"""

from __future__ import annotations

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.safety.gate import port
from commandpilot.safety.gate.gate import SendGate
from commandpilot.safety.gate.result import GateStatus
from commandpilot.settings.config import ApprovalStage
from tests.flows.investigate_support import Brain, make_flow_world, plan, sent_commands, sufficient
from tests.safety.gate.support import FakeClock, FakeHuman, counter_ids, default_rules, make_world, screen, step

MANUAL, SEMI, AUTO = ApprovalStage.MANUAL, ApprovalStage.SEMI_AUTO, ApprovalStage.AUTO


class Stage:
    """画面の AI の欄が渡す「今の承認モードを読む口」の代わり。``value`` を書き換えると、次の読み取りから変わる。数を数える。"""

    def __init__(self, value) -> None:
        self.value = value
        self.reads = 0

    def __call__(self):
        self.reads += 1
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


def gate_with(start: ApprovalStage, reader=None, on_change=None) -> SendGate:
    protected, config = make_world(stage=start)
    return SendGate(
        rules=default_rules(), protected=protected, config=config, human=FakeHuman(), clock=FakeClock(), id_factory=counter_ids(), task_id="task-1",
        stage_reader=reader, on_stage_change=on_change,
    )


def needs_approval(gate: SendGate, command: str = "ls -l") -> bool:
    result = gate.evaluate(step(command), screen("core-sw01#"))
    assert result.status in (GateStatus.READY, GateStatus.AWAITING_APPROVAL), result.status
    return result.approval is not None and result.approval.required


def test_manual_to_semi_auto_lets_the_next_read_go_without_approval():
    stage = Stage(MANUAL)
    gate = gate_with(MANUAL, stage)
    assert needs_approval(gate)  # 手動：読み取りも承認が要る
    stage.value = SEMI
    assert not needs_approval(gate)  # 次の判定から半自動：読み取りは承認なし
    assert gate.stage_now is SEMI


def test_semi_auto_to_manual_makes_the_next_read_need_approval():
    stage = Stage(SEMI)
    gate = gate_with(SEMI, stage)
    assert not needs_approval(gate)
    stage.value = MANUAL
    assert needs_approval(gate)
    assert gate.stage_now is MANUAL


def test_the_mode_is_read_once_per_judgement_and_the_approval_binding_follows_it():
    stage = Stage(MANUAL)
    gate = gate_with(MANUAL, stage)
    first = gate.evaluate(step("ls -l"), screen("core-sw01#"))
    assert stage.reads == 1  # 1つのコマンドの判定の中では、1回だけ読む
    assert first.approval is not None and first.approval.stage == "manual"
    stage.value = SEMI
    gate.evaluate(step("ls -l"), screen("core-sw01#"))
    assert stage.reads == 2
    # 承認の結び付けにはモードが入っている（変わった後に前の承認を使い回さない）
    assert first.approval.binding_hash
    stage.value = MANUAL
    again = gate.evaluate(step("ls -l"), screen("core-sw01#"))
    assert again.approval is not None and again.approval.binding_hash == first.approval.binding_hash  # 同じモードなら同じ結び付け
    stage.value = ApprovalStage.AUTO
    changed = gate.evaluate(step("ls -l"), screen("core-sw01#"))
    assert changed.approval is not None and changed.approval.stage == "auto"
    assert changed.approval.binding_hash != first.approval.binding_hash


def test_the_change_callback_fires_only_when_the_value_differs():
    seen: list[tuple[ApprovalStage, ApprovalStage]] = []
    stage = Stage(SEMI)
    gate = gate_with(SEMI, stage, lambda before, after: seen.append((before, after)))
    needs_approval(gate)
    needs_approval(gate)
    assert seen == []
    stage.value = MANUAL
    needs_approval(gate)
    needs_approval(gate)
    assert seen == [(SEMI, MANUAL)]


def test_when_the_mode_cannot_be_read_the_stricter_of_start_and_last_is_used():
    stage = Stage(AUTO)
    gate = gate_with(MANUAL, stage)  # 作業の始めは手動
    needs_approval(gate)
    assert gate.stage_now is AUTO  # 読めた（自動）
    stage.value = RuntimeError("設定ファイルが壊れた")
    assert needs_approval(gate) and gate.stage_now is MANUAL  # 読めない：始めの値（手動）と最後に読めた値（自動）の厳しいほう
    stage.value = "ほかの値"  # 知らない値
    assert gate.stage_now is MANUAL and needs_approval(gate)
    # 始めが半自動・最後に読めたのが手動なら、手動
    stage2 = Stage(MANUAL)
    gate2 = gate_with(SEMI, stage2)
    needs_approval(gate2)
    stage2.value = ValueError("x")
    needs_approval(gate2)
    assert gate2.stage_now is MANUAL


def test_without_a_reader_the_start_value_stays_as_before():
    gate = gate_with(MANUAL)
    assert needs_approval(gate) and gate.stage_now is MANUAL
    gate = gate_with(SEMI)
    assert not needs_approval(gate) and gate.stage_now is SEMI


def test_a_failing_callback_does_not_stop_the_judgement():
    def broken(_before, _after):
        raise RuntimeError("知らせの誤り")

    stage = Stage(SEMI)
    gate = gate_with(SEMI, stage, broken)
    stage.value = MANUAL
    assert needs_approval(gate)


# --- 流れ（作業の途中で変える） ---

BASE = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}}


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


def flipper(stage: Stage, *values):
    """次の一手を聞かれるたびに、承認モードを順に書き換えて、次の案を返す（人が作業の途中で切り替えたまね）。"""
    plans = [plan("df -h"), plan("free -m"), plan("uptime"), sufficient(1, 2)]
    changes = list(values)

    def respond(_prompt: str):
        if changes:
            value = changes.pop(0)
            if value is not None:  # None は書き換えない
                stage.value = value
        return plans.pop(0)

    return respond


def test_a_change_during_a_task_applies_from_the_next_command_and_is_recorded(worlds):
    stage = Stage(SEMI)
    w = worlds(brain=Brain(), stage=SEMI, scripts={**BASE, "df -h": {"output": "x\r\n"}, "free -m": {"output": "y\r\n"}, "uptime": {"output": "z\r\n"}})
    w.brain.respond["next_step"] = flipper(stage, SEMI, MANUAL, SEMI)
    outcome = w.run(stage_reader=stage)
    assert outcome.exit_code == 0
    # 半自動：df -h は承認なし／手動に変えた後の free -m は承認が要る（出た問いは手動のまま）／半自動に戻した後の uptime は承認なし
    asked = [q for q in w.human.questions if isinstance(q, port.ApprovalQuestion)]
    assert [q.commands for q in asked] == [("free -m",)] and asked[0].stage == "manual"
    assert sent_commands(w.device)[-3:] == ["df -h", "free -m", "uptime"]
    changed = w.of("approval_stage_changed")
    assert [(row["before"], row["after"]) for row in changed] == [("semi_auto", "manual"), ("manual", "semi_auto")]
    notices = [item for item in w.progress.items if isinstance(item, pg.NoticeProgress) and item.kind == pg.NOTICE_STAGE_CHANGED]
    assert [(item.before, item.after) for item in notices] == [("semi_auto", "manual"), ("manual", "semi_auto")]
    assert "「半自動」から「手動」に変わりました" in notices[0].text and "次のコマンドから" in notices[0].text
    # 状況の知らせも、読み直した値を出す
    states = [item for item in w.progress.items if isinstance(item, pg.StateProgress)]
    assert "manual" in [item.stage for item in states] and states[-1].stage == "semi_auto"


def test_a_screen_that_is_already_open_stays_and_the_person_answers_with_the_old_mode(worlds):
    stage = Stage(SEMI)

    def approve_while_lowering(question):
        stage.value = AUTO  # 承認の画面が出ている間に、モードを自動へ下げた
        assert w.device.link.lines.count("free -m") == 0  # 画面が出ている間は、まだ送っていない
        return port.ApprovalChoice.APPROVE

    w = worlds(brain=Brain(), stage=SEMI, human=FakeHuman(approval=approve_while_lowering),
               scripts={**BASE, "df -h": {"output": "x\r\n"}, "free -m": {"output": "y\r\n"}, "uptime": {"output": "z\r\n"}})
    w.brain.respond["next_step"] = flipper(stage, SEMI, MANUAL, None)
    # 3つ目の次の一手では書き換えない（自動に下げたのは承認の画面が出ている間。そのまま自動が効く）
    outcome = w.run(stage_reader=stage)
    assert outcome.exit_code == 0
    asked = [q for q in w.human.questions if isinstance(q, port.ApprovalQuestion)]
    assert asked[0].commands == ("free -m",) and asked[0].stage == "manual"  # 出した画面は、出したときのモードのまま残った
    assert len(asked) == 1  # 3つ目の uptime は自動に下がった後の判定なので、承認は要らない
    assert [row["after"] for row in w.of("approval_stage_changed")] == ["manual", "auto"]
    assert sent_commands(w.device)[-3:] == ["df -h", "free -m", "uptime"]


def test_a_task_without_a_reader_keeps_the_start_mode_and_writes_no_stage_records(worlds):
    stage = Stage(MANUAL)  # 渡さないので、読まれない
    w = worlds(brain=Brain(), stage=SEMI, scripts={**BASE, "df -h": {"output": "x\r\n"}, "free -m": {"output": "y\r\n"}, "uptime": {"output": "z\r\n"}})
    w.brain.respond["next_step"] = flipper(stage, MANUAL, MANUAL, MANUAL)
    outcome = w.run()
    assert outcome.exit_code == 0 and stage.reads == 0
    assert w.human.approvals_asked == 0 and w.of("approval_stage_changed") == []
    assert not any(isinstance(item, pg.NoticeProgress) for item in w.progress.items)
