"""AI の欄の状況の行と詳しいレポートの先頭（REQ-86。ADR-0042 決定2。gui/ai_view.py）：
状況の行は「呼び出し N 回（今月 M／上限）」・プロファイル・承認モードの3つだけ。承認単位・承認必須を無効にしている項目・送信先と接続先・ラウンド・推定料金は
詳しいレポートの先頭（状況の詳細）に出す（ADR-0015 決定4：承認必須の無効は先頭）。会話の欄の知らせ（NoticeProgress）。値はすべて架空。
"""

from __future__ import annotations

from commandpilot.flows import progress as pg
from commandpilot.gui import ai_view

BASE = dict(stage="semi_auto", unit="per_step", llm_profile="p1", calls=3, rounds=2, max_rounds=15, cost_yen=1.5, unpriced_calls=1)


def state(**more):  # noqa: ANN003, ANN201
    return ai_view.state_view(pg.StateProgress(**{**BASE, **more}), profile_name="偽の LLM", destination="192.0.2.11:22")


def test_the_calls_line_has_the_calls_and_the_month_in_the_form_of_each_limit():
    assert state(usage=pg.LlmUsage("yen", 3000, 5, 1000, 1234.4))["calls_line"] == "呼び出し 3 回（今月 1,234円／3,000円）"
    assert state(usage=pg.LlmUsage("tokens", 20_000_000, 5, 1_200_000, 0.0))["calls_line"] == "呼び出し 3 回（今月 120万トークン／2,000万トークン）"
    assert state(usage=pg.LlmUsage("calls", 3000, 42, 0, 0.0, False))["calls_line"] == "呼び出し 3 回（今月 42回／3,000回）"


def test_without_a_limit_it_shows_only_the_month_and_without_usage_only_the_calls():
    assert state(usage=pg.LlmUsage("none", None, 42, 0, 0.0, False))["calls_line"] == "呼び出し 3 回（今月 42回）"  # 縛らない：「今月 M」だけ（上限の文字は無い）
    assert "上限" not in state(usage=pg.LlmUsage("none", None, 42, 1_200_000, 0.0, True))["calls_line"]
    assert state()["calls_line"] == "呼び出し 3 回"  # 使用量が取れないとき


def test_the_status_detail_has_what_was_removed_from_the_status_line_and_the_must_off_first():
    detail = ai_view.status_detail(state(must_off=("危険", "再起動")))
    assert [item["label"] for item in detail] == ["承認必須を無効にしている項目", "承認単位", "LLM の送り先", "ラウンド", "推定料金"]
    by = {item["label"]: item["text"] for item in detail}
    assert by["承認必須を無効にしている項目"] == "危険・再起動" and by["ラウンド"] == "2/15" and "1.50 円" in by["推定料金"]
    assert "192.0.2.11:22" in by["LLM の送り先"] and "偽の LLM" in by["LLM の送り先"]
    assert ai_view.status_detail(state())[0]["text"] == "なし"
    assert ai_view.status_detail(None) == []


def test_the_report_text_starts_with_the_status_detail_before_the_report():
    text = ai_view.report_text(device="core1", ask="x", state=state(must_off=("危険",)), steps=[], approvals=[], questions=[], outcome=None)
    assert text.index("【依頼】") < text.index("【状況の詳細】") < text.index("【レポート】")
    head = text[text.index("【状況の詳細】"):text.index("【レポート】")]
    assert "承認必須を無効にしている項目：危険" in head and "ラウンド：2/15" in head and "推定料金：" in head
    assert "【状況の詳細】" not in ai_view.report_text(device="core1", ask="x", state=None, steps=[], approvals=[], questions=[], outcome=None)


def test_a_notice_progress_is_a_notice_view_not_a_step():
    item = pg.NoticeProgress(pg.NOTICE_STAGE_CHANGED, "承認モードが「手動」から「自動」に変わりました", level="warning", before="manual", after="auto")
    view = ai_view.progress_view(item)
    assert view["kind"] == ai_view.KIND_NOTICE and view["level"] == "warning" and view["notice_kind"] == pg.NOTICE_STAGE_CHANGED
    assert view["text"].startswith("承認モードが") and (view["before"], view["after"]) == ("manual", "auto")
    odd = ai_view.progress_view(pg.NoticeProgress(pg.NOTICE_CONVERSATION, "x\x1b[31m", level="bogus"))
    assert odd["level"] == "info" and "\x1b" not in odd["text"]  # 見えない文字は直す
