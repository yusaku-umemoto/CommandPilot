"""設定の書き出し・取り込みの画面の口（REQ-32）：書き出す・中身を見る・取り込む・取りやめる・ファイルを選ぶ。値はすべて架空。keyring はメモリ。

画面の操作は口の関数を直接呼んで確かめる（窓を開くテストは ``ui`` の印）。
"""

from __future__ import annotations

import json
import types
from pathlib import Path

import pytest

from commandpilot.gui import launch
from commandpilot.gui.bridge import PUBLIC_NAMES
from commandpilot.safety.transfer.exporting import export_config
from commandpilot.settings.credentials.book import load_credentials
from commandpilot.settings.devices.store import load_devices
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.settings.transfer import cpconf
from tests.gui.helpers import Rig
from tests.transfer_support import (
    ENABLE_SECRET,
    FAST_KDF,
    LOGIN_SECRET,
    NOW,
    PASSPHRASE,
    PHRASE_SECRET,
    Home,
)

SECRETS = (LOGIN_SECRET, ENABLE_SECRET, PHRASE_SECRET, PASSPHRASE)


@pytest.fixture
def source(tmp_path: Path) -> Home:
    return Home(tmp_path / "a").fill()


@pytest.fixture
def exported(source: Home, tmp_path: Path) -> Path:
    return export_config(source.paths, tmp_path / "from-a.cpconf", bundles.DEFAULT_KINDS, PASSPHRASE, audit=source.audit("gui"),
                         store=source.store, now=NOW, kdf=FAST_KDF).path


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path / "me")  # Rig の既定の置き場所（settings/・data/）と同じ並び


@pytest.fixture
def rig(home: Home, tmp_path: Path):
    chosen: list[tuple[str, str]] = []
    r = Rig(tmp_path / "me", devices_file=home.paths.devices_file, credentials_file=home.credentials_file,
            commands_file=home.commands_file, secret_store=home.store,
            file_chooser=lambda mode, current: chosen.append((mode, current)) or str(tmp_path / "chosen.cpconf"))
    r.chosen = chosen  # type: ignore[attr-defined]
    yield r
    r.close()


def export(rig: Rig, tmp_path: Path, **overrides) -> dict:
    request = {"file": str(tmp_path / "out.cpconf"), "kinds": list(bundles.DEFAULT_KINDS), "encrypt": True,
               "passphrase": PASSPHRASE, "passphrase_again": PASSPHRASE}
    request.update(overrides)
    return rig.api.config_export(request)


def assert_no_secret(value: object) -> None:
    text = json.dumps(value, ensure_ascii=False)
    for secret in SECRETS:
        assert secret not in text


# ---- 公開の口 ----
def test_the_five_new_doors_are_public():
    for name in ("config_export", "config_import_preview", "config_import", "config_import_cancel", "config_choose_file"):
        assert name in PUBLIC_NAMES
    assert len(PUBLIC_NAMES) == 138


# ---- ファイルを選ぶ ----
def test_choosing_a_file_passes_the_mode_and_the_current_place_to_the_dialog(rig: Rig, tmp_path: Path):
    result = rig.api.config_choose_file("save", "old.cpconf")
    assert result == {"ok": True, "path": str(tmp_path / "chosen.cpconf")} and rig.chosen == [("save", "old.cpconf")]  # type: ignore[attr-defined]
    assert rig.api.config_choose_file("delete", "")["ok"] is False


def test_without_a_dialog_the_door_says_so(tmp_path: Path):
    r = Rig(tmp_path)
    try:
        assert r.api.config_choose_file("open", "")["code"] == "unavailable"
    finally:
        r.close()


