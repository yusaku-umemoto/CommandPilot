"""バグ調査の直し（2026-12-09 その2）：乗り込みのパスワードは、乗り込みのログインの問いにだけ送る。

決定者 2026-12-09：**直前に CommandPilot 自身が送ったコマンドが、乗り込みのコマンド（この流れが組み立てて送った ssh・telnet）のときだけ送る。**
送ってよい窓（``safety/gate/hop.py`` の ``HopSession``）：
(a) 乗り込みのコマンドを送った直後から (b) 乗り込みの成功・失敗が決まるまで (c) その間に人・AI がほかの入力を送っていない
(d) 1つの乗り込みにつき、ユーザー名・パスワードを1回ずつまで。
問いの形：行の終わりで、出力が止まっていること（既存のとおり）。``[sudo]``・別のユーザーの ``ユーザー@ホスト's password:``・Telnet の乗り込みに出た
ssh の形には送らない。送る直前に画面のカーソルの行をもう一度見て、問いが消えていたら送らない。
窓の外では送らず、画面は人に任せ（何をすればよいかの文を出す）、CLI は止める。

偽の機器（``tests/safety/gate/fake_device.py``）と、REQ-65 の偽の調査の世界を使う。値はすべて架空。
"""

from __future__ import annotations

import threading

import pytest

from commandpilot.safety.gate import hop, record
from commandpilot.safety.gate.hop import HopEntered, HopFailed
from commandpilot.safety.gate.screen import ScreenState
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.flows.test_investigate_hop import USERNAME, support_for, worlds  # noqa: F401  (fixture)
from tests.safety.gate.fake_device import Behavior
from tests.safety.gate.test_hop_session import PASSWORD, SRC, Rig, login_with_password, make_rig, script_password
from tests.terminal.fakes import wait_until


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


