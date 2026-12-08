"""AI の欄から頼む、機器の編集・複製・移動・削除とフォルダの操作（REQ-98）：確かめの表・［実行］・監査ログの印・元に戻す。LLM は偽、機器へは触れない。

機器・フォルダの番号は、AI に渡した一覧の番号（機器：1 fw-osaka-01・2 ap-tokyo-01・3 core-sw01・4 core-sw02。フォルダ：1 大阪・2 東京・3 東京/支社・4 東京/本社）。
アドレスは 192.0.2.0/24・198.51.100.0/24・203.0.113.0/24 だけ。
"""

from __future__ import annotations

import pytest

from tests.gui.register_support import RegWorld, act, reply

FW, AP, SW1, SW2 = 1, 2, 3, 4
OSAKA, TOKYO, BRANCH, HQ = 1, 2, 3, 4


@pytest.fixture
def world(tmp_path):
    made: list[RegWorld] = []

    def make(**options):
        item = RegWorld(tmp_path / f"w{len(made)}", **options)
        made.append(item)
        return item

    yield make
    for item in made:
        item.close()


def ask_for(w: RegWorld, *actions: dict) -> None:
    w.brain.respond["app_action"] = lambda prompt: reply("actions", list(actions))


def host_of(w: RegWorld, name: str) -> str | None:
    device = w.device_list().find_device(name)
    return device.host if device is not None else None


def folder_of(w: RegWorld, name: str) -> tuple[str, ...] | None:
    device = w.device_list().find_device(name)
    return tuple(device.folder) if device is not None else None


def actions_in_audit(w: RegWorld) -> list[dict]:
    return [row for row in w.audit_rows() if row.get("kind") == "ai_app_action"]


def changed(w: RegWorld, gen: int) -> list[dict]:
    return [e for e in w.rig.screen.of("ai_app_changed") if e.get("gen") == gen]


# ---------------------------------------------------------------- 編集：表に今 → 新を出し、［実行］まで何も書かない


def test_editing_a_host_shows_the_table_and_writes_only_after_the_run_button(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("edit_device", devices=[AP], count="one", host="192.0.2.77"))
    assert w.start(pane, "ap-tokyo-01 のホストを 192.0.2.77 に変えて")["ok"] is True
    table = w.wait_ask(pane, "edit_table")
    assert [(row["title"].split("（")[0], [(x["label"], x["before"], x["after"]) for x in row["lines"]]) for row in table["rows"]] == [("ap-tokyo-01", [("ホスト", "192.0.2.21", "192.0.2.77")])]
    assert table["rows"][0]["checked"] is True and table["problem"] == "" and "ホスト" in table["run_label"]
    assert host_of(w, "ap-tokyo-01") == "192.0.2.21"  # ［実行］を押すまで、何も書かない
    assert actions_in_audit(w) == []  # 「行う前」の記録も、押すまで書かない
    assert w.answer(pane, table, "approve")["ok"] is False  # 承認の答えは使えない
    assert w.answer(pane, table, {"action": "run", "rows": [0], "dest": None})["ok"] is True
    w.finished(pane)
    assert host_of(w, "ap-tokyo-01") == "192.0.2.77"
    rows = actions_in_audit(w)
    assert [r["phase"] for r in rows] == ["before"] and rows[0]["op"] == "edit_device" and rows[0]["devices"] == ["ap-tokyo-01"]
    done = changed(w, pane)
    assert len(done) == 1 and done[0]["undo_available"] is True and any("192.0.2.21" in line and "192.0.2.77" in line for line in done[0]["lines"])


