"""設定の覚え方（REQ-33）の画面の口：storage_*。②の起動（合言葉・誤り・前回のファイルが無い）・切り替えの計画と適用（札は1回だけ）・書き戻していない知らせ・
閉じるときの知らせ・②③から①へ戻す。値はすべて架空。keyring はメモリ。合言葉もテストの中の架空の値。窓を開くテストは ``ui`` の印（test_window_ui.py）。
"""

from __future__ import annotations

import json
import os
import stat
import types
from pathlib import Path

import pytest

from commandpilot.gui.bridge import PUBLIC_NAMES
from commandpilot.safety.storage.session import StorageSession
from commandpilot.settings.config import STORAGE_FILE, STORAGE_MEMORY, STORAGE_PERSISTENT, Config, load_config, save_config
from commandpilot.settings.credentials.book import load_credentials
from commandpilot.settings.storage.memory_secrets import SwitchableSecretStore
from commandpilot.settings.credentials.naming import credential_username
from commandpilot.settings.devices.store import load_devices
from commandpilot.settings.storage import memory
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from tests.gui.helpers import Rig as GuiRig
from tests.gui.helpers import wait_for
from tests.storage_support import make_file
from tests.transfer_support import ENABLE_SECRET, FAST_KDF, LOGIN_SECRET, NOW, PASSPHRASE, PHRASE_SECRET, Home

WRONG = "fake-wrong-phrase-9"
SECRETS = (LOGIN_SECRET, ENABLE_SECRET, PHRASE_SECRET, PASSPHRASE, WRONG)
STORAGE_NAMES = ("storage_view", "storage_unlock", "storage_start_empty", "storage_create_file", "storage_mode_plan",
                 "storage_mode_apply", "storage_retry", "storage_open_folder", "storage_close")


class Setup:
    """画面の口の組み立て：1台のパソコン（Home）・切り替えられる保管庫・覚え方の部品・Api。"""

    def __init__(self, tmp_path: Path, mode: str, last_file: Path | str = "", *, fill: bool = False) -> None:
        self.tmp_path = tmp_path
        self.home = Home(tmp_path / "me")
        if fill:
            self.home.fill(confirm=True)
        save_config(Config(), self.home.paths.config_file)
        self.secrets = SwitchableSecretStore(self.home.store.service)
        self.session = StorageSession(self.home.paths, self.home.audit("gui"), self.secrets, mode=mode, last_file=str(last_file),
                                      kdf=FAST_KDF, now=lambda: NOW)
        self.session.begin()
        self.closed = 0
        self.rig = GuiRig(tmp_path / "me", devices_file=self.home.paths.devices_file, credentials_file=self.home.credentials_file,
                          commands_file=self.home.commands_file, secret_store=self.secrets, storage_session=self.session,
                          window_closer=self._close)
        self.api = self.rig.api

    def _close(self) -> None:
        self.closed += 1

    def close(self) -> None:
        self.rig.close()
        self.session.end()


@pytest.fixture
def setup(tmp_path: Path):
    made: list[Setup] = []

    def factory(mode: str, last_file: Path | str = "", *, fill: bool = False) -> Setup:
        item = Setup(tmp_path, mode, last_file, fill=fill)
        made.append(item)
        return item

    yield factory
    for item in made:
        item.close()


def assert_no_secret(value: object) -> None:
    text = json.dumps(value, ensure_ascii=False, default=str)
    for secret in SECRETS:
        assert secret not in text


def decode(path: Path) -> dict:
    return cpconf.decode(path.read_bytes(), PASSPHRASE)[1]


def file_request(path: Path, **overrides) -> dict:
    request = {"file": str(path), "kinds": list(bundles.DEFAULT_KINDS), "encrypt": True, "passphrase": PASSPHRASE, "passphrase_again": PASSPHRASE}
    request.update(overrides)
    return request


