"""REQ-99（ADR-0046）の画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM（tests/gui/dom_harness.js）で動かす。
偽の api・偽の画面の知らせだけで動かし、機器にも LLM にもつながない。

確かめること：設定を保存した知らせ（接続の欄の初めの値がすぐ入れ替わる・変えた行と「戻せません」・［元に戻す］は出ない）・使い方の質問の答え（文字だけ・HTML にならない・答えから操作は起きない）・
画面を開く（決まった設定のタブだけ・知らない名前は何もしない・ほかの窓が開いているときは重ねない・フォルダは決まったときだけ）。

見張りの確かめ：どれかを壊した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_node, run_scenario

NAME = "ai_settings_req99"
SOURCE = (STATIC / "terminal.js").read_text("utf-8")


def test_the_settings_notice_the_usage_answer_and_the_screen_opening_behave_as_decided():
    result = run_scenario(NAME)
    for key in ("settingsNotice", "settingsNoticeTolerant", "answerAsText", "screensOpen", "screensIgnored", "folderScreen"):
        assert result[key] is True, key


def test_the_screen_list_in_the_page_is_the_list_the_python_side_knows():
    """画面の JS の設定のタブの一覧（``APP_SCREEN_SETTINGS_TABS``）は、Python の ``SETTINGS_TABS`` と同じ（index.html の data-settings-tab にもある）。"""
    import re

    from commandpilot.parts.app_ops import SETTINGS_TABS

    listed = re.search(r"const APP_SCREEN_SETTINGS_TABS = \[([^\]]*)\]", SOURCE)
    assert listed is not None
    assert re.findall(r"'([a-z_]+)'", listed.group(1)) == list(SETTINGS_TABS)
    html = (STATIC / "index.html").read_text("utf-8")
    tabs = set(re.findall(r'data-settings-tab="([a-z_]+)"', html))
    assert set(SETTINGS_TABS) <= tabs


def test_opening_a_screen_with_a_name_outside_the_list_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (APP_SCREEN_SETTINGS_TABS.includes(target)) {", "if (target !== '' && target !== 'folder' && target !== 'ai_stage') {")


def test_opening_a_screen_on_top_of_another_window_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (target === 'none' || anyDialogOpen()) break;", "if (target === 'none') break;")


def test_opening_the_folder_settings_without_a_folder_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (typeof event.folder === 'string' && event.folder !== '') openFolderSettings(event.folder);", "openFolderSettings(String(event.folder));")


def test_letting_a_usage_answer_be_put_in_as_html_is_noticed(tmp_path: Path):
    old = "box.append(aiEl('p', `cp-ai-answer-text${event.kind === 'not_written' ? ' cp-ai-answer-text--not-written' : ''}`, typeof event.text === 'string' ? event.text : ''));"
    assert old in SOURCE
    broken = tmp_path / "terminal-broken-html-answer.js"
    broken.write_text(SOURCE.replace(old, "const body = aiEl('p', 'cp-ai-answer-text'); body.innerHTML = String(event.text); box.append(body);"), encoding="utf-8")
    done = run_node(NAME, broken)
    assert done.returncode != 0 and "innerHTML は使わない" in done.stderr  # 画面の部品が、HTML として入れる形を断って落ちる


def test_the_usage_answer_code_never_uses_innerhtml_eval_or_api_calls():
    start = SOURCE.index("const answerEntry = event =>")
    end = SOURCE.index("// 前の依頼を会話の上に積む", start)
    code = SOURCE[start:end]
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "new Function", "api()", "callApi", "ai_answer", "appDo"):
        assert forbidden not in code, forbidden


def test_not_putting_the_new_connect_defaults_in_at_once_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.comfort_extra !== null && typeof event.comfort_extra === 'object') applyConnectDefaults(event.comfort_extra);",
                                "if (false) applyConnectDefaults(event.comfort_extra);")