def answer_with(rig: Rig, command: str, cue: str) -> None:
    """``command`` を受けたら ``cue`` を出し、次の1行を「受け取ったもの」として覚える（受け取ったら元のプロンプトに戻る）。"""

    def handler(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\n" + cue)

        def got(answer_line: str) -> None:
            rig.received.append(answer_line.strip())
            device.say("\r\n" + SRC)

        device.next_line = got

    rig.device.behaviors[command] = Behavior(handler=handler)


def waiting_text(rig: Rig) -> str:
    return next(s.text for s in rig.statuses if s.kind == "waiting")


# ---- (a)(c) 直前に CommandPilot が送ったのが、乗り込みのコマンドでないとき ----


def test_a_password_prompt_after_a_command_typed_by_a_human_is_not_answered(rigs):
    """乗り込みのコマンドの後に人が別のコマンド（sudo）を打ち、その問いが出た：保存したパスワードは送らない（CLI は止める）。"""
    rig = rigs(login=login_with_password())
    rig.device.behaviors[rig.session._plan.text] = Behavior(handler=lambda device, line, marker: device.say(line + "\r\n"))  # ssh はまだ何も出さない
    answer_with(rig, "sudo -k ls", "Password: ")
    rig.send_hop_command()
    rig.device.session.send_keys("sudo -k ls\r")  # AI の番の外で、人が打った
    assert wait_until(lambda: rig.link.screen_state() is not None and rig.link.screen_state().last_line.endswith("Password:"), 3)
    result = rig.session.enter()
    assert PASSWORD not in rig.received
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_UNEXPECTED_PROMPT
    assert "自動では送信しませんでした" in result.text
    assert rig.record.of(record.HOP_FAILED)[0]["reason"] == hop.FAIL_UNEXPECTED_PROMPT


def test_a_password_prompt_after_a_different_command_from_commandpilot_is_not_answered(rigs):
    """直前に CommandPilot が送ったのが乗り込みのコマンドでない（uptime）：問いの形が出ても送らない。"""
    rig = rigs(login=login_with_password())
    answer_with(rig, "uptime", "Password: ")
    rig.link.screen_state()
    assert rig.link.take_turn()
    assert rig.link.send_line("uptime").wait(3) == "sent"
    rig.link.give_back_turn()
    result = rig.session.enter()
    assert rig.received == []
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_UNEXPECTED_PROMPT


def test_a_password_prompt_after_another_ai_send_following_the_hop_command_is_not_answered(rigs):
    """乗り込みのコマンドの後に、AI がほかの文字を送った（ページャの答えなど）：窓の外なので送らない。"""
    rig = rigs(login=login_with_password())
    script_password(rig)
    rig.send_hop_command()
    assert rig.link.take_turn()
    assert rig.link.send_chars(" ").wait(3) == "sent"
    rig.link.give_back_turn()
    result = rig.session.enter()
    assert rig.received == []
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_UNEXPECTED_PROMPT


def test_in_the_gui_the_unexpected_prompt_goes_to_a_human_with_what_to_do(rigs):
    """画面では人に任せる。帯の文で、何をすればよいか（乗り込み先のログインなら入力、違えば Ctrl+C）を伝える。"""
    rig = rigs(login=login_with_password(), can_type=True)
    rig.device.behaviors[rig.session._plan.text] = Behavior(handler=lambda device, line, marker: device.say(line + "\r\n"))
    answer_with(rig, "sudo -k ls", "Password: ")
    rig.send_hop_command()
    rig.device.session.send_keys("sudo -k ls\r")
    assert wait_until(lambda: rig.link.screen_state() is not None and rig.link.screen_state().last_line.endswith("Password:"), 3)

    def human_types() -> None:
        assert wait_until(lambda: any(s.kind == "waiting" for s in rig.statuses), 3)
        rig.device.session.send_keys("typed-by-human\r")

    thread = threading.Thread(target=human_types)
    thread.start()
    rig.session.enter()
    thread.join()
    assert rig.received == ["typed-by-human"]  # CommandPilot は保存したパスワードを送らない
    text = waiting_text(rig)
    assert "自動では送信しません" in text and "Ctrl+C" in text
    assert next(s.wait for s in rig.statuses if s.kind == "waiting") == hop.WAIT_PASSWORD


# ---- 問いの形：乗り込みのログインでない形 ----


@pytest.mark.parametrize(
    "cue",
    [
        "[sudo] password for dbadmin: ",  # sudo
        "root@192.0.2.30's password: ",  # 乗り込みのコマンドと違うユーザーの ssh の問い
        "(root@192.0.2.30) Password: ",  # 同じ（キーボード対話の形）
    ],
)
def test_prompts_that_are_not_the_hop_login_are_not_answered(rigs, cue):
    rig = rigs(login=login_with_password())
    answer_with(rig, rig.session._plan.text, cue)
    rig.send_hop_command()
    result = rig.session.enter()
    assert rig.received == []
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_UNEXPECTED_PROMPT


def test_an_ssh_style_prompt_during_a_telnet_hop_is_not_answered(rigs):
    """Telnet の乗り込みに ``ユーザー@ホスト's password:`` は出ない（ほかの出どころ）：送らない。"""
    rig = rigs(login=login_with_password(), text="telnet db01", kind="telnet")
    answer_with(rig, "telnet db01", "dbadmin@192.0.2.30's password: ")
    rig.send_hop_command()
    result = rig.session.enter()
    assert rig.received == []
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_UNEXPECTED_PROMPT


def test_the_ssh_prompt_of_the_hop_user_is_still_answered(rigs):
    """乗り込みのコマンドのユーザーと同じ ``(dbadmin@...) Password:`` には、今までどおり送る。"""
    rig = rigs(login=login_with_password())
    script_password(rig)
    rig.device.behaviors[rig.session._plan.text] = Behavior(handler=_ssh_with_cue("(dbadmin@192.0.2.30) Password: ", rig))
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopEntered)
    assert rig.received == [PASSWORD]


