"""REQ-99：AI の欄から頼める、登録コマンド・表示・接続とログの既定値（区分 C）・画面を開く（区分 D）・使い方の質問（区分 A）の操作の型（``parts/app_ops.py``）。
要る欄・要らない欄・値の一覧・変える値が1つ以上・中身の制御文字・フォルダの欄。画面の一覧の「押す場所」の［…］が index.html の実際の文字と同じこと。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from commandpilot.parts import app_ops
from commandpilot.parts.app_ops import SCREENS, AppAction
from commandpilot.settings.config import CONNECT_BACKSPACES, CONNECT_ENCODINGS, CONNECT_ENTERS
from commandpilot.settings.registered import model as registered

STATIC = Path(__file__).resolve().parents[1] / "src" / "commandpilot" / "gui" / "static"
SETTINGS_OPS = (app_ops.ADD_COMMAND, app_ops.EDIT_COMMAND, app_ops.SET_DISPLAY, app_ops.SET_CONNECT_DEFAULTS, app_ops.SET_LOG_DEFAULTS)


def good(op: str, **values):
    return AppAction(op=op, **values)


def bad(op: str, **values) -> str:
    with pytest.raises(ValidationError) as caught:
        AppAction(op=op, **values)
    return str(caught.value)


def test_the_seven_operations_have_their_categories_and_the_settings_ones_are_not_list_changes():
    for op in SETTINGS_OPS:
        assert app_ops.category_of(op) == app_ops.CATEGORY_C
        assert op in app_ops.SETTINGS_OPS
        assert op not in app_ops.LIST_CHANGE_OPS  # 機器一覧の変更は1つまで。設定は別の設定どうしなら順に表を出せる
    assert app_ops.category_of(app_ops.OPEN_SCREEN) == app_ops.CATEGORY_D
    assert app_ops.category_of(app_ops.USAGE_QUESTION) == app_ops.CATEGORY_A
    assert app_ops.SETTINGS_OPS == frozenset(SETTINGS_OPS)


def test_the_value_lists_are_the_same_as_the_settings_screens():
    assert app_ops.ENCODING_VALUES == CONNECT_ENCODINGS and app_ops.ENTER_VALUES == CONNECT_ENTERS and app_ops.BACKSPACE_VALUES == CONNECT_BACKSPACES
    assert app_ops.MODE_VALUES == registered.MODES
    assert (app_ops.MAX_COMMAND_NAME_CHARS, app_ops.MAX_COMMAND_DESCRIPTION_CHARS) == (registered.MAX_NAME_CHARS, registered.MAX_DESCRIPTION_CHARS)
    assert (app_ops.MAX_COMMAND_BODY_LINES, app_ops.MAX_COMMAND_BODY_CHARS) == (registered.MAX_BODY_LINES, registered.MAX_BODY_CHARS)


def test_there_is_no_field_for_the_legacy_ssh_default_or_for_ports_and_users_defaults_or_command_deletion():
    fields = {field for op in SETTINGS_OPS for field in app_ops.OPS[op].fields}
    assert not {"legacy_ssh", "default_legacy_ssh", "default_port", "default_kind", "default_username", "remove", "delete"} & fields
    for extra in ("default_legacy_ssh", "legacy_ssh", "default_port"):
        with pytest.raises(ValidationError):
            AppAction.model_validate({"op": app_ops.SET_CONNECT_DEFAULTS, "enter": "CR", extra: True})
    assert not any(name.startswith(("delete_command", "remove_command")) for name in app_ops.OPS)  # 登録コマンドの削除は頼めない


# ---------------------------------------------------------------- 登録コマンド


def test_add_command_needs_a_name_and_a_body_and_takes_the_optional_values():
    action = good(app_ops.ADD_COMMAND, new_name="状態確認", body="show run", description="設定を見る", mode="wait", wait_seconds=5, folder=2)
    assert action.body == "show run" and action.mode == "wait" and action.wait_seconds == 5 and action.folder == 2
    assert app_ops.MSG_MISSING_FIELD in bad(app_ops.ADD_COMMAND, body="show run")
    assert app_ops.MSG_MISSING_FIELD in bad(app_ops.ADD_COMMAND, new_name="x")
    assert app_ops.MSG_UNKNOWN_FIELD in bad(app_ops.ADD_COMMAND, new_name="x", body="y", font_size=12)
    assert app_ops.MSG_FOLDER_CHOICE in bad(app_ops.ADD_COMMAND, new_name="x", body="y", folder=1, folder_name="東京")


def test_a_command_body_may_have_new_lines_and_tabs_but_no_other_control_characters():
    assert good(app_ops.ADD_COMMAND, new_name="x", body="configure terminal\nwrite memory\r\nend\n").body.startswith("configure")
    assert good(app_ops.ADD_COMMAND, new_name="x", body="a\tb").body == "a\tb"
    for body in ("a\x07b", "a\x1b[31mb", "a​b", "a b", "a\x00b", "   ", ""):
        assert app_ops.MSG_BAD_BODY in bad(app_ops.ADD_COMMAND, new_name="x", body=body), repr(body)


def test_the_body_length_limits_are_the_same_as_the_command_screen():
    assert good(app_ops.ADD_COMMAND, new_name="x", body="\n".join(["show"] * registered.MAX_BODY_LINES)).body
    assert app_ops.MSG_BAD_BODY in bad(app_ops.ADD_COMMAND, new_name="x", body="\n".join(["show"] * (registered.MAX_BODY_LINES + 1)))
    assert app_ops.MSG_BAD_BODY in bad(app_ops.ADD_COMMAND, new_name="x", body="a" * (registered.MAX_BODY_CHARS + 1))


def test_the_name_and_the_description_are_short_single_lines():
    assert app_ops.MSG_BAD_TEXT in bad(app_ops.ADD_COMMAND, new_name="n" * (registered.MAX_NAME_CHARS + 1), body="x")
    assert app_ops.MSG_BAD_TEXT in bad(app_ops.ADD_COMMAND, new_name="a\nb", body="x")
    assert app_ops.MSG_BAD_TEXT in bad(app_ops.ADD_COMMAND, new_name="x", body="y", description="a\nb")
    assert app_ops.MSG_BAD_TEXT in bad(app_ops.ADD_COMMAND, new_name="x", body="y", description="d" * (registered.MAX_DESCRIPTION_CHARS + 1))


def test_the_mode_is_one_of_the_three_and_the_wait_seconds_is_a_positive_number():
    for mode in registered.MODES:
        assert good(app_ops.ADD_COMMAND, new_name="x", body="y", mode=mode).mode == mode
    with pytest.raises(ValidationError):
        good(app_ops.ADD_COMMAND, new_name="x", body="y", mode="fast")
    assert good(app_ops.ADD_COMMAND, new_name="x", body="y", mode="wait", wait_seconds=2.5).wait_seconds == 2.5
    for wait in (0, -1, 0.0):
        assert app_ops.MSG_BAD_WAIT in bad(app_ops.ADD_COMMAND, new_name="x", body="y", wait_seconds=wait)
    with pytest.raises(ValidationError):
        good(app_ops.ADD_COMMAND, new_name="x", body="y", wait_seconds=True)
    with pytest.raises(ValidationError):
        good(app_ops.ADD_COMMAND, new_name="x", body="y", wait_seconds="5")


def test_edit_command_needs_the_current_name_and_at_least_one_new_value():
    assert good(app_ops.EDIT_COMMAND, command="状態確認", body="show version").command == "状態確認"
    assert app_ops.MSG_MISSING_FIELD in bad(app_ops.EDIT_COMMAND, body="show version")
    assert app_ops.MSG_NO_SETTING_VALUE in bad(app_ops.EDIT_COMMAND, command="状態確認")
    assert app_ops.MSG_UNKNOWN_FIELD in bad(app_ops.EDIT_COMMAND, command="x", body="y", folder=1)  # 置き場所を変える編集はしない
    for field, value in (("new_name", "新"), ("description", "説明"), ("body", "show clock"), ("mode", "continuous"), ("wait_seconds", 3)):
        assert getattr(good(app_ops.EDIT_COMMAND, command="x", **{field: value}), field) == value


# ---------------------------------------------------------------- 表示・接続の既定値・ログの既定


@pytest.mark.parametrize("field,value", [("font_family", "Menlo"), ("font_size", 16), ("color_scheme", "light")])
def test_set_display_needs_at_least_one_of_the_three_values(field, value):
    assert getattr(good(app_ops.SET_DISPLAY, **{field: value}), field) == value
    assert app_ops.MSG_NO_SETTING_VALUE in bad(app_ops.SET_DISPLAY)


def test_the_font_size_range_is_checked_by_the_code_not_by_the_type_and_the_color_scheme_has_two_values():
    assert good(app_ops.SET_DISPLAY, font_size=999).font_size == 999  # 範囲（8〜48）は、行う側が確かめて、理由を出して使わない
    with pytest.raises(ValidationError):
        good(app_ops.SET_DISPLAY, font_size="16")
    with pytest.raises(ValidationError):
        good(app_ops.SET_DISPLAY, font_size=True)
    with pytest.raises(ValidationError):
        good(app_ops.SET_DISPLAY, color_scheme="blue")
    assert app_ops.MSG_BAD_TEXT in bad(app_ops.SET_DISPLAY, font_family="a\nb")


@pytest.mark.parametrize("field,value", [("encoding", "shift_jis"), ("enter", "CRLF"), ("backspace", "BS")])
def test_set_connect_defaults_takes_only_the_three_choices(field, value):
    assert getattr(good(app_ops.SET_CONNECT_DEFAULTS, **{field: value}), field) == value
    assert app_ops.MSG_NO_SETTING_VALUE in bad(app_ops.SET_CONNECT_DEFAULTS)
    for wrong in ({"encoding": "latin-1"}, {"enter": "CRCR"}, {"backspace": "ESC"}):
        with pytest.raises(ValidationError):
            AppAction.model_validate({"op": app_ops.SET_CONNECT_DEFAULTS, **wrong})


def test_set_log_defaults_takes_a_name_format_and_or_a_directory():
    assert good(app_ops.SET_LOG_DEFAULTS, name_format="%Y%m%d_{device}").name_format == "%Y%m%d_{device}"
    assert good(app_ops.SET_LOG_DEFAULTS, directory="/home/example/logs").directory == "/home/example/logs"
    assert app_ops.MSG_NO_SETTING_VALUE in bad(app_ops.SET_LOG_DEFAULTS)
    assert app_ops.MSG_BAD_TEXT in bad(app_ops.SET_LOG_DEFAULTS, name_format="n" * (app_ops.MAX_NAME_CHARS + 1))
    assert app_ops.MSG_BAD_TEXT in bad(app_ops.SET_LOG_DEFAULTS, directory="d" * (app_ops.MAX_DIRECTORY_CHARS + 1))
    assert app_ops.MSG_BAD_TEXT in bad(app_ops.SET_LOG_DEFAULTS, name_format="a\nb")


# ---------------------------------------------------------------- 画面を開く・使い方の質問


def test_open_screen_takes_only_a_name_from_the_fixed_list():
    for name in SCREENS:
        assert good(app_ops.OPEN_SCREEN, screen=name).screen == name
    assert len(SCREENS) == 15
    with pytest.raises(ValidationError):
        good(app_ops.OPEN_SCREEN, screen="delete_everything")
    assert app_ops.MSG_MISSING_FIELD in bad(app_ops.OPEN_SCREEN)
    assert app_ops.MSG_UNKNOWN_FIELD in bad(app_ops.OPEN_SCREEN, screen="credentials", body="x")


def test_the_folder_can_be_given_only_when_opening_the_folder_settings():
    assert good(app_ops.OPEN_SCREEN, screen="folder_settings", folder=3).folder == 3
    assert good(app_ops.OPEN_SCREEN, screen="folder_settings", folder_name="東京").folder_name == "東京"
    assert app_ops.MSG_FOLDER_ONLY_SETTINGS in bad(app_ops.OPEN_SCREEN, screen="credentials", folder=3)
    assert app_ops.MSG_FOLDER_ONLY_SETTINGS in bad(app_ops.OPEN_SCREEN, screen="storage", folder_name="東京")
    assert app_ops.MSG_FOLDER_CHOICE in bad(app_ops.OPEN_SCREEN, screen="folder_settings", folder=1, folder_name="東京")


def test_usage_question_has_no_value_field():
    assert good(app_ops.USAGE_QUESTION).op == "usage_question"
    assert app_ops.MSG_UNKNOWN_FIELD in bad(app_ops.USAGE_QUESTION, query="x")
    assert app_ops.OPS[app_ops.USAGE_QUESTION].fields == ()


def test_every_new_operation_has_a_line_for_the_conversation():
    for op in (*SETTINGS_OPS, app_ops.OPEN_SCREEN, app_ops.USAGE_QUESTION):
        assert app_ops.line_of(op, screen="API キー")
    assert "API キー" in app_ops.line_of(app_ops.OPEN_SCREEN, screen="API キー")


def test_the_audit_target_text_names_the_settings_but_never_the_values():
    assert app_ops.target_text(good(app_ops.SET_DISPLAY, font_size=16, color_scheme="light")) == "settings=font_size,color_scheme"
    assert app_ops.target_text(good(app_ops.SET_CONNECT_DEFAULTS, enter="CRLF")) == "settings=default_enter"
    text = app_ops.target_text(good(app_ops.SET_LOG_DEFAULTS, name_format="%Y_{device}", directory="/home/example/logs"))
    assert text == "settings=terminal_log_name_format,terminal_log_dir" and "home" not in text and "device" not in text
    assert app_ops.target_text(good(app_ops.ADD_COMMAND, new_name="秘密の名前", body="show run", folder=2)) == "folder=2 commands"
    assert "show" not in app_ops.target_text(good(app_ops.EDIT_COMMAND, command="x", body="show run"))
    assert app_ops.target_text(good(app_ops.OPEN_SCREEN, screen="credentials")) == "screen=credentials"


# ---------------------------------------------------------------- 画面の一覧（押す場所の文はコードが持つ）


def test_every_screen_opens_a_known_place_and_has_a_where_text():
    assert set(SCREENS) == set(app_ops.ScreenName.__args__)
    for name, spec in SCREENS.items():
        assert spec.name == name and spec.target in app_ops.SCREEN_TARGETS
        assert spec.where.strip() and spec.title.strip() and spec.meaning.strip()
    html_tabs = set(re.findall(r'data-settings-tab="(\w+)"', (STATIC / "index.html").read_text("utf-8")))
    assert set(app_ops.SETTINGS_TABS) <= html_tabs  # 開けるタブは、index.html にある設定のタブだけ（音声入力のタブは、AI から開く画面に入れていない）
    js = (STATIC / "terminal.js").read_text("utf-8")
    listed = re.search(r"APP_SCREEN_SETTINGS_TABS = \[([^\]]*)\]", js)
    assert listed is not None and set(re.findall(r"'(\w+)'", listed.group(1))) == set(app_ops.SETTINGS_TABS)  # 画面の JS の一覧と同じ


def test_the_buttons_named_in_the_where_texts_exist_in_index_html():
    """押す場所の［…］の文字が、index.html の実際の文字（ボタン・タブ・見出し・メニューの文字）と同じであること。画面の文字を変えたらここが落ちる。"""
    html = (STATIC / "index.html").read_text("utf-8")
    texts = {re.sub(r"\s+", " ", match.strip()) for match in re.findall(r">([^<>]+)<", html)}
    names = {name for spec in SCREENS.values() for name in re.findall(r"［([^］]+)］", spec.where)}
    assert {"認証情報", "AI", "安全", "保存モード", "更新", "接続", "登録コマンド", "切断", "承認モード", "編集"} <= names
    missing = sorted(name for name in names if name not in texts)
    assert missing == [], missing


def test_the_disconnect_button_places_in_the_where_text_match_the_page():
    """［切断］は、状態の帯（#disconnect）と、上に並ぶセッションのタブの右クリックのメニュー（#tab-menu-disconnect）にある。機器一覧にはタブが無い（レビューの指摘）。"""
    html = (STATIC / "index.html").read_text("utf-8")
    assert 'id="disconnect"' in html and 'id="tab-menu-disconnect"' in html
    menu = html[html.index('id="tab-menu-disconnect"') - 800:html.index('id="tab-menu-disconnect"')]
    assert "タブの右クリックのメニュー" in menu  # メニューは、タブの右クリックのもの
    where = SCREENS["disconnect"].where
    assert "状態の帯の［切断］" in where and "タブの右クリックのメニューにも［切断］があります" in where
    assert "機器一覧のタブ" not in where  # 機器一覧にタブは無い


def test_the_password_screen_says_the_ai_does_not_see_or_change_the_password():
    assert "AI はパスワードを見ず、変えません" in SCREENS["credentials"].where
    assert "AI は API キーを見ず" in SCREENS["api_key"].where
    assert "削除" in SCREENS["commands"].where and "消しません" in SCREENS["commands"].where  # 登録コマンドの削除は、画面で消すよう案内する
    assert "弱い暗号" in SCREENS["legacy_ssh"].where
