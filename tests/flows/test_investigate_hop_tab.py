"""REQ-67：調査の流れで、経路 A（登録の経路で新しく開いた接続）と経路 B（今の機器から乗り込む）が AI から見て同じになる。偽の端末・偽の LLM・偽の開く口。値は架空。

経路 A の新しい接続は、もう1台の偽の端末（行き先の Linux のまね）。開く口（``find_open``・``open_new``）は、その端末のつなぎを返す偽。
"""

from __future__ import annotations

import json

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.flows.hop_support import HopSupport, OpenFailure
from commandpilot.safety.classify import load_rules
from commandpilot.safety.gate import port
from commandpilot.safety.gate.hop import HopLogin
from tests.flows import investigate_support as support
from tests.flows.investigate_support import Brain, make_flow_world, plan, sent_commands, sufficient
from tests.flows.test_investigate_hop import (
    BASE,
    HOP_SECTION_AT_CORE1,
    DB_DEST,
    PASSWORD,
    USERNAME,
    all_prompts,
    hop_devices,
    install_hop,
    leave_plan,
    lines_of,
)
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.support import FakeHuman


class FakeOpened:
    """経路 A で開けた接続の偽（``OpenedDevice`` の形）。呼ばれた口を覚える。``lost_after``：``lost()`` が何回目の呼び出しから真になるか（None はずっと偽）。"""

    def __init__(self, device: FakeDevice, *, reused: bool = False, jump_hosts: tuple[str, ...] = (), lost_after: int | None = None) -> None:
        self.device = device
        self.link = device.gate_link
        self.reused = reused
        self.jump_hosts = jump_hosts
        self.lost_after = lost_after
        self.lost_calls = 0
        self.given_back = 0
        self.closed = 0
        self.stuck_notices: list[str] = []
        self.is_lost = False

    def lost(self) -> bool:
        self.lost_calls += 1
        if self.is_lost:
            return True
        return self.lost_after is not None and self.lost_calls > self.lost_after

    def give_back(self) -> None:
        self.given_back += 1

    def close(self) -> None:
        self.closed += 1

    def notice_stuck(self, text: str) -> None:
        self.stuck_notices.append(text)


class Openers:
    def __init__(self, opened: FakeOpened | OpenFailure | None = None, found: dict[str, FakeOpened] | None = None) -> None:
        self.answer = opened
        self.found = found or {}
        self.opened_names: list[str] = []
        self.requests: list = []

    def find_open(self, device):  # noqa: ANN001, ANN201
        return self.found.get(device.name)

    def open_new(self, device, request):  # noqa: ANN001, ANN201
        self.opened_names.append(device.name)
        self.requests.append(request)
        return self.answer


def tab_device(prompt: str = DB_DEST) -> FakeDevice:
    device = FakeDevice(prompt=prompt, kind="ssh")
    device.script("hostname", output="db01\r\n")
    device.script("uname -a", output="Linux db01 6.1.0\r\n")
    device.gate_link.screen_state()  # 開く口が最初のプロンプトを覚えたあとの状態にする（open_device の最初のプロンプト待ちと同じ）
    return device


def support_for(openers: Openers, *, credentials: bool = True) -> HopSupport:
    return HopSupport(
        rules_for=lambda device: load_rules(device.platform),
        login_for=lambda device: HopLogin(username=device.username, read_password=(lambda: PASSWORD) if credentials else None),
        username_for=lambda device: device.username,
        find_open=openers.find_open, open_new=openers.open_new,
    )


@pytest.fixture
def worlds(tmp_path, monkeypatch):
    monkeypatch.setattr(support, "make_devices", lambda profile_id=support.FAKE_PROFILE_ID, **kw: hop_devices(profile_id))
    made = []
    tabs = []

    def make(**kw):
        kw.setdefault("scripts", {**BASE, "show version": {"output": "Cisco IOS XE 17.9\r\n"}})
        world = make_flow_world(tmp_path / f"w{len(made)}", **kw)
        world.received = []
        made.append(world)
        return world

    def tab(prompt: str = DB_DEST) -> FakeDevice:
        device = tab_device(prompt)
        tabs.append(device)
        return device

    make.tab = tab  # type: ignore[attr-defined]
    yield make
    for world in made:
        world.device.close()
    for device in tabs:
        device.close()


def ssh_lines(device: FakeDevice) -> list[str]:
    return [line for line in device.link.lines if line.startswith(("ssh", "telnet"))]


# ---- 経路 A：AI から見て経路 B と同じ ----


