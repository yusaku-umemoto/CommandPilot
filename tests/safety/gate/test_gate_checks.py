"""ゲートの判定の順（ADR-0013 決定2）：空・画面の状態・接続先・伏せ字の記号・終わらない・止まるときの理由（REQ-37）。"""

from __future__ import annotations

import pytest

from commandpilot.safety.gate import port, reasons
from commandpilot.safety.gate.result import GateStatus
from commandpilot.settings.config import ApprovalStage
from tests.safety.gate.support import FakeHuman, judge, make_gate, screen, step

MANUAL, SEMI, AUTO = ApprovalStage.MANUAL, ApprovalStage.SEMI_AUTO, ApprovalStage.AUTO


def assert_explained_stop(result):
    """止まるときは、どの場合も、理由・説明・次にできることが空でない（ADR-0013 決定3）。"""
    assert not result.ready
    stop = result.stop
    assert stop is not None and stop.code and stop.title.strip() and stop.explanation.strip() and stop.next_actions
    assert all(action.label for action in stop.next_actions)
    assert result.to_dict()["stop"]["next_action_labels"]


# ---- 終わらない ----


@pytest.mark.parametrize("stage", [MANUAL, SEMI, AUTO], ids=lambda s: s.value)
@pytest.mark.parametrize("command", ["tail -f x", "ping 192.0.2.1"])
def test_a_never_ending_command_is_not_sent_in_any_stage_and_nobody_is_asked(stage, command):
    human = FakeHuman()
    gate, _, _ = make_gate(human, stage=stage)
    result = judge(gate, command)
    assert result.status is GateStatus.REFUSED and result.stop.code == reasons.NEVER_ENDS
    assert human.questions == []  # 人には聞かない
    assert result.send == ()
    assert result.never_ends_examples  # 回数や時間を付けた形の例を返す
    assert_explained_stop(result)


def test_the_examples_are_the_ones_from_the_classification():
    gate, _, _ = make_gate()
    result = judge(gate, "tail -f x")
    pairs = {(example.before, example.after) for example in result.never_ends_examples}
    assert ("tail -f x", "tail -n 200 x") in pairs or any(before.startswith("tail") for before, _ in pairs)
    assert "tail -f x" in result.stop_detail


def test_a_human_ok_does_not_make_a_never_ending_command_pass():
    """承認でも通さない：OK を返す人がいても、聞きもせず、送らない。"""
    human = FakeHuman(approval=port.ApprovalChoice.APPROVE)
    gate, _, _ = make_gate(human, stage=MANUAL)
    assert judge(gate, "tail -f x").status is GateStatus.REFUSED
    assert human.approvals_asked == 0


def test_a_command_with_a_time_limit_is_sent():
    gate, _, _ = make_gate()
    assert judge(gate, "timeout 10 tail -f x").ready


def test_one_never_ending_line_in_a_batch_refuses_the_whole_batch():
    human = FakeHuman()
    gate, _, _ = make_gate(human, stage=MANUAL)
    result = judge(gate, ["ls", "tail -f x", "pwd"])
    assert result.status is GateStatus.REFUSED and result.stop.code == reasons.NEVER_ENDS
    assert result.send == () and human.questions == []
    assert len(result.lines) == 3  # 分類の結果は全部の行ぶん返る


def test_never_ending_is_refused_even_after_the_same_content_was_approved():
    gate, _, _ = make_gate(stage=MANUAL)
    assert judge(gate, "ls").ready
    assert judge(gate, "tail -f x").status is GateStatus.REFUSED


# ---- 画面の状態 ----


@pytest.mark.parametrize(
    ("kwargs", "code", "kind"),
    [
        ({"typing": True}, reasons.UNSENT_TYPING, port.HANDOVER_UNSENT_TYPING),
        ({"fullscreen": True}, reasons.FULLSCREEN, port.HANDOVER_FULLSCREEN),
        ({"last_line": "Do you want to continue? [y/N]"}, reasons.NOT_AT_PROMPT, port.HANDOVER_NOT_AT_PROMPT),
        ({"last_line": ""}, reasons.NOT_AT_PROMPT, port.HANDOVER_NOT_AT_PROMPT),
        ({"last_line": "core-sw01# show run"}, reasons.NOT_AT_PROMPT, port.HANDOVER_NOT_AT_PROMPT),
    ],
    ids=["typing", "fullscreen", "question", "empty-last-line", "typed-after-prompt"],
)
def test_a_bad_screen_stops_and_hands_over_to_a_human(kwargs, code, kind):
    human = FakeHuman()
    gate, _, _ = make_gate(human)
    result = gate.evaluate(step("ls"), screen("core-sw01#", **kwargs))
    assert result.status is GateStatus.NEEDS_HUMAN and result.stop.code == code and result.send == ()
    assert [(q.kind, q.command) for q in human.of_type(port.HandoverQuestion)] == [(kind, "ls")]
    assert_explained_stop(result)


