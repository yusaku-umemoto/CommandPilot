"""送信ゲートが、機種 cisco-ios の機器を正しく分類して送る文字を作る（REQ-47）。値は架空（アドレスは 192.0.2.0/24）。"""

from __future__ import annotations


from commandpilot.safety.classify import load_rules
from commandpilot.safety.gate import port
from commandpilot.safety.gate.gate import SendGate
from commandpilot.safety.gate.result import GateStatus
from commandpilot.safety.gate.step import SendMode, Step
from commandpilot.settings.config import ApprovalStage
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from tests.safety.gate.support import PROFILE_ID, FakeClock, FakeHuman, counter_ids, make_device, make_world, screen

HOST = "R1"


def cisco_devices(must_approve: dict[str, bool | str] | None = None, **options) -> DeviceList:
    folder = Folder("本番", llm_profiles=model.LlmPermission(model.LIST_MODE, (PROFILE_ID,)))
    if must_approve:
        folder.must_approve = {**folder.must_approve, **must_approve}
    return DeviceList(
        roots=[folder],
        devices=[
            make_device("r1", ("本番",), host="192.0.2.31", hostname=HOST, platform="cisco-ios", **options),
            make_device("srv1", ("本番",), host="192.0.2.32", hostname="srv1"),
        ],
    )


def cisco_gate(human=None, *, stage: ApprovalStage = ApprovalStage.SEMI_AUTO, must_approve: dict[str, bool | str] | None = None, **options):
    human = human if human is not None else FakeHuman()
    protected, config = make_world(stage=stage, devices=cisco_devices(must_approve, **options))
    gate = SendGate(
        rules=load_rules("cisco-ios"), protected=protected, config=config, human=human, clock=FakeClock(), id_factory=counter_ids(), task_id="task-1"
    )
    return gate, human


def evaluate(gate, commands, prompt="R1#", device="r1", **kw):
    commands = (commands,) if isinstance(commands, str) else tuple(commands)
    if len(commands) > 1:
        kw["mode"] = SendMode.BATCH
    return gate.evaluate(Step(device, commands, **kw), screen(prompt))


def test_a_cisco_device_gets_no_marker_even_when_the_shell_is_bash():
    gate, _ = cisco_gate(shell="bash")
    result = evaluate(gate, "show version")
    assert result.status is GateStatus.READY
    (line,) = result.send
    assert line.text == "show version" and line.marker_id is None
    assert "printf" not in line.text


def test_a_linux_device_in_the_same_list_still_gets_the_marker():
    gate, _ = cisco_gate()
    protected, config = make_world(devices=cisco_devices())
    linux_gate = SendGate(
        rules=load_rules("linux"), protected=protected, config=config, human=FakeHuman(), clock=FakeClock(), id_factory=counter_ids()
    )
    result = linux_gate.evaluate(Step("srv1", ("ls /tmp",)), screen("srv1#"))
    assert result.status is GateStatus.READY
    assert result.send[0].marker_id is not None and "printf" in result.send[0].text
    assert gate is not linux_gate


def test_the_read_commands_of_cisco_are_sent_without_asking_in_the_semi_auto_stage():
    gate, human = cisco_gate()
    for command in ("show version", "sh run", "term len 0", "show ip interface brief | include up"):
        result = evaluate(gate, command)
        assert result.status is GateStatus.READY, command
        assert result.lines[0].category.value == "read", command
    assert human.approvals_asked == 0


def test_shutdown_in_config_if_is_a_change_with_the_connection_loss_mark_and_asks_in_the_semi_auto_stage():
    gate, human = cisco_gate()
    result = evaluate(gate, "shutdown", prompt="R1(config-if)#")
    assert result.status is GateStatus.READY  # 偽の人は承認する
    assert human.approvals_asked == 1
    question = human.of_type(port.ApprovalQuestion)[0]
    assert question.lines[0].category == "change" and "接続が切れるおそれ" in question.lines[0].marks
    assert result.lines[0].category.value == "change"


def test_a_show_command_at_a_config_prompt_is_not_read_and_asks():
    gate, human = cisco_gate()
    result = evaluate(gate, "sh run", prompt="R1(config)#")
    assert result.lines[0].category.value == "change" and human.approvals_asked == 1


def test_do_show_in_config_mode_is_read_and_sent_without_asking():
    gate, human = cisco_gate()
    result = evaluate(gate, "do show ip route", prompt="R1(config)#")
    assert result.status is GateStatus.READY and human.approvals_asked == 0


