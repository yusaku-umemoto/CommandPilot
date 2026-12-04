"""機器一覧の型・引き継ぎの計算・欄の確かめ（REQ-16）。値はすべて架空。"""

from __future__ import annotations

import pytest

from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import (
    INHERIT,
    MUST_APPROVE_ITEMS,
    Device,
    DeviceList,
    FieldError,
    Folder,
    LlmPermission,
)

ID_A = "a" * 32
ID_B = "b" * 32
ID_C = "c" * 32


def _device(name: str, folder: tuple[str, ...], **kw) -> Device:
    values = dict(host="192.0.2.10", kind="ssh", port=22, username=None, encoding="utf-8", hostname=None)
    values.update(kw)
    return Device(name=name, folder=folder, **values)


def _tree() -> tuple[DeviceList, Folder, Folder, Folder, Folder]:
    """東京 > 本社 > コア と、東京 > 支社（兄弟）。"""
    core = Folder("コア")
    hq = Folder("本社", children=[core])
    branch = Folder("支社")
    tokyo = Folder("東京", children=[hq, branch])
    devices = DeviceList(
        roots=[tokyo],
        devices=[
            _device("core1", ("東京", "本社", "コア")),
            _device("hq1", ("東京", "本社")),
            _device("branch1", ("東京", "支社")),
            _device("tokyo1", ("東京",)),
        ],
    )
    return devices, tokyo, hq, core, branch


def _profiles(devices: DeviceList, name: str) -> tuple[str, ...]:
    device = devices.find_device(name)
    assert device is not None
    return devices.effective_llm_profiles(device)


def _approve(devices: DeviceList, name: str) -> dict[str, bool]:
    device = devices.find_device(name)
    assert device is not None
    return devices.effective_must_approve(device)


# ---- 最上位の既定 ----
def test_top_level_default_is_no_permission_and_all_must_approve_on():
    devices, *_ = _tree()
    for name in ("core1", "hq1", "branch1", "tokyo1"):
        assert _profiles(devices, name) == ()
        assert _approve(devices, name) == {item: True for item in MUST_APPROVE_ITEMS}
    assert MUST_APPROVE_ITEMS == ("unknown", "outbound", "disconnect_risk", "dangerous", "hop")


# ---- 許可の引き継ぎ ----
def test_permission_is_inherited_from_parent():
    devices, tokyo, *_ = _tree()
    tokyo.llm_profiles = model.permission_of([ID_A, ID_B])
    assert _profiles(devices, "core1") == (ID_A, ID_B)
    assert _profiles(devices, "hq1") == (ID_A, ID_B)
    assert _profiles(devices, "branch1") == (ID_A, ID_B)


def test_child_none_stops_parent_permission():
    devices, tokyo, hq, core, branch = _tree()
    tokyo.llm_profiles = model.permission_of([ID_A])
    hq.llm_profiles = model.PERMISSION_NONE
    assert _profiles(devices, "hq1") == ()
    assert _profiles(devices, "core1") == ()  # 孫は引き継ぐので、止まったまま
    assert _profiles(devices, "branch1") == (ID_A,)  # 兄弟は止まらない
    assert _profiles(devices, "tokyo1") == (ID_A,)


def test_child_can_switch_to_another_list():
    devices, tokyo, hq, core, branch = _tree()
    tokyo.llm_profiles = model.permission_of([ID_A])
    hq.llm_profiles = model.permission_of([ID_B, ID_C])
    assert _profiles(devices, "hq1") == (ID_B, ID_C)
    assert _profiles(devices, "core1") == (ID_B, ID_C)
    assert _profiles(devices, "branch1") == (ID_A,)
    core.llm_profiles = model.PERMISSION_NONE
    core.llm_profiles = model.permission_of([ID_A])  # 孫が親と別の一覧に戻す
    assert _profiles(devices, "core1") == (ID_A,)


def test_child_can_grant_when_parent_has_none_by_default():
    devices, tokyo, hq, core, branch = _tree()
    core.llm_profiles = model.permission_of([ID_C])
    assert _profiles(devices, "core1") == (ID_C,)
    assert _profiles(devices, "hq1") == ()


# ---- 必ず承認の引き継ぎ ----
def test_turning_off_one_item_in_a_child_only_affects_that_subtree():
    devices, tokyo, hq, core, branch = _tree()
    hq.must_approve["dangerous"] = False
    expected_on = {item: True for item in MUST_APPROVE_ITEMS}
    expected_hq = {**expected_on, "dangerous": False}
    assert _approve(devices, "hq1") == expected_hq
    assert _approve(devices, "core1") == expected_hq  # 孫は引き継ぐ
    assert _approve(devices, "branch1") == expected_on  # 兄弟と親はオンのまま
    assert _approve(devices, "tokyo1") == expected_on


