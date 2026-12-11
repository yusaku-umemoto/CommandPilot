"""ログインの見張り：Telnet の自動ログイン（REQ-23）。127.0.0.1 の台本どおりに答える偽のサーバーで確かめる。値はすべて架空。"""

from __future__ import annotations

import pytest

from commandpilot.terminal.login_watch import LoginSpec
from tests.terminal.fake_login_server import FakeLoginServer
from tests.terminal.fakes import wait_until
from tests.terminal.login_rig import PASSWORD, USERNAME, LoginRig

KIND = "telnet"


@pytest.fixture
def rigs(tmp_path):
    made: list[LoginRig] = []
    servers: list[FakeLoginServer] = []

    def make(greeting: bytes = b"switch01 login: ", replies=(b"Password: ", b"switch01> "), *, spec: LoginSpec | None = None,
             login_options: dict | None = None, hold: bool = True, **server_options) -> LoginRig:
        server = FakeLoginServer(greeting, replies, hold_greeting=hold, **server_options)
        servers.append(server)
        spec = spec or LoginSpec(credential="core", username=USERNAME, read_password=lambda: PASSWORD)
        rig = LoginRig(tmp_path, server, spec, kind=KIND, login_options=login_options, release=False)
        made.append(rig)
        return rig

    yield make
    for rig in made:
        rig.close()
    for server in servers:
        server.close()


def _slow_break(rig: LoginRig, seconds: float):
    """送りの列の先頭に、`seconds` 秒かかる Break を入れる（送った文字の受け口は呼ばれない）。終わったら立つ印を返す。"""
    import threading
    import time

    done = threading.Event()
    channel = rig.session._channel

    def slow_break() -> None:
        time.sleep(seconds)
        done.set()

    channel.send_break = slow_break
    rig.session.send_break()
    return done


def secrets_absent(rig: LoginRig) -> None:
    rig.opened.log.wait_idle()
    assert PASSWORD not in rig.raw_text()  # 生ログは機器から届いた文字だけ（こちらが送った秘密は書かない）
    assert PASSWORD not in rig.events_text()
    assert PASSWORD not in rig.all_event_messages()


def test_the_username_then_the_password_are_sent_in_order_and_once(rigs):
    rig = rigs()
    rig.server.release()
    assert rig.wait_lines(2)
    assert rig.lines_sent() == [USERNAME.encode(), PASSWORD.encode()]
    assert wait_until(lambda: rig.watch.auto_finished)  # パスワードを送った後、繰り返しが無いまま時間が来て静かに終わる
    assert rig.notices() == []  # 何事もなく終わる（知らせは出ない）
    secrets_absent(rig)


def test_an_enable_typed_by_a_human_right_after_the_login_is_not_taken_for_a_wrong_password(rigs):
    """パスワードを送った後も繰り返しを見張る間に、人が enable を打って出た Password: は、「パスワードが違うおそれ」ではない。
    人が引き取ったので見張りは静かに終わり、特権のパスワードの確認だけが出る（自動では送らない）。"""
    spec = LoginSpec(credential="core", username=USERNAME, read_password=lambda: PASSWORD,
                     read_enable=lambda: "Fake-En-4q#")
    rig = rigs(replies=(b"Password: ", b"switch01> ", b"Password: "), spec=spec, login_options={"repeat_seconds": 30.0})
    rig.server.release()
    assert rig.wait_lines(2)
    assert wait_until(lambda: "switch01>" in rig.raw_text())
    rig.session.send_keys("enable\r")
    assert wait_until(lambda: rig.asks())  # 特権のパスワードの確認が出る
    assert rig.notices() == []  # 「ログインの合図がもう一度出ました」は出ない
    assert rig.watch.auto_finished
    assert rig.lines_sent() == [USERNAME.encode(), PASSWORD.encode(), b"enable"]  # 特権のパスワードは自動では送らない


