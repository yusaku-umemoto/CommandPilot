"""AI の欄から頼む登録コマンド・表示・接続とログの既定値（REQ-99。``flows/app_settings.py``）：依頼の文との照合・案・行ごとの確かめ・保存の直し・写し・監査の文。
画面・ファイルは使わない（今の設定の写し ``SettingsState`` を渡す）。値はすべて架空。
"""

from __future__ import annotations

import pytest

from commandpilot.flows import app_action as app_flow
from commandpilot.flows import app_settings as flow
from commandpilot.parts import app_ops
from commandpilot.parts.app_ops import AppAction
from commandpilot.settings.registered import model as registered
from commandpilot.settings.registered.model import RegisteredCommand

FONTS = ("Menlo", "Monaco", "Courier New")
SHOW = RegisteredCommand("設定表示", "show running-config", "", registered.MODE_PROMPT)
PING = RegisteredCommand("疎通確認", "ping 192.0.2.1", "到達の確認", registered.MODE_WAIT, 3.0)
HEAD = RegisteredCommand("先頭確認", "show version\nshow clock", "", registered.MODE_PROMPT)


def state(*, places=None, fonts=FONTS, **values) -> flow.SettingsState:
    base = {"font_family": "", "font_size": 13, "color_scheme": "dark", "default_encoding": "utf-8", "default_enter": "CR", "default_backspace": "DEL",
            "terminal_log_name_format": "", "terminal_log_dir": ""}
    base.update(values)
    if places is None:
        places = (flow.CommandPlace("", "全体", (SHOW, PING)), flow.CommandPlace("東京/本社", "東京/本社", (HEAD,), ("東京", "本社")))
    return flow.SettingsState(tuple(base.items()), tuple(places), tuple(fonts), lambda name_format: "log-2026" if name_format else "")


def resolved(op: str, **values) -> app_flow.Resolved:
    extra = {key: values.pop(key) for key in ("folder", "folder_name") if key in values}
    return app_flow.Resolved(AppAction(op=op, **values), **extra)


def plan_of(op: str, request: str, st: flow.SettingsState | None = None, **values):
    return flow.build_plan(resolved(op, **values), request, st if st is not None else state())


# ---------------------------------------------------------------- 依頼の文との照合


def test_the_body_must_be_written_in_the_request_and_is_taken_from_it():
    assert flow.body_from_request("show running-config を送る登録コマンドを作って", "show running-config") == "show running-config"
    assert flow.body_from_request("show run を送る登録コマンドを作って", "show running-config") is None  # 綴りの違いは認めない
    assert flow.body_from_request("show version を送る", "show ver") is None  # 語の途中までの一致は認めない
    assert flow.body_from_request("x", "") is None and flow.body_from_request("x", "\n\n") is None


def test_a_several_lines_body_needs_the_same_consecutive_lines_and_is_taken_from_the_request_lines():
    request = "次の2行の登録コマンドを作って\nshow version  \n  show clock\n以上"
    assert flow.body_from_request(request, "show version\nshow clock") == "show version\n  show clock"
    assert flow.body_from_request(request, "show clock\nshow version") is None  # 順序が違う
    assert flow.body_from_request(request, "show version\nshow arp") is None


def test_the_directory_must_be_written_in_the_request_as_one_piece():
    assert flow.directory_in_request("ログの保存先を /var/log/cp にして", "/var/log/cp") is True
    assert flow.directory_in_request("ログの保存先を /var/log/cp/old にして", "/var/log/cp") is False  # 道が続く
    assert flow.directory_in_request("ログの保存先を ~/logs に", "~/logs") is True
    assert flow.directory_in_request("x", "") is False


def test_the_mode_and_seconds_are_used_only_when_the_request_says_so():
    action = AppAction(op=app_ops.ADD_COMMAND, new_name="x", body="show clock", mode="wait", wait_seconds=3)
    assert flow.mode_from_request("3秒待って送る登録コマンド show clock", action) == ("wait", 3.0)
    assert flow.mode_from_request("show clock を送る登録コマンド", action) == (None, None)  # 依頼に無い送り方は使わない
    assert flow.mode_from_request("5秒待って送る登録コマンド show clock", action) == ("wait", None)  # 秒数が依頼と違う
    only_seconds = AppAction(op=app_ops.ADD_COMMAND, new_name="x", body="show clock", wait_seconds=3)
    assert flow.mode_from_request("3 秒待って送る show clock", only_seconds) == ("wait", 3.0)


