"""人に聞く口（ADR-0021 決定3）：同じ場面を、人がいない・CLI（偽の TTY）・偽の3つの中身に通す（REQ-37）。"""

from __future__ import annotations

import io

import pytest

from commandpilot.cli import render_gate
from commandpilot.cli.ask_tty import TtyHuman
from commandpilot.cli.exit_codes import ExitCode, exit_code_for_stop
from commandpilot.flows.human import HumanPort, NoHuman
from commandpilot.safety.gate import port, reasons
from commandpilot.safety.gate.result import GateStatus
from commandpilot.settings.config import ApprovalStage
from tests.safety.gate.support import FakeHuman, judge, make_gate, screen, step

MANUAL, SEMI = ApprovalStage.MANUAL, ApprovalStage.SEMI_AUTO

KINDS = ["none", "cli", "fake"]


def human_of(kind: str, typed: str = "", *, fake_answer=port.ApprovalChoice.APPROVE):
    """3つの中身。cli は ``typed``（人が打つ文字。\\n 区切り）を標準入力にする偽の TTY。"""
    if kind == "none":
        return NoHuman(), None
    if kind == "cli":
        err = io.StringIO()
        return TtyHuman(io.StringIO(typed), err), err
    return FakeHuman(approval=fake_answer), None


def question(**kw) -> port.ApprovalQuestion:
    base = dict(
        device="core1", hostname="core-sw01.example.local", stage="semi_auto", stage_label="半自動", unit_configured="per_step",
        unit_effective="per_step", unit_note="", commands=("touch /tmp/x",), send_texts=("touch /tmp/x ; printf end",),
        lines=(port.LineView("touch /tmp/x", "change", "変更", ("外への送信",), ("変更の一覧に当たりました",)),),
        need_reasons=("半自動の段階で、変更なので OK が要ります",), must_off=("危険",),
    )
    base.update(kw)
    return port.ApprovalQuestion(**base)


# ---- 承認：3つの中身で同じ場面 ----


@pytest.mark.parametrize(
    ("kind", "typed", "status", "code"),
    [
        ("none", "", GateStatus.AWAITING_APPROVAL, ExitCode.AWAITING_APPROVAL),  # 人がいない：承認が要る行の手前で止まる（5）
        ("cli", "yes\n", GateStatus.READY, None),
        ("cli", "y\n", GateStatus.REFUSED, ExitCode.NEEDS_HUMAN),
        ("cli", "YES\n", GateStatus.REFUSED, ExitCode.NEEDS_HUMAN),
        ("cli", "\n", GateStatus.REFUSED, ExitCode.NEEDS_HUMAN),
        ("cli", "", GateStatus.REFUSED, ExitCode.NEEDS_HUMAN),  # 入力の終わり
        ("cli", "ok\n", GateStatus.REFUSED, ExitCode.NEEDS_HUMAN),
        ("cli", "core1\n", GateStatus.REFUSED, ExitCode.NEEDS_HUMAN),  # 機器名を打っても通らない（yes を打たせる）
        ("fake", "", GateStatus.READY, None),
    ],
)
def test_a_change_in_semi_auto_through_the_three_humans(kind, typed, status, code):
    human, _ = human_of(kind, typed)
    gate, _, _ = make_gate(human)
    result = judge(gate, "touch /tmp/x")
    assert result.status is status
    if code is None:
        assert result.ready and result.stop_kind is None
    else:
        assert exit_code_for_stop(result.stop_kind) is code
        assert result.stop.title and result.stop.explanation and result.stop.next_actions
        assert result.send == ()


@pytest.mark.parametrize("kind", KINDS)
def test_a_read_in_semi_auto_asks_nobody_in_any_of_the_three(kind):
    human, err = human_of(kind, "")
    gate, _, _ = make_gate(human)
    assert judge(gate, "ls").ready
    assert err is None or err.getvalue() == ""


@pytest.mark.parametrize("kind", KINDS)
def test_no_human_means_no_default_answer(kind):
    """3つのどの中身も、答えが無ければ承認にならない（既定の答えは無い）。"""
    human, _ = human_of(kind, "", fake_answer=None)
    gate, _, _ = make_gate(human, stage=MANUAL)
    result = judge(gate, "ls")
    assert not result.ready and result.send == ()


