"""検索の手順 ``flows/rag_search.py`` の単体の試験（REQ-75。ADR-0039）：箇所の選び方・入力に収まらないときのやり直し・監査ログに書けないとき・時間の上限・
原文の判定の口。偽の呼び出し口（RagService の代わり）と偽の部品の呼び出しだけを使う。値はすべて架空。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace

from commandpilot.flows import progress as pg
from commandpilot.flows.rag_search import (
    MAX_HITS_PER_SEARCH,
    MAX_TOTAL_CHARS,
    MAX_TOTAL_HITS,
    RagPlan,
    RagSearcher,
    make_local_check,
)
from commandpilot.llm.gateway import NotSent, reasons
from commandpilot.parts.rag_search import SearchRequest
from commandpilot.parts.runtime import STOP_NOT_SENT, PartDone, PartHalted
from commandpilot.pilot_call import rag as rag_module
from commandpilot.pilot_call.rag import CaseList, CaseRow, QueryResult, RagError
from tests.pilot_call.rag_support import make_hit

ID_A, ID_B = "a" * 32, "b" * 32


@dataclass
class FakeService:
    rows: tuple[CaseRow, ...] = (CaseRow("案件A", True, False, False, ID_A), CaseRow("案件B", True, False, False, ID_B))
    hits: dict[str, list] = field(default_factory=dict)
    ids: bool = True
    errors: dict[str, str] = field(default_factory=dict)
    calls: list[tuple] = field(default_factory=list)
    cancelled: bool = False

    def supports_case_id(self) -> bool:
        return self.ids

    def cases(self, timeout=None) -> CaseList:
        return CaseList(self.rows, 0)

    def query(self, case, terms, *, case_id=None, allowed_cases=None):  # noqa: ANN001, ANN201
        self.calls.append((case, tuple(terms), case_id, tuple(allowed_cases or ())))
        if case in self.errors:
            raise RagError(self.errors[case])
        return QueryResult(tuple(self.hits.get(case, [])), False)

    def cancel(self) -> None:
        self.cancelled = True


class Audit:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.rows: list[tuple] = []

    def record(self, kind, **fields):  # noqa: ANN001, ANN201
        if self.fail:
            raise OSError("書けない")
        self.rows.append((kind, fields))


def make_searcher(service: FakeService, cases=("案件A",), *, audit=None, raw=False, clock=None, stop=lambda: False) -> tuple[RagSearcher, list]:
    events: list = []
    plan = RagPlan("core1", tuple(cases), service, None)  # type: ignore[arg-type]
    searcher = RagSearcher(
        plan=plan, mask=lambda text: text, record=lambda event, **fields: events.append((event, fields)), notify=lambda item: events.append(("notify", item)),
        check_stop=lambda: None, stop_requested=stop, audit=audit if audit is not None else Audit(), task_id="T1", raw_now=lambda: raw,
        **({"clock": clock} if clock is not None else {}),
    )
    return searcher, events


def hit(case: str, n: int, size: int = 50):  # noqa: ANN201
    return make_hit(f"{'あ' * size}{n}", case=case, file=f"{case}-{n}.xlsx")


def done(**output) -> PartDone:
    base = {"search": None, "search_discarded": False}
    base.update(output)
    return PartDone(SimpleNamespace(**base), None)  # type: ignore[arg-type]


def too_long() -> PartHalted:
    return PartHalted(STOP_NOT_SENT, result=NotSent(reasons.TOO_LONG))


def request() -> SearchRequest:
    return SearchRequest(texts=["x"], why="理由")


def drive(searcher: RagSearcher, replies: Sequence, seen: list | None = None):  # noqa: ANN201
    """部品の答えを順に返す呼び出しで run を動かす。部品へ渡した（資料の数, 検索できるか）は seen に残る。"""
    queue = list(replies)

    def call(references, can_search):  # noqa: ANN001, ANN202
        if seen is not None:
            seen.append((len(references), can_search))
        return queue.pop(0)

    return searcher.run("intake", call)


# ---------------------------------------------------------------- 箇所の選び方


def test_the_picks_go_around_the_cases_taking_one_each_and_stop_at_eight():
    service = FakeService(hits={"案件A": [hit("案件A", n) for n in range(6)], "案件B": [hit("案件B", n) for n in range(6)]})
    searcher, events = make_searcher(service, ("案件A", "案件B"))
    seen: list = []
    drive(searcher, [done(search=request()), done()], seen)
    assert len(searcher.found) == MAX_HITS_PER_SEARCH == 8
    assert [item.material.case for item in searcher.found] == ["案件A", "案件B"] * 4
    assert seen == [(0, True), (8, True)]


def test_a_case_with_few_hits_gives_way_to_the_other():
    service = FakeService(hits={"案件A": [hit("案件A", 0)], "案件B": [hit("案件B", n) for n in range(9)]})
    searcher, _ = make_searcher(service, ("案件A", "案件B"))
    drive(searcher, [done(search=request()), done()])
    assert [item.material.case for item in searcher.found] == ["案件A"] + ["案件B"] * 7


def test_the_total_hits_are_limited_to_24_and_the_total_characters_to_24000():
    service = FakeService(hits={"案件A": [hit("案件A", n, 10) for n in range(8)]})
    searcher, _ = make_searcher(service)
    for round_ in range(3):
        service.hits["案件A"] = [hit("案件A", round_ * 10 + n, 10) for n in range(8)]
        drive(searcher, [done(search=request()), done()])
    assert len(searcher.found) == MAX_TOTAL_HITS == 24
    assert sum(item.chars for item in searcher.found) < MAX_TOTAL_CHARS
    big = FakeService(hits={"案件A": [hit("案件A", n, 7_900) for n in range(5)]})
    searcher, _ = make_searcher(big)
    drive(searcher, [done(search=request()), done()])
    assert len(searcher.found) == 3  # 7,900 文字の箇所は合計 24,000 文字に3件まで


def test_the_names_use_the_case_slash_source():
    service = FakeService(hits={"案件A": [hit("案件A", 0)]})
    searcher, _ = make_searcher(service)
    drive(searcher, [done(search=request()), done()])
    assert searcher.found[0].material.name == "案件A／案件A-0.xlsx"


# ---------------------------------------------------------------- 入力に収まらないとき


def test_when_the_gateway_says_too_long_the_references_are_dropped_once_and_the_part_is_called_again_without_them():
    service = FakeService(hits={"案件A": [hit("案件A", 0), hit("案件A", 1)]})
    searcher, events = make_searcher(service)
    seen: list = []
    result = drive(searcher, [done(search=request()), too_long(), done()], seen)
    assert isinstance(result, PartDone)
    assert seen == [(0, True), (2, True), (0, False)]  # 資料を載せたら収まらなかった → 資料を外し、検索の口も見せずにやり直す
    assert searcher.dropped and not searcher.can_search and searcher.references() == ()
    assert any("資料が LLM の入力に収まりませんでした" in text for text in searcher.unverified)
    assert [name for name, _ in events if name == "rag_references_dropped"]


def test_after_dropping_the_later_parts_get_no_references_and_no_search_field():
    service = FakeService(hits={"案件A": [hit("案件A", 0)]})
    searcher, _ = make_searcher(service)
    drive(searcher, [done(search=request()), too_long(), done()])
    seen: list = []
    drive(searcher, [done()], seen)
    assert seen == [(0, False)]


def test_a_too_long_without_references_is_returned_as_it_is():
    searcher, _ = make_searcher(FakeService())
    result = drive(searcher, [too_long()])
    assert isinstance(result, PartHalted) and result.reason == STOP_NOT_SENT


# ---------------------------------------------------------------- 監査ログ


def test_the_audit_record_is_written_before_the_hits_are_given_and_has_no_body():
    service = FakeService(hits={"案件A": [hit("案件A", 0)]})
    audit = Audit()
    searcher, _ = make_searcher(service, audit=audit)
    drive(searcher, [done(search=request()), done()])
    assert [row[0] for row in audit.rows] == ["rag_documents_found"]
    fields = audit.rows[0][1]
    assert fields["phase"] == "intake" and fields["number"] == 1 and fields["terms"] == ["x"] and fields["cases"] == ["案件A"] and fields["mode"] == "masked"
    assert fields["documents"][0]["case"] == "案件A" and len(fields["documents"][0]["sha256"]) == 64
    assert "あ" * 10 not in str(fields)


def test_when_the_audit_log_cannot_be_written_the_hits_are_not_given():
    service = FakeService(hits={"案件A": [hit("案件A", 0)]})
    searcher, events = make_searcher(service, audit=Audit(fail=True))
    seen: list = []
    drive(searcher, [done(search=request()), done()], seen)
    assert searcher.found == [] and seen == [(0, True), (0, True)]
    assert any("監査ログに書けなかった" in text for text in searcher.unverified)
    assert ("rag_blocked", {"phase": "intake", "reason": "audit_unwritable"}) in events
    assert [item for name, item in events if name == "notify" and getattr(item, "kind", "") == pg.RAG_SEARCHED][0].count == 0


# ---------------------------------------------------------------- 時間の上限・誤り


def test_after_sixty_seconds_the_remaining_cases_are_skipped_for_that_search():
    ticks = iter([0.0, 0.0, 61.0, 61.0, 61.0, 61.0, 61.0])
    service = FakeService(hits={"案件A": [hit("案件A", 0)], "案件B": [hit("案件B", 0)]})
    searcher, events = make_searcher(service, ("案件A", "案件B"), clock=lambda: next(ticks))
    drive(searcher, [done(search=request()), done()])
    assert [call[0] for call in service.calls] == ["案件A"]
    notes = [item.text for name, item in events if name == "notify" and item.kind == pg.RAG_NOTE]
    assert any("残りの案件は検索しませんでした" in text for text in notes)


def test_not_found_and_duplicate_cases_are_not_used_again_but_a_timeout_is_retried_next_time():
    service = FakeService(
        hits={"案件A": [hit("案件A", 0)]}, errors={"案件A": rag_module.CODE_TIMEOUT, "案件B": rag_module.CODE_INDEX_NOT_FOUND}
    )
    searcher, _ = make_searcher(service, ("案件A", "案件B"))
    drive(searcher, [done(search=request()), done(search=request()), done()])
    assert [call[0] for call in service.calls] == ["案件A", "案件B", "案件A"]  # 2回目は、未索引の案件B を使わない。時間切れの案件A は、また検索する


def test_the_state_without_a_plan_never_offers_the_search_and_does_nothing():
    searcher = RagSearcher(
        plan=None, mask=lambda text: text, record=lambda *a, **k: None, notify=lambda item: None, check_stop=lambda: None, stop_requested=lambda: False,
        audit=None, task_id="T", raw_now=lambda: False,
    )
    seen: list = []
    drive(searcher, [done()], seen)
    assert seen == [(0, False)] and searcher.unverified == []


# ---------------------------------------------------------------- 原文の判定の口


def test_the_local_check_reads_every_time_and_a_failure_is_masked():
    state = {"local": True}
    effective = SimpleNamespace(llm_local=lambda pid: state["local"] and pid == "p1")
    is_local = make_local_check(lambda: effective)
    assert is_local("p1") is True and is_local("p2") is False
    state["local"] = False
    assert is_local("p1") is False  # 呼ぶたびに読み直す
    assert make_local_check(lambda: None)("p1") is False

    def boom():  # noqa: ANN202
        raise RuntimeError("読めない")

    assert make_local_check(boom)("p1") is False


def test_the_mode_in_the_record_is_raw_only_when_every_destination_was_ok_at_the_time():
    service = FakeService(hits={"案件A": [hit("案件A", 0)]})
    audit = Audit()
    searcher, events = make_searcher(service, audit=audit, raw=True)
    drive(searcher, [done(search=request()), done()])
    assert audit.rows[0][1]["mode"] == "raw" and searcher.found[0].raw_ok is True
    row = [fields for name, fields in events if name == "rag_searched"][0]
    assert row["mode"] == "raw" and "あ" * 10 not in str(row)
    state = {"raw": True}
    searcher.raw_now = lambda: state["raw"]
    assert searcher.references()[0].raw is True
    state["raw"] = False
    assert searcher.references()[0].raw is False  # 外部が混じったら、その呼び出しから伏せる
    searcher.found[0].raw_ok = False
    state["raw"] = True
    assert searcher.references()[0].raw is False  # 見つけた時点で原文でなかった箇所は、あとから原文にならない
