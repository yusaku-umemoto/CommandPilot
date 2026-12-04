"""``logs investigate`` の出力を書き出す。表と JSON の形だけを持ち、確かめる処理は持たない。

出す文字には、出す直前に伏せ字を当てる（ADR-0006 決定5）。LLM の答えに秘密の形の文が入っていても、そのままは出さない。
例外は dry-run の「送る中身」（prompt）：関所が、実際に送る文と同じ処理で伏せ字を当てた後のものなので、もう一度は当てない
（二度当てると「送る中身」そのものではなくなる）。

--json の形（ADR-0006 の仮の形）::

    {"schema_version":"1","exit_code":0,"result":{報告}}

報告（result）の欄：conclusion（結論）・evidence（根拠。file・line_start・line_end・statement）・criteria_results
（完了の条件ごとの結果。id・text・satisfied）・unknowns（わからなかったこと）・next_steps（次に人がすること）・task_id（作業の ID）。
確かめやすくするため、report_made_by（llm か code）・stopped_by_limit（上限で止めたか）・warnings（ログを読んだときの警告）を足す。
終了コード 1・2 のときは result が null で、error（reason と message）が付く。
dry-run のときは result に dry_run・profile・previews（部品ごとの送る中身）・unread_segments・excluded_segments（秘密ファイルを読むコマンドの出力。送らない）・oversized_segments（大きすぎて読まない区切り。送らない）・example_note・warnings が入る。

標準エラー（知らせ）：ログを読んだときの警告・上限の知らせ・料金を数えない接続の知らせ・失敗の理由。
"""

from __future__ import annotations

import json
from typing import Any

from commandpilot.cli import render_part
from commandpilot.cli.render import llm_limit_text
from commandpilot.cli.render_ai_question import question_json, waiting_lines
from commandpilot.flows import logs_investigate as flow
from commandpilot.flows.logs_investigate import (
    DryRunInfo,
    InvestigateOutcome,
    PreviewItem,
    Report,
    SegmentRange,
)
from commandpilot.llm.gateway import ProfileInfo
from commandpilot.safety.masking import mask_text

SCHEMA_VERSION = "1"

_REASONS = {
    flow.REASON_INTAKE_FAILED: "依頼の整理が使える答えになりませんでした（報告は出していません）",
    flow.REASON_NO_SEGMENT_READ: "読めた区切りが1つもありません（報告は出していません）",
    flow.REASON_TASK_RECORD: "作業記録を書けませんでした（報告は出していません）",
    flow.REASON_PART_ERROR: "部品を使えません",
    flow.REASON_LIMIT: "上限に来たので、途中までで終えました",
    flow.REASON_REPORT_FAILED: "報告の作成に失敗したので、コードが調査メモから報告を作りました",
    flow.REASON_INCOMPLETE: "一部が未実施のまま終わりました",
    flow.REASON_AI_QUESTION: "AI の質問に答えを得られなかったので、ログを読まずに止めました",
}
# 詳しい文（detail）がそのまま理由の説明になるもの
_DETAIL_IS_MESSAGE = frozenset(
    {
        flow.REASON_DEVICE_UNSUPPORTED,
        flow.REASON_BAD_ASK,
        flow.REASON_NEEDS_CONFIRM,
        flow.REASON_LOG_ERROR,
        flow.REASON_NO_SEGMENTS,
        flow.REASON_SEGMENTS_TOO_LARGE,
    }
)


def _mask(text: str) -> str:
    return mask_text(text, ()).text


def _mask_or_none(text: str | None) -> str | None:
    """文字なら伏せ字を当てる。None（未設定）はそのまま。"""
    return None if text is None else _mask(text)