def test_the_cli_shows_everything_the_adr_asks_for_and_nothing_is_sent_without_yes():
    human, err = human_of("cli", "yes\n")
    gate, _, _ = make_gate(human, stage=SEMI, root_must={"dangerous": False})
    result = judge(gate, "touch /tmp/x")
    shown = err.getvalue()
    for text in ("core1", "core-sw01.example.local", "半自動", "ステップごと", "touch /tmp/x", "commandpilot-end", "変更", "危険"):
        assert text in shown, text
    assert "yes" in shown and "必ず承認をオフにしている項目" in shown
    assert result.ready


def test_the_cli_approval_reads_only_one_line():
    stdin = io.StringIO("yes\nyes\n")
    human = TtyHuman(stdin, io.StringIO())
    assert human.ask_approval(question()) is port.ApprovalChoice.APPROVE
    assert stdin.readline() == "yes\n"  # 2つ目は読んでいない


def test_the_cli_survives_an_unreadable_input():
    class Broken(io.StringIO):
        def readline(self, *args, **kwargs):
            raise OSError("closed")

    assert TtyHuman(Broken(), io.StringIO()).ask_approval(question()) is port.ApprovalChoice.DECLINE


def test_no_human_has_the_documented_answers_to_every_question():
    human = NoHuman()
    assert human.interactive is False
    assert human.ask_approval(question()) == port.NoAnswer(port.StopKind.AWAITING_APPROVAL)
    assert human.ask_send_unknown(port.SendUnknownQuestion("core1", "x", port.SCENE_TICKET_UNKNOWN)) == port.NoAnswer(port.StopKind.SEND_UNKNOWN)
    assert human.ask_target_mismatch(port.TargetMismatchQuestion("core1", "a", "b", "a#")) == port.NoAnswer(port.StopKind.NEEDS_HUMAN)
    assert human.ask_long_stall(port.LongStallQuestion("core1", "x", 60.0)) == port.NoAnswer(port.StopKind.NEEDS_HUMAN)
    assert human.hand_over(port.HandoverQuestion("core1", port.HANDOVER_PASSWORD)) == port.NoAnswer(port.StopKind.NEEDS_HUMAN)
    # これまでの上限の質問は、そのまま（やめて報告する）
    from commandpilot.flows.human import LimitQuestion

    assert human.ask_limit(LimitQuestion("per_minute", 3, 3, True, 60)) is False


# ---- 接続先が合わない ----


@pytest.mark.parametrize(
    ("kind", "typed", "ready"),
    [("none", "", False), ("cli", "yes\n", True), ("cli", "y\n", False), ("cli", "", False), ("fake", "", True)],
)
def test_a_target_mismatch_through_the_three_humans(kind, typed, ready):
    human, _ = human_of(kind, typed)
    if kind == "fake":
        human.target = port.TargetChoice.CONTINUE
    gate, _, _ = make_gate(human)
    result = gate.evaluate(step("ls"), screen("other-sw02#"))
    assert result.ready is ready
    if not ready:
        assert result.stop.code == reasons.TARGET_MISMATCH and exit_code_for_stop(result.stop_kind) is ExitCode.NEEDS_HUMAN


def test_the_cli_shows_both_hostnames_for_a_mismatch():
    human, err = human_of("cli", "")
    gate, _, _ = make_gate(human)
    gate.evaluate(step("ls"), screen("other-sw02#"))
    assert "core-sw01.example.local" in err.getvalue() and "other-sw02" in err.getvalue()


# ---- 送れたか不明・長い停止・操作を渡す ----


UNKNOWN_Q = port.SendUnknownQuestion("core1", "touch /tmp/x", port.SCENE_DISCONNECT_WHILE_SENDING)
STALL_Q = port.LongStallQuestion("core1", "tail -n 5 x", 95.0)


@pytest.mark.parametrize(
    ("kind", "typed", "expected"),
    [
        ("none", "", port.NoAnswer(port.StopKind.SEND_UNKNOWN)),
        ("fake", "", port.SendUnknownChoice.UNSURE),
        ("cli", "送られた\n", port.SendUnknownChoice.SENT),
        ("cli", "送られていない\n", port.SendUnknownChoice.NOT_SENT),
        ("cli", "わからない\n", port.SendUnknownChoice.UNSURE),
        ("cli", "\n", port.SendUnknownChoice.UNSURE),
        ("cli", "", port.SendUnknownChoice.UNSURE),
        ("cli", "yes\n", port.SendUnknownChoice.UNSURE),  # それ以外は「わからない」
    ],
)
def test_send_unknown_through_the_three_humans(kind, typed, expected):
    human, _ = human_of(kind, typed)
    assert human.ask_send_unknown(UNKNOWN_Q) == expected


