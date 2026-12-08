"""画面の JavaScript の動きを、窓を開かずに確かめる（REQ-30）。本物の ``terminal.js`` と ``index.html`` を、node の中の簡易の DOM
（tests/gui/dom_harness.js）で動かし、DOM の状態（隠れているか・開いているか・文字・呼んだ口）を見る。

- 見る：接続の欄の出し入れ・タブの右クリックのメニュー・設定のタブ・機器一覧の幅・フォルダの右クリックとドラッグで整理（確認の窓を必ず通る）。
  REQ-31：タブの並べ替え・帯の×・貼り付けの確認の直し・端末ログの状態の印とメニュー・切断でタブを閉じる印・Python 側のクリップボード・新しい設定の欄
- 見ない：ブラウザの本物の描き方・ドラッグの当たり判定・スクロール・フォーカス。これは窓を開くテスト（``ui`` の印。test_window_ui.py）と、
  持ち主の手での確認が見る
- node が無い環境では流さない（スキップ）。偽の画面の知らせと偽の api だけで動かし、機器にも LLM にもつながない
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
STATIC = HERE.parents[1] / "src" / "commandpilot" / "gui" / "static"
HARNESS = HERE / "dom_harness.js"
SCENARIOS = HERE / "dom_scenarios"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node が無いので、画面の JavaScript の動きは確かめられない")


def run_node(name: str, script_file: Path | None = None) -> subprocess.CompletedProcess:
    """シナリオを node で動かす。script_file を渡すと、terminal.js の代わりにそれを動かす（見張りの確かめ用）。"""
    command = [NODE, str(HARNESS), str(STATIC / "index.html"), str(STATIC / "terminal.js" if script_file is None else script_file),
               str(SCENARIOS / f"{name}.js")]
    return subprocess.run(command, capture_output=True, text=True, timeout=60, cwd=HERE)


def run_scenario(name: str) -> dict:
    """シナリオを動かし、結果（JSON）を返す。"""
    done = run_node(name)
    assert done.returncode == 0, done.stderr
    payload = json.loads(done.stdout)
    assert payload["ok"] is True
    return payload["result"]


def assert_scenario_check_fails(name: str, tmp_path: Path, old: str, new: str) -> None:
    """terminal.js の1行（old）を new に変えると、シナリオの確かめ（assert）で落ちる。道具が壊れて落ちたのではないことも見る
    （落ちた理由が AssertionError で、シナリオのファイルの行を指している）。変えた terminal.js は一時ファイルに書く（OS に依らない）。"""
    source = (STATIC / "terminal.js").read_text("utf-8")
    assert old in source, old
    broken = tmp_path / f"terminal-broken-{name}.js"
    broken.write_text(source.replace(old, new), encoding="utf-8")
    done = run_node(name, broken)
    assert done.returncode != 0
    assert "AssertionError" in done.stderr and f"{name}.js:" in done.stderr, done.stderr  # シナリオの確かめで落ちた
    assert "Cannot find module" not in done.stderr and "SyntaxError" not in done.stderr and "ENOENT" not in done.stderr


def test_the_connect_form_is_always_shown_and_connect_on_a_used_tab_opens_a_new_tab_and_the_tab_menu_works():
    result = run_scenario("connect_form")
    assert result["initial"] == {"form": False, "disconnect": True}  # 初めは接続の欄が見え、切断のボタンは見えない
    assert result["newTabOnConnect"] == 2  # 接続中のタブで［接続］を押すと、新しいタブが開く（今のタブは切れない。シナリオの確かめが見る）
    assert result["afterClosed"] is False  # 機器から切れても、欄は見える


def test_the_settings_window_has_tabs_with_one_save_button_and_opens_on_the_decided_tab():
    result = run_scenario("settings_tabs")
    assert result["openedOn"] == "safety"  # 確かめ待ちの設定があれば「安全」のタブで開く（ふだんは「表示とキー」。シナリオが見る）


def test_the_devices_pane_width_is_restored_dragged_saved_and_shrunk_to_fit_without_rewriting_the_setting():
    result = run_scenario("pane_width")
    assert result == {"restored": "300px", "shrunk": "260px", "default": ""}


def test_the_folder_menu_the_add_button_and_the_drag_and_drop_go_through_the_confirm_window():
    result = run_scenario("drag_drop")
    assert result["folderMoves"] == [["東京", "大阪"], ["東京/本社", ""]]  # 落とせない所へは、口を呼ばない


def test_req82_the_prompt_is_colored_only_on_the_screen_and_only_for_the_prompt_shapes():
    """REQ-82 件33（REQ-85 件6 で AI 用シェルも）：Cisco・Linux・AI 用シェルのプロンプトの部分だけに色の指定が付く。機器が色を付けた行・ふつうの出力・オフのときは付かない。
    2つに分かれて届いたプロンプトは行の頭から書き直す。描いた文字の数・端末へ送る口・貼り付けの口には、色の指定が入らない。"""
    assert run_scenario("prompt_color") == {"offPlain": True}


def test_req82_the_serial_port_choice_the_port_change_dialog_and_the_retry_band():
    """REQ-82 件31：USB シリアルが既定で選ばれる・［ポートを変えて再接続…］（直接つないだシリアル／機器一覧の「この接続だけ」「登録も変える」）・開けなかったときの帯のボタン。"""
    assert run_scenario("serial_port_change") == {"ok": True}


def test_the_harness_notices_when_the_screen_code_breaks(tmp_path):
    """見張りの確かめ：画面の1行を壊した terminal.js では、シナリオの確かめで落ちる（道具が何も見ていない、ではない）。"""
    # 接続の欄の送信：使っているタブでは新しいタブでつなぐ（今のタブに戻すと、新しいタブが開かず落ちる。REQ-82 件28）
    assert_scenario_check_fails("connect_form", tmp_path, "connectTab(tabForNewConnection(), formRequest(), null, true);",
                                "connectTab(current, formRequest(), null, true);")
    # 端末に書く直前で、プロンプトに色を付けている1行（REQ-82 件33）
    assert_scenario_check_fails("prompt_color", tmp_path, "tab.terminal.write(promptColorize(tab, event.text), () =>",
                                "tab.terminal.write(event.text, () =>")
    # シリアルのポートの既定を、シリアルではない口でない最初のポートにしている1行（REQ-82 件31）
    assert_scenario_check_fails("serial_port_change", tmp_path, "const fallback = firstSerial ? valueOf(firstSerial) : '';",
                                "const fallback = options[0][0];")
    # 「機器一覧の登録も変える」を、保存してからつなぐ形にしている1行
    assert_scenario_check_fails("serial_port_change", tmp_path, "await afterEdit(saved, '保存しました');", "return;")
    # 自分の下へフォルダを落とせないようにしている1行
    assert_scenario_check_fails("drag_drop", tmp_path, "!target.startsWith(`${dragItem.path}/`)", "true")
    # 保存していない変更があるとき、閉じる前に知らせている1行（REQ-81）
    assert_scenario_check_fails("settings_tabs", tmp_path, "if (tabs.length === 0) {", "if (true) {")
    # 設定を読めなかった理由を、タブの外の行に出している1行
    assert_scenario_check_fails("settings_tabs", tmp_path, "showSettingsProblem(result.message);", "")


# ---- REQ-31：端末の使い勝手 ----


def test_tabs_can_be_dragged_into_a_new_order_without_touching_their_connections():
    result = run_scenario("tab_reorder")
    assert result["titles"] == ["T1", "T2", "T3"]  # 並べ替え・打った文字の届き先・切断が起きないことは、シナリオの確かめが見る


def test_the_band_close_button_hides_plain_bands_and_acts_as_cancel_on_the_bands_that_ask_for_an_answer():
    result = run_scenario("band_close")
    assert result["loweredHasNoClose"] is True  # 下げた安全の設定の表示には×が無い


def test_the_paste_confirmation_text_can_be_edited_and_the_edited_text_is_what_is_answered():
    result = run_scenario("paste_edit")
    assert "2 行" in result["lastSummary"]


def test_the_log_state_mark_menu_paused_frame_and_switch_window_follow_the_state_python_reports():
    result = run_scenario("log_state")
    assert result["final"] is True  # 切断すると印が消える


def test_the_tab_closes_only_when_python_marks_it_and_a_paste_window_of_that_tab_closes_with_it():
    result = run_scenario("close_tab")
    assert result["titles"] == ["新しいタブ"]  # 最後の1つが閉じたら、新しい空のタブ


def test_a_right_click_paste_asks_python_to_read_the_clipboard_and_never_reads_it_in_the_screen():
    result = run_scenario("right_click_paste")
    assert result["reads"] == 0  # 画面の側では、右クリックでも Ctrl+V でも読まない（REQ-70。Windows の WebView2 の許可の窓を出さない）


def test_the_settings_window_and_the_device_window_have_the_new_fields_and_send_them():
    assert run_scenario("settings_req31") == {"ok": True}


def test_req60_the_safety_tab_button_the_device_window_origins_and_the_resize_notice_order():
    """REQ-60：安全タブのボタンで、いちばん上のフォルダの窓が開く（フォルダが無ければ理由が出て開かない）・機器の窓の各行に引き継ぎの元・
    機器の窓のボタンでその機器のフォルダの窓が開き、閉じたら安全の表示だけ読み直す・新しい機器ではボタンが隠れる・窓の大きさの並びと保存される値。"""
    assert run_scenario("settings_req60") == {"ok": True}


def test_req60_scenario_notices_the_wrong_top_folder_a_missing_origin_and_a_button_that_stays_for_a_new_device(tmp_path: Path):
    assert_scenario_check_fails("settings_req60", tmp_path, "openFolderSettings(result.folders[0].path, { say: settingsFolderSay })",
                                "openFolderSettings(result.folders[result.folders.length - 1].path, { say: settingsFolderSay })")
    assert_scenario_check_fails("settings_req60", tmp_path, "const from = label => `（継承元：${label}）`;", "const from = label => '';")
    assert_scenario_check_fails("settings_req60", tmp_path, "$('dev-open-folder-settings').hidden = safety === null;", "")


def test_the_storage_tab_exports_and_imports_through_the_confirm_window_and_empties_the_passphrase_fields():
    """REQ-32：メニューから「保存」のタブが開く・書き出しの欄の動き・合言葉は送ったらすぐ空になる・取り込みは確認の窓を通した2回目だけが書く。"""
    assert run_scenario("storage_tab") == {"ok": True}


def test_the_storage_scenario_notices_a_passphrase_that_stays_and_an_import_that_skips_the_confirm_window(tmp_path: Path):
    assert_scenario_check_fails("storage_tab", tmp_path, "passphrase: encrypt ? takeSecret('storage-passphrase') : ''",
                                "passphrase: encrypt ? $('storage-passphrase').value : ''")
    assert_scenario_check_fails("storage_tab", tmp_path, "api().config_import(token, false)", "api().config_import(token, true)")


def test_the_storage_mode_screen_start_window_banner_switch_window_restore_confirm_and_closing_notice():
    """REQ-33：②の起動の窓（選ぶまで閉じられない・合言葉は送ったら空）・帯・「保存」のタブの覚え方の欄と切り替えの窓・②③から①へ戻す確認の窓・②を閉じるときの知らせ。"""
    assert run_scenario("storage_mode") == {"ok": True}


def test_the_storage_mode_scenario_notices_a_start_window_that_can_be_closed_a_passphrase_that_stays_and_a_removal_that_is_not_sent(tmp_path: Path):
    assert_scenario_check_fails("storage_mode", tmp_path, "startDialog.addEventListener('cancel', event => event.preventDefault());",
                                "startDialog.addEventListener('cancel', () => {});")
    assert_scenario_check_fails("storage_mode", tmp_path, "passphrase: encrypt ? takeSecret('switch-passphrase') : ''",
                                "passphrase: encrypt ? $('switch-passphrase').value : ''")
    assert_scenario_check_fails("storage_mode", tmp_path, "request.remove_local = $('storage-switch-delete').checked;",
                                "request.remove_local = false;")
    assert_scenario_check_fails("storage_mode", tmp_path, "confirmedToken => api().storage_mode_apply({ restore_token: confirmedToken, confirmed: true })",
                                "confirmedToken => api().storage_mode_apply({ restore_token: confirmedToken, confirmed: false })")


def test_windows_of_a_closed_tab_do_not_stay_and_each_tab_shows_its_own_log_state_and_reconnect_and_x_ignore_the_close_mark():
    result = run_scenario("tab_windows")
    assert len(result["titles"]) == 1


def test_the_harness_notices_when_the_req31_screen_code_breaks(tmp_path):
    """見張りの確かめ：REQ-31 の主な1行を壊した terminal.js では、シナリオの確かめで落ちる。"""
    # タブの並べ替えは、配列の中だけを動かす
    assert_scenario_check_fails("tab_reorder", tmp_path, "tabs.splice(to, 0, source);", "tabs.splice(tabs.length, 0, source);")
    # 帯の×：知らない鍵の確認は「やめる」と同じ取り消し
    assert_scenario_check_fails("band_close", tmp_path, "      cancelKeyConfirm(tab);\n      return;", "      hideBand(tab);\n      return;")
    # 帯の×：登録コマンドを送っている間は「次を送らない」（Ctrl+C は送らない）
    assert_scenario_check_fails("band_close", tmp_path, "if (tab.sending && tab.band.code === 'registered') {\n      stopCommand(false);", "if (tab.sending && tab.band.code === 'registered') {\n      stopCommand(true);")
    # 貼り付けの確認：直した中身を答えの口へ渡す
    assert_scenario_check_fails("paste_edit", tmp_path, "api().paste_answer(ask.gen, ask.token, true, edited)", "api().paste_answer(ask.gen, ask.token, true)")
    # 貼り付けの確認：空にしたら送れない
    assert_scenario_check_fails("paste_edit", tmp_path, "$('paste-send').disabled = text === '';", "$('paste-send').disabled = false;")
    # 記録中は切り替えを出さない
    assert_scenario_check_fails("log_state", tmp_path, "$('log-menu-switch').hidden = !paused;", "$('log-menu-switch').hidden = false;")
    # 一時停止中は枠に「ログ停止中」
    assert_scenario_check_fails("log_state", tmp_path, "logBadge.hidden = badge === undefined;", "logBadge.hidden = true;")
    # 機器の側の切断：Python の印があるときだけ閉じる
    assert_scenario_check_fails("close_tab", tmp_path, "if (event.close_tab === true && !working) {", "if (event.close_tab !== true && !working) {")
    # 帯の×：登録コマンドの帯のときだけ「次を送らない」（ほかの知らせの帯の×では止めない）
    assert_scenario_check_fails("band_close", tmp_path, "if (tab.sending && tab.band.code === 'registered') {", "if (tab.sending) {")
    # タブが閉じたら、そのタブのログの切り替えの窓も閉じる
    assert_scenario_check_fails("tab_windows", tmp_path, "if (logSwitchTab === tab) closeLogSwitch();", "")
    # 登録コマンドの確認の窓も閉じる
    assert_scenario_check_fails("tab_windows", tmp_path, "if (cmdAsk !== null && cmdAsk.tab === tab) {", "if (false) {")
    # 閉じたタブの上に貼り付けの確認の窓を開かない
    assert_scenario_check_fails("tab_windows", tmp_path, "if (tab.closed || !tab.connected || tab.gen !== gen) return false;", "")
    # メニューの最初の入力の位置は、隠れた項目に入らない
    assert_scenario_check_fails("tab_windows", tmp_path, "find(item => !item.disabled && !item.hidden)", "find(item => !item.disabled)")
    # 右クリックは Python の側のクリップボードの口を使う
    assert_scenario_check_fails("right_click_paste", tmp_path, "const result = await api().paste_clipboard(tab.gen);",
                                "const result = await api().paste(tab.gen, await navigator.clipboard.readText());")


def test_every_id_the_javascript_asks_for_is_in_the_html():
    """``$('...')`` で名前を直に書いた id は、すべて HTML にある（つづりの間違いを、窓を開かずに見つける）。"""
    import re

    html = (STATIC / "index.html").read_text("utf-8")
    ids = set(re.findall(r'\sid="([^"]+)"', re.sub(r"<!--.*?-->", "", html, flags=re.DOTALL)))
    source = (STATIC / "terminal.js").read_text("utf-8")
    asked = set(re.findall(r"\$\('([\w-]+)'\)", source))
    assert asked - ids == set(), asked - ids
    assert len(re.findall(r'\sid="([^"]+)"', html)) == len(ids)  # id が重なっていない


# ---- REQ-45：AI に頼む欄 ----


def test_the_ai_pane_is_closed_at_first_opens_when_a_request_starts_at_360px_and_follows_the_tab():
    """最初は畳んでいて、始めると開く・幅は 360px・タブを切り替えると欄が変わる・畳んでいると印が出る・切断したタブとその場で打った接続では依頼を使えない。"""
    result = run_scenario("ai_pane")
    assert result["initial"] == {"hidden": True, "edge": True}
    assert result["opened"] == {"hidden": False, "width": "360px"}
    assert result["tabsSwitched"] is True


def test_the_approval_buttons_have_no_focus_and_enter_space_and_made_up_clicks_never_answer():
    """承認のボタンにフォーカスが無い。Enter・Space の打鍵と、人が押していない（作られた）クリックでは ai_answer が呼ばれない。断られたら出し直す。"""
    result = run_scenario("ai_pane")
    assert result["noKeyApproval"] is True and result["reasked"] is True


def test_the_approval_window_cannot_be_pressed_for_one_second_after_it_is_shown_and_the_count_restarts_when_it_is_seen_again():
    """窓が見えてから 1 秒は、ボタンが押せない形で残りが出て、押しても答えにならない。答えた直後の次の窓・畳んで開き直した窓も同じ。too_soon では問いが残る（偽の時計で確かめる）。"""
    assert run_scenario("ai_pane")["delay"] is True


def test_the_pane_width_changes_with_the_arrow_keys_and_the_recovery_records_can_be_closed_or_start_a_new_request():
    result = run_scenario("ai_pane")
    assert result["width"] == "344px" and result["recovery"] is True


def test_the_harness_notices_when_the_ai_pane_screen_code_breaks(tmp_path):
    """見張りの確かめ：AI の欄の主な1行を壊した terminal.js では、シナリオの確かめで落ちる（道具が何も見ていない、ではない）。"""
    # 人が押したときだけ承認を送る
    assert_scenario_check_fails("ai_pane", tmp_path, "if (event.isTrusted !== true) return;", "")
    # 断られた（中身が変わった）承認の画面は使えなくする
    assert_scenario_check_fails("ai_pane", tmp_path, "button.disabled = a.stale === true || a.sending === true;", "button.disabled = false;")
    # 依頼を始めると欄が開く
    assert_scenario_check_fails("ai_pane", tmp_path, "setAiOpen(true);   // 依頼を始めると欄が開く", "")
    # AI の操作権がある間だけ、端末の枠に「AI がコマンドを実行中」
    assert_scenario_check_fails("ai_pane", tmp_path, "typingBadge.hidden = tab.aiTurn !== true;", "typingBadge.hidden = true;")
    # 畳んでいる間・別のタブにいる間の印
    assert_scenario_check_fails("ai_pane", tmp_path, "const mark = tabs.some(tab => aiAttention(tab) !== '' && (!aiOpen || tab !== current));", "const mark = false;")
    # 接続前のタブでも、依頼の欄を使える（REQ-96。ADR-0029 決定1 を直した）
    assert_scenario_check_fails("ai_pane", tmp_path, "if (!tab.connected) return '';", "if (!tab.connected) return '機器に接続すると AI を使えます';")  # REQ-96：接続前のタブも使える（使えなくする向きに壊すと落ちる）
    # 承認のボタンの答えには、問いの ID と照合値を付ける
    assert_scenario_check_fails("ai_pane", tmp_path, "ask.id, value, aiAnswerBinding(ask, value)", "ask.id, value, null")   # REQ-97：照合値は aiAnswerBinding が付ける（承認は binding_hash）
    assert_scenario_check_fails("ai_pane", tmp_path, "if (ask.kind === 'approval') return ask.binding_hash;", "")
    # 窓が出てから 1 秒は押せない形・押しても答えにならない・見えなかった間は数え直す（REQ-46）
    assert_scenario_check_fails("ai_pane", tmp_path, "if (left > 0) button.disabled = true;", "")
    assert_scenario_check_fails("ai_pane", tmp_path, "if (aiDelayLeft(ask) > 0) return;", "")
    assert_scenario_check_fails("ai_pane", tmp_path, "other.ai.ask.shownAt = null;", "other.ai.ask.shownAt = other.ai.ask.shownAt;")
    # 送れたか不明は強い色で目立たせる
    assert_scenario_check_fails("ai_pane", tmp_path, "root = aiEl('div', `cp-ai-recovery-item${item.has_unknown ? ' cp-ai-recovery-item--unknown' : ''}`);",
                                "root = aiEl('div', 'cp-ai-recovery-item');")
    # 記録を閉じるときの、書けなかった理由の表示
    assert_scenario_check_fails("ai_pane", tmp_path, "$('ai-recovery-message').textContent = result.message;", "")


# ---- REQ-57：設定の窓の「AI」タブ（LLM のプロファイルの登録・役割ごとのプロファイル）----


def test_the_ai_tab_shows_the_list_and_the_editor_and_the_fields_follow_the_format():
    """左に一覧・右に選んだプロファイル。形式を変えると欄が変わる（CLI は接続先・送り方・キーの枠を隠して CLI の場所などを出す）。http:// の警告。"""
    result = run_scenario("ai_profiles")
    assert result["opened"] == {"rows": 2, "name": "既定"} and result["formats"] == {"cliKeyBoxHidden": True} and result["http"] is True


