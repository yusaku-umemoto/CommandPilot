"""``flow run investigate`` の出力を書き出す（ADR-0006 決定5、ADR-0029 決定5。REQ-38）。表・JSON・進み具合の文の形だけを持ち、確かめる処理は持たない。

出す文字には、出す直前に伏せ字を当てる（ADR-0006 決定5）。LLM の答えや機器の出力に秘密の形の文が入っていても、そのままは出さない。
例外は dry-run の「送る中身」（prompt）：関所が、実際に送る文と同じ処理で伏せ字を当てた後のものなので、もう一度は当てない。

進み具合（標準エラー）：区分の名前は ADR-0029 決定2 と同じ（依頼・状態の帯・進み具合・承認・質問・報告）。1手ごとに、素のコマンド・分類と印・中身の見えない実行と
LLM の判定・送った／承認待ち／断った・結果・端末ログの位置を出す。

--json の形（ADR-0006 の仮の形）::

    {"schema_version":"1","exit_code":0,"result":{報告}}

報告（result）の欄は ``logs investigate --json`` と同じ骨格（conclusion・evidence・criteria_results・unknowns・next_steps・task_id・report_made_by・
stopped_by_limit・warnings）に、次を足す：device（機器）・steps（手ごとの結果：command・category・marks・opaque・llm_judgment・sent・result・reason・withheld など）・
stop_reason と stop_text（止めた理由）・end_kind（終了区分）・condition_ids（「十分」で止めたとき、当たる完了の条件）・purpose・conditions・rounds・calls・intro。
evidence は、根拠の事実（fact_id・command・statement・steps〈その事実を出した手順の番号。REQ-77〉）。criteria_results の各件には、id・text・satisfied に加えて、
status（met・not_met・unverified。コードが決める。LLM を使わずコードが作った報告は unverified）・value（分かった値の要点）・fact_ids（根拠の事実の ID）・steps（手順の番号）を足した
（REQ-77。今の欄は残し、新しい欄だけを足したので、schema_version は "1" のまま）。人向けの出力の並びは、結論→確かめた項目（表）→未解明の点→推奨する次の対応→乗り込みの記録→詳しい根拠→送った手。終了コード 1・2 で報告が無いときは result が null で、error（reason・message・end_kind・device・steps）が付く。
dry-run のときは result に dry_run・device・profile・preview（prompt・reply_schema・example_included・truncated_data）が入る。
"""

from __future__ import annotations

import json
from typing import Any, TextIO

from commandpilot.cli import render_part
from commandpilot.cli.render import llm_limit_text
from commandpilot.cli.render_ai_question import question_json, waiting_lines
from commandpilot.cli.render_audit import safe
from commandpilot.flows import investigate as flow
from commandpilot.flows import progress as pg
from commandpilot.flows.investigate import InvestigateOutcome, IntakePreview, Report, StepRecord
from commandpilot.flows.report_layout import build_layout, criterion_status, layout_text
from commandpilot.flows.role_profiles import targets_text
from commandpilot.llm import check as llm_check
from commandpilot.llm.gateway import ProfileInfo
from commandpilot.safety.masking import mask_text

SCHEMA_VERSION = "1"

_REASONS = {
    flow.REASON_INTAKE_FAILED: "依頼の整理が使える答えになりませんでした（報告は出していません）",
    flow.STOP_RECORD: "作業記録を書けませんでした（報告は出していません）",
    flow.REASON_PART_ERROR: "部品を使えません",
    flow.REASON_REPORT_FAILED: "報告の作成に失敗したので、コードが調査メモから報告を作りました",
    flow.STOP_AI_QUESTION: "AI の質問に答えを得られなかったので、止めました",
}
_STEP_SENT = {
    pg.SENT: "送った",
    pg.AWAITING_APPROVAL: "承認待ち（送っていません）",
    pg.REFUSED: "断った（送っていません）",
    pg.NOT_SENT: "送らなかった",
    pg.UNKNOWN: "送れたか不明",
}
_STEP_RESULT = {pg.RESULT_DONE: "想定どおり", pg.RESULT_UNEXPECTED: "想定外", pg.RESULT_NONE: ""}
_PHASE = {"base_info": "基本情報", "investigate": "調査"}


def _mask(text: str) -> str:
    return mask_text(text, ()).text


