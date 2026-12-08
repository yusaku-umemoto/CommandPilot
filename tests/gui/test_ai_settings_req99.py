"""AI の欄から頼む、登録コマンド・表示・接続とログの既定値（REQ-99）と、画面を開く案内：確かめの表・［実行］・監査ログ（値は入れない）・保存のあとの知らせ・戻せない。
LLM は偽、機器へは触れない。アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24 だけ。
"""

from __future__ import annotations

import pytest

from commandpilot.settings.config import DEFAULT_FONT_SIZE, load_config
from tests.gui.helpers import wait_for
from tests.gui.register_support import RegWorld, act, reply

FOLDER_TOKYO_HQ = 4  # フォルダの一覧の番号（1 大阪・2 東京・3 東京/支社・4 東京/本社）


@pytest.fixture
def world(tmp_path):
    made: list[RegWorld] = []

    def make(**options):
        item = RegWorld(tmp_path / f"w{len(made)}", commands=True, **options)
        made.append(item)
        return item

    yield make
    for item in made:
        item.close()


def ask_for(w: RegWorld, *actions: dict) -> None:
    w.brain.respond["app_action"] = lambda prompt: reply("actions", list(actions))


def commands_text(w: RegWorld) -> str:
    return w.commands_file.read_text("utf-8") if w.commands_file.exists() else ""


def comfort_of(w: RegWorld):
    return load_config(w.ai.root / "config.toml").comfort


def action_rows(w: RegWorld) -> list[dict]:
    return [row for row in w.audit_rows() if row.get("kind") == "ai_app_action"]


def without_request(rows: list[dict]) -> str:
    """監査の行の文字（利用者の依頼の文 ``request`` は、利用者が書いた文なので除く。値が入っていないかは、操作の名前・対象の欄で見る）。"""
    return str([{key: value for key, value in row.items() if key != "request"} for row in rows])


def settings_events(w: RegWorld, gen: int) -> list[dict]:
    return [e for e in w.rig.screen.of("ai_app_settings") if e.get("gen") == gen]


def run_table(w: RegWorld, pane: int, table: dict, rows: list[int] | None = None, dest: int | None = None) -> dict:
    chosen = rows if rows is not None else [row["index"] for row in table["rows"] if row["checked"]]
    return w.answer(pane, table, {"action": "run", "rows": chosen, "dest": dest})


# ---------------------------------------------------------------- 登録コマンドの追加


def test_adding_a_command_shows_the_table_and_writes_only_after_the_run_button_and_the_audit_has_no_values(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("add_command", new_name="設定表示", body="show running-config"))
    assert w.start(pane, "show running-config を送る登録コマンド「設定表示」を作って")["ok"] is True
    table = w.wait_ask(pane, "edit_table")
    row = table["rows"][0]
    assert "設定表示" in row["title"] and any(x["label"] == "置き場所" and x["after"] == "全体" for x in row["lines"]) and row["details"] == ["1: show running-config"]
    assert table["dests"][0] == "全体" and table["dest_chosen"] == 0 and table["problem"] == "" and table["exclusive"] is False
    assert "設定の変更は［元に戻す］で戻せません" in " ".join(table["notes"])
    assert table["undo_note"] == "" and "設定表示" not in commands_text(w) and action_rows(w) == []  # 押すまで、何も書かない・「行う前」の記録も書かない
    assert w.answer(pane, table, "approve")["ok"] is False  # 承認の答えは使えない
    assert run_table(w, pane, table, dest=0)["ok"] is True
    w.finished(pane)
    assert "設定表示" in commands_text(w) and "show running-config" in commands_text(w)
    rows = action_rows(w)
    assert [r["phase"] for r in rows] == ["before"] and rows[0]["op"] == "add_command" and rows[0]["target"] == "commands place=global"
    assert "show running-config" not in without_request(rows) and "設定表示" not in without_request(rows)  # 監査ログに値（中身・名前）は入れない
    done = settings_events(w, pane)
    assert len(done) == 1 and done[0]["undo_available"] is False and "戻せません" in done[0]["undo_note"] and done[0]["op"] == "add_command"
    assert w.api.ai_app_undo(pane)["ok"] is False  # 設定の変更は戻さない（機器一覧の変更だけ戻せる）