def test_route_a_opens_the_destination_without_sending_anything_to_the_source(worlds):
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), leave_plan(), sufficient(1, 2)])
    w = worlds(brain=brain)
    tab = worlds.tab()
    opened = FakeOpened(tab, jump_hosts=("jump1",))
    openers = Openers(opened)
    outcome = w.run(hop=support_for(openers))
    assert outcome.exit_code == 0 and outcome.end_kind == flow.END_COMPLETED
    assert ssh_lines(w.device) == []  # 元の機器には、ssh も login も届いていない
    assert PASSWORD not in "".join(w.device.link.lines)
    assert w.of("hop_login") == []
    assert openers.opened_names == ["db01"] and openers.requests[0].origin_device == "core1"
    assert "hostname" in sent_commands(tab)  # 行き先の hostname は新しい接続へ
    assert sent_commands(w.device).count("hostname") == 1  # 元には基本情報の1回だけ


def test_what_the_ai_sees_is_the_same_as_route_b(worlds):
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), leave_plan(), sufficient(1, 2)])
    w = worlds(brain=brain)
    opened = FakeOpened(worlds.tab())
    w.run(hop=support_for(Openers(opened)))
    calls = brain.of("next_step")
    assert calls[0]["乗り込み"] == HOP_SECTION_AT_CORE1
    assert calls[1]["乗り込み"] == "乗り込み中：db01（元：core1）。ここからさらに乗り込むことはできません"
    assert calls[3]["乗り込み"] == HOP_SECTION_AT_CORE1
    memo = calls[-1]["調査メモ"]
    assert "ssh db01" in memo and "[db01] hostname" in memo
    assert "機器 db01 に乗り込みました" in memo and "機器 core1 に戻りました" in memo
    prompts = all_prompts(w)
    assert USERNAME not in prompts and PASSWORD not in prompts
    # 同じ作業の中の LLM の許可の範囲に、行き先が足される（出力を読み取りに渡したのは行き先の hostname）
    assert [sources["コマンド"].strip() for sources in brain.of("read_output")][-1] == "[db01] hostname"


def test_the_destination_gets_its_own_clean_shell_in_the_new_connection(worlds):
    brain = Brain(plans=[plan("ssh db01"), sufficient(1, 2)])
    w = worlds(brain=brain)
    tab = worlds.tab()
    w.run(hop=support_for(Openers(FakeOpened(tab))))
    started = w.of("ai_shell_started")
    assert [row["device"] for row in started] == ["core1", "db01"]  # 行き先でも、まっさらな sh を立ち上げた
    assert [row["passed"] for row in w.of("ai_shell_checked")] == [True, True]
    assert w.of("hop_entered")[0]["target"] == "match" and w.of("hop_entered")[0]["accepted"] is True


def test_leave_closes_the_ai_shell_returns_the_turn_and_keeps_the_tab(worlds):
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), leave_plan(), sufficient(1, 2)])
    w = worlds(brain=brain)
    tab = worlds.tab()
    opened = FakeOpened(tab)
    outcome = w.run(hop=support_for(Openers(opened)))
    assert outcome.exit_code == 0
    assert opened.given_back == 1 and opened.closed == 0  # 返す口は呼ばれ、閉じる口は呼ばれない（タブが残る）
    assert lines_of_device(tab, "'exit'") == 1  # 新しい接続へ送ったのは、AI 用のシェルを閉じる exit だけ（乗り込みの exit は送らない）
    assert tab.sh_stack == [] and tab.prompt == DB_DEST  # 新しい接続はそのまま残っている
    assert w.device.prompt == "core-sw01# " and w.device.sh_stack == []
    kinds = w.kinds()
    assert kinds.index("hop_entered") < kinds.index("hop_left") < kinds.index("report_issued") < kinds.index("task_finished")
    assert "hop_exit" not in kinds  # 経路 B の固定の exit は使わない
    left = w.of("hop_left")[0]
    assert left["ok"] is True and left["sent"] is False and left["route"] == "tab"
    states = [item for item in w.progress.of(pg.HopProgress) if item.phase != "devices"]  # 乗り込める機器の知らせ（REQ-79）は除く
    assert states[0].phase == "entered" and states[0].route == "tab" and states[-1].phase == "left"


def test_finishing_while_in_the_new_connection_returns_before_the_task_is_finished(worlds):
    brain = Brain(plans=[plan("ssh db01"), sufficient(1, 2)])
    w = worlds(brain=brain)
    opened = FakeOpened(worlds.tab())
    outcome = w.run(hop=support_for(Openers(opened)))
    assert outcome.exit_code == 0
    kinds = w.kinds()
    assert kinds.index("hop_left") < kinds.index("report_issued") < kinds.index("task_finished")
    assert opened.given_back == 1 and opened.closed == 0


