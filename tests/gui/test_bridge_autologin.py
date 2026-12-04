"""機器一覧から選んだ接続の自動ログイン（REQ-23）：SSH（接続の手続きの中の認証）・Telnet（画面の最後の行で送る）・特権のパスワードの確認。

偽の SSH サーバー・偽のログインサーバーは 127.0.0.1。keyring はメモリ（tests/conftest.py）。値はすべて架空。
パスワードは、画面の知らせ・返り値・端末ログ（①②）のどこにも出ない。
"""

from __future__ import annotations

import json
import socket
import threading
from collections import deque
from pathlib import Path

import pytest

from commandpilot.settings.credentials.book import CredentialBook
from commandpilot.settings.devices.model import Device, Folder, LoginPrompts
from commandpilot.terminal.open_terminal import open_terminal
from tests.gui.helpers import Rig, wait_for
from tests.gui.test_bridge_devices import device, params, write_list
from tests.gui.test_bridge_prompts import Connecting, prompts
from tests.terminal.fake_ssh_hosts import (
    ANSWER_ONE,
    PASSPHRASE,
    PASSWORD,
    USERNAME,
    FakeSshHost,
    make_key,
    record_host_key,
)

TELNET_PASSWORD = "Fake-Telnet-Pass-5"  # 架空
ENABLE = "Fake-Enable-Pass-6"
JUMP_PASSWORD = "Fake-Jump-Pass-7"
TARGET_PASSWORD = "Fake-Target-Pass-8"
SECRETS = (PASSWORD, TELNET_PASSWORD, ENABLE, JUMP_PASSWORD, TARGET_PASSWORD, PASSPHRASE, "Wrong-Stored-Pass-9")


class ScriptServer:
    """1回つなぐ偽のログインサーバー。決めた文を送り、届いた行（CR で終わる）ごとに、決めた答えを順に1つずつ返す。ユーザー名は聞き、
    パスワードは返さない（打った文字を返さない）。"""

    def __init__(self, greeting: bytes = b"", replies: tuple[bytes, ...] = ()) -> None:
        self._greeting = greeting
        self._replies = deque(replies)
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(1)
        self.port: int = self._listener.getsockname()[1]
        self.received = bytearray()
        self._conn: socket.socket | None = None
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        try:
            conn, _ = self._listener.accept()
        except OSError:
            return
        self._conn = conn
        with conn:
            conn.settimeout(5)
            try:
                if self._greeting:
                    conn.sendall(self._greeting)
                while True:
                    data = conn.recv(4096)
                    if not data:
                        return
                    self.received.extend(data)
                    for _ in range(data.count(b"\r")):
                        if self._replies:
                            conn.sendall(self._replies.popleft())
            except OSError:
                return

    def send(self, data: bytes) -> None:
        assert self._conn is not None
        self._conn.sendall(data)

    def close(self) -> None:
        self._listener.close()
        self._thread.join(timeout=5)


@pytest.fixture
def servers():
    made: list = []
    yield made
    for server in made:
        server.close()


@pytest.fixture
def ssh_host(servers):
    def make(**options) -> FakeSshHost:
        host = FakeSshHost(**options)
        servers.append(host)
        return host

    return make


@pytest.fixture
def script_server(servers):
    def make(greeting: bytes = b"", replies: tuple[bytes, ...] = ()) -> ScriptServer:
        server = ScriptServer(greeting, replies)
        servers.append(server)
        return server

    return make


def fast_opener(target, **kwargs):
    """見張りの待ち時間を短くした開く処理（時間切れ・繰り返しの見張りを待たずに確かめる）。"""
    return open_terminal(target, login_options={"wait_seconds": 0.6, "repeat_seconds": 0.5, "poll_seconds": 0.05}, **kwargs)