# ---------------------------------------------------------------- 案：登録コマンドの追加


def test_adding_a_command_builds_a_plan_with_the_places_and_the_default_mode():
    plan = plan_of(app_ops.ADD_COMMAND, "show clock を送る登録コマンド「時刻」を作って", new_name="時刻", body="show clock")
    assert isinstance(plan, flow.Plan)
    assert plan.dests == ("全体", "東京/本社") and plan.dest_chosen == 0  # 置き場所の指定が無ければ全体
    assert plan.draft.mode == registered.MODE_PROMPT and plan.draft.mode_defaulted is True
    ev = flow.evaluate(plan, state(), flow.initial_selection(plan, state(), plan.dest_chosen), plan.dest_chosen)
    assert ev.can_run and ev.save.kind == flow.KIND_COMMANDS and ev.save.mapping()["body"] == "show clock" and ev.save.original is None
    assert flow.TEXT_DEFAULT_MODE_NOTE in ev.rows[0].note


def test_a_body_not_in_the_request_is_refused_without_a_table():
    reason = plan_of(app_ops.ADD_COMMAND, "show run を送る登録コマンドを作って", new_name="x", body="show running-config")
    assert isinstance(reason, str) and "依頼の文にありません" in reason


def test_a_listed_folder_is_chosen_at_first_and_an_unknown_or_ambiguous_one_must_be_chosen_by_the_human():
    chosen = plan_of(app_ops.ADD_COMMAND, "東京/本社に show clock の登録コマンド", new_name="t", body="show clock", folder=("東京", "本社"))
    assert isinstance(chosen, flow.Plan) and chosen.dest_chosen == 1
    missing = plan_of(app_ops.ADD_COMMAND, "大阪に show clock の登録コマンド", new_name="t", body="show clock", folder_name="大阪")
    assert isinstance(missing, flow.Plan) and missing.dest_chosen is None and any("見つかりません" in note for note in missing.notes)
    ev = flow.evaluate(missing, state(), (0,), None)
    assert ev.problem == flow.TEXT_PICK_PLACE and not ev.can_run  # 置き場所は表の問題で、行の誤りではない
    assert ev.rows[0].error == ""
    assert flow.evaluate(missing, state(), (0,), 1).can_run


def test_the_check_of_the_screen_is_applied_to_a_new_command():
    plan = plan_of(app_ops.ADD_COMMAND, "{{foo}} を送る登録コマンドを作って", new_name="変数", body="{{foo}}")
    ev = flow.evaluate(plan, state(), (0,), 0)
    assert ev.rows[0].error and not ev.can_run  # 不明な変数は断る
    same = plan_of(app_ops.ADD_COMMAND, "show clock を送る登録コマンド「設定表示」", new_name="設定表示", body="show clock")
    assert flow.evaluate(same, state(), (0,), 0).rows[0].error  # 同じ名前は断る（画面と同じ文）
    assert flow.evaluate(same, state(), (0,), 1).rows[0].error == ""  # 別の置き場所なら、同じ名前でも置ける（画面と同じ）か、画面の判断に従う


def test_a_wait_command_keeps_the_seconds_only_when_the_request_has_the_same_number():
    plan = plan_of(app_ops.ADD_COMMAND, "3秒待って送る登録コマンド「待ち」 show clock", new_name="待ち", body="show clock", mode="wait", wait_seconds=3)
    assert plan.draft.mode == "wait" and plan.draft.wait_seconds == 3.0 and plan.draft.mode_defaulted is False
    assert flow.evaluate(plan, state(), (0,), 0).save.mapping()["wait_seconds"] == 3.0


# ---------------------------------------------------------------- 案：登録コマンドの編集


