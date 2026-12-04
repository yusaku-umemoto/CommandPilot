"""機種 cisco-ios の小さな直し（REQ-49）：% の直後に空白が無いエラーの形・configure だけの行に付けた答え。値はすべて架空（アドレスは 192.0.2.0/24）。

偽の端末（FakeDevice）と偽の人だけを使う。
"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import load_rules
from commandpilot.safety.gate import exit_check, port, reasons
from commandpilot.safety.gate.gate import SendGate
from commandpilot.safety.gate.result import GateStatus
from commandpilot.safety.gate.run_result import RunStatus
from commandpilot.safety.gate.step import Step
from commandpilot.settings.config import ApprovalStage
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.run_support import make_run_gate
from tests.safety.gate.support import PROFILE_ID, FakeClock, FakeHuman, counter_ids, make_device, make_world, screen

REGISTERED = "R1.example.net"
QUESTION = "Configuring from terminal, memory, or network [terminal]? "


def verdict(output: str, *, last: bool = True):
    found = exit_check.find_device_error(output, rules=load_rules("cisco-ios"))
    return found, exit_check.device_error_verdict(found, last=last)


# ---- エラーの形：% の直後に空白が無い形 ----


@pytest.mark.parametrize(("line", "pattern"), [
    ("%Error opening flash:/x (No such file or directory)", "%Error"),
    ("%Invalid input detected at '^' marker.", "%Invalid"),
    ("%Bad IP address", "%Bad"),
    ("%Unknown command or computer name", "%Unknown"),
    ("%Incomplete command.", "%Incomplete"),
    ("%Ambiguous command:  \"sh\"", "%Ambiguous"),
    ("   %Error opening tftp://192.0.2.50/x (Timed out)", "%Error"),
])
def test_a_percent_form_without_a_space_is_unexpected_and_returns_only_the_form(line, pattern):
    found, result = verdict(f"copy tftp: flash:\r\n{line}\r\nR1#")
    assert found == pattern
    assert result.status == exit_check.UNEXPECTED and pattern in result.text
    assert line not in result.text


@pytest.mark.parametrize("line", [
    "% Invalid input detected at '^' marker.", "% Incomplete command.", "% Ambiguous command: \"sh\"", "% Unknown command", "% Bad IP address",
    "% Error opening flash:/x", "% Invalid argument",
])
def test_the_seven_forms_with_a_space_are_still_unexpected(line):
    found, result = verdict(line + "\r\n")
    assert found is not None and line.startswith(found) and result.status == exit_check.UNEXPECTED


@pytest.mark.parametrize("output", [
    "%SYS-5-CONFIG_I: Configured from console by admin\r\n",
    "*Nov 18 10:00:00: %SYS-5-CONFIG_I: Configured from console by admin\r\n",
    "%ERROR-3-FAKE: x\r\n",
    "   %LINEPROTO-5-UPDOWN: Line protocol on Interface Gi0/1, changed state to up\r\n",
    "%error opening flash:/x\r\n",  # 小文字は機器の決まった文ではない
    "%invalid input\r\n",
    "the output says %Error opening in the middle\r\n",  # 行の頭ではない
    "x%Error opening\r\n",
])
def test_a_log_line_a_lower_case_form_and_a_middle_form_are_expected(output):
    found, result = verdict(output)
    assert found is None and result.status == exit_check.EXPECTED, output


def test_a_log_line_does_not_hide_an_error_line_after_it():
    found, _ = verdict("%SYS-5-CONFIG_I: Configured from console\r\n%Error opening flash:/x\r\n")
    assert found == "%Error"


# ---- 偽の端末：エラーの形の検査 ----


def cisco_devices(hostname: str | None = REGISTERED) -> DeviceList:
    folder = Folder("本番", llm_profiles=model.LlmPermission(model.LIST_MODE, (PROFILE_ID,)))
    return DeviceList(roots=[folder], devices=[make_device("core1", ("本番",), host="192.0.2.31", hostname=hostname, platform="cisco-ios")])


@pytest.fixture
def cisco_world(tmp_path):
    devices: list[FakeDevice] = []

    def make(*, prompt: str = "R1# ", **options):
        device = FakeDevice(prompt=prompt, kind="telnet")
        devices.append(device)
        return make_run_gate(device, tmp_path, devices=cisco_devices(), rules=load_rules("cisco-ios"), **options)

    yield make
    for device in devices:
        device.close()


def test_a_percent_error_without_a_space_in_the_output_finishes_as_unexpected(cisco_world):
    w = cisco_world()
    w.device.script("show flash:/x", output="%Error opening flash:/x (No such file or directory)\r\n")
    result = w.run(Step("core1", ("show flash:/x",)))
    assert result.status is RunStatus.UNEXPECTED and result.stop is None
    (line,) = result.lines
    assert line.exit_status == "unexpected" and "%Error" in line.exit_text


def test_a_log_line_in_the_output_is_still_expected_on_the_fake_device(cisco_world):
    w = cisco_world()
    w.device.script("show logging", output="%SYS-5-CONFIG_I: Configured from console\r\n")
    result = w.run(Step("core1", ("show logging",)))
    assert result.status is RunStatus.FINISHED and result.lines[0].exit_status == "expected"


# ---- configure だけの行に付けた答え：送信ゲートの判定 ----


def cisco_gate(human=None, *, stage: ApprovalStage = ApprovalStage.SEMI_AUTO):
    human = human if human is not None else FakeHuman()
    protected, config = make_world(stage=stage, devices=cisco_devices())
    gate = SendGate(rules=load_rules("cisco-ios"), protected=protected, config=config, human=human, clock=FakeClock(), id_factory=counter_ids(),
                    task_id="task-1")
    return gate, human


def evaluate(gate, command, reply=None, prompt="R1#"):
    return gate.evaluate(Step("core1", (command,), reply=reply), screen(prompt))


@pytest.mark.parametrize("command", ["configure", "conf", "co"])
@pytest.mark.parametrize("reply", ["memory", "mem", "network", "overwrite-network"])
def test_configure_with_a_dangerous_reply_is_danger_and_asks_once_in_the_auto_stage(command, reply):
    gate, human = cisco_gate(stage=ApprovalStage.AUTO)
    result = evaluate(gate, command, reply)
    assert result.status is GateStatus.READY
    assert result.lines[0].category.value == "danger"
    assert human.approvals_asked == 1
    (question,) = human.of_type(port.ApprovalQuestion)
    assert question.lines[0].category == "danger"
    assert any("危険" in text for text in question.need_reasons)
    assert result.approval.required is True


def test_a_declined_approval_for_configure_with_a_dangerous_reply_does_not_send():
    gate, human = cisco_gate(FakeHuman(approval=port.ApprovalChoice.DECLINE), stage=ApprovalStage.AUTO)
    result = evaluate(gate, "configure", "memory")
    assert result.status is not GateStatus.READY and human.approvals_asked == 1
    assert result.lines[0].category.value == "danger"


@pytest.mark.parametrize("reply", ["terminal", "t", "", None])
def test_configure_with_terminal_or_an_empty_reply_stays_a_change(reply):
    gate, human = cisco_gate(stage=ApprovalStage.AUTO)
    result = evaluate(gate, "configure", reply)
    assert result.status is GateStatus.READY and result.lines[0].category.value == "change"
    assert human.approvals_asked == 0  # 自動の段階で、変更は聞かない
    assert result.approval.required is False


def test_a_change_in_the_semi_auto_stage_asks_but_the_reason_has_no_danger_when_the_reply_is_terminal():
    gate, human = cisco_gate()
    result = evaluate(gate, "configure", "terminal")
    assert result.lines[0].category.value == "change" and human.approvals_asked == 1
    assert not any("危険" in text for text in human.of_type(port.ApprovalQuestion)[0].need_reasons)
    assert not any("危険" in text for text in result.approval.reasons)


def test_conf_t_and_show_version_are_not_changed_by_a_reply():
    gate, _ = cisco_gate(stage=ApprovalStage.AUTO)
    for command, category in (("conf t", "change"), ("show version", "read")):
        for reply in (None, "memory"):
            assert evaluate(gate, command, reply).lines[0].category.value == category, (command, reply)


def test_a_different_reply_makes_a_different_approval_binding():
    gate, _ = cisco_gate(stage=ApprovalStage.AUTO)
    plain = evaluate(gate, "configure", None)
    dangerous = evaluate(gate, "configure", "memory")
    assert plain.approval.binding_hash != dangerous.approval.binding_hash


# ---- 偽の端末：実際に送る ----


def _configure_device(w, *, answered: list[str] | None = None) -> None:  # noqa: ANN001
    """configure を受け取ると設定の読み込み元の質問を出し、次の1行（答え）を受けて設定モードに入る機器にする。"""

    def handler(device, line: str, marker: str | None) -> None:  # noqa: ANN001
        def got(reply: str) -> None:
            if answered is not None:
                answered.append(reply)
            device.say(reply + "\r\nEnter configuration commands, one per line.  End with CNTL/Z.\r\nR1(config)# ")

        device.next_line = got
        device.say(line + "\r\n" + QUESTION)

    w.device.script("configure", handler=handler)


def test_configure_with_a_dangerous_reply_asks_twice_and_the_reply_question_is_danger(cisco_world):
    w = cisco_world(stage=ApprovalStage.AUTO)
    answered: list[str] = []
    _configure_device(w, answered=answered)
    result = w.run(Step("core1", ("configure",), reply="memory"))
    assert result.status is RunStatus.FINISHED and result.reply_sent is True
    assert answered == ["memory"]
    questions = w.human.of_type(port.ApprovalQuestion)
    assert len(questions) == 2  # コマンドと答え
    assert questions[0].reply_to is None and questions[0].lines[0].category == "danger"
    assert questions[1].reply == "memory" and questions[1].lines[0].category == "danger"
    assert any("危険" in text for text in questions[1].need_reasons)


def test_a_declined_reply_approval_for_configure_memory_is_not_sent(cisco_world):
    w = cisco_world(stage=ApprovalStage.AUTO, human=FakeHuman(approval=[port.ApprovalChoice.APPROVE, port.ApprovalChoice.DECLINE]))
    answered: list[str] = []
    _configure_device(w, answered=answered)
    result = w.run(Step("core1", ("configure",), reply="network"))
    assert result.status is RunStatus.STOPPED and result.reply_sent is False
    assert answered == []


def test_configure_with_a_terminal_reply_in_the_auto_stage_asks_nobody(cisco_world):
    w = cisco_world(stage=ApprovalStage.AUTO)
    answered: list[str] = []
    _configure_device(w, answered=answered)
    result = w.run(Step("core1", ("configure",), reply="terminal"))
    assert result.status is RunStatus.FINISHED and result.reply_sent is True and answered == ["terminal"]
    assert w.human.approvals_asked == 0


def test_configure_without_a_reply_is_handed_to_a_human_when_the_question_appears(cisco_world):
    w = cisco_world(stage=ApprovalStage.AUTO)
    answered: list[str] = []
    _configure_device(w, answered=answered)
    result = w.run(Step("core1", ("configure",)))
    assert result.status is RunStatus.HANDED_OVER and result.waiting == "confirm"
    assert result.stop.code == reasons.CONFIRM_NO_REPLY
    assert result.reply_sent is False and answered == []
    assert w.human.approvals_asked == 0