@pytest.fixture
def rig(tmp_path: Path, servers):  # servers に依存させ、窓の側を先に閉じる
    made: list[Rig] = []

    def make(devices: list[Device], folders: list[Folder] | None = None, credentials=(), fast: bool = False, **options) -> Rig:
        devices_file = write_list(tmp_path, devices, folders)
        credentials_file = tmp_path / "settings" / "credentials.toml"
        book = CredentialBook(credentials_file, devices_file)
        for item in credentials:
            name, username, auth, secret = item[:4]
            book.add(name, username, auth, secret, **(item[4] if len(item) > 4 else {}))
        if fast:
            options["opener"] = fast_opener
        r = Rig(tmp_path, devices_file=devices_file, credentials_file=credentials_file, **options)
        made.append(r)
        return r

    yield make
    for r in made:
        r.close()


def ssh_device(name: str, port: int, **kwargs) -> Device:
    return device(name, "ssh", "127.0.0.1", port, **kwargs)


def kinds(r: Rig) -> list[str]:
    return [e["type"] for e in r.screen.events]


def codes(r: Rig) -> list[str]:
    return [e["code"] for e in r.screen.of("notice")]


def assert_no_secret_anywhere(r: Rig, *results: dict) -> None:
    dumped = json.dumps([r.screen.events, *results], ensure_ascii=False)
    for secret in SECRETS:
        assert secret not in dumped, secret
        for log in r.log_directory.iterdir():
            assert secret.encode() not in log.read_bytes(), (secret, log.name)


def events_log(r: Rig, result: dict) -> list[dict]:
    r.api.disconnect(result["generation"])
    path = r.log_directory / result["events_log"]
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


# ---- SSH：接続の手続きの中でパスワード・鍵で認証する ----


def test_an_ssh_device_with_a_stored_password_connects_without_the_small_window(rig, ssh_host):
    host = ssh_host()
    r = rig([ssh_device("sw-ssh", host.port, credential="lab")], credentials=[("lab", USERNAME, "password", PASSWORD)])
    record_host_key(r.known_hosts, host, device="sw-ssh")
    result = r.api.connect(params("sw-ssh"))
    assert result["ok"] is True and result["title"] == "sw-ssh - SSH"
    assert prompts(r) == [] and host.auth_log == ["password"]
    assert not [c for c in codes(r) if c.startswith(("credential_", "autologin_"))]
    assert_no_secret_anywhere(r, result)


def test_the_device_username_comes_first_and_the_credential_username_fills_the_gap(rig, ssh_host):
    host = ssh_host(username="devuser")
    r = rig([ssh_device("with-user", host.port, username="devuser", credential="lab")],
            credentials=[("lab", "ignored-user", "password", PASSWORD)])
    record_host_key(r.known_hosts, host, device="with-user")
    assert r.api.connect(params("with-user"))["ok"] is True and prompts(r) == []  # 機器の欄のユーザー名で入れた


def test_the_credential_username_is_used_when_the_device_has_none(rig, ssh_host):
    host = ssh_host(username="creduser")
    r = rig([ssh_device("no-user", host.port, credential="lab")], credentials=[("lab", "creduser", "password", PASSWORD)])
    record_host_key(r.known_hosts, host, device="no-user")
    assert r.api.connect(params("no-user"))["ok"] is True and prompts(r) == []  # 欄が無ければ資格情報のユーザー名


def test_every_stage_of_a_jump_chain_uses_its_own_credential(rig, ssh_host):
    bastion = ssh_host(relay=True)
    target = ssh_host(username="tgtuser", password=TARGET_PASSWORD)
    r = rig([ssh_device("bastion", bastion.port, credential="jump"),
             ssh_device("core", target.port, credential="tgt", jump_hosts=("bastion",))],
            credentials=[("jump", USERNAME, "password", PASSWORD), ("tgt", "tgtuser", "password", TARGET_PASSWORD)])
    record_host_key(r.known_hosts, bastion, device="bastion")
    record_host_key(r.known_hosts, target, device="core")
    result = r.api.connect(params("core"))
    assert result["ok"] is True and prompts(r) == []
    assert bastion.auth_log == ["password"] and target.auth_log == ["password"]
    assert bastion.forwards == [("127.0.0.1", target.port)]
    assert_no_secret_anywhere(r, result)


