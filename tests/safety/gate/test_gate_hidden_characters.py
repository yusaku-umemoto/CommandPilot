"""送信ゲートが、人の目に見えない文字の入ったコマンドを断る（REQ-44）。値はすべて架空。

見えない文字は、ソースの中でも文字そのものを書かず、``\\uNNNN`` で書く。
"""

from __future__ import annotations

import io

import pytest

from commandpilot.cli import render_gate
from commandpilot.cli.ask_tty import TtyHuman
from commandpilot.safety.gate import hidden_chars, port, reasons
from commandpilot.safety.gate.result import GateStatus
from commandpilot.safety.gate.run_result import RunStatus
from commandpilot.settings.config import ApprovalStage
from commandpilot.settings.devices import model
from tests.safety.gate.support import FakeHuman, judge, make_gate, screen, step

MANUAL, SEMI, AUTO = ApprovalStage.MANUAL, ApprovalStage.SEMI_AUTO, ApprovalStage.AUTO

# (名前, コマンド, 詳しくの欄に出る形)
REFUSED = [
    ("zero-width-space", "rm -rf /tmp/a\u200b", "\\u200b"),
    ("line-separator", "ls\u2028reboot", "\\u2028"),
    ("right-to-left-override", "ls\u202e", "\\u202e"),
    ("ideographic-space", "echo\u3000a", "\\u3000"),
    ("nbsp", "ls\u00a0-l", "\\u00a0"),
    ("lone-surrogate", "ls \ud800", "\\ud800"),
    ("bom", "ls\ufeff", "\\ufeff"),
    ("isolate", "ls \u2066", "\\u2066"),
    ("paragraph-separator", "ls\u2029reboot", "\\u2029"),
    ("tag-character", "ls\U000e0041", "\\U000e0041"),
    ("leading-ideographic-space", "\u3000ls", "\\u3000"),
    ("trailing-nbsp", "ls\u00a0", "\\u00a0"),
    ("trailing-line-separator", "ls\u2028", "\\u2028"),
]


def assert_refused_for_hidden(result, shown: str) -> None:
    assert result.status is GateStatus.REFUSED and not result.ready
    assert result.stop.code == reasons.HIDDEN_CHARACTERS
    assert result.send == () and result.send is not None
    assert shown in result.stop_detail
    assert not any(hidden_chars.is_hidden(char) for char in result.stop_detail)
    stop = result.stop
    assert stop.title.strip() and stop.explanation.strip() and stop.next_actions
    labels = [action.label for action in stop.next_actions]
    assert "やり直す" in labels and "手動で操作する" in labels and "承認する" not in labels
    assert reasons.NextAction.APPROVE not in stop.next_actions


# ---- 断る ----


@pytest.mark.parametrize(("command", "shown"), [(c, s) for _, c, s in REFUSED], ids=[n for n, _, _ in REFUSED])
def test_a_command_with_a_hidden_character_is_refused_without_asking_a_human(command, shown):
    human = FakeHuman()
    gate, _, _ = make_gate(human, stage=SEMI)
    result = judge(gate, command)
    assert_refused_for_hidden(result, shown)
    assert human.questions == []  # 人には何も聞いていない


def test_the_detail_lists_each_character_once_in_order():
    gate, _, _ = make_gate(FakeHuman())
    result = judge(gate, "a\u200bb\u3000c\u200bd")
    assert result.stop_detail == "見えない文字: \\u200b・\\u3000"


def test_a_hidden_character_only_on_the_second_line_of_a_batch_is_refused_with_the_line_number():
    gate, _, _ = make_gate(FakeHuman())
    result = judge(gate, ["ls", "pwd\u200b"])
    assert_refused_for_hidden(result, "\\u200b")
    assert result.stop_detail.startswith("2行目に、")


def test_a_hidden_character_in_the_reply_is_refused_and_nothing_is_sent():
    human = FakeHuman()
    gate, _, _ = make_gate(human)
    result = gate.evaluate(step("reboot", reply="y\u200b"), screen("core-sw01#"))
    assert_refused_for_hidden(result, "\\u200b")
    assert "確認の質問への答え" in result.stop_detail
    assert human.questions == []


def test_an_ordinary_reply_is_not_refused_by_this_check():
    gate, _, _ = make_gate(FakeHuman())
    result = gate.evaluate(step("reboot", reply="y"), screen("core-sw01#"))
    assert result.stop is None or result.stop.code != reasons.HIDDEN_CHARACTERS


# ---- 承認では通らない ----


@pytest.mark.parametrize("stage", [MANUAL, SEMI, AUTO])
def test_it_is_refused_in_every_stage_even_if_a_human_would_say_ok(stage):
    human = FakeHuman()  # OK を返す偽の人
    gate, _, _ = make_gate(human, stage=stage)
    result = judge(gate, "touch /tmp/x\u200b")
    assert_refused_for_hidden(result, "\\u200b")
    assert human.approvals_asked == 0