# ---- 公開の口 ----
def test_the_nine_storage_doors_are_public_and_nothing_else_is_added():
    for name in STORAGE_NAMES:
        assert name in PUBLIC_NAMES
    assert len(PUBLIC_NAMES) == 138 and len(set(PUBLIC_NAMES)) == 138


def test_app_info_tells_the_storage_state_and_the_default_is_persistent(setup):
    item = setup(STORAGE_PERSISTENT)
    info = item.api.app_info()
    assert info["storage"]["mode"] == "persistent" and info["storage"]["state"] == "persistent" and info["storage"]["needs_choice"] is False
    assert item.api.storage_view()["mode"] == "persistent"


def test_without_the_file_locations_the_storage_doors_refuse_and_the_view_says_persistent(tmp_path: Path):
    rig = GuiRig(tmp_path)
    try:
        assert rig.api.storage_view()["mode"] == "persistent"
        for call in (lambda: rig.api.storage_unlock(PASSPHRASE), rig.api.storage_start_empty, lambda: rig.api.storage_create_file({}),
                     lambda: rig.api.storage_mode_plan("file"), lambda: rig.api.storage_mode_apply({}), rig.api.storage_retry,
                     rig.api.storage_open_folder):
            result = call()
            assert result["ok"] is False and result["code"] == "settings_error"
        assert rig.api.storage_close()["ok"] is True
    finally:
        rig.close()


# ---- ②の起動 ----
def test_a_wrong_passphrase_gives_the_reason_and_reads_nothing_and_the_right_one_opens_the_file(setup, tmp_path: Path):
    last = make_file(tmp_path)
    item = setup(STORAGE_FILE, last)
    info = item.api.app_info()["storage"]
    assert info["mode"] == "file" and info["state"] == "needs_passphrase" and info["needs_choice"] is True
    wrong = item.api.storage_unlock(WRONG)
    assert wrong["ok"] is False and wrong["code"] == "wrong_passphrase" and wrong["message"] == cpconf.WRONG_OR_BROKEN
    assert wrong["state"] == "needs_passphrase" and wrong["needs_choice"] is True
    assert_no_secret(wrong)
    assert item.api.device_tree()["folders"] == [] and "storage_file_loaded" not in item.home.world.audit_kinds()  # 何も読んでいない
    right = item.api.storage_unlock(PASSPHRASE)
    assert right["ok"] is True and right["state"] == "ready" and right["needs_choice"] is False and right["file"] == str(last)
    assert_no_secret(right)
    assert {folder["name"] for folder in item.api.device_tree()["folders"]} == {"東京", "大阪", "シリアル"}  # REQ-80：読んだ後に「シリアル」フォルダが足される
    assert item.api.storage_unlock(PASSPHRASE)["ok"] is False  # 読めたあとは、もう開けない


def test_a_non_text_passphrase_is_refused_and_too_long_too(setup, tmp_path: Path):
    item = setup(STORAGE_FILE, make_file(tmp_path))
    for bad in (None, 5, "x" * 5000):
        result = item.api.storage_unlock(bad)  # type: ignore[arg-type]
        assert result["ok"] is False and result["code"] == "invalid_input"
    assert item.api.app_info()["storage"]["state"] == "needs_passphrase"


def test_the_start_can_begin_empty_after_a_mistake_and_the_file_is_left_alone(setup, tmp_path: Path):
    last = make_file(tmp_path)
    before = last.read_bytes()
    item = setup(STORAGE_FILE, last)
    assert item.api.storage_unlock(WRONG)["ok"] is False
    started = item.api.storage_start_empty()
    assert started["ok"] is True and started["state"] == "no_target" and started["needs_target"] is True and started["file"] == ""
    assert item.api.folder_add("", "新規")["ok"] is True  # 使える。変更はメモリにだけ残る
    assert last.read_bytes() == before and item.api.app_info()["storage"]["unsaved"] is True
    assert item.home.world.devices_file.exists() is False


