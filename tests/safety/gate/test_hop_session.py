"""REQ-65：乗り込みのログイン・乗り込んだ後の確かめ・戻り（hop.py の HopSession）。偽の機器（FakeDevice）が、ssh・telnet の画面のまねで答える。値はすべて架空。

パスワードは偽の値（``pw-fake-123``）。作業記録・端末ログの知らせ・進み具合の知らせのどこにも入らないことを確かめる。
"""

from __future__ import annotations

import inspect
import json

import pytest

from commandpilot.safety.gate import hop, record
from commandpilot.safety.gate.hop import HopEntered, HopFailed, HopLeft, HopLogin, HopSession, HopStatus
from commandpilot.safety.gate.hop_form import HopPlan
from commandpilot.safety.gate.waiting import WaitSettings
from commandpilot.terminal.sendport import KIND_HOP
from tests.safety.gate.fake_device import Behavior, FakeDevice
from tests.safety.gate.run_support import FakeRecord
from tests.terminal.fakes import wait_until

SRC = "admin@core1:~$ "
DEST = "dbadmin@db01:~$ "
PASSWORD = "pw-fake-123"
SSH_TEXT = "ssh -l dbadmin db01"
PASSWORD_CUE = "dbadmin@192.0.2.30's password: "
YES_NO = "The authenticity of host '192.0.2.30' can't be established.\r\nED25519 key fingerprint is SHA256:fake.\r\nAre you sure you want to continue connecting (yes/no/[fingerprint])? "

WAIT = WaitSettings(poll_seconds=0.01, long_stall_seconds=0.4, snapshot_seconds=2.0)


class Rig:
    def __init__(self, session: HopSession, device: FakeDevice, record_: FakeRecord, statuses: list[HopStatus]) -> None:
        self.session = session
        self.device = device
        self.record = record_
        self.statuses = statuses
        self.received: list[str] = []  # 機器（乗り込み先のまね）が受け取った、パスワードなどの行

    @property
    def link(self):  # noqa: ANN201
        return self.device.gate_link

    def send_hop_command(self) -> None:
        """送信ゲートが乗り込みのコマンドを送った状態を作る（AI の番で送り、返す）。"""
        self.link.screen_state()
        assert self.link.take_turn()
        ticket = self.link.send_line(self.session._plan.text)
        assert ticket.wait(3) == "sent"
        self.link.give_back_turn()

    def ctrl_c_count(self) -> int:
        return sum(text.count("\x03") for text in self.device.chars)


def make_rig(
    *,
    login: HopLogin = HopLogin(),
    can_type: bool = False,
    text: str = SSH_TEXT,
    kind: str = "ssh",
    source_os: str = "linux",
    dest_os: str = "linux",
    dest_hostname: str | None = "db01",
    auto_wait: float = 2.0,
    human_wait: float = 2.0,
    return_wait: float = 0.6,
    cancel=None,  # noqa: ANN001
    src_prompt: str = SRC,
) -> Rig:
    device = FakeDevice(prompt=src_prompt, kind="telnet")
    rec = FakeRecord()
    statuses: list[HopStatus] = []
    plan = HopPlan("core1", "db01", ("本番",), dest_os, "ssh db01", text, kind, True)
    session = HopSession(
        device.gate_link, plan=plan, source_os=source_os, dest_os=dest_os, dest_hostname=dest_hostname, login=login, can_type=can_type,
        record_sink=rec, waiting=WAIT, stall_seconds=0.05, auto_wait_seconds=auto_wait, human_wait_seconds=human_wait,
        return_wait_seconds=return_wait, should_cancel=cancel, on_status=statuses.append,
    )
    rig = Rig(session, device, rec, statuses)
    device.on_chars = lambda chars: _on_ctrl_c(device, chars)
    return rig


def _on_ctrl_c(device: FakeDevice, chars: str) -> None:
    if "\x03" in chars:
        device.prompt = SRC
        device.say("^C\r\n" + SRC)