def test_the_stored_passphrase_of_the_credential_key_file_opens_the_key_without_the_window(rig, ssh_host, tmp_path):
    key_path = tmp_path / "id_locked"
    key = make_key("ed25519", key_path, passphrase=PASSPHRASE)
    host = ssh_host(methods=("publickey",), authorized_keys=[key])
    r = rig([ssh_device("sw-key", host.port, credential="keycred")],
            credentials=[("keycred", USERNAME, "key_file", PASSPHRASE, {"key_file": str(key_path)})])
    record_host_key(r.known_hosts, host, device="sw-key")
    result = r.api.connect(params("sw-key"))
    assert result["ok"] is True and prompts(r) == [] and host.auth_log == ["publickey"]
    assert_no_secret_anywhere(r, result)


def test_a_credential_name_that_is_not_in_the_list_is_told_first_and_then_the_person_is_asked(rig, ssh_host):
    host = ssh_host()
    r = rig([ssh_device("sw-ssh", host.port, username=USERNAME, credential="nothere")])
    record_host_key(r.known_hosts, host, device="sw-ssh")
    call = Connecting(r, params("sw-ssh"))
    assert wait_for(lambda: prompts(r))
    notices = [e for e in r.screen.of("notice") if e["code"] == "credential_missing"]
    assert len(notices) == 1 and "認証情報「nothere」がありません" in notices[0]["message"] and notices[0]["level"] == "warning"
    assert r.screen.events.index(notices[0]) < r.screen.events.index(prompts(r)[0])  # 知らせが先、窓があと
    assert prompts(r)[0]["kind"] == "password"
    r.api.prompt_answer(prompts(r)[0]["id"], [PASSWORD])
    assert call.join()["ok"] is True and host.auth_log == ["password"]


def test_a_keyring_that_cannot_be_read_is_told_and_the_person_is_asked(rig, ssh_host, memory_keyring):
    host = ssh_host()
    r = rig([ssh_device("sw-ssh", host.port, credential="lab")], credentials=[("lab", USERNAME, "password", PASSWORD)])
    record_host_key(r.known_hosts, host, device="sw-ssh")
    memory_keyring.fail_on = {"cred/lab/login"}
    call = Connecting(r, params("sw-ssh"))
    assert wait_for(lambda: prompts(r))
    notices = [e for e in r.screen.of("notice") if e["code"] == "credential_unavailable"]
    assert len(notices) == 1 and "lab" in notices[0]["message"] and "cred/" not in notices[0]["message"]
    r.api.prompt_answer(prompts(r)[0]["id"], [PASSWORD])
    result = call.join()
    assert result["ok"] is True and host.auth_log == ["password"]
    assert_no_secret_anywhere(r, result)


def test_a_wrong_stored_password_is_not_answered_to_keyboard_interactive_automatically(rig, ssh_host):
    host = ssh_host(methods=("password", "keyboard-interactive"), questions=[[("Code: ", False)]], answers=[ANSWER_ONE])
    r = rig([ssh_device("sw-ssh", host.port, credential="lab")], credentials=[("lab", USERNAME, "password", "Wrong-Stored-Pass-9")])
    record_host_key(r.known_hosts, host, device="sw-ssh")
    call = Connecting(r, params("sw-ssh"))
    assert wait_for(lambda: prompts(r))
    prompt = prompts(r)[0]
    assert prompt["kind"] == "interactive" and prompt["questions"] == [{"text": "Code: ", "echo": False}]  # 人に出る
    assert host.kbd_responses == [] and host.auth_log == ["password", "keyboard-interactive"]
    r.api.prompt_answer(prompt["id"], [ANSWER_ONE])
    result = call.join()
    assert result["ok"] is True and host.kbd_responses == [[ANSWER_ONE]]
    assert_no_secret_anywhere(r, result)