def test_a_body_that_is_not_in_the_request_is_refused_without_a_table(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("add_command", new_name="設定表示", body="show running-config"))
    w.start(pane, "show run を送る登録コマンドを作って")  # AI が綴りを補った
    w.finished(pane)
    assert w.asks(pane, "edit_table") == [] and any("依頼の文" in line for line in w.lines(pane))
    assert "設定表示" not in commands_text(w) and action_rows(w) == []


def test_a_several_lines_body_is_taken_from_the_request_lines(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("add_command", new_name="確認2行", body="show version\nshow clock"))
    w.start(pane, "次の2行を送る登録コマンド「確認2行」を作って\nshow version\nshow clock")
    table = w.wait_ask(pane, "edit_table")
    assert table["rows"][0]["details"] == ["1: show version", "2: show clock"]
    run_table(w, pane, table, dest=0)
    w.finished(pane)
    assert "show version" in commands_text(w) and "show clock" in commands_text(w)


def test_a_list_like_registered_command_request_is_not_sent_to_the_llm(world):
    w = world()
    pane = w.pane()
    gen = w.connect()
    asked = []
    w.brain.respond["app_action"] = lambda prompt: asked.append(prompt) or reply("actions", [])
    assert w.api.ai_start(gen, "次の3行の登録コマンドを作って\nshow a, b\nshow c, d\nshow e, f", "default")["ok"] is True  # 接続中のタブ：調査の入り口
    assert wait_for(lambda: any("AI には送っていません" in line for line in w.lines(gen)), 10.0), w.lines(gen)
    assert asked == [] and w.brain.calls == [] and "登録コマンド" in " ".join(w.lines(gen))
    assert commands_text(w) == "" and pane is not None


def test_the_place_of_an_added_command_is_a_table_problem_until_chosen_when_the_folder_is_unknown(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("add_command", new_name="大阪確認", body="show clock", folder_name="存在しないフォルダ"))
    w.start(pane, "存在しないフォルダに show clock を送る登録コマンド「大阪確認」を作って")
    table = w.wait_ask(pane, "edit_table")
    assert table["dest_chosen"] is None and table["problem"] != "" and table["rows"][0]["error"] == "" and table["rows"][0]["selectable"] is True
    assert any("見つかりませんでした" in note for note in table["notes"])
    run_table(w, pane, table, rows=[0], dest=None)  # 置き場所を選ばずに押した：行わず、表を出し直す
    again = w.wait_ask(pane, "edit_table", 2)
    assert again["problem"] != "" and "大阪確認" not in commands_text(w)
    run_table(w, pane, again, rows=[0], dest=0)
    w.finished(pane)
    assert "大阪確認" in commands_text(w)


def test_a_listed_folder_is_chosen_at_first_and_the_audit_names_the_folder_place_only(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("add_command", new_name="本社確認", body="show clock", folder=FOLDER_TOKYO_HQ))
    w.start(pane, "東京/本社 に show clock を送る登録コマンド「本社確認」を作って")
    table = w.wait_ask(pane, "edit_table")
    assert table["dests"][table["dest_chosen"]] == "東京/本社"
    run_table(w, pane, table, dest=table["dest_chosen"])
    w.finished(pane)
    assert action_rows(w)[0]["target"] == "commands place=folder" and "東京" not in without_request(action_rows(w))
    assert "本社確認" in w.device_list().model_dump_json() if hasattr(w.device_list(), "model_dump_json") else "本社確認" in str(w.device_list())