def test_a_device_that_already_has_the_new_value_is_left_unchecked_so_the_run_button_works_at_once(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("edit_device", devices=[SW1, AP], count="many", port=22))
    w.start(pane, "core-sw01 と ap-tokyo-01 のポートを 22 にして")
    table = w.wait_ask(pane, "edit_table")
    by_title = {row["title"].split("（")[0]: row for row in table["rows"]}
    assert w.device_list().find_device("core-sw01").port == 22  # もともと 22：変わる所が無い
    assert by_title["core-sw01"]["error"] != "" and by_title["core-sw01"]["checked"] is False and by_title["core-sw01"]["selectable"] is False
    assert by_title["ap-tokyo-01"]["checked"] is True and by_title["ap-tokyo-01"]["error"] == ""
    assert table["problem"] == "" and "1 台" in table["run_label"]  # 人がチェックを付け直さなくても、そのまま押せる
    assert w.answer(pane, table, {"action": "run", "rows": [by_title["ap-tokyo-01"]["index"]], "dest": None})["ok"] is True
    w.finished(pane)
    assert w.device_list().find_device("ap-tokyo-01").port == 22 and len(w.asks(pane, "edit_table")) == 1


def test_the_run_with_a_row_that_cannot_run_shows_the_table_again_with_the_real_reason_not_the_changed_list_message(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("edit_device", devices=[SW1, AP], count="many", port=22))
    w.start(pane, "core-sw01 と ap-tokyo-01 のポートを 22 にして")
    table = w.wait_ask(pane, "edit_table")
    index = {row["title"].split("（")[0]: row["index"] for row in table["rows"]}
    w.answer(pane, table, {"action": "run", "rows": sorted(index.values()), "dest": None})  # 画面の守りを通らない答え：行えない行も選ぶ
    again = w.wait_ask(pane, "edit_table", 2)
    assert "変わりました" not in again["note"] and "行えない" in again["note"]  # 機器一覧は変わっていないので、その文は出さない
    assert sorted(row["index"] for row in again["rows"] if row["checked"]) == [index["ap-tokyo-01"]] and again["problem"] != ""  # 行えない行は外れて出て、理由が付く
    assert w.device_list().find_device("ap-tokyo-01").port == 2222
    w.answer(pane, again, again["cancel_value"])
    w.finished(pane)


def test_a_new_value_that_is_not_in_the_request_is_refused_without_a_table(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("edit_device", devices=[AP], count="one", host="192.0.2.99"))
    w.start(pane, "ap-tokyo-01 のホストを変えて")
    w.finished(pane)
    assert w.asks(pane, "edit_table") == []
    assert any("依頼の文" in line for line in w.lines(pane))
    assert host_of(w, "ap-tokyo-01") == "192.0.2.21" and actions_in_audit(w) == []


def test_cancelling_the_table_changes_nothing_and_writes_no_before_record(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("edit_device", devices=[AP], count="one", host="192.0.2.77"))
    w.start(pane, "ap-tokyo-01 のホストを 192.0.2.77 に変えて")
    table = w.wait_ask(pane, "edit_table")
    assert w.answer(pane, table, table["cancel_value"])["ok"] is True
    w.finished(pane)
    assert host_of(w, "ap-tokyo-01") == "192.0.2.21" and actions_in_audit(w) == []
    assert w.api.ai_app_undo(pane)["ok"] is False  # 何も変えていない：戻せるものは無い


def test_the_table_answer_is_checked_for_shape_and_rows(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("edit_device", devices=[AP], count="one", host="192.0.2.77"))
    w.start(pane, "ap-tokyo-01 のホストを 192.0.2.77 に変えて")
    table = w.wait_ask(pane, "edit_table")
    for bad in ({"action": "run", "rows": [5], "dest": None}, {"action": "run", "rows": [], "dest": None}, {"action": "run", "rows": [0], "dest": 3},
                {"action": "run", "rows": [True], "dest": None}, {"action": "run", "rows": [0]}, {"action": "run", "rows": [0], "dest": None, "extra": 1},
                {"action": "other", "rows": [0], "dest": None}, "run"):
        assert w.answer(pane, table, bad)["ok"] is False
    assert host_of(w, "ap-tokyo-01") == "192.0.2.21"
    w.answer(pane, table, table["cancel_value"])
    w.finished(pane)


# ---------------------------------------------------------------- 元に戻す