def test_the_ai_tab_confirm_window_returns_the_pressed_answer_and_the_key_field_is_emptied_after_save_delete_and_decline():
    """確かめの窓（はい／いいえ・3択・送る／送らない）は、押した答えと札を Python へ返す。キーの入力欄は、保存・削除・断ったあとに空になる。接続テストの結果の行。"""
    result = run_scenario("ai_profiles")
    assert result["keyCleared"] is True and result["check"] is True


def test_the_save_button_of_the_roles_is_shown_only_on_the_ai_tab_and_the_role_rows_are_sent_as_chosen():
    done = run_node("ai_profiles")
    assert done.returncode == 0, done.stderr  # 「役割の設定を保存」が AI タブだけで見えること・役割ごと／部品ごとの欄は、シナリオの確かめが見る


def test_the_harness_notices_when_the_ai_tab_screen_code_breaks(tmp_path):
    """見張りの確かめ：「AI」タブの主な1行を壊した terminal.js では、シナリオの確かめで落ちる（道具が何も見ていない、ではない）。"""
    # 形式ごとの表のとおりに欄を出し入れしている1行
    assert_scenario_check_fails("ai_profiles", tmp_path, "el.hidden = !fields.includes(el.dataset.llmField);", "el.hidden = false;")
    # キーは、保存・削除・断ったあとに入力欄を空にする
    assert_scenario_check_fails("ai_profiles", tmp_path, "if (result.clear_key === true) $('llm-key-input').value = '';", "")
    # キーの置き換えの「はい」は、札つきでもう一度送る
    assert_scenario_check_fails("ai_profiles", tmp_path, "$('llm-key-input').value, confirm.token", "$('llm-key-input').value, ''")
    # 確かめの窓の最初のフォーカスは、Python が決めた安全なほう
    assert_scenario_check_fails("ai_profiles", tmp_path, "if (first !== undefined) first.focus();", "")
    # 保存のボタンは、役割の設定だけ AI タブのときに見える（data-settings-save の組）
    assert_scenario_check_fails("ai_profiles", tmp_path, "if (settingsTabHooks[name] !== undefined) settingsTabHooks[name]();", "")
    # 縛り方を替えたら、月の上限の欄をその縛り方の値に入れ替える（前の縛り方の数を持ち越して保存しない。REQ-62）
    assert_scenario_check_fails("ai_profiles", tmp_path, "$('llm-limits-value').value = item.kind === '' || item.kind === 'none' ? '' : llmNumberText(p.written[item.kind]);", "")
    # 接続テストは確かめの答えのあとにだけ送る（答えは札と一緒に Python へ）
    assert_scenario_check_fails("ai_profiles", tmp_path, "api().llm_profile_answer(confirm.token, choice, llmTyped())", "api().llm_profile_answer(confirm.token, 'send', llmTyped())")


