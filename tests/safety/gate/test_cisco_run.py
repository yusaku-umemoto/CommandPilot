"""機種 cisco-ios の機器に実際に送る処理：結果の検査（エラーの形）・終わりの判定・接続先の確かめ（REQ-48）。値はすべて架空（アドレスは 192.0.2.0/24）。

偽の端末（FakeDevice）だけを使う。目印は付けない機器なので、プロンプトが戻ったら終わりと決める。終了コードは見ない。
"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import load_rules
from commandpilot.safety.gate import exit_check, port, reasons, target
from commandpilot.safety.gate.read_judge import ReadJudgment
from commandpilot.safety.gate.run_result import CHANGE_PROMPT, RunStatus
from commandpilot.safety.gate.step import SendMode, Step
from commandpilot.settings.config import ApprovalStage
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from commandpilot.terminal.completion.prompt import learn_prompt
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.run_support import make_run_gate
from tests.safety.gate.support import PROFILE_ID, FakeHuman, make_device

REGISTERED = "R1.example.net"
INVALID = "% Invalid input detected at '^' marker.\r\n"


def cisco_devices(hostname: str | None = REGISTERED) -> DeviceList:
    folder = Folder("本番", llm_profiles=model.LlmPermission(model.LIST_MODE, (PROFILE_ID,)))
    return DeviceList(roots=[folder], devices=[make_device("core1", ("本番",), host="192.0.2.31", hostname=hostname, platform="cisco-ios")])


@pytest.fixture
def cisco_world(tmp_path):
    devices: list[FakeDevice] = []

    def make(*, prompt: str = "R1# ", hostname: str | None = REGISTERED, **options):
        device = FakeDevice(prompt=prompt, kind="telnet")
        devices.append(device)
        return make_run_gate(device, tmp_path, devices=cisco_devices(hostname), rules=load_rules("cisco-ios"), **options)

    yield make
    for device in devices:
        device.close()


def one(command: str) -> Step:
    return Step("core1", (command,))


def batch(*commands: str) -> Step:
    return Step("core1", tuple(commands), SendMode.BATCH)


# ---- エラーの形の検査（部品） ----


def verdict(output: str, **kw):
    rules = load_rules("cisco-ios")
    found = exit_check.find_device_error(output, rules=rules)
    return found, exit_check.device_error_verdict(found, last=kw.get("last", True))


@pytest.mark.parametrize("pattern", [
    "% Invalid input detected", "% Incomplete command", "% Ambiguous command", "% Unknown command", "% Bad", "% Error", "% Invalid"])
def test_each_of_the_seven_forms_is_unexpected(pattern):
    found, result = verdict(f"show foo\r\n{pattern} at something\r\nR1#")
    assert found == pattern
    assert result.status == exit_check.UNEXPECTED and pattern in result.text


def test_a_line_with_leading_spaces_and_a_marker_line_is_unexpected():
    found, result = verdict("show ver\r\n          ^\r\n   % Invalid input detected at '^' marker.\r\nR1#")
    assert found == "% Invalid input detected" and result.status == exit_check.UNEXPECTED


def test_ordinary_output_a_log_line_and_lower_case_forms_are_expected():
    for output in (
        "Cisco IOS Software, Version 15.9\r\nR1 uptime is 3 days\r\n",
        "*Nov 18 10:00:00: %SYS-5-CONFIG_I: Configured from console by admin\r\n",
        "%SYS-5-CONFIG_I: Configured\r\n",
        "% invalid input detected\r\n",  # 小文字は機器の決まった文ではない
        "the text says % Invalid input detected in the middle\r\n",  # 行の頭ではない
        "",
    ):
        found, result = verdict(output)
        assert found is None and result.status == exit_check.EXPECTED, output
        assert "機器のエラーの形の行はありません。終了コードは見ません" in result.text


def test_an_escape_sequence_or_overwrite_before_the_form_does_not_hide_it():
    found, _ = verdict("\x1b[1m% Invalid input detected at '^' marker.\x1b[0m\r\n")
    assert found == "% Invalid input detected"
    found, _ = verdict("xxxxxxxx\r% Invalid input\r\n")  # CR だけの行は上書き
    assert found == "% Invalid input" or found == "% Invalid"


def test_the_text_has_only_the_form_and_not_the_line_of_the_output():
    _, result = verdict("% Invalid input detected at '^' marker. secret-fake-value\r\n")
    assert "secret-fake-value" not in result.text and "% Invalid input detected" in result.text
    assert "続けて送ったときは、どの行のエラーかは決めません" in result.text


def test_an_earlier_line_in_a_batch_is_no_verdict_and_the_last_is_unexpected():
    found, _ = verdict("x% Invalid\r\n")
    assert found is None  # 行の頭ではない
    rules = load_rules("cisco-ios")
    found = exit_check.find_device_error("% Bad IP address\r\n", rules=rules)
    assert exit_check.device_error_verdict(found, last=False).status == exit_check.NO_VERDICT
    assert exit_check.device_error_verdict(found, last=True).status == exit_check.UNEXPECTED


def test_the_linux_exit_code_check_is_not_changed():
    linux = load_rules("linux")
    assert not exit_check.uses_device_errors(linux) and exit_check.uses_device_errors(load_rules("cisco-ios"))
    assert exit_check.find_device_error("% Invalid input detected\r\n", rules=linux) is None
    assert exit_check.check_exit_code("ls", 0, rules=linux).status == exit_check.EXPECTED
    assert exit_check.check_exit_code("ls /nope", 2, rules=linux).status == exit_check.UNEXPECTED
    assert exit_check.check_exit_code("ls", None, rules=linux).status == exit_check.NO_VERDICT


# ---- 実際に送る：終わりの判定 ----


def test_show_version_without_a_marker_finishes_at_the_prompt_and_the_line_is_expected(cisco_world):
    w = cisco_world()
    w.device.script("show version", output="Cisco IOS Software, Version 15.9\r\n")
    result = w.run(one("show version"))
    assert result.status is RunStatus.FINISHED and result.stop is None
    assert w.device.link.lines == ["show version"]  # 送った文字に目印は無い
    (line,) = result.lines
    assert line.marker_id is None and line.exit_code is None and line.exit_status == "expected"
    assert "機器のエラーの形の行はありません。終了コードは見ません" in line.exit_text
    assert "Version 15.9" in result.output


def test_an_error_form_in_the_output_is_finished_and_unexpected_with_the_form_in_the_text(cisco_world):
    w = cisco_world()
    w.device.script("show foo", output=INVALID)
    result = w.run(one("show foo"))
    assert result.status is RunStatus.UNEXPECTED and result.stop is None and result.stop_kind is None
    (line,) = result.lines
    assert line.exit_status == "unexpected" and "% Invalid input detected" in line.exit_text
    assert "% Invalid input detected" in result.stop_detail
    assert "終了コード" not in result.stop_detail.replace("終了コードは見ません", "")


def test_two_lines_sent_together_with_an_error_make_the_last_unexpected_and_the_first_no_verdict(cisco_world):
    w = cisco_world()
    w.device.script("show clock", output="10:00:00.000 UTC Wed Nov 18 2026\r\n")
    w.device.script("show foo", output=INVALID)
    result = w.run(batch("show clock", "show foo"))
    assert result.status is RunStatus.UNEXPECTED
    assert [line.exit_status for line in result.lines] == ["no_verdict", "unexpected"]
    assert "どの行のエラーかは決めません" in result.lines[1].exit_text


def test_two_lines_sent_together_without_an_error_are_both_expected(cisco_world):
    w = cisco_world()
    w.device.script("show clock", output="10:00:00.000 UTC\r\n")
    w.device.script("show users", output="    Line       User\r\n")
    result = w.run(batch("show clock", "show users"))
    assert result.status is RunStatus.FINISHED
    assert [line.exit_status for line in result.lines] == ["expected", "expected"]
    assert [line.rstrip() for line in w.device.link.lines] == ["show clock", "show users"]


def test_a_log_line_in_the_output_is_not_an_error(cisco_world):
    w = cisco_world()
    w.device.script("show logging", output="*Nov 18 10:00:00: %SYS-5-CONFIG_I: Configured from console\r\n")
    result = w.run(one("show logging"))
    assert result.status is RunStatus.FINISHED and result.lines[0].exit_status == "expected"


def test_a_more_page_is_answered_with_space_and_the_line_finishes(cisco_world):
    w = cisco_world()
    w.device.script("show running-config", pages=["page one\r\n", "page two\r\n", "page three\r\n"], pager_mark=" --More-- ")
    result = w.run(one("show running-config"))
    assert result.status is RunStatus.FINISHED
    assert w.device.chars == [" ", " "] and result.pager.pages == 2 and "--More--" not in result.output
    assert result.lines[0].exit_status == "expected"


@pytest.mark.parametrize("prompt", ["R1> ", "R1# ", "R1(config)# ", "R1(config-if)# "])
def test_it_finishes_at_each_prompt_form(cisco_world, prompt):
    w = cisco_world(prompt=prompt)
    w.device.script("show clock", output="10:00:00 UTC\r\n")
    # 設定モードの中の show は変更として承認を聞く（偽の人は承認する）。ここでは終わりの判定だけを見る
    result = w.run(one("show clock"))
    assert result.status is RunStatus.FINISHED, (prompt, result.stop)
    assert result.lines[0].exit_status == "expected"


def test_entering_config_mode_changes_the_prompt_and_the_line_still_finishes(cisco_world):
    w = cisco_world()
    w.device.script("conf t", output="Enter configuration commands, one per line.  End with CNTL/Z.\r\n", prompt="R1(config)# ")
    result = w.run(one("conf t"))
    assert result.status is RunStatus.FINISHED and w.human.approvals_asked == 1
    assert result.lines[0].exit_status == "expected" and result.target_after.status == target.MATCH
    assert w.link.prompt.base == "R1"


def test_a_changed_host_name_after_the_line_is_reported_as_a_changed_prompt(cisco_world):
    """目印の無い機器でも、送った後にプロンプトのホスト名が変わったら、結果は「変わった」（人に返す）。"""
    w = cisco_world()
    w.device.script("show clock", output="10:00:00 UTC\r\n", prompt="R2# ", marker=False)
    result = w.run(one("show clock"))
    assert result.status is RunStatus.CHANGED and result.change == CHANGE_PROMPT and result.stop.code == reasons.PROMPT_CHANGED


# ---- 接続先の確かめ ----


def host_of(text: str, os_kind: str = "cisco-ios"):
    state = learn_prompt(text)
    assert state is not None, text
    return target.prompt_hostname(state, os_kind)


@pytest.mark.parametrize("prompt", ["R1#", "R1>", "R1(config)#", "R1(config-if)#", "R1(tcl)#"])
def test_cisco_reads_the_host_name_before_the_mode_and_the_prompt_mark(prompt):
    assert host_of(prompt) == "R1"
    assert target.check_target(learn_prompt(prompt), REGISTERED, "cisco-ios").status == target.MATCH


def test_a_different_host_name_does_not_match_and_asks():
    found = target.check_target(learn_prompt("R2#"), REGISTERED, "cisco-ios")
    assert found.status == target.MISMATCH and found.prompt_host == "R2" and found.registered_host == REGISTERED
    assert target.check_target(learn_prompt("R2#"), None, "cisco-ios").status == target.UNVERIFIED


def test_cisco_does_not_split_the_host_name_at_an_at_mark_and_linux_still_does():
    assert host_of("admin@core-sw01:~$", "linux") == "core-sw01"
    assert host_of("[root@host01 ~]#", "linux") == "host01"
    assert host_of("core-sw01#", "linux") == "core-sw01"
    assert host_of("core-sw01#") == "core-sw01"  # 機種を省くと linux


def test_the_gate_asks_a_person_when_the_prompt_host_name_is_not_the_registered_one(cisco_world):
    w = cisco_world(prompt="R2# ", human=FakeHuman(target=port.TargetChoice.STOP))
    w.device.script("show clock", output="10:00:00 UTC\r\n")
    result = w.run(one("show clock"))
    assert result.status is RunStatus.STOPPED and result.stop.code == reasons.TARGET_MISMATCH
    assert w.device.link.lines == []  # 何も送っていない
    assert [type(q).__name__ for q in w.human.questions] == ["TargetMismatchQuestion"]


def test_the_gate_matches_r1_at_each_prompt_form_with_the_registered_name(cisco_world):
    w = cisco_world(prompt="R1> ")
    w.device.script("show clock", output="10:00:00 UTC\r\n")
    result = w.run(one("show clock"))
    assert result.status is RunStatus.FINISHED and result.target_after.status == target.MATCH


# ---- 判定役（機種を渡す） ----


class RecordingJudge:
    def __init__(self, verdict: str = "read") -> None:
        self.verdict = verdict
        self.calls: list[tuple[str, str]] = []

    def judge(self, command: str, os_kind: str) -> ReadJudgment:
        self.calls.append((command, os_kind))
        return ReadJudgment(self.verdict, "表示するだけ", model="fake-model-1", part_version="2")


def test_a_command_outside_the_list_is_judged_with_cisco_ios_and_a_read_answer_is_sent_without_asking(cisco_world):
    judge = RecordingJudge("read")
    w = cisco_world(read_judge=judge)
    w.device.script("dir flash:", output="Directory of flash:/\r\n")
    result = w.run(one("dir flash:"))
    assert judge.calls == [("dir flash:", "cisco-ios")]
    assert result.status is RunStatus.FINISHED and w.human.approvals_asked == 0
    assert result.gate.lines[0].category.value == "read" and result.gate.lines[0].llm_judgment is not None


def test_a_change_answer_asks_for_approval(cisco_world):
    judge = RecordingJudge("change")
    w = cisco_world(read_judge=judge)
    w.device.script("dir flash:", output="x\r\n")
    result = w.run(one("dir flash:"))
    assert judge.calls == [("dir flash:", "cisco-ios")] and w.human.approvals_asked == 1
    assert result.gate.lines[0].category.value == "unknown"


@pytest.mark.parametrize("command", ["tclsh", "guestshell run bash", "logout", "exit", "quit", "disconnect", "reload"])
def test_lines_with_a_mark_or_opaque_or_danger_are_not_given_to_the_judge(cisco_world, command):
    judge = RecordingJudge("read")
    w = cisco_world(read_judge=judge, stage=ApprovalStage.SEMI_AUTO, human=FakeHuman(approval=port.ApprovalChoice.DECLINE))
    w.run(one(command))
    assert judge.calls == []
