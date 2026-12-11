"""画面のつなぎの資格情報の口（REQ-23）：一覧・足す・直す・秘密の入れ直し・消す。keyring はメモリ（tests/conftest.py の memory_keyring）。

秘密（架空のパスワード）は、返り値・画面の知らせ・credentials.toml・誤りの文のどこにも出ない。keyring にだけ入る。
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from commandpilot.gui.bridge import PUBLIC_NAMES
from commandpilot.settings.devices.store import load_devices
from tests.gui.helpers import Rig
from tests.gui.test_bridge_devices import device, write_list

PASSWORD = "Fake-Cred-Pass-1"  # 架空
PASSWORD2 = "Fake-Cred-Pass-2"
ENABLE = "Fake-Enable-Pass-3"
PASSPHRASE = "Fake-Cred-Phrase-4"
SERVICE = "CommandPilot-dev"
NAME = "本社コア用"


@pytest.fixture
def rig(tmp_path: Path):
    made: list[Rig] = []

    def make(**options) -> Rig:
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


@pytest.fixture
def paths(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "settings" / "credentials.toml", tmp_path / "settings" / "devices.json"


def new_rig(rig, paths, devices=None):
    credentials_file, devices_file = paths
    if devices is not None:
        write_list(devices_file.parent.parent, devices)
    return rig(credentials_file=credentials_file, devices_file=devices_file)


def add(r: Rig, name: str = NAME, **extra) -> dict:
    params = {"name": name, "username": "admin", "auth": "password", "key_file": "", "secret": PASSWORD, "enable": ""}
    params.update(extra)
    return r.api.credentials_add(params)


def keyring_value(memory_keyring, name: str, secret_type: str):
    return memory_keyring.items.get((SERVICE, f"cred/{name}/{secret_type}"))


def test_the_public_names_are_forty_nine_and_the_credential_doors_are_among_them():
    # REQ-25 で 5 つ、REQ-26 で 7 つ（登録コマンド）、REQ-27 で 2 つ（キーの判断・表示とキーの保存）、REQ-28 で 7 つ（機器一覧の編集）、REQ-31 で 6 つ（クリップボードの貼り付けとログの一時停止・再開・切り替え）増えた
    assert len(PUBLIC_NAMES) == 138 and len(set(PUBLIC_NAMES)) == 138
    for name in ("credentials_list", "credentials_add", "credentials_update", "credentials_set_secret",
                 "credentials_remove", "privileged_answer", "replace_and_connect", "settings_view",
                 "folder_settings", "protected_plan", "protected_apply"):
        assert name in PUBLIC_NAMES


def test_every_credential_door_returns_a_dict_even_for_bad_input(rig, paths):
    r = new_rig(rig, paths)
    results = [
        r.api.credentials_list(),
        r.api.credentials_add(None),  # type: ignore[arg-type]
        r.api.credentials_update(5, {}),  # type: ignore[arg-type]
        r.api.credentials_set_secret(None, "password", "x"),  # type: ignore[arg-type]
        r.api.credentials_set_secret("a", "other", "x"),
        r.api.credentials_remove(None),  # type: ignore[arg-type]
        r.api.privileged_answer("x", 1, True),  # type: ignore[arg-type]
        r.api.privileged_answer(1, 1, True),
    ]
    assert all(isinstance(result, dict) and "ok" in result for result in results)
    assert [result["ok"] for result in results] == [True] + [False] * 7


def test_an_api_without_the_credentials_place_returns_failures(rig):
    r = rig()
    results = [r.api.credentials_list(), add(r), r.api.credentials_update("a", {}), r.api.credentials_set_secret("a", "password", "x"),
               r.api.credentials_remove("a")]
    assert all(result["ok"] is False and result["code"] == "credentials_error" for result in results)


def test_an_empty_list_is_ok(rig, paths):
    r = new_rig(rig, paths)
    from commandpilot.settings.credential_text import SECRET_UNKNOWN_NOTE

    assert r.api.credentials_list() == {"ok": True, "credentials": [], "file": str(paths[0]), "unknown_note": SECRET_UNKNOWN_NOTE}


# ---- 足す・一覧 ----


def test_adding_puts_the_secrets_in_the_keyring_only_and_the_list_has_no_secret(rig, paths, memory_keyring):
    r = new_rig(rig, paths)
    result = add(r, enable=ENABLE)
    assert result["ok"] is True
    assert result["credential"] == {"name": NAME, "username": "admin", "auth": "password", "key_file": None, "has_enable": True}
    listed = r.api.credentials_list()
    assert [{k: v for k, v in row.items() if k in result["credential"]} for row in listed["credentials"]] == [result["credential"]]
    row = listed["credentials"][0]  # 一覧は、パスワード・特権のパスワードが保存済みかも出す（控えから。REQ-69。秘密の値は無い）
    assert row["secrets"] == {"login": "saved", "enable": "saved"} and row["password_text"] == "保存済み" and row["enable_text"] == "保存済み"
    assert keyring_value(memory_keyring, NAME, "login") == PASSWORD and keyring_value(memory_keyring, NAME, "enable") == ENABLE
    text = paths[0].read_text("utf-8")
    assert PASSWORD not in text and ENABLE not in text
    data = tomllib.loads(text)
    assert data["credential"][0]["name"] == NAME and data["credential"][0]["has_enable"] is True
    for payload in (result, listed, r.screen.events):
        dumped = json.dumps(payload, ensure_ascii=False)
        assert PASSWORD not in dumped and ENABLE not in dumped


def test_a_key_file_credential_keeps_the_passphrase_in_the_keyring_and_the_key_path_in_the_file(rig, paths, memory_keyring):
    r = new_rig(rig, paths)
    result = add(r, "鍵用", auth="key_file", key_file="~/.ssh/id_fake", secret=PASSPHRASE)
    assert result["ok"] is True and result["credential"]["key_file"] == "~/.ssh/id_fake" and result["credential"]["auth"] == "key_file"
    assert keyring_value(memory_keyring, "鍵用", "ssh_key_passphrase") == PASSPHRASE
    assert keyring_value(memory_keyring, "鍵用", "login") is None
    assert PASSPHRASE not in paths[0].read_text("utf-8")
    nothing = add(r, "鍵なし用", auth="key_file", key_file="~/.ssh/id_fake2", secret="")  # パスフレーズ無しの鍵
    assert nothing["ok"] is True and keyring_value(memory_keyring, "鍵なし用", "ssh_key_passphrase") is None


@pytest.mark.parametrize("name", ["a/b", "x" * 65, "", "-x", "a\tb"])
def test_a_bad_name_is_an_input_error_without_the_secret_and_writes_nothing(rig, paths, memory_keyring, name):
    r = new_rig(rig, paths)
    result = add(r, name)
    assert result["ok"] is False and result["code"] == "invalid_input" and PASSWORD not in result["message"]
    assert memory_keyring.items == {} and not paths[0].exists()


def test_a_name_that_differs_only_in_case_is_a_duplicate(rig, paths, memory_keyring):
    r = new_rig(rig, paths)
    assert add(r, "Core")["ok"] is True
    again = add(r, "core", secret=PASSWORD2)
    assert again["ok"] is False and again["code"] == "invalid_input" and "同じ名前" in again["message"]
    assert PASSWORD2 not in again["message"] and PASSWORD2 not in repr(memory_keyring.items)
    assert len(r.api.credentials_list()["credentials"]) == 1


@pytest.mark.parametrize("secret", ["", "a\nb", "a\tb", "x" * 1025, 5, None])
def test_a_bad_secret_is_refused_and_the_message_has_no_secret(rig, paths, memory_keyring, secret):
    r = new_rig(rig, paths)
    result = add(r, secret=secret)
    assert result["ok"] is False and result["code"] == "secret_rejected"
    assert "a\nb" not in result["message"] and "x" * 20 not in result["message"]
    assert memory_keyring.items == {} and not paths[0].exists()


def test_a_bad_username_and_a_bad_auth_are_input_errors(rig, paths):
    r = new_rig(rig, paths)
    assert add(r, username="")["code"] == "invalid_input"
    assert add(r, username="a\nb")["code"] == "invalid_input"
    assert add(r, auth="token")["code"] == "invalid_input"
    assert add(r, auth="key_file", key_file="")["code"] == "invalid_input"


def test_a_keyring_failure_when_adding_is_reported_and_leaves_no_file(rig, paths, memory_keyring):
    r = new_rig(rig, paths)
    memory_keyring.fail_on = {f"cred/{NAME}/login"}
    result = add(r)
    assert result["ok"] is False and result["code"] == "credentials_error" and PASSWORD not in result["message"]
    assert not paths[0].exists() and memory_keyring.items == {}


# ---- 直す ----


def test_renaming_changes_the_devices_reference_and_moves_the_keyring_items(rig, paths, memory_keyring):
    devices = [device("sw1", "telnet", "127.0.0.1", 23, credential=NAME), device("sw2", "telnet", "127.0.0.2", 23),
               device("sw3", "telnet", "127.0.0.3", 23, credential="別名")]
    r = new_rig(rig, paths, devices)
    add(r, enable=ENABLE)
    result = r.api.credentials_update(NAME, {"new_name": "支社用", "username": "admin2"})
    assert result["ok"] is True and result["credential"]["name"] == "支社用" and result["credential"]["username"] == "admin2"
    assert sorted(result["devices_updated"]) == ["sw1"] and result["leftover"] == []
    loaded = {d.name: d.credential for d in load_devices(paths[1]).devices}
    assert loaded == {"sw1": "支社用", "sw2": None, "sw3": "別名"}  # 同じ名前のものだけ
    assert keyring_value(memory_keyring, "支社用", "login") == PASSWORD and keyring_value(memory_keyring, "支社用", "enable") == ENABLE
    assert keyring_value(memory_keyring, NAME, "login") is None and keyring_value(memory_keyring, NAME, "enable") is None
    assert [c["name"] for c in r.api.credentials_list()["credentials"]] == ["支社用"]
    assert PASSWORD not in json.dumps(result, ensure_ascii=False)


def test_renaming_to_an_existing_name_or_a_case_only_change_is_refused(rig, paths, memory_keyring):
    r = new_rig(rig, paths)
    add(r, "a1")
    add(r, "b1", secret=PASSWORD2)
    taken = r.api.credentials_update("a1", {"new_name": "B1"})
    assert taken["ok"] is False and taken["code"] == "invalid_input"
    case_only = r.api.credentials_update("a1", {"new_name": "A1"})
    assert case_only["ok"] is False and case_only["code"] == "invalid_input"
    missing = r.api.credentials_update("none", {"new_name": "c1"})
    assert missing["ok"] is False and missing["code"] == "invalid_input"
    assert keyring_value(memory_keyring, "a1", "login") == PASSWORD


def test_changing_only_the_username_keeps_the_name_and_the_secret(rig, paths, memory_keyring):
    r = new_rig(rig, paths)
    add(r)
    result = r.api.credentials_update(NAME, {"username": "other"})
    assert result["ok"] is True and result["credential"]["username"] == "other" and result["credential"]["name"] == NAME
    assert keyring_value(memory_keyring, NAME, "login") == PASSWORD


def test_a_devices_file_that_cannot_be_written_rolls_the_rename_back(rig, paths, memory_keyring, monkeypatch):
    from commandpilot.settings.credentials import book as book_module
    from commandpilot.settings.devices.store import DevicesFileError

    devices = [device("sw1", "telnet", "127.0.0.1", 23, credential=NAME)]
    r = new_rig(rig, paths, devices)
    add(r)

    def broken(path, devices_list):
        raise DevicesFileError(f"{path}: 書けません（テスト）")

    monkeypatch.setattr(book_module, "save_devices", broken)
    result = r.api.credentials_update(NAME, {"new_name": "新"})
    assert result["ok"] is False and result["code"] == "credentials_error" and "名前は変わっていません" in result["message"]
    assert [c["name"] for c in r.api.credentials_list()["credentials"]] == [NAME]
    assert keyring_value(memory_keyring, NAME, "login") == PASSWORD and keyring_value(memory_keyring, "新", "login") is None
    assert {d.name: d.credential for d in load_devices(paths[1]).devices} == {"sw1": NAME}


def test_an_old_name_that_cannot_be_deleted_is_reported_as_left_over(rig, paths, memory_keyring):
    r = new_rig(rig, paths)
    add(r)
    memory_keyring.fail_on = {f"cred/{NAME}/login"}
    memory_keyring.fail_on_ops = {"delete"}  # 読み・書きは通り、消すのだけ失敗する
    result = r.api.credentials_update(NAME, {"new_name": "新名"})
    assert result["ok"] is True and result["credential"]["name"] == "新名"
    assert result["leftover"] == [f"cred/{NAME}/login"] and result["notes"] and PASSWORD not in json.dumps(result, ensure_ascii=False)
    assert keyring_value(memory_keyring, "新名", "login") == PASSWORD


# ---- 秘密の入れ直し ----


def test_resetting_the_password_replaces_only_the_keyring_item(rig, paths, memory_keyring):
    r = new_rig(rig, paths)
    add(r)
    before = paths[0].read_text("utf-8")
    result = r.api.credentials_set_secret(NAME, "password", PASSWORD2)
    assert result["ok"] is True and keyring_value(memory_keyring, NAME, "login") == PASSWORD2
    assert paths[0].read_text("utf-8") == before and PASSWORD2 not in json.dumps(result, ensure_ascii=False)
    empty = r.api.credentials_set_secret(NAME, "password", "")  # ログインのパスワードは空にできない
    assert empty["ok"] is False and empty["code"] == "secret_rejected" and keyring_value(memory_keyring, NAME, "login") == PASSWORD2
    bad = r.api.credentials_set_secret(NAME, "password", "a\nb")
    assert bad["ok"] is False and bad["code"] == "secret_rejected"


def test_the_enable_password_can_be_set_and_set_back_to_none(rig, paths, memory_keyring):
    r = new_rig(rig, paths)
    add(r)
    assert r.api.credentials_list()["credentials"][0]["has_enable"] is False
    given = r.api.credentials_set_secret(NAME, "enable", ENABLE)
    assert given["ok"] is True and given["credential"]["has_enable"] is True and keyring_value(memory_keyring, NAME, "enable") == ENABLE
    assert tomllib.loads(paths[0].read_text("utf-8"))["credential"][0]["has_enable"] is True and ENABLE not in paths[0].read_text("utf-8")
    cleared = r.api.credentials_set_secret(NAME, "enable", "")
    assert cleared["ok"] is True and cleared["credential"]["has_enable"] is False and keyring_value(memory_keyring, NAME, "enable") is None
    assert keyring_value(memory_keyring, NAME, "login") == PASSWORD  # ログインのパスワードはそのまま


def test_the_passphrase_of_a_key_file_credential_can_be_replaced_and_removed(rig, paths, memory_keyring):
    r = new_rig(rig, paths)
    add(r, "鍵用", auth="key_file", key_file="~/.ssh/id_fake", secret=PASSPHRASE)
    assert r.api.credentials_set_secret("鍵用", "password", PASSWORD2)["ok"] is True
    assert keyring_value(memory_keyring, "鍵用", "ssh_key_passphrase") == PASSWORD2
    assert r.api.credentials_set_secret("鍵用", "password", "")["ok"] is True
    assert keyring_value(memory_keyring, "鍵用", "ssh_key_passphrase") is None


def test_resetting_a_missing_credential_is_an_input_error(rig, paths):
    r = new_rig(rig, paths)
    result = r.api.credentials_set_secret("none", "password", PASSWORD)
    assert result["ok"] is False and result["code"] == "invalid_input" and PASSWORD not in result["message"]


# ---- 消す ----


def test_removing_asks_first_with_the_devices_in_use_and_removes_only_with_the_passcode(rig, paths, memory_keyring):
    devices = [device("sw1", "telnet", "127.0.0.1", 23, credential=NAME), device("sw2", "telnet", "127.0.0.2", 23, credential=NAME),
               device("sw3", "telnet", "127.0.0.3", 23)]
    r = new_rig(rig, paths, devices)
    add(r, enable=ENABLE)
    first = r.api.credentials_remove(NAME)
    assert first["ok"] is True and first["confirm"] is True and sorted(first["devices"]) == ["sw1", "sw2"] and first["token"]
    assert [c["name"] for c in r.api.credentials_list()["credentials"]] == [NAME]  # 1回目では消えない
    assert keyring_value(memory_keyring, NAME, "login") == PASSWORD
    wrong = r.api.credentials_remove(NAME, "wrong-token")
    assert wrong["ok"] is False and wrong["code"] == "remove_invalid"
    assert keyring_value(memory_keyring, NAME, "login") == PASSWORD  # 合言葉が合わないと消えない
    assert r.api.credentials_remove(NAME, first["token"])["code"] == "remove_invalid"  # 間違えると、合言葉は捨てられる
    second_ask = r.api.credentials_remove(NAME)
    done = r.api.credentials_remove(NAME, second_ask["token"])
    assert done == {"ok": True, "removed": True, "name": NAME}
    assert r.api.credentials_list()["credentials"] == []
    assert memory_keyring.items == {}  # login・enable の両方が keyring から消えた
    assert r.api.credentials_remove(NAME, second_ask["token"])["ok"] is False  # 使った合言葉は使えない
    assert {d.name: d.credential for d in load_devices(paths[1]).devices}["sw1"] == NAME  # 機器一覧は変えない（つなぐときに知らせる）


def test_the_passcode_is_for_one_name_only(rig, paths, memory_keyring):
    r = new_rig(rig, paths)
    add(r, "a1")
    add(r, "b1", secret=PASSWORD2)
    token = r.api.credentials_remove("a1")["token"]
    result = r.api.credentials_remove("b1", token)
    assert result["ok"] is False and result["code"] == "remove_invalid"
    assert len(r.api.credentials_list()["credentials"]) == 2


def test_the_first_removal_call_returns_a_failure_when_credentials_toml_is_broken(rig, paths, memory_keyring):
    """壊れた credentials.toml でも、消すの1回目は例外を上げず、場所つきの誤りを返り値で返す（ほかの口と同じ）。"""
    r = new_rig(rig, paths)
    paths[0].parent.mkdir(parents=True, exist_ok=True)
    paths[0].write_text("not toml [[[", encoding="utf-8")
    result = r.api.credentials_remove(NAME)
    assert result["ok"] is False and result["code"] == "credentials_error"
    assert "credentials.toml" in result["message"]
    assert r.api.credentials_remove(NAME, "any-token")["ok"] is False  # 2回目も例外にならない


def test_the_first_removal_call_says_when_it_cannot_check_the_devices_in_use(rig, paths, memory_keyring):
    """devices.json が読めないときは、「使っている機器はない」と見せず、確かめられないと文で返す。"""
    r = new_rig(rig, paths)
    add(r)
    paths[1].parent.mkdir(parents=True, exist_ok=True)
    paths[1].write_text("not json", encoding="utf-8")
    first = r.api.credentials_remove(NAME)
    assert first["ok"] is True and first["confirm"] is True and first["devices"] == []
    assert "確認できません" in first["devices_error"] and "devices.json" in first["devices_error"]
    paths[1].unlink()
    again = r.api.credentials_remove(NAME)
    assert again["devices_error"] == ""  # 読めるとき（ファイルが無いのは機器なし）は文を返さない


def test_removing_a_missing_name_is_not_found(rig, paths):
    r = new_rig(rig, paths)
    result = r.api.credentials_remove("none")
    assert result["ok"] is False and result["code"] == "not_found"


def test_a_keyring_that_cannot_delete_keeps_the_list(rig, paths, memory_keyring):
    r = new_rig(rig, paths)
    add(r)
    token = r.api.credentials_remove(NAME)["token"]
    memory_keyring.fail_on = {f"cred/{NAME}/login"}
    memory_keyring.fail_on_ops = {"delete"}
    result = r.api.credentials_remove(NAME, token)
    assert result["ok"] is False and result["code"] == "credentials_error" and PASSWORD not in result["message"]
    assert [c["name"] for c in r.api.credentials_list()["credentials"]] == [NAME]


def test_a_broken_credentials_file_is_a_message_with_the_place_and_no_value(rig, paths):
    r = new_rig(rig, paths)
    paths[0].parent.mkdir(parents=True)
    paths[0].write_text('schema_version = "1"\n[[credential]]\nname = "x"\nusername = "u"\nauth = "password"\nhas_enable = "yes"\n', "utf-8")
    result = r.api.credentials_list()
    assert result["ok"] is False and result["code"] == "credentials_error" and str(paths[0]) in result["message"]
