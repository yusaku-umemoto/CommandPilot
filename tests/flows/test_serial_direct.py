"""直接つないだシリアルの部品（REQ-80。flows/serial_direct.py）：プロンプトから機種を推す決まり・プロンプトの名前・仮の機器。値はすべて架空。

機種を推す決まりは Claude の判断（決定者に未確認。ADR-0041 の未決事項）。決めるのは人で、ここは「既定に入れる値」だけ。
"""

from __future__ import annotations

import pytest

from commandpilot.flows import serial_direct as sd
from commandpilot.safety.gate import target
from commandpilot.settings.devices import model
from commandpilot.terminal.completion.prompt_track import learn_new_prompt


# ---- 機種を推す ----


@pytest.mark.parametrize("line, expected", [
    # Cisco IOS：名前の後に # か >（名前(config-if)# も）
    ("C1000#", "cisco-ios"),
    ("C1000>", "cisco-ios"),
    ("C1000 #", ""),  # 名前と # の間に空白がある形は推さない
    ("C1000(config)#", "cisco-ios"),
    ("C1000(config-if)#", "cisco-ios"),
    ("core-sw01.example#", "cisco-ios"),
    ("R1# ", "cisco-ios"),  # 後ろの空白は外す
    ("SW_1>  ", "cisco-ios"),
    # Linux：ユーザー@ホスト:…$ ・ # 、[ユーザー@ホスト …]$ ・ #
    ("admin@web01:~$", "linux"),
    ("admin@web01:/var/log$ ", "linux"),
    ("root@web01:~#", "linux"),  # Linux を先に見る（root@host:~# は Linux）
    ("[admin@web01 ~]$", "linux"),
    ("[root@web01 /etc]#", "linux"),
    ("[root@web01]#", "linux"),
    # 推さない
    ("$", ""),
    ("$ ", ""),
    ("#", ""),
    (">", ""),
    ("Username:", ""),
    ("login:", ""),
    ("Password:", ""),
    ("", ""),
    ("   ", ""),
    ("--More--", ""),
    ("bash-5.1$", ""),
    ("-sw#", ""),  # 英数字で始まらない
    ("host@x>", ""),  # @ を含む形は Cisco の名前にしない
    ("a b#", ""),
    ("path/x#", ""),
    ("name:x#", ""),
    ("~x#", ""),
    (None, ""),
    (12, ""),
])
def test_the_platform_guess_table(line, expected):
    assert sd.guess_platform(line) == expected


def test_a_control_character_in_the_line_means_no_guess():
    assert sd.guess_platform("C1000\x1b[0m#") == "" and sd.guess_platform("C1000\x00#") == ""


def test_the_guess_only_returns_platforms_a_person_can_choose():
    for line in ("C1000#", "admin@web01:~$"):
        assert sd.is_platform(sd.guess_platform(line))
    assert not sd.is_platform("") and not sd.is_platform("windows") and not sd.is_platform(None)


# ---- プロンプトの名前 ----


@pytest.mark.parametrize("line, platform, expected", [
    ("C1000#", "cisco-ios", "C1000"),
    ("C1000(config-if)#", "cisco-ios", "C1000"),
    ("admin@web01:~$", "linux", "web01"),
    ("[root@web01 ~]#", "linux", "web01"),
])
def test_the_prompt_name_is_read_the_way_of_the_chosen_platform(line, platform, expected):
    state = learn_new_prompt(line)
    assert state is not None
    assert sd.clean_prompt_name(target.prompt_hostname(state, platform)) == expected


def test_a_prompt_name_that_cannot_be_read_safely_is_empty():
    assert sd.clean_prompt_name(None) == "" and sd.clean_prompt_name("") == "" and sd.clean_prompt_name("  ") == ""
    assert sd.clean_prompt_name("a\x1b[31mb") == "" and sd.clean_prompt_name("x" * (sd.NAME_LIMIT + 1)) == ""
    assert sd.clean_prompt_name(" C1000 ") == "C1000" and sd.clean_prompt_name("x" * sd.NAME_LIMIT) == "x" * sd.NAME_LIMIT


# ---- 仮の機器 ----


def test_the_name_has_the_prompt_name_and_the_port_and_falls_back_without_a_prompt_name():
    assert sd.device_name(sd.DirectSerial("COM3", 9600, "cisco-ios", "C1000")) == "C1000（シリアル COM3）"
    assert sd.device_name(sd.DirectSerial("COM3", 9600, "cisco-ios", "")) == "シリアル（COM3）"
    assert sd.device_name(sd.DirectSerial("/dev/cu.usbserial-1", 9600)) == "シリアル（/dev/cu.usbserial-1）"


def test_a_name_that_collides_with_a_registered_device_gets_a_number():
    direct = sd.DirectSerial("COM3", 9600, "linux", "C1000")
    assert sd.device_name(direct, ["c1000（シリアル com3）"]) == "C1000（シリアル COM3） 2"  # 大文字・小文字は区別しない
    assert sd.device_name(direct, ["C1000（シリアル COM3）", "C1000（シリアル COM3） 2"]) == "C1000（シリアル COM3） 3"


def test_the_temporary_device_is_a_serial_device_in_the_serial_folder_with_the_prompt_name_as_its_host_name():
    device = sd.build_device(sd.DirectSerial("COM3", 115200, "cisco-ios", "C1000"))
    assert (device.kind, device.host, device.port, device.folder) == (model.KIND_SERIAL, "COM3", 115200, ("シリアル",))
    assert (device.platform, device.hostname, device.username) == ("cisco-ios", "C1000", None)
    assert model.effective_hostname(device) == "C1000"  # 接続先の確かめで比べる相手
    unread = sd.build_device(sd.DirectSerial("COM3", 9600, "linux", ""))
    assert unread.hostname is None and model.effective_hostname(unread) is None  # 読めなければ、今と同じく「確かめていない」で進む
    assert sd.build_device(sd.DirectSerial("COM3", 9600, "")).platform == model.DEFAULT_PLATFORM


def test_the_direct_serial_of_a_tab_is_only_for_a_tab_with_a_port_and_a_baud_that_is_not_from_the_list():
    from types import SimpleNamespace as NS

    assert sd.direct_of(NS(in_device_list=False, serial_port="COM3", serial_baud=9600)) == sd.DirectSerial("COM3", 9600)
    assert sd.direct_of(NS(in_device_list=True, serial_port="COM3", serial_baud=9600)) is None
    assert sd.direct_of(NS(in_device_list=False, serial_port="", serial_baud=0)) is None
    assert sd.direct_of(NS(in_device_list=False, serial_port="COM3", serial_baud=True)) is None
    assert sd.direct_of(NS(in_device_list=False)) is None  # SSH・Telnet のタブは、持たない
