"""機器につないで AI が打てる状態にする道具（tools/open_device.py。REQ-38）。127.0.0.1 の偽の SSH サーバーと、偽の端末だけを使う。

実機・外のネットワークには触れない。値はすべて架空。ホスト鍵は受け入れない（記録の無い鍵・違う鍵は、何も送らず終了コード 2 で断る）。
"""

from __future__ import annotations

import ast
import socket
import threading
from dataclasses import dataclass
from pathlib import Path

import pytest

from commandpilot.safety.gate.screen import check_screen
from commandpilot.settings.devices.model import DeviceList, Folder
from commandpilot.terminal.open_terminal import LogSettings
from commandpilot.tools import open_device as od
from commandpilot.tools.open_device import OpenDeviceError, open_device
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.support import make_device
from tests.terminal.fake_ssh_hosts import PASSWORD, USERNAME, FakeSshHost, make_key, record_host_key

PROMPT = "core-sw01# "


@pytest.fixture
def host():
    server = FakeSshHost()
    yield server
    server.close()


@pytest.fixture
def known(tmp_path: Path) -> Path:
    return tmp_path / "data" / "known_hosts.json"


@pytest.fixture
def log_settings(tmp_path: Path) -> LogSettings:
    return LogSettings(tmp_path / "logs", timestamps=False)


def devices_of(device) -> DeviceList:  # noqa: ANN001
    return DeviceList(roots=[Folder("本番")], devices=[device])


def ssh_device(server: FakeSshHost, **kw):  # noqa: ANN003, ANN201
    options = dict(kind="ssh", host="127.0.0.1", port=server.port, username=USERNAME, hostname=None)
    options.update(kw)
    return make_device("core1", ("本番",), **options)


class Secrets:
    """伏せ読みの代わり。聞かれた文を覚える。"""

    def __init__(self, answer: str | None = PASSWORD) -> None:
        self.answer = answer
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str | None:
        self.prompts.append(prompt)
        return self.answer


def send_prompt_later(server: FakeSshHost, text: bytes = PROMPT.encode()) -> threading.Thread:
    """端末が開いたら、機器の側からプロンプトを出す（開く処理は、最初のプロンプトを待つ）。"""

    def run() -> None:
        try:
            server.send(text)
        except Exception:  # noqa: BLE001 - 接続が開かなかったテストでは何もしない
            pass

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# ---- ホスト鍵：受け入れない（何も送らず 2） ----


def test_an_unrecorded_host_key_is_refused_with_the_accept_guide_and_nothing_is_sent(host, known, log_settings):
    device = ssh_device(host)
    secrets = Secrets()
    with pytest.raises(OpenDeviceError) as caught:
        open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, ask_secret=secrets, prompt_timeout=2)
    exc = caught.value
    assert exc.kind == od.KIND_HOST_KEY and exc.exit_code == 2
    assert "hostkeys accept core1" in exc.message and "何も送っていません" in exc.message
    assert host.auth_log == [] and bytes(host.received) == b""  # ログインも、コマンドの送信もしていない
    assert secrets.prompts == []  # パスワードも聞いていない
    assert not known.exists()  # この道具は鍵を記録しない（受け入れる口は hostkeys だけ）


def test_a_changed_host_key_is_refused_with_the_replace_guide(host, known, log_settings):
    record_host_key(known, host, device="core1")
    host.replace_host_key(make_key("ecdsa"))
    device = ssh_device(host)
    with pytest.raises(OpenDeviceError) as caught:
        open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, ask_secret=Secrets(), prompt_timeout=2)
    exc = caught.value
    assert exc.kind == od.KIND_HOST_KEY and exc.exit_code == 2
    assert "hostkeys replace core1" in exc.message and "入れ替わり" in exc.message
    assert host.auth_log == [] and bytes(host.received) == b""


# ---- つながる ----


