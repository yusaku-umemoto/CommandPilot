"""ログインの見張り：シリアル（pyserial の ``socket://`` の偽の機器。127.0.0.1）の自動ログイン（REQ-23）。値はすべて架空。

Telnet と同じ台本・同じ決まりが、シリアルでも効くことを確かめる（シリアルは受けた LF の前に CR を補う）。
"""

from __future__ import annotations

import pytest

from commandpilot.terminal.login_watch import LoginSpec
from tests.terminal.fake_login_server import FakeLoginServer
from tests.terminal.fakes import wait_until
from tests.terminal.login_rig import PASSWORD, USERNAME, LoginRig


@pytest.fixture
def rigs(tmp_path):
    made: list[LoginRig] = []
    servers: list[FakeLoginServer] = []

    def make(greeting: bytes = b"console login: ", replies=(b"Password: ", b"console> "), *, spec: LoginSpec | None = None,
             login_options: dict | None = None, **server_options) -> LoginRig:
        server = FakeLoginServer(greeting, replies, hold_greeting=True, **server_options)
        servers.append(server)
        spec = spec or LoginSpec(credential="console", username=USERNAME, read_password=lambda: PASSWORD)
        rig = LoginRig(tmp_path, server, spec, kind="serial", login_options=login_options, release=False)
        made.append(rig)
        return rig

    yield make
    for rig in made:
        rig.close()
    for server in servers:
        server.close()


def secrets_absent(rig: LoginRig) -> None:
    rig.opened.log.wait_idle()
    assert PASSWORD not in rig.raw_text()
    assert PASSWORD not in rig.events_text()
    assert PASSWORD not in rig.all_event_messages()


def test_serial_sends_the_username_then_the_password_in_order(rigs):
    rig = rigs()
    assert rig.session.kind == "serial"
    rig.server.release()
    assert rig.wait_lines(2)
    assert rig.lines_sent() == [USERNAME.encode(), PASSWORD.encode()]
    assert rig.notices() == []
    secrets_absent(rig)


def test_serial_annotation_says_what_was_sent(rigs):
    rig = rigs()
    rig.server.release()
    assert rig.wait_lines(2)
    rig.opened.log.wait_idle()
    notes = [r["note"] for r in rig.event_records() if r["kind"] == "login_send"]
    assert notes == ["ユーザー名を送った（自動ログイン）", "パスワードを送った（自動ログイン）"]
    secrets_absent(rig)


def test_serial_banner_with_password_in_the_middle_is_not_answered(rigs):
    rig = rigs(b"Please enter your Password: when asked\r\n")
    rig.server.release()
    assert not wait_until(lambda: rig.server.received_lines(), 0.5)


def test_serial_repeated_cue_is_not_answered_twice(rigs):
    rig = rigs(replies=(b"Password: ", b"Login incorrect\r\nconsole login: "))
    rig.server.release()
    assert rig.wait_lines(2)
    assert wait_until(lambda: rig.notices("repeated"))
    assert not wait_until(lambda: len(rig.lines_sent()) > 2, 0.4)
    secrets_absent(rig)


def test_serial_without_a_cue_tells_the_human_and_sends_nothing(rigs):
    rig = rigs(b"boot messages\r\n", login_options={"wait_seconds": 0.3})
    rig.server.release()
    assert wait_until(lambda: rig.notices("no_cue"))
    assert rig.notices("no_cue")[0].message == "ログインプロンプトが見つかりませんでした。手動で入力してください"
    assert not rig.server.received_lines()


def test_serial_human_enter_before_a_cue_counts_the_wait_again(rigs):
    """Enter を押すまで何も出ない機器：人の Enter で待ちが数え直される。"""
    rig = rigs(b"", replies=(), login_options={"wait_seconds": 0.8})
    rig.server.release()
    import time

    time.sleep(0.5)
    rig.session.send_keys("\r")  # 人の Enter（合図はまだ無い）
    time.sleep(0.5)  # 最初から数えると 1.0 秒で時間切れ。数え直したので、まだ切れていない
    assert rig.notices("no_cue") == []
    rig.server.say(b"\r\nconsole login: ")
    assert wait_until(lambda: rig.server.received_lines() and rig.server.received_lines()[-1] == USERNAME.encode())


def test_serial_hold_and_ai_turn_stop_the_send(rigs):
    rig = rigs()
    rig.session.hold("test")
    rig.server.release()
    assert wait_until(lambda: rig.notices("blocked"))
    assert "AI の操作権がある間か送信を停止している間なので" in rig.notices("blocked")[0].message
    assert not rig.server.received_lines()


def test_serial_failing_secret_reader_gives_a_notice_without_the_exception(rigs):
    def broken() -> str:
        raise RuntimeError(f"boom {PASSWORD}")

    rig = rigs(spec=LoginSpec(credential="console", username=USERNAME, read_password=broken))
    rig.server.release()
    assert wait_until(lambda: rig.notices("secret_unavailable"))
    assert "boom" not in rig.notices("secret_unavailable")[0].message
    secrets_absent(rig)
    assert "boom" not in rig.all_event_messages()
