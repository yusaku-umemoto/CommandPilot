"""REQ-77：報告の並べ方（flows/report_layout.py）。順は 結論 → 確かめた項目（表）→ 未解明の点 → 推奨する次の対応 →（乗り込みの記録）→ 詳しい根拠。
結果の状態はコードが値から決め、表にコマンドの全文を繰り返さない。値はすべて架空。
"""

from __future__ import annotations

from commandpilot.flows.investigate import CriterionResult, EvidenceItem, Report
from commandpilot.flows.report_layout import (
    CODE_NOTE,
    LIMIT_NOTE,
    STATUS_MET,
    STATUS_NOT_MET,
    STATUS_UNVERIFIED,
    build_layout,
    clip,
    criterion_status,
    layout_text,
    steps_text,
)

LONG_COMMAND = "systemctl list-unit-files --no-pager cron* crond* ; ls -l /etc/cron.d ; ls -ld /var/spool/cron"


def report(**more) -> Report:
    base = dict(
        conclusion="cron は動いている。\n設定は /etc/cron.d にある。",
        evidence=(
            EvidenceItem("F1", LONG_COMMAND, "cron.service は enabled", steps=(5, 6, 7)),
            EvidenceItem("F2", "ip -brief addr", "eth0 は 192.0.2.11/24", steps=(8,)),
        ),
        criteria_results=(
            CriterionResult("C1", "cron のサービスが有効かどうかがわかっている", True, fact_ids=("F1",), steps=(5, 6, 7), value="enabled"),
            CriterionResult("C2", "IP アドレスがわかっている", True, fact_ids=("F2",), steps=(8,), value="192.0.2.11/24"),
            CriterionResult("C3", "原因が分かっている", False),
        ),
        unknowns=("原因は分からない",),
        next_steps=("ログを見る\n```\njournalctl -u cron -n 50\n```",),
        task_id="T20261128-100000-ab12",
        made_by="llm",
    )
    base.update(more)
    return Report(**base)


def test_the_text_comes_in_the_order_conclusion_table_unknowns_next_steps_detail():
    text = layout_text(build_layout(report()))
    heads = ["【結論】", "【確かめた項目】", "【未解明の点】", "【推奨する次の対応】", "【詳しい根拠】"]
    assert [text.index(head) for head in heads] == sorted(text.index(head) for head in heads)
    assert "乗り込みの記録" not in text  # 乗り込んでいなければ出さない


def test_the_table_has_a_header_and_one_row_per_condition_and_does_not_repeat_the_command():
    text = layout_text(build_layout(report()))
    table = text.split("【確かめた項目】\n")[1].split("\n\n")[0].splitlines()
    assert table[0] == "| 項目 | 結果 | 分かった値 | 根拠 |" and table[1] == "| --- | --- | --- | --- |"
    assert len(table) == 2 + 3
    assert table[2].endswith("| 達成 | enabled | 手順5, 手順6, 手順7 |")
    assert table[4].endswith("| 未達成 |  | － |")
    assert "systemctl" not in "\n".join(table)  # コマンドの全文は表に出さない
    assert LONG_COMMAND in text.split("【詳しい根拠】")[1]  # 詳しい根拠には残す


def test_the_item_is_cut_to_30_characters_and_the_full_sentence_stays_in_the_detail():
    sentence = "cron のサービスが有効かどうかと、設定ファイルの置き場所と、実行するユーザーがわかっている"
    layout = build_layout(report(criteria_results=(CriterionResult("C1", sentence, True),)))
    assert len(layout["rows"][0]["item"]) <= 30 and layout["rows"][0]["item"].endswith("…")
    assert sentence in layout_text(layout).split("【詳しい根拠】")[1]
    assert clip("a" * 31) == "a" * 29 + "…" and clip("短い") == "短い"


def test_a_vertical_bar_in_a_cell_is_replaced_with_a_full_width_one_so_the_table_holds():
    row = CriterionResult("C1", "A | B を確かめる", True, value="x | y")
    text = layout_text(build_layout(report(criteria_results=(row,))))
    line = [item for item in text.splitlines() if item.startswith("| A")][0]
    assert line.count("|") == 5 and "A ｜ B" in line and "x ｜ y" in line


def test_the_status_is_decided_by_the_code_from_the_values_and_a_code_made_report_is_unverified():
    assert criterion_status("llm", True) == STATUS_MET and criterion_status("llm", False) == STATUS_NOT_MET
    assert criterion_status("code", False) == STATUS_UNVERIFIED and criterion_status("code", True) == STATUS_UNVERIFIED
    layout = build_layout(report(made_by="code"))
    assert [row["status"] for row in layout["rows"]] == [STATUS_UNVERIFIED] * 3
    assert [row["status_text"] for row in layout["rows"]] == ["未確認"] * 3
    assert layout["note"] == CODE_NOTE
    assert build_layout(report(stopped_by_limit=True))["note"] == LIMIT_NOTE and build_layout(report())["note"] == ""


def test_the_step_numbers_are_written_as_step_n():
    assert steps_text((5, 7)) == "手順5, 手順7" and steps_text(()) == ""


def test_a_multi_line_conclusion_keeps_its_lines_and_the_cleaners_are_applied():
    layout = build_layout(report(), line=lambda text: f"<{text}>", text=lambda text: text.upper())
    assert layout["conclusion"].count("\n") == 1 and layout["conclusion"].startswith("CRON は動いている。")
    assert layout["rows"][1]["value"] == "<192.0.2.11/24>" and layout["evidence"][0]["command"] == f"<{LONG_COMMAND}>"


def test_the_hop_record_is_between_the_next_steps_and_the_detail_only_with_hops():
    class Hop:
        def line(self) -> str:
            return "機器 web02 に乗り込みました（元：core1）。元の機器に戻りました"

    text = layout_text(build_layout(report(hops=(Hop(),))))
    assert text.index("【推奨する次の対応】") < text.index("【乗り込みの記録】") < text.index("【詳しい根拠】")
    assert "- 機器 web02 に乗り込みました" in text


def test_a_report_without_conditions_or_evidence_says_none_in_each_place():
    text = layout_text(build_layout(report(criteria_results=(), evidence=(), unknowns=(), next_steps=())))
    assert text.count("（なし）") >= 5


def test_the_words_are_the_ones_decided_in_req64_for_the_screen_the_copy_and_the_cli():
    assert LIMIT_NOTE == "※ 上限に達したため、途中までのレポートです"
    assert CODE_NOTE == "※ レポートの生成に失敗したため、LLM を使わず調査メモから作成したレポートです"
    text = layout_text(build_layout(report()))
    assert "完了条件：" in text and "完了の条件：" not in text and "- C1 " in text


def test_the_achievement_comes_only_from_the_results_of_the_conditions():
    met, unmet = CriterionResult("C1", "時刻", True), CriterionResult("C2", "1行", False)
    cases = [((met, unmet), "llm", "一部達成（1/2）"), ((met,), "llm", "達成（1/1）"), ((unmet,), "llm", "未達成（0/1）"), ((unmet, unmet), "code", "未確認（2 件）"), ((), "llm", "")]
    for results, made_by, text in cases:
        layout = build_layout(report(criteria_results=results, made_by=made_by))
        assert layout["achievement"]["text"] == text
        assert (f"達成状況：{text}" in layout_text(layout)) is bool(text)