def test_undo_shows_a_card_with_the_changes_and_restores_the_old_value_only_after_the_press(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("edit_device", devices=[AP], count="one", host="192.0.2.77"))
    w.start(pane, "ap-tokyo-01 のホストを 192.0.2.77 に変えて")
    table = w.wait_ask(pane, "edit_table")
    w.answer(pane, table, {"action": "run", "rows": [0], "dest": None})
    w.finished(pane)
    assert w.api.ai_app_undo(pane)["ok"] is True
    card = w.wait_ask(pane, "undo_confirm")
    assert any("192.0.2.77" in line and "192.0.2.21" in line for line in card["lines"])
    assert host_of(w, "ap-tokyo-01") == "192.0.2.77"  # 押すまで、戻さない
    assert w.answer(pane, card, card["undo_value"])["ok"] is True
    w.finished(pane, 2)
    assert host_of(w, "ap-tokyo-01") == "192.0.2.21"
    undo = [r for r in actions_in_audit(w) if r["op"] == "undo_registration"]
    assert [r["phase"] for r in undo] == ["undo_before"]
    second = w.api.ai_app_undo(pane)
    assert second["ok"] is False and second["code"] == "no_registration"  # 戻せるのは1回だけ


def test_a_value_changed_by_a_person_after_the_ai_change_is_not_undone(world):
    from dataclasses import replace

    from commandpilot.settings.devices.store import save_devices

    w = world()
    pane = w.pane()
    ask_for(w, act("edit_device", devices=[AP], count="one", host="192.0.2.77"))
    w.start(pane, "ap-tokyo-01 のホストを 192.0.2.77 に変えて")
    w.answer(pane, w.wait_ask(pane, "edit_table"), {"action": "run", "rows": [0], "dest": None})
    w.finished(pane)
    current = w.device_list()
    save_devices(w.devices_file, replace(current, devices=tuple(replace(d, host="192.0.2.88") if d.name == "ap-tokyo-01" else d for d in current.devices)))
    w.api.ai_app_undo(pane)
    w.finished(pane, 2)
    assert w.asks(pane, "undo_confirm") == []  # 戻す物が1つも無い：カードは出さない
    assert any("戻す物がありません" in line for line in w.lines(pane)) and any("ap-tokyo-01" in line for line in w.lines(pane))  # 人が直した所は、理由つきで残す
    assert host_of(w, "ap-tokyo-01") == "192.0.2.88"
    assert w.api.ai_app_undo(pane)["ok"] is False  # 戻す物が無かったので、戻せる変更も消えた


# ---------------------------------------------------------------- 複製・移動・削除


def test_duplicating_a_device_adds_one_and_the_undo_removes_it(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("duplicate_device", devices=[AP], new_name="ap-tokyo-02", host="192.0.2.22"))
    w.start(pane, "ap-tokyo-01 を複製して ap-tokyo-02 にして。ホストは 192.0.2.22")
    table = w.wait_ask(pane, "edit_table")
    assert "ap-tokyo-02" in str(table["rows"]) and "192.0.2.22" in str(table["rows"])
    assert "ap-tokyo-02" not in w.device_names()
    w.answer(pane, table, {"action": "run", "rows": [0], "dest": None})
    w.finished(pane)
    copy = w.device_list().find_device("ap-tokyo-02")
    assert copy is not None and copy.host == "192.0.2.22" and tuple(copy.folder) == ("東京", "支社") and copy.port == 2222
    w.api.ai_app_undo(pane)
    card = w.wait_ask(pane, "undo_confirm")
    w.answer(pane, card, card["undo_value"])
    w.finished(pane, 2)
    assert "ap-tokyo-02" not in w.device_names() and "ap-tokyo-01" in w.device_names()


