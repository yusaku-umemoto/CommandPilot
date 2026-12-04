"""実際に送る処理：プロンプトを見る送り方（REQ-42）。偽の端末（127.0.0.1 ではなく、本物のセッションに偽のリンク）に送る。値は架空。"""

from __future__ import annotations

from commandpilot.safety.gate import port, reasons
from commandpilot.safety.gate.run_result import CHANGE_PROMPT, CHANGE_SHELL, CHANGE_TARGET, RunStatus
from tests.safety.gate.support import FakeHuman, step

OUT = "a.log\r\nb.log\r\n"


def test_exit_code_zero_finishes_as_expected(make_device_world):
    w = make_device_world()
    w.device.script("ls /var/log", output=OUT)
    result = w.run(step("ls /var/log"))
    assert result.status is RunStatus.FINISHED and result.stop is None and result.stop_kind is None
    assert result.output == "a.log\nb.log"
    (line,) = result.lines
    assert (line.ticket, line.exit_code, line.exit_status) == ("sent", 0, "expected")
    assert w.device.link.lines[-1].startswith("ls /var/log ; printf ")  # 送ったのは、目印を付けた文字
    assert w.link.prompt.base == "core-sw01"  # 判定のあとのプロンプト


def test_exit_code_one_is_expected_for_grep_and_unexpected_for_ls(make_device_world):
    w = make_device_world()
    w.device.script("grep x /etc/hosts", exit_code=1)
    w.device.script("ls /nonexistent", output="ls: cannot access\r\n", exit_code=1)
    grep = w.run(step("grep x /etc/hosts"))
    assert grep.status is RunStatus.FINISHED and grep.lines[0].exit_code == 1 and grep.lines[0].exit_status == "expected"
    ls = w.run(step("ls /nonexistent"))
    assert ls.status is RunStatus.UNEXPECTED and ls.lines[0].exit_status == "unexpected"
    assert ls.stop is None and ls.stop_kind is None  # 想定外は「止まる種類」にしない（流れが考え直す）
    assert "終了コード1（想定外）" in ls.stop_detail


def test_exit_code_two_is_unexpected_even_for_grep(make_device_world):
    w = make_device_world()
    w.device.script("grep x /etc/hosts", exit_code=2)
    assert w.run(step("grep x /etc/hosts")).status is RunStatus.UNEXPECTED


def test_a_command_the_device_does_not_know_is_unexpected(make_device_world):
    w = make_device_world()
    result = w.run(step("ls /tmp"))  # 台本の無いコマンド：command not found（127）
    assert result.status is RunStatus.UNEXPECTED and result.lines[0].exit_code == 127


def test_the_shell_changing_is_returned_with_a_reason_and_the_new_prompt_is_learned(make_device_world):
    w = make_device_world()
    w.device.script("sudo -i", prompt="root@core-sw01:~# ", marker=False)
    result = w.run(step("sudo -i"))
    assert result.status is RunStatus.CHANGED and result.change == CHANGE_SHELL
    assert result.stop.code == reasons.SHELL_CHANGED and result.stop_kind is port.StopKind.NEEDS_HUMAN
    assert w.link.prompt.base is not None and "root" in w.link.prompt.base  # 新しいシェルのプロンプトを覚え直した
    assert not any("printf" in line for line in w.device.link.lines)  # シェルが変わるコマンドには目印を付けない


def test_a_prompt_that_changed_after_a_marked_command_is_reported_as_a_changed_target(make_device_world):
    w = make_device_world()
    w.device.script("ls", prompt="other-sw02# ")
    result = w.run(step("ls"))
    assert result.status is RunStatus.CHANGED and result.change == CHANGE_TARGET and result.stop.code == reasons.TARGET_CHANGED
    assert result.target_after.status == "mismatch" and result.target_after.prompt_host == "other-sw02"
    assert [row["payload"]["result"] for row in w.audit_rows() if row["payload"].get("phase") == "after"] == ["mismatch"]
    # 覚えているプロンプトは変えない：次の1手は、プロンプトが合わないので送られない
    nxt = w.run(step("ls"))
    assert nxt.status is RunStatus.STOPPED and nxt.stop.code in (reasons.NOT_AT_PROMPT, reasons.TARGET_MISMATCH)