def script_password(rig: Rig, *, dest_prompt: str = DEST, echo_result: str = "\r\nLast login: Mon Nov 22 09:00:00 2026\r\n") -> None:
    """ssh のパスワードの形を出し、受け取ったパスワードを覚えて、行き先のプロンプトを出す。"""

    def hop_command(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\n" + PASSWORD_CUE)

        def got(password_line: str) -> None:
            rig.received.append(password_line.strip())
            device.prompt = dest_prompt
            device.say(echo_result + dest_prompt)

        device.next_line = got

    rig.device.behaviors[rig.session._plan.text] = Behavior(handler=hop_command)


def secret(read: str = PASSWORD):  # noqa: ANN201
    return lambda: read


def login_with_password() -> HopLogin:
    return HopLogin(username="dbadmin", read_password=secret())


def everything_written(rig: Rig) -> str:
    """作業記録・端末の知らせ・進み具合の帯に出たものを、全部つなげた文字。"""
    notices = [f"{e.kind}|{e.reason}|{e.message}" for e in rig.device.events.events]
    statuses = [f"{s.kind}|{s.text}|{s.wait}" for s in rig.statuses]
    return json.dumps(rig.record.rows, ensure_ascii=False) + "\n".join(notices) + "\n".join(statuses)


@pytest.fixture
def rigs():
    made: list[Rig] = []

    def make(**kw) -> Rig:
        rig = make_rig(**kw)
        made.append(rig)
        return rig

    yield make
    for rig in made:
        rig.device.close()


# ---- 自動ログイン ----


def test_a_registered_password_logs_in_and_the_password_is_nowhere_in_the_records(rigs):
    rig = rigs(login=login_with_password())
    script_password(rig)
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopEntered)
    assert (result.source, result.dest) == ("core1", "db01")
    assert result.prompt.base == "dbadmin@db01:~"
    assert result.target.status == "match"
    assert rig.received == [PASSWORD]  # 機器には届いた
    assert PASSWORD not in everything_written(rig)  # 作業記録・知らせ・帯のどこにも入らない
    logins = rig.record.of(record.HOP_LOGIN)
    assert [(row["what"], row["by"]) for row in logins] == [("password", "auto")]
    assert rig.session.entered is True
    assert rig.link.prompt.base == "dbadmin@db01:~"  # 覚えたプロンプトが行き先のものになる


def test_the_events_are_written_to_the_record_and_the_terminal_log(rigs):
    rig = rigs(login=login_with_password())
    script_password(rig)
    rig.send_hop_command()
    rig.session.enter()
    entered = rig.record.of(record.HOP_ENTERED)[0]
    assert (entered["source"], entered["dest"], entered["target"], entered["accepted"]) == ("core1", "db01", "match", True)
    assert wait_until(lambda: rig.device.events.of(KIND_HOP), 3)  # 知らせの配達は別のスレッド
    notices = rig.device.events.of(KIND_HOP)
    assert [(e.reason, e.message) for e in notices] == [("hop_enter", "乗り込み：db01（元：core1）")]
    assert [s.kind for s in rig.statuses] == ["entered"]
    assert rig.statuses[0].text == "乗り込み中：db01（元：core1）"


def test_the_terminal_log_keeps_only_the_name_of_what_was_sent(rigs):
    rig = rigs(login=login_with_password())
    script_password(rig)
    rig.send_hop_command()
    rig.session.enter()
    rig.device.settle()
    sent = [e for e in rig.device.events.events if e.kind != KIND_HOP]
    assert all(PASSWORD not in f"{e.reason}{e.message}" for e in sent)