# ---- REQ-58：置き場所の欄 ----


def test_the_places_box_shows_the_paths_opens_by_kind_only_and_copies_only_the_path():
    """設定の覚え方のタブの置き場所：パスが出る・開くは場所の種類だけを渡す・コピーはパスだけ・②③の1行が出て①で隠れる。"""
    assert run_scenario("places") is None


def test_the_places_scenario_notices_an_open_that_sends_a_path_and_a_copy_that_adds_text(tmp_path: Path):
    assert_scenario_check_fails("places", tmp_path, "api().locations_open(button.dataset.placeOpen)",
                                "api().locations_open(placePaths[button.dataset.placeOpen])")
    assert_scenario_check_fails("places", tmp_path, "done = navigator.clipboard.writeText(text);\n      } catch (error) {\n        done = Promise.reject(error);\n      }\n      done.then(() => placesSay",
                                "done = navigator.clipboard.writeText('パス：' + text);\n      } catch (error) {\n        done = Promise.reject(error);\n      }\n      done.then(() => placesSay")
    assert_scenario_check_fails("places", tmp_path, "$('places-mode-line').hidden = !view.mode_line;", "$('places-mode-line').hidden = false;")


# ---- REQ-59：AI の欄の音声入力 ----


def test_the_voice_button_is_shown_only_when_available_and_pressable_only_after_ready():
    result = run_scenario("voice")
    assert result["unavailable"] == {"hidden": True}  # 使えない環境では、ボタンも出さない
    assert result["starting"] == {"hidden": False, "disabled": True, "text": "音声入力を準備中です"}  # ready の前は押せない
    assert result["idle"] == {"disabled": False}


