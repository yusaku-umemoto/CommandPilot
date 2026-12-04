"""gui/credential_use.py と gui/device_request.py の資格情報まわり（REQ-23）の小さなテスト。

機器の欄が先・無ければ資格情報のもの／人に聞く関数の包み方／ログインの見張りへの指定／接続の要求に付く資格情報の使い方。値は架空。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.gui.credential_use import (
    CredentialLookup,
    StageCredential,
    build_login_spec,
    identify_hop,
    wrap_prompts,
)
from commandpilot.gui.device_request import PARAM_DEVICE_NAME, request_from_device
from commandpilot.gui.form import FormError
from commandpilot.settings.credentials.book import Credential, CredentialBook
from commandpilot.settings.credentials.errors import KeyringUnavailable
from commandpilot.settings.devices.model import DeviceList, Folder, LoginPrompts
from commandpilot.terminal.ssh_errors import StageInfo
from commandpilot.terminal.ssh_open import SshPrompts
from tests.gui.test_bridge_devices import device, write_list

PASSWORD = "Fake-Use-Pass-1"  # 架空
ENABLE = "Fake-Use-Enable-2"
PASSPHRASE = "Fake-Use-Phrase-3"

LAB = Credential("lab", "labuser", "password", None, True)
KEY = Credential("keycred", "keyuser", "key_file", "~/.ssh/id_fake", False)


def stage(index: int, count: int = 2) -> StageInfo:
    return StageInfo(index, count, f"sw{index}", f"192.0.2.{index}:22")


# ---- identify_hop ----


def test_the_device_username_and_key_file_come_first_and_the_credential_fills_the_gaps():
    lookup = CredentialLookup((LAB, KEY))
    own = identify_hop(device("a", "ssh", "192.0.2.1", 22, username="devuser", key_file="~/.ssh/id_dev", credential="keycred"), lookup)
    assert (own.username, own.key_file) == ("devuser", "~/.ssh/id_dev")
    assert own.stage == StageCredential("keycred", "~/.ssh/id_fake") and own.notice is None
    filled = identify_hop(device("b", "ssh", "192.0.2.2", 22, credential="keycred"), lookup)
    assert (filled.username, filled.key_file) == ("keyuser", "~/.ssh/id_fake")
    password_only = identify_hop(device("c", "ssh", "192.0.2.3", 22, credential="lab"), lookup)
    assert (password_only.username, password_only.key_file) == ("labuser", None)
    assert password_only.stage == StageCredential("lab", None) and password_only.credential == LAB


def test_a_device_without_a_credential_uses_only_its_own_fields():
    hop = identify_hop(device("a", "ssh", "192.0.2.1", 22, username="devuser"), CredentialLookup((LAB,)))
    assert (hop.username, hop.key_file, hop.credential, hop.notice) == ("devuser", None, None, None)
    assert hop.stage == StageCredential(None, None)


def test_a_missing_credential_name_gives_a_notice_and_no_credential_and_the_lookup_ignores_case():
    hop = identify_hop(device("sw9", "ssh", "192.0.2.9", 22, username="devuser", credential="nothere"), CredentialLookup((LAB,)))
    assert hop.credential is None and hop.stage == StageCredential(None, None) and hop.username == "devuser"
    assert "認証情報「nothere」がありません" in hop.notice and "sw9" in hop.notice
    assert CredentialLookup((LAB,)).find("LAB") == LAB and CredentialLookup((LAB,)).find(None) is None


# ---- wrap_prompts ----


def make_base(asked: list):
    def password(info):
        asked.append(("password", info.index))
        return "ASKED-PASSWORD"

    def passphrase(info, path):
        asked.append(("passphrase", path))
        return "ASKED-PASSPHRASE"

    def interactive(info, title, instructions, questions):
        return ["x"]

    return SshPrompts(password=password, passphrase=passphrase, keyboard_interactive=interactive)


def test_a_stored_password_is_returned_without_asking_and_the_other_stage_is_asked():
    asked: list = []
    store = {("lab", "login"): PASSWORD}
    wrapped = wrap_prompts(make_base(asked), (StageCredential("lab"), StageCredential(None)),
                           lambda name, secret_type: store.get((name, secret_type)))
    assert wrapped.password(stage(1)) == PASSWORD and asked == []
    assert wrapped.password(stage(2)) == "ASKED-PASSWORD" and asked == [("password", 2)]
    assert wrapped.password(stage(5)) == "ASKED-PASSWORD"  # 段の数の外は、人に聞く


def test_a_password_that_cannot_be_read_goes_to_the_base_and_is_told_once_without_the_error_text():
    told: list[str] = []
    asked: list = []

    def broken(name, secret_type):
        raise KeyringUnavailable("cred/lab/login", "KeyringError")

    wrapped = wrap_prompts(make_base(asked), (StageCredential("lab"),), broken, told.append)
    assert wrapped.password(stage(1, 1)) == "ASKED-PASSWORD" and wrapped.password(stage(1, 1)) == "ASKED-PASSWORD"
    assert len(told) == 1 and "lab" in told[0] and "KeyringError" not in told[0] and "cred/" not in told[0]
    missing = wrap_prompts(make_base([]), (StageCredential("lab"),), lambda name, secret_type: None)
    assert missing.password(stage(1, 1)) == "ASKED-PASSWORD"


def test_the_stored_password_is_not_used_for_a_key_file_stage_and_the_passphrase_only_for_the_same_key_file():
    asked: list = []
    store = {("keycred", "login"): PASSWORD, ("keycred", "ssh_key_passphrase"): PASSPHRASE}
    wrapped = wrap_prompts(make_base(asked), (StageCredential("keycred", "~/.ssh/id_fake"),),
                           lambda name, secret_type: store.get((name, secret_type)))
    assert wrapped.password(stage(1, 1)) == "ASKED-PASSWORD"  # 鍵ファイルの資格情報のパスワードは自動では使わない
    assert wrapped.passphrase(stage(1, 1), "~/.ssh/id_fake") == PASSPHRASE
    assert wrapped.passphrase(stage(1, 1), "~/.ssh/id_other") == "ASKED-PASSPHRASE"  # 別の鍵は人に聞く
    assert asked == [("password", 1), ("passphrase", "~/.ssh/id_other")]


def test_keyboard_interactive_is_not_wrapped_and_a_missing_base_returns_none():
    base = make_base([])
    wrapped = wrap_prompts(base, (StageCredential("lab"),), lambda name, secret_type: None)
    assert wrapped.keyboard_interactive is base.keyboard_interactive  # 保存したパスワードを自動では答えない
    bare = wrap_prompts(SshPrompts(), (StageCredential("lab"),), lambda name, secret_type: None)
    assert bare.password(stage(1, 1)) is None and bare.passphrase(stage(1, 1), "k") is None and bare.keyboard_interactive is None


# ---- build_login_spec ----


def devices_with(*items, folder: Folder | None = None) -> DeviceList:
    return DeviceList(roots=[folder or Folder("検証")], devices=list(items))


def reader(name: str, secret_type: str):
    return {"login": PASSWORD, "enable": ENABLE}.get(secret_type)


def test_a_telnet_device_gets_the_auto_login_spec_with_folder_and_device_patterns():
    folder = Folder("検証", login_prompts=LoginPrompts(("u1",), ("p1",)))
    tel = device("tel", "telnet", "192.0.2.1", 23, credential="lab", login_prompts=LoginPrompts(("u2",), ("p2",)))
    devices = devices_with(tel, folder=folder)
    spec = build_login_spec(devices, tel, identify_hop(tel, CredentialLookup((LAB,))), reader)
    assert spec.auto is True and spec.credential == "lab" and spec.username == "labuser"
    assert spec.username_patterns == ("u1", "u2") and spec.password_patterns == ("p1", "p2")  # フォルダの形が先、機器の形があと
    assert spec.read_password() == PASSWORD and spec.read_enable() == ENABLE


def test_the_device_username_wins_in_the_spec_and_a_credential_without_enable_has_no_enable_reader():
    plain = Credential("plain", "plainuser", "password", None, False)
    tel = device("tel", "telnet", "192.0.2.1", 23, username="devuser", credential="plain")
    spec = build_login_spec(devices_with(tel), tel, identify_hop(tel, CredentialLookup((plain,))), reader)
    assert spec.username == "devuser" and spec.read_enable is None and spec.read_password() == PASSWORD


def test_a_serial_device_is_like_telnet_and_a_key_file_credential_has_no_password_reader():
    console = device("console", "serial", "COM3", 9600, credential="lab")
    spec = build_login_spec(devices_with(console), console, identify_hop(console, CredentialLookup((LAB,))), reader)
    assert spec.auto is True and spec.read_password is not None
    keyed = device("console2", "serial", "COM4", 9600, credential="keycred")
    spec2 = build_login_spec(devices_with(keyed), keyed, identify_hop(keyed, CredentialLookup((KEY,))), reader)
    assert spec2.auto is True and spec2.read_password is None and spec2.username == "keyuser"


def test_an_ssh_device_gets_a_spec_only_for_the_enable_password_and_never_auto_login():
    ssh = device("ssh1", "ssh", "192.0.2.1", 22, credential="lab")
    spec = build_login_spec(devices_with(ssh), ssh, identify_hop(ssh, CredentialLookup((LAB,))), reader)
    assert spec.auto is False and spec.read_password is None and spec.read_enable() == ENABLE
    assert spec.username_patterns == () and spec.password_patterns == ()
    no_enable = Credential("lab2", "u", "password", None, False)
    ssh2 = device("ssh2", "ssh", "192.0.2.2", 22, credential="lab2")
    assert build_login_spec(devices_with(ssh2), ssh2, identify_hop(ssh2, CredentialLookup((no_enable,))), reader) is None


def test_a_device_without_a_found_credential_has_no_spec():
    tel = device("tel", "telnet", "192.0.2.1", 23, credential="nothere")
    assert build_login_spec(devices_with(tel), tel, identify_hop(tel, CredentialLookup((LAB,))), reader) is None
    bare = device("tel2", "telnet", "192.0.2.2", 23)
    assert build_login_spec(devices_with(bare), bare, identify_hop(bare, CredentialLookup((LAB,))), reader) is None


# ---- request_from_device ----


def params(name: str) -> dict:
    return {PARAM_DEVICE_NAME: name, "columns": 80, "rows": 24}


def book_for(tmp_path: Path) -> tuple[CredentialBook, Path]:
    devices_file = tmp_path / "settings" / "devices.json"
    return CredentialBook(tmp_path / "settings" / "credentials.toml", devices_file), devices_file


def test_the_request_carries_one_stage_per_hop_the_login_spec_and_no_secret(tmp_path):
    devices = [device("bastion", "ssh", "192.0.2.1", 22, credential="jump"),
               device("core", "ssh", "192.0.2.2", 22, credential="lab", jump_hosts=("bastion",))]
    path = write_list(tmp_path, devices)
    book, _ = book_for(tmp_path)
    book.add("jump", "jumpuser", "password", "Fake-Jump-Pass-9")
    book.add("lab", "labuser", "password", PASSWORD, enable=ENABLE)
    request = request_from_device(params("core"), path, book)
    use = request.credentials
    assert use is not None and use.stages == (StageCredential("jump", None), StageCredential("lab", None)) and use.notices == ()
    assert request.target.username == "labuser" and [j.username for j in request.target.jumps] == ["jumpuser"]
    assert use.login is not None and use.login.auto is False and use.login.read_enable() == ENABLE
    assert use.read("lab", "login") == PASSWORD
    for secret in (PASSWORD, ENABLE, "Fake-Jump-Pass-9"):
        assert secret not in repr(request) and secret not in repr(use)
    assert request.password == ""


def test_a_missing_credential_is_a_notice_and_the_other_fields_still_work(tmp_path):
    path = write_list(tmp_path, [device("tel", "telnet", "192.0.2.1", 23, credential="nothere")])
    book, _ = book_for(tmp_path)
    request = request_from_device(params("tel"), path, book)
    assert request.credentials.stages == (StageCredential(None, None),) and request.credentials.login is None
    assert len(request.credentials.notices) == 1 and "認証情報「nothere」がありません" in request.credentials.notices[0]


def test_an_ssh_device_without_any_username_says_so_in_the_message(tmp_path):
    path = write_list(tmp_path, [device("ssh1", "ssh", "192.0.2.1", 22, credential="nothere")])
    book, _ = book_for(tmp_path)
    with pytest.raises(FormError) as caught:
        request_from_device(params("ssh1"), path, book)
    assert "ssh1" in str(caught.value) and "認証情報" in str(caught.value)


def test_without_a_book_the_request_has_no_credential_use(tmp_path):
    path = write_list(tmp_path, [device("tel", "telnet", "192.0.2.1", 23, credential="lab")])
    assert request_from_device(params("tel"), path).credentials is None


def test_a_broken_credentials_file_is_a_form_error_only_when_the_device_uses_a_credential(tmp_path):
    path = write_list(tmp_path, [device("with", "telnet", "192.0.2.1", 23, credential="lab"),
                                 device("without", "telnet", "192.0.2.2", 23)])
    book, _ = book_for(tmp_path)
    (tmp_path / "settings" / "credentials.toml").write_text("not = [valid", "utf-8")
    with pytest.raises(FormError) as caught:
        request_from_device(params("with"), path, book)
    assert "認証情報の一覧を読み込めません" in str(caught.value)
    assert request_from_device(params("without"), path, book).credentials.notices == ()  # 使わない機器は、一覧を読まない