def test_moving_devices_asks_nothing_until_the_table_and_the_checks_decide_which_move(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("move_devices", devices=[SW1, SW2], count="many", folder=OSAKA))
    w.start(pane, "core-sw01 と core-sw02 を大阪に移して")
    table = w.wait_ask(pane, "edit_table")
    assert [row["title"].split("（")[0] for row in table["rows"]] == ["core-sw01", "core-sw02"] and table["dests"] == ["大阪"] and table["dest_chosen"] == 0
    assert folder_of(w, "core-sw01") == ("東京", "本社")
    first = w.answer(pane, table, {"action": "select", "rows": [0], "dest": 0})  # 1台だけに絞る：本体が表を作り直して出し直す
    assert first["ok"] is True
    again = w.wait_ask(pane, "edit_table", 2)
    assert [row["checked"] for row in again["rows"]] == [True, False] and "1 台" in again["run_label"]
    assert again["confirm_note"] != ""  # 機器を移すときは、いつも保護された設定の確認の窓が出る
    w.answer(pane, again, {"action": "run", "rows": [0], "dest": 0})
    w.finished(pane)
    confirm = [e for e in w.rig.screen.of("ai_app_protected_confirm") if e.get("gen") == pane]
    assert len(confirm) == 1 and [m["device"] for m in confirm[0]["result"]["moves"]] == ["core-sw01"]
    assert folder_of(w, "core-sw01") == ("東京", "本社")  # 確認の窓で押すまで、何も書かない
    assert w.api.protected_apply(confirm[0]["result"]["token"])["ok"] is True
    assert folder_of(w, "core-sw01") == ("大阪",) and folder_of(w, "core-sw02") == ("東京", "本社")
    moved = [r for r in w.audit_rows() if r.get("kind") == "protected_setting_changed" and r.get("place") == "device:core-sw01" and r.get("after") == "大阪"]
    assert len(moved) == 1 and moved[0].get("requested_by") == "ai"  # 監査ログの記録に、AI からの印が付く
    # 確認の窓で書けたあとは、戻せる（戻すときも確認の窓。押さなければ戻らない）
    assert w.api.ai_app_undo(pane)["ok"] is True
    card = w.wait_ask(pane, "undo_confirm")
    w.answer(pane, card, card["undo_value"])
    w.finished(pane, 2)
    back = [e for e in w.rig.screen.of("ai_app_protected_confirm") if e.get("gen") == pane]
    assert len(back) == 2 and folder_of(w, "core-sw01") == ("大阪",)
    assert w.api.protected_apply(back[1]["result"]["token"])["ok"] is True
    assert folder_of(w, "core-sw01") == ("東京", "本社")


def test_deleting_a_device_keeps_the_credentials_and_the_undo_brings_it_back(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("delete_devices", devices=[FW], count="one"))
    w.start(pane, "fw-osaka-01 を消して")
    table = w.wait_ask(pane, "edit_table")
    assert table["rows"][0]["title"].startswith("fw-osaka-01")
    w.answer(pane, table, {"action": "run", "rows": [0], "dest": None})
    w.finished(pane)
    assert "fw-osaka-01" not in w.device_names()
    w.api.ai_app_undo(pane)
    card = w.wait_ask(pane, "undo_confirm")
    w.answer(pane, card, card["undo_value"])
    w.finished(pane, 2)
    back = w.device_list().find_device("fw-osaka-01")
    assert back is not None and back.host == "198.51.100.31" and tuple(back.folder) == ("大阪",) and back.username == "fw-user"


