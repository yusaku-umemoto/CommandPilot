"""OK が要るかの表（ADR-0015 決定1〜3。REQ-37）。

期待値は、ADR の表を、このテストの中に別に書いて比べる（実装の表を写さない）。
3つの段階 × 4つの分類 × 印（なし・外への送信・接続が切れるおそれ・重い読み取り）× 必ず承認の4項目のオン・オフ を、全部の組み合わせで流す。
"""

from __future__ import annotations

import itertools

import pytest

from commandpilot.safety.classify import Category, Classification, Mark
from commandpilot.safety.gate import approval
from commandpilot.safety.gate.port import ApprovalChoice, ApprovalQuestion
from commandpilot.settings.config import ApprovalStage, ApprovalUnit
from commandpilot.settings.devices import model
from tests.safety.gate.support import FakeHuman, judge, make_gate

R, C, D, U = Category.READ, Category.CHANGE, Category.DANGER, Category.UNKNOWN
MANUAL, SEMI, AUTO = ApprovalStage.MANUAL, ApprovalStage.SEMI_AUTO, ApprovalStage.AUTO
ITEMS = model.MUST_APPROVE_ITEMS  # unknown・outbound・disconnect_risk・dangerous・hop

MARK_SETS = {
    "none": (),
    "outbound": (Mark.EXTERNAL_SEND,),
    "loss": (Mark.CONNECTION_LOSS,),
    "heavy": (Mark.HEAVY_READ,),
}


def line(category: Category, marks: tuple[Mark, ...]) -> Classification:
    return Classification(command="x", category=category, marks=marks, reasons=())


def expected_need(stage: ApprovalStage, category: Category, mark_name: str, must: dict[str, bool]) -> bool:
    """ADR-0015 決定1 の表（別に書いたもの）。"""
    if stage is MANUAL:
        need = True
    elif stage is SEMI:
        need = category in (C, D, U)
    else:  # 自動：必ず承認の項目だけ
        need = (category is D and must["dangerous"]) or (category is U and must["unknown"])
    if mark_name == "outbound" and must["outbound"]:
        need = True
    if mark_name == "loss" and must["disconnect_risk"]:
        need = True
    return need  # 重い読み取り・秘密ファイルの印は要否を変えない


MUST_PATTERNS = [dict(zip(ITEMS, bits, strict=True)) for bits in itertools.product([True, False], repeat=len(ITEMS))]  # hop（乗り込み）は分類と段階の表には効かないので、どの組み合わせでも結果は同じ


@pytest.mark.parametrize("must", MUST_PATTERNS, ids=lambda m: "".join("1" if m[i] else "0" for i in ITEMS))
@pytest.mark.parametrize("mark_name", list(MARK_SETS))
@pytest.mark.parametrize("category", [R, C, D, U], ids=lambda c: c.value)
@pytest.mark.parametrize("stage", [MANUAL, SEMI, AUTO], ids=lambda s: s.value)
def test_the_whole_table(stage, category, mark_name, must):
    need = approval.decide(stage, [line(category, MARK_SETS[mark_name])], must)
    assert need.required is expected_need(stage, category, mark_name, must)
    assert need.heavy_read is (mark_name == "heavy")
    assert bool(need.reasons) is need.required
    assert need.must_off == tuple(model.MUST_APPROVE_LABELS[i] for i in ITEMS if not must[i])


@pytest.mark.parametrize("stage", [MANUAL, SEMI, AUTO])
def test_the_secret_file_mark_does_not_change_the_need(stage):
    plain = approval.decide(stage, [line(R, ())], dict.fromkeys(ITEMS, True))
    secret = approval.decide(stage, [line(R, (Mark.SECRET_FILE,))], dict.fromkeys(ITEMS, True))
    assert plain.required is secret.required


def test_a_missing_must_approve_item_counts_as_on():
    need = approval.decide(AUTO, [line(D, ())], {})
    assert need.required is True


def test_the_table_for_the_three_stages_at_a_glance():
    """半自動の既定：読み取りは要らず、変更・危険・わからないは要る。自動は必ず承認だけ。手動はすべて。"""
    must = dict.fromkeys(ITEMS, True)
    rows = {stage: [approval.decide(stage, [line(c, ())], must).required for c in (R, C, D, U)] for stage in (MANUAL, SEMI, AUTO)}
    assert rows == {MANUAL: [True, True, True, True], SEMI: [False, True, True, True], AUTO: [False, False, True, True]}


def test_semi_auto_asks_for_danger_and_unknown_even_when_their_must_approve_is_off():
    must = dict.fromkeys(ITEMS, False)
    assert approval.decide(SEMI, [line(D, ())], must).required is True
    assert approval.decide(SEMI, [line(U, ())], must).required is True
    assert approval.decide(AUTO, [line(D, ())], must).required is False
    assert approval.decide(AUTO, [line(U, ())], must).required is False  # オフなら、わからないは変更と同じ


# ---- 続けて送るまとまり ----