def test_a_same_name_in_the_same_place_is_shown_as_an_error_with_the_screens_reason(world):
    w = world()
    pane = w.pane()
    for number in (1, 2):
        ask_for(w, act("add_command", new_name="同名", body="show clock"))
        w.start(pane, "show clock を送る登録コマンド「同名」を作って")
        table = w.wait_ask(pane, "edit_table", number)
        if number == 1:
            run_table(w, pane, table, dest=0)
            w.finished(pane)
    assert table["rows"][0]["error"] != "" and table["rows"][0]["selectable"] is False  # 重なる名前は、画面と同じ文で断る
    w.answer(pane, table, table["cancel_value"])
    w.finished(pane, 2)
    assert commands_text(w).count("同名") == 1


# ---------------------------------------------------------------- 登録コマンドの編集


def test_editing_a_command_changes_only_the_asked_value_and_keeps_the_place(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("add_command", new_name="疎通", body="ping 192.0.2.1", description="元の説明"))
    w.start(pane, "ping 192.0.2.1 を送る登録コマンド「疎通」を説明「元の説明」で作って")
    run_table(w, pane, w.wait_ask(pane, "edit_table"), dest=0)
    w.finished(pane)
    ask_for(w, act("edit_command", command="疎通", description="新しい説明"))
    w.start(pane, "登録コマンド「疎通」の説明を「新しい説明」にして")
    table = w.wait_ask(pane, "edit_table", 2)
    assert table["exclusive"] is True and table["rows"][0]["checked"] is True
    assert [(x["label"], x["before"], x["after"]) for x in table["rows"][0]["lines"]] == [("説明", "元の説明", "新しい説明")]
    run_table(w, pane, table)
    w.finished(pane, 2)
    text = commands_text(w)
    assert "新しい説明" in text and "元の説明" not in text and "ping 192.0.2.1" in text
    assert [r["op"] for r in action_rows(w)] == ["add_command", "edit_command"]


# ---------------------------------------------------------------- 表示・接続・ログ


def test_display_settings_are_saved_through_the_screens_entry_and_the_screen_is_told(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("set_display", font_size=DEFAULT_FONT_SIZE + 3, color_scheme="light"))
    w.start(pane, f"文字を {DEFAULT_FONT_SIZE + 3} にして明るい配色にして")
    table = w.wait_ask(pane, "edit_table")
    assert [row["title"] for row in table["rows"]] == ["文字の大きさ", "配色"] and all(row["checked"] for row in table["rows"])
    assert comfort_of(w).font_size == DEFAULT_FONT_SIZE and action_rows(w) == []
    run_table(w, pane, table)
    w.finished(pane)
    comfort = comfort_of(w)
    assert comfort.font_size == DEFAULT_FONT_SIZE + 3 and comfort.color_scheme.value == "light"
    done = settings_events(w, pane)
    assert len(done) == 1 and done[0]["display"]["font_size"] == DEFAULT_FONT_SIZE + 3 and done[0]["undo_available"] is False
    assert action_rows(w)[0]["target"] == "settings=font_size,color_scheme" and str(DEFAULT_FONT_SIZE + 3) not in without_request(action_rows(w))


def test_a_row_can_be_unchecked_and_only_the_checked_rows_are_saved(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("set_display", font_size=DEFAULT_FONT_SIZE + 2, color_scheme="light"))
    w.start(pane, f"文字を {DEFAULT_FONT_SIZE + 2} にして明るい配色にして")
    table = w.wait_ask(pane, "edit_table")
    w.answer(pane, table, {"action": "select", "rows": [1], "dest": None})  # 配色だけにする：表を作り直して出し直す
    again = w.wait_ask(pane, "edit_table", 2)
    assert [row["checked"] for row in again["rows"]] == [False, True]
    run_table(w, pane, again)
    w.finished(pane)
    comfort = comfort_of(w)
    assert comfort.font_size == DEFAULT_FONT_SIZE and comfort.color_scheme.value == "light"
    assert action_rows(w)[0]["target"] == "settings=color_scheme"