# ---- 書き出し ----
def test_export_writes_an_encrypted_file_and_the_audit_entrance_is_the_screen(rig: Rig, source: Home, home: Home, tmp_path: Path):
    source.paths  # noqa: B018 - 手元（home）に設定を入れる
    home.fill()
    result = export(rig, tmp_path)
    assert result["ok"] is True and result["encrypted"] is True and result["name"] == "out.cpconf"
    assert result["contents"] == ["devices", "credentials", "host_keys", "commands"] and result["missing_secrets"] == 0
    assert_no_secret(result)
    content = cpconf.decode((tmp_path / "out.cpconf").read_bytes(), PASSPHRASE)[1]
    assert "passwords" not in content
    last = home.world.audit_entries()[-1]
    assert last["kind"] == "config_exported" and last["actor"]["entrance"] == "gui"


def test_export_with_passwords_and_the_vault_is_used(rig: Rig, home: Home, tmp_path: Path):
    home.fill()
    result = export(rig, tmp_path, kinds=list(bundles.ALL_KINDS))
    assert result["ok"] is True
    assert cpconf.decode((tmp_path / "out.cpconf").read_bytes(), PASSPHRASE)[1]["passwords"]["lab-cred"]["login"] == LOGIN_SECRET
    assert_no_secret(result)


def test_two_different_passphrases_write_nothing(rig: Rig, home: Home, tmp_path: Path):
    home.fill()
    result = export(rig, tmp_path, passphrase_again="fake-another-phrase")
    assert result["ok"] is False and result["code"] == "passphrase_mismatch"
    assert not (tmp_path / "out.cpconf").exists()
    assert_no_secret(result)
    assert "fake-another-phrase" not in json.dumps(result)


@pytest.mark.parametrize("overrides", [{"passphrase": "short", "passphrase_again": "short"}, {"passphrase": 1}, {"kinds": []},
                                       {"kinds": ["passwords"]}, {"file": ""}, {"encrypt": "yes"}])
def test_bad_export_requests_are_refused(rig: Rig, home: Home, tmp_path: Path, overrides: dict):
    home.fill()
    assert export(rig, tmp_path, **overrides)["ok"] is False
    assert not (tmp_path / "out.cpconf").exists()
    assert rig.api.config_export("not a dict")["ok"] is False  # type: ignore[arg-type]


def test_not_encrypting_needs_the_confirmed_mark(rig: Rig, home: Home, tmp_path: Path):
    home.fill()
    refused = export(rig, tmp_path, encrypt=False)
    assert refused["ok"] is False and refused["code"] == "plain_unconfirmed" and not (tmp_path / "out.cpconf").exists()
    done = export(rig, tmp_path, encrypt=False, confirm_plain=True)
    assert done["ok"] is True and done["encrypted"] is False
    assert json.loads((tmp_path / "out.cpconf").read_text("utf-8"))["encrypted"] is False


def test_an_existing_file_is_asked_about_and_overwritten_only_when_told(rig: Rig, home: Home, tmp_path: Path):
    home.fill()
    assert export(rig, tmp_path)["ok"] is True
    before = (tmp_path / "out.cpconf").read_bytes()
    again = export(rig, tmp_path)
    assert again["ok"] is False and again["code"] == "exists" and (tmp_path / "out.cpconf").read_bytes() == before
    # 上書きは、保存の窓（OS が上書きを確かめる）で選んだファイルにだけできる。打ったパスへの上書きは断る（画面の申告だけで書き換えさせない）
    refused = export(rig, tmp_path, overwrite=True)
    assert refused["ok"] is False and refused["code"] == "overwrite_not_chosen" and (tmp_path / "out.cpconf").read_bytes() == before
    chosen = tmp_path / "chosen.cpconf"
    chosen.write_bytes(before)
    assert rig.api.config_choose_file("save", "")["path"] == str(chosen)
    assert export(rig, tmp_path, file=str(chosen), overwrite=True)["ok"] is True and chosen.read_bytes() != before


def test_an_unusable_place_for_the_files_is_refused_without_a_crash(tmp_path: Path):
    r = Rig(tmp_path)  # 資格情報・登録コマンドの場所が無い
    try:
        result = r.api.config_export({"file": str(tmp_path / "x.cpconf"), "kinds": ["devices"], "encrypt": False, "confirm_plain": True})
        assert result["ok"] is False and result["code"] == "settings_error"
        assert r.api.config_import_preview({"file": "x"})["code"] == "settings_error"
    finally:
        r.close()