def test_it_is_refused_with_every_must_approve_item_off():
    human = FakeHuman()
    gate, _, _ = make_gate(human, stage=AUTO, root_must={item: False for item in model.MUST_APPROVE_ITEMS})
    result = judge(gate, "reboot\u3000now")
    assert_refused_for_hidden(result, "\\u3000")
    assert human.approvals_asked == 0


def test_a_reply_with_a_hidden_character_is_refused_in_auto_too():
    human = FakeHuman()
    gate, _, _ = make_gate(human, stage=AUTO)
    result = gate.evaluate(step("reboot", reply="y\u00a0"), screen("core-sw01#"))
    assert_refused_for_hidden(result, "\\u00a0")
    assert human.approvals_asked == 0


# ---- 通る ----


@pytest.mark.parametrize(
    "command",
    ["echo \"日本語の文\"", "grep 'エラー' /var/log/app.log", "echo \"全角の文字\"", "ls -l", "show ip route 192.0.2.1"],  # タブは制御文字として断る（test_gate_checks）
)
def test_ordinary_commands_pass(command):
    gate, _, _ = make_gate(FakeHuman(), stage=AUTO)
    result = judge(gate, command)
    assert result.stop is None or result.stop.code != reasons.HIDDEN_CHARACTERS
    assert result.status is not GateStatus.REFUSED


def test_a_trailing_newline_is_still_stripped_and_passes():
    gate, _, _ = make_gate(FakeHuman(), stage=AUTO)
    result = judge(gate, "ls\n")
    assert result.ready


# ---- 今の判定のまま ----


def test_control_characters_are_still_refused_as_control_characters():
    gate, _, _ = make_gate(FakeHuman())
    assert judge(gate, "ls \x03").stop.code == reasons.CONTROL_CHARACTERS


def test_a_command_of_only_ideographic_spaces_is_still_empty():
    gate, _, _ = make_gate(FakeHuman())
    assert judge(gate, "\u3000").stop.code == reasons.EMPTY_COMMAND


def test_a_newline_in_the_middle_is_still_multiline_even_with_a_hidden_character():
    gate, _, _ = make_gate(FakeHuman())
    assert judge(gate, "ls\nreboot\u200b").stop.code == reasons.MULTILINE_COMMAND


# ---- 部品 ----


def test_the_finder_uses_four_digits_and_eight_for_large_characters():
    assert hidden_chars.find_hidden("\u00a0\u0085\u200b\U000e0041") == ("\\u00a0", "\\u200b", "\\U000e0041")  # \x85 は制御文字（ここでは扱わない）
    assert hidden_chars.find_hidden("日本語 abc\t~") == ()


def test_private_use_and_unassigned_characters_are_not_refused():
    assert hidden_chars.find_hidden("\ue000\U000f0000\u0378") == ()


# ---- 理由の表 ----


def test_the_reason_is_in_the_table_and_has_no_approve_action():
    reason = reasons.REASONS[reasons.HIDDEN_CHARACTERS]
    assert reason.code == "hidden_characters" and reason.title == "見えない文字がある" and reason.explanation
    assert reasons.NextAction.APPROVE not in reason.next_actions
    assert reasons.HIDDEN_CHARACTERS + reasons.AFTER_SENT_SUFFIX not in reasons.REASONS


# ---- CLI の表示 ----


def test_the_cli_text_shows_the_escape_and_not_the_character():
    gate, _, _ = make_gate(FakeHuman())
    shown = render_gate.render_stop(judge(gate, "rm -rf /tmp/a\u200b"))
    assert "見えない文字がある" in shown and "\\u200b" in shown
    assert "\u200b" not in shown


def test_the_cli_human_is_not_asked_and_nothing_hidden_reaches_the_terminal():
    err = io.StringIO()
    gate, _, _ = make_gate(TtyHuman(io.StringIO("yes\n"), err), stage=MANUAL)
    result = judge(gate, "rm -rf /tmp/a\u200b")
    assert result.stop.code == reasons.HIDDEN_CHARACTERS
    assert err.getvalue() == ""  # 承認の問いは出ていない
    assert "\u200b" not in render_gate.render_stop(result)


# ---- 1手を実行する流れ ----


def test_run_stops_without_sending_and_the_record_has_the_code_but_not_the_character(make_device_world):
    w = make_device_world()
    w.device.script("ls", output="a\r\n")
    sent_before = len(w.device.link.lines)
    result = w.run(step("ls\u200b"))
    assert result.status is RunStatus.STOPPED and result.stop.code == reasons.HIDDEN_CHARACTERS
    assert len(w.device.link.lines) == sent_before  # 機器へは何も送っていない
    last = w.record.rows[-1]
    assert last["type"] == "gate_stopped"
    assert last["reason"] == reasons.HIDDEN_CHARACTERS
    assert "\u200b" not in str(w.record.rows[1:])  # 詳しくの欄には、\u200b の形だけ
    assert "\\u200b" in last["detail"]