def test_a_missing_last_file_warns_and_a_new_file_can_be_made_from_the_choice(setup, tmp_path: Path):
    gone = tmp_path / "gone.cpconf"
    item = setup(STORAGE_FILE, gone)
    state = item.api.storage_view()
    assert state["state"] == "missing" and state["warning"] == f"前回のファイル（{gone}）がありません。初期状態で始めます"
    assert item.api.folder_add("", "新規")["ok"] is False  # まだ使えない：選ぶまで書けない
    made = tmp_path / "made.cpconf"
    created = item.api.storage_create_file(file_request(made))
    assert created["ok"] is True and created["state"] == "ready" and created["file"] == str(made)
    assert_no_secret(created)
    assert decode(made)["contents"] == list(bundles.DEFAULT_KINDS)
    assert load_config(item.home.paths.config_file).storage.last_file == str(made)
    assert item.api.folder_add("", "新規")["ok"] is True
    assert "新規" in json.dumps(decode(made)["devices"], ensure_ascii=False)  # 書き戻された
    assert not item.home.world.devices_file.exists()  # 手元の設定のフォルダには、書いていない


@pytest.mark.parametrize("overrides, code", [
    ({"passphrase_again": "fake-other-phrase-8"}, "passphrase_mismatch"),
    ({"encrypt": False}, "plain_unconfirmed"),
    ({"file": "relative.cpconf"}, "path_not_absolute"),
    ({"kinds": []}, "invalid_input"),
    ({"kinds": ["passwords"]}, "invalid_input"),
    ({"passphrase": "short", "passphrase_again": "short"}, "invalid_input"),
    ({"file": ""}, "invalid_input"),
])
def test_a_wrong_file_choice_is_refused_and_writes_nothing(setup, tmp_path: Path, overrides: dict, code: str):
    item = setup(STORAGE_FILE, tmp_path / "gone.cpconf")
    result = item.api.storage_create_file(file_request(tmp_path / "made.cpconf", **overrides))
    assert result["ok"] is False and result["code"] == code and list(tmp_path.glob("made*")) == []
    assert_no_secret(result)
    assert item.api.storage_view()["state"] == "missing"  # 選び直せる


def test_an_existing_file_is_not_overwritten_unless_chosen(setup, tmp_path: Path):
    item = setup(STORAGE_FILE, tmp_path / "gone.cpconf")
    target = tmp_path / "made.cpconf"
    target.write_text("先にあったファイル", encoding="utf-8")
    refused = item.api.storage_create_file(file_request(target))
    assert refused["ok"] is False and refused["code"] == "exists" and target.read_text("utf-8") == "先にあったファイル"
    # 上書きは、保存の窓で選んだファイルにだけできる（打ったパスへの上書きは断る）
    assert item.api.storage_create_file(file_request(target, overwrite=True))["code"] == "overwrite_not_chosen"
    item.api._transfer._file_chooser = lambda mode, current: str(target)
    assert item.api.config_choose_file("save", "")["path"] == str(target)
    assert item.api.storage_create_file(file_request(target, overwrite=True))["ok"] is True


# ---- 書き戻していない知らせ ----
def test_an_unsaved_change_is_told_to_the_screen_and_a_retry_writes_it(setup, tmp_path: Path):
    last = make_file(tmp_path)
    item = setup(STORAGE_FILE, last)
    assert item.api.storage_unlock(PASSPHRASE)["ok"] is True
    os.chmod(last.parent, stat.S_IRUSR | stat.S_IXUSR)
    try:
        if os.access(last.parent, os.W_OK):
            pytest.skip("この環境ではフォルダを書き込めなくできない")
        assert item.api.folder_add("", "新規")["ok"] is True  # 画面の操作は成功（変更はメモリに残る）
    finally:
        os.chmod(last.parent, stat.S_IRWXU)
    assert wait_for(lambda: any(e["storage"]["unsaved"] for e in item.rig.screen.of("storage_state")))
    event = [e for e in item.rig.screen.of("storage_state") if e["storage"]["unsaved"]][-1]
    assert event["storage"]["mode"] == "file" and "last.cpconf" in event["storage"]["error"]
    assert_no_secret(item.rig.screen.events)
    retried = item.api.storage_retry()
    assert retried["ok"] is True and retried["unsaved"] is False
    assert "新規" in json.dumps(decode(last)["devices"], ensure_ascii=False)
    assert item.api.storage_retry()["ok"] is True  # 書き戻すものが無くても、もう一度書ける


