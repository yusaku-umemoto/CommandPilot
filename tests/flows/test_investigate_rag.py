"""調査の流れ（機器）の、AI が自分で案件資料を検索する動き（REQ-75。ADR-0039。flows/rag_search.py・flows/investigate.py）。

偽の端末（機器）＋偽の LLM＋偽の PartsPilot の CLI（tests/fixtures/partspilot_rag/fake_cli.py）だけを使う。値はすべて架空。
- 「設計書と IP が合っているか」：依頼の整理が検索し、資料の値が目的に入り、次の一手・報告にも資料が届き、報告に出典とコマンドが並ぶ
- 結んでいない案件は検索されない（部品が案件の名前を書いても）。別の案件を結んだ機器では、その案件だけを検索する
- 案件が無い・入口が使わない・CLI が無い・操作が無いときは、部品に検索の欄が無い（CLI が無い・操作が無いときは、コードが報告に書く）
- 検索は3回まで。4回目は検索せずに進む。決まりに外れた検索は捨てて、検索の口なしでやり直す
- 原文か伏せるか（その時点の3つの送り先が全部「機密情報を送付可能な LLM」のときだけ原文。途中で外部に変わったら、そこから先は伏せる。CLI は常に伏せる）
- 作業記録・監査ログに資料の本文が無い。検索の言葉には伏せ字がかかっている
- 識別子が使える PartsPilot では case_id と allowed_cases の両方を渡す。古い PartsPilot では名前で渡す
- 時間切れ・壊れた結果・索引が古い・未索引・識別子が重なる・断られた：作業は止まらず、進み具合に出る
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from commandpilot.flows import progress as pg
from commandpilot.flows.rag_search import ENTRANCE_CLI, ENTRANCE_GUI, MAX_SEARCHES, RagPlan
from commandpilot.llm.gateway.fake import FAKE_PROFILE_ID
from commandpilot.tasks.unfinished import find_unfinished
from tests.flows.helpers import blocks_of
from tests.flows.investigate_support import SECRET_WORD, Brain, make_flow_world, plan, sent_commands, sufficient
from tests.pilot_call.rag_support import (
    BROKEN_TABLE,
    CASE,
    CASE_B,
    KEY_VALUE,
    PLAIN,
    TABLE_SECRET,
    fast_service,
    hit_row,
    make_cli,
    requests_of,
)

BASE = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}}
SCRIPTS = {**BASE, "ip -brief addr": {"output": "eth0 UP 192.0.2.11/24\r\n"}}
ID_A = "a" * 32
ID_B = "b" * 32
EXTERNAL_ID = "e" * 32  # フォルダが許していても、作業で使わない別の外部のプロファイル
LOCAL_ID = "f" * 32
SECRETS = ("SECRET-PW-1234", "SECRET-KV-5678", "SECRET-KV-TAIL")
SOURCE_A = "net.xlsx / Net / A5:C6"
REFERENCE_A = f"参考の資料（RAG）：{CASE}／{SOURCE_A}"
DESIGN_IP = "192.0.2.10/24"
SEARCH_WHY = "設計書にある core-sw01 の IP アドレスを探す"
IP_HIT = hit_row("net.xlsx", "（章）IP設計\ncore-sw01 の Vlan10 は 192.0.2.10/24 です。", sheet="Net", range_="A5:C6")


def scenario(*, ids: bool = True, **more) -> dict:
    rows_a = {"case": CASE, "indexed": True, "stale_files": [], "unreadable": []}
    rows_b = {"case": CASE_B, "indexed": True, "stale_files": [], "unreadable": []}
    if ids:
        rows_a["case_id"], rows_b["case_id"] = ID_A, ID_B
    base = {
        "cases": [rows_a, rows_b],
        "hits": {
            CASE: [IP_HIT, hit_row("net.xlsx", TABLE_SECRET, secret_cells=["B2"], sheet="Net", range_="A1:C3"),
                   hit_row("net.xlsx", KEY_VALUE, secret_cells=["B2"], sheet="Net", range_="A1:B4")],
            CASE_B: [hit_row("other.xlsx", "別の顧客の資料 OTHER-CUSTOMER-BODY", sheet="Z", range_="A1:A2")],
        },
    }
    if ids:
        base["features"] = ["case_id", "allowed_cases"]
    base.update(more)
    return base


def search_answer(*texts: str, why: str = SEARCH_WHY, **extra) -> dict:
    return {"purpose": "", "conditions": [], "kind": "investigate", "questions": [], "search": {"texts": list(texts), "why": why, **extra}}


def prompts_of(brain_world, part: str) -> list[str]:
    return [prompt for prompt in brain_world.client.prompts if _part(prompt) == part]


def _part(prompt: str) -> str:
    sources = blocks_of(prompt)
    if "利用者の文" in sources:
        return "intake"
    if "出す数の上限" in sources:
        return "next_step"
    if "知りたいこと" in sources:
        return "read_output"
    if "機種" in sources and "コマンド" in sources and "出力" not in sources:
        return "read_judge"
    return "report"


def has_reference(prompt: str) -> bool:
    return any(source.startswith("参考の資料（RAG）：") for source in blocks_of(prompt))


def references_of(prompt: str) -> dict[str, str]:
    return {source: content for source, content in blocks_of(prompt).items() if source.startswith("参考の資料（RAG）：")}


def intake_then_purpose(prompt: str) -> dict:
    """資料が無ければ検索し、資料が届いたら資料の値を目的に入れる。"""
    if not has_reference(prompt):
        return search_answer("core-sw01", "IP アドレス")
    return {
        "purpose": f"core-sw01 の IP アドレスが、設計書の {DESIGN_IP} と合っているか確かめる",
        "conditions": [f"IP アドレスが設計書の {DESIGN_IP} と比べられている"], "kind": "investigate", "questions": [], "search": None,
    }


def plain_purpose() -> dict:
    return {"purpose": "IP を比べる", "conditions": ["IP が比べられている"], "kind": "investigate", "questions": [], "search": None}


def next_step_with_reference(prompt: str) -> dict:
    sources = blocks_of(prompt)
    if "確認した" in sources["調査メモ"]:
        return sufficient(1)
    return plan("ip -brief addr")


def report_with_source(prompt: str) -> dict:
    sources = blocks_of(prompt)
    facts = 1
    reference = next(iter(references_of(prompt)), "")
    source = reference.split("／", 1)[1] if "／" in reference else "（資料なし）"
    return {
        "conclusion": f"設計書（{CASE}／{source}）では {DESIGN_IP}、`ip -brief addr` の出力では 192.0.2.11/24 で、合っていない",
        "fact_numbers": list(range(1, facts + 1)), "condition_results": [{"number": 1, "satisfied": True}], "unknowns": [], "next_steps": [],
        "search": None,
    }


def rag_brain(**more) -> Brain:
    respond = {"intake": intake_then_purpose, "next_step": next_step_with_reference, "report": report_with_source}
    respond.update(more.pop("respond", {}))
    return Brain(respond=respond, **more)


@pytest.fixture
def worlds(tmp_path):
    made = []

    def make(**kw):
        world = make_flow_world(tmp_path / f"w{len(made)}", **kw)
        made.append(world)
        return world

    yield make
    for world in made:
        world.device.close()


@pytest.fixture
def cli_for(tmp_path):
    count = {"n": 0}

    def make(data: dict | None = None):
        count["n"] += 1
        return make_cli(tmp_path / f"cli{count['n']}", data if data is not None else scenario())

    return make


def rag_plan(cli: Path, cases: tuple[str, ...] = (CASE,), *, local=None, entrance: str = ENTRANCE_GUI, **service_more) -> RagPlan:
    return RagPlan(device="core1", cases=cases, service=fast_service(cli, **service_more), is_local=local, entrance=entrance)


def everything(w) -> str:
    """作業記録と監査ログの全文。"""
    audit = (w.root / "data" / "audit" / "audit.jsonl")
    return json.dumps(w.records(), ensure_ascii=False) + (audit.read_text(encoding="utf-8") if audit.exists() else "")


# ---------------------------------------------------------------- 設計書と IP が合っているか


def test_the_design_ip_request_searches_and_the_value_reaches_every_part_and_the_report_has_source_and_command(worlds, cli_for):
    cli = cli_for()
    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    outcome = w.run(rag=rag_plan(cli))
    assert outcome.exit_code == 0
    brain = w.brain
    assert brain.parts().count("intake") == 2  # 検索して、同じ部品をやり直した
    first, second = brain.of("intake")
    assert not any(source.startswith("参考の資料（RAG）") for source in first)
    assert any(source.startswith("参考の資料（RAG）") for source in second)
    assert DESIGN_IP in outcome.purpose  # 資料の値が目的に入る
    assert sent_commands(w.device)[-1] == "ip -brief addr"
    for part in ("next_step", "report"):  # 検索で渡した資料は、以降の部品にも渡る（同じ箇所を何度も足さない）
        for prompt in prompts_of(w, part):
            assert has_reference(prompt), part
            assert len(references_of(prompt)) == len(set(references_of(prompt)))
    conclusion = outcome.report.conclusion
    assert SOURCE_A in conclusion and "ip -brief addr" in conclusion  # 出典と出力のコマンドが並ぶ
    # 1つの案件を検索し、箇所の区切りの名前は「参考の資料（RAG）：<案件>／<出典>」
    assert f"参考の資料（RAG）：{CASE}／{SOURCE_A}" in references_of(second_prompt(w))


def second_prompt(w) -> str:
    return prompts_of(w, "intake")[1]


def test_the_search_progress_and_the_records_say_what_was_searched_without_the_body(worlds, cli_for):
    cli = cli_for()
    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli))
    items = w.progress.of(pg.RagProgress)
    searched = [item for item in items if item.kind == pg.RAG_SEARCHED]
    assert len(searched) == 1 and searched[0].terms == SEARCH_WHY and searched[0].count == 3
    assert f"{CASE}／{SOURCE_A}" in searched[0].sources
    assert searched[0].line().startswith(f"資料を検索しました：{SEARCH_WHY}（3 件・")
    assert pg.section_of(searched[0]) == pg.SECTION_PROGRESS
    row = w.of("rag_searched")[0]
    assert row["phase"] == "intake" and row["number"] == 1 and row["terms"] == ["core-sw01", "IP アドレス"] and row["why"] == SEARCH_WHY
    assert row["count"] == 3 and row["mode"] == "masked"
    assert {(d["case"], d["source"]) for d in row["documents"]} >= {(CASE, SOURCE_A)}
    assert all(len(d["sha256"]) == 64 and d["chars"] > 0 for d in row["documents"])
    audit = [r for r in (json.loads(line) for line in (w.root / "data" / "audit" / "audit.jsonl").read_text(encoding="utf-8").splitlines())
             if r["kind"] == "rag_documents_found"]
    assert len(audit) == 1
    payload = audit[0]["payload"]
    assert payload["phase"] == "intake" and payload["mode"] == "masked" and payload["cases"] == [CASE] and len(payload["documents"]) == 3
    text = everything(w)
    for body in (*SECRETS, "PLAIN-BODY-0001", DESIGN_IP + " です"):
        assert body not in text  # 本文は作業記録にも監査ログにも書かない


def test_the_record_can_be_read_back_after_a_restart(worlds, cli_for):
    cli = cli_for()
    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    w.task.append("request_received", {"ask": "調べて", "device": "core1", "profile_id": "default", "profile": "偽"})
    w.task.append("rag_searched", {"phase": "intake", "number": 1, "terms": ["a"], "why": "b", "cases": [], "mode": "masked", "count": 0, "documents": []})
    unfinished = find_unfinished(w.root / "data")
    assert [item.task_id for item in unfinished] == [w.task.task_id] and unfinished[0].ask == "調べて"


# ---------------------------------------------------------------- 案件の結びつけ


def test_a_case_that_is_not_bound_is_never_searched_even_if_the_part_names_it(worlds, cli_for):
    cli = cli_for()

    def intake(prompt: str) -> dict:
        if not has_reference(prompt):
            return search_answer("core-sw01", case=CASE_B, cases=[CASE_B])  # 部品が結んでいない案件を書いても使わない
        return intake_then_purpose(prompt)

    w = worlds(brain=rag_brain(respond={"intake": intake}), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli, (CASE,)))
    queried = [request["params"] for request in requests_of(cli) if request["operation"] == "rag-query"]
    assert [params["case_id"] for params in queried] == [ID_A]
    assert all("OTHER-CUSTOMER-BODY" not in prompt for prompt in w.client.prompts)


def test_another_device_with_another_case_searches_only_that_case(worlds, cli_for):
    cli = cli_for()
    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli, (CASE_B,)))
    queried = [request["params"] for request in requests_of(cli) if request["operation"] == "rag-query"]
    assert [params["case_id"] for params in queried] == [ID_B] and all(params["allowed_cases"] == [ID_B] for params in queried)
    assert any("OTHER-CUSTOMER-BODY" in prompt for prompt in w.client.prompts)
    assert all(DESIGN_IP not in prompt.split("参考の資料")[-1] for prompt in w.client.prompts[:0])


def test_with_an_id_capable_partspilot_both_case_id_and_allowed_cases_are_passed(worlds, cli_for):
    cli = cli_for()
    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli, (ID_A, CASE_B)))  # 識別子で結んだ案件と、名前で結んだ案件（名前は一覧で識別子に当てる。設定の値は書き換えない）
    queries = [request["params"] for request in requests_of(cli) if request["operation"] == "rag-query"]
    assert [params["case_id"] for params in queries] == [ID_A, ID_B]
    assert all(params["allowed_cases"] == [ID_A, ID_B] and "case" not in params for params in queries)  # 結んでいない案件は allowed_cases に入らない
    assert all(params["text"] == ["core-sw01", "IP アドレス"] and params["limit"] == 8 for params in queries)


def test_with_an_old_partspilot_without_features_the_name_is_passed(worlds, cli_for):
    cli = cli_for(scenario(ids=False))
    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    outcome = w.run(rag=rag_plan(cli, (CASE,)))
    assert outcome.exit_code == 0
    queries = [request["params"] for request in requests_of(cli) if request["operation"] == "rag-query"]
    assert [params["case"] for params in queries] == [CASE] and all("case_id" not in params and "allowed_cases" not in params for params in queries)


def test_the_hits_are_taken_one_from_each_case_in_turn_up_to_eight(worlds, cli_for):
    many_a = [hit_row("a.xlsx", f"A の資料 {n}", sheet="S", range_=f"A{n}:A{n}") for n in range(1, 9)]
    many_b = [hit_row("b.xlsx", f"B の資料 {n}", sheet="S", range_=f"A{n}:A{n}") for n in range(1, 9)]
    cli = cli_for(scenario(hits={CASE: many_a, CASE_B: many_b}))
    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli, (CASE, CASE_B)))
    names = [source for source in references_of(second_prompt(w))]
    assert len(names) == 8
    assert [name.split("／")[0] for name in names] == [f"参考の資料（RAG）：{CASE}", f"参考の資料（RAG）：{CASE_B}"] * 4  # 案件を順に回って1件ずつ


def test_the_same_hit_is_not_given_twice_on_a_second_search(worlds, cli_for):
    cli = cli_for()
    asked = {"n": 0}

    def intake(prompt: str) -> dict:
        asked["n"] += 1
        if asked["n"] <= 2:
            return search_answer("core-sw01")  # 同じ言葉で2回検索する
        return intake_then_purpose(prompt)

    w = worlds(brain=rag_brain(respond={"intake": intake}), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli))
    assert len(references_of(prompts_of(w, "intake")[-1])) == 3  # 2回目は全部すでに渡した箇所なので、増えない
    assert [row["count"] for row in w.of("rag_searched")] == [3, 0]


# ---------------------------------------------------------------- 検索の口が無いとき


def no_search_field(w) -> bool:
    return all('"search"' not in prompt for prompt in w.client.prompts)


def test_without_a_plan_the_parts_have_no_search_field(worlds):
    w = worlds(brain=Brain(), scripts=SCRIPTS)
    assert w.run().exit_code == 0
    assert no_search_field(w) and not w.of("rag_searched")


def test_without_bound_cases_the_parts_have_no_search_field_and_nothing_is_said(worlds, cli_for):
    cli = cli_for()
    w = worlds(brain=Brain(), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli, ()))
    assert no_search_field(w) and w.progress.of(pg.RagProgress) == [] and requests_of(cli) == []


def test_when_the_cli_is_missing_the_parts_have_no_search_field_and_the_code_writes_the_unverified_point(worlds, tmp_path):
    missing = tmp_path / "no-such-cli"
    w = worlds(brain=Brain(), scripts=SCRIPTS)
    outcome = w.run(rag=rag_plan(missing))
    assert no_search_field(w)
    notes = [item.line() for item in w.progress.of(pg.RagProgress)]
    assert any(line.startswith("資料の検索は使えません：") for line in notes)
    unknowns = "\n".join(outcome.report.unknowns)
    assert "資料で確かめられなかった点：資料の検索は使えません：" in unknowns


def test_when_the_rag_operations_are_missing_the_parts_have_no_search_field_and_the_code_writes_the_unverified_point(worlds, cli_for):
    cli = cli_for(scenario(operations=["rag-status"]))
    w = worlds(brain=Brain(), scripts=SCRIPTS)
    outcome = w.run(rag=rag_plan(cli))
    assert no_search_field(w) and requests_of(cli) == []
    assert "資料で確かめられなかった点：資料の検索は使えません：" in "\n".join(outcome.report.unknowns)


def test_the_instructions_say_what_to_write_in_the_report_when_it_cannot_search(worlds):
    w = worlds(brain=Brain(), scripts=SCRIPTS)
    w.run()
    report_prompt = prompts_of(w, "report")[0]
    assert "資料で確かめられなかった点" in report_prompt  # 指示文の決まり


def test_when_the_llm_writes_the_unverified_point_it_appears_in_the_report(worlds):
    """案件が無い・チェックがオフのときは、偽の LLM の答えに書かせる（コードは書かない）。"""
    point = "資料で確かめられなかった点：設計書の IP アドレス"

    def report(prompt: str) -> dict:
        answer = json.loads(Brain()(prompt))  # 今の偽の報告に、確かめられなかった点を足す
        answer["unknowns"].append(point)
        return answer

    w = worlds(brain=Brain(respond={"report": report}), scripts=SCRIPTS)
    outcome = w.run()
    assert point in outcome.report.unknowns


def test_the_part_cannot_search_without_a_plan_even_if_the_llm_insists(worlds):
    w = worlds(brain=Brain(respond={"intake": lambda prompt: search_answer("x")}), scripts=SCRIPTS)
    outcome = w.run()  # 検索の欄が無い型に、検索だけ返しても、目的も条件も無い答えは使えない
    assert outcome.exit_code != 0 and not w.of("rag_searched")


# ---------------------------------------------------------------- 回数・決まりに外れた検索


def test_the_fourth_search_is_not_made_and_the_report_says_so(worlds, cli_for):
    cli = cli_for()
    shapes: list[bool] = []

    def intake(prompt: str) -> dict:
        can = '"search"' in prompt
        shapes.append(can)
        if can:
            return search_answer("core-sw01", why=f"{len(shapes)}回目の検索 enable secret 5 $1$abcd$fakehashfakehashfake")
        return plain_purpose()  # 検索の口が無くなったら、目的を返す

    w = worlds(brain=rag_brain(respond={"intake": intake}), scripts=SCRIPTS)
    outcome = w.run(rag=rag_plan(cli))
    queries = [request for request in requests_of(cli) if request["operation"] == "rag-query"]
    assert len(queries) == MAX_SEARCHES  # 検索は3回まで
    assert shapes == [True, True, True, True, False]  # 4回目の頼みの後は、検索の欄が無い型で呼ぶ
    skipped = w.of("rag_search_skipped")
    assert len(skipped) == 1 and skipped[0]["reason"] == "limit"
    unknowns = "\n".join(outcome.report.unknowns)
    assert "資料で確かめられなかった点：検索の回数（3回）を超えました。AI が探そうとしたこと：" in unknowns and "4回目の検索" in unknowns
    assert "$1$abcd$fakehashfakehashfake" not in unknowns  # 理由に伏せ字がかかっている


def test_a_search_that_breaks_the_rules_is_dropped_and_the_part_is_called_again_without_the_field(worlds, cli_for):
    cli = cli_for()
    shapes: list[bool] = []

    def intake(prompt: str) -> dict:
        can = '"search"' in prompt
        shapes.append(can)
        if can and len(shapes) == 1:
            return search_answer("あ", "い", "う", "え", "お", "か")  # 6個：決まりに外れる
        return plain_purpose()

    w = worlds(brain=rag_brain(respond={"intake": intake}), scripts=SCRIPTS)
    outcome = w.run(rag=rag_plan(cli))
    assert shapes[:2] == [True, False]  # その1回だけ、検索の口を見せずにやり直す
    assert requests_of(cli) == [] or all(request["operation"] != "rag-query" for request in requests_of(cli))
    assert w.of("rag_search_skipped")[0]["reason"] == "invalid"
    assert "資料で確かめられなかった点：AI の検索が決まり" in "\n".join(outcome.report.unknowns)


# ---------------------------------------------------------------- 原文か伏せるか


class Local:
    """プロファイルが「機密情報を送付可能な LLM」か。呼ばれた id を残す。"""

    def __init__(self, value: bool = True) -> None:
        self.value = value
        self.asked: list[str] = []

    def __call__(self, profile_id: str) -> bool:
        self.asked.append(profile_id)
        return self.value


def contains_secret(prompt: str) -> bool:
    return any(secret in prompt for secret in SECRETS)


def test_when_every_destination_is_a_confidential_ok_llm_the_original_text_is_given(worlds, cli_for):
    cli = cli_for()
    local = Local(True)
    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli, local=local))
    assert contains_secret(second_prompt(w)) and "［伏せた：秘密の印］" not in second_prompt(w)
    assert w.of("rag_searched")[0]["mode"] == "raw"
    audit = w.root / "data" / "audit" / "audit.jsonl"
    assert '"mode":"raw"' in audit.read_text(encoding="utf-8").replace(" ", "")
    assert set(local.asked) == {FAKE_PROFILE_ID}  # 作業で使う送り先だけを数える（フォルダが許す別のプロファイルは数えない）
    for part in ("next_step", "report"):
        assert all(contains_secret(prompt) for prompt in prompts_of(w, part))
    for secret in SECRETS:
        assert secret not in json.dumps(w.records(), ensure_ascii=False)  # 作業記録には本文を書かない（原文でも）


@pytest.mark.parametrize("allowed", [(FAKE_PROFILE_ID, EXTERNAL_ID), (EXTERNAL_ID, FAKE_PROFILE_ID), "all"])
def test_a_folder_that_also_permits_another_external_profile_still_gives_the_original_text_if_the_work_does_not_use_it(worlds, cli_for, allowed):
    """決定者の答え（A）：数えるのは、作業で使う3つの送り先だけ。フォルダが別の外部のプロファイルを許していても、使わなければ原文のまま。
    （フォルダが許す全プロファイルで数える作りなら、ここで伏せることになる）"""
    cli = cli_for()
    local = Local(True)
    w = worlds(brain=rag_brain(), scripts=SCRIPTS, allowed_profiles=allowed)

    def is_local(profile_id: str) -> bool:
        local.asked.append(profile_id)
        return profile_id == FAKE_PROFILE_ID  # 別のプロファイル（外部の別のプロファイル）は外部。偽の LLM だけが「機密情報を送付可能な LLM」

    outcome = w.run(rag=rag_plan(cli, local=is_local))
    assert outcome.exit_code == 0
    assert contains_secret(second_prompt(w))  # 原文が届く
    for part in ("next_step", "report"):
        assert all(contains_secret(prompt) for prompt in prompts_of(w, part))
    assert w.of("rag_searched")[0]["mode"] == "raw"
    assert set(local.asked) == {FAKE_PROFILE_ID}  # 許されているだけの別のプロファイルは、問い合わせない


def test_when_the_work_itself_uses_an_external_profile_the_text_is_masked_even_if_the_folder_permits_a_local_one(worlds, cli_for):
    """逆：作業で使う送り先が外部なら、フォルダが機密情報を送付可能な LLM も許していても、伏せる。"""
    cli = cli_for()
    w = worlds(brain=rag_brain(), scripts=SCRIPTS, allowed_profiles=(FAKE_PROFILE_ID, LOCAL_ID))
    w.run(rag=rag_plan(cli, local=lambda profile_id: profile_id == LOCAL_ID))
    assert all(not contains_secret(prompt) for prompt in w.client.prompts)
    assert w.of("rag_searched")[0]["mode"] == "masked"


def test_when_any_destination_is_external_the_secret_cells_and_secret_words_are_masked(worlds, cli_for):
    cli = cli_for()
    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli, local=Local(False)))
    for prompt in w.client.prompts:
        assert not contains_secret(prompt)
    refs = references_of(second_prompt(w))
    joined = "\n".join(refs.values())
    assert "［伏せた：秘密の印］" in joined and "［秘密の可能性］" in joined  # 印のセルと印の付いた値は、伏せ字に置き換わっている


def test_the_cli_entrance_always_masks(worlds, cli_for):
    cli = cli_for()
    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli, local=None, entrance=ENTRANCE_CLI))
    assert all(not contains_secret(prompt) for prompt in w.client.prompts)
    assert w.of("rag_searched")[0]["mode"] == "masked"


def test_when_an_external_model_joins_midway_the_later_calls_mask(worlds, cli_for):
    cli = cli_for()
    local = Local(True)
    calls = {"n": 0}

    def intake(prompt: str) -> dict:
        calls["n"] += 1
        answer = intake_then_purpose(prompt)
        if has_reference(prompt):
            local.value = False  # 資料を渡した後で、外部のモデルが混じった
        return answer

    w = worlds(brain=rag_brain(respond={"intake": intake}), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli, local=local))
    assert contains_secret(second_prompt(w))  # その時点の呼び出しは、送り先が全部 OK だったので原文
    for part in ("next_step", "report"):
        assert prompts_of(w, part) and all(not contains_secret(prompt) for prompt in prompts_of(w, part))  # そこから先は伏せる


def test_a_raw_block_is_never_sent_to_a_destination_that_is_not_confidential_ok(worlds, cli_for):
    """送る直前の確かめ：数えたあとに送り先が外部に変わっても、原文の区切りは送らない。"""
    cli = cli_for()
    seen = {"n": 0}

    def flip_at_the_last_check(profile_id: str) -> bool:
        seen["n"] += 1
        return seen["n"] <= 6  # 見つけたときと、部品の入力を作るときの数え方（3つの送り先 × 2）は OK、送る直前の確かめでは外部

    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli, local=flip_at_the_last_check))
    assert all(not contains_secret(prompt) for prompt in w.client.prompts)
    assert w.of("rag_blocked")[0]["reason"] == "destination_not_local"


# ---------------------------------------------------------------- 誤りは作業を止めない


def run_with_errors(worlds, cli_for, data: dict, cases=(CASE,)):
    cli = cli_for(data)
    w = worlds(brain=rag_brain(respond={"intake": lambda prompt: intake_then_purpose(prompt + (REFERENCE_A if "scenario-ok" in prompt else ""))}), scripts=SCRIPTS)
    return w, cli, w.run(rag=rag_plan(cli, cases, list_timeout=0.6))


def finishing_intake(prompt: str) -> dict:
    """検索したら（結果が空でも）次へ進む偽の依頼の整理。"""
    if '"search"' in prompt:
        return search_answer("core-sw01")
    return {"purpose": "IP を比べる", "conditions": ["IP が比べられている"], "kind": "investigate", "questions": [], "search": None}


@pytest.mark.parametrize(
    ("data", "expect"),
    [
        (scenario(mode={"rag-query": "hang"}), "時間切れでした"),
        (scenario(mode={"rag-query": "bad_json"}), "結果を読み取れませんでした"),
        (scenario(mode={"rag-query": "big_stdout"}), "結果が大きすぎました"),
        (scenario(mode={"rag-query": "error:input_not_found"}), "PartsPilot に見つかりません"),
        (scenario(mode={"rag-query": "error:index_not_found"}), "未索引です"),
        (scenario(mode={"rag-query": "error:case_not_allowed"}), "結んだ案件に入っていないため"),
        (scenario(mode={"rag-query": "error:case_id_duplicate"}), "同じ識別子の案件が複数あります"),
    ],
)
def test_a_search_error_does_not_stop_the_work_and_is_shown_in_the_progress_and_the_report(worlds, cli_for, data, expect):
    cli = cli_for(data)
    w = worlds(brain=rag_brain(respond={"intake": finishing_intake}), scripts=SCRIPTS)
    outcome = w.run(rag=rag_plan(cli, list_timeout=0.6))
    assert outcome.report is not None  # 作業は止まらない
    lines = [item.line() for item in w.progress.of(pg.RagProgress)]
    assert any(expect in line and CASE in line for line in lines), lines
    assert any(expect in text for text in outcome.report.unknowns)
    assert w.of("rag_searched")[0]["count"] == 0


def test_a_stale_index_is_used_and_shown_in_the_progress(worlds, cli_for):
    cli = cli_for(scenario(stale_cases=[CASE]))
    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    outcome = w.run(rag=rag_plan(cli))
    assert outcome.exit_code == 0 and w.of("rag_searched")[0]["count"] == 3  # 結果は使う
    assert any(f"{CASE}：索引が古い可能性があります" in item.line() for item in w.progress.of(pg.RagProgress))


def test_a_bound_case_missing_from_the_list_or_unindexed_or_duplicated_is_not_used(worlds, cli_for):
    data = scenario()
    data["cases"].append({"case": "架空案件C", "indexed": False, "case_id": "c" * 32})
    data["cases"].append({"case": "架空案件D", "indexed": True, "case_id": "d" * 32, "warnings": ["case_id_duplicate"]})
    data["cases"].append({"case": "架空案件E", "indexed": True, "case_id": None})
    cli = cli_for(data)
    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli, (CASE, "架空案件C", "架空案件D", "架空案件E", "消えた案件")))
    lines = "\n".join(item.line() for item in w.progress.of(pg.RagProgress))
    assert "消えた案件：PartsPilot の案件の一覧に見つかりません" in lines
    assert "架空案件C：未索引のため使いません" in lines
    assert "架空案件D：同じ識別子の案件が複数あるため使いません" in lines
    assert "架空案件E：識別子がまだありません" in lines
    queries = [request["params"] for request in requests_of(cli) if request["operation"] == "rag-query"]
    assert [params["case_id"] for params in queries] == [ID_A]
    assert queries[0]["allowed_cases"] == [ID_A, "c" * 32]  # 識別子の無い・重なったものは入れない。結んだ識別子は入る


def test_when_the_case_list_cannot_be_read_the_parts_have_no_search_field_and_it_is_said(worlds, cli_for):
    cli = cli_for(scenario(mode={"rag-status": "hang"}))
    w = worlds(brain=Brain(), scripts=SCRIPTS)
    w.run(rag=RagPlan("core1", (CASE,), fast_service(cli, list_timeout=0.3), None, ENTRANCE_GUI))
    assert no_search_field(w)
    assert any("案件の一覧を読めませんでした" in item.line() for item in w.progress.of(pg.RagProgress))


def test_broken_and_too_long_hits_are_not_given(worlds, cli_for):
    too_long = hit_row("big.xlsx", "あ" * 8_001, sheet="S", range_="A1:A1")
    cli = cli_for(scenario(hits={CASE: [hit_row("a.xlsx", BROKEN_TABLE, sheet="S"), too_long, IP_HIT]}))
    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli))
    refs = references_of(second_prompt(w))
    assert len(refs) == 1 and "あ" * 100 not in "".join(refs.values())


def test_the_total_length_of_the_given_hits_is_limited_to_24000_characters(worlds, cli_for):
    big = [hit_row(f"f{n}.xlsx", f"{'い' * 7_900}{n}", sheet="S", range_=f"A{n}:A{n}") for n in range(1, 8)]
    cli = cli_for(scenario(hits={CASE: big}))
    w = worlds(brain=rag_brain(), scripts=SCRIPTS, per_task=1_000_000)
    outcome = w.run(rag=rag_plan(cli))
    assert len(references_of(second_prompt(w))) == 3  # 1つの作業で渡すのは合計 24,000 文字まで（7,900 文字の箇所は3件）
    assert w.of("rag_searched")[0]["count"] == 3 and outcome.report is not None


# ---------------------------------------------------------------- 中止


def test_a_stop_during_the_search_stops_the_child_and_ends_with_130_and_nothing_is_given(worlds, cli_for):
    cli = cli_for(scenario(mode={"rag-query": "sleep_until_stdin_closed"}))
    stop = threading.Event()
    timer = threading.Timer(0.5, stop.set)
    w = worlds(brain=rag_brain(), scripts=SCRIPTS)
    timer.start()
    try:
        outcome = w.run(rag=rag_plan(cli), should_stop=stop.is_set)
    finally:
        timer.cancel()
    assert outcome.exit_code == 130 and not w.of("rag_searched")
    assert len(prompts_of(w, "intake")) == 1  # 何も渡さずに終えた
    from tests.fixtures.partspilot_rag.fake_cli import pid_of  # noqa: PLC0415
    import os  # noqa: PLC0415
    import time  # noqa: PLC0415

    pid = pid_of(cli)
    assert pid is not None
    deadline = time.time() + 3
    alive = True
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            alive = False
            break
        time.sleep(0.05)
    assert not alive  # 子プロセスが残らない


def test_the_search_words_are_sent_to_partspilot_as_they_are_but_masked_in_the_records_progress_and_audit(worlds, cli_for):
    cli = cli_for()
    secret_term = "enable secret 5 $1$abcd$fakehashfakehashfake"

    def intake(prompt: str) -> dict:
        if not has_reference(prompt):
            return search_answer("core-sw01", secret_term, why=f"設定の値 {secret_term} を探す")
        return intake_then_purpose(prompt)

    w = worlds(brain=rag_brain(respond={"intake": intake}), scripts=SCRIPTS)
    w.run(rag=rag_plan(cli))
    sent = [request["params"]["text"] for request in requests_of(cli) if request["operation"] == "rag-query"]
    assert sent == [["core-sw01", secret_term]]  # PC の中の子プロセスへは、伏せずに渡す（LLM は使わない）
    assert "$1$abcd$fakehashfakehashfake" not in everything(w)  # 作業記録・監査ログには、伏せ字をかけて書く
    shown = " ".join(item.line() for item in w.progress.of(pg.RagProgress))
    assert "$1$abcd$fakehashfakehashfake" not in shown
