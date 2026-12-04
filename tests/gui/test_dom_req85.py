"""端末・タブ・ログの画面の直し（REQ-85）を、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM で動かす（tests/gui/dom_harness.js）。

確かめること：
- タブを16個開いても、タブの並びにあるのはタブと「＋」だけ。「登録コマンド ▾」は機器一覧の「選んだ機器に接続」の下。ログの所はタブの並びの外（件19・21）
- 操作の説明は「?」のツールチップに入っていて、ボタンと結ばれている。説明の段落は無い（件13）
- ログのメニューに「ログを表示」があり、押すと open_log_file(gen) が呼ばれる。失敗すると知らせの帯が出る（件18）
- 右上の印は、記録中は「ログ記録中」・一時停止中は「ログ停止中」・書けないときと切断の後は出ない（件24）
- 「ログフォルダを開く」は上の帯の［設定］の左。一番下の行・秘密の注意の文は無い（件22・23）
- AI 用シェルの仮のプロンプトにプロンプトの色が付く。AI の番の間だけ、同じ行の AI が送ったコマンドが橙になる。描いた文字の数・機器へ送る口・貼り付けの口には色の指定が入らない（件6）

見張りの確かめ：AI 用シェルの形を外す・AI の番の条件を外す・「ログを表示」の呼び出しを外すと、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import assert_scenario_check_fails, run_scenario


def test_sixteen_tabs_keep_only_tabs_and_plus_in_the_tab_row_and_the_help_and_log_parts_are_moved():
    result = run_scenario("tabs_req85")
    assert result == {"tabs": 16}  # 並び・説明のツールチップ・ログのメニュー・右上の印・上の帯の並びは、シナリオの確かめが見る


def test_the_ai_shell_prompt_is_colored_and_only_the_ai_command_line_gets_the_orange():
    assert run_scenario("ai_command_color") == {"ok": True}


def test_dropping_the_ai_shell_prompt_shape_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("ai_command_color", tmp_path,
                                "promptMatchLength = text => {\n    const m = PROMPT_CISCO.exec(text) || PROMPT_LINUX.exec(text) || PROMPT_AI_SHELL.exec(text);",
                                "promptMatchLength = text => {\n    const m = PROMPT_CISCO.exec(text) || PROMPT_LINUX.exec(text);")


def test_dropping_the_ai_turn_condition_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("ai_command_color", tmp_path, "const ai = tab.aiTurn === true;", "const ai = true;")


def test_dropping_the_view_log_call_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("tabs_req85", tmp_path, "api().open_log_file(tab.gen)", "api().open_log_folder(tab.gen)")


def test_putting_the_commands_button_back_into_the_tab_row_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("tabs_req85", tmp_path, "tabsBar.replaceChildren(...items, $('new-tab'));",
                                "tabsBar.replaceChildren(...items, $('new-tab'), $('commands-open'));")


def test_hiding_the_recording_badge_is_noticed(tmp_path: Path):
    assert_scenario_check_fails("tabs_req85", tmp_path, "recording: { text: 'ログ記録中', cls: 'cp-log-badge--recording' }, ", "")
