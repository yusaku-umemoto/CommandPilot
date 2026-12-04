"""REQ-79：道の選び方。人が「ほかの機器へは、今の機器から乗り込む」を選んだとき／端末ログが一時停止中のタブがあるとき。偽の端末・偽の LLM・偽の開く口だけを使う。値は架空。

見る：チェックがオンなら、開く口があっても使い回しも新しいタブも呼ばず、今の機器から乗り込む（承認の画面の文・作業記録の hop_route の human_chose と chosen_by）。届かなければ止まり、
登録の経路へは移らない。チェックがオフなら今までどおり登録の経路が先。端末ログが一時停止中のタブは使い回されず新しいタブが開く。開けないときは、何も送らずに理由つきで止まる。
"""

from __future__ import annotations

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows.hop_support import HopSupport, OpenFailure
from commandpilot.safety.classify import load_rules
from commandpilot.safety.gate import port
from commandpilot.safety.gate.hop import HopLogin
from tests.flows.investigate_support import Brain, plan, sent_commands, sufficient
from tests.flows.test_investigate_hop import (
    DB_DEST,
    PASSWORD,
    USERNAME,
    all_prompts,
    install_hop,
    leave_plan,
)
from tests.flows.test_investigate_hop_tab import FakeOpened, Openers, ssh_lines, worlds  # noqa: F401
from tests.safety.gate.support import FakeHuman

ORDER_TEXT = "今の機器から乗り込みます（ホストキーは CommandPilot では確かめられません）"
ROUTE_A_TEXT = "使わない（人が『今の機器から乗り込む』を選んだため）"
PAUSED_TEXT = "db01 のタブの端末ログが一時停止中です。再開してから続けてください"


class CountingOpeners(Openers):
    """開く口が呼ばれた回数を数える（使い回しの確認と、新しいタブを開く依頼の両方）。"""

    def __init__(self, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
        super().__init__(*args, **kwargs)
        self.find_calls = 0

    def find_open(self, device):  # noqa: ANN001, ANN201
        self.find_calls += 1
        return super().find_open(device)


def make_support(openers: CountingOpeners | None = None, **more) -> HopSupport:  # noqa: ANN003
    hooks = {} if openers is None else {"find_open": openers.find_open, "open_new": openers.open_new}
    return HopSupport(
        rules_for=lambda device: load_rules(device.platform),
        login_for=lambda device: HopLogin(username=device.username, read_password=lambda: PASSWORD),
        username_for=lambda device: device.username,
        **hooks, **more,
    )


def ssh_plan() -> Brain:
    return Brain(plans=[plan("ssh db01"), plan("hostname"), leave_plan(), sufficient(1, 2)])


def setup_route_b(w) -> None:  # noqa: ANN001
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)


# ---- チェックがオン ----


def test_with_the_check_on_it_hops_from_the_current_device_without_calling_either_open_hook(worlds):  # noqa: F811
    w = worlds(brain=ssh_plan())
    setup_route_b(w)
    found = FakeOpened(worlds.tab(), reused=True)
    openers = CountingOpeners(FakeOpened(worlds.tab()), found={"db01": found})  # 使い回せるタブも、新しく開ける口もある
    outcome = w.run(hop=make_support(openers, in_session_only=True))
    assert outcome.exit_code == 0 and outcome.end_kind == flow.END_COMPLETED
    assert openers.find_calls == 0 and openers.opened_names == []  # どちらも呼ばない（新しいタブも開かない）
    assert ssh_lines(w.device) == [f"ssh -l {USERNAME} 192.0.2.30"] and w.received == [PASSWORD]  # 今の機器から乗り込んだ
    assert found.given_back == 0 and found.closed == 0


def test_the_work_record_says_the_human_chose_it(worlds):  # noqa: F811
    w = worlds(brain=ssh_plan())
    setup_route_b(w)
    w.run(hop=make_support(CountingOpeners(FakeOpened(worlds.tab())), in_session_only=True))
    route = w.of("hop_route")[0]
    assert route["route"] == "in_session" and route["action"] == "in_session"
    assert route["skipped"] == "human_chose" and route["chosen_by"] == "human" and route["route_failure"] is None
    entered = w.of("hop_entered")[0]
    assert entered["route"] == "in_session" and entered["chosen_by"] == "human"


def test_the_approval_screen_shows_the_human_choice_and_no_hostkey_sentence(worlds):  # noqa: F811
    human = FakeHuman()
    w = worlds(brain=ssh_plan(), human=human)
    setup_route_b(w)
    w.run(hop=make_support(CountingOpeners(FakeOpened(worlds.tab())), in_session_only=True))
    questions = [q for q in human.of_type(port.ApprovalQuestion) if q.hop is not None]
    assert len(questions) == 1
    view = questions[0].hop
    assert view.route_order == ORDER_TEXT and view.route_a == ROUTE_A_TEXT and view.hostkey_note == ""


def test_the_check_works_without_any_open_hook(worlds):  # noqa: F811
    w = worlds(brain=ssh_plan())
    setup_route_b(w)
    outcome = w.run(hop=make_support(None, in_session_only=True))  # 開く口を渡さなくても、道を選ぶ部品が作られ、人の選択が記録に残る
    assert outcome.exit_code == 0
    assert w.of("hop_route")[0]["chosen_by"] == "human"