def _mask_or_none(text: str | None) -> str | None:
    return None if text is None else _mask(text)


def _dump(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def error_message(outcome: InvestigateOutcome) -> str:
    """報告が無いとき（終了コード 1・2）の理由の文（伏せ字の前）。"""
    if outcome.exit_code == flow.EXIT_REJECTED and outcome.detail:
        return outcome.detail
    base = _REASONS.get(outcome.reason) or render_part.reason_text(outcome.reason)
    if outcome.detail and outcome.detail != outcome.reason:
        return f"{base}（{llm_check.human_detail(outcome.detail)}）"
    return base


def _profile_json(profile: ProfileInfo | None) -> dict[str, Any] | None:
    if profile is None:
        return None
    return {
        "id": _mask_or_none(profile.id),
        "name": _mask_or_none(profile.name),
        "api_format": _mask_or_none(profile.api_format),
        "model": _mask_or_none(profile.model),
    }


def _step_json(step: StepRecord) -> dict[str, Any]:
    data = step.to_dict()
    for key in ("command", "llm_judgment", "reason"):
        data[key] = _mask_or_none(data[key])
    return data


def _hop_json(item: Any) -> dict[str, Any]:
    """乗り込みの記録1件（元・行き先・道・プロンプトの確かめ・戻り・報告の1行）。"""
    data = item.to_dict()
    for key in ("source", "dest", "route_text"):
        data[key] = _mask(data[key])
    data["text"] = _mask(item.line())
    return data


def _report_json(report: Report, outcome: InvestigateOutcome) -> dict[str, Any]:
    return {
        "conclusion": _mask(report.conclusion),
        "evidence": [
            {"fact_id": item.fact_id, "command": _mask(item.command), "statement": _mask(item.statement), "steps": list(item.steps)}
            for item in report.evidence
        ],
        "criteria_results": [
            {
                "id": item.id, "text": _mask(item.text), "satisfied": item.satisfied, "status": criterion_status(report.made_by, item.satisfied),
                "value": _mask(item.value), "fact_ids": list(item.fact_ids), "steps": list(item.steps),
            }
            for item in report.criteria_results
        ],
        "unknowns": [_mask(text) for text in report.unknowns],
        "next_steps": [_mask(text) for text in report.next_steps],
        "task_id": report.task_id,
        "report_made_by": report.made_by,
        "stopped_by_limit": report.stopped_by_limit,
        "warnings": [],
        "intro": _mask(report.intro) if report.intro else None,
        "hops": [_hop_json(item) for item in report.hops],  # 乗り込みの記録（REQ-79。乗り込んでいなければ空）
        **_flow_json(outcome),
    }


def _flow_json(outcome: InvestigateOutcome) -> dict[str, Any]:
    asked: dict[str, Any] = {}
    if outcome.ai_questions:  # 答えを待っていた AI の問い（REQ-73。あるときだけ。人が読むための情報で、答える口ではない）
        asked = {"ai_questions": question_json(outcome.ai_questions, _mask), "ai_question_phase": outcome.ai_question_phase}
    return {
        **asked,
        "device": _mask(outcome.device),
        "profile": _profile_json(outcome.profile),
        "purpose": _mask(outcome.purpose),
        "conditions": [{"id": item_id, "text": _mask(text)} for item_id, text in outcome.conditions],
        "steps": [_step_json(step) for step in outcome.steps],
        "stop_reason": outcome.stop_reason,
        "stop_text": _mask(outcome.stop_text),
        "end_kind": outcome.end_kind,
        "condition_ids": list(outcome.condition_ids),
        "rounds": outcome.rounds,
        "calls": outcome.calls,
    }


def render_json(outcome: InvestigateOutcome) -> str:
    data: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "exit_code": outcome.exit_code}
    if outcome.report is not None:
        data["result"] = _report_json(outcome.report, outcome)
    else:
        data["result"] = None
        data["error"] = {"reason": outcome.reason, "message": _mask(error_message(outcome)), **_flow_json(outcome)}
    return _dump(data)


