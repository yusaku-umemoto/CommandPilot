"""機器一覧の資格情報の欄と、自動ログインの聞く形（REQ-23）。値はすべて架空。

- 機器の ``credential``（資格情報の名前）と ``login_prompts``（機器ごとに足す聞く形）、フォルダの ``login_prompts``（下へ引き継ぐ）
- 聞く形は保護された設定：取り込みの列に無く、取り込みと CLI では変えない（書く場所は devices.json だけ）
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.settings.devices import model, table
from commandpilot.settings.devices.importer import run_import
from commandpilot.settings.devices.model import (
    NO_LOGIN_PROMPTS,
    Device,
    DeviceList,
    FieldError,
    Folder,
    LoginPrompts,
)
from commandpilot.settings.devices.store import DevicesFileError, devices_path, load_devices, save_devices, to_data
from commandpilot.settings.devices.table import TableError, read_table
from commandpilot.settings.paths import Locations

HEADER = "名前\tホスト\t方式\tポート\tユーザー名\t文字コード\tフォルダ\t資格情報"


def make(name: str = "core1", kind: str = "telnet", folder: tuple[str, ...] = ("本社",), **kwargs) -> Device:
    values = dict(host="192.0.2.10", kind=kind, port=23, username=None, encoding="utf-8", hostname=None, folder=folder)
    values.update(kwargs)
    return Device(name=name, **values)


@pytest.fixture
def locations(tmp_path: Path) -> Locations:
    settings = tmp_path / "settings"
    return Locations(settings, settings / "config.toml", tmp_path / "data")


def _tsv(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _roundtrip(tmp_path: Path, devices: DeviceList) -> DeviceList:
    path = tmp_path / "devices.json"
    save_devices(path, devices)
    return load_devices(path)


def _write_raw(path: Path, devices: DeviceList, edit) -> Path:
    data = to_data(devices)
    edit(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


# ---- 欄の読み書き（省けば既定） ----


def test_the_new_fields_default_to_none_and_no_prompts():
    device = make()
    assert device.credential is None and device.login_prompts == NO_LOGIN_PROMPTS
    assert Folder("本社").login_prompts is None  # 引き継ぐ


def test_credential_and_prompts_are_written_and_read_back(tmp_path: Path):
    prompts = LoginPrompts(("ID\\s*:",), ("Kennwort\\s*:", "Mot de passe\\s*:"))
    folder = Folder("本社", login_prompts=LoginPrompts(("Benutzer\\s*:",), ()))
    devices = DeviceList(roots=[folder], devices=[make(credential="本社コア用", login_prompts=prompts)])
    loaded = _roundtrip(tmp_path, devices)
    assert loaded.devices[0].credential == "本社コア用" and loaded.devices[0].login_prompts == prompts
    assert loaded.roots[0].login_prompts == LoginPrompts(("Benutzer\\s*:",), ())
    data = json.loads((tmp_path / "devices.json").read_text("utf-8"))
    assert data["devices"][0]["credential"] == "本社コア用"
    assert data["devices"][0]["login_prompts"] == {"username": ["ID\\s*:"], "password": ["Kennwort\\s*:", "Mot de passe\\s*:"]}
    assert data["folders"][0]["login_prompts"] == {"username": ["Benutzer\\s*:"], "password": []}
    assert data["schema_version"] == "1"


def test_writing_puts_out_the_new_fields_for_everything_and_inherit_for_a_plain_folder(tmp_path: Path):
    path = tmp_path / "devices.json"
    save_devices(path, DeviceList(roots=[Folder("本社")], devices=[make()]))
    data = json.loads(path.read_text("utf-8"))
    assert data["devices"][0]["credential"] is None and data["devices"][0]["login_prompts"] == {"username": [], "password": []}
    assert data["folders"][0]["login_prompts"] == "inherit"


def test_old_files_without_the_new_fields_still_load(tmp_path: Path):
    path = _write_raw(tmp_path / "devices.json", DeviceList(roots=[Folder("本社")], devices=[make()]),
                      lambda data: (data["devices"][0].pop("credential"), data["devices"][0].pop("login_prompts"),
                                    data["folders"][0].pop("login_prompts")))
    loaded = load_devices(path)
    assert loaded.devices[0].credential is None and loaded.devices[0].login_prompts == NO_LOGIN_PROMPTS
    assert loaded.roots[0].login_prompts is None


@pytest.mark.parametrize("value", ["bad/name", "a" * 65, "x\ty", 5, ["a"]])
def test_a_bad_credential_name_is_an_error_with_the_place(tmp_path: Path, value):
    path = _write_raw(tmp_path / "devices.json", DeviceList(roots=[Folder("本社")], devices=[make()]),
                      lambda data: data["devices"][0].update(credential=value))
    with pytest.raises(DevicesFileError, match=r"devices\[0\]\.credential"):
        load_devices(path)


def test_the_credential_field_only_checks_the_shape_of_the_name_not_that_it_exists(tmp_path: Path):
    """消した資格情報が残っていても、一覧全体が読めなくなることはない（あるかは、つなぐときに確かめる）。"""
    loaded = _roundtrip(tmp_path, DeviceList(roots=[Folder("本社")], devices=[make(credential="消えた名前")]))
    assert loaded.devices[0].credential == "消えた名前"


def test_the_credential_name_is_put_in_nfkc_form_and_blank_means_none():
    assert model.check_credential_ref("ｃｏｒｅ") == "core" and model.check_credential_ref("  ") is None
    assert model.check_credential_ref(None) is None
    with pytest.raises(FieldError):
        model.check_credential_ref(3)


# ---- 聞く形の確かめ ----


@pytest.mark.parametrize("pattern", [".*", "x*", "(", "[", "", "   ", "\\s*", "(?:)", "a" * 201, "ab\ncd", "ab\x00cd", 5, None])
def test_bad_patterns_are_refused(pattern):
    with pytest.raises(FieldError):
        model.check_login_pattern(pattern)


@pytest.mark.parametrize("pattern", ["Kennwort\\s*:", "ID:", "a" * 200, "(?i)user id", "ログイン名\\s*[:：]"])
def test_good_patterns_are_accepted(pattern):
    assert model.check_login_pattern(pattern) == pattern


def test_the_number_of_patterns_per_kind_is_limited():
    ok = tuple(f"cue{i}:" for i in range(20))
    assert model.check_login_prompts(LoginPrompts(ok, ok)) == LoginPrompts(ok, ok)
    with pytest.raises(FieldError):
        model.check_login_prompts(LoginPrompts(ok + ("one more:",), ()))
    with pytest.raises(FieldError):
        model.check_login_prompts(LoginPrompts((), ok + ("one more:",)))


@pytest.mark.parametrize("where, edit, expected", [
    ("device", lambda d: d["devices"][0]["login_prompts"].update(password=["("]), r"devices\[0\]\.login_prompts\.password"),
    ("device", lambda d: d["devices"][0]["login_prompts"].update(username=[".*"]), r"devices\[0\]\.login_prompts\.username"),
    ("device", lambda d: d["devices"][0].update(login_prompts={"other": []}), r"devices\[0\]\.login_prompts\.other"),
    ("device", lambda d: d["devices"][0].update(login_prompts="inherit"), r"devices\[0\]\.login_prompts"),
    ("device", lambda d: d["devices"][0]["login_prompts"].update(password="Password:"), r"devices\[0\]\.login_prompts\.password"),
    ("folder", lambda d: d["folders"][0].update(login_prompts={"password": ["x*"]}), r"folders\[0\]\.login_prompts\.password"),
    ("folder", lambda d: d["folders"][0].update(login_prompts="parent"), r"folders\[0\]\.login_prompts"),
    ("folder", lambda d: d["folders"][0].update(login_prompts={"username": [5]}), r"folders\[0\]\.login_prompts\.username"),
])
def test_bad_prompts_in_devices_json_are_errors_with_the_place(tmp_path: Path, where, edit, expected):
    path = _write_raw(tmp_path / "devices.json", DeviceList(roots=[Folder("本社")], devices=[make()]), edit)
    with pytest.raises(DevicesFileError, match=expected):
        load_devices(path)


def test_the_error_message_does_not_contain_the_pattern(tmp_path: Path):
    path = _write_raw(tmp_path / "devices.json", DeviceList(roots=[Folder("本社")], devices=[make()]),
                      lambda d: d["devices"][0]["login_prompts"].update(password=["(secret-looking"]))
    with pytest.raises(DevicesFileError) as caught:
        load_devices(path)
    assert "secret-looking" not in str(caught.value)


def test_writing_refuses_bad_prompts(tmp_path: Path):
    devices = DeviceList(roots=[Folder("本社")], devices=[make(login_prompts=LoginPrompts((), (".*",)))])
    with pytest.raises(DevicesFileError):
        save_devices(tmp_path / "devices.json", devices)
    folder = DeviceList(roots=[Folder("本社", login_prompts=LoginPrompts(("(",), ()))], devices=[make()])
    with pytest.raises(DevicesFileError):
        save_devices(tmp_path / "devices.json", folder)


# ---- フォルダの引き継ぎと、機器の形の足し算 ----


def _tree() -> DeviceList:
    leaf = Folder("コア")
    mid = Folder("本社", children=[leaf])
    top = Folder("東京", children=[mid], login_prompts=LoginPrompts(("Top-User:",), ("Top-Pass:",)))
    other = Folder("大阪")
    return DeviceList(roots=[top, other], devices=[
        make("deep", folder=("東京", "本社", "コア")),
        make("none", folder=("大阪",)),
    ])


def test_a_child_folder_inherits_the_parent_prompts():
    devices = _tree()
    assert devices.effective_login_prompts(devices.find_device("deep")) == LoginPrompts(("Top-User:",), ("Top-Pass:",))
    assert devices.effective_login_prompts(devices.find_device("none")) == NO_LOGIN_PROMPTS  # 最上位まで引き継ぐなら空


def test_a_child_folder_with_its_own_prompts_replaces_the_parent_ones():
    devices = _tree()
    devices.roots[0].children[0].children[0].login_prompts = LoginPrompts(("Leaf-User:",), ())
    assert devices.effective_login_prompts(devices.find_device("deep")) == LoginPrompts(("Leaf-User:",), ())
    devices.roots[0].children[0].login_prompts = LoginPrompts((), ("Mid-Pass:",))
    devices.roots[0].children[0].children[0].login_prompts = None  # 葉は引き継ぐ → 一番近い持ち主は中のフォルダ
    assert devices.effective_login_prompts(devices.find_device("deep")) == LoginPrompts((), ("Mid-Pass:",))


def test_an_explicit_empty_setting_stops_the_parent_prompts():
    devices = _tree()
    devices.roots[0].children[0].login_prompts = LoginPrompts()  # 空の並びをはっきり書く
    assert devices.effective_login_prompts(devices.find_device("deep")) == NO_LOGIN_PROMPTS


def test_the_device_prompts_are_added_after_the_folder_prompts():
    devices = _tree()
    devices.devices[0] = replace(devices.devices[0], login_prompts=LoginPrompts(("Dev-User:",), ("Dev-Pass:",)))
    assert devices.effective_login_prompts(devices.devices[0]) == LoginPrompts(
        ("Top-User:", "Dev-User:"), ("Top-Pass:", "Dev-Pass:"))


def test_inheritance_survives_writing_and_reading(tmp_path: Path):
    loaded = _roundtrip(tmp_path, _tree())
    assert loaded.effective_login_prompts(loaded.find_device("deep")) == LoginPrompts(("Top-User:",), ("Top-Pass:",))
    assert loaded.roots[0].children[0].login_prompts is None  # 引き継ぐは引き継ぐのまま


# ---- 保護された設定の台帳 ----


def test_the_ledger_has_both_login_prompts_settings_with_reasons():
    found = {(p.owner, p.field): p for p in model.PROTECTED_SETTINGS}
    assert ("folder", "login_prompts") in found and ("device", "login_prompts") in found
    assert all(found[key].reason for key in (("folder", "login_prompts"), ("device", "login_prompts")))
    assert "パスワード" in found[("folder", "login_prompts")].reason


# ---- 取り込み：資格情報の列だけ。聞く形の列は無い ----


def test_the_import_reads_the_credential_column_in_japanese_and_english(tmp_path: Path):
    ja = read_table(_tsv(tmp_path / "ja.tsv", [HEADER, "a\t192.0.2.1\ttelnet\t\t\t\t本社\t本社コア用"]))
    assert ja.columns[-1] == "credential" and ja.rows[0].cells["credential"] == "本社コア用"
    en = read_table(_tsv(tmp_path / "en.tsv", ["name\thost\tkind\tfolder\tCredential", "a\t192.0.2.1\ttelnet\t本社\tcore"]))
    assert en.columns[-1] == "credential"


def test_importing_stores_the_credential_name_and_normalizes_it(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "in.tsv", [HEADER, "a\t192.0.2.1\ttelnet\t\t\t\t本社\tｃｏｒｅ", "b\t192.0.2.2\tssh\t\tadmin\t\t本社\t"])
    outcome = run_import(source, locations)
    assert outcome.written and outcome.exit_code == 0
    loaded = load_devices(devices_path(locations))
    assert loaded.find_device("a").credential == "core" and loaded.find_device("b").credential is None
    assert loaded.find_device("a").login_prompts == NO_LOGIN_PROMPTS  # 取り込んだ機器は聞く形なし


@pytest.mark.parametrize("name", ["bad/name", "a" * 65, "x\x01y"])
def test_a_bad_credential_name_in_the_table_is_an_import_error_with_the_row_and_column(tmp_path: Path, locations: Locations, name):
    source = _tsv(tmp_path / "in.tsv", [HEADER, f"a\t192.0.2.1\ttelnet\t\t\t\t本社\t{name}"])
    outcome = run_import(source, locations)
    assert not outcome.written and outcome.exit_code == 2
    issue = outcome.plan.errors[0]
    assert issue.row == 2 and issue.column == "認証情報"
    assert not devices_path(locations).exists()


def test_there_is_no_import_column_for_login_prompts(tmp_path: Path):
    assert "login_prompts" not in table.COLUMNS and "login_prompts" not in table.LABELS.values()
    for header in ("聞く形", "login_prompts", "ログインの合図"):
        source = _tsv(tmp_path / "in.tsv", [f"name\thost\tkind\t{header}", "a\t192.0.2.1\ttelnet\tPassword:"])
        with pytest.raises(TableError, match="知らない見出し"):
            read_table(source)


def test_importing_the_same_row_again_is_skipped_even_when_prompts_were_added_by_hand(tmp_path: Path, locations: Locations):
    source = _tsv(tmp_path / "in.tsv", [HEADER, "a\t192.0.2.1\ttelnet\t\t\t\t本社\tcore"])
    assert run_import(source, locations).written
    path = devices_path(locations)
    loaded = load_devices(path)
    loaded.devices[0] = replace(loaded.devices[0], login_prompts=LoginPrompts((), ("Hand-Added:",)))
    save_devices(path, loaded)
    before = path.read_bytes()
    outcome = run_import(source, locations)
    assert [s.name for s in outcome.plan.skipped] == ["a"] and not outcome.plan.existing and not outcome.written
    assert path.read_bytes() == before  # 手で足した聞く形には触れない


def test_a_different_credential_is_listed_as_a_differing_field_and_nothing_changes(tmp_path: Path, locations: Locations):
    first = _tsv(tmp_path / "one.tsv", [HEADER, "a\t192.0.2.1\ttelnet\t\t\t\t本社\told"])
    assert run_import(first, locations).written
    before = devices_path(locations).read_bytes()
    second = _tsv(tmp_path / "two.tsv", [HEADER, "a\t192.0.2.1\ttelnet\t\t\t\t本社\tnew"])
    outcome = run_import(second, locations)
    assert [e.name for e in outcome.plan.existing] == ["a"] and outcome.plan.existing[0].differing == ("認証情報",)
    assert not outcome.written and devices_path(locations).read_bytes() == before
    assert load_devices(devices_path(locations)).find_device("a").credential == "old"


def test_importing_never_changes_the_prompts_of_existing_folders(tmp_path: Path, locations: Locations):
    folder = Folder("本社", login_prompts=LoginPrompts(("Keep-User:",), ("Keep-Pass:",)))
    save_devices(devices_path(locations), DeviceList(roots=[folder], devices=[make("x")]))
    source = _tsv(tmp_path / "in.tsv", [HEADER, "a\t192.0.2.1\ttelnet\t\t\t\t本社\tcore"])
    assert run_import(source, locations).written
    loaded = load_devices(devices_path(locations))
    assert loaded.roots[0].login_prompts == LoginPrompts(("Keep-User:",), ("Keep-Pass:",))