def test_the_voice_text_is_added_at_the_cursor_and_nothing_is_sent():
    result = run_scenario("voice")
    assert result["inserted"] == "abcXYZdef"  # 録音を始めたときのカーソルの位置に足す。ai_start・send_input は呼ばれない（シナリオが確かめる）
    assert result["recording"] == {"text": "録音中", "seconds": "3 秒", "bar": "60%"}  # 録音中の音量の表示と経過の秒


def test_the_corrected_text_replaces_the_input_only_when_it_was_not_edited_and_can_be_undone():
    result = run_scenario("voice")
    assert result["corrected"] == {"value": "頭 show int", "undo": True}
    assert result["undone"] == "頭 ショイント"  # 補正前に戻す
    assert result["edited"]["value"] == "ショイント と書き足した" and "入力欄が編集されたため" in result["edited"]["text"]


def test_esc_and_the_shortcut_work_outside_the_terminal_only_and_the_hold_form_works():
    result = run_scenario("voice")
    assert result["cancel"] == {"calls": 1}  # 端末の中の Esc は数えない
    assert result["shortcut"] == {"starts": 1}
    assert result["limit"] == {"dot": True, "seconds": ""}  # 60 秒の上限で自動で止まったら、赤い印と秒が消えて待ちへ戻る
    assert result["hold"] == {"mode": "hold"} and result["aiRunning"] == {"blocked": True} and result["crashed"] == {"disabled": True}


