"""REQ-84：承認の画面へ送る問いの形（gui/ai_view.py）：送る文字の表示用のまとまり・各コマンドの判定ラベル・「パターン」ボタンが指す項目。値はすべて架空。"""

from __future__ import annotations

from commandpilot.gui import ai_view
from commandpilot.safety.gate import port
from commandpilot.safety.gate.send_view import build_send_view
from commandpilot.terminal.completion.marker import marker_suffix

EVIL = "rm -rf /‮/tmp​\x1b[31m\x07"


def question(**more) -> port.ApprovalQuestion:  # noqa: ANN003
    sent = "apt-get install squid" + marker_suffix("0000abcd")
    fields = dict(
        device="core1", hostname="core-sw01.example.local", stage="semi_auto", stage_label="半自動", unit_configured="per_step",
        unit_effective="per_step", unit_note="", commands=("apt-get install squid",), send_texts=(sent,),
        lines=(port.LineView("apt-get install squid", "change", "変更", (), ("理由",), decision="pattern", decision_label="パターン",
                             patterns=(port.PatternView("linux", "0123456789abcdef", "apt・apt-get install|…"),)),),
        need_reasons=("変更のため",), binding_hash="d" * 64,
        send_views=(build_send_view("apt-get install squid", sent, "0000abcd"),),
    )
    fields.update(more)
    return port.ApprovalQuestion(**fields)


def test_the_view_has_the_send_views_the_decision_and_the_patterns() -> None:
    view = ai_view.approval_view(question())
    (send,) = view["send_views"]
    assert send["command"] == "apt-get install squid" and send["differs"] is False
    assert send["added"].startswith(" ; printf ") and "終了マーカー" in send["added_note"]
    assert send["full"] == view["send_texts"][0]  # send_texts は今のまま残る
    assert [(piece["kind"], piece["text"]) for piece in send["segments"]] == [("same", "apt-get install squid")]
    (line,) = view["lines"]
    assert line["label"] == "変更" and line["decision"] == "pattern" and line["decision_label"] == "パターン"
    assert line["patterns"] == [{"os": "linux", "ident": "0123456789abcdef", "name": "apt・apt-get install|…"}]


def test_a_question_without_views_has_an_empty_list() -> None:
    view = ai_view.approval_view(question(send_views=()))
    assert view["send_views"] == []
    old = port.LineView("df -h", "read", "参照系", (), ())
    plain = ai_view.approval_view(question(lines=(old,)))
    assert plain["lines"][0]["decision"] == "" and plain["lines"][0]["patterns"] == []


def test_texts_are_not_cut_and_invisible_characters_are_made_visible() -> None:
    long = "echo " + "x" * 5000
    view = ai_view.approval_view(question(commands=(long,), send_texts=(long,), send_views=(build_send_view(long, long, None),)))
    (send,) = view["send_views"]
    assert len(send["command"]) == len(long) and len(send["full"]) == len(long)  # 切らない（承認は全文に結び付く）
    evil = ai_view.approval_view(question(commands=(EVIL,), send_texts=(EVIL,), send_views=(build_send_view(EVIL, EVIL, None),)))
    (shown,) = evil["send_views"]
    for text in (shown["command"], shown["sent_command"], shown["full"], *(piece["text"] for piece in shown["segments"])):
        assert "\x1b" not in text and "‮" not in text and "\x07" not in text


def test_a_different_send_text_has_marked_segments() -> None:
    view = ai_view.approval_view(question(send_views=(build_send_view("echo a;b", "echo a b", None),)))
    (send,) = view["send_views"]
    assert send["differs"] is True
    assert {piece["kind"] for piece in send["segments"]} >= {"same", "changed"}