def test_a_batch_needs_ok_when_any_line_needs_it_and_names_the_line():
    must = dict.fromkeys(ITEMS, True)
    need = approval.decide(SEMI, [line(R, ()), line(C, ()), line(R, ())], must)
    assert need.required is True
    assert len(need.reasons) == 1 and need.reasons[0].text.startswith("2行目：")


def test_a_batch_of_reads_needs_no_ok_in_semi_auto():
    assert approval.decide(SEMI, [line(R, ()), line(R, (Mark.HEAVY_READ,))], dict.fromkeys(ITEMS, True)).required is False


def test_the_heaviest_line_is_shown():
    lines = [line(R, ()), line(D, ()), line(C, ())]
    assert approval.heaviest(lines) is lines[1]
    assert approval.heaviest([line(C, ()), line(U, ())]).category is U


# ---- 単位 ----


def test_per_plan_unit_is_asked_per_step_and_says_so():
    need = approval.decide(SEMI, [line(C, ())], dict.fromkeys(ITEMS, True), ApprovalUnit.PER_PLAN)
    assert need.unit_configured is ApprovalUnit.PER_PLAN and need.unit_effective is ApprovalUnit.PER_STEP
    assert "計画ごと" in need.unit_note and "ステップごと" in need.unit_note
    same = approval.decide(SEMI, [line(C, ())], dict.fromkeys(ITEMS, True), ApprovalUnit.PER_STEP)
    assert same.unit_note == ""


# ---- 本物のコマンドで、ゲートを通した表 ----

REAL = {
    "read": "ls /var/log",
    "change": "touch /tmp/x",
    "danger": "reboot",
    "unknown": "frobnicate x",
    "outbound": "scp f 192.0.2.1:/tmp/f",
    "loss": "ip link set eth0 down",
    "heavy": "find /",
}


@pytest.mark.parametrize("stage", [MANUAL, SEMI, AUTO], ids=lambda s: s.value)
@pytest.mark.parametrize("name", list(REAL))
def test_real_commands_through_the_gate_ask_as_the_table_says(stage, name):
    human = FakeHuman()
    gate, _, _ = make_gate(human, stage=stage)
    result = judge(gate, REAL[name])
    line_result = result.lines[0]
    must = dict.fromkeys(ITEMS, True)  # 本番のフォルダは引き継ぎ（すべてオン）
    mark_name = {"outbound": "outbound", "loss": "loss", "heavy": "heavy"}.get(name, "none")
    assert (human.approvals_asked == 1) is expected_need(stage, line_result.category, mark_name, must)
    assert result.ready  # 偽の人は OK を返す


def test_the_question_carries_everything_the_adr_asks_for():
    human = FakeHuman()
    gate, _, _ = make_gate(human, stage=SEMI, root_must={"dangerous": False})
    result = judge(gate, "touch /tmp/x")
    (question,) = human.of_type(ApprovalQuestion)
    assert question.device == "core1" and question.hostname == "core-sw01.example.local"
    assert question.stage == "semi_auto" and question.stage_label == "半自動"
    assert question.unit_configured == "per_step" and question.unit_effective == "per_step"
    assert question.commands == ("touch /tmp/x",)
    assert question.send_texts == (result.send[0].text,) and "commandpilot-end" in question.send_texts[0]  # 目印つき
    assert question.lines[0].category_label == "変更" and question.lines[0].reasons
    assert question.need_reasons and question.must_off == ("危険",)  # オフにしている必ず承認の項目
    assert question.heavy_read is False


def test_the_heavy_mark_is_shown_in_the_question_and_the_result():
    human = FakeHuman()
    gate, _, _ = make_gate(human, stage=MANUAL)
    result = judge(gate, "find /")
    assert human.of_type(ApprovalQuestion)[0].heavy_read is True and result.approval.heavy_read is True


def test_a_heavy_read_in_semi_auto_is_sent_with_the_mark_and_no_question():
    human = FakeHuman()
    gate, _, _ = make_gate(human, stage=SEMI)
    result = judge(gate, "find /")
    assert result.ready and human.questions == [] and result.approval.heavy_read is True and result.approval.required is False


# ---- 必ず承認：フォルダの引き継ぎ・その場で打つ接続 ----


def test_the_must_approve_off_of_the_parent_folder_is_inherited_by_the_child_folder():
    gate, human, _ = make_gate(stage=AUTO, root_must={"dangerous": False})  # 本番でオフ。コアは引き継ぐ
    assert judge(gate, "reboot", device="core1").ready and human.approvals_asked == 0
    assert judge(gate, "reboot", device="web01", prompt="web01#").ready and human.approvals_asked == 0


def test_a_child_folder_can_turn_it_back_on():
    gate, human, _ = make_gate(stage=AUTO, root_must={"dangerous": False}, child_must={"dangerous": True})
    judge(gate, "reboot", device="core1")  # コアでオンに戻した
    assert human.approvals_asked == 1
    judge(gate, "reboot", device="web01", prompt="web01#")  # 本番直下はオフのまま
    assert human.approvals_asked == 1