def render_dry_run_json(request_device: str, preview: IntakePreview, profile_id: str) -> str:
    return _dump(
        {
            "schema_version": SCHEMA_VERSION,
            "exit_code": 0,
            "result": {
                "dry_run": True,
                "device": _mask(request_device),
                "profile": {"id": _mask(profile_id)},
                "preview": {
                    "part": flow.PART_INTAKE,
                    "prompt": preview.prompt,  # 関所が伏せ字を当てた後の、送る文そのもの
                    "reply_schema": preview.reply_schema,
                    "example_included": preview.example_included,
                    "truncated_data": [{"source": source, "omitted_lines": lines} for source, lines in preview.truncated_data],
                },
            },
        }
    )


def render_error_json(exit_code: int, reason: str, message: str) -> str:
    """機器につなぐ前に断ったとき（終了コード 1・2）の JSON。"""
    return _dump({"schema_version": SCHEMA_VERSION, "exit_code": exit_code, "result": None, "error": {"reason": reason, "message": _mask(message)}})


# --- 標準出力 ---


def render_human(outcome: InvestigateOutcome) -> str:
    """標準出力の文。報告が無いとき（終了コード 1・2）は空（理由は標準エラーに出す）。"""
    if outcome.report is None:
        return ""
    return _render_report(outcome.report, outcome)


def _render_report(report: Report, outcome: InvestigateOutcome) -> str:
    # 結論 → 確かめた項目（表）→ 未解明の点 → 推奨する次の対応 → 乗り込みの記録 → 詳しい根拠。並びと文字は、画面のコピー・保存と同じ部品（REQ-77）
    layout = build_layout(report, line=lambda text: safe(_mask(text)), text=_mask)
    lines: list[str] = layout_text(layout).split("\n")
    lines += ["", "【送った手】"]
    if outcome.steps:
        for step in outcome.steps:
            lines.append(f"- {step.number}. {safe(_mask(step.command))}（{_step_text(step)}）")
    else:
        lines.append("（なし）")
    lines += ["", f"機器：{safe(_mask(outcome.device))}　作業の ID：{report.task_id}　終了区分：{outcome.end_kind}"]
    if outcome.stop_text:
        lines.append(f"止めた理由：{_mask(outcome.stop_text)}")
    return "\n".join(lines)


def _step_text(step: StepRecord) -> str:
    parts = [_PHASE.get(step.phase, step.phase), step.category_label or "分類なし"]
    if step.marks:
        parts.append("印：" + "・".join(step.marks))
    if step.opaque:
        parts.append("中身の見えない実行")
    if step.llm_judgment:
        parts.append("LLM の判定")
    parts.append(_STEP_SENT.get(step.sent, step.sent))
    result = _STEP_RESULT.get(step.result, "")
    if result:
        parts.append(result)
    if step.withheld:
        parts.append("出力は LLM に渡していません")
    return "・".join(parts)


# --- 標準エラー ---


def start_notice(profile_name: str, profile_id: str, device_label: str) -> str:
    """始めるとき、標準エラーに出す1行（ADR-0017 決定2）：送り先のプロファイルの名前と、つなぐ機器（ホスト:ポート）。"""
    return _mask(f"送り先：LLM プロファイル「{profile_name}」（{profile_id}）／つなぐ機器：{device_label}")


def targets_notice(targets: "tuple[pg.LlmTarget, ...]") -> str:
    """始めるとき、送り先が主のプロファイルだけでないときの1行（役割・部品ごとの送り先を全部。REQ-57）。"""
    return _mask(f"役割ごとの送り先：{targets_text(targets)}")


