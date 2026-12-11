"""画面の「AI に頼む欄」へ送る中身を作る（ADR-0029 決定2、ADR-0021 決定3、ADR-0015 決定5。REQ-45）。

作るだけで、聞いたり待ったり描いたりしない（それは ``ai_asker.py``・``ai_pane.py``・画面）。返すのは JSON にできる dict。

- **機器・LLM から来た文字（コマンド・プロンプトの行・理由・報告の文など）は、全部 ``safe``（見えない文字を ``\\xNN``・``\\uNNNN`` にする。
  CLI と同じ処理。``safety/gate/texts.py``）を通し、長すぎる文は切る**。画面は ``textContent`` だけで入れる
- 承認の中身は、機器名・ホスト名・段階と単位（注記つき）・素のコマンド・実際に送る文字・分類と理由・印（「LLM の判定」・中身の見えない実行を含む）・
  オフにしている必ず承認の項目・照合値（``binding_hash``）。見せ方は CLI の承認の文（``cli/render_gate.py``）と同じ部品を使う
- 報告のテキスト（コピー・書き出し用）の見出しの名前は CLI と同じ（依頼・報告・状態の帯・進み具合・承認・質問。報告を先に。REQ-77）
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from typing import Any, Final

from commandpilot.flows import progress as pg
from commandpilot.flows.device_register import PASTED_NAME
from commandpilot.flows.human import AiQuestionSet, ContinueQuestion, LimitQuestion
from commandpilot.flows.investigate import InvestigateOutcome, Report, StepRecord
from commandpilot.flows.report_layout import STATUS_MET, STATUS_NOT_MET, STATUS_UNVERIFIED, achievement, build_layout, layout_text
from commandpilot.llm.check import human_detail
from commandpilot.parts.ask_user import MAX_CHOICE_CHARS, MAX_QUESTION_CHARS, OTHER_LABEL, RECOMMENDED_MARK
from commandpilot.safety.gate import port as port_module
from commandpilot.safety.gate.approval import UNIT_LABELS
from commandpilot.safety.gate.port import (
    ApprovalQuestion,
    HandoverQuestion,
    LineView,
    LongStallQuestion,
    SendUnknownQuestion,
    TargetMismatchQuestion,
)
from commandpilot.safety.gate.send_view import SendView
from commandpilot.safety.gate.texts import HANDOVER_DEFAULT, HANDOVER_TEXTS, SCENE_DEFAULT, SCENE_TEXTS, category_plain, decision_plain, safe, unit_text
from commandpilot.safety.protected.describe import STAGE_LABELS
from commandpilot.settings.config import ApprovalUnit
from commandpilot.settings.llm_limits import tokens_text, usage_line
from commandpilot.tasks.unfinished import SENDING_ONLY, UNKNOWN, UnfinishedTask

MAX_TEXT_CHARS: Final = 2000  # 機器・LLM から来た1つの文の長さの上限（超えたら切る）
MAX_RAG_CHARS: Final = 1200  # 案件資料を検索した知らせ1行の長さの上限（出典の並びを含む。超えたら切る）
MAX_REPORT_CHARS: Final = 20000  # 報告のテキスト全体の長さの上限

# 問いの種類（画面の知らせの kind）
KIND_APPROVAL: Final = "approval"
KIND_SEND_UNKNOWN: Final = "send_unknown"
KIND_TARGET: Final = "target_mismatch"
KIND_STALL: Final = "long_stall"
KIND_HANDOVER: Final = "handover"
KIND_LIMIT: Final = "limit"
KIND_CONTINUE: Final = "continue"
KIND_AI_QUESTION: Final = "ai_question"  # AI が作った選択肢つきの問い／進み具合の知らせ（REQ-73。ADR-0038）
KIND_CONNECT_PICK: Final = "connect_pick"  # 接続する機器をチェックの一覧で選ぶ問い（REQ-96。承認とは別の種類。答えは選んだ番号の並びか「やめる」だけ）
KIND_SUBSTITUTED: Final = "substituted"  # 進み具合の知らせ：主のプロファイルで代わりに呼んだ（REQ-57）
KIND_NOTICE: Final = "notice"  # 進み具合の知らせ：会話の欄に出す知らせ（承認モードの変更・人が打ったコマンドの引き渡し・会話の引き継ぎ。REQ-86）
KIND_RAG: Final = "rag"  # 進み具合の知らせ：AI が案件資料を検索した・検索の様子（REQ-75。ADR-0039）
SECTION_AI_SHELL: Final = "ai_shell"  # 画面の知らせの区分（状態の帯の知らせ ``state`` とは別。承認の段階などの本体を置き換えないため）
SECTION_AI_HOP: Final = "ai_hop"  # 画面の知らせの区分：ほかの機器への乗り込みの様子（REQ-65。状態の帯の本体を置き換えない）
KIND_HOP: Final = "hop"
KIND_AI_SHELL: Final = "ai_shell"  # 状態の帯の知らせ：AI 用のシェル（まっさらな sh）の様子（REQ-63。状態の帯の本体を置き換えない）

# 承認の画面のボタン（REQ-63：「常に承認」の申し出があるときだけ3つにする。無いときは今のまま）
CHOICE_ALWAYS: Final = "approve_always"
AI_SHELL_MANUAL_TEXT: Final = "すべてのコマンドを承認必須にしました"
AI_SHELL_STUCK_TEXT: Final = "AI 用シェルを実行中です。exit で元のシェルに戻ります"

STEP_SENT_TEXT: Final = {
    pg.SENT: "送信済み",
    pg.AWAITING_APPROVAL: "承認待ち（未送信）",
    pg.REFUSED: "拒否（未送信）",
    pg.NOT_SENT: "未送信",
    pg.UNKNOWN: "送信結果不明",
}
STEP_RESULT_TEXT: Final = {pg.RESULT_DONE: "OK", pg.RESULT_UNEXPECTED: "要確認", pg.RESULT_NONE: ""}
PHASE_TEXT: Final = {"base_info": "基本情報", "investigate": "調査"}

# 印（バッジ）の調子：ok（緑）・ng（赤）・warn（黄）・muted（灰）。**コードが値を見て決める**（LLM に色を決めさせない。REQ-77）。画面は、調子の名前を class にするだけ
TONE_OK: Final = "ok"
TONE_NG: Final = "ng"
TONE_WARN: Final = "warn"
TONE_MUTED: Final = "muted"
STATUS_TONES: Final = {STATUS_MET: TONE_OK, STATUS_NOT_MET: TONE_NG, STATUS_UNVERIFIED: TONE_WARN}  # 結果（達成・未達成・未確認）
END_BADGES: Final = {  # 終わり方（正常・止まった・失敗・中断）
    "completed": ("正常", TONE_OK),
    "incomplete": ("止まった", TONE_WARN),
    "anomaly": ("止まった", TONE_WARN),
    "needs_human": ("止まった", TONE_WARN),
    "awaiting_approval": ("止まった", TONE_WARN),
    "limit": ("止まった", TONE_WARN),
    "send_unknown": ("止まった", TONE_NG),
    "failed": ("失敗", TONE_NG),
    "rejected": ("失敗", TONE_NG),
    "interrupted": ("中断", TONE_MUTED),
}

LIMIT_NAMES: Final = {
    "per_minute": "1分あたりの回数（PC 全体）",
    "per_hour": "1時間あたりの回数（PC 全体）",
    "per_day": "1日あたりの回数（PC 全体）",
    "per_task": "1作業あたりの回数",
    "monthly_yen": "月の上限額（円）",
    "monthly_tokens": "月のトークン数の上限（入力＋出力）",
    "monthly_calls": "月の呼び出し回数の上限",
}
USAGE_FILE_NAME: Final = "llm-usage.toml"
MONTHLY_LIMITS: Final = frozenset({"monthly_yen", "monthly_tokens", "monthly_calls"})
CONTINUE_TEXTS: Final = {
    "no_new_facts": "2ラウンド連続で新しい情報が得られませんでした",
    "all_duplicate": "そのラウンドの案がすべて、すでに実行したコマンドと同じでした",
    "round_limit": "ラウンド数の上限に達しました",
    "replan_again": "同じ理由で計画を2回立て直しました",
}

END_TEXTS: Final = {
    "completed": "レポートを作成しました",
    "incomplete": "一部が未実施のまま終了しました",
    "anomaly": "想定外の結果がありました",
    "needs_human": "人の判断が必要なため停止しました",
    "awaiting_approval": "承認が必要なコマンドの手前で停止しました（承認は画面上でのみ行えます）",
    "send_unknown": "送信結果不明のステップがあるため、再送信せずに停止しました（機器の画面で確認してください）",
    "limit": "上限に達したため停止しました",
    "failed": "レポートを作成せずに終了しました",
    "rejected": "実行を受け付けませんでした（コマンドは送信していません）",
    "interrupted": "中止しました",
}


def step_badge(sent: str, result: str) -> dict[str, str]:
    """進み具合の1手の印（OK・要確認・承認待ち・拒否・送信結果不明・未送信）。文字と調子は、送ったか・結果から、コードが決める。"""
    if sent == pg.UNKNOWN:
        return {"text": "送信結果不明", "tone": TONE_NG}
    if sent == pg.REFUSED:
        return {"text": "拒否", "tone": TONE_NG}
    if sent == pg.AWAITING_APPROVAL:
        return {"text": "承認待ち", "tone": TONE_WARN}
    if sent == pg.NOT_SENT:
        return {"text": "未送信", "tone": TONE_MUTED}
    if result == pg.RESULT_UNEXPECTED:
        return {"text": "要確認", "tone": TONE_WARN}
    if result == pg.RESULT_DONE:
        return {"text": "OK", "tone": TONE_OK}
    return {"text": "送信済み", "tone": TONE_MUTED}


def end_badge(end_kind: str, report: Report | None = None) -> dict[str, str]:
    """終わり方の印。レポートができても、達成していない（未確認を含む）完了の条件があれば「正常」にしない。"""
    if end_kind == "completed" and report is not None and achievement(report)["status"] not in ("", STATUS_MET):
        return {"text": "要確認", "tone": TONE_WARN}
    text, tone = END_BADGES.get(end_kind, ("止まった", TONE_WARN))
    return {"text": text, "tone": tone}


def cut(text: object, limit: int = MAX_TEXT_CHARS) -> str:
    value = text if isinstance(text, str) else ("" if text is None else str(text))
    return value if len(value) <= limit else value[:limit] + "…"


def shown(text: object, limit: int = MAX_TEXT_CHARS) -> str:
    """画面に出す文字：長すぎれば切り、見えない文字を ``\\xNN``・``\\uNNNN`` にする。"""
    return safe(cut(text, limit))


IDEOGRAPHIC_SPACE: Final = "\u3000"  # 全角の空白（U+3000）


def shown_own(text: object, limit: int = MAX_TEXT_CHARS) -> str:
    r"""利用者が自分で打った依頼の文（会話の吹き出しの、利用者の側）を画面に出す文字（REQ-88）：shown と同じだが、全角の空白（U+3000）だけは、そのまま残す。

    文を全角の空白で分け、分けた各部分に safe を当ててからつなぎ直す。幅のない空白（U+200B）・向きを変える文字（U+202E）・NBSP・改行などの制御文字は、
    今までどおり \uNNNN・\xNN になる。機器・LLM から来た文、承認の画面の文字は、これを使わず shown・full（safe のまま）。
    利用者が バックスラッシュ・u・3000 という文字を打っても、本物の全角の空白にはならない（分けるのは本物の U+3000 だけ）。
    改行（LF。CRLF は LF にそろえる）とタブも、そのまま残す（2026-12-08：一覧と見なされなかった複数行の頼みの吹き出しが ``\x0a`` でつながって見えていた。画面の ownText と同じ）。"""
    def own(part: str) -> str:
        return IDEOGRAPHIC_SPACE.join(safe(piece) for piece in part.split(IDEOGRAPHIC_SPACE))

    return "\n".join("\t".join(own(cell) for cell in line.split("\t")) for line in cut(text, limit).replace("\r\n", "\n").split("\n"))


def shown_text(text: object, limit: int = MAX_REPORT_CHARS) -> str:
    """複数行の文（結論・未解明の点・次の対応・値）を画面に出す文字：改行は残し、1行ずつ、見えない文字を ``\\xNN``・``\\uNNNN`` にする
    （REQ-77。``shown`` は改行も ``\\x0a`` にするので、LLM の複数行の文が1行につぶれていた）。長すぎれば切る。"""
    value = cut(text, limit).replace("\r\n", "\n")
    return "\n".join(safe(line) for line in value.split("\n"))


def full(text: object) -> str:
    """承認・「送られましたか？」で人が判断する材料（素のコマンド・実際に送る文字・機器の質問・送る答え）：**切らずに**、見えない文字だけ直す。
    ゲートの承認は全文に結び付くので、人に見えない後ろの部分が残らないようにする（CLI の承認の文と同じ。ADR-0015 決定5）。"""
    return safe(text if isinstance(text, str) else ("" if text is None else str(text)))


def unit_display(unit: str) -> str:
    """承認単位の表示。「計画ごと」を設定していても、いまはステップごとに承認を求めるので、そう書く（approval.py の注記と同じ事実）。"""
    text = unit_text(unit)
    if unit == ApprovalUnit.PER_PLAN.value:
        return f"{text}（現在は{UNIT_LABELS[ApprovalUnit.PER_STEP]}に承認）"
    return text


def _number(value: float | int | None) -> str:
    if value is None:
        return "?"
    return str(int(value)) if float(value).is_integer() else str(value)


# ---------------------------------------------------------------- 人に聞く口の問い


def _line_view(line: LineView) -> dict[str, Any]:
    return {
        "label": shown(line.category_label), "marks": [shown(mark) for mark in line.marks], "opaque": bool(line.opaque),
        "danger_words": [shown(word) for word in line.danger_words], "llm_judgment": shown(line.llm_judgment),
        "reasons": [shown(text) for text in line.reasons],
        # REQ-84：分類を決めたもの（ラベル「変更・パターン」の後ろ半分）と、「パターン」ボタンが指す一覧の項目（画面は OS と識別子だけを返す）
        "decision": line.decision, "decision_label": shown(line.decision_label),
        # 決定者 2026-12-09：画面に出す判定の言葉（「読むだけ（参照系）」）と、決めたものの文（「分類ルールの型に当たりました」）
        "plain": category_plain(line.category_label), "decision_text": decision_plain(line.decision),
        "patterns": [{"os": shown(pattern.os), "ident": shown(pattern.ident), "name": shown(pattern.name)} for pattern in line.patterns],
    }


def _send_view(view: SendView) -> dict[str, Any]:
    """送る文字の表示用のまとまり（REQ-84）。切らずに、見えない文字だけ直す（承認は全文に結び付く）。"""
    return {
        "command": full(view.command), "sent_command": full(view.sent_command), "differs": bool(view.differs),
        "segments": [{"kind": segment.kind, "text": full(segment.text)} for segment in view.segments],
        "added": full(view.added), "added_note": shown(view.added_note), "full": full(view.full),
    }


def approval_view(question: ApprovalQuestion) -> dict[str, Any]:
    """承認の中身（ADR-0015 決定5）。``binding_hash`` は、画面が答えにそのまま付けて返す照合値。

    REQ-63：``standing_offer``（ゲートが作った「常に承認」の申し出）があるときだけ、語の並び（画面は押した語の番号だけを返す）とフォルダの名前、
    ボタン3つ（一度だけ承認・常に承認・断る）を入れる。無いときは ``standing_offer`` が None で、ボタンは今のまま。``ai_shell_note`` は、AI 用のシェルを使えない理由。
    """
    offer = question.standing_offer
    choices = [{"value": "approve", "label": "承認"}, {"value": "decline", "label": "拒否"}]
    if offer is not None:
        choices = [{"value": "approve", "label": "今回のみ承認"}, {"value": CHOICE_ALWAYS, "label": "今後も許可（許可リストに追加）"},
                   {"value": "decline", "label": "拒否"}]
    return {
        "standing_offer": {"folder": shown(offer.folder), "words": [full(word) for word in offer.words]} if offer is not None else None,
        "ai_shell_note": shown(question.ai_shell_note),
        # REQ-65：ほかの機器への乗り込みの承認のとき、乗り込み元・行き先・行き先のフォルダ・AI の案（ユーザーを足す前の文）。無ければ None
        "hop": {"source": shown(hop.source), "dest": shown(hop.dest), "dest_folder": shown(hop.dest_folder), "ai_proposal": full(hop.ai_proposal),
                "user_added": bool(hop.user_added),
                # REQ-88：行き先の名前を登録のホストに置き換えたときの中身の文（例「Ubuntu → 192.0.2.20」）。置き換えなければ空
                "host_replaced": shown(getattr(hop, "host_replaced", "")),
                # REQ-67：選ぶ順・登録の経路の中身・ホストキーを確認できないこと・CommandPilot が足したもの・付けなかった項目（無ければ空）
                "route_order": shown(getattr(hop, "route_order", "")), "route_a": shown(getattr(hop, "route_a", "")),
                "hostkey_note": shown(getattr(hop, "hostkey_note", "")),
                "added": [shown(text) for text in getattr(hop, "added", ())],
                "skipped": [shown(text) for text in getattr(hop, "skipped", ())]} if (hop := question.hop) is not None else None,
        "kind": KIND_APPROVAL,
        "title": "承認が必要です" if question.reply_to is None else "承認が必要です（機器の確認プロンプトへの応答）",
        "device": shown(question.device),
        "hostname": shown(question.hostname) if question.hostname else "",
        "stage_label": question.stage_label,
        "unit": unit_text(question.unit_effective),
        "unit_note": shown(question.unit_note),
        "commands": [full(command) for command in question.commands],
        "send_texts": [full(text) for text in question.send_texts],
        "send_views": [_send_view(view) for view in getattr(question, "send_views", ())],
        "reply_to": full(question.reply_to) if question.reply_to is not None else None,
        "reply": full(question.reply or "") if question.reply_to is not None else None,
        "lines": [_line_view(line) for line in question.lines],
        "heavy_read": bool(question.heavy_read),
        "need_reasons": [shown(text) for text in question.need_reasons],
        "need_lines": [int(number) for number in getattr(question, "need_lines", ())],  # 承認が要る行（1 から）。画面はその行に印を付ける
        "must_off": [shown(item) for item in question.must_off],
        "batch": bool(question.batch),
        "binding_hash": question.binding_hash,
        "choices": choices,
    }


def send_unknown_view(question: SendUnknownQuestion) -> dict[str, Any]:
    return {
        "kind": KIND_SEND_UNKNOWN,
        "title": "送信されましたか？",
        "device": shown(question.device),
        "command": full(question.command),
        "scene": SCENE_TEXTS.get(question.scene, SCENE_DEFAULT),
        "after_sent": bool(question.after_sent),
        "note": "自動では再送信しません（2回実行されると問題になるコマンドがあるため）。端末の画面で確認してください",
        "choices": [
            {"value": "sent", "label": "送信された"},
            {"value": "not_sent", "label": "送信されていない"},
            {"value": "unsure", "label": "不明"},
        ],
    }


def target_mismatch_view(question: TargetMismatchQuestion) -> dict[str, Any]:
    label = port_module.registered_label(question.registered_origin)
    return {
        "kind": KIND_TARGET,
        "title": f"接続先が{label}と一致しません",
        "device": shown(question.device),
        "registered_label": f"{label}のホスト名：" if not question.registered_origin else f"{label}：",
        "registered_host": shown(question.registered_host),
        "prompt_host": shown(question.prompt_host) if question.prompt_host else "",
        "prompt_line": shown(question.prompt_line),
        "note": "別の機器に接続している可能性があります",
        "choices": [{"value": "continue", "label": "続行"}, {"value": "stop", "label": "中止"}],
    }


def long_stall_view(question: LongStallQuestion) -> dict[str, Any]:
    return {
        "kind": KIND_STALL,
        "title": f"出力が長時間止まっています（{question.stalled_seconds:.0f} 秒）",
        "device": shown(question.device),
        "command": full(question.command),
        "note": "タイムアウトはしません。［待機］［手動で操作］［中止］から選んでください",
        "choices": [
            {"value": "wait", "label": "待機"},
            {"value": "human_operates", "label": "手動で操作"},
            {"value": "abort", "label": "中止"},
        ],
    }


def handover_view(question: HandoverQuestion) -> dict[str, Any]:
    return {
        "kind": KIND_HANDOVER,
        "title": "手動操作に切り替えます",
        "device": shown(question.device),
        "text": HANDOVER_TEXTS.get(question.kind, HANDOVER_DEFAULT),
        "handover": question.kind,
        "command": full(question.command) if question.command else "",
        "detail": shown(question.detail),
        "notes": [shown(note) for note in question.notes],
    }


def limit_guidance(limit: str) -> dict[str, str]:
    """「上限を上げる」の案内（今の作業には効かない。次の依頼から効く）。設定のファイルの名前と、直す項目の名前。

    月の上限（費用・トークン・回数）は、設定の窓の AI タブで、そのプロファイルの上限を直す（REQ-62）。
    """
    if limit in MONTHLY_LIMITS:
        return {
            "file": USAGE_FILE_NAME,
            "item": "[profiles]",
            "text": (
                f"上限を上げるには、設定ウィンドウの AI タブで、このプロファイルの上限を変更してください（{USAGE_FILE_NAME} の [profiles]）。"
                "変更した値は次回の調査から適用されます（実行中の作業には影響しません）"
            ),
        }
    return {
        "file": USAGE_FILE_NAME,
        "item": f"[limits] {limit}",
        "text": (
            f"上限を上げるには、設定フォルダの {USAGE_FILE_NAME} の [limits] の {limit} を変更してください。"
            "変更した値は次回の調査から適用されます（実行中の作業には影響しません）"
        ),
    }


def limit_view(question: LimitQuestion) -> dict[str, Any]:
    wait = question.can_wait
    choices = [{"value": "stop", "label": "中止してレポートを作成"}]
    if wait:
        choices.insert(0, {"value": "continue", "label": "待機して続行"})
    return {
        "kind": KIND_LIMIT,
        "title": "上限に達しました",
        "limit": question.limit,
        "limit_text": f"{LIMIT_NAMES.get(question.limit, shown(question.limit))}：上限 {_number(question.value)}・現在 {_number(question.current)}",
        "can_wait": bool(wait),
        "max_wait_seconds": question.max_wait_seconds,
        "note": (
            "枠が空くまで待機して続行できます（待機中は LLM を呼び出しません）。"
            if wait else "待っても空かない上限です（1作業あたり・月の上限額）。［中止してレポートを作成］のみ選べます"
        ),
        "guidance": limit_guidance(question.limit),
        "choices": choices,
    }


def continue_view(question: ContinueQuestion) -> dict[str, Any]:
    return {
        "kind": KIND_CONTINUE,
        "title": "続行しますか？",
        "reason": question.kind,
        "rounds": int(question.rounds),
        "text": shown(question.text) or CONTINUE_TEXTS.get(question.kind, ""),
        "choices": [{"value": "continue", "label": "続行"}, {"value": "stop", "label": "中止してレポートを作成"}],
    }


CONNECT_PICK_CANCEL: Final = "cancel"  # 接続の一覧の答え「やめる」（これ以外の文字は受けない）


def connect_pick_view(rows: Sequence[dict[str, str]], preselected: Sequence[int], *, many: bool) -> dict[str, Any]:
    """接続する機器のチェックの一覧のカード（REQ-96）。各行は機器名・フォルダ・ホスト（呼ぶ側が ``shown`` を通した文字）。初めに選んでおく番号（0から）は
    ``preselected``（1台を頼まれて候補が複数なら空、複数を頼まれたなら全部）。画面は textContent だけで入れる（HTML にしない）。
    答えは、選んだ機器の番号（1から）の並び（``[{"device": 番号}]``）か、文字 ``cancel``（やめる）だけ（確かめは ``ai_asker``）。押すまで、接続の処理は呼ばれない。"""
    return {
        "kind": KIND_CONNECT_PICK,
        "title": "接続する機器を選んでください",
        "note": "複数の機器を頼まれたので、接続する機器を選んでください" if many else (
            "候補が1台見つかりました。接続する機器か確認してください" if len(rows) == 1 else "候補が複数見つかりました。接続する機器を選んでください"),
        "items": [{"name": row["name"], "folder": row["folder"], "host": row["host"]} for row in rows],
        "preselected": [int(index) for index in preselected if isinstance(index, int) and 0 <= index < len(rows)],
        "select_all_label": "すべて選ぶ",
        "connect_label": "{n} 台に接続",
        "cancel_label": "やめる",
        "cancel_value": CONNECT_PICK_CANCEL,
    }


# ---- 機器の一覧の一括登録（REQ-97。ADR-0047）。承認とは別の種類の問い：答えは決まった文字か、決まった形の dict だけ（確かめは ``ai_asker``）。押すまで、何も送らない・何も書かない
KIND_REGISTER_SEND: Final = "register_send"  # LLM へ送る文と送り先の確認（出すのは1つの頼みで1回）
KIND_REGISTER_TABLE: Final = "register_table"  # 読んだ表の確認（登録する行のチェック・機種を選ぶ・直してもらう・やめる）
KIND_UNDO_CONFIRM: Final = "undo_confirm"  # 登録を元に戻す確認
REGISTER_SEND_VALUE: Final = "send"
REGISTER_CANCEL_VALUE: Final = "cancel"
UNDO_VALUE: Final = "undo"
MAX_REVISE_CHARS: Final = 500  # 「直してもらう」の文の長さ（画面も同じ上限）


def shown_lines(text: object) -> str:
    """複数行の文を、切らずに（全文）画面に出す文字：改行は残し、1行ずつ、見えない文字を直す。人が確かめる「実際に送る文」に使う。"""
    value = text if isinstance(text, str) else ("" if text is None else str(text))
    return "\n".join(safe(line) for line in value.replace("\r\n", "\n").replace("\r", "\n").split("\n"))


REGISTER_COLUMNS_ACTION: Final = "columns"  # 送る前の確認の答え：送る列の選び直し（`{"action": "columns", "excluded": [[シート, 列], ...]}`。確かめは ``ai_asker``）
IMAGE_WARNING: Final = "画像には伏せ字が効きません。画像に写っているものはそのまま送ります"
IMAGE_ROWS_NOTE: Final = "画像から読んだ行です。名前・ホストを画像と見比べてください"
SEND_NOTE_TABLE: Final = "選んだ列は伏せずにそのまま送ります。送りたくない列は、チェックを外してください"
SEND_NOTE_OTHER: Final = "一覧は伏せずにそのまま送ります。送りたくない列があれば、［やめる］を押し、その列を消して渡し直してください"
IMAGE_MIMES: Final = {"image/png": "png", "image/jpeg": "jpeg"}


def register_warning_text(words: Sequence[str], *, table: bool = False) -> str:
    """送る文の中にパスワード・ユーザー名・鍵・コミュニティなどらしい語があるときの注意の1行（語が無ければ空）。送る文は変えない（注意を出すだけ）。
    表のとき（REQ-102）は、列のチェックを外せば送らないので、そう案内する。"""
    shown_words = "・".join(shown(word, 40) for word in words if word)
    if not shown_words:
        return ""
    tail = "送りたくない列は、チェックを外してください" if table else "送りたくなければ、［やめる］を押し、その列を消して渡し直してください"
    return f"パスワード・ユーザー名などらしい語があります（{shown_words}）。伏せずにそのまま送ります。{tail}"


def register_column_item(*, column: int, header: str, example: str, selected: bool, warning_words: Sequence[str]) -> dict[str, Any]:
    """送る前の確認の、列1つ（REQ-102）。注意の印（``warning``）は、パスワード・ユーザー名・鍵・コミュニティなどらしい列のとき、1行の説明つきで付く（外すかどうかは使う人が決める）。"""
    words = "・".join(shown(word, 40) for word in warning_words if word)
    return {"column": int(column), "header": shown(header, 80), "example": shown(example, 80), "selected": bool(selected),
            "warning": f"パスワード・ユーザー名などらしい列です（{words}）。送りたくなければ、チェックを外してください" if words else ""}


def image_data_url(mime: str, data: bytes) -> str:
    """確認の画面に出す画像の data: の URL（PNG・JPEG だけ。ほかは空）。送る画像と同じバイト列。"""
    kind = IMAGE_MIMES.get(mime)
    if kind is None or not data:
        return ""
    return f"data:image/{kind};base64," + base64.b64encode(data).decode("ascii")


def register_image_view(*, name: str, mime: str, data: bytes, width: int, height: int, sha256: str) -> dict[str, Any]:
    """送る画像1枚の見せ方（REQ-102）。``data_url`` は、確認の画面で見せるバイト列そのもの（メタデータを除き縮めて作り直した後のもの）。"""
    return {"name": shown(name, 255), "data_url": image_data_url(mime, data), "width": int(width), "height": int(height), "bytes": len(data),
            "sha256": shown(sha256, 64), "warning": IMAGE_WARNING}


def register_send_view(*, list_name: str, profile: str, model: str, destination: str, text: str, warning_words: Sequence[str],
                       omitted_rows: int, binding: str, columns: Sequence[dict[str, Any]] | None = None, image: dict[str, Any] | None = None,
                       reason: str = "") -> dict[str, Any]:
    """LLM に送る文と送り先の確認のカード（REQ-101・102）。``text`` は、実際に送る一覧の部分の全文（**伏せ字なし。何も捨てない。** 人が確かめるものと送るものは同じで、
    関所は、同じときだけ送る）。``warning_words`` があれば、注意の1行（``warning``）を出す（送る文は変えない）。
    ［送る］のときだけ、見せた内容の照合値（``binding``）を答えに付ける。送るかどうかは使う人が決める（［やめる］で何も送らない）。
    ``columns``（表のとき。シートごとの列の一覧）があれば、列のチェックを出す。チェックを変えると `{"action": "columns", "excluded": [[シート, 列], ...]}` を答えとして返し、
    本体が文・注意・照合値を作り直したカードを出し直す（選び直したら、［送る］は出し直した後のカードでだけ押せる）。``image``（画像のとき）は送る画像1枚。
    ``reason`` があるとき（送る列が1つも無いなど）は、送れない理由を出し、［送る］は押せない（``binding`` は空）。"""
    table = columns is not None
    return {
        "kind": KIND_REGISTER_SEND,
        "title": "機器の一覧を LLM に送ります",
        "note": "確認するまで、一覧の中身は送りません。次の文だけを、伏せずにそのまま送ります（1回の頼みで、この確認は1回です）",
        "list_name": shown(list_name, 255),
        "profile": shown(profile, 200),
        "model": shown(model, 200),
        "destination": shown(destination, 300),
        "text": shown_lines(text),
        "warning": register_warning_text(warning_words, table=table),
        "omitted_rows": int(omitted_rows),
        "send_note": SEND_NOTE_TABLE if table else SEND_NOTE_OTHER,
        "columns": [dict(sheet) for sheet in columns] if columns is not None else [],
        "columns_title": "送る列（チェックを外した列は、見出しも値も送りません。登録の値にも使いません）",
        "columns_action": REGISTER_COLUMNS_ACTION,
        "image": dict(image) if image is not None else None,
        "reason": shown(reason, 400),
        "send_label": "送る",
        "send_value": REGISTER_SEND_VALUE,
        "cancel_label": "やめる",
        "cancel_value": REGISTER_CANCEL_VALUE,
        "binding": binding,
    }


REGISTER_TABLE_NOTE: Final = "チェックを付けた機器だけを登録します（［登録］を押すまで、何も書きません）"


def _register_note(list_name: str) -> str:
    """確かめの表の説明。貼り付けた一覧は名前を出さない（人が自分で貼ったので、「一覧「貼り付けた一覧」を読みました」は要らない。画面で試して見つけた）。添えたファイルは名前を出す。"""
    if list_name == PASTED_NAME or list_name.strip() == "":
        return REGISTER_TABLE_NOTE
    return f"ファイル「{shown(list_name, 100)}」を読みました。{REGISTER_TABLE_NOTE}"


def register_table_view(*, list_name: str, rows: Sequence[dict[str, Any]], new_folders: Sequence[str], not_imported: Sequence[dict[str, Any]],
                        existing: Sequence[dict[str, Any]], missing_credentials: Sequence[dict[str, Any]], secret_columns: Sequence[str], omitted_rows: int,
                        revisions_left: int, undo_note: str, note: str = "", image: dict[str, Any] | None = None, blank_rows: int = 0,
                        folder_choices: Sequence[str] = (), blank_folder_rows: int = 0) -> dict[str, Any]:
    """読んだ表の確認のカード。各行の文字は、呼ぶ側が ``shown`` を通した文字。画面は textContent だけで入れる（HTML にしない）。
    答えは ``cancel`` か、`{"action": "register", "rows": [行の番号]}`・`{"action": "platform", "row": 行, "platform": "linux"|"cisco-ios"|""}`・
    `{"action": "platform_all", "platform": "linux"|"cisco-ios"}`（機種が空の行に、まとめて入れる。REQ-103。``blank_rows`` が1以上のときだけ ``bulk_platform`` を出す）・
    `{"action": "folder", "row": 行, "folder": "東京/本社"|""}`・`{"action": "folder_all", "folder": "東京/本社"}`（REQ-106：入れるフォルダが決まらない行に、
    今あるフォルダ（``folder_choices``）か新しいフォルダの名前を入れる。``blank_folder_rows`` が1以上のときだけ ``bulk_folder`` を出す）・
    `{"action": "revise", "text": 文}`（確かめは ``ai_asker``）。注意の印の付いた行（``flagged``）は、初めは選ばない。"""
    view: dict[str, Any] = {
        "kind": KIND_REGISTER_TABLE,
        "title": "登録する機器を確認してください",
        "note": note or _register_note(list_name),
        "rows": list(rows),
        "new_folders": list(new_folders),
        "not_imported": list(not_imported),
        "existing": list(existing),
        "missing_credentials": list(missing_credentials),
        "secret_columns": [shown(name, 100) for name in secret_columns],
        "omitted_rows": int(omitted_rows),
        "revisions_left": int(revisions_left),
        "revise_placeholder": "例：大阪は別のフォルダにして／fw で始まる機器は除いて",
        "revise_label": "直してもらう",
        "register_label": "{n} 台を登録",
        "cancel_label": "やめる",
        "undo_note": undo_note,
        "image": dict(image) if image is not None else None,  # 画像から読んだ行のとき（REQ-102）：表のそばに出す画像（送ったものと同じバイト列）
        "image_note": IMAGE_ROWS_NOTE if image is not None else "",
    }
    if blank_rows > 1:  # REQ-103（1行だけのときは行の欄で選べば足りるので出さない。画面で試して見つけた：同じ選ぶ欄が上下に2つ出て分かりにくかった）：機種が空の行が1つ以上あるときだけ、「登録しない行」の上に、まとめて機種を入れる欄を出す
        view["bulk_platform"] = {"count": int(blank_rows), "label": f"まとめて機種を指定（機種が空の {int(blank_rows)} 行）："}
    view["folder_choices"] = list(folder_choices)  # REQ-106：選べる今のフォルダ（「東京/本社」の形）。新しいフォルダの名前は、画面で書いて選ぶ
    view["new_folder_label"] = "（新しいフォルダの名前を書く）"
    view["new_folder_placeholder"] = "例：東京/本社"
    if blank_folder_rows > 1:  # REQ-106（1行だけのときは出さない）：フォルダが決まらない行が1つ以上あるときだけ、まとめてフォルダを入れる欄を出す
        view["bulk_folder"] = {"count": int(blank_folder_rows), "label": f"まとめてフォルダを指定（フォルダが決まらない {int(blank_folder_rows)} 行）："}
    return view


def undo_confirm_view(*, devices: Sequence[str], folders: Sequence[str], keep: Sequence[str], lines: Sequence[str] = (), title: str = "") -> dict[str, Any]:
    """登録を元に戻す確認のカード。戻す物（機器・フォルダ）と、残す物（理由つき）を見せる。［元に戻す］を押すまで、何も消さない。
    REQ-98：直前の AI からの機器一覧の変更（編集・複製・移動・削除・フォルダの操作）を戻すときは、``lines``（戻す変更の行。例：「sw1 のホスト 192.0.2.21 → 192.0.2.11」）と
    ``title``（「さっきの変更を元に戻します」）を渡す（``lines`` があるときは、戻す物の見出しも変わる）。今の欄はそのまま。"""
    view = {
        "kind": KIND_UNDO_CONFIRM,
        "title": shown(title, 200) if title else "さっきの登録を元に戻します",
        "note": "次の変更を戻します。それ以外の変更は戻しません" if lines else "次の物を、機器一覧から消します。それ以外の変更は戻しません",
        "devices": [shown(name, 200) for name in devices],
        "folders": [shown(path, 300) for path in folders],
        "keep": [shown(text, 400) for text in keep],
        "note_session": "元に戻せるのは、この1回だけです。アプリを終えると戻せなくなります",
        "undo_label": "元に戻す",
        "undo_value": UNDO_VALUE,
        "cancel_label": "やめる",
        "cancel_value": REGISTER_CANCEL_VALUE,
    }
    if lines:
        view["lines"] = [shown(text, 400) for text in lines]
    return view


# ---- 機器一覧の編集の確かめの表（REQ-98）。承認とは別の種類の問い：答えは決まった文字か、決まった形の dict だけ（確かめは ``ai_asker``）。押すまで、devices.json に何も書かない
KIND_EDIT_TABLE: Final = "edit_table"
EDIT_CANCEL_VALUE: Final = "cancel"


def edit_table_view(*, op: str, title: str, note: str, rows: Sequence[dict[str, Any]], exclusive: bool, dests: Sequence[str], dest_label: str, dest_chosen: int | None,
                    problem: str, run_label: str, confirm_note: str, undo_note: str, whole_delete: bool, notes: Sequence[str] = ()) -> dict[str, Any]:
    """機器一覧の編集の確かめの表のカード。各行（``rows``）は、題・変わる欄（見出し・今の値・新しい値）・中身の行・印・理由・チェックの状態を持ち、文字は呼ぶ側が ``shown`` を通した文字。
    画面は textContent だけで入れる（HTML にしない）。答えは ``cancel`` か、`{"action": "select"|"run", "rows": [行の番号（0から）], "dest": 番号か null}`
    （``select`` は、チェック・移す先を選び直した知らせ。本体が表を作り直して出し直す。確かめは ``ai_asker``）。``run_label`` の ``{n}`` は、選んだ行の数に画面が直す。
    ``exclusive`` なら行は1つだけ選べる（フォルダの候補）。``whole_delete`` は、中身のあるフォルダを中身ごと消す表（「中身ごと消えます」を目立たせる）。"""
    return {
        "kind": KIND_EDIT_TABLE,
        "op": op,
        "title": shown(title, 200),
        "note": shown(note, 400),
        "rows": list(rows),
        "exclusive": bool(exclusive),
        "dests": [shown(text, 300) for text in dests],
        "dest_label": shown(dest_label, 100),
        "dest_chosen": dest_chosen if isinstance(dest_chosen, int) and 0 <= dest_chosen < len(dests) else None,
        "problem": shown(problem, 400),
        "run_label": shown(run_label, 200),
        "cancel_label": "やめる",
        "cancel_value": EDIT_CANCEL_VALUE,
        "confirm_note": shown(confirm_note, 400),
        "undo_note": shown(undo_note, 400),
        "whole_delete": bool(whole_delete),
        "notes": [shown(text, 400) for text in notes],
    }


def edit_row_item(*, index: int, title: str, lines: Sequence[tuple[str, str, str]], details: Sequence[str], note: str, error: str, mark: str, checked: bool) -> dict[str, Any]:
    """確かめの表の行1つ（文字は ``shown`` を通す）。error があれば選べない（``selectable`` が偽）。mark は、LLM の許可・承認の決まりが変わる行の印。"""
    return {
        "index": int(index),
        "title": shown(title, 300),
        "lines": [{"label": shown(label, 60), "before": shown(before, 300), "after": shown(after, 300)} for label, before, after in lines],
        "details": [shown(text, 400) for text in details],
        "note": shown(note, 200),
        "error": shown(error, 600),
        "mark": shown(mark, 200),
        "checked": bool(checked) and not error,
        "selectable": not error,
    }


def ai_question_view(question: AiQuestionSet, *, app: bool = False) -> dict[str, Any]:
    """AI の質問のカード（REQ-73。ADR-0038）。問いと選択肢は LLM が作った文なので、見えない文字を直し、上限（問い200・選択肢100）で切る。
    画面は textContent だけで入れる（HTML にしない）。「その他（自由に書く）」と「（おすすめ）」の文はここで渡す（AI の答えには入れない）。
    選んだ状態の既定は作らない（おすすめも、選ばれていない状態で出す）。答えは、問いごとの `{"choice": 番号}` か `{"other": 文}` の並び（``ai_answer``）。"""
    view: dict[str, Any] = {
        "kind": KIND_AI_QUESTION,
        "title": "AI からの質問",
        "phase": question.phase,
        "number": int(question.number),
        "questions": [
            {
                "text": shown(item.text, MAX_QUESTION_CHARS),
                "choices": [shown(choice, MAX_CHOICE_CHARS) for choice in item.choices],
                "recommended": item.recommended if item.recommended is not None and 1 <= item.recommended <= len(item.choices) else None,
            }
            for item in question.questions
        ],
        "other_label": OTHER_LABEL,
        "recommended_mark": RECOMMENDED_MARK,
    }
    if app:  # アプリの操作についての質問（REQ-96。画面が「調べる前の質問」の文を出さない）。調査の質問の形は今のまま（この欄は足さない）
        view["app"] = True
    return view


# ---------------------------------------------------------------- 進み具合の知らせ


def cost_text(cost_yen: float, unpriced: int) -> str:
    """料金の目安（作業記録から数えた円の合計と、料金が分からない呼び出しの数）。"""
    text = f"約 {cost_yen:.2f} 円"
    if unpriced:
        text += f"（料金が不明な呼び出し {unpriced} 回は含みません）"
    return text


def usage_text(usage: pg.LlmUsage | None) -> str:
    """主のプロファイルの、縛り方に合わせた今月の使用量の1行（取れなかったときは空）。REQ-62。"""
    if usage is None:
        return ""
    return usage_line(usage.kind, usage.limit_value, usage.calls, usage.tokens, usage.cost_yen, usage.tokens_known)


def month_text(kind: str, limit_value: float | int | None, calls: int, tokens: int, cost_yen: float, tokens_known: bool = True) -> str:
    """状況の行の「今月 M／上限」（縛り方に合わせる。縛らないときは「今月 M」だけ）。REQ-86。"""
    if kind == "none":
        return f"今月 {tokens_text(tokens)}トークン" if tokens_known else f"今月 {calls:,}回"
    return usage_line(kind, limit_value, calls, tokens, cost_yen, tokens_known)


def calls_line(calls: int, usage: pg.LlmUsage | None) -> str:
    """状況の行の1つ目：「呼び出し N 回（今月 M／上限）」。使用量が取れないときは「呼び出し N 回」だけ。REQ-86。"""
    if usage is None:
        return f"呼び出し {calls} 回"
    month = month_text(usage.kind, usage.limit_value, usage.calls, usage.tokens, usage.cost_yen, usage.tokens_known)
    return f"呼び出し {calls} 回（{month}）"


def status_detail(state: dict[str, Any] | None) -> list[dict[str, str]]:
    """詳しいレポートの先頭に出す、状況の行から消した値（承認必須を無効にしている項目・承認単位・送信先と接続先・ラウンド・推定料金）。REQ-86。
    ADR-0015 決定4：承認必須を無効にしている項目は、いちばん先に置く。"""
    if state is None:
        return []
    off = "・".join(state["must_off"]) if state["must_off"] else "なし"
    rows = [{"label": "承認必須を無効にしている項目", "text": off}, {"label": "承認単位", "text": state["unit"]}]
    if state.get("targets_text"):
        rows.append({"label": "LLM の送り先", "text": f"{state['targets_text']}（接続先の機器：{state['destination'] or '（不明）'}）"})
    else:
        rows.append({"label": "LLM の送り先", "text": f"{state['profile']}（接続先：{state['destination'] or '（不明）'}）"})
    rows.append({"label": "ラウンド", "text": f"{state['rounds']}/{state['max_rounds']}"})
    rows.append({"label": "推定料金", "text": state["cost_text"]})
    return rows


def step_view(step: pg.StepProgress) -> dict[str, Any]:
    return {
        "number": step.number, "phase": step.phase, "phase_text": PHASE_TEXT.get(step.phase, step.phase),
        "command": shown(step.command), "category": step.category, "category_label": shown(step.category_label) or "分類なし",
        "marks": [shown(mark) for mark in step.marks], "opaque": bool(step.opaque), "llm_judgment": shown(step.llm_judgment),
        "sent": step.sent, "sent_text": STEP_SENT_TEXT.get(step.sent, step.sent),
        "result": step.result, "result_text": STEP_RESULT_TEXT.get(step.result, ""),
        "reason": shown(step.reason), "log_file": shown(step.log_file) if step.log_file else "",
        "log_chars": step.log_chars, "withheld": bool(step.withheld), "standing": shown(step.standing),
        "badge": step_badge(step.sent, step.result),
    }


def targets_view(targets: tuple[pg.LlmTarget, ...]) -> list[dict[str, Any]]:
    """役割・部品ごとの送り先（主と違う送り先があるときだけ入る。REQ-57）。代わりに呼ぶ先は ``substituted`` が真。"""
    return [
        {"label": shown(target.label), "name": shown(target.name), "destination": shown(target.destination),
         "substituted": bool(target.substituted), "text": shown(target.text())}
        for target in targets
    ]


def targets_line(targets: list[dict[str, Any]]) -> str:
    """「strong 〈名前〉（接続先）／fast 〈名前〉（接続先）」（代わりに呼ぶ先には「（代わり）」）。無ければ空。"""
    return "／".join(item["text"] for item in targets)


def state_view(state: pg.StateProgress, *, profile_name: str = "", destination: str = "") -> dict[str, Any]:
    stage_label = STAGE_LABELS.get(state.stage, state.stage)
    targets = targets_view(state.llm_targets)
    return {
        "stage": state.stage, "stage_label": stage_label, "unit": unit_display(state.unit),
        "must_off": [shown(item) for item in state.must_off],
        "targets": targets, "targets_text": targets_line(targets),
        "profile": shown(profile_name or state.llm_profile), "destination": shown(destination),
        "calls": state.calls, "rounds": state.rounds, "max_rounds": state.max_rounds,
        "cost_yen": state.cost_yen, "unpriced_calls": state.unpriced_calls,
        "cost_text": cost_text(state.cost_yen, state.unpriced_calls),
        "usage_text": usage_text(state.usage),
        "calls_line": calls_line(state.calls, state.usage),  # REQ-86：状況の行の1つ目
    }


def ai_shell_view(item: pg.AiShellProgress) -> dict[str, Any]:
    """AI 用のシェルの様子（REQ-63）：確かめが通らなかった理由（全部人の承認にした）・抜けられない帯の文・引き継ぐ設定がオンであること。
    ``lines`` は、画面の状態の帯にそのまま並べる文。``nonce`` は、抜けられなかったときだけ入る（画面が覚えて、次の作業で使う）。"""
    lines: list[str] = []
    if item.problem and getattr(item, "log_paused", False):  # REQ-79：端末ログの一時停止で確かめられない（「使用できません」とは出さない）
        lines.append(shown(item.problem))
    elif item.problem:
        lines.append(f"AI 用シェルを使用できません：{shown(item.problem)}（{AI_SHELL_MANUAL_TEXT}）")
    if item.stuck:
        lines.append(shown(item.banner) or AI_SHELL_STUCK_TEXT)
    if item.inherit_env:
        lines.append("AI 用シェルにユーザーの環境変数を引き継いでいます（安全性を下げた設定です）")
    if item.load_rc:
        lines.append("AI 用シェルでユーザーのシェル設定を読み込んでいます（安全性を下げた設定です。クリーンな sh は使用しません）")
    if item.standing_count > 0 and item.phase == "start":
        lines.append(f"許可リスト：{item.standing_count} 件が有効です")
    return {
        "kind": KIND_AI_SHELL, "phase": item.phase, "form": item.form, "started": bool(item.started), "problem": shown(item.problem),
        "stuck": bool(item.stuck), "banner": shown(item.banner), "nonce": item.nonce if item.stuck else "",
        "inherit_env": bool(item.inherit_env), "load_rc": bool(item.load_rc), "standing_count": int(item.standing_count), "lines": lines,
        "log_paused": bool(getattr(item, "log_paused", False)),
    }


def hop_view(item: pg.HopProgress) -> dict[str, Any]:
    """乗り込みの様子（REQ-65）。lines は、画面の状態の帯にそのまま並べる文：乗り込み中・待ちの文・失敗・戻れなかったときの帯の文。"""
    lines: list[str] = []
    route = getattr(item, "route", "")
    if item.phase == "entered":
        where = "・新しいタブ" if route == "tab" else ""  # REQ-67：登録の経路で開いた新しいタブ
        lines.append(f"乗り込み中：{shown(item.dest)}（元：{shown(item.source)}{where}）")
    elif item.phase in ("waiting", "failed", "fallback", "hostkey", "lost", "devices"):
        lines.append(shown(item.text))
    elif item.phase in ("stuck", "midway"):
        lines.append(shown(item.banner or item.text))
    return {
        "kind": KIND_HOP, "phase": item.phase, "source": shown(item.source), "dest": shown(item.dest), "wait": item.wait, "route": route,
        "active": item.phase in ("entered", "waiting", "stuck", "midway", "hostkey"),
        "warning": item.phase in ("stuck", "midway", "failed", "fallback", "hostkey", "lost"), "lines": lines,
    }


def _ai_question_progress_text(item: pg.AiQuestionProgress) -> str:
    """進み具合の1行の文：「AI が質問しました：問い…」「答え：…」「答えられる人がいないため停止しました」。"""
    if item.kind == pg.AI_QUESTION_ASKED:
        return shown("AI が質問しました：" + " / ".join(item.questions))
    if item.kind == pg.AI_QUESTION_ANSWERED:
        return shown("答え：" + " / ".join(item.answers))
    return "答えられる人がいないため停止しました"


def progress_view(item: pg.Progress, *, profile_name: str = "", destination: str = "") -> dict[str, Any]:
    """進み具合の知らせ1件を、画面の知らせ（``section`` つき）にする。"""
    section = pg.section_of(item)
    if isinstance(item, pg.RequestProgress):
        return {
            "section": section, "ask": shown(item.ask), "device": shown(item.device), "profile": shown(item.profile),
            "purpose": shown(item.purpose), "conditions": [shown(text) for text in item.conditions],
            "kind": item.kind, "notice": shown(item.notice),  # REQ-83：変更の依頼のときの、最初の知らせの文
        }
    if isinstance(item, pg.StateProgress):
        return {"section": section, **state_view(item, profile_name=profile_name, destination=destination)}
    if isinstance(item, pg.StepProgress):
        return {"section": section, **step_view(item)}
    if isinstance(item, pg.SubstitutionProgress):  # 決めたプロファイルへ送れないので主で代わりに呼んだ知らせ（手の一覧には入れない）
        return {"section": section, "kind": KIND_SUBSTITUTED, "part": item.part, "role": item.role, "text": shown(item.text)}
    if isinstance(item, pg.AiQuestionProgress):  # REQ-73：AI の質問・答え（進み具合の一覧に1行。手の一覧には入れない）
        return {
            "section": section, "kind": KIND_AI_QUESTION, "state": item.kind, "phase": item.phase, "number": int(item.number),
            "questions": [shown(text, MAX_QUESTION_CHARS) for text in item.questions],
            "answers": [shown(text, MAX_QUESTION_CHARS) for text in item.answers],
            "text": _ai_question_progress_text(item),
        }
    if isinstance(item, pg.RagProgress):  # REQ-75：AI が案件資料を検索した・検索の様子（進み具合の一覧に1行。手の一覧には入れない）
        return {"section": section, "kind": KIND_RAG, "state": item.kind, "count": int(item.count), "text": shown(item.line(), MAX_RAG_CHARS)}
    if isinstance(item, pg.NoticeProgress):  # REQ-86：会話の欄の知らせ（手の一覧には入れない）
        return {
            "section": section, "kind": KIND_NOTICE, "notice_kind": item.kind, "level": item.level if item.level in ("info", "warning") else "info",
            "text": shown(item.text, MAX_RAG_CHARS), "before": shown(item.before), "after": shown(item.after),
            "handed": int(item.handed), "skipped": int(item.skipped),
        }
    if isinstance(item, pg.HopProgress):  # REQ-65：乗り込みの様子。状態の帯の本体は置き換えない
        return {"section": SECTION_AI_HOP, **hop_view(item)}
    if isinstance(item, pg.AiShellProgress):  # REQ-63：状態の帯の本体（承認の段階など）は置き換えず、AI 用のシェルの様子の知らせとして出す
        return {"section": SECTION_AI_SHELL, **ai_shell_view(item)}
    if isinstance(item, pg.ApprovalProgress):
        how = {"approve": "承認されました", CHOICE_ALWAYS: "今後も許可されました（許可リストに追加。次回から同じパターンは承認なしで送信します）", "decline": "拒否されました"}.get(item.answer, "確認できる人がいないため停止しました")
        return {"section": section, "command": shown(item.command), "asked": bool(item.asked), "answer": item.answer, "text": how}
    if isinstance(item, pg.QuestionProgress):
        how = {"continue": "続行します", "stop": "中止してレポートを作成します"}.get(item.answer, "確認せずに停止しました")
        return {"section": section, "kind": item.kind, "text": shown(item.text), "answer": item.answer, "answer_text": how}
    return {"section": section, "made_by": item.made_by, "conclusion": shown(item.conclusion, MAX_REPORT_CHARS), "exit_code": item.exit_code,
            "stop_reason": item.stop_reason}


# ---------------------------------------------------------------- 報告


def _step_text(step: StepRecord) -> str:
    parts = [PHASE_TEXT.get(step.phase, step.phase), step.category_label or "分類なし"]
    if step.marks:
        parts.append("フラグ：" + "・".join(step.marks))
    if step.opaque:
        parts.append("内容を判定できない実行")
    if step.llm_judgment:
        parts.append("LLM の判定")
    if step.standing:
        parts.append(step.standing)
    parts.append(STEP_SENT_TEXT.get(step.sent, step.sent))
    result = STEP_RESULT_TEXT.get(step.result, "")
    if result:
        parts.append(result)
    if step.withheld:
        parts.append("出力は LLM に送信していません")
    return "・".join(parts)


def report_view(report: Report) -> dict[str, Any]:
    """報告の画面用の中身。layout が、画面に描く並び（結論→表→未解明→次の対応→乗り込み→詳しい根拠。REQ-77）。ほかの欄は今までどおり残す。"""
    layout = build_layout(report, line=shown, text=shown_text)
    # 色の調子は、値（結果の状態）を見てコードが決める。知らない状態は「未確認」と同じ黄にする（例外で終わりの知らせを止めない）
    for row in layout["rows"]:
        row["tone"] = STATUS_TONES.get(row.get("status", ""), TONE_WARN)
    layout["achievement"]["tone"] = STATUS_TONES.get(layout["achievement"].get("status", ""), TONE_WARN)
    for item in layout["criteria"]:
        item["tone"] = STATUS_TONES.get(item.get("status", ""), TONE_WARN)
    return {
        "layout": layout,
        "conclusion": shown(report.conclusion, MAX_REPORT_CHARS),
        "evidence": [{"fact_id": item.fact_id, "command": shown(item.command), "statement": shown(item.statement)} for item in report.evidence],
        "criteria": [{"id": item.id, "text": shown(item.text), "satisfied": bool(item.satisfied)} for item in report.criteria_results],
        "unknowns": [shown(text) for text in report.unknowns],
        "next_steps": [shown(text) for text in report.next_steps],
        "made_by": report.made_by, "stopped_by_limit": bool(report.stopped_by_limit), "intro": shown(report.intro),
        "task_id": report.task_id,
        "hops": [shown(item.line()) for item in getattr(report, "hops", ())],  # 乗り込みの記録（REQ-79。入った機器・道・プロンプトの確かめ・戻ったか。無ければ空）
    }


def outcome_view(outcome: InvestigateOutcome) -> dict[str, Any]:
    """流れの結果（終了コード・終わり方・報告）。報告が無いとき（中止・断った・失敗）は ``report`` が None。"""
    return {
        "exit_code": outcome.exit_code, "end_kind": outcome.end_kind, "end_text": END_TEXTS.get(outcome.end_kind, shown(outcome.end_kind)),
        "end_badge": end_badge(outcome.end_kind, outcome.report),
        "stop_text": shown(outcome.stop_text), "detail": shown(human_detail(outcome.detail or "")), "task_id": outcome.task_id or "",
        "report": report_view(outcome.report) if outcome.report is not None else None,
        "steps": [step_view_of_record(step) for step in outcome.steps],
        "notices": [shown(text) for text in outcome.notices],
    }


def step_view_of_record(step: StepRecord) -> dict[str, Any]:
    return {
        "number": step.number, "phase": step.phase, "command": shown(step.command), "category_label": shown(step.category_label) or "分類なし",
        "marks": [shown(mark) for mark in step.marks], "opaque": bool(step.opaque), "llm_judgment": shown(step.llm_judgment),
        "sent": step.sent, "sent_text": STEP_SENT_TEXT.get(step.sent, step.sent), "result": step.result,
        "result_text": STEP_RESULT_TEXT.get(step.result, ""), "reason": shown(step.reason), "withheld": bool(step.withheld),
        "standing": shown(step.standing), "summary": shown(_step_text(step)), "badge": step_badge(step.sent, step.result),
    }


def report_text(
    *, device: str, ask: str, state: dict[str, Any] | None, steps: list[dict[str, Any]], approvals: list[dict[str, Any]],
    questions: list[dict[str, Any]], outcome: dict[str, Any] | None, substitutions: list[dict[str, Any]] | None = None,
) -> str:
    """コピー・書き出しに使う報告のテキスト。見出しの名前は CLI と同じ。並びは 依頼→報告→状態の帯→進み具合→承認→質問（REQ-77。報告を先に）。報告の部分は CLI の出力と同じ文字（report_layout）。中身は、画面に出した文（見えない文字は直した後）。"""
    label = pg.SECTION_LABELS
    rows: list[str] = [f"【{label[pg.SECTION_REQUEST]}】", f"機器：{shown(device)}", f"依頼：{shown(ask)}", ""]
    detail = status_detail(state)  # REQ-86：状況の行から消した値を、詳しいレポートの先頭に出す（ADR-0015 決定4：承認必須の無効は先頭）
    if detail:
        rows.append("【状況の詳細】")
        rows += [f"{item['label']}：{item['text']}" for item in detail]
        rows.append("")
    # 報告を先に出す（REQ-77。結論→確かめた項目→未解明の点→推奨する次の対応→詳しい根拠。CLI の出力と同じ並び・同じ文字）。状態の帯・進捗・承認・質問は、その後
    rows.append(f"【{label[pg.SECTION_REPORT]}】")
    if outcome is None:
        rows.append("（まだ終了していません）")
    else:
        rows.append(f"終了状態：{outcome['end_text']}（終了コード {outcome['exit_code']}）")
        if outcome["stop_text"]:
            rows.append(f"停止理由：{outcome['stop_text']}")
        report = outcome["report"]
        if report is not None:
            rows += ["", layout_text(report["layout"]), f"作業 ID：{report['task_id']}"]
        elif outcome["detail"]:
            rows.append(f"理由：{outcome['detail']}")
    rows.append("")
    rows.append(f"【{label[pg.SECTION_STATE]}】")
    if state is not None:
        off = "・".join(state["must_off"]) if state["must_off"] else "なし"
        rows.append(f"承認モード：{state['stage_label']}　承認単位：{state['unit']}　承認必須を無効にしている項目：{off}")
        if state.get("targets_text"):  # 主と違う送り先があるときは、使う先を全部（REQ-57）
            rows.append(f"LLM：{state['targets_text']}　接続先の機器：{state['destination'] or '（不明）'}")
        else:
            rows.append(f"LLM：{state['profile']}　接続先：{state['destination'] or '（不明）'}")
        rows.append(f"LLM 呼び出し：{state['calls']} 回　ラウンド：{state['rounds']}/{state['max_rounds']}　推定料金：{state['cost_text']}")
        if state.get("usage_text"):
            rows.append(f"使用量：{state['usage_text']}")
    else:
        rows.append("（なし）")
    rows += ["", f"【{label[pg.SECTION_PROGRESS]}】"]
    rows += [item["text"] for item in substitutions or []]
    for step in steps:
        marks = f"　フラグ：{'・'.join(step['marks'])}" if step["marks"] else ""
        extra = (("　内容を判定できない実行" if step["opaque"] else "") + (f"　LLM の判定：{step['llm_judgment']}" if step["llm_judgment"] else "")
                 + (f"　{step['standing']}" if step.get("standing") else ""))
        tail = f"　実行結果：{step['result_text']}" if step["result_text"] else ""
        reason = f"　理由：{step['reason']}" if step["reason"] else ""
        rows.append(f"{step['number']}. {step['command']}　{step['category_label']}{marks}{extra}　{step['sent_text']}{tail}{reason}")
    if not steps:
        rows.append("（なし）")
    rows += ["", f"【{label[pg.SECTION_APPROVAL]}】"]
    rows += [f"{item['command']}：{item['text']}" for item in approvals] or ["（なし）"]
    rows += ["", f"【{label[pg.SECTION_QUESTION]}】"]
    rows += [f"{item['text']}：{item['answer_text']}" for item in questions] or ["（なし）"]
    text = "\n".join(rows)
    return text if len(text) <= MAX_REPORT_CHARS * 2 else text[: MAX_REPORT_CHARS * 2] + "\n…（長いため、ここまでを表示）"


# ---------------------------------------------------------------- 再起動の後の記録


def unfinished_view(task: UnfinishedTask) -> dict[str, Any]:
    """再起動の後に見せる、終わっていない作業1件。送れたか不明なものは ``unknown`` を真にして目立たせる。続きから動かすためのものは何も入れない。"""
    if not task.readable:
        return {"task_id": task.task_id, "readable": False, "problem": shown(task.problem), "device": "", "ask": "", "sent": [], "memo": [],
                "has_unknown": False, "started_at": "", "last_at": "", "omitted": 0}
    return {
        "task_id": task.task_id, "readable": True, "problem": "", "device": shown(task.device), "ask": shown(task.ask),
        "started_at": task.started_at, "last_at": task.last_at, "entrance": task.entrance,
        "sent": [
            {
                "command": shown(item.command), "state": item.state, "unknown": item.state in (UNKNOWN, SENDING_ONLY),
                "text": {"sent": "送信済み", UNKNOWN: "送信結果不明", SENDING_ONLY: "送信結果不明（「送信します」と記録した後、記録が途切れています）"}.get(
                    item.state, item.state),
            }
            for item in task.sent
        ],
        "memo": [shown(text) for text in task.memo], "has_unknown": task.has_unknown, "omitted": task.omitted,
        "notice": "CLI で実行中の作業の可能性があります。作業は再開しません。送信したコマンドの結果は、機器の画面と端末ログで確認してください",
    }


__all__ = [
    "KIND_APPROVAL",
    "KIND_CONTINUE",
    "KIND_EDIT_TABLE",
    "KIND_HANDOVER",
    "KIND_LIMIT",
    "KIND_REGISTER_SEND",
    "KIND_REGISTER_TABLE",
    "KIND_UNDO_CONFIRM",
    "KIND_SEND_UNKNOWN",
    "KIND_STALL",
    "KIND_TARGET",
    "approval_view",
    "continue_view",
    "cost_text",
    "cut",
    "edit_row_item",
    "edit_table_view",
    "handover_view",
    "limit_guidance",
    "limit_view",
    "long_stall_view",
    "outcome_view",
    "progress_view",
    "image_data_url",
    "register_column_item",
    "register_image_view",
    "register_send_view",
    "register_table_view",
    "report_text",
    "send_unknown_view",
    "shown",
    "state_view",
    "step_view",
    "target_mismatch_view",
    "undo_confirm_view",
    "unfinished_view",
]
