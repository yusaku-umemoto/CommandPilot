"""REQ-86（ADR-0042）：AI の欄をチャットの形にした画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM で動かす
（tests/gui/dom_harness.js）。偽の api・偽の画面の知らせだけで動かし、機器にも LLM にもつながない。

確かめること：入力の所が欄のいちばん下で、マイクと送信が入力欄の枠の中にある／答えは数行で、［詳しいレポート］の窓に状況・表・根拠・コマンドと出力・
完了条件・止めた理由が全部ある／状況の行は3つだけ（呼び出し N 回（今月 M／上限）・LLM プロファイル・承認モード）／承認モードを入力欄のそばで変えられ、
下げる側は確認の窓が出て（やめたら元の値に戻る）、上げる側は確認なしで変わる／設定の画面には承認モードの選択が無い／［手動で操作］⇄［AI に戻す］／
続けての質問で会話が上に積まれる／前の会話を開ける／手順が10を超えても番号が切れない。

見張りの確かめ：入力の所の並び（HTML。test_static_req86.py が見る）・状況の3つ・下げるときの確認の呼び出し・［AI に戻す］の呼び出しなどを壊した terminal.js では、
シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import assert_scenario_check_fails, run_scenario

NAME = "chat_req86"


def test_the_chat_layout_the_three_status_items_the_stage_switch_the_human_turn_and_the_previous_conversations_behave_as_decided():
    result = run_scenario(NAME)
    assert result["layout"] is True and result["status"] == 3 and result["answerLines"] == 3 and result["steps"] == 12
    assert result["cancelled"] is True and result["lowered"] is True and result["raised"] is True and result["stageEvent"] is True
    assert result["settingsMoved"] is True and result["report"] is True and result["stacked"] is True and result["humanTurn"] is True
    assert result["newConversation"] is True and result["previous"] is True and result["previousReport"] is True


def test_adding_a_fourth_item_to_the_status_row_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "$('ai-status-calls').textContent = aiCallsLine(ai);", "$('ai-status-calls').textContent = `${aiCallsLine(ai)}　推定料金：0 円`;")


def test_writing_the_stage_without_the_protected_plan_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "outcome = await submitProtected({ mode: 'set', changes: [{ place: 'config.toml', setting: AI_STAGE_SETTING, value: wanted }] }, say, async () => {});",
                                "outcome = 'applied';")


def test_not_calling_the_resume_door_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "result = await api().ai_resume(tab.gen);", "result = { ok: true };")


def test_not_swapping_the_manual_button_for_the_resume_button_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "$('ai-resume').hidden = !(ai.running && ai.humanTurn);", "$('ai-resume').hidden = true;")


def test_not_stacking_the_previous_request_on_a_follow_up_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "    if (ai.outcome !== null) {   // 続けての質問（REQ-86）：前の依頼（吹き出し・進み具合・答え）を、会話の上に積む", "    if (false) {")  # REQ-96 で、積む処理を stackPreviousTurn に集めた


def test_not_updating_the_marks_when_python_says_the_stage_changed_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "      stageChanged(event.stage, event.label);\n      return;", "      return;")


def test_not_putting_the_end_link_in_the_step_row_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "aiEl('button', 'cp-ai-step-jump', '端末へ')", "aiEl('button', 'cp-ai-step-jump', '端末の該当箇所へ移動')")


def test_not_opening_the_window_for_the_detailed_report_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "    if (!aiReportDialog.open) aiReportDialog.showModal();", "")


def test_not_asking_python_for_the_previous_conversation_list_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "      result = await api().ai_conversations(gen);", "      result = { ok: true, items: [] };")