def test_a_telnet_style_login_sends_the_user_then_the_password(rigs):
    rig = rigs(login=login_with_password(), text="telnet db01", kind="telnet")

    def hop_command(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\n" + "Trying 192.0.2.30...\r\nConnected.\r\ndb01 login: ")

        def user(user_line: str) -> None:
            rig.received.append(user_line.strip())
            device.say("\r\nPassword: ")

            def password(password_line: str) -> None:
                rig.received.append(password_line.strip())
                device.prompt = DEST
                device.say("\r\n" + DEST)

            device.next_line = password

        device.next_line = user

    rig.device.behaviors["telnet db01"] = Behavior(handler=hop_command)
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopEntered)
    assert rig.received == ["dbadmin", PASSWORD]
    assert [(row["what"], row["by"]) for row in rig.record.of(record.HOP_LOGIN)] == [("username", "auto"), ("password", "auto")]


def test_a_password_for_a_different_user_than_the_registered_one_goes_to_a_human(rigs):
    """AI が別のユーザーを書いたとき、登録のパスワードは送らない（人が端末で入力する）。"""
    rig = rigs(login=login_with_password(), text="ssh -l other db01", can_type=True)
    script_password(rig)
    rig.send_hop_command()
    wait_until(lambda: False, 0.0)
    import threading

    def human_types() -> None:
        assert wait_until(lambda: any(s.kind == "waiting" for s in rig.statuses), 3)
        rig.device.session.send_keys("typed-by-human\r")

    thread = threading.Thread(target=human_types)
    thread.start()
    result = rig.session.enter()
    thread.join()
    assert isinstance(result, HopEntered)
    assert rig.received == ["typed-by-human"]  # CommandPilot は登録のパスワードを送らない
    assert PASSWORD not in "".join(rig.received)


def test_the_user_at_the_password_prompt_is_not_sent_by_commandpilot_without_a_registered_user(rigs):
    rig = rigs(login=HopLogin(username=None, read_password=secret()), can_type=False)
    script_password(rig)
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_CANNOT_TYPE
    assert rig.received == []


# ---- 人に回す ----


def test_without_credentials_it_waits_for_a_human_and_gives_the_turn_back(rigs):
    rig = rigs(login=HopLogin(), can_type=True)
    script_password(rig)
    rig.send_hop_command()
    import threading

    seen = {}

    def human_types() -> None:
        assert wait_until(lambda: any(s.kind == "waiting" for s in rig.statuses), 3)
        seen["has_turn"] = rig.link.has_turn
        seen["status"] = next(s for s in rig.statuses if s.kind == "waiting")
        rig.device.session.send_keys("human-typed\r")

    thread = threading.Thread(target=human_types)
    thread.start()
    result = rig.session.enter()
    thread.join()
    assert isinstance(result, HopEntered)
    assert seen["has_turn"] is False  # AI の番を返し、人の打鍵が機器へ届く
    assert seen["status"].text == "パスワードの入力を待っています" and seen["status"].wait == "password"
    assert rig.received == ["human-typed"]
    assert [(row["what"], row["by"]) for row in rig.record.of(record.HOP_LOGIN)] == [("password", "human")]
    assert rig.link.has_turn is False


def test_a_human_wait_times_out_after_the_limit_and_goes_back_with_one_ctrl_c(rigs):
    clock = [0.0]
    rig = rigs(login=HopLogin(), can_type=True, human_wait=0.3)
    script_password(rig)
    rig.send_hop_command()
    _ = clock
    result = rig.session.enter()
    assert isinstance(result, HopFailed)
    assert result.reason == hop.FAIL_TIMEOUT and result.back is True and result.banner is None
    assert rig.ctrl_c_count() == 1  # 入力行が空なので、Ctrl+C を1回
    assert rig.link.screen_state().last_line.strip() == SRC.strip()
    failed = rig.record.of(record.HOP_FAILED)[0]
    assert failed["reason"] == "timeout" and failed["back"] is True


def test_a_human_wait_uses_the_long_limit_not_the_auto_limit(rigs):
    """自動の 15 秒（ここでは 0.2 秒）は、人に回した後には効かない。人が打っている最中に止めない。"""
    rig = rigs(login=HopLogin(), can_type=True, auto_wait=0.2, human_wait=3.0)
    script_password(rig)
    rig.send_hop_command()
    import threading

    def human_types() -> None:
        assert wait_until(lambda: any(s.kind == "waiting" for s in rig.statuses), 3)
        import time

        time.sleep(0.6)  # 自動の上限（0.2 秒）をとうに過ぎている
        rig.device.session.send_keys("late\r")

    thread = threading.Thread(target=human_types)
    thread.start()
    result = rig.session.enter()
    thread.join()
    assert isinstance(result, HopEntered)
    assert rig.received == ["late"]


