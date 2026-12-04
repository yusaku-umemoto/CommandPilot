"""実際に送る処理：対話の答え（ページャ・確認の質問・パスワード・続きの入力・全画面）（REQ-42）。値は架空。"""

from __future__ import annotations

import pytest

from commandpilot.safety.gate import port, reasons
from commandpilot.safety.gate.llm_flag import PASSWORD_SCREEN
from commandpilot.safety.gate.run_result import RunStatus
from tests.safety.gate.fake_device import signal
from tests.safety.gate.support import FakeHuman, step
from tests.terminal.fakes import wait_until


# ---- ページャ ----


def test_a_pager_is_answered_with_space_only_and_the_count_is_recorded(make_device_world):
    w = make_device_world()
    w.device.script("show log", pages=["page one\r\n", "page two\r\n", "page three\r\n"])
    result = w.run(step("show log"))
    assert result.status is RunStatus.FINISHED
    assert w.device.chars == [" ", " "]  # Space だけ。Enter は付けない
    assert (result.pager.pages, result.pager.spaces, result.pager.quits, result.pager.truncated) == (2, 2, 0, False)
    assert "--More--" not in result.output and result.output.split() == ["page", "one", "page", "two", "page", "three"]
    (row,) = w.record.of("pager_answered")
    assert (row["pages"], row["spaces"], row["quits"]) == (2, 2, 0)


def test_the_end_mark_is_answered_with_q_only(make_device_world):
    w = make_device_world()
    w.device.script("show log", pages=["line one\r\n(END)"], hold=True)
    result = w.run(step("show log"))
    assert result.status is RunStatus.FINISHED and w.device.chars == ["q"]
    assert result.pager.quits == 1 and result.pager.spaces == 0


def test_the_page_limit_turns_the_last_answer_into_q(make_device_world):
    w = make_device_world(page_limit=2)
    w.device.script("show log", pages=[f"page {n}\r\n" for n in range(1, 6)])
    result = w.run(step("show log"))
    assert w.device.chars == [" ", "q"]
    assert result.pager.truncated is True and result.pager.pages == 2 and result.status is RunStatus.FINISHED


def test_with_the_ai_pager_answer_off_the_pager_is_handed_to_a_human_and_nothing_is_sent(make_device_world):
    w = make_device_world(pager_ai=False)
    w.device.script("show log", pages=["page one\r\n", "page two\r\n"])
    result = w.run(step("show log"))
    assert result.status is RunStatus.HANDED_OVER and result.waiting == "pager" and result.stop.code == reasons.PAGER_MANUAL
    assert w.device.chars == []
    assert [q.kind for q in w.human.of_type(port.HandoverQuestion)] == [port.HANDOVER_PAGER]
    assert w.link.has_turn is False and w.device.session.is_ai_turn is False  # AI の番を終えている


def test_the_same_pager_screen_is_not_answered_twice(make_device_world):
    w = make_device_world()
    w.device.script("show log", pages=["page one\r\n", "page two\r\n"])
    w.device.on_chars = lambda text: None
    # 答えを受けても画面が変わらない（機器が次のページを出さない）
    original = w.device._pager_key
    w.device._pager_key = lambda text: None
    result = w.run(step("show log"))
    w.device._pager_key = original
    assert w.device.chars == [" "]  # 答えたのは1回だけ
    assert result.status is RunStatus.HANDED_OVER and result.stop.code == reasons.SAME_SCREEN_TWICE


# ---- パスワード ----


def test_a_password_prompt_is_not_answered_and_the_ai_turn_becomes_manual(make_device_world):
    w = make_device_world()
    w.device.script("ls", chunks=["[sudo] password for admin: "])
    result = w.run(step("ls"))
    assert result.status is RunStatus.HANDED_OVER and result.waiting == "password" and result.stop.code == reasons.PASSWORD_PROMPT
    assert len(w.device.link.lines) == 1 and w.device.chars == []  # 送ったのは最初のコマンドだけ。何も答えていない
    assert w.device.session.is_ai_turn is False  # 手動に切り替わっている
    assert w.human.of_type(port.HandoverQuestion)[0].kind == port.HANDOVER_PASSWORD
    assert result.llm.allowed is False and PASSWORD_SCREEN in result.llm.reasons
    assert result.output == ""  # この画面の文字は、結果に持たない


def test_a_password_screen_is_not_written_to_the_task_record(make_device_world):
    w = make_device_world()
    w.device.script("ls", chunks=["Password: "])
    w.run(step("ls"))
    assert all("output" not in row for row in w.record.rows)
    assert all("Password" not in str(row) for row in w.record.rows)