def test_a_value_equal_to_the_current_one_is_left_unchecked_with_the_reason(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("set_display", font_size=DEFAULT_FONT_SIZE))
    w.start(pane, f"文字を {DEFAULT_FONT_SIZE} にして")
    table = w.wait_ask(pane, "edit_table")
    assert table["rows"][0]["checked"] is False and table["rows"][0]["error"] != "" and table["rows"][0]["selectable"] is False
    assert table["problem"] != ""
    w.answer(pane, table, table["cancel_value"])
    w.finished(pane)
    assert action_rows(w) == []


def test_a_font_size_out_of_range_is_refused_with_the_reason_and_no_table(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("set_display", font_size=99))
    w.start(pane, "文字を 99 にして")
    w.finished(pane)
    assert w.asks(pane, "edit_table") == [] and any("何も行っていません" in line for line in w.lines(pane))
    assert comfort_of(w).font_size == DEFAULT_FONT_SIZE


def test_connection_defaults_are_saved_and_the_table_says_when_they_take_effect(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("set_connect_defaults", enter="CRLF", encoding="shift_jis"))
    w.start(pane, "Enter の改行を CRLF に、文字コードを shift_jis にして")
    table = w.wait_ask(pane, "edit_table")
    assert any("次の" in note and "効きます" in note for note in table["notes"])
    run_table(w, pane, table)
    w.finished(pane)
    comfort = comfort_of(w)
    assert comfort.default_enter == "CRLF" and comfort.default_encoding == "shift_jis"
    done = settings_events(w, pane)
    assert done[0]["comfort_extra"]["default_enter"] == "CRLF"
    assert action_rows(w)[0]["target"] == "settings=default_encoding,default_enter"


def test_the_log_directory_must_be_in_the_request_and_a_missing_folder_gets_a_note_but_is_saved_like_the_screen(world, tmp_path):
    w = world()
    pane = w.pane()
    missing = str(tmp_path / "ログ置き場")
    ask_for(w, act("set_log_defaults", directory=missing))
    w.start(pane, "ログの保存先を変えて")  # 保存先が依頼の文に無い
    w.finished(pane)
    assert w.asks(pane, "edit_table") == [] and any("依頼の文" in line for line in w.lines(pane)) and comfort_of(w).terminal_log_dir == ""
    w.start(pane, f"ログの保存先を {missing} にして")
    table = w.wait_ask(pane, "edit_table")
    assert table["rows"][0]["note"] != "" and "今は無い" in table["rows"][0]["note"]
    run_table(w, pane, table)
    w.finished(pane, 2)
    assert comfort_of(w).terminal_log_dir == missing


def test_the_log_name_format_shows_an_example_in_the_table(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("set_log_defaults", name_format="{device}_%Y%m%d"))
    w.start(pane, "ログのファイル名の形式を {device}_%Y%m%d にして")
    table = w.wait_ask(pane, "edit_table")
    assert table["rows"][0]["details"] and table["rows"][0]["details"][0].startswith("ファイル名の例：")
    run_table(w, pane, table)
    w.finished(pane)
    assert comfort_of(w).terminal_log_name_format == "{device}_%Y%m%d"


# ---------------------------------------------------------------- 表を出した後に設定が変わったとき・やめる・答えの形


def test_a_setting_changed_after_the_table_is_shown_makes_the_table_rebuilt_without_saving(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("set_display", font_size=DEFAULT_FONT_SIZE + 4))
    w.start(pane, f"文字を {DEFAULT_FONT_SIZE + 4} にして")
    table = w.wait_ask(pane, "edit_table")
    assert w.api.comfort_save({"font_size": DEFAULT_FONT_SIZE + 1})["ok"] is True  # 人が、画面の側で先に変えた
    run_table(w, pane, table)
    again = w.wait_ask(pane, "edit_table", 2)
    assert "変わりました" in again["note"] and again["rows"][0]["lines"][0]["before"] == str(DEFAULT_FONT_SIZE + 1)
    assert comfort_of(w).font_size == DEFAULT_FONT_SIZE + 1 and action_rows(w) == []  # 確認し直すまで、書かない
    run_table(w, pane, again)
    w.finished(pane)
    assert comfort_of(w).font_size == DEFAULT_FONT_SIZE + 4


