"""機器一覧から選んで接続（REQ-20）：偽の devices.json の機器を選ぶと、その設定で偽のサーバー（127.0.0.1）へつながる。

画面は機器の名前と窓の大きさだけを送り、Python が devices.json を読み直して接続先を作る。パスワードは先に聞かず、返り値・知らせ・ログに残らない。
"""

from __future__ import annotations

import gc
import json
import types
from pathlib import Path

import pytest

from commandpilot.gui.device_request import PARAM_DEVICE_NAME, request_from_device, target_of
from commandpilot.gui.form import FormError
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.settings.devices.store import save_devices
from commandpilot.terminal.open_terminal import OpenedTerminal
from commandpilot.terminal.session import SerialTarget, SshTarget, TelnetTarget
from commandpilot.safety.protected.guard import ProtectedPaths
from tests.gui.helpers import Rig, audit_file_of, confirm_file_values, wait_for
from tests.terminal.fake_ssh_hosts import PASSWORD, USERNAME, FakeSshHost, record_host_key
from tests.terminal.test_session_open import FakeTelnetServer, free_port

TELNET_PASSWORD = "Telnet-Pass-77"  # 架空


@pytest.fixture
def telnet_server():
    servers: list[FakeTelnetServer] = []

    def make(greeting: bytes = b"", hold_greeting: bool = False) -> FakeTelnetServer:
        server = FakeTelnetServer(greeting, hold_greeting)
        servers.append(server)
        return server

    yield make
    for server in servers:
        server.close()


@pytest.fixture
def ssh_host():
    hosts: list[FakeSshHost] = []

    def make(**options) -> FakeSshHost:
        host = FakeSshHost(**options)
        hosts.append(host)
        return host

    yield make
    for host in hosts:
        host.close()