def test_a_prompt_change_without_a_marker_is_a_prompt_change(make_device_world):
    w = make_device_world(device_options={"no_marker": True})
    w.device.script("ls", prompt="other-sw02# ", marker=False)
    result = w.run(step("ls"))
    assert result.status is RunStatus.CHANGED and result.change == CHANGE_PROMPT and result.stop.code == reasons.PROMPT_CHANGED


def test_a_return_to_the_prompt_without_the_marker_signal_is_not_a_success_and_stops_at_once(make_device_world):
    w = make_device_world()
    w.device.script("ls", output=OUT, marker=False)  # 合図を出さずにプロンプトへ戻る
    result = w.run(step("ls"))
    assert result.status is RunStatus.UNCERTAIN and result.stop.code == reasons.NO_MARKER_SIGNAL
    assert result.stop_kind is port.StopKind.NEEDS_HUMAN
    assert not w.human.of_type(port.LongStallQuestion)  # 長い停止まで待たずに止める


def test_a_device_with_shell_other_is_sent_without_a_marker_and_finished_by_the_prompt(make_device_world):
    w = make_device_world(device_options={"shell": "other"})
    w.device.script("ls /var/log", output=OUT, marker=False)
    result = w.run(step("ls /var/log"))
    assert result.status is RunStatus.FINISHED and result.lines[0].exit_code is None and result.lines[0].exit_status == "no_verdict"
    assert w.device.link.lines[-1] == "ls /var/log"  # 目印を付けない
    assert result.lines[0].skip_reason == "unsupported_shell"
    assert result.output == "a.log\nb.log"


def test_a_device_that_does_not_use_the_marker_is_sent_without_it(make_device_world):
    w = make_device_world(device_options={"no_marker": True})
    w.device.script("ls /var/log", output=OUT, marker=False)
    result = w.run(step("ls /var/log"))
    assert result.status is RunStatus.FINISHED and w.device.link.lines[-1] == "ls /var/log"
    assert result.lines[0].skip_reason == "marker_disabled"


def test_the_users_extra_shell_change_commands_are_sent_without_a_marker(make_device_world):
    w = make_device_world(comfort={"shell_change_extra_commands": ("mytool",)})
    w.device.script("mytool --go", prompt="mytool> ", marker=False)
    result = w.run(step("mytool --go"))
    assert w.device.link.lines[-1] == "mytool --go"
    assert result.lines[0].skip_reason == "shell_change_command"
    assert result.status in (RunStatus.CHANGED, RunStatus.HANDED_OVER, RunStatus.FINISHED)


def test_the_target_is_checked_again_after_sending_and_both_are_audited(make_device_world):
    w = make_device_world()
    w.device.script("ls", output=OUT)
    result = w.run(step("ls"))
    assert result.target_after.status == "match"
    rows = [row for row in w.audit_rows() if row["kind"] == "target_checked"]
    assert [(row["payload"]["phase"], row["payload"]["result"]) for row in rows] == [("before", "match"), ("after", "match")]
    assert all(row["task_id"] == w.record.task_id for row in rows)


def test_an_unregistered_hostname_is_sent_and_reported_as_not_verified(make_device_world):
    w = make_device_world(prompt="web01$ ")
    w.device.script("ls", output=OUT)
    result = w.run(step("ls", device="web01"))
    assert result.status is RunStatus.FINISHED
    assert [row["payload"]["result"] for row in w.audit_rows()] == ["unverified", "unverified"]


def test_the_prompt_is_learned_from_the_cursor_line_at_the_first_step(make_device_world):
    w = make_device_world()
    assert w.link.prompt.base is None
    w.device.script("ls", output=OUT)
    w.run(step("ls"))
    assert w.link.prompt.base == "core-sw01"


def test_a_human_who_answers_continue_to_a_mismatch_lets_it_through_and_it_is_in_the_result(make_device_world):
    w = make_device_world(prompt="other-sw02# ", human=FakeHuman(target=port.TargetChoice.CONTINUE))
    w.device.script("ls", output=OUT)
    result = w.run(step("ls"))
    assert result.status in (RunStatus.FINISHED, RunStatus.CHANGED)
    assert result.gate.target.status == "mismatch_continued"
    assert [row["payload"]["result"] for row in w.audit_rows()][0] == "mismatch_continued"