def test_it_opens_waits_for_the_first_prompt_and_returns_a_usable_link(host, known, log_settings):
    record_host_key(known, host, device="core1")
    device = ssh_device(host)
    secrets = Secrets()
    send_prompt_later(host)
    opened = open_device(
        devices_of(device), device, log_settings=log_settings, known_hosts=known, ask_secret=secrets, prompt_timeout=15, quiet_seconds=0.3
    )
    try:
        assert opened.device is device and opened.destination == f"127.0.0.1:{host.port}"
        assert str(host.port) in opened.label and "core1" in opened.label
        state = opened.link.screen_state()
        assert state is not None and check_screen(state).ok  # プロンプトにいる
        assert state.last_line == PROMPT.strip()
        assert host.auth_log[-1] == "password"
        assert bytes(host.received) == b""  # 開く処理は何も送らない
        assert secrets.prompts and PASSWORD not in "".join(secrets.prompts)  # 聞くときの文に、秘密は入らない
    finally:
        opened.close()
    opened.close()  # 何度閉じてもよい


def test_without_ask_secret_the_password_is_not_asked(host, known, log_settings):
    record_host_key(known, host, device="core1")
    device = ssh_device(host)
    with pytest.raises(OpenDeviceError) as caught:
        open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, ask_secret=None, prompt_timeout=3)
    assert caught.value.exit_code == 1 and caught.value.kind == od.KIND_UNREACHABLE
    assert "password" not in host.auth_log  # 聞けないので、パスワードは送っていない
    assert PASSWORD not in caught.value.message


def test_a_wrong_password_fails_with_1_and_the_secret_is_not_in_the_message(host, known, log_settings):
    record_host_key(known, host, device="core1")
    device = ssh_device(host)
    secrets = Secrets("Wrong-Pass-9")
    with pytest.raises(OpenDeviceError) as caught:
        open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, ask_secret=secrets, prompt_timeout=3)
    assert caught.value.exit_code == 1 and caught.value.kind == od.KIND_UNREACHABLE
    assert "Wrong-Pass-9" not in caught.value.message and PASSWORD not in caught.value.message
    assert secrets.prompts  # 渡されていれば聞く


def test_a_closed_port_fails_with_1(known, log_settings):
    class Gone:
        port = closed_port()

    device = ssh_device(Gone)
    with pytest.raises(OpenDeviceError) as caught:
        open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, ask_secret=Secrets(), prompt_timeout=3)
    assert caught.value.exit_code == 1 and caught.value.kind == od.KIND_UNREACHABLE and "core1" in caught.value.message


def test_a_device_without_a_username_is_refused_with_2_before_connecting(host, known, log_settings):
    device = ssh_device(host, username=None)
    with pytest.raises(OpenDeviceError) as caught:
        open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, ask_secret=Secrets(), prompt_timeout=2)
    assert caught.value.exit_code == 2 and caught.value.kind == od.KIND_BAD_DEVICE and "ユーザー名" in caught.value.message
    assert host.connections == 0  # つながってもいない


# ---- 最初のプロンプト（偽の端末を、opener の差し替えで使う） ----


@dataclass
class FakeTerminal:
    """``OpenedTerminal`` の代わり（偽の端末を包む）。閉じた回数を数える。"""

    fake: FakeDevice
    closed: int = 0

    @property
    def session(self):  # noqa: ANN201
        return self.fake.session

    @property
    def screen(self):  # noqa: ANN201
        return self.fake.screen

    @property
    def log(self):  # noqa: ANN201
        return self.fake.log

    def close(self) -> None:
        self.closed += 1


def fake_open(prompt: str):  # noqa: ANN201
    made: list[FakeTerminal] = []
    fakes: list[FakeDevice] = []

    def opener(target, **kwargs):  # noqa: ANN001, ANN003, ANN202
        fake = FakeDevice(prompt=prompt, kind="telnet")
        fakes.append(fake)
        fake.gate_link.close()  # 偽の端末が自分で付けたつなぎを外す（開く処理が、自分のつなぎを付ける）
        terminal = FakeTerminal(fake)
        made.append(terminal)
        return terminal

    return opener, made, fakes


