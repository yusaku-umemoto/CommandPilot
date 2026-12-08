"""資料の添付の画面の動き（REQ-72）を、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM で動かす（tests/gui/dom_harness.js）。

見張りの確かめ：isTrusted の確かめ・1 秒の確かめ・札を捨てる呼び出し・確認の窓を通る道を消した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_scenario

SOURCE = (STATIC / "terminal.js").read_text("utf-8")


def test_the_attachment_list_the_confirm_window_and_the_choices_behave_as_decided():
    result = run_scenario("ai_attach")
    assert result == {"listed": 3, "waited": True, "rebuilt": True, "sent": True, "imagesBlocked": True, "refused": True}


def test_removing_the_trusted_check_of_the_send_button_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("ai_attach", tmp_path, "if (event.isTrusted !== true) return;   // 人が実際に押したときだけ", "")


def test_removing_the_trusted_check_of_the_choices_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("ai_attach", tmp_path, "if (event.isTrusted !== true) return;   // 人が実際に切り替えたときだけ（JavaScript から作ったイベントでは切り替えない）", "")


def test_removing_the_one_second_check_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("ai_attach", tmp_path, "if (attachLeft(state) > 0) return;   // 出てから 1 秒は送らない（押せない形にした見た目だけに頼らない）", "")


def test_not_counting_the_wait_again_after_a_rebuild_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        "ai_attach", tmp_path, "state.shownAt = performance.now();   // 出てから 1 秒は押せない（作り直すたびに数え直す）",
        "state.shownAt = -10000;")


def test_starting_without_the_confirm_window_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        "ai_attach", tmp_path, "if (aiHasMaterials(current.ai)) openAttachConfirm(current);", "if (false) openAttachConfirm(current);")


def test_not_dropping_the_ticket_on_cancel_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("ai_attach", tmp_path, "await api().ai_attach_cancel(state.tab.gen);", "")


def test_not_rebuilding_after_a_refusal_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("ai_attach", tmp_path, "if (result !== null && result.confirm_again === true) loadAttachPreview(", "if (false) loadAttachPreview(")


def test_the_screen_code_has_no_innerhtml_for_the_attachment_part_and_never_sends_a_path():
    start = SOURCE.index("// ---- 資料の添付（REQ-72")
    end = SOURCE.index("// ---- 状態の帯・進み具合")
    block = SOURCE[start:end]
    assert "innerHTML" not in block and "outerHTML" not in block and "insertAdjacentHTML" not in block
    assert "api().ai_attach_file(attachGen(tab), checked.name, data)" in block and "path" not in block.replace("pathname", "")  # 名前と中身だけ。パスを送らない・持たない