def test_editing_by_an_exact_name_is_preselected_and_does_not_change_the_place():
    plan = plan_of(app_ops.EDIT_COMMAND, "「設定表示」の説明を「全部の設定」にして", state(), command="設定表示", description="全部の設定")
    assert isinstance(plan, flow.Plan) and plan.exclusive and plan.preselected == (0,) and plan.rows[0].place == ""
    ev = flow.evaluate(plan, state(), (0,), None)
    assert ev.can_run and ev.save.original == "設定表示" and ev.save.place == "" and ev.save.mapping()["description"] == "全部の設定"
    assert ev.rows[0].lines == (("説明", "（なし）", "全部の設定"),)


def test_editing_with_no_change_is_refused_and_an_unchanged_row_cannot_be_chosen():
    with pytest.raises(ValueError):  # 変える値が1つも無い編集は、型の段階で断られる
        AppAction(op=app_ops.EDIT_COMMAND, command="設定表示")
    only_mode = plan_of(app_ops.EDIT_COMMAND, "「設定表示」の送り方を変えて", command="設定表示", mode="wait", wait_seconds=3)  # 依頼に無い送り方・秒数は使われない
    assert only_mode == flow.TEXT_NO_CHANGE
    plan = plan_of(app_ops.EDIT_COMMAND, "「設定表示」の説明を空にして", command="設定表示", description="")
    assert isinstance(plan, flow.Plan)
    ev = flow.evaluate(plan, state(), (0,), None)
    assert ev.rows[0].error == flow.TEXT_UNCHANGED and not ev.can_run
    assert flow.initial_selection(plan, state(), None) == ()


def test_editing_an_unknown_name_offers_close_names_to_choose_from_and_nothing_when_nothing_is_close():
    plan = plan_of(app_ops.EDIT_COMMAND, "「設定表示です」の説明を x にして", command="設定表示です", description="x")
    assert isinstance(plan, flow.Plan) and plan.preselected == () and [row.name for row in plan.rows] == ["設定表示"]
    assert any("見つかりませんでした" in note for note in plan.notes)
    assert flow.evaluate(plan, state(), (), None).problem == flow.TEXT_PICK_COMMAND
    far = plan_of(app_ops.EDIT_COMMAND, "「zzzzzz」の説明を x にして", command="zzzzzz", description="x")
    assert isinstance(far, str) and "見つかりませんでした" in far


def test_editing_the_same_name_in_two_places_makes_the_human_choose_one():
    twin = RegisteredCommand("設定表示", "show clock", "", registered.MODE_PROMPT)
    places = (flow.CommandPlace("", "全体", (SHOW,)), flow.CommandPlace("東京/本社", "東京/本社", (twin,), ("東京", "本社")))
    st = state(places=places)
    plan = plan_of(app_ops.EDIT_COMMAND, "「設定表示」の説明を x にして", st, command="設定表示", description="x")
    assert isinstance(plan, flow.Plan) and len(plan.rows) == 2 and plan.preselected == ()
    assert flow.evaluate(plan, st, (0, 1), None).problem == flow.TEXT_PICK_ONE
    chosen = flow.evaluate(plan, st, (1,), None)
    assert chosen.can_run and chosen.save.place == "東京/本社" and chosen.place == "東京/本社"


def test_a_new_body_for_an_edit_must_be_in_the_request():
    reason = plan_of(app_ops.EDIT_COMMAND, "「設定表示」の中身を変えて", command="設定表示", body="show version")
    assert isinstance(reason, str) and "依頼の文にありません" in reason
    plan = plan_of(app_ops.EDIT_COMMAND, "「設定表示」の中身を show version にして", command="設定表示", body="show version")
    assert isinstance(plan, flow.Plan)
    ev = flow.evaluate(plan, state(), (0,), None)
    assert ev.rows[0].details == ("1: show version",) and ev.save.mapping()["body"] == "show version"


def test_a_command_that_vanished_since_the_table_was_shown_is_not_run():
    plan = plan_of(app_ops.EDIT_COMMAND, "「設定表示」の説明を x にして", command="設定表示", description="x")
    empty = state(places=(flow.CommandPlace("", "全体", ()),))
    ev = flow.evaluate(plan, empty, (0,), None)
    assert not ev.can_run and ev.rows[0].error


# ---------------------------------------------------------------- 案：設定