def test_the_voice_settings_box_shows_the_found_place_and_the_versions_and_saves_the_four_items():
    result = run_scenario("voice")
    assert result["settings"]["saved"] == {"voice_enabled": False, "voice_llm_correct": False, "voice_button_mode": "toggle", "voice_partspilot_cli": ""}
    assert "設定の場所" in result["settings"]["line"] and "0.1.0" in result["settings"]["line"]


def test_the_harness_notices_when_the_voice_screen_code_breaks(tmp_path):
    """見張りの確かめ：音声入力の主な1行を壊した terminal.js では、シナリオの確かめで落ちる。"""
    # 端末の中のキーでは、近道も Esc も効かせない
    assert_scenario_check_fails("voice", tmp_path, "if (tab === null || fromTerminal(event)) return;", "if (tab === null) return;")
    # 文字は、録音を始めたときのカーソルの位置に足す
    assert_scenario_check_fails("voice", tmp_path, "const at = Math.max(0, Math.min(voice.insertAt, value.length));", "const at = value.length;")
    # 書き換えていたら、直した文字で置き換えない
    assert_scenario_check_fails("voice", tmp_path, "if (ai.draft !== pending.value) {", "if (false) {")
    # ready まで（待ちになるまで）押せない
    assert_scenario_check_fails("voice", tmp_path, "voiceButton.disabled = !(canStart || recording);", "voiceButton.disabled = false;")
    # AI の作業が動いている間は押せない
    assert_scenario_check_fails("voice", tmp_path, "const canStart = voice.state === 'idle' && !ai.running && !ai.busy && problem === '';", "const canStart = voice.state === 'idle' && problem === '';")
    # 使えない環境ではボタンを出さない
    assert_scenario_check_fails("voice", tmp_path, "voiceButton.hidden = !voice.available;", "voiceButton.hidden = false;")
    # 古い知らせは捨てる
    assert_scenario_check_fails("voice", tmp_path, "if (view.seq < voice.seq) return;", "")
    # 押している間だけの形では、クリックでは動かさない
    assert_scenario_check_fails("voice", tmp_path, "if (current !== null && voice.mode !== 'hold') voiceToggle(current);", "if (current !== null) voiceToggle(current);")