# ---- 取り込み：見る ----
def test_the_preview_shows_what_changes_and_returns_no_secret(rig: Rig, exported: Path, home: Home):
    before = home.snapshot()
    result = rig.api.config_import_preview({"file": str(exported), "passphrase": PASSPHRASE})
    assert result["ok"] is True and result["token"] and result["encrypted"] is True and result["needs_confirm"] is True
    preview = result["preview"]
    assert preview["devices"]["added"] == ["core1", "hq1", "osaka1"] and preview["host_keys"]["added"]
    assert set(result["kind_labels"]) == set(bundles.ALL_KINDS)
    assert_no_secret(result)
    assert home.snapshot() == before  # 見るだけでは何も書かない


def test_a_wrong_passphrase_or_a_missing_one_is_refused_and_nothing_is_kept(rig: Rig, exported: Path, home: Home):
    before = home.snapshot()
    wrong = rig.api.config_import_preview({"file": str(exported), "passphrase": "fake-wrong-phrase"})
    assert wrong["ok"] is False and wrong["code"] == "wrong_passphrase" and "fake-wrong-phrase" not in json.dumps(wrong)
    assert rig.api.config_import_preview({"file": str(exported)})["code"] == "passphrase_required"
    assert rig.api.config_import("any-token")["code"] == "plan_invalid"
    assert home.snapshot() == before


def test_a_broken_or_missing_file_is_refused_with_a_reason(rig: Rig, tmp_path: Path):
    broken = tmp_path / "b.cpconf"
    broken.write_text("{no", encoding="utf-8")
    assert rig.api.config_import_preview({"file": str(broken)})["code"] == "invalid_file"
    assert rig.api.config_import_preview({"file": str(tmp_path / "nothing.cpconf")})["code"] == "read_error"
    assert rig.api.config_import_preview({"file": ""})["ok"] is False and rig.api.config_import_preview(None)["ok"] is False  # type: ignore[arg-type]


@pytest.mark.parametrize("depth", [200, 900])
def test_a_deeply_nested_file_is_refused_with_a_reason_the_screen_can_show(rig: Rig, home: Home, tmp_path: Path, depth: int):
    from tests.transfer_support import write_deep_file

    before = home.snapshot()
    for with_commands in (False, True):
        file = write_deep_file(tmp_path / f"deep{with_commands}.cpconf", depth, with_commands=with_commands)
        result = rig.api.config_import_preview({"file": str(file)})
        assert result["ok"] is False and result["code"] == "invalid_file" and result["message"]
        assert "RecursionError" not in result["message"] and ("深すぎ" in result["message"] or "読めません" in result["message"])
    assert home.snapshot() == before


# ---- 場所は名前だけでは受けない ----
def test_a_bare_file_name_is_refused_so_nothing_is_written_to_the_folder_the_app_was_opened_in(rig: Rig, home: Home, exported: Path,
                                                                                               tmp_path: Path, monkeypatch):
    home.fill()
    monkeypatch.chdir(tmp_path)
    before = sorted(p.name for p in tmp_path.iterdir())
    for name in ("設定.cpconf", "sub/設定.cpconf", "./設定.cpconf"):
        result = export(rig, tmp_path, file=name)
        assert result["ok"] is False and result["code"] == "path_not_absolute" and "絶対パス" in result["message"]
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    assert not any(p.suffix == ".cpconf" and p.name.startswith("設定") for p in tmp_path.rglob("*"))
    (tmp_path / "in.cpconf").write_bytes(exported.read_bytes())
    refused = rig.api.config_import_preview({"file": "in.cpconf", "passphrase": PASSPHRASE})  # 起動したフォルダにあっても、名前だけは読まない
    assert refused["ok"] is False and refused["code"] == "path_not_absolute"
    assert rig.api.config_import_preview({"file": str(tmp_path / "in.cpconf"), "passphrase": PASSPHRASE})["ok"] is True