# ---- 確認の質問 ----


def _confirm_device(w, command: str, question: str = "Are you sure? [y/N] ", *, repeat: bool = False, then: str | None = None):  # noqa: ANN001, ANN202
    """``command`` を受け取ると確認の質問を出し、次の1行（答え）を受けて終わる機器にする。``repeat`` は同じ質問をもう一度出す、``then`` は別の質問を出す。"""

    def handler(device, line: str, marker: str | None) -> None:  # noqa: ANN001
        def answered(reply: str) -> None:
            if repeat:
                device.say(reply + "\r\n" + question)
            elif then is not None:
                device.say(reply + "\r\n" + then)
            else:
                device.say(reply + "\r\n" + signal(marker or "0", 0) + device.prompt)

        device.next_line = answered
        device.say(line + "\r\n" + question)

    w.device.script(command, handler=handler)


def test_a_confirm_question_without_a_given_reply_is_handed_to_a_human(make_device_world):
    w = make_device_world()
    _confirm_device(w, "reboot")
    result = w.run(step("reboot"))
    assert result.status is RunStatus.HANDED_OVER and result.waiting == "confirm" and result.stop.code == reasons.CONFIRM_NO_REPLY
    assert len(w.device.link.lines) == 1 and result.reply_sent is False


def test_a_given_reply_is_sent_after_an_approval_by_the_class_of_the_original_command(make_device_world):
    w = make_device_world()
    _confirm_device(w, "reboot")
    result = w.run(step("reboot", reply="y"))
    assert result.status is RunStatus.FINISHED and result.reply_sent is True
    assert w.device.link.lines[-1] == "y"
    questions = w.human.of_type(port.ApprovalQuestion)
    assert len(questions) == 2  # コマンドの承認と、答えの承認
    assert questions[0].reply_to is None and questions[0].lines[0].category == "danger"
    assert questions[1].reply_to == "Are you sure? [y/N]" and questions[1].reply == "y" and questions[1].commands == ("reboot",)
    assert questions[1].lines[0].category == "danger"  # reboot から出た質問なので、危険の扱い
    audit = w.audit_rows()
    approvals = [row for row in audit if row["kind"] == "command_approval"]
    assert [row["payload"]["subject"] for row in approvals] == ["command", "reply"]
    assert approvals[0]["payload"]["binding_hash"] != approvals[1]["payload"]["binding_hash"]  # 元のコマンドと答えの組で別のハッシュ
    assert "reboot" not in str(approvals)  # コマンドの文は、監査ログに入れない
    assert [row["type"] for row in w.record.rows if row["type"].startswith("approval")] == [
        "approval_asked", "approval_granted", "approval_asked", "approval_granted",
    ]


def test_a_reply_to_a_read_command_needs_no_approval(make_device_world):
    w = make_device_world()
    _confirm_device(w, "cat /etc/hostname", "Overwrite? [y/N] ")
    result = w.run(step("cat /etc/hostname", reply="y"))
    assert result.status is RunStatus.FINISHED and w.human.approvals_asked == 0 and result.reply_sent is True


def test_a_declined_reply_is_not_sent_and_the_question_stays_on_the_terminal(make_device_world):
    w = make_device_world(human=FakeHuman(approval=[port.ApprovalChoice.APPROVE, port.ApprovalChoice.DECLINE]))
    _confirm_device(w, "reboot")
    result = w.run(step("reboot", reply="y"))
    assert result.status is RunStatus.STOPPED and result.stop.code == reasons.after_sent(reasons.DECLINED).code and result.reply_sent is False
    assert "何も送っていません" not in result.stop.explanation and "すでに機器へ送信されています" in result.stop.explanation  # 最初のコマンドは送られている
    assert w.device.link.lines[-1] != "y" and len(w.device.link.lines) == 1
    approvals = [row for row in w.audit_rows() if row["kind"] == "command_approval"]
    assert [row["payload"]["approved"] for row in approvals] == [True, False]