def test_a_deleted_device_comes_back_with_its_values_and_the_same_password_still_works(world, memory_keyring):
    """機器を AI 経由で消して戻しても、保管庫（偽の keyring）のパスワードと credentials ファイルは、消す前のまま（AI は保管庫・認証情報に触らない）。"""
    from dataclasses import replace

    from commandpilot.settings.devices.store import save_devices

    password, name, service = "Fake-Cred-Pass-1", "本社コア用", "CommandPilot-dev"  # 架空
    w = world()
    pane = w.pane()
    added = w.api.credentials_add({"name": name, "username": "fw-user", "auth": "password", "key_file": "", "secret": password, "enable": ""})
    assert added["ok"] is True, added
    current = w.device_list()
    save_devices(w.devices_file, replace(current, devices=tuple(replace(d, credential=name) if d.name == "fw-osaka-01" else d for d in current.devices)))
    key = (service, f"cred/{name}/login")
    assert memory_keyring.items.get(key) == password
    keyring_before = dict(memory_keyring.items)
    credentials_file = w.ai.root / "credentials.json"
    credentials_before = credentials_file.read_bytes() if credentials_file.exists() else None
    ask_for(w, act("delete_devices", devices=[FW], count="one"))
    w.start(pane, "fw-osaka-01 を消して")
    w.answer(pane, w.wait_ask(pane, "edit_table"), {"action": "run", "rows": [0], "dest": None})
    w.finished(pane)
    assert "fw-osaka-01" not in w.device_names()
    assert memory_keyring.items == keyring_before  # 消しても、保管庫のパスワードは消えない
    w.api.ai_app_undo(pane)
    card = w.wait_ask(pane, "undo_confirm")
    w.answer(pane, card, card["undo_value"])
    w.finished(pane, 2)
    back = w.device_list().find_device("fw-osaka-01")
    assert back is not None and back.credential == name and back.username == "fw-user" and back.host == "198.51.100.31" and tuple(back.folder) == ("大阪",)
    assert memory_keyring.items == keyring_before and memory_keyring.items.get(key) == password  # 戻した機器は、同じパスワードで使える
    assert (credentials_file.read_bytes() if credentials_file.exists() else None) == credentials_before  # 認証情報のファイルも変わらない
    assert any(item["name"] == name for item in w.api.credentials_list()["credentials"])
    assert w.api.ai_app_undo(pane)["ok"] is False  # 戻した後に、もう一度は戻せない


# ---------------------------------------------------------------- フォルダ


def test_moving_a_folder_goes_through_the_table_the_window_and_the_undo_and_the_record_has_the_ai_mark(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("move_folder", folder=BRANCH, to_folder=OSAKA))
    w.start(pane, "東京/支社 フォルダを 大阪 の中へ移して")
    table = w.wait_ask(pane, "edit_table")
    assert table["dests"] == ["大阪"] and table["dest_chosen"] == 0 and table["exclusive"] is True
    assert any("東京/支社" in str(row) and "大阪/支社" in str(row) for row in table["rows"])  # 前と後の道
    assert w.device_list().folder(("東京", "支社")) is not None
    w.answer(pane, table, {"action": "run", "rows": [0], "dest": 0})
    w.finished(pane)
    confirm = [e for e in w.rig.screen.of("ai_app_protected_confirm") if e.get("gen") == pane]
    assert len(confirm) == 1 and confirm[0]["result"]["folder_moves"]  # フォルダの移動も、確認の窓を通る
    assert w.device_list().folder(("東京", "支社")) is not None and w.device_list().folder(("大阪", "支社")) is None  # 窓で押すまで、何も書かない
    assert w.api.protected_apply(confirm[0]["result"]["token"])["ok"] is True
    assert w.device_list().folder(("東京", "支社")) is None and w.device_list().folder(("大阪", "支社")) is not None
    assert folder_of(w, "ap-tokyo-01") == ("大阪", "支社")
    moved = [r for r in w.audit_rows() if r.get("kind") == "folder_moved" and r.get("old_path") == "東京/支社" and r.get("new_path") == "大阪/支社"]
    assert len(moved) == 1 and moved[0].get("requested_by") == "ai"  # 監査ログの記録に、AI からの印が付く
    assert [r["phase"] for r in actions_in_audit(w)] == ["before"]
    # 戻す：戻す物を見せるカード → 押すと、確認の窓（押さなければ戻らない）
    assert w.api.ai_app_undo(pane)["ok"] is True
    card = w.wait_ask(pane, "undo_confirm")
    assert any("大阪/支社" in line and "東京" in line for line in card["lines"])
    w.answer(pane, card, card["undo_value"])
    w.finished(pane, 2)
    back = [e for e in w.rig.screen.of("ai_app_protected_confirm") if e.get("gen") == pane]
    assert len(back) == 2 and w.device_list().folder(("大阪", "支社")) is not None
    assert w.api.protected_apply(back[1]["result"]["token"])["ok"] is True
    assert w.device_list().folder(("東京", "支社")) is not None and w.device_list().folder(("大阪", "支社")) is None
    assert folder_of(w, "ap-tokyo-01") == ("東京", "支社")
    moved_back = [r for r in w.audit_rows() if r.get("kind") == "folder_moved" and r.get("old_path") == "大阪/支社"]
    assert len(moved_back) == 1 and moved_back[0].get("requested_by") == "ai"