@pytest.mark.parametrize(
    ("kind", "typed", "expected"),
    [
        ("none", "", port.NoAnswer(port.StopKind.NEEDS_HUMAN)),
        ("fake", "", port.StallChoice.HUMAN_OPERATES),
        ("cli", "w\n", port.StallChoice.WAIT),
        ("cli", "待つ\n", port.StallChoice.WAIT),
        ("cli", "a\n", port.StallChoice.ABORT),
        ("cli", "中止する\n", port.StallChoice.ABORT),
        ("cli", "h\n", port.StallChoice.HUMAN_OPERATES),
        ("cli", "\n", port.StallChoice.HUMAN_OPERATES),  # 空は「人が操作する」
        ("cli", "", port.StallChoice.HUMAN_OPERATES),  # 入力の終わりも
        ("cli", "zzz\n", port.StallChoice.HUMAN_OPERATES),
    ],
)
def test_a_long_stall_through_the_three_humans(kind, typed, expected):
    human, _ = human_of(kind, typed)
    assert human.ask_long_stall(STALL_Q) == expected


@pytest.mark.parametrize("handover", port.HANDOVER_KINDS)
@pytest.mark.parametrize("kind", KINDS)
def test_handing_over_through_the_three_humans(kind, handover):
    human, err = human_of(kind, "")
    answer = human.hand_over(port.HandoverQuestion("core1", handover, command="sudo -i", detail="x\x1b[2J"))
    assert answer == (port.NoAnswer(port.StopKind.NEEDS_HUMAN) if kind == "none" else port.HandoverAck.SHOWN)
    if err is not None:
        assert "core1" in err.getvalue() and "\x1b" not in err.getvalue()  # 機器から来た文字の制御文字は直して出す


def test_the_password_handover_says_the_screen_goes_to_no_llm_and_the_ai_does_not_type():
    text = render_gate.render_handover(port.HandoverQuestion("core1", port.HANDOVER_PASSWORD))
    assert "LLM に送信しません" in text and "AI は送信しません" in text


# ---- 文を作る側 ----


def test_control_characters_from_the_device_are_escaped_in_every_text():
    evil = "a\x1b]0;x\x07b\x00"
    texts = [
        render_gate.render_approval(question(device=evil, commands=(evil,), send_texts=(evil,))),
        render_gate.render_send_unknown(port.SendUnknownQuestion(evil, evil, port.SCENE_TICKET_UNKNOWN)),
        render_gate.render_target_mismatch(port.TargetMismatchQuestion(evil, evil, evil, evil)),
        render_gate.render_long_stall(port.LongStallQuestion(evil, evil, 1.0)),
        render_gate.render_handover(port.HandoverQuestion(evil, port.HANDOVER_FULLSCREEN, command=evil, detail=evil, notes=(evil,))),
    ]
    for text in texts:
        assert "\x1b" not in text and "\x07" not in text and "\x00" not in text
        assert "\\x1b" in text


def test_every_send_unknown_scene_has_its_own_sentence():
    seen = {render_gate.render_send_unknown(port.SendUnknownQuestion("c", "x", scene)) for scene in port.SEND_UNKNOWN_SCENES}
    assert len(seen) == 4  # REQ-42：送った後、終わりを見る前に切れた場面が増えて4つ
    after = render_gate.render_send_unknown(port.SendUnknownQuestion("c", "x", port.SCENE_DISCONNECT_AFTER_SENT, after_sent=True))
    assert "送った後に切れました" in after and "送信済みです" in after


def test_render_stop_has_reason_explanation_examples_and_next_actions():
    gate, _, _ = make_gate()
    text = render_gate.render_stop(judge(gate, "tail -f x"))
    assert "終了しない形式のコマンド" in text and "例：" in text and "次にできること：" in text and "手動で操作する" in text
    assert render_gate.render_stop(judge(gate, "ls")).startswith("止まっていません")


# ---- 終了コード ----


def test_exit_codes_of_the_stop_kinds():
    assert exit_code_for_stop(port.StopKind.AWAITING_APPROVAL) is ExitCode.AWAITING_APPROVAL == 5
    assert exit_code_for_stop(port.StopKind.NEEDS_HUMAN) is ExitCode.NEEDS_HUMAN == 3
    assert exit_code_for_stop(port.StopKind.SEND_UNKNOWN) is ExitCode.ANOMALY == 1  # ADR-0006 の表：1 は送れたか不明を含む
    assert exit_code_for_stop("something-new") is ExitCode.NEEDS_HUMAN