@pytest.mark.parametrize(
    "failing",
    [
        lambda kind, fields: kind == "approval_asked" and fields.get("subject") == "reply",
        lambda kind, fields: kind == "approval_granted" and fields.get("subject") == "reply",
        lambda kind, fields: kind == "command_sending" and fields.get("subject") == "reply",
    ],
    ids=["asked", "granted", "sending"],
)
def test_a_reply_is_not_sent_when_its_record_cannot_be_written(make_device_world, failing):
    w = make_device_world()
    w.record.fail_when = failing  # 答えの出来事だけ書けない（最初のコマンドの分は書ける）
    _confirm_device(w, "reboot")
    result = w.run(step("reboot", reply="y"))
    assert result.status is RunStatus.STOPPED and result.reply_sent is False
    assert result.stop.code == reasons.after_sent(reasons.RECORD_UNWRITABLE).code
    assert "何も送っていません" not in result.stop.explanation  # 最初のコマンドは送られている
    assert [line for line in w.device.link.lines if line == "y"] == []  # 答えは機器に届いていない
    assert w.device.link.raw[-1].startswith("reboot")


def test_an_empty_reply_means_enter_only(make_device_world):
    w = make_device_world()
    _confirm_device(w, "cat /etc/hostname", "Press enter to continue? [confirm]")
    result = w.run(step("cat /etc/hostname", reply=""))
    assert result.status is RunStatus.FINISHED and w.device.link.lines[-1] == ""
    assert w.device.link.raw[-1] == "\r"  # Enter だけ


def test_the_same_question_in_the_same_form_again_is_handed_to_a_human(make_device_world):
    w = make_device_world()
    _confirm_device(w, "cat /etc/hostname", "Overwrite? [y/N] ", repeat=True)
    result = w.run(step("cat /etc/hostname", reply="y"))
    assert result.status is RunStatus.HANDED_OVER and result.stop.code == reasons.SAME_SCREEN_TWICE
    assert [line for line in w.device.link.lines if line == "y"] == ["y"]  # 答えたのは1回だけ


def test_a_different_second_question_is_not_answered_by_the_used_reply(make_device_world):
    w = make_device_world()
    _confirm_device(w, "cat /etc/hostname", "Overwrite? [y/N] ", then="Really delete? [confirm]")
    result = w.run(step("cat /etc/hostname", reply="y"))
    assert result.status is RunStatus.HANDED_OVER and result.stop.code == reasons.CONFIRM_NO_REPLY
    assert [line for line in w.device.link.lines if line == "y"] == ["y"]


def test_a_reply_with_a_mask_symbol_or_a_control_character_never_reaches_the_device(make_device_world):
    import pytest

    w = make_device_world()
    with pytest.raises(ValueError):
        step("ls", reply="y\n")
    with pytest.raises(ValueError):
        step("ls", reply="\x03")
    result = w.run(step("ls", reply="<secret:1>"))
    assert result.status is RunStatus.STOPPED and result.stop.code == reasons.MASK_SYMBOL and w.device.link.lines == []


def test_when_nobody_can_answer_the_reply_approval_the_run_stops_with_awaiting_approval(make_device_world):
    # コマンドの承認は取れたが、答えの承認を聞ける人がいなくなった（承認が要る行の手前で止まる＝終了コード5）
    w = make_device_world(human=FakeHuman(approval=[port.ApprovalChoice.APPROVE, None]))
    _confirm_device(w, "reboot")
    result = w.run(step("reboot", reply="y"))
    assert result.status is RunStatus.STOPPED and result.stop.code == reasons.after_sent(reasons.AWAITING_APPROVAL).code and result.reply_sent is False
    assert "何も送っていません" not in result.stop.explanation
    assert result.stop_kind is port.StopKind.AWAITING_APPROVAL
    assert w.device.link.lines[-1] != "y"


# ---- 続きの入力・全画面 ----


def test_a_continuation_prompt_is_handed_to_a_human_and_the_turn_ends(make_device_world):
    w = make_device_world()
    w.device.script("ls", chunks=["ls ; printf x\r\nquote> "])
    result = w.run(step("ls"))
    assert result.status is RunStatus.HANDED_OVER and result.waiting == "continuation" and result.stop.code == reasons.CONTINUATION
    assert w.human.of_type(port.HandoverQuestion)[0].kind == port.HANDOVER_CONTINUATION
    assert w.device.session.is_ai_turn is False and w.device.chars == []


def test_a_full_screen_app_is_handed_to_a_human_and_the_turn_ends(make_device_world):
    w = make_device_world()
    w.device.script("ls", chunks=["\x1b[?1049h\x1b[2J~\r\n~\r\n"])
    result = w.run(step("ls"))
    assert result.status is RunStatus.HANDED_OVER and result.waiting == "fullscreen"
    assert w.human.of_type(port.HandoverQuestion)[0].kind == port.HANDOVER_FULLSCREEN
    assert wait_until(lambda: w.device.session.is_ai_turn is False)
