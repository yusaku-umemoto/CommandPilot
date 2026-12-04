"""作業記録から報告を読み直す口（REQ-77。ADR-0022 の、記録から作る人向けの表示 ``task show`` が使う予定の口）。

「報告を出した」（report_issued）の行から、``Report`` を作り直す。足した欄（完了の条件ごとの文・根拠の ID・手順の番号・値の要点、未解明の点の文・次の対応・
根拠の行・書き出し・上限で止めたか）が無い古い記録は、足した欄を空として読む。根拠の事実の文・出元のコマンドは、無ければ「事実を足した」（memo_added）の行から補う。
読み直した ``Report`` は ``report_layout.build_layout`` に渡せば、元の報告と同じ並び・同じ文字になる。

読むだけで、記録は書き換えない（改ざん検知の鎖は触らない）。
"""

from __future__ import annotations

from typing import Any

from commandpilot.flows.investigate import CriterionResult, EvidenceItem, HopFact, Report
from commandpilot.tasks.record import TaskRecord

EVENT_REPORT: str = "report_issued"
EVENT_FACT: str = "memo_added"


def _strings(value: object) -> tuple[str, ...]:
    return tuple(item for item in value if isinstance(item, str)) if isinstance(value, list) else ()


def _numbers(value: object) -> tuple[int, ...]:
    return tuple(item for item in value if isinstance(item, int) and not isinstance(item, bool)) if isinstance(value, list) else ()


def _hops(value: object) -> tuple[HopFact, ...]:
    if not isinstance(value, list):
        return ()
    hops: list[HopFact] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        returned = str(item.get("returned", ""))
        hops.append(
            HopFact(
                str(item.get("source", "")), str(item.get("dest", "")), str(item.get("route", "")), str(item.get("route_text", "")),
                str(item.get("prompt_check", "")), "" if returned == "still_in" else returned,
            )
        )
    return tuple(hops)


def report_from_events(events: list[dict[str, Any]], task_id: str) -> Report | None:
    """作業記録の行の並びから、最後の「報告を出した」の行を読み直す。無ければ None。"""
    issued = next((event for event in reversed(events) if event.get("type") == EVENT_REPORT), None)
    if issued is None:
        return None
    facts = {
        str(event.get("fact_id")): event for event in events if event.get("type") == EVENT_FACT and isinstance(event.get("fact_id"), str)
    }
    criteria: list[CriterionResult] = []
    for item in issued.get("criteria_results") or []:
        if not isinstance(item, dict):
            continue
        criteria.append(
            CriterionResult(
                str(item.get("id", "")), str(item.get("text", "")), bool(item.get("satisfied")),
                fact_ids=_strings(item.get("fact_ids")), steps=_numbers(item.get("steps")), value=str(item.get("value", "")),
            )
        )
    evidence = _evidence(issued, facts)
    return Report(
        conclusion=str(issued.get("conclusion", "")),
        evidence=evidence,
        criteria_results=tuple(criteria),
        unknowns=_strings(issued.get("unknowns")),
        next_steps=_strings(issued.get("next_steps")),
        task_id=task_id,
        made_by=str(issued.get("made_by", "llm")),
        stopped_by_limit=bool(issued.get("stopped_by_limit", False)),
        intro=str(issued.get("intro", "")),
        is_change=bool(issued.get("is_change", bool(issued.get("intro")))),
        hops=_hops(issued.get("hops")),
    )


def _evidence(issued: dict[str, Any], facts: dict[str, dict[str, Any]]) -> tuple[EvidenceItem, ...]:
    rows = issued.get("evidence")
    if isinstance(rows, list):  # 新しい記録：根拠の行をそのまま読む
        return tuple(
            EvidenceItem(str(row.get("fact_id", "")), str(row.get("command", "")), str(row.get("statement", "")), _numbers(row.get("steps")))
            for row in rows
            if isinstance(row, dict)
        )
    items: list[EvidenceItem] = []  # 古い記録：根拠の ID だけ。文と出元のコマンドは「事実を足した」の行から補う
    for fact_id in _strings(issued.get("fact_ids")):
        fact = facts.get(fact_id, {})
        source = fact.get("source")
        command = str(source.get("command", "")) if isinstance(source, dict) else ""
        items.append(EvidenceItem(fact_id, command, str(fact.get("statement", ""))))
    return tuple(items)


def read_report(record: TaskRecord) -> Report | None:
    """作業記録から、報告を読み直す（記録が読めなければ ``TaskRecordError``）。"""
    return report_from_events(record.read(), record.task_id)


__all__ = ["read_report", "report_from_events"]
