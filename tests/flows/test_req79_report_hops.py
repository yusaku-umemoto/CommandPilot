"""REQ-79：レポートに乗り込みの事実（どの道で・どの機器に入ったか・プロンプトの確かめ・戻ったか）を入れる。偽の端末・偽の LLM・偽の開く口だけを使う。値は架空。

見る：新しいタブ・今の機器から（人が選んだ・登録の経路で届かず切り替えた）の両方で、報告の「乗り込みの記録」に出る／AI が書く報告にも、コードが作る報告（失敗・上限）にも出る／
報告の部品へ渡すメモに、詳しい乗り込みの文が入る／根拠の一覧・コードが作る結論には入らない／戻れなかった・見失ったときも事実どおりに出る／作業記録の report_issued に残る。
"""

from __future__ import annotations

from commandpilot.flows import investigate as flow
from commandpilot.flows.hop_support import OpenFailure
from tests.flows.investigate_support import Brain, plan, sufficient
from tests.flows.test_investigate_hop import DB_DEST, USERNAME, install_hop, leave_plan
from tests.flows.test_investigate_hop_tab import FakeOpened, Openers, support_for, worlds  # noqa: F401
from tests.flows.test_req79_hop_route import CountingOpeners, make_support, setup_route_b

STEPS = [plan("ssh db01"), plan("hostname"), leave_plan(), sufficient(1, 2)]


def hop_of(outcome) -> flow.HopFact:  # noqa: ANN001
    assert outcome.report is not None and len(outcome.report.hops) == 1
    return outcome.report.hops[0]


def test_a_new_tab_hop_is_in_the_report_with_the_machine_the_route_the_prompt_check_and_the_return(worlds):  # noqa: F811
    w = worlds(brain=Brain(plans=list(STEPS)))
    outcome = w.run(hop=support_for(Openers(FakeOpened(worlds.tab(), jump_hosts=("jump1",)))))
    hop = hop_of(outcome)
    assert (hop.source, hop.dest, hop.route) == ("core1", "db01", flow.HOP_ROUTE_NEW_TAB)
    assert hop.route_text == "登録の経路で新しいタブ〈踏み台 jump1〉" and hop.prompt_check == "match" and hop.returned == flow.HOP_RETURNED
    assert hop.line() == (
        "機器 db01 に乗り込みました（元：core1。道：登録の経路で新しいタブ〈踏み台 jump1〉。プロンプトのホスト名が登録と一致）。元の機器に戻りました"
    )


def test_a_direct_new_tab_is_written_as_direct(worlds):  # noqa: F811
    w = worlds(brain=Brain(plans=list(STEPS)))
    hop = hop_of(w.run(hop=support_for(Openers(FakeOpened(worlds.tab())))))
    assert hop.route_text == "登録の経路で新しいタブ〈直接〉"


def test_a_reused_tab_is_written_as_reused(worlds):  # noqa: F811
    w = worlds(brain=Brain(plans=list(STEPS)))
    found = FakeOpened(worlds.tab(), reused=True)
    hop = hop_of(w.run(hop=support_for(Openers(None, found={"db01": found}))))
    assert hop.route == flow.HOP_ROUTE_REUSED and hop.route_text == "開いていたタブを使い回し"


def test_a_human_chosen_hop_from_the_current_device_is_in_the_report(worlds):  # noqa: F811
    w = worlds(brain=Brain(plans=list(STEPS)))
    setup_route_b(w)
    hop = hop_of(w.run(hop=make_support(CountingOpeners(FakeOpened(worlds.tab())), in_session_only=True)))
    assert hop.route == flow.HOP_ROUTE_IN_SESSION and hop.route_text == "今の機器から乗り込み（人が選んだ）"
    assert hop.prompt_check == "match" and hop.returned == flow.HOP_RETURNED


def test_a_switch_because_the_registered_route_did_not_arrive_is_in_the_report_with_the_reason(worlds):  # noqa: F811
    w = worlds(brain=Brain(plans=list(STEPS)))
    setup_route_b(w)
    hop = hop_of(w.run(hop=support_for(Openers(OpenFailure("timeout", "つなぐ時間切れ", True)))))
    assert hop.route == flow.HOP_ROUTE_IN_SESSION
    assert hop.route_text == "今の機器から乗り込み（登録の経路で届かず切り替え：つなぐ時間切れ）"


def test_a_plain_route_b_hop_without_a_route_selector_is_in_the_report(worlds):  # noqa: F811
    w = worlds(brain=Brain(plans=list(STEPS)))
    setup_route_b(w)
    from tests.flows.test_investigate_hop import support_for as plain_support

    hop = hop_of(w.run(hop=plain_support()))
    assert hop.route == flow.HOP_ROUTE_IN_SESSION and hop.route_text == "今の機器から乗り込み"


def test_the_ai_made_report_has_the_hops_and_the_report_part_got_the_detailed_sentence(worlds):  # noqa: F811
    brain = Brain(plans=list(STEPS))
    w = worlds(brain=brain)
    outcome = w.run(hop=support_for(Openers(FakeOpened(worlds.tab()))))
    assert outcome.report.made_by == "llm" and len(outcome.report.hops) == 1
    memo = brain.of("report")[0]["調査メモ"]
    assert "機器 db01 に乗り込みました（元：core1。道：登録の経路で新しいタブ〈直接〉。プロンプトのホスト名が登録と一致）" in memo
    assert "機器 core1 に戻りました" in memo