# ---- Telnet：画面の最後の行がログインの合図で終わっているとき、1回ずつ送る ----

LOGIN_GREETING = b"Welcome\r\nlogin: "


def login_replies() -> tuple[bytes, ...]:
    return (b"\r\nPassword: ", b"\r\nRouter> ")


def test_a_telnet_device_logs_in_automatically_and_the_log_says_only_what_was_sent(rig, script_server):
    server = script_server(LOGIN_GREETING, login_replies())
    r = rig([device("sw-tel", "telnet", "127.0.0.1", server.port, credential="lab")],
            credentials=[("lab", "admin", "password", TELNET_PASSWORD)], fast=True)
    result = r.api.connect(params("sw-tel"))
    assert result["ok"] is True
    assert wait_for(lambda: bytes(server.received) == b"admin\r" + TELNET_PASSWORD.encode() + b"\r")  # この順に1回ずつ
    assert wait_for(lambda: r.screen.output_text().endswith("Router> "))
    records = events_log(r, result)
    sent = [(x["what"], x["by"], x["note"]) for x in records if x["kind"] == "login_send"]
    assert sent == [("username", "auto", "ユーザー名を送った（自動ログイン）"), ("password", "auto", "パスワードを送った（自動ログイン）")]
    assert not [c for c in codes(r) if c.startswith("autologin_")]
    assert_no_secret_anywhere(r, result)


def test_the_credentials_username_is_not_used_when_the_device_has_its_own(rig, script_server):
    server = script_server(LOGIN_GREETING, login_replies())
    r = rig([device("sw-tel", "telnet", "127.0.0.1", server.port, username="devuser", credential="lab")],
            credentials=[("lab", "admin", "password", TELNET_PASSWORD)], fast=True)
    assert r.api.connect(params("sw-tel"))["ok"] is True
    assert wait_for(lambda: bytes(server.received) == b"devuser\r" + TELNET_PASSWORD.encode() + b"\r")


CUSTOM = LoginPrompts(("usuario>",), ("clave>",))
CUSTOM_GREETING = b"Banner\r\nUsuario> "
CUSTOM_REPLIES = (b"\r\nClave> ", b"\r\n> ")


def test_without_the_added_pattern_nothing_is_sent_and_the_person_is_told(rig, script_server):
    server = script_server(CUSTOM_GREETING, CUSTOM_REPLIES)
    r = rig([device("sw-tel", "telnet", "127.0.0.1", server.port, credential="lab")],
            credentials=[("lab", "admin", "password", TELNET_PASSWORD)], fast=True)
    assert r.api.connect(params("sw-tel"))["ok"] is True
    assert wait_for(lambda: "autologin_no_cue" in codes(r), 5)
    notice = [e for e in r.screen.of("notice") if e["code"] == "autologin_no_cue"][0]
    assert notice["message"] == "ログインプロンプトが見つかりませんでした。手動で入力してください"
    assert bytes(server.received) == b""  # 何も送っていない
    assert_no_secret_anywhere(r)


def test_a_pattern_added_on_the_device_is_picked_up(rig, script_server):
    server = script_server(CUSTOM_GREETING, CUSTOM_REPLIES)
    r = rig([device("sw-tel", "telnet", "127.0.0.1", server.port, credential="lab", login_prompts=CUSTOM)],
            credentials=[("lab", "admin", "password", TELNET_PASSWORD)], fast=True)
    assert r.api.connect(params("sw-tel"))["ok"] is True
    assert wait_for(lambda: bytes(server.received) == b"admin\r" + TELNET_PASSWORD.encode() + b"\r")
    assert "autologin_no_cue" not in codes(r)