def _dump(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def error_message(outcome: InvestigateOutcome) -> str:
    """終了コード 1・2 の理由の文（伏せ字の前）。"""
    if outcome.reason in _DETAIL_IS_MESSAGE and outcome.detail:
        return outcome.detail
    base = _REASONS.get(outcome.reason) or render_part.reason_text(outcome.reason)
    if outcome.detail and outcome.detail != outcome.reason:
        return f"{base}（{outcome.detail}）"
    return base


def _profile_json(profile: ProfileInfo | None) -> dict[str, Any] | None:
    if profile is None:
        return None
    return {
        "id": _mask_or_none(profile.id),
        "name": _mask_or_none(profile.name),
        "api_format": _mask_or_none(profile.api_format),
        "model": _mask_or_none(profile.model),  # モデルが未設定（空）のときは None のまま
    }


def _range_json(item: SegmentRange) -> dict[str, Any]:
    return {"file": _mask(item.file), "line_start": item.line_start, "line_end": item.line_end, "segments": item.count}


# --- 報告 ---


def _report_json(report: Report) -> dict[str, Any]:
    return {
        "conclusion": _mask(report.conclusion),
        "evidence": [
            {
                "file": _mask(item.file),
                "line_start": item.line_start,
                "line_end": item.line_end,
                "statement": _mask(item.statement),
            }
            for item in report.evidence
        ],
        "criteria_results": [
            {"id": item.id, "text": _mask(item.text), "satisfied": item.satisfied} for item in report.criteria_results
        ],
        "unknowns": [_mask(text) for text in report.unknowns],
        "next_steps": [_mask(text) for text in report.next_steps],
        "task_id": report.task_id,
        "report_made_by": report.made_by,
        "stopped_by_limit": report.stopped_by_limit,
        "warnings": [_mask(text) for text in report.warnings],
    }


def _questions_json(outcome: InvestigateOutcome) -> dict[str, Any]:
    """答えを待っていた AI の問い（REQ-73。あるときだけ。伏せ字を当てる。人が読むための情報で、答える口ではない）。"""
    if not outcome.ai_questions:
        return {}
    return {"ai_questions": question_json(outcome.ai_questions, _mask)}


def _preview_json(item: PreviewItem) -> dict[str, Any]:
    return {
        "part": item.part,
        "title": item.title,
        "sample": item.sample,
        "sample_mark": flow.SAMPLE_MARK if item.sample else None,
        "segment": None if item.segment is None else _range_json(item.segment),
        "prompt": item.prompt,  # 関所が伏せ字を当てた後の、送る文そのもの
        "reply_schema": item.reply_schema,
        "example_included": item.example_included,
        "truncated_data": [{"source": source, "omitted_lines": lines} for source, lines in item.truncated_data],
        "note": item.note,
    }


def _dry_run_json(info: DryRunInfo, outcome: InvestigateOutcome) -> dict[str, Any]:
    return {
        "dry_run": True,
        "profile": _profile_json(outcome.profile),
        "previews": [_preview_json(item) for item in info.items],
        "unread_segments": [_range_json(item) for item in info.unread],
        "excluded_segments": [_range_json(item) for item in info.excluded],  # 秘密ファイルを読むコマンドの出力（送らない）
        "oversized_segments": [_range_json(item) for item in info.oversized],  # 大きすぎて読まない区切り（送らない）
        "example_note": info.example_note,
        "warnings": [_mask(text) for text in outcome.warnings],
    }


def render_json(outcome: InvestigateOutcome) -> str:
    data: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "exit_code": outcome.exit_code}
    if outcome.dry_run is not None:
        data["result"] = _dry_run_json(outcome.dry_run, outcome)
    elif outcome.report is not None:
        data["result"] = {**_report_json(outcome.report), **_questions_json(outcome)}
    else:
        data["result"] = None
        data["error"] = {"reason": outcome.reason, "message": _mask(error_message(outcome)), **_questions_json(outcome)}
    return _dump(data)


def render_human(outcome: InvestigateOutcome) -> str:
    """標準出力の文。報告も dry-run も無いとき（終了コード 1・2）は空（理由は標準エラーに出す）。"""
    if outcome.dry_run is not None:
        return _render_dry_run(outcome.dry_run, outcome)
    if outcome.report is None:
        return ""
    return _render_report(outcome.report)


def _render_report(report: Report) -> str:
    lines: list[str] = []
    if report.stopped_by_limit:
        lines.append("※ 上限で止めたため、途中までの報告です")
    elif report.made_by == "code":
        lines.append("※ 報告の作成に失敗したため、LLM を使わずに調査メモから作った報告です")
    lines += ["【結論】", _mask(report.conclusion), ""]
    lines.append("【根拠】")
    if report.evidence:
        for item in report.evidence:
            where = flow.range_text(SegmentRange(item.file, item.line_start, item.line_end))
            lines.append(f"- {_mask(where)}：{_mask(item.statement)}")
    else:
        lines.append("（なし）")
    lines += ["", "【完了の条件】"]
    if report.criteria_results:
        for item in report.criteria_results:
            mark = "満たした" if item.satisfied else "満たしていない"
            lines.append(f"- {item.id} {_mask(item.text)}：{mark}")
    else:
        lines.append("（なし）")
    lines += ["", "【わからなかったこと】"]
    lines += [f"- {_mask(text)}" for text in report.unknowns] or ["（なし）"]
    lines += ["", "【次に人がすること】"]
    lines += [f"- {_mask(text)}" for text in report.next_steps] or ["（なし）"]
    lines += ["", f"作業の ID：{report.task_id}"]
    return "\n".join(lines)