def test_when_the_human_has_typed_something_no_ctrl_c_is_sent_and_the_banner_is_returned(rigs):
    rig = rigs(login=HopLogin(), can_type=True, human_wait=0.4)
    script_password(rig)
    rig.send_hop_command()
    import threading

    def human_types() -> None:
        assert wait_until(lambda: any(s.kind == "waiting" for s in rig.statuses), 3)
        rig.device.session.send_keys("abc")  # 打ちかけ（Enter なし）

    thread = threading.Thread(target=human_types)
    thread.start()
    result = rig.session.enter()
    thread.join()
    assert isinstance(result, HopFailed)
    assert result.reason == hop.FAIL_TIMEOUT and result.back is False
    assert result.banner == "db01 へのログインの途中です。画面を確認してください"
    assert rig.ctrl_c_count() == 0  # 打ちかけの文字は消さない


def test_a_cli_style_call_that_cannot_type_fails_instead_of_waiting(rigs):
    rig = rigs(login=HopLogin(), can_type=False)
    script_password(rig)
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_CANNOT_TYPE
    assert "端末で入力できない" in result.text
    assert result.back is True and rig.ctrl_c_count() == 1
    assert not any(s.kind == "waiting" for s in rig.statuses)


def test_a_cancel_mark_stops_the_wait_and_goes_back(rigs):
    state = {"stop": False}
    rig = rigs(login=HopLogin(), can_type=True, human_wait=30.0, cancel=lambda: state["stop"])
    script_password(rig)
    rig.send_hop_command()
    import threading

    def stop() -> None:
        assert wait_until(lambda: any(s.kind == "waiting" for s in rig.statuses), 3)
        state["stop"] = True

    thread = threading.Thread(target=stop)
    thread.start()
    result = rig.session.enter()
    thread.join()
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_ABORTED and result.back is True


def test_no_manual_switch_means_no_ctrl_c_when_the_human_took_over(rigs):
    rig = rigs(login=HopLogin(), can_type=True, human_wait=30.0, cancel=lambda: rig.link.manual_switched)
    script_password(rig)
    rig.send_hop_command()
    import threading

    def manual() -> None:
        assert wait_until(lambda: any(s.kind == "waiting" for s in rig.statuses), 3)
        rig.link._manual_switched = True  # 画面の「手動に切り替え」と同じ印

    thread = threading.Thread(target=manual)
    thread.start()
    result = rig.session.enter()
    thread.join()
    assert isinstance(result, HopFailed) and result.back is False
    assert rig.ctrl_c_count() == 0


# ---- yes/no の確認は人に回す（AI にも CommandPilot にも答えさせない） ----