def test_the_flows_port_inherits_the_gate_port():
    """人に聞く口は、ゲートの口の型を引き継ぐ（上限の質問も残る）。3つの中身が5つの問いと上限の質問を全部持つ。"""
    gate_methods = {"ask_approval", "ask_send_unknown", "ask_target_mismatch", "ask_long_stall", "hand_over"}
    assert gate_methods <= set(dir(HumanPort)) and {"ask_limit", "wait_notice", "wait_done", "interactive"} <= set(dir(HumanPort))
    for impl in (NoHuman, TtyHuman, FakeHuman):
        assert gate_methods <= set(dir(impl)), impl
    assert {"ask_limit", "wait_notice", "wait_done"} <= set(dir(NoHuman)) and {"ask_limit", "wait_notice", "wait_done"} <= set(dir(TtyHuman))


def test_a_port_that_raises_does_not_let_anything_through():
    class Boom(FakeHuman):
        def ask_approval(self, q):
            raise RuntimeError("boom")

        def ask_target_mismatch(self, q):
            raise RuntimeError("boom")

    gate, _, _ = make_gate(Boom(), stage=MANUAL)
    assert judge(gate, "ls").status is GateStatus.NEEDS_HUMAN
    assert gate.evaluate(step("ls"), screen("other-sw02#")).stop.code == reasons.TARGET_MISMATCH


# ---- 見えない文字・見え方がだまされる文字（レビューの指摘） ----

HIDDEN = {
    "​": "\\u200b",  # 幅のない空白
    "‮": "\\u202e",  # 文字の向きを変える
    "⁦": "\\u2066",
    "⁩": "\\u2069",
    " ": "\\u2028",  # 行区切り
    " ": "\\u2029",  # 段落区切り
    "\ud800": "\\ud800",  # 対になっていないサロゲート
    " ": "\\xa0",  # NBSP
    "　": "\\u3000",  # 全角空白
    "﻿": "\\ufeff",
    "\U000e0041": "\\U000e0041",  # タグ文字
    "\x1b": "\\x1b",
    "\x85": "\\x85",
}


@pytest.mark.parametrize(("char", "shown"), list(HIDDEN.items()))
def test_hidden_characters_are_shown_as_escapes_in_every_text(char, shown):
    command = f"rm -rf /tmp/a{char}"
    texts = [
        render_gate.render_approval(question(commands=(command,), send_texts=(command,), device=command, hostname=command)),
        render_gate.render_send_unknown(port.SendUnknownQuestion(command, command, port.SCENE_TICKET_UNKNOWN)),
        render_gate.render_target_mismatch(port.TargetMismatchQuestion(command, command, command, command)),
        render_gate.render_long_stall(port.LongStallQuestion(command, command, 1.0)),
        render_gate.render_handover(port.HandoverQuestion(command, port.HANDOVER_FULLSCREEN, command=command, detail=command, notes=(command,))),
    ]
    for text in texts:
        assert command not in text and f"rm -rf /tmp/a{shown}" in text  # 文の組み立て自体の全角空白などは別。コマンドの中のものが直されている


def test_a_line_separator_does_not_look_like_two_lines_in_the_approval_text():
    text = render_gate.render_approval(question(commands=("ls reboot",), send_texts=("ls reboot",)))
    assert "ls\\u2028reboot" in text and " " not in text


def test_ordinary_characters_are_left_alone():
    assert render_gate.safe("show ip route 192.0.2.1 日本語のコメント ~!@#") == "show ip route 192.0.2.1 日本語のコメント ~!@#"
    assert render_gate.safe(" ") == " "


def test_a_zero_width_space_is_refused_before_the_approval_is_asked_through_the_cli():
    """REQ-44：見えない文字は、承認を聞く前にゲートで断る。端末には文字そのものが出ず、止めた結果の文に ``\\u200b`` の形で出る。
    承認の文で見えるようにする仕組みそのものは、上の13種の表の試験で確かめている。"""
    human, err = human_of("cli", "yes\n")
    gate, _, _ = make_gate(human)
    result = judge(gate, "rm -rf /tmp/a​")
    assert result.stop.code == reasons.HIDDEN_CHARACTERS and not result.ready
    assert err.getvalue() == ""  # 承認の問いは出ていない
    shown = render_gate.render_stop(result)
    assert "​" not in shown and "\\u200b" in shown


# ---- 続けるか（上限以外の止める条件。REQ-38）：人がいない・CLI（偽の TTY）・偽の3つの中身で同じ場面 ----