def test_deleting_a_folder_with_devices_says_everything_that_vanishes_and_the_undo_restores_it_all(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("delete_folder", folder=BRANCH))
    w.start(pane, "東京/支社 フォルダを消して")
    table = w.wait_ask(pane, "edit_table")
    assert table["whole_delete"] is True and "中身ごと" in table["run_label"]
    assert any("ap-tokyo-01" in text for row in table["rows"] for text in row["details"])
    assert w.device_list().folder(("東京", "支社")) is not None
    w.answer(pane, table, {"action": "run", "rows": [0], "dest": None})
    w.finished(pane)
    assert w.device_list().folder(("東京", "支社")) is None and "ap-tokyo-01" not in w.device_names()
    w.api.ai_app_undo(pane)
    card = w.wait_ask(pane, "undo_confirm")
    assert card["lines"]
    w.answer(pane, card, card["undo_value"])
    w.finished(pane, 2)
    assert w.device_list().folder(("東京", "支社")) is not None
    back = w.device_list().find_device("ap-tokyo-01")
    assert back is not None and tuple(back.folder) == ("東京", "支社") and back.host == "192.0.2.21" and back.port == 2222


def test_renaming_and_adding_and_moving_a_folder(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("add_folder", folder=TOKYO, new_name="別館"))
    w.start(pane, "東京の下に別館フォルダを作って")
    table = w.wait_ask(pane, "edit_table")
    assert w.device_list().folder(("東京", "別館")) is None
    w.answer(pane, table, {"action": "run", "rows": [0], "dest": table["dest_chosen"]})
    w.finished(pane)
    assert w.device_list().folder(("東京", "別館")) is not None
    ask_for(w, act("rename_folder", folder=OSAKA, new_name="関西"))
    w.start(pane, "大阪フォルダの名前を関西にして")
    table = w.wait_ask(pane, "edit_table", 2)
    w.answer(pane, table, {"action": "run", "rows": [0], "dest": None})
    w.finished(pane, 2)
    after_rename = w.device_list()
    assert after_rename.folder(("関西",)) is not None and after_rename.folder(("大阪",)) is None and folder_of(w, "fw-osaka-01") == ("関西",)
    renamed_lines = changed(w, pane)[-1]["lines"]  # 変わらない「中の機器」の行は、矢印を出さない（2026-12-08：「中の機器 1 台 →」と出ていた）
    assert any(line.endswith("中の機器 1 台") for line in renamed_lines) and not any(line.rstrip().endswith("→") for line in renamed_lines)
    # 名前の変更は、保護された設定の確認の窓を出さない（設定の置き場所の名前が変わるだけ）か、出ても押すまで書かない
    assert w.device_list().folder(("東京", "別館")) is not None