def test_the_annotated_log_says_what_was_sent_and_never_the_secret(rigs):
    rig = rigs()
    rig.server.release()
    assert rig.wait_lines(2)
    rig.opened.log.wait_idle()
    records = [r for r in rig.event_records() if r["kind"] == "login_send"]
    assert [(r["what"], r["by"], r["note"]) for r in records] == [
        ("username", "auto", "ユーザー名を送った（自動ログイン）"),
        ("password", "auto", "パスワードを送った（自動ログイン）"),
    ]
    assert not [r for r in rig.event_records() if r["kind"] == "send"]  # ふつうの送信（打鍵）としては書かない
    secrets_absent(rig)


def test_a_banner_with_password_in_the_middle_is_not_answered_until_the_last_line_is_a_cue(rigs):
    rig = rigs(b"Banner: your Password: is stored here\r\n")
    rig.server.release()
    assert wait_until(lambda: "stored here" in rig.raw_text())  # バナーは届いている
    assert not wait_until(lambda: rig.lines_sent(), 0.5)  # 送らない
    rig.server.say(b"switch01 login: ")
    assert rig.wait_lines(1)
    assert rig.lines_sent()[0] == USERNAME.encode()


def test_trailing_spaces_and_upper_case_cues_are_found(rigs):
    rig = rigs(b"USERNAME:   ", replies=(b"PASSWORD:  ", b""))
    rig.server.release()
    assert rig.wait_lines(2)
    assert rig.lines_sent() == [USERNAME.encode(), PASSWORD.encode()]


def test_a_cue_added_for_the_device_or_folder_is_found(rigs):
    spec = LoginSpec(credential="core", username=USERNAME, read_password=lambda: PASSWORD,
                     username_patterns=(r"Kennung\s*>",), password_patterns=(r"Kennwort\s*>",))
    rig = rigs(b"Kennung> ", replies=(b"Kennwort> ", b""), spec=spec)
    rig.server.release()
    assert rig.wait_lines(2)
    assert rig.lines_sent() == [USERNAME.encode(), PASSWORD.encode()]


def test_the_same_cue_twice_sends_only_once_and_tells_that_the_password_may_be_wrong(rigs):
    rig = rigs(replies=(b"Password: ", b"Login incorrect\r\nswitch01 login: "))
    rig.server.release()
    assert rig.wait_lines(2)
    assert wait_until(lambda: rig.notices("repeated"))
    assert "パスワードが違う可能性" in rig.notices("repeated")[0].message
    assert not wait_until(lambda: len(rig.lines_sent()) > 2, 0.4)  # 3回目は送らない
    assert rig.lines_sent() == [USERNAME.encode(), PASSWORD.encode()]
    secrets_absent(rig)


def test_no_cue_in_the_wait_sends_nothing_and_tells_the_human(rigs):
    rig = rigs(b"Welcome to the lab\r\n", login_options={"wait_seconds": 0.3})
    rig.server.release()
    assert wait_until(lambda: rig.notices("no_cue"))
    assert rig.notices("no_cue")[0].message == "ログインプロンプトが見つかりませんでした。手動で入力してください"
    assert not rig.server.received_lines()  # 何も送っていない
    assert b"admin" not in rig.server.received_bytes()


def test_a_hold_stops_the_send_and_the_auto_login_gives_up_with_a_notice(rigs):
    rig = rigs()
    rig.session.hold("test")
    rig.server.release()
    assert wait_until(lambda: rig.notices("blocked"))
    assert "AI の操作権がある間か送信を停止している間なので" in rig.notices("blocked")[0].message
    assert not rig.server.received_lines()
    secrets_absent(rig)