def _render_dry_run(info: DryRunInfo, outcome: InvestigateOutcome) -> str:
    lines = ["送信：しない（--dry-run）。伏せ字を当てた後に LLM へ送る中身を、部品ごとに出します"]
    if outcome.profile is not None:
        lines.append(f"プロファイル：{_mask(outcome.profile.name)}（{_mask(outcome.profile.id)}）・{_mask(outcome.profile.api_format)}")
    if info.excluded:
        lines.append(
            f"送らない区切り（秘密ファイルを読むコマンドの出力）：{_mask('、'.join(flow.range_text(i) for i in info.excluded))}"
        )
    if info.oversized:
        lines.append(
            "大きすぎて読まない区切り（1つで100万文字を超えるもの。送らない）："
            + _mask("、".join(flow.range_text(i) + f"（{i.count}個）" for i in info.oversized))
        )
    if info.example_note:
        lines.append(f"注：{info.example_note}")
    if info.unread:
        lines.append(
            f"読まない区切り（上限 {flow.MAX_READ_SEGMENTS} 個を超えた分）：{_mask('、'.join(flow.range_text(i) + f'（{i.count}個）' for i in info.unread))}"
        )
    for item in info.items:
        lines.append("")
        title = f"■ {item.title}"
        if item.segment is not None:
            title += f"（{_mask(flow.range_text(item.segment))}）"
        lines.append(title)
        if item.sample:
            lines.append(f"（{flow.SAMPLE_MARK}）")
        if item.note:
            lines.append(item.note)
            continue
        extras = []
        if item.truncated_data:
            extras.append("切ったデータ：" + "、".join(f"{s}（{n:,}行省略）" for s, n in item.truncated_data))
        extras.append("例の追加：" + ("足した" if item.example_included else "足していない"))
        lines.extend(extras)
        lines.append("--- 送る文ここから ---")
        lines.append(item.prompt.rstrip("\n"))
        lines.append("--- 送る文ここまで ---")
    return "\n".join(lines)


# --- 標準エラー ---


def render_notice(outcome: InvestigateOutcome) -> str:
    """標準エラーに出す知らせ（伏せ字を当てた後）。"""
    lines: list[str] = [f"警告：{text}" for text in outcome.warnings]
    lines.extend(outcome.notices)
    if outcome.exit_code in (flow.EXIT_FAILED, flow.EXIT_REJECTED):
        lead = "送りませんでした" if outcome.exit_code == flow.EXIT_REJECTED else "報告を出さずに終えました"
        lines.append(f"{lead}：{error_message(outcome)}")
    if outcome.limit is not None:
        limit = outcome.limit
        lines.append(f"上限に来ました：{llm_limit_text(limit.limit, limit.value, limit.current)}")
    if outcome.report is not None:
        if outcome.report.stopped_by_limit:
            lines.append("上限で止めたため、ここまでの調査メモで報告を作りました（終了コード 3）")
        elif outcome.ai_questions:
            lines.append("AI の質問に答えを得られなかったため、ログを読まずに止めました（終了コード 3）")
        elif outcome.exit_code == flow.EXIT_NEEDS_HUMAN:
            lines.append("報告の作成に失敗したため、調査メモから報告を作りました（終了コード 3）")
        elif outcome.exit_code == flow.EXIT_INCOMPLETE:
            lines.append("一部が未実施のまま終わりました。「わからなかったこと」を確かめてください（終了コード 4）")
    if outcome.ai_questions:  # 答えを待っていた AI の問い（REQ-73。人が読むための情報）
        lines.extend(waiting_lines("before", outcome.ai_questions))
    if outcome.waited_seconds:
        lines.append(f"上限のため、合わせて {outcome.waited_seconds} 秒待ちました")
    return _mask("\n".join(lines))