def test_the_result_shows_the_full_path_and_a_home_folder_mark_is_expanded(rig: Rig, home: Home, tmp_path: Path, monkeypatch):
    home.fill()
    monkeypatch.setenv("HOME", str(tmp_path))
    result = export(rig, tmp_path, file="~/home-out.cpconf")
    assert result["ok"] is True and Path(result["file"]).is_absolute() and result["file"] == str(tmp_path / "home-out.cpconf")
    assert (tmp_path / "home-out.cpconf").exists()


def test_the_example_in_the_page_does_not_suggest_a_bare_name():
    html = (Path(launch.__file__).parent / "static" / "index.html").read_text("utf-8")
    assert "設定.cpconf" not in html and html.count("フルパスを入力してください") == 3


# ---- 取り込み：確認を通して書く ----
def test_the_import_asks_for_the_confirmation_first_and_only_the_second_call_writes(rig: Rig, exported: Path, home: Home):
    token = rig.api.config_import_preview({"file": str(exported), "passphrase": PASSPHRASE})["token"]
    before = home.snapshot()
    first = rig.api.config_import(token)
    assert first["ok"] is True and first["applied"] is False and first["confirm"] is True and first["token"] == token
    assert first["title"] and first["intro"] and first["apply_text"] == "インポート"
    assert first["items"] and first["host_keys_added"] and first["lowerings"] == [] and "moves" in first  # 手元は空なので、効く値が下がる行は無い
    assert any(item["setting"] == "must_approve.dangerous" for item in first["items"])
    assert_no_secret(first)
    assert home.snapshot() == before  # 確認を出しただけでは書かない
    done = rig.api.config_import(token, True)
    assert done["ok"] is True and done["applied"] is True
    outcome = done["outcome"]
    assert outcome["steps"] == ["backup", "devices", "credentials", "commands", "host_keys"] and outcome["host_keys_added"] == 2
    assert {item["name"] for item in outcome["missing_passwords"]} == {"lab-cred"}
    assert load_devices(home.paths.devices_file).find_device("core1") is not None
    assert [c.name for c in load_credentials(home.credentials_file)] == ["lab-cred", "key-cred"]
    entries = home.world.audit_entries()
    assert {e["actor"]["entrance"] for e in entries} == {"gui"} and entries[0]["kind"] == "config_imported"
    assert any(e["kind"] == "host_key_accepted" and e["payload"]["source"] == "import" for e in entries)
    assert_no_secret(done)
    assert rig.api.config_import(token, True)["code"] == "plan_invalid"  # 札は1回だけ


def test_confirmed_without_going_through_the_confirmation_is_refused(rig: Rig, exported: Path, home: Home):
    token = rig.api.config_import_preview({"file": str(exported), "passphrase": PASSPHRASE})["token"]
    before = home.snapshot()
    result = rig.api.config_import(token, True)  # 確認の窓を通さずに、いきなり confirmed
    assert result["ok"] is False and result["code"] == "confirm_required" and home.snapshot() == before
    assert rig.api.config_import(token)["confirm"] is True  # 札はまだ使える（確認から進める）


def test_a_wrong_token_and_a_non_text_token_are_refused(rig: Rig, exported: Path, home: Home):
    rig.api.config_import_preview({"file": str(exported), "passphrase": PASSPHRASE})
    before = home.snapshot()
    assert rig.api.config_import("wrong-token", True)["code"] == "plan_invalid"
    assert rig.api.config_import(123, True)["ok"] is False  # type: ignore[arg-type]
    assert home.snapshot() == before


def test_cancel_drops_what_was_seen(rig: Rig, exported: Path, home: Home):
    token = rig.api.config_import_preview({"file": str(exported), "passphrase": PASSPHRASE})["token"]
    assert rig.api.config_import_cancel() == {"ok": True}
    before = home.snapshot()
    assert rig.api.config_import(token, True)["code"] == "plan_invalid" and home.snapshot() == before