def test_explicit_on_in_child_beats_off_in_parent():
    devices, tokyo, hq, core, branch = _tree()
    tokyo.must_approve["outbound"] = False
    hq.must_approve["outbound"] = True
    assert _approve(devices, "tokyo1")["outbound"] is False
    assert _approve(devices, "branch1")["outbound"] is False
    assert _approve(devices, "hq1")["outbound"] is True
    assert _approve(devices, "core1")["outbound"] is True


def test_each_item_is_followed_separately():
    devices, tokyo, hq, core, branch = _tree()
    tokyo.must_approve["unknown"] = False
    core.must_approve["disconnect_risk"] = False
    result = _approve(devices, "core1")
    assert result == {"unknown": False, "outbound": True, "disconnect_risk": False, "dangerous": True, "hop": True}


def test_new_folder_inherits_everything():
    folder = Folder("新規")
    assert folder.llm_profiles == model.PERMISSION_INHERIT
    assert folder.must_approve == {item: INHERIT for item in MUST_APPROVE_ITEMS}
    assert Folder("別").must_approve is not folder.must_approve  # 共有しない


def test_permission_rules():
    assert LlmPermission("inherit").profile_ids == ()
    with pytest.raises(ValueError):
        LlmPermission("list", ())
    with pytest.raises(ValueError):
        LlmPermission("none", (ID_A,))
    with pytest.raises(ValueError):
        LlmPermission("bogus")
    assert model.permission_of([]) == model.PERMISSION_NONE


# ---- 効いているホスト名 ----
def test_effective_hostname():
    folder = ("東京",)
    assert model.effective_hostname(_device("a", folder, host="192.0.2.1", hostname="core-sw1")) == "core-sw1"
    assert model.effective_hostname(_device("a", folder, host="192.0.2.1")) is None
    assert model.effective_hostname(_device("a", folder, host="2001:db8::1")) is None
    assert model.effective_hostname(_device("a", folder, host="sw1.example.test")) == "sw1.example.test"
    assert model.effective_hostname(_device("a", folder, host="sw1.example.test", kind="telnet", port=23)) == "sw1.example.test"
    assert model.effective_hostname(_device("a", folder, host="COM3", kind="serial", port=9600)) is None
    assert model.effective_hostname(_device("a", folder, host="COM3", kind="serial", port=9600, hostname="r1")) == "r1"


# ---- 欄の確かめ ----
def test_kind_and_encoding_are_normalized_or_rejected():
    assert model.check_kind(" SSH ") == "ssh"
    assert model.check_kind("Telnet") == "telnet"
    assert model.check_encoding("UTF-8") == "utf-8"
    assert model.check_encoding("Shift_JIS") == "shift_jis"
    assert model.check_encoding("EUC-JP") == "euc-jp"
    for bad in ("", "rsh", "ssh2"):
        with pytest.raises(FieldError):
            model.check_kind(bad)
    for bad in ("utf8", "cp932", "euc_jp", "sjis", ""):
        with pytest.raises(FieldError):
            model.check_encoding(bad)


@pytest.mark.parametrize("value", [0, 65536, -1])
def test_network_port_range(value):
    with pytest.raises(FieldError):
        model.check_port("ssh", value)
    with pytest.raises(FieldError):
        model.check_port("telnet", value)


def test_port_defaults_and_serial_speed():
    assert model.check_port("ssh", None) == 22
    assert model.check_port("telnet", None) == 23
    assert model.check_port("serial", None) == 9600
    assert model.check_port("ssh", 65535) == 65535
    assert model.check_port("serial", 115200) == 115200
    with pytest.raises(FieldError):
        model.check_port("serial", 0)
    with pytest.raises(FieldError):
        model.check_port("ssh", True)  # type: ignore[arg-type]


def test_parse_port_text():
    assert model.parse_port_text("") is None
    assert model.parse_port_text(" 22 ") == 22
    for bad in ("22.5", "abc", "-1", "２２"):
        with pytest.raises(FieldError):
            model.parse_port_text(bad)


def test_host_rules():
    assert model.check_host("ssh", " 192.0.2.1 ") == "192.0.2.1"
    for bad in ("", "  ", "a b", "a\tb", "a\x00b"):
        with pytest.raises(FieldError):
            model.check_host("ssh", bad)


