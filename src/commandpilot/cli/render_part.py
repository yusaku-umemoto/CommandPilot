"""``part run`` / ``part eval`` / ``part list`` の出力を書き出す。表と JSON の形だけを持ち、確かめる処理は持たない。

JSON は ``llm check`` と同じく product・version・ok から始め、コマンドごとの欄を足す。

- run：sent・reason・part・profile・output・task_id・calls・input_tokens・output_tokens・cost_yen・lock_matches
  （上限・合わなかった欄・状態コードは、あるときだけ）
- run --dry-run：dry_run・prompt・reply_schema・example_included・truncated_data・example_note
- eval：llm（fake か profile）・repeat・cases・total（passed・failed・not_run）・task_id
- list：parts の一覧

キー・接続先・API のエラーの文・LLM の応答の全文は出さない。
"""

from __future__ import annotations

import json
from typing import Any

from commandpilot import PRODUCT_NAME, __version__
from commandpilot.cli.render import _dump, _pad, _width, llm_limit_text, llm_reason_text
from commandpilot.flows import part_tryout as flow
from commandpilot.flows.part_tryout import EvalOutcome, ListOutcome, PartRef, RunOutcome
from commandpilot.llm.gateway import ProfileInfo
from commandpilot.parts.runtime import STOP_BAD_NUMBER

_PART_REASONS = {
    flow.REASON_OK: "できました",
    flow.REASON_DRY_RUN: "送らずに、送る中身だけを出しました",
    flow.REASON_PART_ERROR: "部品を使えません",
    flow.REASON_BAD_INPUT: "入力を読めません（--input）",
    flow.REASON_NEEDS_CONFIRM: "送るには --profile と --confirm の両方が要ります（送りませんでした）",
    flow.REASON_BAD_CASES: "ケースに誤りがあります（何も流しませんでした）",
    flow.REASON_BAD_REPEAT: "--repeat の値が範囲外です",
    flow.REASON_TASK_RECORD: "作業記録を書けませんでした",
    flow.REASON_FAILED_CASES: "不合格のケースがあります",
    flow.REASON_INCOMPLETE: "上限に来たので、流せなかったケースがあります",
    STOP_BAD_NUMBER: "LLM の答えの番号が一覧にありません",
    "too_long": "切っても長さの上限を超えるので送りませんでした",
    "secret_remains": "伏せ字の後にも既知の秘密の語が残っているので送りませんでした",
    "no_permission": "送ってよいかの確認が通りませんでした",
    "profile_mismatch": "確認したプロファイルと使うプロファイルが違うので送りませんでした",
    "price_missing": "費用で縛るのにモデルの単価が分からないので送りませんでした（設定画面の AI タブで単価を入れるか、縛り方を変えてください）",
    "limit_kind_unavailable": "選んだ縛り方が使えないので送りませんでした（トークン数が返らない・手元の LLM で費用 など。設定画面の AI タブで選び直してください）",
    "settlement_pending": "精算が済んでいない呼び出しがあるので送りませんでした",
    "schema_mismatch": "答えが決められた形に合いませんでした（1回直させても）",
    "truncated": "答えが長さの上限で切れました",
}


def reason_text(reason: str) -> str:
    return _PART_REASONS.get(reason) or llm_reason_text(reason)


def _part_json(part: PartRef | None) -> dict[str, Any] | None:
    if part is None:
        return None
    return {"name": part.name, "version": part.version, "fragments": part.fragments, "model": part.model}


def _profile_json(profile: ProfileInfo | None) -> dict[str, Any] | None:
    if profile is None:
        return None
    return {"id": profile.id, "name": profile.name, "api_format": profile.api_format, "model": profile.model}


def _head(ok: bool) -> dict[str, Any]:
    return {"product": PRODUCT_NAME, "version": __version__, "ok": ok}


def _table(rows: list[tuple[str, str]]) -> str:
    width = max(_width(label) for label, _ in rows)
    return "\n".join(f"{_pad(label, width)}  {value}" for label, value in rows)


def _fragments_text(part: PartRef) -> str:
    return ", ".join(f"{name}={version}" for name, version in part.fragments.items()) or "（なし）"


def _part_rows(part: PartRef | None) -> list[tuple[str, str]]:
    if part is None:
        return []
    return [
        ("部品", f"{part.name}（版 {part.version}・モデルの種類 {part.model}）"),
        ("断片の版", _fragments_text(part)),
    ]


def _profile_rows(profile: ProfileInfo | None) -> list[tuple[str, str]]:
    if profile is None:
        return []
    return [
        ("プロファイル", f"{profile.name}（{profile.id}）"),
        ("形式", profile.api_format),
        ("モデル", profile.model or "（未設定）"),
    ]