def test_an_ai_opened_tab_is_made_behind_and_shows_the_title_the_borrowed_band_and_the_cancel_and_close_paths():
    """REQ-67：後ろでタブを作る（元のタブの表示を奪わない）・頼みの番号つきの接続・題の印・使用中の帯・届かなければ空のタブを閉じる・取り消し。"""
    result = run_scenario("ai_open_tab")
    assert result["opened"]["selected"] == ["true", "false"]
    assert result["opened"]["titles"][1] == "core2 - SSH [AI が開いた]"
    assert result["hostkey"]["cancelled"] == "r3"
    assert result["closed"]["count"] == 2


def test_the_harness_notices_when_the_ai_open_tab_screen_code_breaks(tmp_path):
    """見張りの確かめ：AI が開くタブの主な行を壊した terminal.js では、シナリオの確かめで落ちる。"""
    assert_scenario_check_fails("ai_open_tab", tmp_path, "if (tab.aiRequest !== null) params.ai_request = tab.aiRequest;", "")
    assert_scenario_check_fails("ai_open_tab", tmp_path, "if (!result.ok && result.ai_close === true) {", "if (false) {")
    assert_scenario_check_fails("ai_open_tab", tmp_path, "borrowedBand.hidden = !tab.borrowed;", "borrowedBand.hidden = false;")