# ---- 切り替え ----
def test_the_plan_is_made_for_persistent_to_file_and_the_token_works_once(setup, tmp_path: Path):
    item = setup(STORAGE_PERSISTENT, fill=True)
    plan = item.api.storage_mode_plan("file")
    assert plan["ok"] is True and plan["plan"]["needs_file"] and plan["plan"]["asks_removal"] and plan["plan"]["inventory"]["devices"] == 3
    assert any("機器 3 台" in line for line in plan["plan"]["inventory_lines"]) and plan["plan"]["advice"] and plan["plan"]["password_advice"]
    assert set(plan["kinds"]) == set(bundles.ALL_KINDS)
    mine = tmp_path / "mine.cpconf"
    request = {"token": plan["token"], "remove_local": False, **file_request(mine)}
    done = item.api.storage_mode_apply(request)
    assert done["ok"] is True and done["applied"] is True and done["mode"] == "file" and done["state"] == "ready"
    assert done["result"]["file"] == "mine.cpconf" and done["result"]["removed"] is False
    assert_no_secret(done)
    assert load_config(item.home.paths.config_file).storage.mode == STORAGE_FILE
    again = item.api.storage_mode_apply(request)  # 札は1回だけ
    assert again["ok"] is False and again["code"] == "plan_invalid"
    assert item.api.storage_view()["mode"] == "file" and item.session.in_memory


def test_a_wrong_choice_keeps_the_token_and_a_right_one_then_works(setup, tmp_path: Path):
    item = setup(STORAGE_PERSISTENT, fill=True)
    token = item.api.storage_mode_plan("file")["token"]
    mine = tmp_path / "mine.cpconf"
    missing_choice = item.api.storage_mode_apply({"token": token, **file_request(mine)})  # 消すか残すかが無い
    assert missing_choice["ok"] is False and missing_choice["code"] == "invalid_input"
    short = item.api.storage_mode_apply({"token": token, "remove_local": False, **file_request(mine, passphrase="short", passphrase_again="short")})
    assert short["ok"] is False and short["code"] == "invalid_input"
    assert item.api.storage_mode_apply({"token": token, "remove_local": False, **file_request(mine)})["ok"] is True


def test_the_token_must_match(setup, tmp_path: Path):
    item = setup(STORAGE_PERSISTENT, fill=True)
    item.api.storage_mode_plan("memory")
    for bad in ("wrong-token", None, 3):
        result = item.api.storage_mode_apply({"token": bad, "remove_local": False})
        assert result["ok"] is False and result["code"] == "plan_invalid"
    assert item.api.storage_mode_apply("not a dict")["ok"] is False  # type: ignore[arg-type]
    assert item.api.storage_mode_plan("persistent")["code"] == "same_mode"
    assert item.api.storage_mode_plan("forever")["code"] == "invalid_input"
    assert item.session.mode == STORAGE_PERSISTENT


def test_persistent_to_memory_with_removal_empties_the_local_settings_and_keeps_working_in_memory(setup):
    item = setup(STORAGE_PERSISTENT, fill=True)
    token = item.api.storage_mode_plan("memory")["token"]
    done = item.api.storage_mode_apply({"token": token, "remove_local": True})
    assert done["ok"] is True and done["mode"] == "memory" and done["result"]["removed"] is True and done["result"]["remaining"] == []
    assert not item.home.world.devices_file.exists() and not item.home.credentials_file.exists() and item.home.secrets() == {}
    assert len(item.api.device_tree()["folders"]) == 3  # この起動の中では、メモリの中身で使える（東京・大阪と、REQ-80 の「シリアル」）
    assert item.api.storage_view()["hint"]  # ②③では、手元に書かないことを知らせる


