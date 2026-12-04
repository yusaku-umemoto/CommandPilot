"""実際に送る処理：長く止まったとき（時間で打ち切らない）、端末ログの止め、中止・Ctrl+C・手動への切り替え（REQ-42）。値は架空。"""

from __future__ import annotations

import threading
import time

import pytest

from commandpilot.cli.exit_codes import ExitCode, exit_code_for_stop
from commandpilot.flows.human import NoHuman
from commandpilot.safety.gate import port, reasons
from commandpilot.safety.gate.run_result import RunStatus
from tests.safety.gate.fake_device import signal
from tests.safety.gate.support import FakeHuman, step
from tests.terminal.fakes import wait_until

W, H, A = port.StallChoice.WAIT, port.StallChoice.HUMAN_OPERATES, port.StallChoice.ABORT


def silent_command(w, command: str = "sleep 100"):  # noqa: ANN001, ANN201
    """エコーだけ返して、あとは黙る機器（終わりの合図もプロンプトも出さない）。"""
    w.device.script(command, chunks=[command + "\r\n"])


# ---- 長く止まった ----


def test_a_long_stall_is_not_cut_off_by_time_it_asks_a_human_again_after_each_wait(make_device_world):
    w = make_device_world(human=FakeHuman(stall=[W, W, H]), long_stall=0.3)
    silent_command(w)
    started = time.monotonic()
    result = w.run(step("sleep 100"))
    elapsed = time.monotonic() - started
    questions = w.human.of_type(port.LongStallQuestion)
    assert len(questions) == 3  # 待つと答えてから、さらに長く止まるたびに聞き直す
    assert elapsed >= 0.8  # 30秒（試験では 0.3 秒）ごとに聞く。時間で打ち切らない
    assert questions[1].stalled_seconds - questions[0].stalled_seconds >= 0.25
    assert b"\x03" not in w.device.link.sent_bytes  # 待つと答えたあと、勝手に中止していない
    assert result.status is RunStatus.HANDED_OVER and result.waiting == "stall" and result.stop.code == reasons.LONG_STALL
    assert w.device.session.is_ai_turn is False  # 人が操作する：AI の番を終える