def test_display_settings_become_one_row_per_value_and_each_is_checked_like_the_screen():
    plan = plan_of(app_ops.SET_DISPLAY, "文字を 16 にして明るい配色にして", font_size=16, color_scheme="light")
    assert isinstance(plan, flow.Plan) and [row.field for row in plan.rows] == ["font_size", "color_scheme"] and plan.preselected == (0, 1)
    ev = flow.evaluate(plan, state(), (0, 1), None)
    assert ev.can_run and ev.save.kind == flow.KIND_DISPLAY and ev.save.mapping() == {"font_size": 16, "color_scheme": "light"}
    assert ev.fields == ("font_size", "color_scheme")
    assert ev.rows[1].lines == (("配色", "暗い（dark）", "明るい（light）"),)


def test_a_font_size_out_of_range_is_dropped_with_a_reason_and_other_values_stay():
    both = plan_of(app_ops.SET_DISPLAY, "文字を 99 にして明るく", font_size=99, color_scheme="light")
    assert isinstance(both, flow.Plan) and [row.field for row in both.rows] == ["color_scheme"] and any("文字の大きさ" in note for note in both.notes)
    only = plan_of(app_ops.SET_DISPLAY, "文字を 99 にして", font_size=99)
    assert isinstance(only, str) and "何も行っていません" in only


def test_a_value_equal_to_the_current_one_is_an_unchangeable_row():
    plan = plan_of(app_ops.SET_DISPLAY, "文字を 13 にして", font_size=13)
    ev = flow.evaluate(plan, state(), (0,), None)
    assert ev.rows[0].error == flow.TEXT_UNCHANGED and not ev.can_run
    assert flow.initial_selection(plan, state(), None) == ()


def test_a_listed_font_is_used_and_an_unlisted_one_must_be_chosen_from_the_list():
    listed = plan_of(app_ops.SET_DISPLAY, "フォントを monaco にして", font_family="monaco")
    assert isinstance(listed, flow.Plan) and listed.rows[0].value == "Monaco" and not listed.dests
    unlisted = plan_of(app_ops.SET_DISPLAY, "フォントを Comic にして", font_family="Comic")
    assert isinstance(unlisted, flow.Plan) and unlisted.rows[0].needs_font and unlisted.dests == FONTS
    ev = flow.evaluate(unlisted, state(), (0,), None)
    assert ev.problem == flow.TEXT_PICK_FONT and ev.rows[0].error == ""  # フォントを選ぶのは表の問題
    chosen = flow.evaluate(unlisted, state(), (0,), 2)
    assert chosen.can_run and chosen.save.mapping() == {"font_family": "Courier New"}
    nothing = plan_of(app_ops.SET_DISPLAY, "フォントを Comic にして", state(fonts=()), font_family="Comic")
    assert isinstance(nothing, str) and flow.TEXT_NO_FONT_LIST in nothing


def test_connection_defaults_are_checked_with_the_screens_choices():
    plan = plan_of(app_ops.SET_CONNECT_DEFAULTS, "Enter を CRLF に、文字コードを shift_jis に", enter="CRLF", encoding="shift_jis")
    assert isinstance(plan, flow.Plan) and plan.next_note == flow.TEXT_NEXT_CONNECTION
    ev = flow.evaluate(plan, state(), plan.preselected, None)
    assert ev.can_run and ev.save.kind == flow.KIND_EXTRA and ev.save.mapping() == {"default_encoding": "shift_jis", "default_enter": "CRLF"}
    with pytest.raises(ValueError):  # 選べない値は型の段階で断られる
        AppAction(op=app_ops.SET_CONNECT_DEFAULTS, encoding="latin1")


def test_the_log_directory_must_be_in_the_request_and_a_missing_folder_gets_a_note(tmp_path):
    missing = str(tmp_path / "no-such-folder")
    reason = plan_of(app_ops.SET_LOG_DEFAULTS, "ログの保存先を変えて", directory=missing)
    assert isinstance(reason, str) and "依頼の文にありません" in reason
    plan = plan_of(app_ops.SET_LOG_DEFAULTS, f"ログの保存先を {missing} にして", directory=missing)
    assert isinstance(plan, flow.Plan) and plan.next_note == flow.TEXT_NEXT_LOG
    ev = flow.evaluate(plan, state(), (0,), None)
    assert ev.can_run and ev.rows[0].note == flow.TEXT_NO_DIRECTORY
    existing = plan_of(app_ops.SET_LOG_DEFAULTS, f"ログの保存先を {tmp_path} にして", directory=str(tmp_path))
    assert flow.evaluate(existing, state(), (0,), None).rows[0].note == ""
    relative = plan_of(app_ops.SET_LOG_DEFAULTS, "ログの保存先を logs/x にして", directory="logs/x")
    assert isinstance(relative, str) and "何も行っていません" in relative  # 絶対パスでないものは画面と同じに断る


