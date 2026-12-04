"""REQ-84：承認の画面の「送る文字」の表示用のまとまり（safety/gate/send_view.py）。値はすべて架空。

確かめること：同じときは「違う」にならず、終了マーカーは足した部分に分かれる／マーカーを付けないとき（cisco・シェルが変わるコマンド）は足した部分が空／
違う所の区切り（同じ・変わった・消えた）／ゲートが承認の問いに載せる／承認の照合（札）の材料は変わらない。
"""

from __future__ import annotations

from commandpilot.safety.gate import port
from commandpilot.safety.gate.send_view import (
    MARKER_NOTE,
    SEGMENT_CHANGED,
    SEGMENT_REMOVED,
    SEGMENT_SAME,
    build_send_view,
    diff_segments,
    split_added,
)
from commandpilot.terminal.completion.marker import marker_suffix, prepare
from tests.safety.gate.support import FakeHuman, judge, make_gate


def test_marker_suffix_is_what_prepare_adds() -> None:
    marked = prepare("df -h", id_factory=lambda: "0000abcd")
    assert marked.text == "df -h" + marker_suffix("0000abcd")
    assert marked.text == "df -h ; printf '\\033]7701;commandpilot-end;0000abcd;%d\\007' $?"  # 送る文字は1文字も変えない


def test_same_text_is_not_different_and_the_marker_is_split_off() -> None:
    sent = prepare("df -h", id_factory=lambda: "0000abcd")
    view = build_send_view("df -h", sent.text, sent.marker_id)
    assert view.differs is False
    assert view.sent_command == "df -h" and view.command == "df -h"
    assert view.added == marker_suffix("0000abcd") and view.added_note == MARKER_NOTE
    assert view.full == sent.text
    assert [(segment.kind, segment.text) for segment in view.segments] == [(SEGMENT_SAME, "df -h")]


def test_whitespace_only_difference_is_the_same() -> None:
    assert build_send_view("  df -h  ", "df -h", None).differs is False  # 前後の空白だけの違いは同じ
    assert build_send_view("echo \"a  b\"", "echo \"a b\"", None).differs is True  # 中（引用符の中）の空白の違いは、違いとして見せる


def test_no_marker_means_nothing_was_added() -> None:
    for sent in ("show version", "ssh admin@192.0.2.1"):
        view = build_send_view(sent, sent, None)
        assert view.added == "" and view.added_note == "" and view.differs is False and view.sent_command == sent
    assert split_added("df -h", "0000abcd") == ("df -h", "", "")  # 番号があっても、末尾が合わなければ足した部分は無い


def test_a_marker_for_another_id_is_not_split_off() -> None:
    sent = "df -h" + marker_suffix("11111111")
    assert split_added(sent, "22222222")[1] == ""


def test_diff_marks_the_changed_and_removed_parts() -> None:
    assert diff_segments("ls -l", "ls -l") == (diff_segments("ls -l", "ls -l")[0],)
    pieces = diff_segments("echo a;b", "echo a b")
    kinds = [piece.kind for piece in pieces]
    assert SEGMENT_REMOVED in kinds and SEGMENT_CHANGED in kinds and SEGMENT_SAME in kinds
    assert "".join(piece.text for piece in pieces if piece.kind != SEGMENT_REMOVED) == "echo a b"  # 送る文字が組み直せる
    deleted = diff_segments("rm  -f x", "rm -f x")
    assert [(piece.kind, piece.text) for piece in deleted if piece.kind == SEGMENT_REMOVED] == [(SEGMENT_REMOVED, " ")]


def test_a_really_different_text_is_flagged_and_segmented() -> None:
    view = build_send_view("echo a‮b", "echo a b", None)
    assert view.differs is True
    assert any(segment.kind != SEGMENT_SAME for segment in view.segments)


def test_very_long_texts_are_marked_changed_as_a_whole() -> None:
    long = "x" * 5000
    pieces = diff_segments(long, long + "y")
    assert [(piece.kind, len(piece.text)) for piece in pieces] == [(SEGMENT_CHANGED, 5001)]


def test_the_gate_puts_the_views_in_the_approval_question() -> None:
    human = FakeHuman()
    gate, _, _ = make_gate(human)
    judge(gate, "touch /tmp/x")
    (question,) = human.of_type(port.ApprovalQuestion)
    (view,) = question.send_views
    assert view.command == "touch /tmp/x" and view.differs is False
    assert view.added.startswith(" ; printf ") and view.full == question.send_texts[0]  # send_texts は今のまま残る（CLI が使う）
    assert question.send_texts[0] == view.sent_command + view.added


def test_the_binding_hash_does_not_depend_on_the_views() -> None:
    first_human, second_human = FakeHuman(), FakeHuman()
    gate_one, _, _ = make_gate(first_human)
    gate_two, _, _ = make_gate(second_human)
    judge(gate_one, "touch /tmp/x")
    judge(gate_two, "touch /tmp/x")
    (one,) = first_human.of_type(port.ApprovalQuestion)
    (two,) = second_human.of_type(port.ApprovalQuestion)
    assert one.binding_hash == two.binding_hash and len(one.binding_hash) == 64  # 目印の番号が違っても、札は同じ（番号は入らない）
    assert one.send_views[0].added == two.send_views[0].added  # テストの番号は同じ順で作る


def test_the_line_views_carry_the_decision_and_the_pattern() -> None:
    human = FakeHuman()
    gate, _, _ = make_gate(human)
    judge(gate, "apt-get install squid")
    (question,) = human.of_type(port.ApprovalQuestion)
    (line,) = question.lines
    assert line.category_label == "変更" and line.decision == "pattern" and line.decision_label == "パターン"
    (pattern,) = line.patterns
    assert pattern.os == "linux" and len(pattern.ident) == 16