def test_a_pattern_added_on_the_folder_is_picked_up_and_the_child_folder_inherits_it(rig, script_server):
    server = script_server(CUSTOM_GREETING, CUSTOM_REPLIES)
    folders = [Folder("親", children=[Folder("子")], login_prompts=CUSTOM)]
    r = rig([device("sw-tel", "telnet", "127.0.0.1", server.port, ("親", "子"), credential="lab")], folders,
            credentials=[("lab", "admin", "password", TELNET_PASSWORD)], fast=True)
    assert r.api.connect(params("sw-tel"))["ok"] is True
    assert wait_for(lambda: bytes(server.received) == b"admin\r" + TELNET_PASSWORD.encode() + b"\r")


def test_a_child_folder_with_an_empty_form_stops_the_parents_pattern(rig, script_server):
    server = script_server(CUSTOM_GREETING, CUSTOM_REPLIES)
    folders = [Folder("親", children=[Folder("子", login_prompts=LoginPrompts())], login_prompts=CUSTOM)]
    r = rig([device("sw-tel", "telnet", "127.0.0.1", server.port, ("親", "子"), credential="lab")], folders,
            credentials=[("lab", "admin", "password", TELNET_PASSWORD)], fast=True)
    assert r.api.connect(params("sw-tel"))["ok"] is True
    assert wait_for(lambda: "autologin_no_cue" in codes(r), 5)
    assert bytes(server.received) == b""


def test_a_credential_that_is_not_in_the_list_means_no_auto_login_and_a_notice(rig, script_server):
    server = script_server(LOGIN_GREETING, login_replies())
    r = rig([device("sw-tel", "telnet", "127.0.0.1", server.port, credential="nothere")], fast=True)
    assert r.api.connect(params("sw-tel"))["ok"] is True
    assert wait_for(lambda: "credential_missing" in codes(r))
    assert wait_for(lambda: r.screen.output_text().endswith("login: "))
    assert bytes(server.received) == b"" and not [c for c in codes(r) if c.startswith("autologin_")]  # 手で入力してもらう


def test_a_keyring_that_cannot_be_read_stops_the_auto_login_with_a_notice_that_has_no_secret(rig, script_server, memory_keyring):
    server = script_server(LOGIN_GREETING, login_replies())
    r = rig([device("sw-tel", "telnet", "127.0.0.1", server.port, credential="lab")],
            credentials=[("lab", "admin", "password", TELNET_PASSWORD)], fast=True)
    memory_keyring.fail_on = {"cred/lab/login"}
    assert r.api.connect(params("sw-tel"))["ok"] is True
    assert wait_for(lambda: "autologin_secret_unavailable" in codes(r))
    notice = [e for e in r.screen.of("notice") if e["code"] == "autologin_secret_unavailable"][0]
    assert "lab" in notice["message"] and "cred/" not in notice["message"] and "手動で入力" in notice["message"]
    assert bytes(server.received) == b"admin\r"  # ユーザー名は送れた。パスワードは読めずに送らない
    assert_no_secret_anywhere(r)


# ---- 特権のパスワード：人が選んだときだけ送る ----


def open_ssh_with_enable(rig, ssh_host):
    host = ssh_host()
    r = rig([ssh_device("sw-ssh", host.port, credential="lab")],
            credentials=[("lab", USERNAME, "password", PASSWORD, {"enable": ENABLE})])
    record_host_key(r.known_hosts, host, device="sw-ssh")
    result = r.api.connect(params("sw-ssh"))
    assert result["ok"] is True and prompts(r) == []
    host.wait_channel()
    return r, host, result


def ask_enable(r: Rig, host: FakeSshHost, gen: int) -> dict:
    """人が enable と Enter を打ち、機器がパスワードを聞く。画面に出た確認（privileged の知らせ）を返す。"""
    r.api.send_input(gen, "enable\r")
    assert host.wait_for(lambda: b"enable\r" in host.received)
    host.send(b"\r\nPassword: ")
    assert wait_for(lambda: r.screen.of("privileged"))
    return r.screen.of("privileged")[0]


def sent_after_enable(host: FakeSshHost) -> bytes:
    return bytes(host.received).split(b"enable\r", 1)[1]


