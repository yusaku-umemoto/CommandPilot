"""REQ-77：画面へ渡す報告・進捗の中身（gui/ai_view.py）。印の調子（ok・ng・warn・muted）は値から決まり、複数行の文は改行を残し、
コピーの文字は CLI と同じ順・同じ並びになる。値はすべて架空。
"""

from __future__ import annotations

from commandpilot.flows import progress as pg
from commandpilot.flows.investigate import CriterionResult, EvidenceItem, InvestigateOutcome, Report, StepRecord
from commandpilot.flows.report_layout import build_layout, layout_text
from commandpilot.gui import ai_view


def report(**more) -> Report:
    base = dict(
        conclusion="web01 の IP は 192.0.2.11 です。\n<script>alert(1)</script>",
        evidence=(EvidenceItem("F1", "ip -brief addr", "eth0 は 192.0.2.11/24", steps=(4,)),),
        criteria_results=(
            CriterionResult("C1", "IP アドレスがわかっている", True, fact_ids=("F1",), steps=(4,), value="192.0.2.11/24"),
            CriterionResult("C2", "原因がわかっている", False),
        ),
        unknowns=("原因は分からない\n次の行",), next_steps=("ログを見る",), task_id="T20261128-100000-ab12", made_by="llm",
    )
    base.update(more)
    return Report(**base)


def outcome(rep: Report | None, end_kind: str = "completed", exit_code: int = 0) -> InvestigateOutcome:
    return InvestigateOutcome(exit_code=exit_code, reason="sufficient", end_kind=end_kind, device="web01", report=rep, task_id="T20261128-100000-ab12")


def test_the_tone_of_a_result_badge_is_decided_by_the_code_from_the_status():
    layout = ai_view.report_view(report())["layout"]
    assert [(row["status"], row["status_text"], row["tone"]) for row in layout["rows"]] == [("met", "達成", "ok"), ("not_met", "未達成", "ng")]
    code_made = ai_view.report_view(report(made_by="code"))["layout"]
    assert [(row["status_text"], row["tone"]) for row in code_made["rows"]] == [("未確認", "warn")] * 2  # 確かめていない：「未達成」とは言わない
    assert [item["tone"] for item in layout["criteria"]] == ["ok", "ng"]


def test_the_badge_of_a_step_comes_from_what_was_sent_and_the_result():
    cases = [
        (pg.SENT, pg.RESULT_DONE, "OK", "ok"), (pg.SENT, pg.RESULT_UNEXPECTED, "要確認", "warn"), (pg.AWAITING_APPROVAL, pg.RESULT_NONE, "承認待ち", "warn"),
        (pg.REFUSED, pg.RESULT_NONE, "拒否", "ng"), (pg.UNKNOWN, pg.RESULT_NONE, "送信結果不明", "ng"), (pg.NOT_SENT, pg.RESULT_NONE, "未送信", "muted"),
    ]
    for sent, result, text, tone in cases:
        assert ai_view.step_badge(sent, result) == {"text": text, "tone": tone}
        view = ai_view.step_view(pg.StepProgress(1, "investigate", "ls", sent=sent, result=result))
        assert view["badge"] == {"text": text, "tone": tone}
    record = ai_view.step_view_of_record(StepRecord(1, "investigate", "ls", sent=pg.SENT, result=pg.RESULT_DONE))
    assert record["badge"]["text"] == "OK"


def test_the_end_badge_is_normal_stopped_failed_or_interrupted_from_the_end_kind():
    expected = {"completed": ("正常", "ok"), "needs_human": ("止まった", "warn"), "limit": ("止まった", "warn"), "awaiting_approval": ("止まった", "warn"),
                "failed": ("失敗", "ng"), "rejected": ("失敗", "ng"), "interrupted": ("中断", "muted")}
    for end_kind, (text, tone) in expected.items():
        assert ai_view.end_badge(end_kind) == {"text": text, "tone": tone}
        met = report(criteria_results=(CriterionResult("C1", "IP アドレスがわかっている", True),))
        assert ai_view.outcome_view(outcome(met, end_kind))["end_badge"] == {"text": text, "tone": tone}


def test_a_finished_report_with_an_unmet_condition_is_not_shown_as_normal():
    view = ai_view.outcome_view(outcome(report()))  # C1 は達成、C2 は未達成
    assert view["end_badge"] == {"text": "要確認", "tone": "warn"}
    assert view["end_text"] == "レポートを作成しました" and view["exit_code"] == 0  # レポートを作れたかは、達成状況と別に出す
    assert view["report"]["layout"]["achievement"] == {"status": "partial", "text": "一部達成（1/2）", "tone": "warn"}
    none = ai_view.report_view(report(criteria_results=(CriterionResult("C1", "原因", False),)))["layout"]["achievement"]
    assert none == {"status": "not_met", "text": "未達成（0/1）", "tone": "ng"}
    assert ai_view.outcome_view(outcome(report(made_by="code")))["end_badge"]["tone"] == "warn"
    assert ai_view.outcome_view(outcome(report(), "failed"))["end_badge"] == {"text": "失敗", "tone": "ng"}  # ほかの終わり方は、そのまま


def test_a_multi_line_sentence_keeps_its_line_breaks_and_only_the_unseen_characters_are_fixed():
    assert ai_view.shown_text("一行目\r\n二行目\x07\n三行目") == "一行目\n二行目\\x07\n三行目"
    assert "\n" not in ai_view.shown("一行目\n二行目")  # 今の shown は、改行も直す（1行の文用）
    view = ai_view.report_view(report())
    assert view["layout"]["conclusion"].splitlines()[0] == "web01 の IP は 192.0.2.11 です。"
    assert view["layout"]["unknowns"] == ["原因は分からない\n次の行"]


def test_html_in_an_llm_sentence_is_kept_as_text_in_the_view():
    view = ai_view.report_view(report(conclusion='<img src=x onerror=alert(1)> と **崩れた'))
    assert view["layout"]["conclusion"] == '<img src=x onerror=alert(1)> と **崩れた'


def test_the_copy_text_has_the_same_order_and_the_same_report_text_as_the_cli():
    out = ai_view.outcome_view(outcome(report()))
    text = ai_view.report_text(device="web01", ask="IP を調べて", state=None, steps=[], approvals=[], questions=[], outcome=out)
    cli_part = layout_text(build_layout(report(), line=ai_view.shown, text=ai_view.shown_text))
    assert cli_part in text  # コピー・保存の報告の部分は、CLI の出力と同じ部品の文字
    heads = ["【結論】", "【確かめた項目】", "【未解明の点】", "【推奨する次の対応】", "【詳しい根拠】"]
    assert [text.index(head) for head in heads] == sorted(text.index(head) for head in heads)
    assert text.index("【依頼】") < text.index("【レポート】") < text.index("【ステータス】") < text.index("【進捗】") < text.index("【承認】") < text.index("【質問】")
    assert "| 項目 | 結果 | 分かった値 | 根拠 |" in text and "手順4" in text
    assert "終了状態：レポートを作成しました（終了コード 0）" in text


def test_the_copy_text_has_no_color_or_markup_beyond_the_plain_markdown_like_text():
    out = ai_view.outcome_view(outcome(report()))
    text = ai_view.report_text(device="web01", ask="x", state=None, steps=[], approvals=[], questions=[], outcome=out)
    assert "cp-ai-badge" not in text and "tone" not in text