def render_notice(outcome: InvestigateOutcome) -> str:
    """標準エラーに出す知らせ（伏せ字を当てた後）。"""
    lines: list[str] = list(outcome.notices)
    if outcome.exit_code in (flow.EXIT_FAILED, flow.EXIT_REJECTED) and outcome.report is None:
        lead = "送りませんでした" if outcome.exit_code == flow.EXIT_REJECTED else "報告を出さずに終えました"
        lines.append(f"{lead}：{error_message(outcome)}")
    if outcome.limit is not None:
        limit = outcome.limit
        lines.append(f"上限に来ました：{llm_limit_text(limit.limit, limit.value, limit.current)}")
    code = outcome.exit_code
    if outcome.report is not None:
        if code == flow.EXIT_AWAITING_APPROVAL:
            lines.append("承認が要る行の手前で止めました（聞ける人がいません。終了コード 5）。ここまでの調査メモで報告を作りました")
        elif code == flow.EXIT_NEEDS_HUMAN and outcome.ai_questions:
            lines.append("AI の質問に答えを得られなかったため止めました（終了コード 3）。ここまでの調査メモで報告を作りました")
        elif code == flow.EXIT_NEEDS_HUMAN:
            lines.append("上限か人の判断で止めました（終了コード 3）。ここまでの調査メモで報告を作りました")
        elif code == flow.EXIT_FAILED:
            lines.append("想定外の結果、または送れたか不明の手がありました（終了コード 1）。報告の「わからなかったこと」と送った手を確かめてください")
        elif code == flow.EXIT_INCOMPLETE:
            lines.append("一部が未実施のまま終わりました。「わからなかったこと」を確かめてください（終了コード 4）")
    if outcome.ai_questions:  # 答えを待っていた AI の問い（REQ-73）
        lines.extend(waiting_lines(outcome.ai_question_phase, outcome.ai_questions))
    if outcome.waited_seconds:
        lines.append(f"上限のため、合わせて {outcome.waited_seconds} 秒待ちました")
    return _mask("\n".join(lines))


AI_SHELL_FORMS = {"clean": "まっさらな sh", "inherit_env": "利用者の環境変数を引き継いだ sh", "rc": "利用者のシェルのまま（立ち上げません）", "none": "立ち上げません"}


def ai_shell_lines(item: pg.AiShellProgress, head: str) -> list[str]:
    """AI 用のシェルの様子の知らせ（確かめが通らなかった理由・外へ出た・抜けられない帯の文・下げた設定がオンであること・常に承認の件数）。"""
    lines: list[str] = []
    form = AI_SHELL_FORMS.get(item.form, item.form)
    if item.phase == "start":
        if item.form in ("clean", "inherit_env"):
            lines.append(f"{head}AI 用のシェル：{form}で打ちます（確かめ{'が通りました' if item.started else 'は通りませんでした'}）")
        else:
            lines.append(f"{head}AI 用のシェル：{form}")
        if item.standing_count:
            lines.append(f"{head}常に承認：{item.standing_count}件が効いています")
    if item.phase == "restart" and item.form in ("clean", "inherit_env"):
        lines.append(f"{head}AI 用のシェル：人が打った後なので、立ち上げ直しました（確かめ{'が通りました' if item.started else 'は通りませんでした'}）")
    if item.problem and item.phase != "end" and getattr(item, "log_paused", False):  # REQ-79：端末ログの一時停止で確かめられない
        lines.append(f"{head}{safe(item.problem)}。AI のコマンドは、参照系も含めて全部人の承認です")
    elif item.problem and item.phase != "end":
        lines.append(f"{head}AI 用のシェルを使えません：{safe(item.problem)}。AI のコマンドは、参照系も含めて全部人の承認です")
    if item.inherit_env and item.phase == "start":
        lines.append(f"{head}下げた設定：AI のシェルに利用者の環境変数を引き継いでいます")
    if item.load_rc and item.phase == "start":
        lines.append(f"{head}下げた設定：AI のシェルで利用者のシェルの設定（.bashrc など）を読み込んでいます")
    if item.stuck:
        lines.append(f"{head}{safe(item.banner or 'AI 用のシェルの中です。exit で戻ります')}")
    return lines


