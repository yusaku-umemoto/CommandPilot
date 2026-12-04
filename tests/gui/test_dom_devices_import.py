"""機器一覧を取り込む画面の動き（REQ-78）を、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM で動かす（tests/gui/dom_harness.js）。

見張りの確かめ：isTrusted の確かめ・機種の選び方を付けて確認し直す道・確認の窓を通る道を消した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_scenario

SOURCE = (STATIC / "terminal.js").read_text("utf-8")


def test_the_entrances_the_confirm_the_platform_choice_and_the_import_behave_as_decided():
    result = run_scenario("devices_import")
    assert result == {"imports": 2}  # 取り込みの口は、人が実際に押した2回（1回は書けた・1回は確認の窓へ）だけ呼ばれた。作ったクリックでは呼ばれない（シナリオの確かめが細かく見る）


def test_removing_the_trusted_check_of_the_import_button_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        "devices_import", tmp_path,
        "if (event.isTrusted !== true) return;   // JavaScript から作ったクリックでは取り込まない（取り込むのは、人が実際に取り込みを押したときだけ）", "")


def test_not_sending_the_platform_choice_again_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("devices_import", tmp_path, "platforms: { ...now.platforms } };", "platforms: {} };")


def test_skipping_the_protect_window_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(
        "devices_import", tmp_path,
        "openProtect(result, editSay, afterEdit);   // 確認の窓が要る計画のとき：「変更する」を押したときだけ書かれる", "")


def test_letting_the_apply_button_work_without_a_ticket_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("devices_import", tmp_path, "$('import-apply').disabled = !result.can_import;", "$('import-apply').disabled = false;")


def test_not_dropping_the_confirmation_when_the_input_changes_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("devices_import", tmp_path, "$('import-folder').addEventListener('input', dropImportPreview);", "")
    assert_scenario_check_fails("devices_import", tmp_path, "      dropImportPreview();   // 別のファイルを選んだので、前の確認は使えない", "")


def test_the_confirmation_table_has_a_head_and_a_body():
    start = SOURCE.index("const importDevicesTable")
    block = SOURCE[start:SOURCE.index("const importPlatformRow")]
    assert "createElement('thead')" in block and "createElement('tbody')" in block and "tbody.append(row)" in block


def test_the_import_part_has_no_innerhtml_and_never_calls_a_writing_door_other_than_the_import():
    start = SOURCE.index("// ---------------------------------------------------------------- 機器一覧を取り込む（REQ-78）")
    end = SOURCE.index("// ---- 機器の窓（足す・直すで共通）")
    block = SOURCE[start:end]
    assert "innerHTML" not in block and "outerHTML" not in block and "insertAdjacentHTML" not in block
    for name in ("device_save", "folder_add", "protected_apply", "protected_plan"):
        assert f"api().{name}" not in block  # 書くのは devices_import（確認の窓では protected_apply が別の場所で呼ばれる）
    assert "api().devices_import(token)" in block and "api().devices_import_preview(request)" in block