def test_file_to_memory_needs_the_forget_confirmation(setup, tmp_path: Path):
    last = make_file(tmp_path)
    item = setup(STORAGE_FILE, last)
    assert item.api.storage_unlock(PASSPHRASE)["ok"] is True
    token = item.api.storage_mode_plan("memory")["token"]
    refused = item.api.storage_mode_apply({"token": token})
    assert refused["ok"] is False and refused["code"] == "forget_unconfirmed" and item.session.mode == STORAGE_FILE
    done = item.api.storage_mode_apply({"token": token, "confirm_forget": True})
    assert done["ok"] is True and done["mode"] == "memory" and load_config(item.home.paths.config_file).storage.mode == STORAGE_MEMORY


def test_memory_to_file_writes_the_first_file(setup, tmp_path: Path):
    item = setup(STORAGE_MEMORY)
    assert item.api.folder_add("", "新規")["ok"] is True
    token = item.api.storage_mode_plan("file")["token"]
    mine = tmp_path / "mine.cpconf"
    done = item.api.storage_mode_apply({"token": token, **file_request(mine, kinds=["devices"])})
    assert done["ok"] is True and done["mode"] == "file" and "新規" in json.dumps(decode(mine)["devices"], ensure_ascii=False)


def test_a_failure_in_the_apply_is_reported_with_the_state_and_no_secret(setup, tmp_path: Path):
    item = setup(STORAGE_PERSISTENT, fill=True)
    token = item.api.storage_mode_plan("file")["token"]
    target = tmp_path / "mine.cpconf"
    target.write_text("先にあったファイル", encoding="utf-8")
    result = item.api.storage_mode_apply({"token": token, "remove_local": True, **file_request(target)})
    assert result["ok"] is False and result["code"] == "exists" and result["changed"] is False and result["mode"] == "persistent"
    assert_no_secret(result)
    assert item.home.world.devices_file.exists()  # 消していない


# ---- ②③から①へ戻す ----
def test_file_to_persistent_goes_through_the_import_confirmation_and_returns_the_content_to_the_local_settings(setup, tmp_path: Path):
    last = make_file(tmp_path, kinds=bundles.ALL_KINDS, confirm=False)  # 下げた値（東京の危険を承認しない）が入っているファイル
    item = setup(STORAGE_FILE, last)
    assert item.api.storage_unlock(PASSPHRASE)["ok"] is True
    token = item.api.storage_mode_plan("persistent")["token"]
    preview = item.api.storage_mode_apply({"token": token})  # 1回目：手元を置き換える前に、中身を見せるだけ
    assert preview["ok"] is True and preview["applied"] is False and preview["restore_preview"] is True and preview["restore_token"]
    assert preview["needs_confirm"] is True and preview["preview"]["devices"]["added"] and preview["kind_labels"]["devices"]
    assert_no_secret(preview)
    assert not item.home.world.devices_file.exists() and memory.is_active()  # まだ何も変わっていない
    first = item.api.storage_mode_apply({"restore_token": preview["restore_token"], "confirmed": False})  # 「戻す」を押した2回目
    assert first["ok"] is True and first["applied"] is False and first["confirm"] is True and first["restore_token"]
    assert first["title"] == "ローカルへ戻す確認" and first["apply_text"] == "戻す" and "バックアップ" in first["intro"]
    assert first["items"] or first["host_keys_added"]
    assert_no_secret(first)
    assert not item.home.world.devices_file.exists() and memory.is_active()  # 確認の窓の前も、何も変わっていない
    done = item.api.storage_mode_apply({"restore_token": first["restore_token"], "confirmed": True})
    assert done["ok"] is True and done["applied"] is True and done["mode"] == "persistent" and done["state"] == "persistent"
    assert_no_secret(done)
    assert not memory.is_active() and not item.secrets.uses_memory
    assert {d.name for d in load_devices(item.home.paths.devices_file).devices} == {"core1", "hq1", "osaka1"}
    assert {c.name for c in load_credentials(item.home.credentials_file)} == {"lab-cred", "key-cred"}
    assert item.home.known_hosts() and item.home.secrets()[credential_username("lab-cred", "login")] == LOGIN_SECRET  # 保管庫へ戻る
    assert any(item.home.paths.backup_dir.glob("*.cpconf"))  # 手元へ戻すときは、控えを残す
    assert load_config(item.home.paths.config_file).storage == load_config(item.home.paths.config_file).storage.__class__("persistent", "")
    kinds = item.home.world.audit_kinds()
    assert "config_imported" in kinds and "storage_mode_changed" in kinds
    imported = [e for e in item.home.world.audit_entries() if e["kind"] == "config_imported"][-1]["payload"]
    assert imported["file"] == "last.cpconf"  # ②なら、そのファイルの名前