def test_the_code_made_report_has_the_hops_too(worlds):  # noqa: F811
    brain = Brain(plans=list(STEPS), report_fail=True)
    w = worlds(brain=brain)
    outcome = w.run(hop=support_for(Openers(FakeOpened(worlds.tab()))))
    assert outcome.report.made_by == "code" and hop_of(outcome).returned == flow.HOP_RETURNED


def test_the_code_made_report_stopped_by_a_limit_has_the_hops_too(worlds):  # noqa: F811
    brain = Brain(plans=list(STEPS))
    w = worlds(brain=brain, per_task=5)
    outcome = w.run(hop=support_for(Openers(FakeOpened(worlds.tab()))))
    assert outcome.report.stopped_by_limit and hop_of(outcome).dest == "db01"


def test_the_hops_are_not_in_the_evidence_nor_in_the_code_conclusion(worlds):  # noqa: F811
    brain = Brain(plans=list(STEPS), report_fail=True)
    w = worlds(brain=brain)
    outcome = w.run(hop=support_for(Openers(FakeOpened(worlds.tab()))))
    report = outcome.report
    assert not any("乗り込みました" in item.statement or "戻りました" in item.statement for item in report.evidence)
    assert "乗り込みました" not in report.conclusion and "戻りました" not in report.conclusion


def test_a_report_without_a_hop_has_no_hops(worlds):  # noqa: F811
    w = worlds(brain=Brain(plans=[plan("df -h"), sufficient(1, 2)]))
    outcome = w.run()
    assert outcome.report.hops == () and w.of("report_issued")[0]["hops_count"] == 0 and w.of("report_issued")[0]["hops"] == []


def test_finishing_while_hopped_writes_that_it_returned(worlds):  # noqa: F811
    """乗り込んだまま「十分」で終わると、報告の前に戻る。報告の記録は、その戻りを反映する。"""
    brain = Brain(plans=[plan("ssh db01"), sufficient(1, 2)])
    w = worlds(brain=brain)
    hop = hop_of(w.run(hop=support_for(Openers(FakeOpened(worlds.tab())))))
    assert hop.returned == flow.HOP_RETURNED


def test_a_lost_tab_is_written_as_lost(worlds):  # noqa: F811
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), sufficient(1, 2)])
    w = worlds(brain=brain)
    outcome = w.run(hop=support_for(Openers(FakeOpened(worlds.tab(), lost_after=0))))
    hop = hop_of(outcome)
    assert hop.returned == flow.HOP_LOST and "見失いました" in hop.line()


def test_a_hop_that_could_not_come_back_is_written_as_not_returned(worlds):  # noqa: F811
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), leave_plan(), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, f"ssh -l {USERNAME} 192.0.2.30", dest_prompt=DB_DEST, received=w.received)
    w.device.sh_exit_stuck = True  # 行き先の AI 用のシェルを抜けられない
    from tests.flows.test_investigate_hop import support_for as plain_support

    outcome = w.run(hop=plain_support())
    assert outcome.exit_code == 3
    hop = hop_of(outcome)
    assert hop.returned == flow.HOP_NOT_RETURNED and "戻れませんでした" in hop.line()


def test_the_report_issued_record_has_the_count_and_the_contents(worlds):  # noqa: F811
    w = worlds(brain=Brain(plans=list(STEPS)))
    w.run(hop=support_for(Openers(FakeOpened(worlds.tab()))))
    row = w.of("report_issued")[0]
    assert row["hops_count"] == 1
    assert row["hops"][0]["dest"] == "db01" and row["hops"][0]["route"] == "tab" and row["hops"][0]["returned"] == "returned"
    assert row["hops"][0]["prompt_check"] == "match"


def test_a_name_mismatch_that_closed_the_tab_has_no_hop_record(worlds):  # noqa: F811
    brain = Brain(plans=[plan("ssh db01"), plan("df -h"), sufficient(1, 2)])
    w = worlds(brain=brain)
    outcome = w.run(hop=support_for(Openers(FakeOpened(worlds.tab(prompt="other@wronghost:~$ ")))))
    assert outcome.report.hops == ()  # 乗り込めていない


def test_the_hop_record_text_is_masked_like_the_rest_of_the_report(worlds):  # noqa: F811
    """登録の経路で届かなかった理由の文に秘密が混じっても、報告の記録・調査メモ・作業記録に残らない。"""
    secret = "password=abc12345xyz"
    w = worlds(brain=Brain(plans=list(STEPS)))
    setup_route_b(w)
    outcome = w.run(hop=support_for(Openers(OpenFailure("timeout", f"{secret} つなぐ時間切れ", True))))
    hop = hop_of(outcome)
    assert "abc12345xyz" not in hop.route_text and "abc12345xyz" not in hop.line()
    assert "abc12345xyz" not in str(w.of("report_issued")) and "abc12345xyz" not in str(w.records())