def test_serial_host_forms():
    assert model.check_host("serial", "COM3") == "COM3"
    assert model.check_host("serial", "/dev/cu.usbserial-0001") == "/dev/cu.usbserial-0001"
    assert model.check_host("serial", "port:COM3") == "port:COM3"
    assert model.check_host("serial", "usb:0403:6001:ABC123") == "usb:0403:6001:ABC123"
    assert model.check_host("serial", "usb:0ABC:FFEE:Abc.1_2-3") == "usb:0abc:ffee:Abc.1_2-3"  # VID・PID は小文字に揃える
    for bad in ("port:", "socket://192.0.2.1:23", "port:socket://x", "usb:0403:6001", "usb:403:6001:AB", "usb:0403:6001:ア", "usb:zzzz:6001:AB"):
        with pytest.raises(FieldError):
            model.check_host("serial", bad)


def test_usb_form_matches_terminal_part():
    """usb: の判定が、端末の部品と同じ例で同じ答えになる（ADR-0004 で import できないので、同じ形を持っている）。"""
    from commandpilot.terminal.link.serial_device import normalize_serial_device

    for value in (
        "usb:0403:6001:ABC123",
        "usb:0ABC:FFEE:Abc.1_2-3",
        "usb:0403:6001:",
        "usb:0403:6001",
        "usb:403:6001:AB",
        "usb:0403:6001:A B",
        "usb:0403:6001:ア",
        "usb:zzzz:6001:AB",
    ):
        expected = normalize_serial_device(value)
        try:
            actual: str | None = model.check_host("serial", value)
        except FieldError:
            actual = None
        assert actual == expected, value


def test_encoding_names_match_terminal_part():
    from commandpilot.terminal.decode import ENCODINGS

    assert set(model.ENCODINGS) == set(ENCODINGS)


def test_device_name_rules():
    assert model.check_device_name("  core-sw1 ") == "core-sw1"
    assert model.check_device_name("コア SW 1") == "コア SW 1"
    for bad in ("", "   ", "a\nb", "a\x1bb"):
        with pytest.raises(FieldError):
            model.check_device_name(bad)


def test_optional_fields():
    assert model.check_username(None) is None
    assert model.check_username("  ") is None
    assert model.check_username(" admin ") == "admin"
    assert model.check_hostname(" core-sw1 ") == "core-sw1"
    assert model.check_hostname("") is None
    with pytest.raises(FieldError):
        model.check_hostname("core sw1")
    with pytest.raises(FieldError):
        model.check_username("a\nb")


def test_folder_path_parsing():
    assert model.parse_folder_path("東京/本社/コア") == ("東京", "本社", "コア")
    assert model.parse_folder_path(" 東京 / 本社 ") == ("東京", "本社")
    assert model.folder_text(("東京", "本社")) == "東京/本社"
    for bad in ("", "  ", "東京//コア", "/東京", "東京/", "東京/ /コア", "東京/a\tb"):
        with pytest.raises(FieldError):
            model.parse_folder_path(bad)
    with pytest.raises(FieldError):
        model.check_folder_name("a/b")


def test_profile_ids_rules():
    assert model.check_profile_ids(["default", ID_A]) == ("default", ID_A)
    for bad in ([], [ID_A, ID_A], ["bad"], [ID_A.upper()], [1]):
        with pytest.raises(FieldError):
            model.check_profile_ids(bad)


def test_device_list_consistency():
    devices, tokyo, *_ = _tree()
    model.check_device_list(devices)
    devices.devices.append(_device("CORE1", ("東京",)))  # 大文字小文字だけ違う名前
    with pytest.raises(FieldError):
        model.check_device_list(devices)
    devices.devices.pop()
    devices.devices.append(_device("lost", ("大阪",)))
    with pytest.raises(FieldError):
        model.check_device_list(devices)
    devices.devices.pop()
    tokyo.children.append(Folder("本社"))  # 兄弟で同じ名前
    with pytest.raises(FieldError):
        model.check_device_list(devices)


def test_chain_and_folder_paths():
    devices, tokyo, hq, core, branch = _tree()
    assert devices.chain(("東京", "本社", "コア")) == [tokyo, hq, core]
    assert devices.chain(("東京", "無い")) is None
    assert devices.chain(()) is None
    assert list(devices.folder_paths()) == [("東京",), ("東京", "本社"), ("東京", "本社", "コア"), ("東京", "支社")]


# ---- 保護された設定 ----
def test_protected_settings_are_listed_in_one_place():
    found = {(p.owner, p.field) for p in model.PROTECTED_SETTINGS}
    assert found == {("folder", "llm_profiles"), ("folder", "must_approve"), ("device", "folder"),
                     ("folder", "login_prompts"), ("device", "login_prompts"),  # login_prompts の2つは REQ-23
                     ("folder", "host_key_auto_accept"),  # REQ-25
                     ("folder", "always_approve"), ("folder", "ai_shell_inherit_env"), ("folder", "ai_shell_load_rc"),  # REQ-63
                     ("folder", "rag_cases")}  # REQ-75
    assert all(p.reason for p in model.PROTECTED_SETTINGS)