def test_deleting_a_folder_that_has_protected_settings_needs_the_confirmation_window_and_the_undo_restores_the_settings(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("delete_folder", folder=TOKYO))
    w.start(pane, "東京フォルダを消して")
    table = w.wait_ask(pane, "edit_table")
    assert table["whole_delete"] is True and table["confirm_note"] != ""
    assert any("中身ごと消えます" in str(row) for row in table["rows"])
    w.answer(pane, table, {"action": "run", "rows": [0], "dest": None})
    w.finished(pane)
    confirm = [e for e in w.rig.screen.of("ai_app_protected_confirm") if e.get("gen") == pane]
    assert len(confirm) == 1 and confirm[0]["result"]["folder_settings"]  # 消える保護された設定が、確認の窓に出る
    assert w.device_list().folder(("東京",)) is not None  # 押すまで、何も書かない
    assert w.api.protected_apply(confirm[0]["result"]["token"])["ok"] is True
    assert w.device_list().folder(("東京",)) is None and {"core-sw01", "core-sw02", "ap-tokyo-01"}.isdisjoint(w.device_names())
    assert w.api.ai_app_undo(pane)["ok"] is True
    card = w.wait_ask(pane, "undo_confirm")
    w.answer(pane, card, card["undo_value"])
    w.finished(pane, 2)
    back = [e for e in w.rig.screen.of("ai_app_protected_confirm") if e.get("gen") == pane]
    assert len(back) == 2 and back[1]["result"]["folder_settings"]  # 戻すときも確認の窓。押さなければ戻らない
    assert w.device_list().folder(("東京",)) is None
    assert w.api.protected_apply(back[1]["result"]["token"])["ok"] is True
    restored = w.device_list().folder(("東京",))
    assert restored is not None and tuple(restored.llm_profiles.profile_ids) == ("default",)
    assert folder_of(w, "core-sw01") == ("東京", "本社")


def test_a_folder_name_that_is_not_in_the_request_is_not_created(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("add_folder", folder=TOKYO, new_name="勝手な名前"))
    w.start(pane, "東京の下にフォルダを作って")
    w.finished(pane)
    assert w.asks(pane, "edit_table") == [] and w.device_list().folder(("東京", "勝手な名前")) is None


# ---------------------------------------------------------------- 守り


def test_the_list_changing_between_the_table_and_the_run_makes_the_table_come_again(world):
    from dataclasses import replace

    from commandpilot.settings.devices.store import save_devices

    w = world()
    pane = w.pane()
    ask_for(w, act("edit_device", devices=[AP], count="one", host="192.0.2.77"))
    w.start(pane, "ap-tokyo-01 のホストを 192.0.2.77 に変えて")
    table = w.wait_ask(pane, "edit_table")
    current = w.device_list()
    save_devices(w.devices_file, replace(current, devices=tuple(replace(d, username="other-user") if d.name == "core-sw01" else d for d in current.devices)))
    w.answer(pane, table, {"action": "run", "rows": [0], "dest": None})
    again = w.wait_ask(pane, "edit_table", 2)
    assert host_of(w, "ap-tokyo-01") == "192.0.2.21" and "変わりました" in again["note"]
    w.answer(pane, again, again["cancel_value"])
    w.finished(pane)


def test_the_ai_never_gets_a_way_to_write_before_the_human_presses_and_secrets_are_not_changed(world):
    w = world()
    pane = w.pane()
    w.brain.respond["app_action"] = lambda prompt: reply("cannot", reason="パスワードは変えられません")
    w.start(pane, "ap-tokyo-01 のパスワードを変えて")
    w.finished(pane)
    assert w.asks(pane, "edit_table") == [] and actions_in_audit(w) == []


def test_two_list_changes_in_one_request_are_refused_and_nothing_is_shown(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("delete_devices", devices=[FW], count="one"), act("duplicate_device", devices=[AP], new_name="ap-tokyo-03"))
    w.start(pane, "fw-osaka-01 を消して、ap-tokyo-01 を複製して ap-tokyo-03 にして")
    w.finished(pane)
    assert w.asks(pane, "edit_table") == [] and any("1回に1つ" in line for line in w.lines(pane))
    assert "fw-osaka-01" in w.device_names() and "ap-tokyo-03" not in w.device_names() and actions_in_audit(w) == []