def test_the_off_does_not_spread_to_another_root_folder():
    gate, human, _ = make_gate(stage=AUTO, root_must={"dangerous": False})
    judge(gate, "reboot", device="lab1", prompt="LAB-SW01#")  # 検証は本番の設定を引き継がない（既定はすべてオン）
    assert human.approvals_asked == 1


def test_all_four_items_can_be_turned_off_and_auto_then_asks_nothing():
    off = dict.fromkeys(ITEMS, False)
    gate, human, _ = make_gate(stage=AUTO, root_must=off)
    for command in ("reboot", "frobnicate x", "scp f 192.0.2.1:/tmp/f", "ip link set eth0 down", "touch /tmp/x"):
        assert judge(gate, command).ready
    assert human.questions == []


def test_a_must_approve_lowered_by_hand_does_not_take_effect_until_confirmed_on_screen():
    """手で下げた値（ファイルだけ）は効かない。保護された設定の「今効いている値」を使う。"""
    from commandpilot.safety.gate.gate import SendGate
    from commandpilot.safety.protected import guard
    from commandpilot.safety.protected.history import SavedState
    from commandpilot.settings.config import Comfort, Config, Safety
    from tests.safety.gate.support import FakeClock, counter_ids, default_rules, sample_devices

    from commandpilot.safety.protected import values
    from tests.safety.gate.support import screen, step

    devices = sample_devices(root_must={"dangerous": False})  # ファイルでは下げてある
    config = Config(safety=Safety(approval_stage=AUTO), comfort=Comfort())
    # 画面で保存した記録は、段階を自動にしたものだけ（必ず承認の「危険」をオフにした記録は無い）
    saved = SavedState(recorded={values.key_of(values.CONFIG_PLACE, values.S_APPROVAL_STAGE): "auto"})
    protected = guard.compute(config, devices, saved)
    human = FakeHuman()
    gate = SendGate(rules=default_rules(), protected=protected, config=config, human=human, clock=FakeClock(), id_factory=counter_ids())
    result = gate.evaluate(step("reboot"), screen())
    assert result.approval.stage == "auto"
    assert human.approvals_asked == 1 and result.ready  # 手で下げた値は効かず、危険は必ず承認のまま、聞いた

    # 段階も手で下げただけのとき：保存した値（半自動）のほうが厳しいので、そちらが効く
    protected = guard.compute(config, devices, SavedState())
    gate = SendGate(rules=default_rules(), protected=protected, config=config, human=FakeHuman(), clock=FakeClock(), id_factory=counter_ids())
    assert gate.evaluate(step("touch /tmp/x"), screen()).approval.stage == "semi_auto"

    # 画面で確かめた（保存した）あとは効く
    saved = SavedState(recorded={
        values.key_of(values.CONFIG_PLACE, values.S_APPROVAL_STAGE): "auto",
        values.key_of(values.folder_place(("本番",)), "must_approve.dangerous"): False,
        # 機器は、保存した置き場所で引く（記録が無い機器は、すべてオンの初期値）
        **{values.key_of(values.device_place(d.name), values.D_FOLDER): model.folder_text(d.folder) for d in devices.devices},
    })
    protected = guard.compute(config, devices, saved)
    human = FakeHuman()
    gate = SendGate(rules=default_rules(), protected=protected, config=config, human=human, clock=FakeClock(), id_factory=counter_ids())
    assert gate.evaluate(step("reboot"), screen()).ready and human.approvals_asked == 0


def test_an_adhoc_connection_has_every_must_approve_on_and_no_llm_permission():
    from commandpilot.safety.gate.step import Step
    from tests.safety.gate.support import screen

    gate, human, _ = make_gate(stage=AUTO, root_must=dict.fromkeys(ITEMS, False))
    result = gate.evaluate(Step("adhoc-box", ("reboot",), adhoc=True), screen("box#"))
    assert human.approvals_asked == 1 and result.ready
    assert result.llm.allowed is False and "adhoc_connection" in result.llm.reasons
    assert result.target.status == "unverified"


def test_an_unknown_device_is_refused_unless_adhoc():
    gate, human, _ = make_gate()
    result = judge(gate, "ls", device="no-such")
    assert result.status.value == "refused" and result.stop.code == "unknown_device" and human.questions == []


def test_an_approval_answer_other_than_the_exact_approve_does_not_pass():
    """人に聞く口が、承認の列挙以外（真偽値・文字）を返しても、通さない。"""
    for odd in (True, "yes", 1, "approve"):
        human = FakeHuman(approval=odd)
        gate, _, _ = make_gate(human, stage=MANUAL)
        result = judge(gate, "ls")
        assert not result.ready, odd


def test_approve_and_decline_values():
    gate, _, _ = make_gate(FakeHuman(approval=ApprovalChoice.DECLINE), stage=MANUAL)
    result = judge(gate, "ls")
    assert result.status.value == "refused" and result.stop.code == "declined"