# ---- REQ-70：画面の直し ----


def test_req70_ctrl_v_reads_the_clipboard_only_in_python_and_accepts_one_paste_at_a_time():
    """Ctrl+V は画面の側でクリップボードを読まない（Python の側の口だけ）・貼り付けは1回に1つ（重ねて押した分は捨てる）・確認の窓が開いている間も増えない・
    答え（送る・やめる・Esc）のあとはまた貼り付けられる・「Ctrl+V を機器へ送信する」の設定のときは捨てない。"""
    assert run_scenario("ctrl_v_once") == {"calls": 8}


def test_req70_ctrl_v_scenario_notices_the_screen_read_a_missing_guard_and_a_stuck_flag(tmp_path: Path):
    # 画面の側の読み取りを戻す
    assert_scenario_check_fails("ctrl_v_once", tmp_path, "const result = await api().paste_clipboard(tab.gen);",
                                "const result = await api().paste(tab.gen, await navigator.clipboard.readText());")
    # 入口の見張り（続けて押した分は、Python の口へ回さない）
    assert_scenario_check_fails("ctrl_v_once", tmp_path, "if (!tab.connected || tab.pasting) return;", "if (!tab.connected) return;")
    # 押した時点で重ねて押したと覚える
    assert_scenario_check_fails("ctrl_v_once", tmp_path, "const pressedWhilePasting = tab.pasting;", "const pressedWhilePasting = false;")
    # 確認の窓の答えのあとに、印を下ろす
    assert_scenario_check_fails("ctrl_v_once", tmp_path, "        ask.tab.pasting = false;   // 答え", "        // 答え")
    # 答えが返ったあとに、印を下ろす
    assert_scenario_check_fails("ctrl_v_once", tmp_path, "if (!waitingAnswer) tab.pasting = false;", "")
    # 送信の設定のときの Ctrl+V を捨てない：Python の口へ聞く前に捨てると、押した分が機器へ届かない
    assert_scenario_check_fails("ctrl_v_once", tmp_path, "    enqueue(tab, async () => {\n      doKeyAction(tab, await askKey(tab, key, selected), text, false, pressedWhilePasting);",
                                "    if (pressedWhilePasting) return;\n    enqueue(tab, async () => {\n      doKeyAction(tab, await askKey(tab, key, selected), text, false, pressedWhilePasting);")


def test_req70_a_replaced_paste_confirmation_releases_the_paste_flag_of_the_other_tab(tmp_path: Path):
    """タブAの確認の窓が、タブBの確認に置き換わっても、Aの「貼り付け中」の印が下りる（残ると、Aの貼り付けが切断まで捨てられる）。"""
    assert run_scenario("ctrl_v_two_tabs") == {"a": 2, "b": 2}
    assert_scenario_check_fails("ctrl_v_two_tabs", tmp_path, "if (pasteAsk.tab !== tab) pasteAsk.tab.pasting = false;", "")