def test_a_send_that_does_not_finish_in_time_is_withdrawn_and_the_secret_is_never_written_later(rigs):
    """貼り付けが列の先頭で時間をかけている間に、ユーザー名の送信の待ちが切れた。待ちを諦めた後に、秘密があとから機器へ
    書かれてはいけない（人が手で打ち直すと2回送られる）。取り下げて、何も送っていないと知らせる。"""
    from commandpilot.terminal.autologin import MESSAGE_SEND_TIMEOUT

    rig = rigs(login_options={"send_wait_seconds": 0.2})
    # 列の先頭で時間をかける項目。貼り付けは人が引き取った印として自動ログインを終える（2026-12-09）ので、送った文字の知らせが
    # 出ない Break を遅くして使う
    done = _slow_break(rig, 2.5)
    rig.server.release()
    assert wait_until(lambda: rig.notices("send_timeout"), 3)
    assert rig.notices("send_timeout")[0].message == MESSAGE_SEND_TIMEOUT
    assert "何も送信していません" in MESSAGE_SEND_TIMEOUT
    assert done.wait(5)  # 先頭の項目は最後まで届く
    assert not wait_until(lambda: USERNAME.encode() in rig.lines_sent(), 0.7)  # 取り下げたユーザー名は、あとからも書かれない
    assert [line for line in rig.lines_sent() if line == USERNAME.encode()] == []
    assert rig.watch.auto_finished  # 自動ログインは終わっている（次の合図でも送らない）
    secrets_absent(rig)


def test_an_unknown_send_result_is_told_as_unknown_not_as_not_sent(rigs):
    """書いたかどうか分からない（待ちが切れたとき、もう書き始めていた）なら、「手で入力してください」とは言わない。"""
    from commandpilot.terminal.autologin import MESSAGE_SEND_UNKNOWN, NOTICE_SEND_UNKNOWN

    rig = rigs(login_options={"send_wait_seconds": 0.05})
    rig.session.withdraw_login = lambda ticket: False  # 取り下げられない（もう書き始めている）
    _slow_break(rig, 1.2)
    rig.server.release()
    assert wait_until(lambda: rig.notices(NOTICE_SEND_UNKNOWN), 5)
    assert rig.notices(NOTICE_SEND_UNKNOWN)[0].message == MESSAGE_SEND_UNKNOWN
    assert "手動で入力してください" not in MESSAGE_SEND_UNKNOWN and "再送信しません" in MESSAGE_SEND_UNKNOWN


def test_the_ai_turn_stops_the_send_in_the_same_way(rigs):
    rig = rigs()
    rig.session.begin_ai_turn()
    rig.server.release()
    assert wait_until(lambda: rig.notices("blocked"))
    assert "AI の操作権がある間か送信を停止している間なので" in rig.notices("blocked")[0].message
    assert not rig.server.received_lines()


def test_a_failing_secret_reader_gives_a_notice_without_the_exception_text(rigs):
    def broken() -> str:
        raise RuntimeError(f"keyring exploded with {PASSWORD}")

    spec = LoginSpec(credential="core", username=USERNAME, read_password=broken)
    rig = rigs(spec=spec)
    rig.server.release()
    assert wait_until(lambda: rig.notices("secret_unavailable"))
    message = rig.notices("secret_unavailable")[0].message
    assert "認証情報「core」" in message and "手動で入力してください" in message
    assert "exploded" not in message and PASSWORD not in message
    assert rig.lines_sent() == [USERNAME.encode()]  # ユーザー名までは送れている
    secrets_absent(rig)
    assert "exploded" not in rig.all_event_messages() and "exploded" not in rig.events_text()


def test_no_stored_password_is_told_at_the_password_cue(rigs):
    spec = LoginSpec(credential="core", username=USERNAME, read_password=None)
    rig = rigs(spec=spec)
    rig.server.release()
    assert wait_until(lambda: rig.notices("no_password"))
    assert rig.lines_sent() == [USERNAME.encode()]


def test_an_ssh_style_spec_without_auto_login_never_sends(rigs):
    spec = LoginSpec(credential="core", username=USERNAME, read_password=lambda: PASSWORD, auto=False)
    rig = rigs(spec=spec)
    rig.server.release()
    assert not wait_until(lambda: rig.server.received_lines(), 0.5)


def test_the_autologin_notice_is_kept_in_the_annotated_log(rigs):
    rig = rigs(b"Welcome\r\n", login_options={"wait_seconds": 0.2})
    rig.server.release()
    assert wait_until(lambda: rig.notices("no_cue"))
    rig.opened.log.wait_idle()
    notices = [r for r in rig.event_records() if r["kind"] == "notice" and r["event"] == "autologin"]
    assert notices and notices[0]["reason"] == "no_cue"
