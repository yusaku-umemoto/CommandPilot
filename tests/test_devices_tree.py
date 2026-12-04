"""画面の機器一覧に出す、フォルダの木と名前での絞り込み（REQ-20）。値はすべて架空。読むだけで一覧は変えない。"""

from __future__ import annotations

import copy

from commandpilot.settings.devices.listing import TreeDevice, TreeFolder, device_tree
from commandpilot.settings.devices.model import Device, DeviceList, Folder


def _device(name: str, folder: tuple[str, ...], kind: str = "ssh") -> Device:
    return Device(name=name, host="192.0.2.10", kind=kind, port=22, username=None, encoding="utf-8", hostname=None,
                  folder=folder)


def sample() -> DeviceList:
    """東京（本社（コア）・支社）と、大阪（機器なしのフォルダを含む）。"""
    core = Folder("コア")
    hq = Folder("本社", children=[core])
    tokyo = Folder("東京", children=[hq, Folder("支社")])
    osaka = Folder("大阪", children=[Folder("空")])
    return DeviceList(roots=[tokyo, osaka], devices=[
        _device("sw-core2", ("東京", "本社", "コア")),
        _device("SW-Core1", ("東京", "本社", "コア"), "telnet"),
        _device("hq-fw", ("東京", "本社")),
        _device("branch1", ("東京", "支社")),
        _device("osaka-sw", ("大阪",), "serial"),
    ])


def names(folders: tuple[TreeFolder, ...]) -> list:
    return [(f.name, [d.name for d in f.devices], names(f.children)) for f in folders]


def test_the_whole_tree_keeps_the_folder_order_and_sorts_devices_by_name_ignoring_case():
    tree = device_tree(sample())
    assert names(tree) == [
        ("東京", [], [("本社", ["hq-fw"], [("コア", ["SW-Core1", "sw-core2"], [])]), ("支社", ["branch1"], [])]),
        ("大阪", ["osaka-sw"], [("空", [], [])]),  # 機器のないフォルダも、絞り込まないときは出す
    ]
    core = tree[0].children[0].children[0]
    assert core.devices[0] == TreeDevice("SW-Core1", "telnet", "192.0.2.10")


def test_an_empty_query_or_only_spaces_shows_everything():
    assert device_tree(sample(), "") == device_tree(sample()) == device_tree(sample(), "   ")


def test_the_filter_is_a_case_insensitive_partial_match_on_the_device_name():
    assert names(device_tree(sample(), "core")) == [
        ("東京", [], [("本社", [], [("コア", ["SW-Core1", "sw-core2"], [])])])]
    assert names(device_tree(sample(), "CORE2")) == [
        ("東京", [], [("本社", [], [("コア", ["sw-core2"], [])])])]
    assert names(device_tree(sample(), " osaka ")) == [("大阪", ["osaka-sw"], [])]  # 前後の空白は無視する


def test_only_folders_that_contain_a_match_are_shown():
    tree = device_tree(sample(), "branch")
    assert names(tree) == [("東京", [], [("支社", ["branch1"], [])])]
    assert device_tree(sample(), "no-such-device") == ()


def test_the_filter_does_not_match_folder_names_or_hosts():
    assert device_tree(sample(), "東京") == ()  # フォルダの名前には当てない
    assert device_tree(sample(), "192.0.2") == ()  # ホストにも当てない


def test_a_folder_with_a_match_keeps_its_path_even_when_it_has_no_own_devices():
    tree = device_tree(sample(), "sw-core1")
    assert names(tree) == [("東京", [], [("本社", [], [("コア", ["SW-Core1"], [])])])]


def test_the_tree_is_read_only():
    devices = sample()
    before = copy.deepcopy(devices)
    device_tree(devices, "core")
    assert devices == before


def test_an_empty_list_gives_an_empty_tree():
    assert device_tree(DeviceList()) == () and device_tree(DeviceList(), "x") == ()