def _ssh_with_cue(cue: str, rig: Rig):  # noqa: ANN202
    def handler(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\n" + cue)

        def got(password_line: str) -> None:
            rig.received.append(password_line.strip())
            device.prompt = "dbadmin@db01:~$ "
            device.say("\r\n" + device.prompt)

        device.next_line = got

    return handler


def test_a_password_word_in_the_middle_of_the_output_is_not_answered(rigs):
    """出力の中ほどに出た Password: （後ろに出力が続く）には送らない（行の終わりで、出力が止まったときだけ見る。既存のとおり）。"""
    rig = rigs(login=login_with_password(), auto_wait=0.6)
    answer_with(rig, rig.session._plan.text, "Password: is required for this host\r\nWelcome banner\r\nplease wait")
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_TIMEOUT
    assert rig.received[:1] != [PASSWORD]


def test_nothing_is_sent_when_the_prompt_is_gone_from_the_screen_right_before_sending(rigs, monkeypatch):
    """送る直前に画面のカーソルの行をもう一度見る。問いが消えていたら（画面と受け取りが食い違う）送らない。"""
    rig = rigs(login=login_with_password())
    script_password(rig)
    rig.send_hop_command()
    real = rig.link.screen_state

    def changed() -> ScreenState | None:
        state = real()
        if state is not None and state.last_line.endswith("password:"):
            return ScreenState(last_line="something else", prompt=state.prompt, has_unsent_typing=False, in_fullscreen=False)
        return state

    monkeypatch.setattr(rig.link, "screen_state", changed)
    result = rig.session.enter()
    assert rig.received == []
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_UNEXPECTED_PROMPT


# ---- (d) 回数 ----


def test_the_password_is_sent_only_once_per_hop(rigs):
    """同じ乗り込みでパスワードの問いがもう一度出たら、送らずにログインの失敗にする（既存のとおり）。"""
    rig = rigs(login=login_with_password())

    def handler(device, line, marker):  # noqa: ANN001
        device.say(line + "\r\n" + "dbadmin@192.0.2.30's password: ")

        def again(password_line: str) -> None:
            rig.received.append(password_line.strip())
            device.say("\r\nPermission denied, please try again.\r\ndbadmin@192.0.2.30's password: ")
            device.next_line = lambda more: rig.received.append(more.strip())

        device.next_line = again

    rig.device.behaviors[rig.session._plan.text] = Behavior(handler=handler)
    rig.send_hop_command()
    result = rig.session.enter()
    assert isinstance(result, HopFailed) and result.reason == hop.FAIL_LOGIN
    assert rig.received.count(PASSWORD) == 1


# ---- 調査の流れ全体 ----


def test_the_flow_stops_without_sending_the_password_to_a_prompt_for_another_user(worlds):  # noqa: F811
    """乗り込みのコマンドに、別のユーザーの問いが返った（乗り込み元の別名・ラッパーなど）：保存したパスワードを送らず、元に戻って止める。"""
    brain = Brain(plans=[plan("ssh db01"), sufficient(1, 2)])
    w = worlds(brain=brain)
    command = f"ssh -l {USERNAME} 192.0.2.30"

    def handler(dev, line, marker):  # noqa: ANN001
        dev.say(line + "\r\nroot@192.0.2.30's password: ")
        dev.next_line = lambda answer: w.received.append(answer.strip())

    def ctrl_c(text: str) -> None:
        if "\x03" in text:
            w.device.say("^C\r\n" + w.device.prompt)

    w.device.on_chars = ctrl_c
    w.device.script(command, handler=handler)
    outcome = w.run(hop=support_for())
    assert w.received == []
    assert outcome.exit_code == 3
    assert w.of("hop_failed")[0]["reason"] == hop.FAIL_UNEXPECTED_PROMPT
    assert not w.of("hop_login")  # ログインの文字は何も送っていない