def test_the_modes_inside_a_batch_follow_the_gate_decision():
    gate, human = cisco_gate()
    result = evaluate(gate, ["conf t", "interface Gi0/1", "shutdown"])
    assert [line.category.value for line in result.lines] == ["change", "change", "change"]
    assert [bool(line.marks) for line in result.lines] == [False, False, True]
    assert human.approvals_asked == 1
    assert "接続が切れるおそれ" in human.of_type(port.ApprovalQuestion)[0].lines[2].marks


def test_a_batch_after_tclsh_is_unknown_and_asks():
    gate, human = cisco_gate()
    result = evaluate(gate, ["tclsh", "puts hello"])
    assert [line.category.value for line in result.lines] == ["unknown", "unknown"]
    assert all(line.opaque for line in result.lines) and human.approvals_asked == 1


def test_wr_e_with_a_reply_in_the_auto_stage_is_asked_as_danger():
    gate, human = cisco_gate(stage=ApprovalStage.AUTO)
    result = evaluate(gate, "wr e", reply="")
    assert result.lines[0].category.value == "danger"
    assert human.approvals_asked == 1
    assert human.of_type(port.ApprovalQuestion)[0].lines[0].category == "danger"
    assert result.status is GateStatus.READY


def test_wr_e_without_approval_is_stopped_in_the_auto_stage():
    gate, _ = cisco_gate(FakeHuman(approval=port.ApprovalChoice.DECLINE), stage=ApprovalStage.AUTO)
    result = evaluate(gate, "wr e", reply="")
    assert result.status is not GateStatus.READY and result.lines[0].category.value == "danger"


def test_configure_memory_and_its_short_forms_are_danger_and_ask_even_in_the_auto_stage():
    for command in ("configure memory", "conf mem", "conf net", "conf rep flash:x", "configure overwrite-network"):
        gate, human = cisco_gate(stage=ApprovalStage.AUTO)
        result = evaluate(gate, command, reply="")
        assert result.lines[0].category.value == "danger", command
        assert human.approvals_asked == 1, command
        assert human.of_type(port.ApprovalQuestion)[0].lines[0].category == "danger"
    gate, human = cisco_gate()
    assert evaluate(gate, "conf t").lines[0].category.value == "change"


def test_a_session_end_command_is_a_change_with_the_connection_loss_mark_and_asks():
    for command in ("logout", "lo", "exit", "quit", "disconnect"):
        gate, human = cisco_gate()
        result = evaluate(gate, command)
        assert result.lines[0].category.value == "change" and human.approvals_asked == 1, command
        assert "接続が切れるおそれ" in human.of_type(port.ApprovalQuestion)[0].lines[0].marks, command


def test_exit_in_a_config_prompt_is_a_change_without_a_mark():
    gate, human = cisco_gate()
    result = evaluate(gate, "exit", prompt="R1(config-if)#")
    assert result.lines[0].category.value == "change" and human.of_type(port.ApprovalQuestion)[0].lines[0].marks == ()


def test_a_batch_with_an_end_and_then_an_exit_marks_the_last_line():
    gate, human = cisco_gate()
    result = evaluate(gate, ["configure terminal", "end", "exit"])
    assert [bool(line.marks) for line in result.lines] == [False, False, True]
    assert "接続が切れるおそれ" in human.of_type(port.ApprovalQuestion)[0].lines[2].marks


def test_tcl_prompt_lines_are_opaque_and_the_judge_is_not_asked():
    gate, human = cisco_gate()
    result = evaluate(gate, "puts x", prompt="R1(tcl)#")
    assert result.lines[0].category.value == "unknown" and result.lines[0].opaque and human.approvals_asked == 1


def test_guestshell_is_opaque():
    gate, human = cisco_gate()
    result = evaluate(gate, "guestshell run bash")
    assert result.lines[0].opaque and result.lines[0].category.value == "unknown" and human.approvals_asked == 1


def test_terminal_monitor_is_refused_as_never_ending_with_an_example():
    gate, human = cisco_gate()
    result = evaluate(gate, "terminal monitor")
    assert result.status is GateStatus.REFUSED and human.approvals_asked == 0
    assert [(e.before, e.after) for e in result.never_ends_examples] == [("terminal monitor", "show logging")]