def lines_of_device(device: FakeDevice, text: str) -> int:
    return sum(1 for line in device.link.all_lines if line == text)


def test_the_work_record_has_the_route_kind_jump_hosts_and_reuse(worlds):
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), leave_plan(), sufficient(1, 2)])
    w = worlds(brain=brain)
    opened = FakeOpened(worlds.tab(), jump_hosts=("jump1",))
    w.run(hop=support_for(Openers(opened)))
    route = w.of("hop_route")[0]
    assert route["route"] == "tab" and route["jump_hosts"] == ["jump1"] and route["reused"] is False and route["action"] == "opened"
    entered = w.of("hop_entered")[0]
    assert entered["route"] == "tab" and entered["jump_hosts"] == ["jump1"]
    proposed = [row for row in w.of("command_proposed") if row.get("hop")]
    assert proposed[0]["ai_proposal"] == "ssh db01"
    assert not any(row["command"].startswith("ssh") for row in w.of("command_sent"))  # 機器へ送った ssh は無い
    assert w.of("command_sending") == [] or all("ssh" not in " ".join(row["commands"]) for row in w.of("command_sending"))


def test_a_reused_tab_is_not_closed_and_is_marked_reused(worlds):
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), leave_plan(), sufficient(1, 2)])
    w = worlds(brain=brain)
    found = FakeOpened(worlds.tab(), reused=True)
    openers = Openers(None, found={"db01": found})
    outcome = w.run(hop=support_for(openers))
    assert outcome.exit_code == 0
    assert openers.opened_names == []  # 新しくは開かない
    assert w.of("hop_route")[0]["reused"] is True and w.of("hop_entered")[0]["reused"] is True
    assert found.closed == 0 and found.given_back == 1


def test_the_approval_question_is_asked_once_and_shows_the_route_order(worlds):
    human = FakeHuman()
    brain = Brain(plans=[plan("ssh db01"), sufficient(1, 2)])
    w = worlds(brain=brain, human=human)
    openers = Openers(FakeOpened(worlds.tab()))
    w.run(hop=support_for(openers))
    questions = [q for q in human.of_type(port.ApprovalQuestion) if q.hop is not None]
    assert len(questions) == 1
    view = questions[0].hop
    assert "新しいタブ" in view.route_order and view.route_a.startswith("直接") and "ホストキー" in view.hostkey_note


# ---- 名前が合わない ----


def test_a_name_mismatch_closes_the_new_connection_and_stops(worlds):
    brain = Brain(plans=[plan("ssh db01"), plan("df -h"), sufficient(1, 2)])
    w = worlds(brain=brain)
    tab = worlds.tab(prompt="other@wronghost:~$ ")
    opened = FakeOpened(tab)
    outcome = w.run(hop=support_for(Openers(opened)))
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_HOP_FAILED
    assert opened.closed == 1 and opened.given_back == 0
    assert w.of("hop_entered")[0]["accepted"] is False and w.of("hop_entered")[0]["target"] == "mismatch"
    assert w.of("hop_failed")[0]["reason"] == "target_mismatch" and w.of("hop_failed")[0]["route"] == "tab"
    assert sent_commands(tab) == []  # 新しい接続には何も送っていない（AI 用のシェルの立ち上げも）
    assert ssh_lines(w.device) == []


# ---- 見失う ----


def test_losing_the_tab_stops_the_work_and_says_so(worlds):
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), sufficient(1, 2)])
    w = worlds(brain=brain)
    opened = FakeOpened(worlds.tab(), lost_after=0)  # 開けた後の最初の確認から「見失った」
    outcome = w.run(hop=support_for(Openers(opened)))
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_HOP_LOST
    assert "db01 を見失いました" in outcome.stop_text and "AI が開いたタブが閉じられたか、接続が切れました" in outcome.stop_text
    assert "元の機器 core1 に戻っています" in outcome.stop_text
    lost = [item for item in w.progress.of(pg.HopProgress) if item.phase == "lost"]
    assert len(lost) == 1 and "db01 を見失いました" in lost[0].text
    left = w.of("hop_left")[0]
    assert left["reason"] == "lost" and left["sent"] is False
    assert opened.given_back == 1 and opened.closed == 0
    assert sent_commands(opened.device) == [line for line in sent_commands(opened.device) if line != "hostname"]  # 見失った後の1手は送っていない