def test_the_restore_confirmation_must_be_passed_and_the_token_works_once(setup, tmp_path: Path):
    last = make_file(tmp_path, kinds=bundles.ALL_KINDS, confirm=False)
    item = setup(STORAGE_FILE, last)
    assert item.api.storage_unlock(PASSPHRASE)["ok"] is True
    preview = item.api.storage_mode_apply({"token": item.api.storage_mode_plan("persistent")["token"]})
    token = preview["restore_token"]
    skipped = item.api.storage_mode_apply({"restore_token": token, "confirmed": True})  # 確認の窓を通らずに、確かめた印だけ付けても断る
    assert skipped["ok"] is False and skipped["code"] == "confirm_required" and not item.home.world.devices_file.exists()
    assert item.api.storage_mode_apply({"restore_token": token, "confirmed": False})["confirm"] is True
    wrong = item.api.storage_mode_apply({"restore_token": "wrong", "confirmed": True})
    assert wrong["ok"] is False and wrong["code"] == "plan_invalid"
    assert item.api.storage_mode_apply({"restore_token": token, "confirmed": True})["ok"] is True
    again = item.api.storage_mode_apply({"restore_token": token, "confirmed": True})
    assert again["ok"] is False and again["code"] == "invalid_state"  # もう①に戻っている（札があっても、戻すものが無い）


def test_a_change_after_the_confirmation_stops_the_restore(setup, tmp_path: Path):
    last = make_file(tmp_path, kinds=bundles.ALL_KINDS, confirm=False)
    item = setup(STORAGE_FILE, last)
    assert item.api.storage_unlock(PASSPHRASE)["ok"] is True
    preview = item.api.storage_mode_apply({"token": item.api.storage_mode_plan("persistent")["token"]})
    first = item.api.storage_mode_apply({"restore_token": preview["restore_token"], "confirmed": False})
    assert item.api.folder_add("", "確認のあとに足した")["ok"] is True  # メモリの中身が変わる
    stopped = item.api.storage_mode_apply({"restore_token": first["restore_token"], "confirmed": True})
    assert stopped["ok"] is False and stopped["code"] == "stale"
    assert memory.is_active() and not item.home.world.devices_file.exists() and item.session.mode == STORAGE_FILE


def test_memory_to_persistent_without_a_confirmation_need_returns_the_content_at_once(setup):
    item = setup(STORAGE_MEMORY)
    assert item.api.folder_add("", "新規")["ok"] is True  # 保護された設定は「親を引き継ぐ」のまま（確認は要らない）
    token = item.api.storage_mode_plan("persistent")["token"]
    preview = item.api.storage_mode_apply({"token": token})
    assert preview["restore_preview"] is True and preview["needs_confirm"] is False and not item.home.world.devices_file.exists()
    done = item.api.storage_mode_apply({"restore_token": preview["restore_token"], "confirmed": False})  # 確認の窓が要らないので、「戻す」で戻る
    assert done["ok"] is True and done["applied"] is True and done["mode"] == "persistent"
    assert [f.name for f in load_devices(item.home.paths.devices_file).roots] == ["シリアル", "新規"]  # REQ-80：メモリで始めたときに足した「シリアル」も戻る
    imported = [e for e in item.home.world.audit_entries() if e["kind"] == "config_imported"][-1]["payload"]
    assert imported["file"] == "memory"  # ③なら memory