def test_fullscreen_comes_before_the_other_screen_problems():
    gate, _, _ = make_gate()
    result = gate.evaluate(step("ls"), screen("core-sw01#", fullscreen=True, typing=True, last_line="x"))
    assert result.stop.code == reasons.FULLSCREEN


def test_the_gate_decides_by_itself_whether_the_screen_is_at_the_prompt():
    """呼ぶ側がプロンプトにいると申告する欄は無く、最後の行と覚えたプロンプトの照合で決める。"""
    gate, _, _ = make_gate()
    assert gate.evaluate(step("ls"), screen("core-sw01#")).ready
    assert gate.evaluate(step("ls"), screen("core-sw01#", last_line="core-sw01(config)#")).ready  # モードの違いは同じプロンプト
    assert not gate.evaluate(step("ls"), screen("core-sw01#", last_line="other-sw02#")).ready


def test_a_prompt_that_was_not_learned_is_not_a_prompt():
    from commandpilot.safety.gate.screen import ScreenState
    from commandpilot.terminal.completion.types import INITIAL_PROMPT_STATE

    gate, _, _ = make_gate()
    result = gate.evaluate(step("ls"), ScreenState("core-sw01#", INITIAL_PROMPT_STATE))
    assert result.stop.code == reasons.NOT_AT_PROMPT


def test_a_bad_screen_stops_even_for_a_read_in_auto_mode():
    gate, _, _ = make_gate(stage=AUTO)
    assert not gate.evaluate(step("ls"), screen("core-sw01#", typing=True)).ready


# ---- 空・改行・制御文字 ----


@pytest.mark.parametrize("command", ["", "   ", "\t"])
def test_an_empty_command_is_refused(command):
    human = FakeHuman()
    gate, _, _ = make_gate(human)
    result = gate.evaluate(step(command), screen())
    assert result.status is GateStatus.REFUSED and result.stop.code == reasons.EMPTY_COMMAND and human.questions == []
    assert_explained_stop(result)


def test_no_command_at_all_is_refused():
    gate, _, _ = make_gate()
    from commandpilot.safety.gate.step import Step

    assert gate.evaluate(Step("core1", ()), screen()).stop.code == reasons.EMPTY_COMMAND


def test_a_blank_line_in_a_batch_is_refused():
    gate, _, _ = make_gate()
    assert judge(gate, ["ls", "  "]).stop.code == reasons.EMPTY_COMMAND


@pytest.mark.parametrize("command", ["ls\nreboot", "ls\r\nreboot", "echo a\rreboot"])
def test_a_newline_in_one_command_is_refused_because_it_would_send_two_commands(command):
    gate, human, _ = make_gate(stage=AUTO)
    result = judge(gate, command)
    assert result.status is GateStatus.REFUSED and result.stop.code == reasons.MULTILINE_COMMAND and human.questions == []
    assert_explained_stop(result)


def test_a_trailing_newline_is_just_trimmed():
    gate, _, _ = make_gate()
    result = judge(gate, "ls\n")
    assert result.ready and result.send[0].raw == "ls"


@pytest.mark.parametrize("command", ["ls \x03", "ls \x1b[A", "ls \x00", "ls \x7f", "echo \x04"])
def test_control_characters_are_refused(command):
    gate, _, _ = make_gate(stage=AUTO)
    result = judge(gate, command)
    assert result.status is GateStatus.REFUSED and result.stop.code == reasons.CONTROL_CHARACTERS
    assert_explained_stop(result)