class CliProgress:
    """進み具合の知らせを、端末の文字にして標準エラーに出す口（``flows/progress.py`` の ``ProgressSink``）。区分の名前は ADR-0029 決定2 と同じ。"""

    def __init__(self, err: TextIO) -> None:
        self._err = err

    def notify(self, item: pg.Progress) -> None:
        for text in self.lines(item):
            print(text, file=self._err)

    @staticmethod
    def lines(item: pg.Progress) -> list[str]:
        label = pg.SECTION_LABELS[pg.section_of(item)]
        head = f"【{label}】"
        if isinstance(item, pg.RequestProgress):
            lines = [f"{head}機器：{safe(item.device)}　種類：{'変更' if item.kind == 'change' else '調査'}"]
            if item.notice:  # 変更の依頼と整理したとき（REQ-83）
                lines.append(f"{head}{safe(item.notice)}")
            if item.purpose:
                lines.append(f"{head}目的：{safe(item.purpose)}")
                lines += [f"{head}完了の条件：{safe(text)}" for text in item.conditions]
            return lines
        if isinstance(item, pg.StateProgress):
            if item.refresh:
                return []
            off = "・".join(item.must_off) if item.must_off else "なし"
            llm = safe(targets_text(item.llm_targets)) if item.llm_targets else safe(item.llm_profile)  # 主と違う送り先があれば全部出す
            return [
                f"{head}承認の段階：{item.stage}　単位：{item.unit}　オフにしている必ず承認：{off}　LLM：{llm}　"
                f"呼び出し：{item.calls} 回　周：{item.rounds}/{item.max_rounds}"
            ]
        if isinstance(item, pg.StepProgress):
            marks = f"　印：{'・'.join(item.marks)}" if item.marks else ""
            extra = ""
            if item.opaque:
                extra += "　中身の見えない実行"
            if item.llm_judgment:
                extra += f"　LLM の判定：{safe(item.llm_judgment)}"
            sent = _STEP_SENT.get(item.sent, item.sent)
            result = _STEP_RESULT.get(item.result, "")
            tail = f"　結果：{result}" if result else ""
            where = f"　端末ログ：{safe(item.log_file or '（なし）')}（{item.log_chars} 文字目）" if item.log_chars is not None else ""
            reason = f"　理由：{safe(item.reason)}" if item.reason else ""
            if item.standing:  # 「常に承認」に当たったので、承認なしで送った（REQ-63）
                extra += f"　常に承認：{safe(item.standing)}"
            return [f"{head}{item.number}. {safe(item.command)}　{item.category_label or '分類なし'}{marks}{extra}　{sent}{tail}{reason}{where}"]
        if isinstance(item, pg.AiShellProgress):  # AI 用のシェル（まっさらな sh。REQ-63）
            return ai_shell_lines(item, head)
        if isinstance(item, pg.HopProgress):  # ほかの機器への乗り込み（REQ-65）
            if item.phase == "entered":
                where = "・新しい接続" if item.route == "tab" else ""
                return [f"{head}乗り込み中：{safe(item.dest)}（元：{safe(item.source)}{where}）"]
            if item.phase in ("stuck", "midway"):
                return [f"{head}{safe(item.banner or item.text)}"]
            return [f"{head}{safe(item.text)}"] if item.text else []
        if isinstance(item, pg.SubstitutionProgress):  # 決めたプロファイルへ送れないので、主で代わりに呼んだ（REQ-57）
            return [f"{head}{safe(item.text)}"]
        if isinstance(item, pg.ApprovalProgress):
            how = {"approve": "承認されました", "approve_always": "常に承認されました（次から同じ形は承認なしで送ります）", "decline": "断られました"}.get(item.answer, "聞ける人がいないので、止めました")
            return [f"{head}{safe(item.command)}：{how}"]
        if isinstance(item, pg.AiQuestionProgress):  # AI の質問（REQ-73）
            when = "調べる前" if item.phase == "before" else "調べている途中"
            if item.kind == pg.AI_QUESTION_ASKED:
                return [f"{head}AI が質問しました（{when}・{item.number}回目）：{safe(' / '.join(item.questions))}"]
            if item.kind == pg.AI_QUESTION_ANSWERED:
                return [f"{head}答え：{safe(' / '.join(item.answers))}"]
            return [f"{head}答えられる人がいないため停止しました"]
        if isinstance(item, pg.RagProgress):  # AI の案件資料の検索（REQ-75。伏せ字の後の文）
            return [f"{head}{safe(item.line())}"]
        if isinstance(item, pg.NoticeProgress):  # 会話の欄の知らせ（REQ-86。承認モードの変更・人が打ったコマンドの引き渡し・会話の引き継ぎ）
            return [f"{head}{safe(item.text)}"]
        if isinstance(item, pg.QuestionProgress):
            answer ={"continue": "続ける", "stop": "やめて報告する"}.get(item.answer, "聞ける人がいないので、やめて報告します")
            return [f"{head}{safe(item.text)}：{answer}"]
        return [f"{head}報告を出しました（{'LLM' if item.made_by == 'llm' else 'コードが調査メモから作成'}・終了コード {item.exit_code}）"]


__all__ = [
    "SCHEMA_VERSION",
    "CliProgress",
    "error_message",
    "render_dry_run_json",
    "render_error_json",
    "render_human",
    "render_json",
    "render_notice",
    "targets_notice",
    "start_notice",
]
