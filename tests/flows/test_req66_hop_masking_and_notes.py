"""REQ-66：乗り込み先の認証情報の秘密が伏せ字になる。乗り込み・戻りの注記は、報告の部品へ渡すメモと報告の根拠に出ない。

REQ-65 の偽の端末・偽の LLM・偽の人を使う。値はすべて架空。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.flows.hop_support import HopSupport
from commandpilot.parts.memo import Fact, FactSource, Hypothesis, InvestigationMemo
from commandpilot.safety.classify import load_rules
from commandpilot.safety.gate.hop import HopLogin
from tests.flows.investigate_support import Brain, blocks_of, plan, sufficient
from tests.flows.test_investigate_hop import (  # noqa: F401  (fixture と台本の道具)
    DB_DEST,
    PASSWORD,
    USERNAME,
    all_prompts,
    install_hop,
    leave_plan,
    worlds,
)

ENABLE = "enable-fake-789"  # 行き先の特権のパスワード（架空）
DB_COMMAND = f"ssh -l {USERNAME} 192.0.2.30"


def secret_support(*secrets: str) -> HopSupport:
    return HopSupport(
        rules_for=lambda device: load_rules(device.platform),
        login_for=lambda device: HopLogin(username=device.username, read_password=lambda: PASSWORD),
        username_for=lambda device: device.username,
        secrets_for=lambda device: tuple(secrets) if device.name == "db01" else (),
        can_type=False,
    )


def leaking_world(worlds, *, brain: Brain | None = None, **more):  # noqa: ANN001, ANN201, F811
    """行き先 db01 の hostname の出力に、行き先のパスワードがそのまま出る世界。偽の LLM は、読み取りで見た出力の1行目を事実として返す（写してしまう）。"""

    def echo(prompt: str) -> dict:
        output = blocks_of(prompt)["出力"].strip()
        return {"facts": [{"statement": f"出力：{output.splitlines()[0]}" if output else "出力なし", "evidence": "x"}], "unknowns": []}

    brain = brain or Brain(plans=[plan("ssh db01"), plan("uptime"), leave_plan(), sufficient(1, 2)])
    brain.respond.setdefault("read_output", echo)
    w = worlds(brain=brain, scripts={"hostname": {"output": "core-sw01\r\n"}, "uname -a": {"output": "Linux core-sw01 6.1.0\r\n"}, "df -h": {"output": "Filesystem Size\r\n"}}, **more)
    install_hop(w.device, DB_COMMAND, dest_prompt=DB_DEST, received=w.received)
    # 行き先で打った uptime だけ、パスワードを含む出力にする
    original = w.device.link
    return w, original


def uptime_with_secret(w, text: str) -> None:  # noqa: ANN001
    """行き先に乗り込んだ後の uptime が、パスワードを含む出力を返すようにする（元の台本は上書きする）。"""
    w.device.script("uptime", output=f"{text}\r\n")


# ---- 2. 乗り込み先の秘密が伏せ字になる ----


def run_leaking(worlds, secrets: tuple[str, ...] = (PASSWORD, ENABLE)):  # noqa: ANN001, ANN201, F811
    brain = Brain(plans=[plan("ssh db01"), plan("uptime"), leave_plan(), sufficient(1, 2)])
    w, _ = leaking_world(worlds, brain=brain)
    uptime_with_secret(w, f"db01 {PASSWORD} {ENABLE}")
    outcome = w.run(hop=secret_support(*secrets))
    return w, brain, outcome


def test_the_destination_secrets_never_reach_the_llm_the_record_the_report_or_the_progress(worlds):  # noqa: F811
    w, brain, outcome = run_leaking(worlds)
    assert outcome.report is not None and outcome.exit_code == 0
    for secret in (PASSWORD, ENABLE):
        assert secret not in all_prompts(w), "LLM へ送る文に残っている"
        assert secret not in json.dumps(w.records(), ensure_ascii=False), "作業記録に残っている"
        assert secret not in json.dumps(outcome.report, default=lambda o: o.__dict__, ensure_ascii=False), "報告に残っている"
        assert secret not in repr(w.progress.events if hasattr(w.progress, "events") else w.progress), "進み具合の知らせに残っている"
    # 行き先の出力は読み取りに渡っている（伏せ字になって）
    assert [sources["コマンド"].strip() for sources in brain.of("read_output")] == ["[db01] uptime"]
    assert "db01" in brain.of("read_output")[0]["出力"]


def test_without_adding_the_flow_secrets_to_the_request_the_password_stays_in_the_llm_text(worlds, monkeypatch):  # noqa: F811
    """直したことの確認：流れの伏せ字の一覧を依頼に足さない元の形では、決まった形に当たらないパスワードが LLM への文に残る。"""
    monkeypatch.setattr(flow._Flow, "_with_flow_secrets", lambda self, llm_request: llm_request)
    w, _brain, _outcome = run_leaking(worlds)
    assert PASSWORD in all_prompts(w)


def test_the_secrets_are_added_before_the_login_so_the_login_records_are_masked_too(worlds, monkeypatch):  # noqa: F811
    given: list[tuple[str, ...]] = []
    original = flow.HopSession

    def spy(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        given.append(tuple(kwargs["known_secrets"]))  # ログインの部品に渡る伏せ字の一覧
        return original(*args, **kwargs)

    monkeypatch.setattr(flow, "HopSession", spy)
    brain = Brain(plans=[plan("ssh db01"), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, DB_COMMAND, dest_prompt=DB_DEST, received=w.received)
    w.run(hop=secret_support(PASSWORD, ENABLE))
    assert len(given) == 1 and PASSWORD in given[0] and ENABLE in given[0]
    assert ENABLE not in json.dumps(w.records(), ensure_ascii=False)


def test_a_failed_login_keeps_the_secrets_masked(worlds):  # noqa: F811
    brain = Brain(plans=[plan("ssh db01"), plan("df -h"), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, DB_COMMAND, dest_prompt=DB_DEST, received=w.received, accept=False)
    outcome = w.run(hop=secret_support(PASSWORD, ENABLE))
    assert outcome.exit_code == 3
    assert PASSWORD not in all_prompts(w) and PASSWORD not in json.dumps(w.records(), ensure_ascii=False)


def test_without_secrets_for_the_run_is_unchanged(worlds):  # noqa: F811
    w, _brain, outcome = run_leaking(worlds, secrets=())
    assert outcome.exit_code == 0  # 秘密を返さない道具でも、今までどおり動く（伏せ字は増えないだけ）


# ---- 3. 乗り込み・戻りの注記が報告の根拠に出ない ----

HOP_NOTE = "機器 db01 に乗り込みました"
BACK_NOTE = "機器 core1 に戻りました"


def hop_run(worlds, **more):  # noqa: ANN001, ANN201, F811
    brain = more.pop("brain", None) or Brain(plans=[plan("ssh db01"), plan("hostname"), leave_plan(), sufficient(1, 2)])
    w = worlds(brain=brain)
    install_hop(w.device, DB_COMMAND, dest_prompt=DB_DEST, received=w.received)
    outcome = w.run(hop=secret_support())
    return w, brain, outcome


def test_the_memo_given_to_the_report_part_has_the_hop_and_return_facts(worlds):  # noqa: F811
    """REQ-79：報告の部品へ渡すメモには、乗り込み・戻りの事実が入る（根拠に選べないことは、別の試験が見る）。道とプロンプトの確かめつきの詳しい文。"""
    w, brain, outcome = hop_run(worlds)
    memo = brain.of("report")[0]["調査メモ"]
    assert HOP_NOTE in memo and BACK_NOTE in memo
    assert "元：core1。道：今の機器から乗り込み" in memo and "プロンプトのホスト名が登録と一致" in memo
    assert "[db01] hostname" in memo  # 行き先の事実の出どころの形
    # 次の一手に渡すメモにも、同じ事実がある
    assert HOP_NOTE in brain.of("next_step")[-1]["調査メモ"] and BACK_NOTE in brain.of("next_step")[-1]["調査メモ"]


def test_the_notes_stay_in_the_investigation_memo_and_the_record_as_uncounted(worlds):  # noqa: F811
    w, _brain, _outcome = hop_run(worlds)
    added = {row["statement"]: row for row in w.of("memo_added")}
    hop_row = next(row for text, row in added.items() if HOP_NOTE in text)
    back_row = next(row for text, row in added.items() if BACK_NOTE in text)
    assert hop_row["counted"] is False and back_row["counted"] is False


def test_the_report_evidence_has_no_note_and_keeps_the_destination_source_form(worlds):  # noqa: F811
    w, _brain, outcome = hop_run(worlds)
    statements = [item.statement for item in outcome.report.evidence]
    assert not any(HOP_NOTE in text or BACK_NOTE in text for text in statements)
    commands = [item.command for item in outcome.report.evidence]
    assert "[db01] hostname" in commands  # 行き先で得た事実の出どころ


def test_a_report_made_by_code_has_no_note_in_evidence_or_conclusion(worlds):  # noqa: F811
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), leave_plan(), sufficient(1, 2)], report_fail=True)
    w, _brain, outcome = hop_run(worlds, brain=brain)
    report = outcome.report
    assert report.made_by == "code"
    assert not any(HOP_NOTE in item.statement or BACK_NOTE in item.statement for item in report.evidence)
    assert HOP_NOTE not in report.conclusion and BACK_NOTE not in report.conclusion
    assert "[db01] hostname" in [item.command for item in report.evidence]


def test_a_code_report_stopped_by_a_limit_has_no_note(worlds):  # noqa: F811
    brain = Brain(plans=[plan("ssh db01"), plan("hostname"), leave_plan(), sufficient(1, 2)])
    w = worlds(brain=brain, per_task=5)  # 乗り込み・戻りのあと、次の一手を呼ぶ前に上限で止まる
    install_hop(w.device, DB_COMMAND, dest_prompt=DB_DEST, received=w.received)
    outcome = w.run(hop=secret_support())
    report = outcome.report
    assert report is not None and report.made_by == "code" and report.stopped_by_limit
    assert any(HOP_NOTE in row["statement"] for row in w.of("memo_added"))  # 注記は調査メモにあった（空の確かめにしない）
    assert not any(HOP_NOTE in item.statement or BACK_NOTE in item.statement for item in report.evidence)
    assert HOP_NOTE not in report.conclusion and BACK_NOTE not in report.conclusion


# ---- 報告の部品へ渡すメモの作り方（仮説の根拠にも注記が入っていた場合）----


def test_the_memo_given_to_the_report_part_keeps_every_fact_and_hypothesis():
    """REQ-79：報告の部品へ渡すメモは、乗り込み・戻りの事実を外さない（仮説の根拠からも外さない）。"""
    note, real = Fact(id="F1", text="機器 db01 に乗り込みました（元：core1）", source=FactSource.of_command("ssh db01")), Fact(
        id="F2", text="db01 のディスクは 90%", source=FactSource.of_command("[db01] df -h")
    )
    memo = InvestigationMemo(
        facts=(note, real), commands=("ssh db01",), hypotheses=(Hypothesis(id="H1", text="ディスクが満杯", fact_ids=("F1", "F2")),),
        last_fact_no=2, last_hypothesis_no=1,
    )
    fake = SimpleNamespace(note_ids=("F1",), memo=memo)
    result = flow._Flow._report_memo(fake)  # noqa: SLF001
    assert result is memo and [fact.id for fact in result.facts] == ["F1", "F2"]
    assert result.hypotheses[0].fact_ids == ("F1", "F2")


def test_the_memo_is_passed_through_unchanged_when_there_is_no_note():
    memo = InvestigationMemo()
    assert flow._Flow._report_memo(SimpleNamespace(note_ids=(), memo=memo)) is memo  # noqa: SLF001


def test_a_progress_sink_still_gets_the_hop_notice(worlds):  # noqa: F811
    w, _brain, _outcome = hop_run(worlds)
    assert [item.phase for item in w.progress.of(pg.HopProgress) if item.phase != "devices"][0] == "entered"