def test_a_tab_is_refused_because_the_device_may_complete_it():
    # 以前は通していた。機器の補完で、分類・承認した文と実行される文が食い違うので、制御文字として断る（バグ調査 2026-12-09）
    gate, _, _ = make_gate()
    result = judge(gate, "echo a\tb")
    assert result.status is GateStatus.REFUSED and result.stop.code == reasons.CONTROL_CHARACTERS


# ---- 伏せ字の記号 ----


@pytest.mark.parametrize(
    "command",
    [
        "echo <secret:1>",
        "mysql -p<secret:12>",
        "echo <既知の秘密>",
        "echo <長い語>",
        "echo <折り返しの続きがある秘密の行>",
        "echo <見えない文字のある行>",
        "echo <値>",
    ],
)
def test_a_command_with_a_masking_symbol_is_not_sent(command):
    human = FakeHuman()
    gate, _, _ = make_gate(human, stage=AUTO)
    result = judge(gate, command)
    assert result.status is GateStatus.REFUSED and result.stop.code == reasons.MASK_SYMBOL and result.send == ()
    assert human.of_type(port.ApprovalQuestion) == []
    assert "<" in result.stop_detail
    assert_explained_stop(result)


def test_an_ordinary_redirect_from_a_file_is_not_a_masking_symbol():
    gate, _, _ = make_gate()
    assert judge(gate, "wc -l < /var/log/messages").ready
    assert judge(gate, "cat < /etc/hostname").ready


def test_a_masking_symbol_in_one_line_of_a_batch_refuses_the_whole_batch():
    gate, _, _ = make_gate()
    result = judge(gate, ["ls", "echo <secret:3>"])
    assert result.stop.code == reasons.MASK_SYMBOL


# ---- 接続先の軽い確認 ----


def test_a_prompt_with_another_hostname_is_not_sent_and_the_human_is_told():
    human = FakeHuman(target=None)
    gate, _, _ = make_gate(human)
    result = gate.evaluate(step("ls"), screen("other-sw02#"))
    assert result.status is GateStatus.NEEDS_HUMAN and result.stop.code == reasons.TARGET_MISMATCH and result.send == ()
    (question,) = human.of_type(port.TargetMismatchQuestion)
    assert question.registered_host == "core-sw01.example.local" and question.prompt_host == "other-sw02"
    assert result.target.status == "mismatch"
    assert_explained_stop(result)


def test_the_human_can_continue_and_the_result_says_it_continued_with_a_mismatch():
    human = FakeHuman(target=port.TargetChoice.CONTINUE)
    gate, _, _ = make_gate(human)
    result = gate.evaluate(step("ls"), screen("other-sw02#"))
    assert result.ready and result.target.status == "mismatch_continued"
    assert any("一致しないまま" in note for note in result.notes)


def test_continuing_is_not_remembered():
    human = FakeHuman(target=port.TargetChoice.CONTINUE)
    gate, _, _ = make_gate(human)
    gate.evaluate(step("ls"), screen("other-sw02#"))
    gate.evaluate(step("ls"), screen("other-sw02#"))
    assert len(human.of_type(port.TargetMismatchQuestion)) == 2  # 1手ごとに聞く


def test_the_human_can_stop():
    gate, _, _ = make_gate(FakeHuman(target=port.TargetChoice.STOP))
    assert gate.evaluate(step("ls"), screen("other-sw02#")).stop.code == reasons.TARGET_MISMATCH


@pytest.mark.parametrize("prompt", ["core-sw01#", "CORE-SW01#", "Core-Sw01(config)#", "core-sw01>"])
def test_the_part_before_the_first_dot_matches_and_case_does_not_matter(prompt):
    human = FakeHuman()
    gate, _, _ = make_gate(human)
    result = gate.evaluate(step("ls"), screen(prompt))
    assert result.ready and result.target.status == "match" and human.of_type(port.TargetMismatchQuestion) == []


@pytest.mark.parametrize(
    ("prompt", "device"),
    [
        ("admin@core-sw01:~$", "core1"),  # Linux
        ("[root@core-sw01 ~]#", "core1"),  # RHEL
        ("admin@router1>", "rtr1"),  # Juniper
        ("ROUTER1#", "rtr1"),  # Cisco
        ("router1(config-if)#", "rtr1"),  # Cisco の設定モード
        ("admin@router1#", "rtr1"),
        ("lab-sw01#", "lab1"),  # 登録名は LAB-SW01（大文字小文字を区別しない）
    ],
)
def test_the_hostname_is_read_from_linux_rhel_cisco_and_juniper_prompts(prompt, device):
    gate, human, _ = make_gate(FakeHuman(target=None))
    result = gate.evaluate(step("ls", device), screen(prompt))
    assert result.target.status == "match", (prompt, result.target)