def test_the_question_comes_with_an_id_and_nothing_is_sent_until_the_person_chooses(rig, ssh_host):
    r, host, result = open_ssh_with_enable(rig, ssh_host)
    ask = ask_enable(r, host, result["generation"])
    assert ask["gen"] == result["generation"] and isinstance(ask["id"], int) and ask["id"] >= 1
    assert ask["message"] == "enable パスワードを送信しますか？"
    assert wait_for(lambda: True) and not host.wait_for(lambda: sent_after_enable(host) != b"", 0.5)  # 自動では送らない
    assert ENABLE.encode() not in bytes(host.received)


def test_choosing_send_sends_the_enable_password_once_and_the_log_says_a_person_chose(rig, ssh_host):
    r, host, result = open_ssh_with_enable(rig, ssh_host)
    gen = result["generation"]
    ask = ask_enable(r, host, gen)
    answer = r.api.privileged_answer(gen, ask["id"], True)
    assert answer == {"ok": True, "result": "sent"}
    assert host.wait_for(lambda: sent_after_enable(host) == ENABLE.encode() + b"\r")
    assert wait_for(lambda: [e for e in r.screen.of("privileged_close") if e["id"] == ask["id"]])
    assert [e["reason"] for e in r.screen.of("privileged_close")] == ["sent"]
    assert r.api.privileged_answer(gen, ask["id"], True)["result"] == "unknown"  # 同じ確認には2回答えられない
    records = events_log(r, result)
    login = [x for x in records if x["kind"] == "login_send"]
    assert [(x["what"], x["by"], x["note"]) for x in login] == [("enable", "human", "enable パスワードを送信した（ユーザーが選択）")]
    for secret in (ENABLE, PASSWORD):
        assert secret not in json.dumps(r.screen.events, ensure_ascii=False)
        for log in r.log_directory.iterdir():
            assert secret.encode() not in log.read_bytes()


def test_choosing_not_to_send_sends_nothing(rig, ssh_host):
    r, host, result = open_ssh_with_enable(rig, ssh_host)
    gen = result["generation"]
    ask = ask_enable(r, host, gen)
    assert r.api.privileged_answer(gen, ask["id"], False) == {"ok": True, "result": "declined"}
    assert not host.wait_for(lambda: sent_after_enable(host) != b"", 0.5)
    assert [e["reason"] for e in r.screen.of("privileged_close")] == ["declined"]
    assert r.api.privileged_answer(gen, ask["id"], True)["result"] == "unknown"  # 取り消した確認では送れない
    assert not host.wait_for(lambda: sent_after_enable(host) != b"", 0.3)


def test_the_question_is_cancelled_when_the_person_types_something_else_and_a_late_send_does_nothing(rig, ssh_host):
    r, host, result = open_ssh_with_enable(rig, ssh_host)
    gen = result["generation"]
    ask = ask_enable(r, host, gen)
    r.api.send_input(gen, "x")  # 人がほかのキーを打った
    assert wait_for(lambda: r.screen.of("privileged_close"))
    close = r.screen.of("privileged_close")[0]
    assert close["id"] == ask["id"] and close["reason"] == "typed" and close["gen"] == gen
    assert r.api.privileged_answer(gen, ask["id"], True)["result"] == "unknown"
    assert host.wait_for(lambda: sent_after_enable(host) == b"x")  # 届いたのは人が打った x だけ
    assert ENABLE.encode() not in bytes(host.received)


def test_the_question_is_cancelled_when_the_turn_goes_to_the_ai(rig, ssh_host):
    r, host, result = open_ssh_with_enable(rig, ssh_host)
    gen = result["generation"]
    ask = ask_enable(r, host, gen)
    token = r.session_of(gen).begin_ai_turn()
    assert wait_for(lambda: r.screen.of("privileged_close"))
    assert r.screen.of("privileged_close")[0]["reason"] == "ai_turn"
    assert r.api.privileged_answer(gen, ask["id"], True)["result"] == "unknown"
    r.session_of(gen).end_ai_turn(token)
    assert ENABLE.encode() not in bytes(host.received)