from commandpilot.flows.human import CONTINUE_KINDS, ContinueQuestion  # noqa: E402


def continue_question(kind: str = "no_new_facts") -> ContinueQuestion:
    return ContinueQuestion(kind, 4, "2 周続けて、新しい事実が出ませんでした")


@pytest.mark.parametrize("kind", CONTINUE_KINDS)
def test_the_four_kinds_are_asked_the_same_way_in_the_three_humans(kind):
    for human, expected in ((NoHuman(), False), (FakeHuman(continue_answer=True), True), (FakeHuman(continue_answer=False), False)):
        assert human.ask_continue(continue_question(kind)) is expected
    err = io.StringIO()
    assert TtyHuman(io.StringIO("c\n"), err).ask_continue(continue_question(kind)) is True


def test_no_human_stops_without_asking():
    assert NoHuman().interactive is False and NoHuman().ask_continue(continue_question()) is False


@pytest.mark.parametrize(("typed", "answer"), [("c\n", True), ("C\n", True), ("continue\n", True), ("続ける\n", True), ("\n", False), ("", False),
                                              ("y\n", False), ("yes\n", False), ("stop\n", False)])
def test_the_cli_continues_only_when_c_is_typed(typed, answer):
    err = io.StringIO()
    assert TtyHuman(io.StringIO(typed), err).ask_continue(continue_question()) is answer
    shown = err.getvalue()
    assert "調査を続けますか" in shown and "2 周続けて、新しい事実が出ませんでした" in shown and "4 周目" in shown


def test_the_cli_question_text_has_hidden_characters_made_visible():
    err = io.StringIO()
    TtyHuman(io.StringIO("\n"), err).ask_continue(ContinueQuestion("round_limit", 15, "上限\u202eに来た"))
    shown = err.getvalue()
    assert "\\u202e" in shown and "\u202e" not in shown  # \u6587\u5b57\u306e\u5411\u304d\u3092\u5909\u3048\u308b\u6587\u5b57\u306f\u3001\u305d\u306e\u307e\u307e\u306f\u51fa\u3055\u306a\u3044


def test_the_cli_treats_a_broken_input_as_stop():
    class Broken:
        def readline(self):
            raise OSError("closed")

    assert TtyHuman(Broken(), io.StringIO()).ask_continue(continue_question()) is False


def test_a_continue_question_must_have_one_of_the_four_kinds():
    assert set(CONTINUE_KINDS) == {"no_new_facts", "all_duplicate", "round_limit", "replan_again"}
    with pytest.raises(ValueError):
        ContinueQuestion("something_else", 1, "x")


def test_the_three_humans_follow_the_human_port_shape():
    for human in (NoHuman(), TtyHuman(io.StringIO(), io.StringIO()), FakeHuman()):
        assert callable(human.ask_continue) and callable(human.ask_limit)


def test_the_approval_says_the_reason_first_in_plain_words_and_marks_the_line_that_needs_it():
    """決定者 2026-12-09：理由を一番上に・判定はやさしい言葉（「読むだけ（参照系）」）・承認が要る行に印。分類そのものは変えない。"""
    read = port.LineView("ls", "read", "参照系", (), (), decision="pattern", decision_label="パターン")
    unknown = port.LineView("testparm -sv", "unknown", "分類不明", (), (), decision="unmatched", decision_label="該当なし")
    text = render_gate.render_approval(question(commands=("ls", "testparm -sv"), send_texts=("ls", "testparm -sv"), lines=(read, unknown),
                                                need_reasons=("2行目：分類不明のため",), need_lines=(2,)))
    rows = text.splitlines()
    assert rows[1].strip() == "OK が要る理由：" and rows[2].strip() == "- 2行目：分類不明のため"
    assert "1行目 読むだけ（参照系）" in text and "判定のしかた：分類ルールの型に当たりました" in text
    assert "2行目 分類不明　← 承認が要る行" in text and "判定のしかた：どの分類ルールにも当たりませんでした" in text
    assert "1行目 読むだけ（参照系）　←" not in text and "パターン" not in text


def test_the_gate_tells_which_lines_need_the_approval():
    from commandpilot.safety.gate import approval
    from commandpilot.safety.classify.types import Category, Classification

    need = approval.decide(approval.ApprovalStage.SEMI_AUTO, [Classification("ls", Category.READ, frozenset(), ()), Classification("testparm", Category.UNKNOWN, frozenset(), ())], {})
    assert [reason.line for reason in need.reasons] == [2]