def telnet_device():  # noqa: ANN201
    return make_device("core1", ("本番",), kind="telnet", host="192.0.2.11", port=23, username=None)


def test_it_returns_once_the_output_stops_and_the_prompt_is_learned(known, log_settings):
    opener, made, fakes = fake_open(PROMPT)
    device = telnet_device()
    try:
        opened = open_device(
            devices_of(device), device, log_settings=log_settings, known_hosts=known, opener=opener, prompt_timeout=5, quiet_seconds=0.1,
            poll_seconds=0.01,
        )
        assert opened.destination == "192.0.2.11:23" and opened.notices == ()
        state = opened.link.screen_state()
        assert state is not None and check_screen(state).ok
        opened.close()
        assert made[0].closed == 1
    finally:
        for fake in fakes:
            fake.close()


def test_when_the_prompt_does_not_appear_in_time_it_fails_with_1_and_closes_the_terminal(known, log_settings):
    opener, made, fakes = fake_open("Welcome to fake linux\r\n")  # 出力はあるが、プロンプトの行が無い
    device = telnet_device()
    try:
        with pytest.raises(OpenDeviceError) as caught:
            open_device(
                devices_of(device), device, log_settings=log_settings, known_hosts=known, opener=opener, prompt_timeout=0.6, quiet_seconds=0.05,
                poll_seconds=0.01,
            )
        assert caught.value.exit_code == 1 and caught.value.kind == od.KIND_NO_PROMPT and "何も送っていません" in caught.value.message
        assert made[0].closed == 1  # 開いた分は閉じてから返す
        assert fakes[0].link.lines == []
    finally:
        for fake in fakes:
            fake.close()


def test_a_connection_closed_before_the_first_prompt_fails_with_1(known, log_settings):
    opener, made, fakes = fake_open("Welcome to fake linux\r\n")
    device = telnet_device()
    try:
        def closing(target, **kwargs):  # noqa: ANN001, ANN003, ANN202
            terminal = opener(target, **kwargs)
            terminal.fake.end()
            terminal.fake.session.close()
            return terminal

        with pytest.raises(OpenDeviceError) as caught:
            open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, opener=closing, prompt_timeout=3,
                        quiet_seconds=0.05, poll_seconds=0.01)
        assert caught.value.exit_code == 1 and made[0].closed == 1
    finally:
        for fake in fakes:
            fake.close()


# ---- ログインの指定は safety/connect に移した ----


def test_login_spec_lives_in_safety_and_the_gui_name_still_works():
    from commandpilot.gui import credential_use
    from commandpilot.safety.connect import login_spec

    assert credential_use.build_login_spec is login_spec.build_login_spec
    tree = ast.parse(Path(login_spec.__file__).read_text(encoding="utf-8"))
    imported = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    imported += [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    assert not any(name == "commandpilot.gui" or name.startswith("commandpilot.gui.") for name in imported)


def test_the_headless_terminal_is_200_by_50(known, log_settings):
    """画面なしの端末は 200 桁×50 行で開く（80 桁では ps の行が切れ、折り返しの続きが伏せられるため。決定者の決定 2026-11-18）。"""
    opener, made, fakes = fake_open(PROMPT)
    sizes: list[object] = []

    def recording(target, **kwargs):  # noqa: ANN001, ANN003, ANN202
        sizes.append(kwargs.get("size"))
        return opener(target, **kwargs)

    device = telnet_device()
    try:
        opened = open_device(
            devices_of(device), device, log_settings=log_settings, known_hosts=known, opener=recording, prompt_timeout=5, quiet_seconds=0.1,
            poll_seconds=0.01,
        )
        opened.close()
        assert sizes == [(200, 50)]
    finally:
        for fake in fakes:
            fake.close()
