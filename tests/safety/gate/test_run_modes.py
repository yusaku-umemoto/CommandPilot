"""実際に送る処理：3つの送り方のうち、N 秒待って次へ・続けて送る（REQ-42。ADR-0027 決定4）。値は架空。"""

from __future__ import annotations

import threading
import time

from commandpilot.safety.gate import port, reasons
from commandpilot.safety.gate.run_result import RunStatus
from commandpilot.safety.gate.step import SendMode, Step
from commandpilot.settings.config import ApprovalStage
from tests.safety.gate.support import FakeHuman
from tests.terminal.fakes import wait_until


def wait_step(command: str, seconds: float, device: str = "core1") -> Step:
    return Step(device, (command,), SendMode.WAIT, wait_seconds=seconds)


# ---- N 秒待って次へ ----


def test_waiting_n_seconds_returns_when_the_time_is_up_without_confirming_the_end(make_device_world):
    w = make_device_world(long_stall=5)
    w.device.script("ls", chunks=["ls\r\nworking\r\n"])  # 終わらない
    started = time.monotonic()
    result = w.run(wait_step("ls", 0.4))
    assert 0.35 <= time.monotonic() - started < 15
    assert result.status is RunStatus.WAITED and result.stop is None and result.stop_kind is None
    assert result.lines[0].exit_code is None and "終了は確認していません" in result.notes[-1]
    assert "working" in result.output


def test_waiting_n_seconds_returns_at_once_when_the_command_ends_first(make_device_world):
    w = make_device_world()
    w.device.script("ls", output="a\r\n")
    started = time.monotonic()
    result = w.run(wait_step("ls", 5))
    assert time.monotonic() - started < 15  # 先に終われば、その時点で返す
    assert result.status is RunStatus.FINISHED and result.lines[0].exit_code == 0


def test_an_input_wait_during_the_n_seconds_is_still_seen(make_device_world):
    w = make_device_world(long_stall=5)
    w.device.script("ls", chunks=["ls\r\n[sudo] password for admin: "])
    result = w.run(wait_step("ls", 5))
    assert result.status is RunStatus.HANDED_OVER and result.waiting == "password"
    assert w.device.chars == []


def test_a_pager_during_the_n_seconds_is_answered_with_space(make_device_world):
    w = make_device_world()
    w.device.script("ls", pages=["p1\r\n", "p2\r\n"])
    result = w.run(wait_step("ls", 5))
    assert w.device.chars == [" "] and result.status is RunStatus.FINISHED


def test_waiting_n_seconds_does_not_ask_about_a_long_silence(make_device_world):
    w = make_device_world(long_stall=0.2)
    w.device.script("ls", chunks=["ls\r\n"])
    result = w.run(wait_step("ls", 0.5))
    assert result.status is RunStatus.WAITED and w.human.of_type(port.LongStallQuestion) == []


# ---- 続けて送る ----


def batch(*commands: str, device: str = "core1") -> Step:
    return Step(device, tuple(commands), SendMode.BATCH)


def test_a_batch_is_classified_per_line_and_asks_once_by_the_heaviest_line(make_device_world):
    w = make_device_world(stage=ApprovalStage.SEMI_AUTO)
    w.device.script("ls", output="a\r\n")
    w.device.script("touch /tmp/x")
    w.device.script("pwd", output="/home\r\n")
    result = w.run(batch("ls", "touch /tmp/x", "pwd"))
    assert result.status is RunStatus.FINISHED and w.human.approvals_asked == 1
    assert [line.category.value for line in result.gate.lines] == ["read", "change", "read"]
    assert [line.ticket for line in result.lines] == ["sent", "sent", "sent"]
    assert [line.exit_code for line in result.lines] == [0, 0, 0]
    assert len({line.marker_id for line in result.lines}) == 3
    assert [line.rstrip(" ;").split(" ;")[0] for line in w.device.link.lines] == ["ls", "touch /tmp/x", "pwd"]