@pytest.fixture
def rig(tmp_path: Path, telnet_server, ssh_host):
    made: list[Rig] = []

    def make(**options) -> Rig:
        r = Rig(tmp_path, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def device(name: str, kind: str, host: str, port: int, folder: tuple[str, ...] = ("検証",), **kwargs) -> Device:
    values = dict(username=None, encoding="utf-8", hostname=None)
    values.update(kwargs)
    return Device(name=name, host=host, kind=kind, port=port, folder=folder, **values)


def write_list(tmp_path: Path, devices: list[Device], folders: list[Folder] | None = None) -> Path:
    path = tmp_path / "settings" / "devices.json"
    save_devices(path, DeviceList(roots=folders or [Folder("検証")], devices=devices))
    return path


def params(name: str, **extra) -> dict:
    return {PARAM_DEVICE_NAME: name, "columns": 100, "rows": 30, **extra}


# ---- 設定（文字コード・改行・BS/DEL）が接続に使われる ----


def test_selecting_a_device_connects_with_its_encoding_enter_and_backspace(rig, telnet_server, tmp_path):
    server = telnet_server()
    path = write_list(tmp_path, [device("sw-sjis", "telnet", "127.0.0.1", server.port, encoding="shift_jis",
                                        enter="CRLF", backspace="BS")])
    r = rig(devices_file=path)
    result = r.api.connect(params("sw-sjis"))
    assert result["ok"] is True and result["kind"] == "telnet"
    assert result["title"] == "sw-sjis - Telnet" and "sw-sjis" in result["label"]
    gen = result["generation"]
    session = r.session_of(gen)
    assert (session.encoding, session.enter, session.backspace, session.size) == ("shift_jis", "CRLF", "BS", (100, 30))
    r.api.send_input(gen, "確認\r")
    r.api.send_input(gen, "ab\x7f\r")  # 打鍵の 0x7F は、選んだ BS に直す
    expected = "確認".encode("cp932") + b"\r\n" + b"ab\x08\r\n"
    assert wait_for(lambda: bytes(server.received) == expected), bytes(server.received)


def test_the_default_values_are_utf8_cr_and_del(rig, telnet_server, tmp_path):
    server = telnet_server()
    path = write_list(tmp_path, [device("sw-default", "telnet", "127.0.0.1", server.port)])
    r = rig(devices_file=path)
    gen = r.api.connect(params("sw-default"))["generation"]
    r.api.send_input(gen, "あa\x7f\r")
    assert wait_for(lambda: bytes(server.received) == "あa".encode() + b"\x7f\r")


def test_the_device_name_goes_into_the_connect_line_of_the_terminal_log(rig, telnet_server, tmp_path):
    server = telnet_server()
    path = write_list(tmp_path, [device("sw-logged", "telnet", "127.0.0.1", server.port)])
    r = rig(devices_file=path)
    result = r.api.connect(params("sw-logged"))
    r.api.disconnect(result["generation"])
    first = json.loads((r.log_directory / result["events_log"]).read_text("utf-8").splitlines()[0])
    assert first["kind"] == "connect" and first["device_name"] == "sw-logged"


def test_the_device_name_is_matched_ignoring_case_and_the_file_is_read_again_each_time(rig, telnet_server, tmp_path):
    server = telnet_server()
    path = write_list(tmp_path, [device("SW-Case", "telnet", "127.0.0.1", server.port)])
    r = rig(devices_file=path)
    assert r.api.connect(params("sw-case"))["ok"] is True
    second = telnet_server()
    write_list(tmp_path, [device("SW-Case", "telnet", "127.0.0.1", second.port, enter="LF")])  # 手で直した devices.json
    result = r.api.connect(params("sw-case"))
    assert result["ok"] is True and r.session_of(result["generation"]).enter == "LF"
    r.api.send_input(result["generation"], "x\r")
    assert wait_for(lambda: bytes(second.received) == b"x\n")


# ---- 誤りの文 ----


def test_a_missing_device_a_broken_list_and_missing_inputs_come_back_as_messages(rig, tmp_path):
    path = write_list(tmp_path, [device("sw1", "telnet", "127.0.0.1", free_port())])
    r = rig(devices_file=path)
    missing = r.api.connect(params("no-such"))
    assert missing["ok"] is False and missing["code"] == "invalid_input" and "no-such" in missing["message"]
    assert r.api.connect({PARAM_DEVICE_NAME: ""})["code"] == "invalid_input"
    assert r.api.connect({PARAM_DEVICE_NAME: 5})["code"] == "invalid_input"
    path.write_text("{ not json", "utf-8")
    broken = r.api.connect(params("sw1"))
    assert broken["ok"] is False and broken["code"] == "invalid_input" and str(path) in broken["message"]
    assert not r.api._opened and not r.log_directory.exists()  # 何もつながない


def test_no_devices_file_place_is_a_message(rig):
    r = rig()
    result = r.api.connect(params("sw1"))
    assert result["ok"] is False and result["code"] == "invalid_input"


def test_an_ssh_device_without_a_username_is_an_error_naming_the_device(rig, tmp_path):
    path = write_list(tmp_path, [device("ssh-nouser", "ssh", "192.0.2.10", 22)])
    r = rig(devices_file=path)
    result = r.api.connect(params("ssh-nouser"))
    assert result["ok"] is False and result["code"] == "invalid_input"
    assert "ssh-nouser" in result["message"] and "ユーザー名" in result["message"]


def test_a_jump_host_without_a_username_or_with_a_bad_chain_is_an_error(rig, tmp_path):
    folders = [Folder("検証")]
    devices = [
        device("jump-nouser", "ssh", "192.0.2.20", 22),
        device("target", "ssh", "192.0.2.21", 22, username="admin", jump_hosts=("jump-nouser",)),
        device("target2", "ssh", "192.0.2.22", 22, username="admin", jump_hosts=("missing",)),
        device("tel", "telnet", "192.0.2.23", 23),
        device("target3", "ssh", "192.0.2.24", 22, username="admin", jump_hosts=("tel",)),
    ]
    r = rig(devices_file=write_list(tmp_path, devices, folders))
    for name, word in (("target", "jump-nouser"), ("target2", "missing"), ("target3", "SSH の機器ではありません")):
        result = r.api.connect(params(name))
        assert result["ok"] is False and result["code"] == "invalid_input" and word in result["message"], result


def test_an_unreachable_device_is_a_failure_message_and_the_others_still_work(rig, telnet_server, tmp_path):
    server = telnet_server()
    path = write_list(tmp_path, [device("down", "telnet", "127.0.0.1", free_port()),
                                 device("up", "telnet", "127.0.0.1", server.port)])
    r = rig(devices_file=path)
    down = r.api.connect(params("down"))
    assert down["ok"] is False and down["code"] == "unreachable"
    assert down["tried_kind"] == "telnet" and down["tried_label"].startswith("down（127.0.0.1:")  # 実際に試した方式と接続先（帯に出す）
    assert r.api.connect(params("up"))["ok"] is True


# ---- 機器の欄から作る接続先 ----


def test_the_ssh_target_has_every_field_and_the_jump_hosts_in_order(tmp_path):
    devices = DeviceList(roots=[Folder("検証")], devices=[
        device("bastion1", "ssh", "192.0.2.1", 2201, username="jump1", keepalive=0, legacy_ssh=True),
        device("bastion2", "ssh", "192.0.2.2", 22, username="jump2", key_file="~/.ssh/id_jump"),
        device("core", "ssh", "192.0.2.10", 2222, username="admin", key_file="~/.ssh/id_core", keepalive=45,
               legacy_ssh=False, jump_hosts=("bastion1", "bastion2")),
    ])
    target = target_of(devices, devices.find_device("core"))
    assert isinstance(target, SshTarget)
    assert (target.host, target.port, target.username, target.name) == ("192.0.2.10", 2222, "admin", "core")
    assert (target.key_file, target.keepalive_seconds, target.legacy) == ("~/.ssh/id_core", 45, False)
    assert [(j.name, j.host, j.port, j.username, j.key_file, j.keepalive_seconds, j.legacy) for j in target.jumps] == [
        ("bastion1", "192.0.2.1", 2201, "jump1", None, 0, True),
        ("bastion2", "192.0.2.2", 22, "jump2", "~/.ssh/id_jump", 30, False)]
    assert all(j.jumps == () for j in target.jumps)


def test_the_telnet_and_serial_targets_use_the_fields_of_the_device():
    devices = DeviceList(roots=[Folder("検証")], devices=[
        device("tel", "telnet", "192.0.2.30", 2323),
        device("console", "serial", "usb:0403:6001:EXAMPLE01", 115200, data_bits=7, parity="even", stop_bits=2,
               flow_control="rtscts", dtr=False),
        device("plain", "serial", "COM3", 9600),
    ])
    assert target_of(devices, devices.find_device("tel")) == TelnetTarget("192.0.2.30", 2323)
    console = target_of(devices, devices.find_device("console"))
    assert console == SerialTarget("usb:0403:6001:EXAMPLE01", 115200, 7, "even", 2, "rtscts", False, True)
    assert target_of(devices, devices.find_device("plain")) == SerialTarget("COM3", 9600)


def test_the_request_has_the_name_the_label_the_size_and_the_off_items(tmp_path):
    risky = Folder("検証", must_approve={"unknown": "inherit", "outbound": False, "disconnect_risk": "inherit", "dangerous": False})
    path = write_list(tmp_path, [device("sw1", "telnet", "192.0.2.30", 23, encoding="euc-jp", enter="LF", backspace="BS")], [risky])
    # 画面で確かめた記録が無いと、緩い値は効かず初期値（必ず承認はすべてオン）で動く（REQ-25）
    assert request_from_device(params("SW1"), path).must_approve_off == ()
    confirm_file_values(tmp_path, path)  # 画面で確かめた記録を足す
    paths = ProtectedPaths(tmp_path / "settings" / "config.toml", path, audit_file_of(tmp_path))
    request = request_from_device(params("SW1"), path, None, paths)
    assert (request.name, request.device_name, request.encoding, request.enter, request.backspace) == (
        "sw1", "sw1", "euc-jp", "LF", "BS")
    assert request.size == (100, 30) and request.password == "" and "192.0.2.30" in request.label
    assert request.must_approve_off == ("外部への送信", "危険")
    assert request.in_device_list is True and request.marks == ("承認必須を無効：外部への送信・危険",)


def test_the_serial_device_request_makes_a_serial_target_and_a_serial_title(rig, tmp_path):
    from commandpilot.gui.form import ConnectionRequest

    path = write_list(tmp_path, [device("console", "serial", "COM3", 9600)])
    request = request_from_device(params("console"), path)
    assert isinstance(request, ConnectionRequest) and isinstance(request.target, SerialTarget)
    with pytest.raises(FormError):
        request_from_device(params("nothing"), path)


# ---- 木と絞り込み ----


def test_the_tree_comes_back_with_folders_and_devices_and_the_filter_works(rig, tmp_path):
    folders = [Folder("東京", children=[Folder("本社")]), Folder("大阪")]
    devices = [device("core1", "ssh", "192.0.2.10", 22, ("東京", "本社"), username="a"),
               device("edge1", "telnet", "192.0.2.11", 23, ("東京",)),
               device("osaka-sw", "serial", "COM3", 9600, ("大阪",))]
    path = write_list(tmp_path, devices, folders)
    r = rig(devices_file=path)
    tree = r.api.device_tree("")
    assert tree["ok"] is True and tree["devices_file"] == str(path)
    # REQ-28：フォルダごとに、パスと登録コマンドの件数（フォルダを消す確認に出す）も返す
    assert tree["folders"] == [
        {"name": "東京", "path": "東京", "command_count": 0, "devices": [{"name": "edge1", "kind": "telnet", "host": "192.0.2.11"}],
         "children": [{"name": "本社", "path": "東京/本社", "command_count": 0,
                       "devices": [{"name": "core1", "kind": "ssh", "host": "192.0.2.10"}], "children": []}]},
        {"name": "大阪", "path": "大阪", "command_count": 0, "devices": [{"name": "osaka-sw", "kind": "serial", "host": "COM3"}],
         "children": []}]
    filtered = r.api.device_tree("CORE")["folders"]
    assert [f["name"] for f in filtered] == ["東京"] and filtered[0]["devices"] == []
    assert filtered[0]["children"][0]["devices"][0]["name"] == "core1"
    assert r.api.device_tree("zzz")["folders"] == []
    assert r.api.device_tree()["ok"] is True  # 引数なしは全部


def test_the_tree_is_read_again_on_every_call(rig, tmp_path):
    path = write_list(tmp_path, [device("one", "telnet", "192.0.2.1", 23)])
    r = rig(devices_file=path)
    assert [d["name"] for d in r.api.device_tree("")["folders"][0]["devices"]] == ["one"]
    write_list(tmp_path, [device("one", "telnet", "192.0.2.1", 23), device("two", "telnet", "192.0.2.2", 23)])
    assert [d["name"] for d in r.api.device_tree("")["folders"][0]["devices"]] == ["one", "two"]


def test_a_missing_devices_file_is_an_empty_tree_and_a_broken_one_is_a_message_with_the_place(rig, tmp_path):
    path = tmp_path / "settings" / "devices.json"
    r = rig(devices_file=path)
    assert r.api.device_tree("") == {"ok": True, "folders": [], "devices_file": str(path)}
    path.parent.mkdir(parents=True)
    path.write_text('{"schema_version": "9", "folders": [], "devices": []}', "utf-8")
    broken = r.api.device_tree("")
    assert broken["ok"] is False and broken["code"] == "devices_error" and str(path) in broken["message"]
    assert r.api.device_tree(5)["code"] == "invalid_input"  # type: ignore[arg-type]
    assert rig().api.device_tree("")["code"] == "devices_error"  # 場所が決まっていない


def test_the_names_are_passed_as_plain_data_not_as_markup(rig, tmp_path):
    """機器の名前・フォルダの名前は、手を加えずそのまま返す（画面が textContent で出す。マークアップとして読まない）。"""
    name = "<img src=x onerror=alert(1)>"
    path = write_list(tmp_path, [device(name, "telnet", "192.0.2.1", 23, ("<b>フォルダ",))], [Folder("<b>フォルダ")])
    tree = rig(devices_file=path).api.device_tree("")
    assert tree["folders"][0]["name"] == "<b>フォルダ" and tree["folders"][0]["devices"][0]["name"] == name


# ---- パスワードが残らない ----


def reachable(root: object, stop: tuple[type, ...] = ()) -> list[object]:
    """`root` から参照をたどって届くものを全部集める（型・モジュール・関数の先へは進まない。`stop` の型は、その先へ進まない）。"""
    seen: dict[int, object] = {}
    stack = [root]
    while stack:
        obj = stack.pop()
        if id(obj) in seen or isinstance(obj, (type, types.ModuleType, types.FunctionType, types.BuiltinFunctionType)):
            continue
        if isinstance(obj, stop) and obj is not root:
            seen[id(obj)] = obj
            continue
        seen[id(obj)] = obj
        stack.extend(gc.get_referents(obj))
    return list(seen.values())


def holds(found: list[object], secret: str) -> list[object]:
    raw = secret.encode()
    return [o for o in found if (isinstance(o, str) and secret in o) or (isinstance(o, (bytes, bytearray)) and raw in o)]


def test_a_telnet_password_typed_in_the_terminal_stays_out_of_the_results_notices_and_logs(rig, telnet_server, tmp_path):
    server = telnet_server(b"login: ")
    path = write_list(tmp_path, [device("sw1", "telnet", "127.0.0.1", server.port)])
    r = rig(devices_file=path)
    result = r.api.connect(params("sw1"))
    gen = result["generation"]
    assert wait_for(lambda: r.screen.output_text() == "login: ")
    server.release()
    r.api.send_input(gen, "admin\r")
    server._conn.sendall(b"\r\nPassword: ")
    assert wait_for(lambda: r.screen.output_text().endswith("Password: "))
    r.api.send_input(gen, TELNET_PASSWORD + "\r")
    assert wait_for(lambda: TELNET_PASSWORD.encode() in bytes(server.received))  # 機器へは届く
    r.api.disconnect(gen)
    assert TELNET_PASSWORD not in repr(result) and TELNET_PASSWORD not in json.dumps(r.screen.events)
    for log in r.log_directory.glob("*.events.jsonl"):
        text = log.read_text("utf-8")
        assert TELNET_PASSWORD not in text and "パスワードを入力（記録しない）" in text  # ②には「入力した」とだけ残る
    assert not holds(reachable(r.api, stop=(OpenedTerminal,)), TELNET_PASSWORD)
    assert not holds(reachable(r.notifier), TELNET_PASSWORD)


def test_an_ssh_device_asks_for_the_password_in_the_small_window_and_it_is_kept_nowhere(rig, ssh_host, tmp_path):
    host = ssh_host()
    r = rig(devices_file=write_list(tmp_path, [device("sw-ssh", "ssh", "127.0.0.1", host.port, username=USERNAME)]))
    record_host_key(r.known_hosts, host, device="sw-ssh")
    outcome: dict = {}

    import threading

    worker = threading.Thread(target=lambda: outcome.update(r.api.connect(params("sw-ssh"))))
    worker.start()
    assert wait_for(lambda: r.screen.of("prompt"))
    prompt = r.screen.of("prompt")[0]
    assert prompt["kind"] == "password" and prompt["device"] == "sw-ssh"
    assert host.auth_log == []  # 認証を試す前に窓が出る（none は送らない。REQ-55）
    assert r.api.prompt_answer(prompt["id"], [PASSWORD]) == {"ok": True}
    worker.join(10)
    assert outcome["ok"] is True and outcome["title"] == "sw-ssh - SSH"
    assert host.auth_log == ["password"]
    assert [e for e in r.screen.of("prompt_close")] == []  # 答えが届いた窓は、画面が自分で閉じる
    assert PASSWORD not in repr(outcome) and PASSWORD not in json.dumps(r.screen.events)
    for log in r.log_directory.iterdir():
        assert PASSWORD.encode() not in log.read_bytes()
    # つなぎの部品・質問の仕組み・知らせのスレッドから参照をたどって届くものに、パスワードの文字も、例外・呼び出しの記録も無い。
    # （開いたセッションの先、paramiko の接続の中の認証の記録は、この部品の外。REQ-19 の形で入れたパスワードも同じ）
    found = reachable(r.api, stop=(OpenedTerminal,))
    assert not holds(found, PASSWORD)
    assert not holds(reachable(r.notifier), PASSWORD)
    assert not holds(reachable(r.api._asker), PASSWORD) and r.api._asker.pending_count() == 0
    assert not [o for o in found if isinstance(o, (BaseException, types.TracebackType, types.FrameType))]
    session = r.session_of(outcome["generation"])
    assert PASSWORD not in repr(vars(session)) and PASSWORD not in repr(session._channel)


def test_a_public_key_that_works_means_the_password_is_never_asked(rig, ssh_host, tmp_path):
    from tests.terminal.fake_ssh_hosts import make_key

    key_path = tmp_path / "id_test"
    key = make_key("ed25519", key_path)
    host = ssh_host(methods=("publickey", "password"), authorized_keys=[key])
    r = rig(devices_file=write_list(tmp_path, [device("sw-key", "ssh", "127.0.0.1", host.port, username=USERNAME,
                                                      key_file=str(key_path))]))
    record_host_key(r.known_hosts, host, device="sw-key")
    result = r.api.connect(params("sw-key"))
    assert result["ok"] is True
    assert host.auth_log == ["publickey"] and r.screen.of("prompt") == []  # 公開鍵で入れれば聞かない
