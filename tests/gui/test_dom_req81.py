"""REQ-81：設定の画面の直し（2回目）の画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM
（tests/gui/dom_harness.js）で動かす。ブラウザの本物の描き方・ドラッグの当たり判定は、窓を開くテスト（test_window_ui_req81.py。ui の印）と持ち主の手での確認が見る。

- 件23：［保存］1つ・変えたタブの印・変えたものだけを順に保存・途中で失敗したら止まる・安全性を下げる変更の確認は1回・閉じるときの知らせ（settings_save_req81）
- 件15：設定の画面を動かす・最大化／元に戻す・はみ出さない・覚える（settings_move_req81）
- 件13・16・20・24・10：端末ログの［AI アシスタント］・保存モードの説明の1行・音声入力のタブ・全体の既定に従う・外部への送信の説明（settings_misc_req81）
- 件32：AI の欄の使用する LLM プロファイルは、既定のプロファイルが使えればそれ、使えなければ先頭が最初から選ばれる（ai_default_profile_req81）
- 件14・19：CLI のパスの［確認］・［新規作成］で種類を選ぶ画面は、ai_profiles シナリオの中（test_dom_behavior.py）で確かめる

見張りの確かめ：変えたものだけを保存する行・安全の設定を1つの計画にまとめる行・既定のプロファイルを選ぶ行・はみ出しを止める行を壊した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

import pytest

from tests.gui.test_dom_behavior import assert_scenario_check_fails, run_scenario


def test_one_save_button_saves_the_changed_tabs_in_order_stops_at_a_failure_asks_once_for_a_lowering_and_tells_about_unsaved_changes_on_close():
    result = run_scenario("settings_save_req81")
    assert result["savedAll"] == ["display", "connect", "log"]  # 表示とキー → 接続 → 端末ログの順（シナリオの確かめが、止まり方・印・確認の1回を見る）
    assert result["stopped"] is True and result["cancelled"] is True and result["applied"] is True
    assert result["noticeCancel"] is True and result["discard"] is True and result["saveAndClose"] is True


def test_the_settings_dialog_can_be_dragged_inside_the_main_window_maximized_and_restored_and_remembers_it():
    result = run_scenario("settings_move_req81")
    assert result["moved"] == [230, 120]
    assert result["clamped"] is True and result["resized"] == [100, 100]
    assert result["maximizeToggle"] is True and result["dblclick"] is True and result["remembered"] is True


def test_the_log_assistant_the_storage_description_the_voice_tab_the_global_default_wording_and_the_outbound_hint():
    result = run_scenario("settings_misc_req81")
    assert result["logAssistant"] is True and result["storageDesc"] is True and result["voiceTab"] is True
    assert result["topFolder"]["llm"] == "全体の既定に従う（今：許可しない）"
    assert set(result["lowerFolder"]["must"]) == {"親フォルダから継承"}
    assert result["outboundHint"] is True


def test_the_ai_pane_chooses_the_default_profile_when_it_is_usable_and_the_first_one_when_not_and_never_leaves_it_empty():
    result = run_scenario("ai_default_profile_req81")
    assert result["defaultChosen"] == "p2"
    assert result["userChoiceKept"] is True and result["fellBackToDefault"] is True and result["firstWhenNoDefault"] is True and result["single"] is True


def test_the_harness_notices_when_the_new_screen_code_breaks(tmp_path):
    """見張りの確かめ：REQ-81 の要の行を壊した terminal.js では、シナリオの確かめで落ちる。"""
    # 変えたものだけを保存する（印と同じ比べ方）
    assert_scenario_check_fails("settings_save_req81", tmp_path, "const pending = settingsSavers.filter(saver => saver.draft !== true && saverDirty(saver));", "const pending = settingsSavers.filter(() => true);")
    # 途中で失敗したら止まる
    assert_scenario_check_fails("settings_save_req81", tmp_path, "if (!outcome.ok) {\n          if (key ===", "if (false) {\n          if (key ===")
    # 安全の設定の確認の取りやめを、保存できたことにしない
    assert_scenario_check_fails("settings_save_req81", tmp_path, "if (outcome === 'applied') return { ok: true };", "return { ok: true };")
    # 保存の途中でプロファイルが替わったら、残りは保存せずに止める（安全に効く印を、元のプロファイルに付けない）
    assert_scenario_check_fails("ai_profiles", tmp_path, "if (!llmStillSame(startId)) {   //", "if (false) {   //")
    # 止めるかは「まだ保存していないもの」で見る（先に保存し終えた表示とキーを、残りに数えない）
    assert_scenario_check_fails("ai_profiles", tmp_path, "afterProfile.includes(item.key) || item.viaSafety === true", "item.key !== 'llm_profile'")
    # プロファイルを保存したあと、打ちかけの上限・印を欄に戻す
    assert_scenario_check_fails("ai_profiles", tmp_path, "llmRestoreTyped(typed);\n          }\n        }", "}\n        }")
    # 閉じるときの知らせ
    assert_scenario_check_fails("settings_save_req81", tmp_path, "if (tabs.length === 0) {", "if (true) {")
    # はみ出しを止める
    assert_scenario_check_fails("settings_move_req81", tmp_path, "return { x: Math.min(Math.max(0, x), maxX), y: Math.min(Math.max(0, y), maxY) };", "return { x, y };")
    # 既定のプロファイルを選ぶ
    assert_scenario_check_fails("ai_default_profile_req81", tmp_path, "const preferred = tab.ai.choices.find(choice => choice.id === result.default_id);",
                                "const preferred = undefined;")
    # 見える最上位のフォルダの継承の文
    assert_scenario_check_fails("settings_misc_req81", tmp_path, "(result.is_top === true ?", "(false ?")