def test_a_tab_lost_while_a_step_runs_stops_after_that_step(worlds):
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), plan("uname -a"), sufficient(1, 2)])
    w = worlds(brain=brain)
    tab = worlds.tab()
    opened = FakeOpened(tab, lost_after=1)  # 1手の前の確認は通り、その1手のあとの確認で「見失った」
    outcome = w.run(hop=support_for(Openers(opened)))
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_HOP_LOST
    assert "uname -a" not in sent_commands(tab)  # 見失った後は、次の1手を送らない
    assert w.device.prompt == "core-sw01# "


def test_a_tab_closed_while_a_step_is_sent_is_reported_as_lost_and_keeps_the_send_unknown_stop(worlds):
    """送っている最中に人がタブを閉じた：結果は「送れたか不明」の止まり。それでも見失ったことを確かめ、元の一式へ戻して、作業記録・AI の欄に出す。"""
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), plan("uname -a"), sufficient(1, 2)])
    w = worlds(brain=brain)
    tab = worlds.tab()
    opened = FakeOpened(tab)

    def close_while_running(dev, line, marker):  # noqa: ANN001, ANN202
        opened.is_lost = True
        dev.end()  # 機器の側が切れる（人がタブを閉じたのと同じ：つながりが無くなる）

    tab.script("hostname", handler=close_while_running)
    outcome = w.run(hop=support_for(Openers(opened)))
    assert outcome.stop_reason == flow.STOP_SEND_UNKNOWN and outcome.exit_code == 1  # 送れたか不明の止まりのまま
    assert "uname -a" not in sent_commands(tab)
    assert "db01 を見失いました" in outcome.stop_text and "元の機器 core1 に戻っています" in outcome.stop_text
    left = w.of("hop_left")[0]
    assert left["reason"] == "lost" and left["sent"] is False and left["route"] == "tab"
    assert len([item for item in w.progress.of(pg.HopProgress) if item.phase == "lost"]) == 1
    assert opened.given_back == 1 and opened.closed == 0
    assert w.of("send_unknown")  # 送れたか不明の扱いは消さない
    assert w.device.prompt == "core-sw01# "  # 元の機器はそのまま


# ---- 経路 A から経路 B へ ----


def test_an_unreachable_route_a_switches_to_route_b_once_and_notes_the_reason(worlds):
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), leave_plan(), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    openers = Openers(OpenFailure("timeout", "つなぐ時間切れ", True))
    outcome = w.run(hop=support_for(openers))
    assert outcome.exit_code == 0
    assert openers.opened_names == ["db01"]  # 経路 A は1回だけ
    assert ssh_lines(w.device) == [f"ssh -l {USERNAME} 192.0.2.30"]  # 経路 B の ssh は今までどおり
    assert w.received == [PASSWORD]
    route = w.of("hop_route")[0]
    assert route["route"] == "in_session" and route["route_failure"] == "timeout"
    entered = w.of("hop_entered")[0]
    assert entered["route"] == "in_session" and entered["route_failure"] == "timeout"
    fallback = [item for item in w.progress.of(pg.HopProgress) if item.phase == "fallback"]
    assert len(fallback) == 1 and "登録の経路では届かなかったため、今の機器から乗り込みました" in fallback[0].text and "つなぐ時間切れ" in fallback[0].text
    # AI への文には理由を入れない
    assert "届かなかった" not in all_prompts(w)
    assert lines_of(w, "'exit'") == 3  # 経路 B の戻りは今までどおり


@pytest.mark.parametrize("reason", ["host_key_unknown", "host_key_changed", "auth", "kex", "banner", "forward_prohibited", "no_prompt"])
def test_other_failures_stop_and_never_send_to_the_source(worlds, reason):
    brain = Brain(plans=[plan("ssh db01"), plan("df -h"), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    openers = Openers(OpenFailure(reason, "理由の文", False))
    outcome = w.run(hop=support_for(openers))
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_HOP_FAILED
    assert "登録の経路でつなげなかった" in outcome.stop_text
    assert ssh_lines(w.device) == [] and w.received == []  # 経路 B へは進まない
    assert w.of("hop_login") == []
    assert w.of("hop_entered") == []


def test_a_serial_style_or_unopenable_call_uses_route_b_as_before(worlds):
    brain = Brain(plans=[plan("ssh db01"), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    plain = HopSupport(
        rules_for=lambda device: load_rules(device.platform), login_for=lambda device: HopLogin(username=device.username, read_password=lambda: PASSWORD),
        username_for=lambda device: device.username,
    )
    outcome = w.run(hop=plain)
    assert outcome.exit_code == 0
    assert w.of("hop_route") == []  # 道を選ぶ部品が無い呼び出しは、今までと同じ（hop_route を書かない）
    assert w.of("hop_entered")[0].get("route") is None
    assert json.dumps(w.records(), ensure_ascii=False).count("fallback") == 0