def test_req70_the_device_window_makes_the_first_folder_on_the_spot_and_saves_into_it():
    """フォルダが1つも無いとき、選ぶ欄は「新しいフォルダ…」だけ・名前を入れて作る・作ったフォルダが選ばれる・作る前は保存できない・フォルダがあるときも、最後の「新しいフォルダ…」を選べば作れる。"""
    assert run_scenario("device_new_folder") == {"folders": ["機器", "予備"]}


def test_req70_device_new_folder_scenario_notices_the_broken_lines(tmp_path: Path):
    assert_scenario_check_fails("device_new_folder", tmp_path, "$('dev-new-folder').hidden = devEl('folder').value !== NEW_FOLDER_VALUE;", "$('dev-new-folder').hidden = true;")
    assert_scenario_check_fails("device_new_folder", tmp_path, "const result = await callApi(() => api().folder_add('', name));",
                                "const result = await callApi(() => api().folder_add('x', name));")
    assert_scenario_check_fails("device_new_folder", tmp_path, "if (errors.folder && devEl('folder').value === NEW_FOLDER_VALUE) {",
                                "if (false) {")
    assert_scenario_check_fails("device_new_folder", tmp_path, "fillFolders(detail.folders, made);", "fillFolders(detail.folders, '');")
    assert_scenario_check_fails("device_new_folder", tmp_path, "devEl('folder').addEventListener('change', () => {\n    showNewFolder();", "devEl('folder').addEventListener('change', () => {")
    assert_scenario_check_fails("device_new_folder", tmp_path, "    devErrorEl('folder').hidden = true;\n  });", "  });")


def test_req70_the_ai_pane_explains_a_missing_llm_permission_and_opens_the_folder_settings():
    """案内の文にフォルダの名前とメニューの名前が入り、［フォルダの設定を開く…］で、そのフォルダの設定が開く。全体の既定を継承しているときは「安全」タブのボタンも出る。"""
    assert run_scenario("ai_no_permission") == {"ok": True}


def test_req70_ai_no_permission_scenario_notices_the_broken_lines(tmp_path: Path):
    assert_scenario_check_fails("ai_no_permission", tmp_path, "$('ai-nopermission').hidden = ai.noPermission === null;", "$('ai-nopermission').hidden = true;")
    assert_scenario_check_fails("ai_no_permission", tmp_path, "$('ai-open-safety').hidden = ai.noPermission === null || !ai.noPermission.openSafety;",
                                "$('ai-open-safety').hidden = ai.noPermission === null;")
    assert_scenario_check_fails("ai_no_permission", tmp_path, "settingsDialog.addEventListener('close', () => refreshOpenAi());", "")
    assert_scenario_check_fails("ai_no_permission", tmp_path, "folderDialog.addEventListener('close', () => refreshOpenAi());", "")
    assert_scenario_check_fails("ai_no_permission", tmp_path, "openFolderSettings(tab.ai.noPermission.folder, {", "openFolderSettings('大阪', {")
    assert_scenario_check_fails("ai_no_permission", tmp_path, "    ai.noPermission = noPermissionOf(result);\n    aiSay(", "    aiSay(")


def test_req70_the_safety_tab_the_all_choice_the_font_dropdown_and_the_key_names_behave():
    """全体の既定の欄（選択肢・注意の文・保存は保護された設定の道）・フォルダの選択肢「すべて」・フォント名のプルダウン（OS の既定・等幅のフォント・その他・見本）・⌘ と Ctrl。"""
    assert run_scenario("settings_req70") == {"folderButton": True}


def test_req70_settings_scenario_notices_the_broken_lines(tmp_path: Path):
    assert_scenario_check_fails("settings_req70", tmp_path, "$('settings-llm-warning').hidden = mode !== 'all';", "$('settings-llm-warning').hidden = true;")
    assert_scenario_check_fails("settings_req70", tmp_path, "changes.push({ place: 'config.toml', setting: LLM_DEFAULT_SETTING, value: llmValue });", "")
    assert_scenario_check_fails("settings_req70", tmp_path, "$('folder-llm-all-warning').hidden = $('folder-llm-mode').value !== 'all';",
                                "$('folder-llm-all-warning').hidden = true;")
    assert_scenario_check_fails("settings_req70", tmp_path, "      $('display-font-family').value = value;\n      $('display-font-other').hidden = true;",
                                "      $('display-font-other').hidden = true;")
    assert_scenario_check_fails("settings_req70", tmp_path, "$('display-font-sample').style.fontFamily = fontStackOf($('display-font-family').value);", "")
    assert_scenario_check_fails("settings_req70", tmp_path, "element.textContent = mac ? '⌘' : 'Ctrl'", "element.textContent = 'Ctrl'")
    assert_scenario_check_fails("settings_req70", tmp_path, "for (const element of document.querySelectorAll('.cp-mac-only')) element.hidden = !mac;",
                                "for (const element of document.querySelectorAll('.cp-mac-only')) element.hidden = false;")