def test_the_restore_shows_what_would_disappear_when_the_memory_is_empty_and_changes_nothing_until_asked(setup):
    """残しておいた手元の設定があるのに、③で起動し直してメモリが空のまま①へ戻そうとしたとき、消えるものが見える（見せずに置き換えない）。"""
    item = setup(STORAGE_MEMORY, fill=True)  # 手元に、機器3台・資格情報2件・登録コマンドなどが残っている。③のメモリは空
    assert load_devices(item.home.paths.devices_file).devices == []
    token = item.api.storage_mode_plan("persistent")["token"]
    preview = item.api.storage_mode_apply({"token": token})
    assert preview["ok"] is True and preview["restore_preview"] is True and preview["applied"] is False
    assert set(preview["preview"]["devices"]["removed"]) == {"core1", "hq1", "osaka1"}
    assert set(preview["preview"]["credentials"]["removed"]) == {"lab-cred", "key-cred"}
    assert item.home.world.devices_file.exists() and item.home.credentials_file.exists() and memory.is_active()  # 手元はそのまま
    assert len(item.home.secrets()) == 3
    assert [e for e in item.home.world.audit_entries() if e["kind"] == "config_imported"] == []
    # やめると、見せた中身は捨てられる（そのあとの「戻す」は断られる）
    assert item.api.config_import_cancel()["ok"] is True
    gone = item.api.storage_mode_apply({"restore_token": preview["restore_token"], "confirmed": False})
    assert gone["ok"] is False and gone["code"] == "plan_invalid" and item.home.world.devices_file.exists()


def test_the_view_has_the_password_advice_for_the_create_file_window(setup, tmp_path: Path):
    from commandpilot.safety.storage import switch

    item = setup(STORAGE_FILE, tmp_path / "gone.cpconf")
    assert item.api.storage_view()["password_advice"] == switch.PASSWORD_ADVICE == item.api.app_info()["storage"]["password_advice"]


# ---- ②③での取り込み・書き出し ----
def test_import_in_the_file_mode_writes_to_memory_keeps_no_backup_and_writes_back_once(setup, tmp_path: Path):
    last = make_file(tmp_path / "a")
    item = setup(STORAGE_FILE, last)
    assert item.api.storage_unlock(PASSPHRASE)["ok"] is True
    other = make_file(tmp_path / "b", "other.cpconf")
    writes = lambda: len([e for e in item.home.world.audit_entries() if e["kind"] == "storage_file_written"])  # noqa: E731
    before = writes()
    preview = item.api.config_import_preview({"file": str(other), "passphrase": PASSPHRASE})
    assert preview["ok"] is True
    applied = item.api.config_import(preview["token"], False)
    if applied.get("confirm"):
        assert "バックアップをローカルに保存しません" in applied["intro"]  # 確認の窓の文から、控えの説明を外す
        applied = item.api.config_import(preview["token"], True)
    assert applied["ok"] is True and applied["outcome"]["backup"] == "" and applied["outcome"]["backup_path"] == ""
    assert not item.home.paths.backup_dir.exists()
    assert writes() == before + 1  # まとめて、最後に1回だけ書き戻す
    assert not item.home.world.devices_file.exists()


def test_export_in_the_memory_mode_is_made_from_the_memory(setup, tmp_path: Path):
    item = setup(STORAGE_MEMORY)
    assert item.api.folder_add("", "新規")["ok"] is True
    out = tmp_path / "out.cpconf"
    result = item.api.config_export(file_request(out))
    assert result["ok"] is True and "新規" in json.dumps(decode(out)["devices"], ensure_ascii=False)