def test_the_exit_code_of_a_middle_line_is_taken_from_its_signal(make_device_world):
    w = make_device_world()
    w.device.script("ls", output="a\r\n")
    w.device.script("grep x f", exit_code=1)  # 想定どおり（grep の1）
    w.device.script("ls /nope", exit_code=2)  # 想定外
    w.device.script("pwd", output="/home\r\n")
    result = w.run(batch("ls", "grep x f", "ls /nope", "pwd"))
    assert [line.exit_code for line in result.lines] == [0, 1, 2, 0]
    assert [line.exit_status for line in result.lines] == ["expected", "expected", "unexpected", "expected"]
    assert result.status is RunStatus.UNEXPECTED  # 途中の行が想定外


def test_one_never_ending_line_refuses_the_whole_batch_and_sends_nothing(make_device_world):
    w = make_device_world(stage=ApprovalStage.AUTO)
    result = w.run(batch("ls", "ping 192.0.2.1"))
    assert result.status is RunStatus.STOPPED and result.stop.code == reasons.NEVER_ENDS
    assert w.device.link.sent_bytes == b"" and w.human.questions == []


def test_the_lines_are_sent_with_the_paste_line_delay_between_them(make_device_world):
    w = make_device_world(line_delay_ms=150)
    for command in ("ls", "pwd", "whoami"):
        w.device.script(command, output="x\r\n")
    result = w.run(batch("ls", "pwd", "whoami"))
    assert result.status is RunStatus.FINISHED
    times = [moment for moment, data in w.device.link.sent if data.endswith(b"\r")]
    assert len(times) == 3 and times[1] - times[0] >= 0.13 and times[2] - times[1] >= 0.13


def test_a_batch_does_not_wait_for_the_prompt_between_lines(make_device_world):
    w = make_device_world(line_delay_ms=0)
    for command in ("ls", "pwd"):
        w.device.script(command, output="x\r\n")
    started = time.monotonic()
    w.run(batch("ls", "pwd"))
    assert len(w.device.link.lines) == 2
    assert time.monotonic() - started < 15


def test_an_abort_between_lines_stops_the_rest(make_device_world):
    w = make_device_world(line_delay_ms=400)
    for command in ("ls", "pwd", "whoami"):
        w.device.script(command, output="x\r\n")
    threading.Timer(0.2, w.device.session.send_ctrl_c).start()  # 1行目を送ったあと、行の間で中止
    result = w.run(batch("ls", "pwd", "whoami"))
    assert result.status is RunStatus.ABORTED and result.stop.code == reasons.ABORTED
    assert len(w.device.link.lines) == 1 and [line.ticket for line in result.lines] == ["sent"]
    assert wait_until(lambda: b"\x03" in w.device.link.sent_bytes)


def test_a_manual_switch_between_lines_stops_the_rest(make_device_world):
    w = make_device_world(line_delay_ms=400)
    for command in ("ls", "pwd"):
        w.device.script(command, output="x\r\n")
    threading.Timer(0.2, w.device.session.switch_to_manual).start()
    result = w.run(batch("ls", "pwd"))
    assert result.status is RunStatus.ABORTED and result.stop.code == reasons.after_sent(reasons.NO_TURN).code
    assert "何も送っていません" not in result.stop.explanation  # 1行目は送られている
    assert len(w.device.link.lines) == 1


def test_a_batch_of_unmarked_lines_is_decided_by_the_prompt_after_the_output_stops(make_device_world):
    w = make_device_world(device_options={"shell": "other"})
    w.device.script("ls", output="a\r\n", marker=False)
    w.device.script("pwd", output="/home\r\n", marker=False)
    result = w.run(batch("ls", "pwd"))
    assert result.status is RunStatus.FINISHED
    assert [line.exit_code for line in result.lines] == [None, None]
    assert "a" in result.output and "/home" in result.output
    assert not any("printf" in line for line in w.device.link.lines)


def test_a_batch_in_manual_stage_asks_once_and_the_question_holds_all_lines(make_device_world):
    w = make_device_world(stage=ApprovalStage.MANUAL, human=FakeHuman())
    for command in ("ls", "pwd"):
        w.device.script(command, output="x\r\n")
    w.run(batch("ls", "pwd"))
    (question,) = w.human.of_type(port.ApprovalQuestion)
    assert question.commands == ("ls", "pwd") and question.batch is True
    assert len(w.device.link.lines) == 2  # 送られている
