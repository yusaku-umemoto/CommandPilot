"""画面の口で確かめる、機器一覧の編集（REQ-28）：機器を足す・直す・消す・複製、フォルダを足す・名前を変える・消す。

画面の操作は口の関数を直接呼んで確かめる（窓を開くテストは ``ui`` の印。tests/gui/test_window_ui.py）。偽のサーバーは 127.0.0.1。値はすべて架空。
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from commandpilot.gui.bridge import DEVICE_EDITED_NOTICE, DEVICE_REMOVED_NOTICE
from commandpilot.safety.protected import change
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import Device, DeviceList, Folder, LoginPrompts
from commandpilot.settings.devices.store import load_devices, save_devices
from commandpilot.settings.registered.model import RegisteredCommand
from tests.gui.helpers import Rig, audit_file_of, confirm_file_values, wait_for
from tests.terminal.test_session_open import FakeTelnetServer


def make(name: str, folder: tuple[str, ...] = ("検証",), host: str = "192.0.2.10", port: int = 22, **kw) -> Device:
    base = dict(username="admin", encoding="utf-8", hostname=None, kind="ssh")
    base.update(kw)
    return Device(name=name, host=host, port=port, folder=folder, **base)


def fields(**changes) -> dict:
    base = {"name": "new1", "host": "192.0.2.50", "kind": "ssh", "port": "22", "username": "admin", "encoding": "utf-8",
            "hostname": "", "folder": "検証"}
    base.update(changes)
    return base


@pytest.fixture
def servers():
    made: list[FakeTelnetServer] = []

    def build() -> FakeTelnetServer:
        server = FakeTelnetServer(b"", False)
        made.append(server)
        return server

    yield build
    for server in made:
        server.close()


@pytest.fixture
def rig(tmp_path: Path):
    made: list[Rig] = []

    def build(devices: list[Device] | None = None, **options) -> Rig:
        folders = [Folder("検証", children=[Folder("下")]), Folder("別")]
        path = tmp_path / "settings" / "devices.json"
        save_devices(path, DeviceList(roots=folders, devices=devices if devices is not None
                                      else [make("sw-a", host="192.0.2.11"), make("sw-b", ("別",), host="192.0.2.12")]))
        confirm_file_values(tmp_path, devices_file=path)  # 画面で確かめた記録（手での書き換えにならない）
        r = Rig(tmp_path, devices_file=path, **options)
        made.append(r)
        return r

    yield build
    for r in made:
        r.close()


def devices_of(r: Rig) -> DeviceList:
    return load_devices(r.api._devices_file)


def state(tmp_path: Path) -> tuple[bytes, bytes]:
    return (tmp_path / "settings" / "devices.json").read_bytes(), audit_file_of(tmp_path).read_bytes()


# ---- 足す・直す・消す ----


def test_adding_editing_and_removing_a_device_reach_devices_json(rig, tmp_path):
    r = rig()
    added = r.api.device_save(None, fields())
    assert added["ok"] is True and added["applied"] is True and added["added"] == ["new1"]
    assert devices_of(r).find_device("new1").host == "192.0.2.50"
    edited = r.api.device_save("new1", fields(host="192.0.2.51", port="2200", hostname="new1.example.test"))
    assert edited["ok"] is True and edited["applied"] is True and edited["renamed"] == []
    found = devices_of(r).find_device("new1")
    assert (found.host, found.port, found.hostname) == ("192.0.2.51", 2200, "new1.example.test")
    listed = r.api.device_tree()
    assert [d["name"] for d in listed["folders"][0]["devices"]] == ["new1", "sw-a"]
    removed = r.api.device_remove("new1")
    assert removed["ok"] is True and removed["removed"] == ["new1"]
    assert devices_of(r).find_device("new1") is None and devices_of(r).find_device("sw-a") is not None


def test_a_wrong_value_gives_a_reason_for_each_field_and_not_one_byte_of_the_files_changes(rig, tmp_path):
    r = rig()
    before = state(tmp_path)
    result = r.api.device_save(None, fields(name="", host="", port="0", encoding="x", folder="どこか"))
    assert result["ok"] is False and result["code"] == "invalid_input"
    assert set(result["errors"]) == {"name", "host", "port", "encoding", "folder"}
    assert all(isinstance(text, str) and text for text in result["errors"].values())
    edit = r.api.device_save("sw-a", {"port": "99999", "jump_hosts": "a,,b"})
    assert set(edit["errors"]) == {"port", "jump_hosts"}
    assert state(tmp_path) == before
    taken = r.api.device_save(None, fields(name="SW-A"))
    assert "name" in taken["errors"] and state(tmp_path) == before
    assert r.api.device_save("nope", {"host": "192.0.2.1"})["code"] == "not_found" and state(tmp_path) == before
    bad_type = r.api.device_save(None, "x")  # type: ignore[arg-type]
    assert bad_type["code"] == "invalid_input" and state(tmp_path) == before


def test_a_login_prompt_that_matches_every_line_is_refused_by_field(rig, tmp_path):
    r = rig()
    before = state(tmp_path)
    result = r.api.device_save("sw-a", {"login_password": ".*"})
    assert result["errors"].keys() == {"login_password"} and state(tmp_path) == before


def test_a_device_used_as_a_jump_host_cannot_be_removed(rig, tmp_path):
    r = rig([make("bastion"), make("inner", jump_hosts=("bastion",))])
    before = state(tmp_path)
    result = r.api.device_remove("bastion")
    assert result["ok"] is False and result["code"] == "in_use" and result["used_by"] == ["inner"]
    assert "inner" in result["message"] and state(tmp_path) == before
    renamed = r.api.device_save("bastion", {"name": "gate"})
    assert renamed["ok"] is True and renamed["renamed"] == [["bastion", "gate"]]
    assert devices_of(r).find_device("inner").jump_hosts == ("gate",)


def test_a_duplicate_is_a_device_with_only_the_name_different(rig):
    r = rig([make("sw-a", host="192.0.2.11", key_file="~/k", keepalive=7, credential="lab", enter="LF")])
    result = r.api.device_duplicate("sw-a", "sw-a-copy")
    assert result["ok"] is True and result["added"] == ["sw-a-copy"]
    original, copy = devices_of(r).find_device("sw-a"), devices_of(r).find_device("sw-a-copy")
    assert copy == Device(**{**original.__dict__, "name": "sw-a-copy"})
    assert r.api.device_duplicate("sw-a", "SW-A")["errors"].keys() == {"name"}
    assert r.api.device_duplicate("nope", "x")["code"] == "not_found"


# ---- フォルダ ----


def test_folders_can_be_added_renamed_and_removed_and_a_folder_with_contents_cannot(rig, tmp_path):
    r = rig()
    assert r.api.folder_add("検証", "新しい")["folders_added"] == ["検証/新しい"]
    folder = devices_of(r).folder(("検証", "新しい"))
    assert folder is not None and folder.llm_profiles == model.PERMISSION_INHERIT
    assert folder.must_approve == dict.fromkeys(model.MUST_APPROVE_ITEMS, model.INHERIT) and folder.host_key_auto_accept == model.INHERIT
    assert r.api.folder_add("", "最上位")["ok"] is True
    before = state(tmp_path)
    refused = r.api.folder_remove("検証")
    assert refused["ok"] is False and refused["code"] == "not_empty" and (refused["devices"], refused["folders"]) == (1, 2)
    assert r.api.folder_add("検証", "新しい")["code"] == "duplicate" and r.api.folder_rename("検証/下", "新しい")["code"] == "duplicate"
    assert state(tmp_path)[0] == before[0]
    renamed = r.api.folder_rename("検証", "検証済み")
    assert renamed["ok"] is True and renamed["folders_renamed"][0] == ["検証", "検証済み"]
    assert devices_of(r).find_device("sw-a").folder == ("検証済み",) and devices_of(r).folder(("検証済み", "下")) is not None
    assert r.api.folder_remove("最上位")["ok"] is True and devices_of(r).folder(("最上位",)) is None
    assert r.api.folder_remove("最上位")["code"] == "not_found"
    assert r.api.folder_add("", " ")["code"] == "invalid_input" and r.api.folder_remove("a//b")["code"] == "invalid_input"


def test_removing_a_folder_reports_how_many_registered_commands_went_with_it(rig, tmp_path):
    r = rig()
    path = r.api._devices_file
    devices = load_devices(path)
    devices.folder(("検証", "下")).commands = (RegisteredCommand(name="c1", body="show version"),
                                              RegisteredCommand(name="c2", body="show clock"))  # type: ignore[union-attr]
    save_devices(path, devices)
    confirm_file_values(tmp_path, devices_file=path)
    tree = r.api.device_tree()
    child = tree["folders"][0]["children"][0]
    assert (child["path"], child["command_count"]) == ("検証/下", 2)
    result = r.api.folder_remove("検証/下")
    assert result["ok"] is True and result["commands_removed"] == 2


def test_a_new_folder_is_inherit_for_every_protected_setting_in_the_effective_values_too(rig):
    r = rig()
    r.api.folder_add("別", "支店")
    info = r.api.folder_settings("別/支店")
    assert info["ok"] is True and info["llm_profiles"]["own"] == "inherit" and info["host_key_auto_accept"]["own"] == "inherit"
    assert all(item["own"] == "inherit" for item in info["must_approve"])


# ---- 移す：確認の口 ----


def test_moving_a_device_returns_the_before_and_after_and_writes_only_when_the_confirm_is_applied(rig, tmp_path):
    r = rig()
    before = state(tmp_path)
    result = r.api.device_save("sw-a", fields(name="sw-a", host="192.0.2.11", folder="別"))
    assert result["ok"] is True and result["applied"] is False and result["confirm"] is True and result["token"]
    [move] = result["moves"]
    assert (move["device"], move["from"], move["to"]) == ("sw-a", "検証", "別")
    labels = [row["label"] for row in move["rows"]]
    assert labels[0] == "使用を許可する LLM プロファイル" and "承認必須「危険」" in labels and labels[6] == "SSH ホストキーの自動受け入れ" and labels[-1] == "RAG で検索する案件" and "AI 用シェルでユーザーのシェル設定を読み込む" in labels  # REQ-63 で3行（常に承認・環境変数・シェルの設定）が後ろに増え、REQ-75 で「RAG で検索する案件」が最後に増えた
    assert all({"before_text", "after_text", "changed", "lowered"} <= row.keys() for row in move["rows"])
    assert result["move_note"] and result["prompts"] == [] and result["lowerings"] == []
    assert state(tmp_path) == before and devices_of(r).find_device("sw-a").folder == ("検証",)  # 呼ばなければ移らない
    applied = r.api.protected_apply(result["token"])
    assert applied["ok"] is True and applied["applied"] is True and applied["moved"] == [
        {"device": "sw-a", "from": "検証", "to": "別"}]
    assert devices_of(r).find_device("sw-a").folder == ("別",)
    last = [line for line in audit_file_of(tmp_path).read_text("utf-8").splitlines()][-1]
    assert '"kind":"protected_setting_changed"' in last.replace(" ", "") and "device:sw-a" in last and '"after":"別"' in last.replace(" ", "")
    again = r.api.protected_apply(result["token"])  # 札は1回だけ使える
    assert again["ok"] is False and again["code"] == "plan_invalid"


def test_a_move_to_a_looser_folder_shows_the_lowered_rows_and_the_warning(rig, tmp_path):
    r = rig()
    path = r.api._devices_file
    devices = load_devices(path)
    devices.folder(("別",)).must_approve = {**devices.folder(("別",)).must_approve, "dangerous": False}  # type: ignore[union-attr]
    save_devices(path, devices)
    confirm_file_values(tmp_path, devices_file=path)
    result = r.api.device_save("sw-a", {"folder": "別"})
    [move] = result["moves"]
    row = next(item for item in move["rows"] if item["label"] == "承認必須「危険」")
    assert row["changed"] is True and row["lowered"] is True and move["lowered"] is True
    assert (row["before_text"], row["after_text"]) == ("承認必須にする（オン）", "承認必須にしない（オフ）")
    [lowering] = result["lowerings"]
    assert lowering["devices"] == "sw-a" and lowering["warning"]


def test_login_prompts_added_need_the_confirm_window_with_the_list_and_the_warning(rig, tmp_path):
    r = rig()
    before = state(tmp_path)
    result = r.api.device_save("sw-a", {"login_username": "Login:", "login_password": "Password:\nパスワード:"})
    assert result["confirm"] is True and result["moves"] == []
    [prompt] = result["prompts"]
    assert prompt["device"] == "sw-a" and prompt["username"]["added"] == ["Login:"]
    assert prompt["password"]["added"] == ["Password:", "パスワード:"] and "パスワードを送信します" in result["prompt_warning"]
    assert state(tmp_path) == before
    r.api.protected_apply(result["token"])
    assert devices_of(r).find_device("sw-a").login_prompts == LoginPrompts(("Login:",), ("Password:", "パスワード:"))
    removed = r.api.device_save("sw-a", {"login_password": "Password:"})  # 消すだけは確認なし
    assert removed["applied"] is True and "confirm" not in removed


def test_adopting_a_hand_moved_device_shows_the_same_source_in_the_item_row_and_the_move_table(rig, tmp_path):
    r = rig()
    path = r.api._devices_file
    devices = load_devices(path)
    devices.folder(("別",)).must_approve = {**devices.folder(("別",)).must_approve, "dangerous": False}  # type: ignore[union-attr]
    save_devices(path, devices)
    confirm_file_values(tmp_path, devices_file=path)
    devices = load_devices(path)
    devices.devices[0] = Device(**{**devices.devices[0].__dict__, "folder": ("別",)})  # sw-a を手で移した（保存した置き場所は 検証）
    save_devices(path, devices)
    result = r.api.protected_plan({"mode": "adopt", "items": [{"place": "device:sw-a", "setting": "folder"}]})
    assert result["confirm"] is True
    [item] = result["items"]
    [move] = result["moves"]
    assert (item["before"], item["after"]) == ("検証", "別") and (move["from"], move["to"]) == ("検証", "別")


def test_the_settings_window_path_confirms_a_move_too(rig):
    r = rig()
    result = r.api.protected_plan({"mode": "set", "changes": [{"place": "device:sw-a", "setting": "folder", "value": "別"}]})
    assert result["confirm"] is True and [m["device"] for m in result["moves"]] == ["sw-a"] and result["lowerings"] == []


# ---- 書いている途中の失敗 ----


def test_a_failure_while_writing_leaves_the_original_file_intact_and_no_temporary_file(rig, tmp_path, monkeypatch):
    r = rig()
    path = r.api._devices_file
    before = path.read_bytes()

    def broken_replace(src, dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", broken_replace)
    result = r.api.device_save("sw-a", {"host": "192.0.2.99"})
    assert result["ok"] is False and result["code"] == "write_error"
    assert path.read_bytes() == before
    left = sorted(p.name for p in path.parent.iterdir() if p.name != "audit" and not p.name.endswith(".lock"))  # ロックファイル（空。file_lock）は残ってよい
    assert left == ["devices.json"]  # 一時ファイルも残らない
    assert load_devices(path).find_device("sw-a").host == "192.0.2.11"


# ---- 開いているタブへの知らせ ----


def connect_device(r: Rig, name: str) -> int:
    result = r.api.connect({"device_name": name, "columns": 80, "rows": 24})
    assert result["ok"] is True, result
    return result["generation"]


def notices(r: Rig, code: str) -> list[dict]:
    return [e for e in r.screen.of("notice") if e["code"] == code]


def test_an_open_tab_is_told_that_the_edit_works_from_the_next_connection_and_stays_open(rig, servers):
    server = servers()
    r = rig([make("sw-a", host="127.0.0.1", port=server.port, kind="telnet"), make("sw-b", ("別",))])
    gen = connect_device(r, "sw-a")
    result = r.api.device_save("sw-a", {"host": "127.0.0.2", "keepalive": "5"})
    assert result["ok"] is True and result["notified"] == 1
    assert wait_for(lambda: notices(r, "device_edited"))
    [event] = notices(r, "device_edited")
    assert event["gen"] == gen and event["message"] == DEVICE_EDITED_NOTICE and "renamed_to" not in event
    assert "次回の接続から適用されます" in event["message"] and "現在の接続には影響しません" in event["message"]
    assert r.session_of(gen) is not None and gen in r.api._opened  # つないだままの接続は変えない
    other = r.api.device_save("sw-b", {"host": "192.0.2.77"})
    assert other["notified"] == 0 and len(notices(r, "device_edited")) == 1  # つないでいない機器は知らせない
    r.api.disconnect(gen)


def test_a_rename_puts_the_new_name_in_the_notice_and_the_tab_keeps_following_the_device(rig, servers):
    server = servers()
    r = rig([make("sw-a", host="127.0.0.1", port=server.port, kind="telnet")])
    gen = connect_device(r, "sw-a")
    result = r.api.device_save("sw-a", {"name": "sw-main"})
    assert result["ok"] is True and result["renamed"] == [["sw-a", "sw-main"]]
    assert wait_for(lambda: notices(r, "device_edited"))
    [event] = notices(r, "device_edited")
    assert event["renamed_to"] == "sw-main" and "sw-main" in event["message"] and DEVICE_EDITED_NOTICE in event["message"]
    assert gen in r.api._opened
    again = r.api.device_save("sw-main", {"host": "127.0.0.3"})  # 新しい名前で、同じタブに知らせが届く
    assert again["notified"] == 1 and wait_for(lambda: len(notices(r, "device_edited")) == 2)
    r.api.disconnect(gen)


def test_removing_a_device_tells_the_open_tab_that_the_connection_is_kept(rig, servers):
    server = servers()
    r = rig([make("sw-a", host="127.0.0.1", port=server.port, kind="telnet")])
    gen = connect_device(r, "sw-a")
    assert r.api.device_remove("sw-a")["notified"] == 1
    assert wait_for(lambda: notices(r, "device_removed"))
    [event] = notices(r, "device_removed")
    assert event["gen"] == gen and event["message"] == DEVICE_REMOVED_NOTICE and gen in r.api._opened
    r.api.disconnect(gen)


# ---- 詳細・同時に書かない ----


def test_device_detail_returns_all_fields_the_folders_and_the_effective_safety_values(rig, tmp_path):
    r = rig([make("sw-a", host="192.0.2.11", jump_hosts=("sw-b",), login_prompts=LoginPrompts(("Login:",), ("A:", "B:"))),
             make("sw-b", ("別",))])
    detail = r.api.device_detail("SW-A")
    assert detail["ok"] is True and detail["new"] is False and detail["original"] == "sw-a"
    assert detail["fields"]["host"] == "192.0.2.11" and detail["fields"]["jump_hosts"] == ["sw-b"]
    assert detail["fields"]["login_username"] == "Login:" and detail["fields"]["login_password"] == "A:\nB:"
    assert detail["folders"] == ["検証", "検証/下", "別"]
    safety = detail["safety"]
    assert safety["pending"] is False and safety["llm_text"] == "許可なし" and safety["host_key_auto_accept"] is False
    assert [item["on"] for item in safety["must_approve"]] == [True] * 5
    assert detail["choices"]["kinds"] == ["ssh", "telnet", "serial"] and detail["max_login_patterns"] == 20
    fresh = r.api.device_detail("")
    assert fresh["new"] is True and fresh["safety"] is None and fresh["fields"]["name"] == "" and fresh["fields"]["port"] == 22
    assert r.api.device_detail("nope")["code"] == "not_found"


def test_device_detail_shows_a_hand_moved_device_as_waiting_for_confirmation(rig, tmp_path):
    r = rig()
    path = r.api._devices_file
    devices = load_devices(path)
    devices.folder(("別",)).must_approve = {**devices.folder(("別",)).must_approve, "dangerous": False}  # type: ignore[union-attr]
    save_devices(path, devices)
    confirm_file_values(tmp_path, devices_file=path)
    devices = load_devices(path)
    devices.devices[0] = Device(**{**devices.devices[0].__dict__, "folder": ("別",)})  # 手で移した
    save_devices(path, devices)
    safety = r.api.device_detail("sw-a")["safety"]
    assert safety["pending"] is True and next(i for i in safety["must_approve"] if i["item"] == "dangerous")["on"] is True


def test_the_devices_file_is_written_inside_the_same_lock_as_the_protected_settings(rig, tmp_path):
    """機器一覧の保存・登録コマンドのフォルダの保存・資格情報の名前の変更は、同じ鍵の中で書く。片方の保存がもう片方を上書きしない。"""
    assert change.DEVICES_WRITE_LOCK is change.CONFIG_WRITE_LOCK
    r = rig(commands_file=tmp_path / "settings" / "commands.toml")
    results: dict[str, dict] = {}
    calls = {
        "commands": lambda: results.__setitem__("commands", r.api.commands_save(
            "検証", None, {"name": "c1", "body": "show version", "mode": "prompt"})),
        "folder": lambda: results.__setitem__("folder", r.api.folder_add("", "並行")),
    }
    for name, call in calls.items():
        thread = threading.Thread(target=call)
        with change.DEVICES_WRITE_LOCK:  # 保護された設定の書き込み中
            thread.start()
            assert not wait_for(lambda: name in results, timeout=0.3)  # 鍵が空くまで書かない
        thread.join(timeout=3)
        assert results[name]["ok"] is True
    devices = devices_of(r)  # 両方の直しが残っている（片方がもう片方を上書きしていない）
    assert devices.folder(("並行",)) is not None and [c.name for c in devices.folder(("検証",)).commands] == ["c1"]  # type: ignore[union-attr]


def test_a_credential_rename_that_rewrites_the_devices_file_waits_for_the_same_lock(rig, tmp_path, memory_keyring):
    r = rig([make("sw-a", credential="本社用"), make("sw-b", ("別",))], credentials_file=tmp_path / "settings" / "credentials.toml")
    assert r.api.credentials_add({"name": "本社用", "username": "admin", "auth": "password", "key_file": "",
                                  "secret": "Fake-Cred-Pass-1", "enable": ""})["ok"] is True
    results: dict[str, dict] = {}
    thread = threading.Thread(target=lambda: results.__setitem__("r", r.api.credentials_update("本社用", {"new_name": "支社用"})))
    with change.DEVICES_WRITE_LOCK:
        thread.start()
        assert not wait_for(lambda: results, timeout=0.3)  # 保護された設定の書き込み中は、機器の参照を書き換えない
        assert devices_of(r).find_device("sw-a").credential == "本社用"
    thread.join(timeout=3)
    assert results["r"]["ok"] is True and devices_of(r).find_device("sw-a").credential == "支社用"