def test_when_it_does_not_arrive_the_work_stops_and_never_moves_to_the_registered_route(worlds):  # noqa: F811
    brain = Brain(plans=[plan("ssh db01"), plan("df -h"), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received, accept=False)  # ログインできない
    openers = CountingOpeners(FakeOpened(worlds.tab()))
    outcome = w.run(hop=make_support(openers, in_session_only=True))
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_HOP_FAILED
    assert openers.find_calls == 0 and openers.opened_names == []  # 登録の経路（使い回し・新しいタブ）へは移らない
    assert ssh_lines(w.device) == [f"ssh -l {USERNAME} 192.0.2.30"]
    failed = w.of("hop_failed")[0]
    assert failed["route"] == "in_session" and failed["chosen_by"] == "human"
    assert PASSWORD not in all_prompts(w)


def test_the_human_choice_is_in_the_hop_record_of_the_report(worlds):  # noqa: F811
    w = worlds(brain=ssh_plan())
    setup_route_b(w)
    outcome = w.run(hop=make_support(CountingOpeners(FakeOpened(worlds.tab())), in_session_only=True))
    (hop,) = outcome.report.hops
    assert hop.route == flow.HOP_ROUTE_IN_SESSION and "（人が選んだ）" in hop.route_text


# ---- チェックがオフ ----


def test_with_the_check_off_the_registered_route_comes_first_as_before(worlds):  # noqa: F811
    w = worlds(brain=ssh_plan())
    opened = FakeOpened(worlds.tab())
    openers = CountingOpeners(opened)
    outcome = w.run(hop=make_support(openers, in_session_only=False))
    assert outcome.exit_code == 0
    assert openers.find_calls == 1 and openers.opened_names == ["db01"]
    assert ssh_lines(w.device) == []
    route = w.of("hop_route")[0]
    assert route["route"] == "tab" and "chosen_by" not in route and route["skipped"] is None


def test_the_approval_screen_keeps_the_usual_order_text_with_the_check_off(worlds):  # noqa: F811
    human = FakeHuman()
    w = worlds(brain=ssh_plan(), human=human)
    w.run(hop=make_support(CountingOpeners(FakeOpened(worlds.tab()))))
    view = [q for q in human.of_type(port.ApprovalQuestion) if q.hop is not None][0].hop
    assert "新しいタブ" in view.route_order and view.hostkey_note.startswith("乗り込みでは、行き先のホストキー")


# ---- 端末ログが一時停止中のタブ ----


def test_a_paused_tab_is_not_reused_and_a_new_tab_is_opened(worlds):  # noqa: F811
    w = worlds(brain=ssh_plan())
    opened = FakeOpened(worlds.tab())
    openers = CountingOpeners(opened)  # find_open は、一時停止中のタブを使い回さないので None を返す
    outcome = w.run(hop=make_support(openers, has_paused=lambda device: True))
    assert outcome.exit_code == 0
    assert openers.opened_names == ["db01"] and ssh_lines(w.device) == []
    assert w.of("hop_route")[0]["route"] == "tab" and w.of("hop_route")[0]["reused"] is False


def _paused_stop_checks(w, outcome) -> None:  # noqa: ANN001
    assert outcome.exit_code == 3 and outcome.stop_reason == flow.STOP_HOP_FAILED
    assert PAUSED_TEXT in outcome.stop_text  # 乗り込む前に、理由つきで止まる
    assert ssh_lines(w.device) == [] and w.received == []  # 今の機器へは何も送らない
    assert w.of("hop_login") == [] and w.of("hop_entered") == []
    route = w.of("hop_route")[0]
    assert route["action"] == "stop" and route["route_failure"] == "tab_log_paused"


def test_a_paused_tab_and_no_way_to_open_stops_before_hopping(worlds):  # noqa: F811
    w = worlds(brain=Brain(plans=[plan("ssh db01"), sufficient(1, 2)]))
    setup_route_b(w)
    support = HopSupport(
        rules_for=lambda device: load_rules(device.platform), login_for=lambda device: HopLogin(username=device.username, read_password=lambda: PASSWORD),
        username_for=lambda device: device.username, find_open=lambda device: None, has_paused=lambda device: True,  # 開く口が無い
    )
    _paused_stop_checks(w, w.run(hop=support))


@pytest.mark.parametrize("failure", [OpenFailure("timeout", "つなぐ時間切れ", True), OpenFailure("auth", "認証に失敗", False)])
def test_a_paused_tab_and_a_failed_new_tab_stops_before_hopping(worlds, failure):  # noqa: F811
    w = worlds(brain=Brain(plans=[plan("ssh db01"), sufficient(1, 2)]))
    setup_route_b(w)
    openers = CountingOpeners(failure)
    _paused_stop_checks(w, w.run(hop=make_support(openers, has_paused=lambda device: True)))
    assert openers.opened_names == ["db01"]  # 新しいタブを1回は試した（届かないなら今の機器からの乗り込みへ移らない）


def test_without_a_paused_tab_an_unreachable_registered_route_still_switches(worlds):  # noqa: F811
    w = worlds(brain=ssh_plan())
    setup_route_b(w)
    outcome = w.run(hop=make_support(CountingOpeners(OpenFailure("timeout", "つなぐ時間切れ", True)), has_paused=lambda device: False))
    assert outcome.exit_code == 0 and w.of("hop_route")[0]["route"] == "in_session"
    assert w.of("hop_route")[0]["route_failure"] == "timeout"


def test_a_failing_pause_check_is_treated_as_no_paused_tab(worlds):  # noqa: F811
    def broken(device):  # noqa: ANN001, ANN202
        raise RuntimeError("確かめられない")

    w = worlds(brain=ssh_plan())
    outcome = w.run(hop=make_support(CountingOpeners(FakeOpened(worlds.tab())), has_paused=broken))
    assert outcome.exit_code == 0 and sent_commands(w.device)[:2] == ["hostname", "uname -a"]