def test_cancelling_the_table_changes_nothing_and_writes_no_audit_record(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("set_display", color_scheme="light"))
    w.start(pane, "明るい配色にして")
    table = w.wait_ask(pane, "edit_table")
    assert w.answer(pane, table, table["cancel_value"])["ok"] is True
    w.finished(pane)
    assert comfort_of(w).color_scheme.value == "dark" and action_rows(w) == [] and settings_events(w, pane) == []


def test_the_table_answer_is_checked_for_shape_and_rows(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("set_display", color_scheme="light"))
    w.start(pane, "明るい配色にして")
    table = w.wait_ask(pane, "edit_table")
    for bad in ({"action": "run", "rows": [5], "dest": None}, {"action": "run", "rows": [], "dest": None}, {"action": "run", "rows": [0]},
                {"action": "other", "rows": [0], "dest": None}, "run"):
        assert w.answer(pane, table, bad)["ok"] is False
    assert comfort_of(w).color_scheme.value == "dark"
    w.answer(pane, table, table["cancel_value"])
    w.finished(pane)


def test_a_run_that_cannot_be_audited_does_not_save(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("set_display", color_scheme="light"))
    w.start(pane, "明るい配色にして")
    table = w.wait_ask(pane, "edit_table")
    w.audit_file.parent.mkdir(parents=True, exist_ok=True)
    w.audit_file.unlink(missing_ok=True)
    w.audit_file.mkdir()  # 監査ログに書けない（ファイルの場所がフォルダ）
    try:
        run_table(w, pane, table)
        w.finished(pane)
    finally:
        w.audit_file.rmdir()
    assert comfort_of(w).color_scheme.value == "dark" and settings_events(w, pane) == []
    assert any("監査ログ" in line for line in w.lines(pane))


# ---------------------------------------------------------------- 画面を開く案内

def screen_events(w: RegWorld, pane: int) -> list[dict]:
    return [e for e in w.rig.screen.of("ai_app_do") if e.get("op") == "open_screen" and e.get("origin") == pane]


def test_a_screen_request_opens_the_screen_and_tells_the_place_in_the_codes_words_and_changes_nothing(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("open_screen", screen="api_key"))
    w.start(pane, "API キーを入れたい")
    w.finished(pane)
    events = screen_events(w, pane)
    assert len(events) == 1 and events[0]["target"] == "ai"
    assert any("OS の認証情報ストアに保存" in line and "AI は API キーを見ず" in line for line in w.lines(pane))
    rows = action_rows(w)  # 画面を開く案内も、操作の名前と画面の名前だけを監査ログに残す（値は何も変えない）
    assert [(r["op"], r["category"], r["target"]) for r in rows] == [("open_screen", "D", "screen=api_key")] and comfort_of(w).font_size == DEFAULT_FONT_SIZE


def test_the_folder_settings_screen_opens_for_a_listed_folder_and_only_guides_for_an_unknown_one(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("open_screen", screen="folder_settings", folder=FOLDER_TOKYO_HQ))
    w.start(pane, "東京/本社 でこの LLM を使えるようにして")
    w.finished(pane)
    assert screen_events(w, pane)[0]["folder"] == "東京/本社" and screen_events(w, pane)[0]["target"] == "folder"
    ask_for(w, act("open_screen", screen="folder_settings", folder_name="存在しない"))
    w.start(pane, "存在しない フォルダで LLM を使えるようにして")
    w.finished(pane, 2)
    second = screen_events(w, pane)[1]
    assert second["target"] == "none" and "folder" not in second
    assert any("決められなかった" in line for line in w.lines(pane))


def test_the_screens_without_a_target_only_guide(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("open_screen", screen="approval_mode"))
    w.start(pane, "承認モードを変えたい")
    w.finished(pane)
    assert screen_events(w, pane)[0]["target"] == "ai_stage" and any("承認モード" in line for line in w.lines(pane))
    assert [r["target"] for r in action_rows(w)] == ["screen=approval_mode"]