def test_a_command_that_finishes_after_several_waits_is_finished_normally(make_device_world):
    w = make_device_world(human=FakeHuman(stall=W), long_stall=0.25)

    def handler(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\n")
        threading.Timer(0.8, lambda: device.say("done\r\n" + signal(marker, 0) + device.prompt)).start()

    w.device.script("sleep 1", handler=handler)
    result = w.run(step("sleep 1"))
    assert result.status is RunStatus.FINISHED and "done" in result.output
    assert len(w.human.of_type(port.LongStallQuestion)) >= 2


def test_choosing_abort_sends_ctrl_c_like_the_abort_button(make_device_world):
    w = make_device_world(human=FakeHuman(stall=A), long_stall=0.25)
    silent_command(w)
    before = w.device.session.abort_count
    result = w.run(step("sleep 100"))
    assert result.status is RunStatus.STALLED and result.stop.code == reasons.LONG_STALL
    assert wait_until(lambda: b"\x03" in w.device.link.sent_bytes)  # Ctrl+C を送った
    assert w.device.session.abort_count == before + 1


def test_without_a_human_a_long_stall_stops_with_exit_code_3_and_sends_nothing_more(make_device_world):
    w = make_device_world(human=NoHuman(), long_stall=0.25)
    silent_command(w, "ls")  # 読み取りなので、人がいなくても承認なしで送られる
    result = w.run(step("ls"))
    assert result.status is RunStatus.STALLED and result.stop_kind is port.StopKind.NEEDS_HUMAN
    assert exit_code_for_stop(result.stop_kind) is ExitCode.NEEDS_HUMAN
    assert b"\x03" not in w.device.link.sent_bytes and len(w.device.link.lines) == 1  # 人が決めていないので、機器には何もしない


def test_a_silence_that_matches_no_form_waits_until_the_long_stall_time(make_device_world):
    w = make_device_world(human=FakeHuman(stall=H), long_stall=0.5)
    silent_command(w)
    started = time.monotonic()
    w.run(step("sleep 100"))
    assert time.monotonic() - started >= 0.45  # どの形にも当たらない無言は、長く止まったと見なす秒数まで待ってから聞く
    assert len(w.human.of_type(port.LongStallQuestion)) == 1


@pytest.mark.parametrize("choice", [H, A, None])
def test_a_ticket_that_never_settles_is_a_send_unknown_after_the_human_chooses_or_nobody_answers(make_device_world, choice):
    from commandpilot.terminal.sendport import SendTicket

    w = make_device_world(human=FakeHuman(stall=choice, send_unknown=port.SendUnknownChoice.UNSURE), long_stall=0.25)
    w.link.send_line = lambda text: SendTicket()  # type: ignore[method-assign]  # 決まらない札
    result = w.run(step("ls"))
    assert len(w.human.of_type(port.LongStallQuestion)) == 1  # 札がなかなか決まらないときも、長い停止と同じように聞く
    assert result.status is RunStatus.SEND_UNKNOWN and result.scene == port.SCENE_TICKET_UNKNOWN
    assert result.stop_kind is port.StopKind.SEND_UNKNOWN and exit_code_for_stop(result.stop_kind) is ExitCode.ANOMALY  # 終了コード1
    assert result.sent_any is True and [line.ticket for line in result.lines] == ["unknown"]  # 結果に「結果不明」の行として残る
    assert len(w.human.of_type(port.SendUnknownQuestion)) == 1 and result.human_answer == "unsure"  # 「送られましたか？」を聞く
    assert [row["answer"] for row in w.record.of("human_answered") if row["question"] == "send_unknown"] == ["unsure"]
    assert w.device.link.lines == [] and w.device.link.raw in ([], ["\x03"])  # 送り直さない（中止を選んだときの Ctrl+C のほかは何も書かない）


def test_a_ticket_that_settles_while_the_human_is_answering_is_read_again(make_device_world):
    from commandpilot.terminal.sendport import DROPPED, SendTicket

    ticket = SendTicket()

    def answer(question):  # noqa: ANN001, ANN202
        ticket._resolve(DROPPED, "log_paused")  # 人が答えている間に、送信の口が「書かなかった」と決めた
        return H

    w = make_device_world(human=FakeHuman(stall=answer), long_stall=0.25)
    w.link.send_line = lambda text: ticket  # type: ignore[method-assign]
    result = w.run(step("ls"))
    assert result.status is RunStatus.NOT_SENT and result.stop.code == reasons.LOG_PAUSED and w.human.of_type(port.SendUnknownQuestion) == []


# ---- 端末ログの止め ----


@pytest.mark.parametrize(("state", "code"), [("failed", reasons.LOG_UNWRITABLE), ("paused", reasons.LOG_PAUSED)])
def test_a_log_that_cannot_be_written_or_is_paused_stops_the_ai_before_asking_for_an_approval(make_device_world, state, code):
    w = make_device_world()
    w.device.log.state = state
    result = w.run(step("touch /tmp/x"))  # 承認が要る変更でも、聞く前に止める
    assert result.status is RunStatus.NOT_SENT and result.stop.code == code
    assert w.human.questions == [] and w.device.link.sent_bytes == b""
    assert result.stop_kind is port.StopKind.NEEDS_HUMAN


def test_while_the_log_is_paused_the_ai_is_stopped_but_a_human_can_still_type(make_device_world):
    w = make_device_world()
    w.device.log.state = "paused"
    w.device.session.hold_ai("端末ログを一時停止している")
    assert w.run(step("ls")).stop.code == reasons.LOG_PAUSED
    w.device.session.send_keys("k")
    assert wait_until(lambda: w.device.link.sent_bytes.endswith(b"k"))  # 人の打鍵は止まらない


def test_a_send_refused_by_the_send_port_is_reported_as_not_sent_with_its_reason(make_device_world):
    w = make_device_world()
    w.link.log_problem = lambda: None  # type: ignore[method-assign]  # 確かめたあとで一時停止された、という競り合い
    w.device.session.hold_ai("端末ログを一時停止している")
    result = w.run(step("ls"))
    assert result.status is RunStatus.NOT_SENT and result.stop.code == reasons.LOG_PAUSED
    assert w.device.link.sent_bytes == b"" and result.lines[0].ticket == "dropped"


# ---- AI の番 ----


def test_the_screen_changing_while_waiting_for_an_approval_is_handed_to_a_human_and_nothing_is_sent(make_device_world):
    """つながったまま画面だけが変わった（誰かが打って、プロンプトでなくなった）：送らずに人に渡す。"""

    def approve_after_typing(question):  # noqa: ANN001, ANN202
        w.device.say("oops")  # 承認を待っている間に、画面に文字が出た
        w.device.settle()
        assert wait_until(lambda: (state := w.link.screen_state()) is not None and "oops" in state.last_line)
        return port.ApprovalChoice.APPROVE

    w = make_device_world(human=FakeHuman(approval=approve_after_typing))
    w.device.script("touch /tmp/x")
    result = w.run(step("touch /tmp/x"))
    assert result.status is RunStatus.STOPPED and result.stop.code in (reasons.NOT_AT_PROMPT, reasons.UNSENT_TYPING)
    assert result.stop_kind is port.StopKind.NEEDS_HUMAN and w.device.link.sent_bytes == b""
    handovers = w.human.of_type(port.HandoverQuestion)
    assert len(handovers) == 1 and handovers[0].kind in (port.HANDOVER_NOT_AT_PROMPT, port.HANDOVER_UNSENT_TYPING)
    assert w.record.of("command_sending") == []  # 「送ります」も書いていない


def test_a_stop_after_sending_never_says_nothing_was_sent(make_device_world):
    """送った後に止まった理由の説明は、「何も送っていません」と書かない（読んだ人が変更のコマンドをもう一度流さないため）。"""
    from commandpilot.terminal.sendport import DROPPED, SendTicket

    w = make_device_world(line_delay_ms=0)
    calls = []
    original = w.link.send_line

    def second_line_dropped(text):  # noqa: ANN001, ANN202
        calls.append(text)
        if len(calls) == 2:
            ticket = SendTicket()
            ticket._resolve(DROPPED, "log_paused")
            return ticket
        return original(text)

    w.link.send_line = second_line_dropped  # type: ignore[method-assign]
    w.device.script("ls", output="a\r\n")
    from commandpilot.safety.gate.step import SendMode, Step

    result = w.run(Step("core1", ("ls", "pwd"), SendMode.BATCH))
    assert result.status is RunStatus.NOT_SENT and result.stop.code == reasons.after_sent(reasons.LOG_PAUSED).code
    assert "何も送っていません" not in result.stop.explanation and "すでに機器へ送信されています" in result.stop.explanation
    assert result.sent_any is True and "1 行目まで送りました" in result.notes[-1]


def test_every_after_sent_reason_has_a_sentence_that_says_it_was_sent():
    for code, reason in reasons.REASONS.items():
        if code.endswith(reasons.AFTER_SENT_SUFFIX):
            assert "何も送っていません" not in reason.explanation and "すでに機器へ送信されています" in reason.explanation, code
            assert reason.title.endswith("（送信後）") and reason.next_actions
    assert reasons.after_sent(reasons.NEVER_ENDS) is reasons.REASONS[reasons.NEVER_ENDS]  # 送った後に起こらない理由は、そのまま


def test_a_run_without_the_ai_turn_is_refused_with_a_reason_and_sends_nothing(make_device_world):
    w = make_device_world()
    result = w.gate.run(step("ls"), w.link)  # 番を取らずに呼ぶ
    assert result.status is RunStatus.NOT_SENT and result.stop.code == reasons.NO_TURN and w.device.link.sent_bytes == b""


def test_when_it_is_already_the_ai_turn_the_run_is_refused_and_the_other_turn_is_left_alone(make_device_world):
    w = make_device_world()
    other = w.device.session.begin_ai_turn()  # 別の誰かの番
    result = w.run(step("ls"))
    assert result.status is RunStatus.NOT_SENT and result.stop.code == reasons.NO_TURN
    assert w.device.session.is_ai_turn is True  # 取れなかった側が、他人の番を終わらせない
    assert w.device.session.end_ai_turn(other) is True


def test_a_closed_connection_is_refused_with_a_reason(make_device_world):
    w = make_device_world()
    w.device.end()
    assert wait_until(lambda: w.device.session.is_closed)
    result = w.run(step("ls"))
    assert result.status is RunStatus.NOT_SENT and result.stop.code in (reasons.NO_TURN, reasons.LINK_CLOSED)
    assert w.device.link.sent_bytes == b""


# ---- 中止・Ctrl+C・手動への切り替え ----


def test_a_human_abort_while_waiting_stops_the_run_and_ctrl_c_reaches_the_device(make_device_world):
    w = make_device_world(human=FakeHuman(stall=W), long_stall=5)
    silent_command(w)
    threading.Timer(0.3, w.device.session.send_ctrl_c).start()  # 人の中止ボタン
    result = w.run(step("sleep 100"))
    assert result.status is RunStatus.ABORTED and result.stop.code == reasons.ABORTED
    assert wait_until(lambda: b"\x03" in w.device.link.sent_bytes)
    assert w.human.of_type(port.LongStallQuestion) == []


def test_a_manual_switch_while_waiting_stops_the_run_without_sending_more(make_device_world):
    w = make_device_world(long_stall=5)
    silent_command(w)
    threading.Timer(0.3, w.device.session.switch_to_manual).start()
    result = w.run(step("sleep 100"))
    assert result.status is RunStatus.ABORTED and result.stop.code == reasons.after_sent(reasons.NO_TURN).code
    assert "何も送っていません" not in result.stop.explanation and "すでに機器へ送信されています" in result.stop.explanation  # コマンドはもう送られている
    assert len(w.device.link.lines) == 1 and w.device.chars == []
    assert w.device.session.is_ai_turn is False


def test_ctrl_c_and_abort_work_during_the_ai_turn_and_after_the_turn_is_returned(make_device_world):
    w = make_device_world()
    assert w.link.take_turn() is True
    w.device.session.send_ctrl_c()
    assert wait_until(lambda: w.device.link.sent_bytes == b"\x03")
    assert w.link.give_back_turn() is True
    w.device.session.send_ctrl_c()
    assert wait_until(lambda: w.device.link.sent_bytes == b"\x03\x03")


def test_the_turn_is_returned_even_when_the_gate_raises(make_device_world):
    from commandpilot.tools.run_step import run_step

    w = make_device_world()

    def boom(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("boom")

    w.gate.run = boom  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        run_step(w.gate, w.link, step("ls"))
    assert w.device.session.is_ai_turn is False and w.link.has_turn is False


# ---- 作業記録・監査ログに書けなければ送らない ----


def test_a_task_record_that_cannot_be_written_stops_before_sending(make_device_world):
    w = make_device_world()
    w.record.fail = True
    result = w.run(step("ls"))
    assert result.status is RunStatus.STOPPED and result.stop.code == reasons.RECORD_UNWRITABLE
    assert w.device.link.sent_bytes == b""


def test_a_failure_to_write_the_sending_notice_also_stops_before_sending(make_device_world):
    w = make_device_world()
    w.record.fail_kinds = {"command_sending"}
    result = w.run(step("ls"))
    assert result.status is RunStatus.STOPPED and result.stop.code == reasons.RECORD_UNWRITABLE and w.device.link.sent_bytes == b""


def test_a_gate_without_a_record_or_an_audit_sink_does_not_send(make_device_world):
    w = make_device_world(with_audit=False)
    result = w.run(step("ls"))
    assert result.status is RunStatus.STOPPED and result.stop.code == reasons.AUDIT_UNWRITABLE and w.device.link.sent_bytes == b""
    w.gate._events._sink = None
    assert w.run(step("ls")).stop.code == reasons.RECORD_UNWRITABLE


def test_an_audit_log_that_cannot_be_written_stops_before_sending(make_device_world, tmp_path):
    from commandpilot.safety.audit import AuditLog

    w = make_device_world()
    w.gate._audit = AuditLog(tmp_path, entrance="cli")  # フォルダを指していて、書けない
    result = w.run(step("ls"))
    assert result.status is RunStatus.STOPPED and result.stop.code == reasons.AUDIT_UNWRITABLE and w.device.link.sent_bytes == b""


def test_an_approval_cannot_be_audited_from_the_pilot_call_entrance_so_nothing_is_sent(make_device_world):
    w = make_device_world(entrance="pilot_call")
    read = w.run(step("ls"))  # 接続先の確認は、シリーズの他のソフトの入口からも書ける
    assert read.status in (RunStatus.FINISHED, RunStatus.UNEXPECTED)
    assert [row["kind"] for row in w.audit_rows()] == ["target_checked", "target_checked"]
    w.device.script("touch /tmp/x")
    change = w.run(step("touch /tmp/x"))  # 承認の記録は、この入口から書けない
    assert change.status is RunStatus.STOPPED and change.stop.code == reasons.AUDIT_UNWRITABLE
    assert b"touch" not in w.device.link.sent_bytes