# ---- 閉じる ----
def test_closing_the_file_mode_blocks_the_first_time_tells_where_and_closes_after_the_close_button(setup, tmp_path: Path):
    last = make_file(tmp_path)
    item = setup(STORAGE_FILE, last)
    assert item.api.storage_unlock(PASSPHRASE)["ok"] is True
    assert item.api.folder_add("", "新規")["ok"] is True
    assert item.api._on_closing() is False  # 1回目は、閉じるのを止める
    assert wait_for(lambda: item.rig.screen.of("storage_closing"))
    event = item.rig.screen.of("storage_closing")[-1]
    report = event["report"]
    assert report["saved"] is True and report["file"] == str(last) and report["folder"] == str(last.parent)
    assert report["message"].startswith(f"最新の設定を {last} にエクスポートしました。必要に応じて、このファイルを端末の外の保管先へ移してください")
    assert not any(name.lower() in report["message"].lower() for name in ("Google", "Dropbox", "OneDrive", "iCloud", "Box", "SharePoint"))
    assert_no_secret(event)
    assert item.api._on_closing() is False  # 「閉じる」を押すまで、何度でも止める
    assert item.closed == 0
    # 開いている端末（後始末が済むと閉じられる）。Mac の destroy は「閉じる前」の知らせを通らないので、「閉じる」の中で後始末が済まなければならない
    closed_terminals: list[int] = []
    item.api._live[99] = types.SimpleNamespace(opened=types.SimpleNamespace(close=lambda: closed_terminals.append(1)))
    assert item.api.storage_close()["ok"] is True
    assert wait_for(lambda: item.closed == 1)  # 窓を閉じる
    assert closed_terminals == [1]  # 端末を閉じた（端末ログの最後はここで書かれる）。「閉じる前」の知らせを呼び直さなくても
    assert wait_for(lambda: not item.rig.notifier.thread.is_alive())  # 画面への知らせも止まった
    assert item.api._on_closing() is True  # 「閉じる前」の知らせが来ても（Windows）、後始末が二重に困らず、閉じてよい
    assert "新規" in json.dumps(decode(last)["devices"], ensure_ascii=False)


def test_closing_with_no_write_target_tells_the_settings_will_be_forgotten(setup, tmp_path: Path):
    item = setup(STORAGE_FILE, tmp_path / "gone.cpconf")
    assert item.api.storage_start_empty()["ok"] is True
    assert item.api._on_closing() is False
    report = item.rig.screen.of("storage_closing")[-1]["report"] if wait_for(lambda: item.rig.screen.of("storage_closing")) else {}
    assert report["saved"] is False and report["file"] == "" and "閉じると今の設定は消えます" in report["message"]


@pytest.mark.parametrize("mode", [STORAGE_PERSISTENT, STORAGE_MEMORY])
def test_closing_the_other_modes_is_not_stopped(setup, mode: str):
    item = setup(mode)
    assert item.api._on_closing() is True and item.rig.screen.of("storage_closing") == []


def test_open_folder_opens_the_folder_of_the_file(setup, tmp_path: Path):
    last = make_file(tmp_path)
    item = setup(STORAGE_FILE, last)
    assert item.api.storage_unlock(PASSPHRASE)["ok"] is True
    result = item.api.storage_open_folder()
    assert result["ok"] is True and item.rig.opened_folders == [last.parent]
    nothing = setup(STORAGE_PERSISTENT)
    assert nothing.api.storage_open_folder()["ok"] is False


def test_the_returned_values_never_hold_a_passphrase_or_a_secret(setup, tmp_path: Path):
    last = make_file(tmp_path, kinds=bundles.ALL_KINDS)
    item = setup(STORAGE_FILE, last)
    results = [item.api.app_info(), item.api.storage_view(), item.api.storage_unlock(WRONG), item.api.storage_unlock(PASSPHRASE),
               item.api.storage_mode_plan("memory"), item.api.storage_retry(), item.api.credentials_list()]
    assert_no_secret(results)
    assert_no_secret(item.rig.screen.events)