@pytest.mark.parametrize(
    ("prompt", "device"),
    [
        ("admin@core-sw02:~$", "core1"),
        ("[root@core-sw011 ~]#", "core1"),
        ("admin@router2>", "rtr1"),
        ("router#", "rtr1"),
        ("core#", "core1"),  # 部分一致は合わない
        ("sw01#", "core1"),
    ],
)
def test_a_different_name_does_not_match(prompt, device):
    gate, human, _ = make_gate(FakeHuman(target=None))
    result = gate.evaluate(step("ls", device), screen(prompt))
    assert result.target.status == "mismatch" and result.stop.code == reasons.TARGET_MISMATCH


def test_an_unregistered_hostname_is_not_stopped_and_says_it_was_not_checked():
    human = FakeHuman()
    gate, _, _ = make_gate(human)
    result = gate.evaluate(step("ls", "web01"), screen("whatever-box#"))
    assert result.ready and result.target.status == "unverified"
    assert any("確認していません" in note for note in result.notes) and human.questions == []


def test_a_registered_hostname_that_cannot_be_read_from_the_prompt_is_a_mismatch():
    from commandpilot.safety.gate.screen import ScreenState
    from commandpilot.terminal.completion.types import PromptState

    human = FakeHuman(target=None)
    gate, _, _ = make_gate(human)
    # 大元が空になる形（@ の後ろが : で始まる）は、ホスト名が読めない
    state = PromptState(base="admin@:~", terminators=frozenset({">", "#", "$"}), privilege="$", mode=None)
    result = gate.evaluate(step("ls"), ScreenState("admin@:~$", state))
    assert result.target.status == "mismatch" and result.target.prompt_host is None
    assert human.of_type(port.TargetMismatchQuestion)[0].prompt_host is None


def test_the_target_check_comes_after_the_screen_check():
    human = FakeHuman()
    gate, _, _ = make_gate(human)
    result = gate.evaluate(step("ls"), screen("other-sw02#", typing=True))
    assert result.stop.code == reasons.UNSENT_TYPING and human.of_type(port.TargetMismatchQuestion) == []


# ---- 止まる理由の表 ----


def test_every_reason_has_a_title_an_explanation_and_next_actions():
    assert set(reasons.REASONS) >= {
        reasons.EMPTY_COMMAND, reasons.NOT_AT_PROMPT, reasons.UNSENT_TYPING, reasons.FULLSCREEN, reasons.TARGET_MISMATCH,
        reasons.MASK_SYMBOL, reasons.NEVER_ENDS, reasons.DECLINED, reasons.AWAITING_APPROVAL, reasons.NEEDS_HUMAN,
        reasons.RECONFIRM, reasons.UNKNOWN_DEVICE,
    }
    for code, reason in reasons.REASONS.items():
        assert reason.code == code and reason.title.strip() and reason.explanation.strip() and reason.next_actions, code
        assert reason.to_dict()["next_action_labels"]
    assert {action.label for action in reasons.NextAction} == {"やり直す", "承認する", "手動で操作する", "中止する"}


def test_the_stop_kinds_of_results():
    gate, _, _ = make_gate(FakeHuman(approval=None), stage=MANUAL)
    assert judge(gate, "ls").stop_kind is port.StopKind.AWAITING_APPROVAL
    assert judge(gate, "tail -f x").stop_kind is port.StopKind.NEEDS_HUMAN
    ok_gate, _, _ = make_gate(stage=SEMI)
    assert judge(ok_gate, "ls").stop_kind is None


def test_the_result_can_be_written_as_a_dictionary_for_the_work_record_and_the_cli():
    import json

    gate, _, _ = make_gate(stage=MANUAL)
    for command in ("ls", "tail -f x", "touch /tmp/x"):
        data = judge(gate, command).to_dict()
        json.dumps(data, ensure_ascii=False)  # JSON にできる
        assert {"status", "device", "stop", "lines", "approval", "target", "llm", "notes", "send"} <= set(data)