def _usage_text(outcome: RunOutcome | EvalOutcome) -> str:
    tokens = (
        "トークン 不明"
        if outcome.input_tokens is None or outcome.output_tokens is None
        else f"入力 {outcome.input_tokens}・出力 {outcome.output_tokens} トークン"
    )
    cost = "" if outcome.cost_yen is None else f"・料金の目安 {outcome.cost_yen:.2f} 円"
    return f"{outcome.calls} 回（{tokens}{cost}）"


# --- part run ---


def render_run(outcome: RunOutcome) -> str:
    """part run の表。dry-run は、送る中身（伏せ字を当てた後）をそのまま出す。"""
    rows = _part_rows(outcome.part) + _profile_rows(outcome.profile)
    if outcome.preview is not None:
        rows.append(("送信", "しない（--dry-run）"))
        if outcome.preview.truncated_data:
            cut = "、".join(f"{t.source}（{t.omitted_lines:,}行省略）" for t in outcome.preview.truncated_data)
            rows.append(("切ったデータ", cut))
        rows.append(("例の追加", "足した" if outcome.preview.example_included else "足していない"))
        if outcome.example_note:
            rows.append(("注", outcome.example_note))
        return f"{_table(rows)}\n--- 送る中身（伏せ字を当てた後。送っていません） ---\n{outcome.preview.prompt.rstrip(chr(10))}\n---"
    rows += [
        ("送信", {True: "した", False: "しなかった", None: "不明"}[outcome.sent]),
        ("結果", "OK" if outcome.ok else "NG"),
        ("理由", reason_text(outcome.reason)),
    ]
    if outcome.task_id:
        rows.append(("作業の ID", outcome.task_id))
    if outcome.calls:
        rows.append(("呼び出し", _usage_text(outcome)))
    if outcome.limit is not None:
        rows.append(("上限", llm_limit_text(outcome.limit.limit, outcome.limit.value, outcome.limit.current)))
    if outcome.status_code is not None:
        rows.append(("状態コード", str(outcome.status_code)))
    if outcome.retry_after is not None:
        rows.append(("待つ秒", str(outcome.retry_after)))
    text = _table(rows)
    if outcome.output is not None:
        text += "\n--- 出力（伏せ字を当てた後） ---\n" + json.dumps(outcome.output, ensure_ascii=False, indent=2)
    return text


def render_run_json(outcome: RunOutcome) -> str:
    data = _head(outcome.ok)
    data["dry_run"] = outcome.dry_run
    data["sent"] = outcome.sent
    data["reason"] = outcome.reason
    data["part"] = _part_json(outcome.part)
    data["profile"] = _profile_json(outcome.profile)
    data["lock_matches"] = outcome.lock_matches
    if outcome.preview is not None:
        data.update(
            {
                "prompt": outcome.preview.prompt,
                "reply_schema": outcome.preview.reply_schema,
                "example_included": outcome.preview.example_included,
                "truncated_data": [
                    {"source": t.source, "omitted_lines": t.omitted_lines} for t in outcome.preview.truncated_data
                ],
                "example_note": outcome.example_note,
            }
        )
        return _dump(data)
    data.update(
        {
            "output": outcome.output,
            "task_id": outcome.task_id,
            "calls": outcome.calls,
            "input_tokens": outcome.input_tokens,
            "output_tokens": outcome.output_tokens,
            "cost_yen": outcome.cost_yen,
        }
    )
    if outcome.limit is not None:
        data["limit"] = {"name": outcome.limit.limit, "value": outcome.limit.value, "current": outcome.limit.current}
    if outcome.fields:
        data["fields"] = [{"field": f.location, "reason": f.reason} for f in outcome.fields]
    if outcome.status_code is not None:
        data["status_code"] = outcome.status_code
    if outcome.retry_after is not None:
        data["retry_after"] = outcome.retry_after
    return _dump(data)


def run_notice(outcome: RunOutcome) -> str:
    """標準エラーに出す知らせ：警告・料金を数えない接続の知らせ・失敗の理由と場所。"""
    lines: list[str] = list(outcome.notices)
    if not outcome.ok:
        lead = {True: "送りましたが使える答えになりませんでした", None: "送ったかどうか不明です"}.get(
            outcome.sent, "送りませんでした"
        )
        lines.append(f"{lead}: {reason_text(outcome.reason)}")
        if outcome.limit is not None:
            lines.append(llm_limit_text(outcome.limit.limit, outcome.limit.value, outcome.limit.current))
        lines.extend(f"  {f.location}: {f.reason}" for f in outcome.fields)
        if outcome.detail:
            lines.append(outcome.detail)
    if not outcome.usage_recorded:
        lines.append("警告: 月の合計に足せませんでした（預かってあり、足せるまで後続の送信を止めます）")
    return "\n".join(lines)


# --- part eval ---

_STATUS_TEXT = {flow.PASSED: "合格", flow.FAILED: "不合格", flow.NOT_RUN: "未実施"}


