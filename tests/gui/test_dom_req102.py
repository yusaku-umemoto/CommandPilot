"""REQ-102 の画面の動きを、窓を開かずに確かめる。本物の terminal.js・index.html を node の簡易の DOM（tests/gui/dom_harness.js）で動かす。偽の api・偽の画面の知らせだけで動かす。

確かめること：送る前の確認の、列のチェック（答えの形・人が動かしたときだけ・出てから 1 秒は動かせない）／出し直されたカードの 1 秒の待ち／全部外したカードは［送る］を押せない／
［送る］のときだけ照合値／画像は data:image/ のときだけ出る／文字を HTML として入れない／画像から読んだ行の確かめの表には、画像と注意が出る。

見張りの確かめ：どれかを壊した terminal.js では、シナリオの確かめで落ちる。
"""

from __future__ import annotations

from pathlib import Path

from tests.gui.test_dom_behavior import STATIC, assert_scenario_check_fails, run_node, run_scenario

NAME = "ai_register_req102"
SOURCE = (STATIC / "terminal.js").read_text("utf-8")


def test_the_column_checks_the_reissued_cards_and_the_image_behave_as_decided():
    result = run_scenario(NAME)
    for key in ("reissued", "noneSelected", "send", "image", "tableImage"):
        assert result[key] is True, key
    assert result["columnAnswer"] == [60, "s1", {"action": "columns", "excluded": [[1, 4]]}, None]  # 外した列の並び。照合値は付けない


# ---- 列のチェックの守り

def test_accepting_the_column_check_from_a_made_event_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || registerLocked(a)) {\n            box.checked = initial;", "if (registerLocked(a)) {\n            box.checked = initial;")


def test_letting_the_column_check_be_moved_within_one_second_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (event.isTrusted !== true || registerLocked(a)) {\n            box.checked = initial;", "if (event.isTrusted !== true) {\n            box.checked = initial;")


def test_sending_the_checked_columns_instead_of_the_excluded_ones_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (!on) excluded.push([key.sheet, key.column]);", "if (on) excluded.push([key.sheet, key.column]);")


def test_forgetting_the_other_excluded_columns_in_the_answer_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "const on = key.sheet === sheet.sheet && key.column === column.column ? box.checked : key.selected;",
                                "const on = key.sheet === sheet.sheet && key.column === column.column ? box.checked : true;")


def test_sending_the_binding_with_the_column_answer_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (ask.kind === 'register_send' && value === ask.send_value && typeof ask.binding === 'string') return ask.binding;",
                                "if (ask.kind === 'register_send' && typeof ask.binding === 'string') return ask.binding;")


def test_letting_the_send_button_be_pressed_with_no_column_or_an_empty_binding_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "a.sendButton.disabled = locked || !registerSendUsable(a);", "a.sendButton.disabled = locked;")


def test_letting_the_send_button_be_pressed_within_one_second_after_a_reissue_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "a.sendButton.disabled = locked || !registerSendUsable(a);", "a.sendButton.disabled = !registerSendUsable(a);")


def test_not_requiring_a_binding_for_the_send_button_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "const registerSendUsable = a => registerText(a.reason) === '' && typeof a.binding === 'string' && a.binding !== '';",
                                "const registerSendUsable = a => true;")


# ---- 画像

def test_showing_an_image_whose_url_is_not_a_data_image_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (url.startsWith(REGISTER_IMAGE_PREFIX)) {", "if (url !== '') {")


def test_not_showing_the_image_warning_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (registerText(image.warning) !== '') box.append(", "if (false) box.append(")


def test_not_showing_the_image_beside_the_table_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "const imageNode = registerImageNode(a.image === undefined ? null : a.image, a.image_note);",
                                "const imageNode = null;")


def test_not_showing_the_note_of_the_rows_read_from_an_image_is_noticed(tmp_path: Path):
    assert_scenario_check_fails(NAME, tmp_path, "if (registerText(note) !== '') box.append(", "if (false) box.append(")


# ---- HTML にしない

def test_putting_the_column_text_in_as_html_is_noticed(tmp_path: Path):
    old = "for (const text of [column.column, column.header, column.example, column.warning]) line.append(aiEl('td', '', registerText(text)));"
    assert old in SOURCE
    broken = tmp_path / "terminal-broken-html-columns.js"
    broken.write_text(SOURCE.replace(old, "for (const text of [column.column, column.header, column.example, column.warning]) { const cell = aiEl('td', ''); cell.innerHTML = registerText(text); line.append(cell); }"),
                      encoding="utf-8")
    done = run_node(NAME, broken)
    assert done.returncode != 0 and "innerHTML は使わない" in done.stderr


def test_putting_the_image_text_in_as_html_is_noticed(tmp_path: Path):
    old = "box.append(aiEl('p', 'cp-ai-register-fact', `${registerText(image.name)}・幅"
    assert old in SOURCE
    broken = tmp_path / "terminal-broken-html-image.js"
    broken.write_text(SOURCE.replace(old, "{ const note = aiEl('p', 'cp-ai-register-fact'); note.innerHTML = `${registerText(image.name)}`; box.append(note); }\n    box.append(aiEl('p', 'cp-ai-register-fact', `${registerText(image.name)}・幅"),
                      encoding="utf-8")
    done = run_node(NAME, broken)
    assert done.returncode != 0 and "innerHTML は使わない" in done.stderr


# ---- 静的な確かめ

def test_the_new_screen_code_never_uses_innerhtml_eval_or_focus_and_only_a_data_image_url_becomes_an_image():
    start = SOURCE.index("const REGISTER_IMAGE_PREFIX = 'data:image/';")
    block = SOURCE[start : SOURCE.index("const registerUndoRefresh = a =>", start)]
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "new Function", ".focus(", "autofocus"):
        assert forbidden not in block, forbidden
    assert block.count("picture.src = url;") == 1 and "url.startsWith(REGISTER_IMAGE_PREFIX)" in block  # 画像の src に入れるのは、data:image/ で始まる URL だけ
    assert SOURCE.count("api().ai_answer(") == 1  # 答えを送る口は1か所だけ（列の選び直しも answerAi を通る）