def test_the_log_name_format_shows_an_example_and_a_bad_format_is_dropped():
    plan = plan_of(app_ops.SET_LOG_DEFAULTS, "ログの名前を {device}_%Y%m%d にして", name_format="{device}_%Y%m%d")
    ev = flow.evaluate(plan, state(), (0,), None)
    assert ev.can_run and ev.rows[0].details == ("ファイル名の例：log-2026",)
    bad = plan_of(app_ops.SET_LOG_DEFAULTS, "ログの名前を a/b にして", name_format="a/b")
    assert isinstance(bad, str) and "何も行っていません" in bad


def test_without_a_state_nothing_is_planned():
    assert flow.build_plan(resolved(app_ops.ADD_COMMAND, new_name="x", body="y"), "y", None) == flow.TEXT_NO_STATE
    assert flow.build_plan(resolved(app_ops.SET_DISPLAY, font_size=16), "16", None) == flow.TEXT_NO_STATE
    empty = flow.SettingsState((), ())
    assert plan_of(app_ops.ADD_COMMAND, "show clock", empty, new_name="x", body="show clock") == flow.TEXT_NO_PLACES


# ---------------------------------------------------------------- 写し・監査・文


def test_the_snapshot_changes_when_a_related_setting_or_any_command_place_changes():
    display = plan_of(app_ops.SET_DISPLAY, "文字を 16 にして", font_size=16)
    assert flow.snapshot_of(display, state()) == flow.snapshot_of(display, state(color_scheme="light"))  # 関わらない欄は比べない
    assert flow.snapshot_of(display, state()) != flow.snapshot_of(display, state(font_size=14))
    add = plan_of(app_ops.ADD_COMMAND, "show clock", new_name="x", body="show clock")
    other = state(places=(flow.CommandPlace("", "全体", (SHOW,)),))
    assert flow.snapshot_of(add, state()) != flow.snapshot_of(add, other)


def test_the_audit_text_names_the_settings_and_never_the_values():
    display = plan_of(app_ops.SET_DISPLAY, "文字を 16 にして明るく", font_size=16, color_scheme="light")
    ev = flow.evaluate(display, state(), (0, 1), None)
    assert flow.audit_target(display, ev) == "settings=font_size,color_scheme"
    add = plan_of(app_ops.ADD_COMMAND, "show clock を送る登録コマンド", new_name="秘密の名前", body="show clock")
    assert flow.audit_target(add, flow.evaluate(add, state(), (0,), 0)) == "commands place=global"
    assert flow.audit_target(add, flow.evaluate(add, state(), (0,), 1)) == "commands place=folder"
    for text in (flow.audit_target(display, ev), flow.audit_target(add, flow.evaluate(add, state(), (0,), 0))):
        assert "16" not in text and "秘密" not in text and "show clock" not in text


def test_the_summary_lines_and_the_button_label():
    plan = plan_of(app_ops.SET_DISPLAY, "文字を 16 にして", font_size=16)
    ev = flow.evaluate(plan, state(), (0,), None)
    assert flow.summary_lines(plan, ev) == ["文字の大きさ：13 → 16"]  # 題と見出しが同じなら1回だけ
    assert flow.execute_label(plan) == flow.RUN_LABELS[app_ops.SET_DISPLAY]
    assert flow.execute_label(flow.Plan("unknown", ())) == "変更を行う"


def test_a_selection_outside_the_rows_is_ignored():
    plan = plan_of(app_ops.SET_DISPLAY, "文字を 16 にして", font_size=16)
    assert flow.evaluate(plan, state(), (5, -1, 0, 0), None).selected == (0,)
    assert flow.evaluate(plan, state(), (5,), None).problem