def test_a_host_key_question_is_never_answered_by_commandpilot(rigs):
    rig = rigs(login=login_with_password(), can_type=True)

    def hop_command(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\n" + YES_NO)

        def answer(answer_line: str) -> None:
            rig.received.append(answer_line.strip())
            device.prompt = DEST
            device.say("\r\nWarning: Permanently added.\r\n" + DEST)

        device.next_line = answer

    rig.device.behaviors[SSH_TEXT] = Behavior(handler=hop_command)
    rig.send_hop_command()
    import threading

    seen = {}

    def human_answers() -> None:
        assert wait_until(lambda: any(s.kind == "waiting" for s in rig.statuses), 3)
        seen["status"] = next(s for s in rig.statuses if s.kind == "waiting")
        seen["lines_before"] = list(rig.device.link.lines)
        rig.device.session.send_keys("yes\r")

    thread = threading.Thread(target=human_answers)
    thread.start()
    result = rig.session.enter()
    thread.join()
    assert isinstance(result, HopEntered)
    assert seen["status"].wait == "confirm" and seen["status"].text == "乗り込み先の確認の質問に、端末で答えてください"
    assert "yes" not in seen["lines_before"] and PASSWORD not in "".join(rig.device.link.lines)
    assert rig.received == ["yes"]  # 答えたのは人だけ
    assert [(row["what"], row["by"]) for row in rig.record.of(record.HOP_LOGIN)] == [("confirm", "human")]


def test_a_host_key_question_in_a_cli_style_call_fails_without_answering(rigs):
    rig = rigs(login=login_with_password(), can_type=False)
    rig.device.behaviors[SSH_TEXT] = Behavior(handler=lambda device, line, marker: device.say(line + "\r\n" + YES_NO))
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_CANNOT_TYPE
    assert "yes" not in rig.device.link.lines and "no" not in rig.device.link.lines


# ---- 失敗：元に戻って止める ----


def test_the_same_password_prompt_again_is_a_login_failure_and_goes_back(rigs):
    rig = rigs(login=login_with_password())

    def hop_command(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\n" + PASSWORD_CUE)

        def wrong(password_line: str) -> None:
            rig.received.append(password_line.strip())
            device.say("\r\nPermission denied, please try again.\r\n" + PASSWORD_CUE)

            def again(_line: str) -> None:
                rig.received.append("(second)")

            device.next_line = again

        device.next_line = wrong

    rig.device.behaviors[SSH_TEXT] = Behavior(handler=hop_command)
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_LOGIN
    assert rig.received == [PASSWORD]  # 2回目は送らない
    assert result.back is True and rig.ctrl_c_count() == 1
    assert PASSWORD not in everything_written(rig)


def test_permission_denied_back_at_the_source_prompt_is_a_failure_with_nothing_more_sent(rigs):
    rig = rigs(login=login_with_password())

    def hop_command(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\n" + PASSWORD_CUE)

        def denied(password_line: str) -> None:
            rig.received.append(password_line.strip())
            device.say("\r\nPermission denied, please try again.\r\nPermission denied (publickey,password).\r\n" + SRC)

        device.next_line = denied

    rig.device.behaviors[SSH_TEXT] = Behavior(handler=hop_command)
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_LOGIN and result.back is True
    assert rig.ctrl_c_count() == 0  # もう元に戻っているので、何も送らない
    assert rig.record.of(record.HOP_FAILED)[0]["back"] is True


def test_a_changed_host_key_that_returns_to_the_source_is_reported(rigs):
    rig = rigs(login=login_with_password())
    banner = "@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@\r\nHost key verification failed.\r\n"
    rig.device.behaviors[SSH_TEXT] = Behavior(handler=lambda device, line, marker: device.say(line + "\r\n" + banner + SRC))
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.back is True
    assert "ホストキー" in result.text
    assert rig.received == []


HOST_KEY_BANNER = "@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@\r\nHost key verification failed.\r\n"


def _wait_for_arrival(rig: Rig, base: int, reply: str) -> None:
    """機器の返事が全部、つなぐものの受け手へ渡り終わるのを、受け取った文字数で待つ（時刻では待たない）。"""
    assert wait_until(lambda: rig.device.session.received_chars >= base + len(reply), 3.0)


def test_a_host_key_warning_that_arrived_before_enter_is_still_reported(rigs):
    """REQ-87：機器が警告と元のプロンプトを、受け取りを始める（enter を呼ぶ）前に全部返し終えていても、ホストキーの説明が出る。"""
    rig = rigs(login=login_with_password())
    reply = SSH_TEXT + "\r\n" + HOST_KEY_BANNER + SRC
    rig.device.behaviors[SSH_TEXT] = Behavior(handler=lambda device, line, marker: device.say(reply))
    base = rig.device.session.received_chars
    rig.send_hop_command()
    _wait_for_arrival(rig, base, reply)  # enter より前に、全部届き終わっている
    assert rig.link.screen_state().last_line == SRC.rstrip()
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_LOGIN and result.back is True
    assert "ホストキー" in result.text
    assert rig.received == []
    assert rig.ctrl_c_count() == 0


def _previous_command_with_warning(rig: Rig) -> int:
    """先に普通のコマンドを1つ流す。その出力に、ホストキーの警告の文字が入っている。届いた文字数（届き終わる目印）を返す。"""
    reply = "cat old.log\r\n" + HOST_KEY_BANNER + SRC
    rig.device.behaviors["cat old.log"] = Behavior(handler=lambda device, line, marker: device.say(reply))
    base = rig.device.session.received_chars
    rig.link.screen_state()
    assert rig.link.take_turn()
    assert rig.link.send_line("cat old.log").wait(3) == "sent"
    rig.link.give_back_turn()
    _wait_for_arrival(rig, base, reply)
    return base + len(reply)


def _script_wrong_password(rig: Rig) -> None:
    def hop_command(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\n" + PASSWORD_CUE)

        def denied(password_line: str) -> None:
            rig.received.append(password_line.strip())
            device.say("\r\nPermission denied, please try again.\r\nPermission denied (publickey,password).\r\n" + SRC)

        device.next_line = denied

    rig.device.behaviors[SSH_TEXT] = Behavior(handler=hop_command)


def test_a_warning_in_the_previous_commands_output_is_not_taken_for_this_hops_failure_after_everything_arrived(rigs):
    """REQ-87：前のコマンドの出力にあった警告で、今回のパスワードの誤りをホストキーの警告と取り違えない（前の出力が画面に出そろってから送る）。"""
    rig = rigs(login=login_with_password())
    _previous_command_with_warning(rig)
    rig.device.settle()
    rig.link.screen_state()
    _script_wrong_password(rig)
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_LOGIN and result.back is True
    assert "ホストキー" not in result.text
    assert rig.received == [PASSWORD]


def test_a_warning_in_the_previous_commands_output_is_not_taken_for_this_hops_failure_right_after_it_arrived(rigs):
    """REQ-87：前の出力が受け手へ渡り終わった直後（画面の確認などを挟まない）に乗り込みのコマンドを送っても、取り違えない。"""
    rig = rigs(login=login_with_password())
    _previous_command_with_warning(rig)
    _script_wrong_password(rig)
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_LOGIN and result.back is True
    assert "ホストキー" not in result.text
    assert rig.received == [PASSWORD]


def test_no_prompt_within_the_auto_limit_goes_back_and_stops(rigs):
    rig = rigs(login=login_with_password(), auto_wait=0.4)
    rig.device.behaviors[SSH_TEXT] = Behavior(handler=lambda device, line, marker: device.say(line + "\r\n"))  # 何も出さない
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_TIMEOUT
    assert result.back is True and rig.ctrl_c_count() == 1


def test_a_prompt_that_never_comes_back_after_ctrl_c_leaves_a_banner(rigs):
    rig = rigs(login=login_with_password(), auto_wait=0.3, return_wait=0.3)
    rig.device.behaviors[SSH_TEXT] = Behavior(handler=lambda device, line, marker: device.say(line + "\r\n"))
    rig.device.on_chars = None  # Ctrl+C を送っても元のプロンプトに戻らない
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.back is False
    assert result.banner == "db01 へのログインの途中です。画面を確認してください"


def test_the_target_name_is_checked_with_the_destination_prompt_and_a_mismatch_goes_back(rigs):
    rig = rigs(login=login_with_password(), dest_hostname="db01")
    script_password(rig, dest_prompt="dbadmin@other99:~$ ")

    def exit_back(device, line, marker):  # noqa: ANN001
        device.prompt = SRC
        device.say(line + "\r\nlogout\r\n" + SRC)

    rig.device.behaviors["'exit'"] = Behavior(handler=exit_back)
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_TARGET and result.back is True
    assert "other99" in " ".join(result.notes)
    assert "'exit'" in rig.device.link.lines  # 戻るための決まった文
    assert rig.record.of(record.HOP_ENTERED)[0]["accepted"] is False
    assert rig.record.of(record.HOP_LEFT)[0]["ok"] is True
    assert rig.session.entered is False


def test_an_unregistered_destination_name_is_only_a_warning(rigs):
    rig = rigs(login=login_with_password(), dest_hostname=None)
    script_password(rig, dest_prompt="dbadmin@whatever:~$ ")
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopEntered) and result.target.status == "unverified"


# ---- 戻る ----


def entered_rig(rigs, **kw) -> Rig:
    dest_prompt = kw.pop("dest_prompt", DEST)
    rig = rigs(login=login_with_password(), **kw)
    script_password(rig, dest_prompt=dest_prompt)
    rig.send_hop_command()
    assert isinstance(rig.session.enter(), HopEntered)
    return rig


def exit_handler(rig: Rig, text: str):  # noqa: ANN201
    def handler(device, line, marker):  # noqa: ANN001
        device.prompt = SRC
        device.say(line + "\r\nlogout\r\nConnection to db01 closed.\r\n" + SRC)

    rig.device.behaviors[text] = Behavior(handler=handler)


def test_linux_leaves_with_the_quoted_exit_and_checks_the_source_prompt(rigs):
    rig = entered_rig(rigs)
    exit_handler(rig, "'exit'")
    left = rig.session.leave()
    assert left == HopLeft(True)
    assert rig.device.link.lines[-1] == "'exit'"
    assert rig.link.prompt.base == "admin@core1:~"  # 乗り込み元の覚えたプロンプトに戻る
    assert rig.session.entered is False
    exit_row = rig.record.of(record.HOP_EXIT)[0]
    assert exit_row["text"] == "'exit'" and exit_row["sent"] is True
    assert rig.record.of(record.HOP_LEFT)[0]["ok"] is True
    assert wait_until(lambda: any(e.reason == "hop_leave" for e in rig.device.events.of(KIND_HOP)), 3)
    assert [(e.reason, e.message) for e in rig.device.events.of(KIND_HOP)][-1] == ("hop_leave", "戻り：core1")
    assert rig.statuses[-1].kind == "left"


def test_cisco_leaves_with_a_plain_exit(rigs):
    rig = entered_rig(rigs, dest_os="cisco-ios", dest_hostname="router1", dest_prompt="router1#")
    rig.device.prompt = "router1# "
    exit_handler(rig, "exit")
    left = rig.session.leave()
    assert left.ok is True
    assert rig.device.link.lines[-1] == "exit"
    assert hop.exit_text("cisco-ios") == "exit" and hop.exit_text("linux") == "'exit'"


def test_leave_does_nothing_when_the_human_already_went_back(rigs):
    rig = entered_rig(rigs)
    rig.device.prompt = SRC
    rig.device.say("logout\r\n" + SRC)
    rig.device.settle()
    before = list(rig.device.link.all_lines)
    left = rig.session.leave()
    assert left.ok is True
    assert rig.device.link.all_lines == before  # 何も送らない


def test_leave_does_not_send_when_the_input_line_is_not_empty(rigs):
    rig = entered_rig(rigs)
    rig.device.session.send_keys("ls -l")  # 人の打ちかけ
    rig.device.settle()
    before = list(rig.device.link.all_lines)
    left = rig.session.leave()
    assert left.ok is False
    assert left.banner == "db01 に乗り込んだままです。exit で戻ります"
    assert rig.device.link.all_lines == before
    assert rig.statuses[-1].kind == "stuck" and rig.statuses[-1].text == left.banner
    assert rig.session.entered is True


def test_leave_does_not_send_when_the_human_switched_to_manual(rigs):
    rig = entered_rig(rigs)
    rig.link._manual_switched = True
    before = list(rig.device.link.all_lines)
    left = rig.session.leave()
    assert left.ok is False and rig.device.link.all_lines == before


def test_leave_reports_when_the_source_prompt_does_not_come_back(rigs):
    rig = entered_rig(rigs)
    rig.device.behaviors["'exit'"] = Behavior(handler=lambda device, line, marker: device.say(line + "\r\n" + "bash: logout: not login shell\r\n" + DEST))
    left = rig.session.leave()
    assert left.ok is False and left.banner == "db01 に乗り込んだままです。exit で戻ります"
    assert rig.record.of(record.HOP_LEFT)[0]["ok"] is False
    assert rig.session.entered is True


def test_leave_without_entering_is_a_no_op(rigs):
    rig = rigs(login=login_with_password())
    assert rig.session.leave() == HopLeft(True)
    assert rig.device.link.all_lines == []


# ---- 形の確かめ ----


def test_the_public_doors_take_no_text_argument():
    for name in ("enter", "leave"):
        params = [p.name for p in inspect.signature(getattr(HopSession, name)).parameters.values()]
        assert params == ["self"], name
    from commandpilot.safety.gate.link import GateLink

    assert [p.name for p in inspect.signature(GateLink.send_login_secret).parameters.values()] == ["self", "what", "read"]
    assert [p.name for p in inspect.signature(GateLink.notice_hop).parameters.values()] == ["self", "reason", "message"]


def test_hop_login_holds_a_reader_not_a_secret():
    import dataclasses

    assert {f.name for f in dataclasses.fields(HopLogin)} == {"username", "read_password", "username_patterns", "password_patterns"}


# ---- ログインの札が決まらないとき：並んだ項目を取り下げる ----


def test_a_login_ticket_that_never_settles_is_withdrawn_before_giving_up(rigs, monkeypatch):
    from commandpilot.terminal.sendport import SendTicket

    monkeypatch.setattr(hop, "SEND_WAIT_SECONDS", 0.2)
    rig = rigs(login=login_with_password())
    script_password(rig)
    rig.send_hop_command()
    pending = SendTicket()  # 決まらない札
    withdrawn: list[object] = []
    monkeypatch.setattr(rig.link, "send_login_secret", lambda what, read: pending)
    monkeypatch.setattr(rig.link, "withdraw_login_secret", lambda ticket: withdrawn.append(ticket) or True)
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_SEND
    assert withdrawn == [pending]  # 諦める前に取り下げた
    assert result.banner == "db01 へのログインの途中です。画面を確認してください"


def test_the_link_withdraws_a_queued_login_item_that_has_not_started(rigs):
    """GateLink の口：まだ書き始めていない項目は取り下げられ、札は「捨てた（取り下げ）」に決まる。"""
    from commandpilot.terminal.sendport import DROP_WITHDRAWN

    rig = rigs(login=login_with_password())
    link = rig.link
    link.screen_state()
    assert link.take_turn()
    rig.device.link.block_sends()
    first = link.send_line("echo blocker")  # 書いている途中で止まる（列の先頭）
    assert wait_until(lambda: rig.device.link.send_started.is_set(), 3)
    queued = link.send_login_secret("password", lambda: PASSWORD)
    assert queued is not None and queued.result is None
    assert link.withdraw_login_secret(queued) is True
    assert queued.result == "dropped" and queued.reason == DROP_WITHDRAWN
    rig.device.link.unblock()
    assert first.wait(3) == "sent"
    assert rig.device.link.lines[-1] == "echo blocker" and PASSWORD not in "".join(rig.device.link.raw)
    link.give_back_turn()


def test_the_link_cannot_withdraw_what_is_already_being_written(rigs):
    rig = rigs(login=login_with_password())
    link = rig.link
    link.screen_state()
    assert link.take_turn()
    rig.device.link.block_sends()
    ticket = link.send_login_secret("password", lambda: PASSWORD)  # すぐ書き始めて、書いている途中で止まる
    assert wait_until(lambda: rig.device.link.send_started.is_set(), 3)
    assert link.withdraw_login_secret(ticket) is False
    rig.device.link.unblock()
    assert ticket.wait(3) == "sent"
    link.give_back_turn()