# ---- REQ-25：ホスト鍵の自動許可と、引き継ぎ元 ----
def _auto_tree():
    root = Folder("東京")
    mid = Folder("本社")
    leaf = Folder("コア")
    root.children.append(mid)
    mid.children.append(leaf)
    return root, mid, leaf


def test_a_new_folder_inherits_host_key_auto_accept_and_the_top_follows_the_global_setting():
    root, mid, leaf = _auto_tree()
    assert root.host_key_auto_accept == model.INHERIT
    assert model.effective_host_key_auto_accept([root, mid, leaf]) is False
    assert model.effective_host_key_auto_accept([root, mid, leaf], True) is True


def test_host_key_auto_accept_takes_the_first_explicit_value_from_below():
    root, mid, leaf = _auto_tree()
    root.host_key_auto_accept = True
    assert model.effective_host_key_auto_accept([root, mid, leaf]) is True  # 子は親を引き継ぐ
    leaf.host_key_auto_accept = False
    assert model.effective_host_key_auto_accept([root, mid, leaf], True) is False  # 子の false が親の true を止める
    assert model.effective_host_key_auto_accept([root, mid], False) is True
    root.host_key_auto_accept = False
    mid.host_key_auto_accept = True
    assert model.effective_host_key_auto_accept([root, mid, Folder("x")], False) is True


def test_the_device_list_gives_the_effective_auto_accept_of_the_device_folder():
    root, mid, leaf = _auto_tree()
    root.host_key_auto_accept = True
    devices = DeviceList(roots=[root], devices=[_device("core1", ("東京", "本社", "コア"))])
    assert devices.effective_host_key_auto_accept(devices.devices[0], False) is True
    devices.devices.append(_device("lost", ("無い",)))
    with pytest.raises(ValueError):
        devices.effective_host_key_auto_accept(devices.devices[1], False)


def test_the_source_of_each_inherited_value_is_the_folder_that_holds_it():
    root, mid, leaf = _auto_tree()
    chain = [root, mid, leaf]
    assert model.host_key_auto_accept_source(chain) is None
    assert model.llm_profiles_source(chain) is None
    assert model.must_approve_source(chain, "dangerous") is None
    root.host_key_auto_accept = True
    mid.llm_profiles = model.PERMISSION_NONE
    mid.must_approve["dangerous"] = False
    assert model.host_key_auto_accept_source(chain) == ("東京",)
    assert model.llm_profiles_source(chain) == ("東京", "本社")
    assert model.must_approve_source(chain, "dangerous") == ("東京", "本社")
    assert model.must_approve_source(chain, "unknown") is None
    leaf.host_key_auto_accept = False
    assert model.host_key_auto_accept_source(chain) == ("東京", "本社", "コア")


@pytest.mark.parametrize("value", ["yes", 1, None, "true"])
def test_a_bad_host_key_auto_accept_value_in_a_folder_is_a_field_error(value):
    root = Folder("東京")
    root.host_key_auto_accept = value
    with pytest.raises(FieldError):
        model.check_device_list(DeviceList(roots=[root]))


# ---- REQ-20：必ず承認の表示名とオフの項目 ----
def test_the_must_approve_labels_follow_adr_0015():
    assert model.MUST_APPROVE_LABELS == {
        "unknown": "分類不明", "outbound": "外部への送信", "disconnect_risk": "接続が切れるおそれ", "dangerous": "危険",
        "hop": "ほかの機器への乗り込み"}
    assert tuple(model.MUST_APPROVE_LABELS) == MUST_APPROVE_ITEMS  # 全項目と同じ順


def test_the_off_items_are_named_in_the_fixed_order_and_all_on_gives_nothing():
    all_on = {item: True for item in MUST_APPROVE_ITEMS}
    assert model.must_approve_off_items(all_on) == ()
    assert model.must_approve_off_items({**all_on, "dangerous": False}) == ("危険",)
    assert model.must_approve_off_items({**all_on, "dangerous": False, "outbound": False}) == ("外部への送信", "危険")
    assert model.must_approve_off_items({item: False for item in MUST_APPROVE_ITEMS}) == (
        "分類不明", "外部への送信", "接続が切れるおそれ", "危険", "ほかの機器への乗り込み")


def test_the_off_items_follow_the_effective_value_of_the_folder_chain():
    devices, tokyo, hq, core, _branch = _tree()
    core.must_approve["dangerous"] = False  # コアだけ危険をオフ
    hq.must_approve["outbound"] = False  # 本社から下は外への送信をオフ
    off = {name: model.must_approve_off_items(_approve(devices, name)) for name in ("core1", "hq1", "branch1", "tokyo1")}
    assert off == {"core1": ("外部への送信", "危険"), "hq1": ("外部への送信",), "branch1": (), "tokyo1": ()}