def test_in_a_tcl_prompt_a_show_line_with_a_hidden_reload_asks_for_approval():
    """R1(tcl)# では、; が区切り・[ ] がコマンドの実行になる。読み取りの一覧に当てず、半自動の段階でも承認を聞く。"""
    for command in ("show version", "show version; reload", "show version [exec reload]"):
        gate, human = cisco_gate()
        result = evaluate(gate, command, prompt="R1(tcl)#")
        # ; の後ろの reload は区切って分類するので危険（2026-12-09 のバグ調査の直し）。どちらでも承認を聞く
        assert result.lines[0].category.value == ("danger" if ";" in command else "unknown"), command
        assert human.approvals_asked == 1, command
        assert result.lines[0].category.value != "read"


def test_in_a_tcl_prompt_a_declined_approval_stops_the_line():
    gate, human = cisco_gate(FakeHuman(approval=port.ApprovalChoice.DECLINE))
    result = evaluate(gate, "show version; reload", prompt="R1(tcl)#")
    assert result.status is not GateStatus.READY and human.approvals_asked == 1


def test_in_a_mode_without_config_a_read_line_asks_in_every_mode_name():
    for prompt in ("R1(cs-server)#", "R1(cfg-crypto-trans)#", "R1(ca-trustpoint)#"):
        gate, human = cisco_gate()
        result = evaluate(gate, "sh run", prompt=prompt)
        assert result.lines[0].category.value == "unknown" and human.approvals_asked == 1, prompt


def test_the_read_judge_part_accepts_cisco_ios_from_version_2_and_still_refuses_other_spellings():
    """判定役の部品は版2で cisco-ios を受ける（1回目は断っていた）。綴り違い（cisco_ios）や知らない機種は今までどおり断る。"""
    import pytest
    from pydantic import ValidationError

    from commandpilot.parts.read_judge.part import ReadJudgeInput

    assert ReadJudgeInput(command="ping 192.0.2.1", os_kind="linux").os_kind == "linux"
    assert ReadJudgeInput(command="ping 192.0.2.1", os_kind="cisco-ios").os_kind == "cisco-ios"
    for bad in ("cisco_ios", "windows"):
        with pytest.raises(ValidationError):
            ReadJudgeInput(command="ping 192.0.2.1", os_kind=bad)


def test_the_prompt_mode_comes_from_the_last_line_too():
    """覚えているプロンプトにモードが無くても、最後の行が設定モードなら設定モードとして分類する（安全側）。"""
    from commandpilot.safety.gate.gate import _prompt_mode
    from commandpilot.safety.gate.screen import ScreenState
    from commandpilot.terminal.completion.prompt import learn_prompt

    plain = learn_prompt("R1#")
    assert plain is not None and plain.mode is None
    assert _prompt_mode(ScreenState(last_line="R1(config-if)#", prompt=plain)) == "config-if"
    assert _prompt_mode(ScreenState(last_line="R1#", prompt=plain)) is None
    config = learn_prompt("R1(config)#")
    assert _prompt_mode(ScreenState(last_line="R1#", prompt=config)) == "config"
    assert _prompt_mode(ScreenState(last_line="R1(tcl)#", prompt=config)) == "config"


# ---- REQ-50：write network は URL が無くても外への送信の印が付き、必ず承認の「外への送信」で OK が要る ----


def test_wr_net_in_the_auto_stage_asks_once_because_of_the_outbound_mark():
    gate, human = cisco_gate(stage=ApprovalStage.AUTO)
    result = evaluate(gate, "wr net")
    assert result.status is GateStatus.READY  # 偽の人は承認する
    assert result.lines[0].category.value == "change"
    assert human.approvals_asked == 1
    question = human.of_type(port.ApprovalQuestion)[0]
    assert "外部への送信" in question.lines[0].marks
    assert result.approval.reason_codes == ("must_outbound",)
    assert any("外部への送信は承認必須です" in reason for reason in question.need_reasons)


def test_wr_net_in_the_auto_stage_is_sent_without_asking_when_the_outbound_must_approve_is_off():
    gate, human = cisco_gate(stage=ApprovalStage.AUTO, must_approve={model.APPROVE_OUTBOUND: False})
    result = evaluate(gate, "wr net")
    assert result.status is GateStatus.READY
    assert result.lines[0].category.value == "change" and result.lines[0].marks  # 印は付いたまま。OK を求めた理由が印だったことの比べ
    assert human.approvals_asked == 0


def test_wr_mem_in_the_auto_stage_is_still_sent_without_asking():
    gate, human = cisco_gate(stage=ApprovalStage.AUTO)
    result = evaluate(gate, "wr mem")
    assert result.status is GateStatus.READY
    assert result.lines[0].category.value == "change" and not result.lines[0].marks
    assert human.approvals_asked == 0