def test_a_send_after_the_last_line_stopped_asking_for_a_password_is_not_sent(rig, ssh_host):
    r, host, result = open_ssh_with_enable(rig, ssh_host)
    gen = result["generation"]
    ask = ask_enable(r, host, gen)
    host.send(b"\r\nRouter# ")  # 機器がパスワードを聞くのをやめた（最後の行が形でなくなった）
    assert wait_for(lambda: r.screen.output_text().endswith("Router# "))
    answer = r.api.privileged_answer(gen, ask["id"], True)
    assert answer == {"ok": True, "result": "stale"}
    assert not host.wait_for(lambda: sent_after_enable(host) != b"", 0.5)
    assert [e["reason"] for e in r.screen.of("privileged_close")] == ["stale"]


def test_a_password_line_without_a_person_pressing_enter_is_never_asked(rig, ssh_host):
    r, host, result = open_ssh_with_enable(rig, ssh_host)
    host.send(b"Password: ")
    assert wait_for(lambda: r.screen.output_text().endswith("Password: "))
    assert not wait_for(lambda: r.screen.of("privileged"), 0.8)
    assert r.api.privileged_answer(result["generation"], 1, True)["result"] == "unknown"


def test_a_credential_without_an_enable_password_never_asks(rig, ssh_host):
    host = ssh_host()
    r = rig([ssh_device("sw-ssh", host.port, credential="lab")], credentials=[("lab", USERNAME, "password", PASSWORD)])
    record_host_key(r.known_hosts, host, device="sw-ssh")
    result = r.api.connect(params("sw-ssh"))
    host.wait_channel()
    r.api.send_input(result["generation"], "enable\r")
    assert host.wait_for(lambda: b"enable\r" in host.received)
    host.send(b"\r\nPassword: ")
    assert wait_for(lambda: r.screen.output_text().endswith("Password: "))
    assert not wait_for(lambda: r.screen.of("privileged"), 0.8)


def test_the_answer_for_a_closed_or_unknown_session_is_a_failure(rig, ssh_host):
    r, host, result = open_ssh_with_enable(rig, ssh_host)
    assert r.api.privileged_answer(9999, 1, True)["code"] == "not_connected"
    assert r.api.privileged_answer(result["generation"], 1, True) == {"ok": True, "result": "unknown"}


def test_a_telnet_device_asks_for_enable_after_the_auto_login_has_finished(rig, script_server):
    server = script_server(LOGIN_GREETING, (*login_replies(), b"\r\nPassword: ", b"\r\n# "))
    r = rig([device("sw-tel", "telnet", "127.0.0.1", server.port, credential="lab")],
            credentials=[("lab", "admin", "password", TELNET_PASSWORD, {"enable": ENABLE})], fast=True)
    result = r.api.connect(params("sw-tel"))
    gen = result["generation"]
    assert wait_for(lambda: bytes(server.received) == b"admin\r" + TELNET_PASSWORD.encode() + b"\r")
    watch = r.api._opened[gen].login_watch
    assert wait_for(lambda: watch.auto_finished, 5)  # パスワードを送ってから、繰り返しを見張る時間が過ぎた
    assert wait_for(lambda: r.screen.output_text().endswith("Router> "))
    r.api.send_input(gen, "enable\r")
    assert wait_for(lambda: r.screen.of("privileged"), 5)
    ask = r.screen.of("privileged")[0]
    assert bytes(server.received).endswith(b"enable\r")  # 聞いただけで、まだ送っていない
    assert r.api.privileged_answer(gen, ask["id"], True) == {"ok": True, "result": "sent"}
    assert wait_for(lambda: bytes(server.received).endswith(b"enable\r" + ENABLE.encode() + b"\r"))
    assert_no_secret_anywhere(r, result)