def test_undo_by_words_after_an_edit_shows_the_same_undo_card(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("edit_device", devices=[AP], count="one", host="192.0.2.77"))
    w.start(pane, "ap-tokyo-01 のホストを 192.0.2.77 に変えて")
    w.answer(pane, w.wait_ask(pane, "edit_table"), {"action": "run", "rows": [0], "dest": None})
    w.finished(pane)
    ask_for(w, act("undo_registration"))
    w.start(pane, "さっきの変更を戻して")
    card = w.wait_ask(pane, "undo_confirm")
    assert card["lines"] and host_of(w, "ap-tokyo-01") == "192.0.2.77"
    w.answer(pane, card, card["undo_value"])
    w.finished(pane, 2)
    assert host_of(w, "ap-tokyo-01") == "192.0.2.21"


# ---------------------------------------------------------------- 許可していないフォルダ・決まりが変わる移動


def test_devices_and_folders_that_do_not_allow_the_profile_are_not_in_what_is_sent_but_the_request_words_find_them_locally(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("move_devices", devices=[], count="one", folder=TOKYO))
    w.start(pane, "lab-sw01 を東京に移して")
    table = w.wait_ask(pane, "edit_table")
    sent = "\n".join(w.ai.client.prompts)
    # 許可していないフォルダ（検証）の機器・フォルダは、LLM に送る文にない（機器名は、利用者が依頼の文に書いた1か所だけ）
    assert sent.count("lab-sw01") == 1 and "192.0.2.91" not in sent and "lab-user" not in sent and "検証" not in sent
    assert [row["title"].split("（")[0] for row in table["rows"]] == ["lab-sw01"]  # 依頼の文に機器名があるので、手元で見つけて表に出す
    assert any("lab-sw01" in note for note in table["notes"])
    assert table["rows"][0]["mark"] != "" and table["confirm_note"] != ""  # 許可の決まりが実際に変わる行には印を付け、確認の窓が出ると知らせる
    w.answer(pane, table, table["cancel_value"])
    w.finished(pane)
    assert folder_of(w, "lab-sw01") == ("検証",)


def test_moving_to_a_folder_that_changes_the_rules_needs_the_window_and_not_pressing_it_changes_nothing(world):
    w = world()
    pane = w.pane()
    ask_for(w, act("move_devices", devices=[], count="one", folder=TOKYO))
    w.start(pane, "lab-sw01 を東京に移して")
    table = w.wait_ask(pane, "edit_table")
    w.answer(pane, table, {"action": "run", "rows": [0], "dest": table["dest_chosen"]})
    w.finished(pane)
    confirm = [e for e in w.rig.screen.of("ai_app_protected_confirm") if e.get("gen") == pane]
    assert len(confirm) == 1 and confirm[0]["result"]["lowerings"]  # 安全の決まりが減る移動：確認の窓の知らせ
    assert folder_of(w, "lab-sw01") == ("検証",)  # 窓で押さなければ、何も変わらない
    assert w.api.ai_app_undo(pane)["ok"] is False  # 書けていないので、戻せる変更も無い
    rows = actions_in_audit(w)
    assert [r["phase"] for r in rows] == ["before"]


# ---------------------------------------------------------------- つないでいる機器


def test_renaming_a_connected_device_tells_that_tab_and_does_not_cut_the_connection(world):
    w = world()
    gen = w.connect("core-sw01")
    ask_for(w, act("edit_device", devices=[SW1], count="one", new_name="core-sw09"))
    assert w.api.ai_start(gen, "機器一覧の core-sw01 の名前を core-sw09 に変えて", "default")["ok"] is True
    table = w.wait_ask(gen, "edit_table")
    w.answer(gen, table, {"action": "run", "rows": [0], "dest": None})
    w.finished(gen)
    assert w.device_list().find_device("core-sw09") is not None and w.device_list().find_device("core-sw01") is None
    notices = [e for e in w.rig.screen.of("notice") if e.get("gen") == gen and e.get("code") == "device_edited"]
    assert notices and notices[0].get("renamed_to") == "core-sw09"
    assert not [e for e in w.rig.screen.of("closed") if e.get("gen") == gen]
    assert any("切断されません" in line for line in w.lines(gen))