def render_eval(outcome: EvalOutcome) -> str:
    rows = _part_rows(outcome.part) + _profile_rows(outcome.profile)
    rows.append(("LLM", "偽の LLM（ケースの fake_response）" if outcome.llm == flow.LLM_FAKE else "本物（--profile）"))
    rows.append(("繰り返し", f"各ケース {outcome.repeat} 回"))
    rows.append(("結果", "OK" if outcome.ok else "NG"))
    rows.append(("理由", reason_text(outcome.reason)))
    if outcome.task_id:
        rows.append(("作業の ID", outcome.task_id))
    if outcome.calls:
        rows.append(("呼び出し", _usage_text(outcome)))
    text = _table(rows)
    if outcome.cases:
        name_width = max(_width(c.name) for c in outcome.cases)
        lines = []
        for case in outcome.cases:
            runs = f"{case.passed_runs}/{case.runs} 回" if case.runs else "-"
            lines.append(f"{_pad(case.name, name_width)}  {_pad(_STATUS_TEXT[case.status], 6)}  {runs}")
            lines.extend(f"{' ' * name_width}    {reason}" for reason in case.reasons)
        text += "\n--- ケース ---\n" + "\n".join(lines)
        text += f"\n合計：合格 {outcome.passed}・不合格 {outcome.failed}・未実施 {outcome.not_run}"
    return text


def render_eval_json(outcome: EvalOutcome) -> str:
    data = _head(outcome.ok)
    data.update(
        {
            "reason": outcome.reason,
            "llm": outcome.llm,
            "repeat": outcome.repeat,
            "part": _part_json(outcome.part),
            "profile": _profile_json(outcome.profile),
            "cases": [
                {
                    "name": c.name,
                    "status": c.status,
                    "runs": c.runs,
                    "passed_runs": c.passed_runs,
                    "reasons": list(c.reasons),
                }
                for c in outcome.cases
            ],
            "total": {"passed": outcome.passed, "failed": outcome.failed, "not_run": outcome.not_run},
            "task_id": outcome.task_id,
            "calls": outcome.calls,
            "input_tokens": outcome.input_tokens,
            "output_tokens": outcome.output_tokens,
            "cost_yen": outcome.cost_yen,
            "lock_matches": outcome.lock_matches,
        }
    )
    if outcome.limit is not None:
        data["limit"] = {"name": outcome.limit.limit, "value": outcome.limit.value, "current": outcome.limit.current}
    return _dump(data)


def eval_notice(outcome: EvalOutcome) -> str:
    lines: list[str] = list(outcome.notices)
    if outcome.exit_code in (flow.EXIT_REJECTED,) or (outcome.exit_code == flow.EXIT_FAILED and not outcome.cases):
        lines.append(f"流しませんでした: {reason_text(outcome.reason)}")
    elif outcome.reason == flow.REASON_TASK_RECORD:
        lines.append(f"送ったかどうか不明です: {reason_text(outcome.reason)}")
    elif outcome.reason == flow.REASON_INCOMPLETE:
        lines.append(f"途中で止めました: {reason_text(outcome.reason)}")
        if outcome.limit is not None:
            lines.append(llm_limit_text(outcome.limit.limit, outcome.limit.value, outcome.limit.current))
    if outcome.detail:
        lines.append(outcome.detail)
    return "\n".join(lines)


# --- part list ---


def render_list(outcome: ListOutcome) -> str:
    if not outcome.parts:
        return "部品はありません"
    header = ("名前", "版", "断片の版", "モデルの種類")
    rows = [header]
    for item in outcome.parts:
        if item.error is not None:
            rows.append((item.name, "-", "-", f"読めません: {item.error}"))
        else:
            fragments = ", ".join(f"{k}={v}" for k, v in (item.fragments or {}).items()) or "（なし）"
            rows.append((item.name, str(item.version), fragments, item.model or ""))
    widths = [max(_width(row[i]) for row in rows) for i in range(3)]
    return "\n".join(
        f"{_pad(row[0], widths[0])}  {_pad(row[1], widths[1])}  {_pad(row[2], widths[2])}  {row[3]}".rstrip()
        for row in rows
    )


def render_list_json(outcome: ListOutcome) -> str:
    data = _head(outcome.ok)
    parts: list[dict[str, Any]] = []
    for item in outcome.parts:
        entry: dict[str, Any] = {
            "name": item.name,
            "version": item.version,
            "fragments": item.fragments,
            "model": item.model,
        }
        if item.error is not None:
            entry["error"] = item.error
        parts.append(entry)
    data["parts"] = parts
    return _dump(data)


def list_notice(outcome: ListOutcome) -> str:
    return "\n".join(f"読めない部品: {item.name}: {item.error}" for item in outcome.parts if item.error is not None)