def test_the_next_preview_replaces_the_one_before(rig: Rig, exported: Path):
    first = rig.api.config_import_preview({"file": str(exported), "passphrase": PASSPHRASE})["token"]
    second = rig.api.config_import_preview({"file": str(exported), "passphrase": PASSPHRASE})["token"]
    assert first != second
    assert rig.api.config_import(first)["code"] == "plan_invalid"
    assert rig.api.config_import(second)["confirm"] is True


def test_a_failed_preview_also_drops_the_one_before(rig: Rig, exported: Path):
    token = rig.api.config_import_preview({"file": str(exported), "passphrase": PASSPHRASE})["token"]
    assert rig.api.config_import_preview({"file": str(exported), "passphrase": "fake-wrong-phrase"})["ok"] is False
    assert rig.api.config_import(token)["code"] == "plan_invalid"


def test_a_file_changed_after_the_preview_is_refused_and_the_preview_is_dropped(rig: Rig, exported: Path, home: Home):
    token = rig.api.config_import_preview({"file": str(exported), "passphrase": PASSPHRASE})["token"]
    assert rig.api.config_import(token)["confirm"] is True
    home.paths.commands_file.parent.mkdir(parents=True, exist_ok=True)
    home.paths.commands_file.write_text('schema_version = "1"\n', encoding="utf-8")  # 確認を出したあとに、手元が変わった
    result = rig.api.config_import(token, True)
    assert result["ok"] is False and result["code"] == "stale"
    assert rig.api.config_import(token, True)["code"] == "plan_invalid"
    assert not home.paths.devices_file.exists()


def test_an_import_without_a_confirmation_needs_no_second_call(rig: Rig, source: Home, home: Home, tmp_path: Path):
    """保護された設定が変わらず、ホスト鍵の記録も足さないファイルは、1回で取り込める（確認の窓は出ない）。"""
    file = export_config(source.paths, tmp_path / "commands-only.cpconf", ("commands",), None, audit=source.audit("gui"), now=NOW).path
    token = rig.api.config_import_preview({"file": str(file)})["token"]
    done = rig.api.config_import(token)
    assert done["ok"] is True and done["applied"] is True and done["outcome"]["steps"] == ["backup", "commands"]


def test_the_passphrase_is_not_kept_after_the_preview(rig: Rig, exported: Path):
    rig.api.config_import_preview({"file": str(exported), "passphrase": PASSPHRASE})
    assert PASSPHRASE not in repr(vars(rig.api._transfer)) and PASSPHRASE not in repr(rig.api._transfer._import)


# ---- メニュー ----
def test_the_menu_item_tells_the_screen_to_open_the_storage_tab(rig: Rig):
    rig.api._menu_open_settings("export")
    rig.api._menu_open_settings("import")
    rig.notifier.stop()
    events = rig.screen.of("open_settings")
    assert [event["tab"] for event in events] == ["export", "import"]


def test_the_window_menu_has_the_two_items_and_they_call_the_api():
    calls: list[str] = []
    api = types.SimpleNamespace(_menu_open_settings=calls.append)
    menu_module = types.SimpleNamespace(Menu=lambda title, items: (title, items),
                                        MenuAction=lambda title, function: types.SimpleNamespace(title=title, function=function))
    menu = launch.window_menu(types.SimpleNamespace(menu=menu_module), api, "darwin")  # type: ignore[arg-type]
    assert len(menu) == 1 and menu[0][0] == "設定の入出力"
    assert [item.title for item in menu[0][1]] == ["設定をエクスポート…", "設定をインポート…"]
    for item in menu[0][1]:
        item.function()
    assert calls == ["export", "import"]
    assert launch.window_menu(types.SimpleNamespace(menu=menu_module), api, "win32") == []  # type: ignore[arg-type]  # Windows では出さない（決定者 2026-12-04）
    assert launch.window_menu(types.SimpleNamespace(), api, "darwin") == []  # type: ignore[arg-type]
