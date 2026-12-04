"""画面の AI の欄へ送る中身（REQ-79。gui/ai_view.py）：レポートの「乗り込みの記録」・写しの文・乗り込める機器の知らせ・AI 用シェルの「端末ログ一時停止」の文。値は架空。"""

from __future__ import annotations

from commandpilot.flows import progress as pg
from commandpilot.flows.investigate import (
    HOP_RETURNED,
    HOP_ROUTE_IN_SESSION,
    CriterionResult,
    EvidenceItem,
    HopFact,
    InvestigateOutcome,
    Report,
)
from commandpilot.gui import ai_view
from commandpilot.safety.gate.ai_shell import PROBLEM_LAUNCH, PROBLEM_LOG_PAUSED

HOP = HopFact("C1000", "Ubuntu", HOP_ROUTE_IN_SESSION, "今の機器から乗り込み（人が選んだ）", prompt_check="match", returned=HOP_RETURNED)
LINE = "機器 Ubuntu に乗り込みました（元：C1000。道：今の機器から乗り込み（人が選んだ）。プロンプトのホスト名が登録と一致）。元の機器に戻りました"


def report(**more) -> Report:  # noqa: ANN003
    fields = dict(
        conclusion="Ubuntu の IP は 192.0.2.30", evidence=(EvidenceItem("F1", "[Ubuntu] ip -brief addr", "eth0 UP 192.0.2.30/24"),),
        criteria_results=(CriterionResult("C1", "IP が分かる", True),), unknowns=(), next_steps=("ログを見る",), task_id="T20261128-100000-ab12", made_by="llm",
    )
    fields.update(more)
    return Report(**fields)


def outcome(rep: Report | None) -> InvestigateOutcome:
    return InvestigateOutcome(exit_code=0, reason="sufficient", end_kind="completed", device="C1000", report=rep, task_id="T20261128-100000-ab12")


def test_the_report_view_has_the_hop_lines_and_an_empty_list_without_a_hop():
    assert ai_view.report_view(report(hops=(HOP,)))["hops"] == [LINE]
    assert ai_view.report_view(report())["hops"] == []


def test_the_prompt_check_texts_for_an_unregistered_host_name_are_shown():
    fact = HopFact("C1000", "Ubuntu", HOP_ROUTE_IN_SESSION, "今の機器から乗り込み", prompt_check="unverified")
    shown = ai_view.report_view(report(hops=(fact,)))["hops"][0]
    assert "ホスト名が機器一覧に未登録のため、プロンプトは確かめていません" in shown and "乗り込みました" in shown


def test_the_report_text_has_the_hop_record_between_the_next_steps_and_the_detail_only_with_a_hop():
    with_hop = ai_view.outcome_view(outcome(report(hops=(HOP,))))
    text = ai_view.report_text(device="C1000", ask="Ubuntu を調べて", state=None, steps=[], approvals=[], questions=[], outcome=with_hop)
    assert "【乗り込みの記録】" in text and f"- {LINE}" in text
    assert text.index("【推奨する次の対応】") < text.index("【乗り込みの記録】") < text.index("【詳しい根拠】")  # REQ-77：次の対応の後・詳しい根拠の前
    without = ai_view.outcome_view(outcome(report()))
    plain = ai_view.report_text(device="C1000", ask="x", state=None, steps=[], approvals=[], questions=[], outcome=without)
    assert "乗り込みの記録" not in plain


def test_the_devices_notice_is_a_plain_text_line_of_the_hop_band():
    view = ai_view.progress_view(pg.HopProgress("devices", "C1000", "", "乗り込める機器：2 台を AI に伝えました"))
    assert view["section"] == ai_view.SECTION_AI_HOP and view["phase"] == "devices"
    assert view["lines"] == ["乗り込める機器：2 台を AI に伝えました"]
    assert view["active"] is False and view["warning"] is False  # 乗り込み中の印にも、注意の印にもならない


def test_the_shell_view_says_it_could_not_check_when_the_log_is_paused_and_keeps_the_old_text_otherwise():
    paused = ai_view.ai_shell_view(pg.AiShellProgress("start", "clean", problem=PROBLEM_LOG_PAUSED, log_paused=True))
    assert paused["lines"] == [PROBLEM_LOG_PAUSED] and paused["log_paused"] is True
    other = ai_view.ai_shell_view(pg.AiShellProgress("start", "clean", problem=PROBLEM_LAUNCH))
    assert other["lines"] == [f"AI 用シェルを使用できません：{PROBLEM_LAUNCH}（{ai_view.AI_SHELL_MANUAL_TEXT}）"] and other["log_paused"] is False
