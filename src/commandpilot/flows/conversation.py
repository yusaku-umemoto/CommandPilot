"""会話（REQ-86。ADR-0042 決定1）：1つのタブの AI の欄が持つ、続けて質問できるやり取り。

- **会話は作業記録でつなぐ**。作業の最初の行（``request_received``）に、会話の id（``conversation_id``）・前の作業の ID（``previous_task_id``）・何番目の依頼か（``turn``）を足す。
  機器ごとの会話の一覧と1つの会話の中身は、作業記録（``data/tasks/*.jsonl``）から**毎回計算する**（状態を別に保存しない。ADR-0022 決定1）
- **続けての質問は新しい作業**。前の作業の調査メモの事実・調べた機器・完了の条件（と満たしたか）を引き継ぐ（``Handoff``）。**LLM の生の履歴は積まない**。
  止まった作業を途中から動かすことはしない（ADR-0022 決定3）
- **引き継ぎの長さ**（Claude の判断。決定者に未確認）：事実は 4,000 文字・40 件まで（根拠のコマンドは、調査メモに見せる長さ〈80文字〉で数える）。超えたら、前の報告の根拠にした事実を先に残し、残りは新しい順に残す。
  残せなかった古い事実は捨て、「古い N 件は引き継いでいません」の注記を1件足す。LLM で要約はしない（呼び出しと費用を増やさない）。
  引き継ぐのは**直前の作業のメモだけ**（そのメモに、前の前から引き継いだ事実も入っているので、長さは伸び続けない）
- **送り先の決まり**（ADR-0017）：事実の出元の機器のフォルダが、続けての質問で使うプロファイルを許していないときは、その事実を引き継がない（外した件数は注記に出す）
- **引き継がないもの**：打ったコマンドの重なりを確かめる一覧（機器の状態が変わっているかもしれないため）・承認の覚え・上限の数

作業記録に書いた文は、書くときに伏せ字を通してある。ここでは機器・LLM の出力を足さない（読むだけ。記録は書かない）。
このファイルは investigate.py から import される（``Handoff`` と印の文字）ため、investigate を先頭で import しない（報告の読み直しは必要なときに import する）。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from commandpilot.flows.report_layout import achievement
from commandpilot.parts.memo import command_fact_chars
from commandpilot.tasks import unfinished
from commandpilot.tasks.record import TASKS_DIR_NAME, TaskRecord, TaskRecordError, is_task_id, new_task_id

MARK_PREVIOUS: Final = "［前の依頼］"  # 引き継いだ事実の根拠のコマンドの先頭に付ける印
MAX_FACTS: Final = 40  # 引き継ぐ事実の数の上限（Claude の判断）
MAX_FACT_CHARS: Final = 4_000  # 引き継ぐ事実の文字数の上限（調査メモの上限 8,000 文字の半分）
LIST_LIMIT: Final = 10  # 前の会話の一覧に出す数
TITLE_CHARS: Final = 60
SUMMARY_CHARS: Final = 160  # 前の依頼の要約（結論の初めの2文）の長さ
ANSWER_CONCLUSION_CHARS: Final = 1200  # 答えの結論（全文）の長さの上限
ANSWER_ITEM_CHARS: Final = 300  # 答えの「わかったこと」などの1項目の長さの上限
ANSWER_ITEMS: Final = 8  # 答えに出す「わかったこと」などの項目の数の上限（残りは［詳しいレポート］）

EVENT_REQUEST: Final = "request_received"
EVENT_FINISHED: Final = "task_finished"
EVENT_CLOSED: Final = "task_closed"
EVENT_FACT: Final = "memo_added"
EVENT_REPORT: Final = "report_issued"
EVENT_INTAKE: Final = "intake_done"  # 依頼の整理の結果（会話の id があるときだけ書く）
EVENT_BASE_INFO: Final = "device_info_text"  # 基本情報の中身（会話の id があるときだけ書く）
EVENT_STOPPED: Final = "flow_stopped"
EVENT_HANDOFF: Final = "handoff_received"  # 前の依頼から引き継いだ
EVENT_BASE_INHERITED: Final = "base_info_inherited"

END_UNFINISHED: Final = "unfinished"
END_CLOSED: Final = "closed"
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
    END_UNFINISHED: "終わっていない作業です（再起動などで止まりました）",
    END_CLOSED: "記録を閉じた作業です",
}
NO_REASON_TEXT: Final = "理由の記録はありません"

_TAG = re.compile(r"^\[([^\]]+)\]\s")
_SENTENCE_END = re.compile(r"(?:(?<=[。!?！？])|(?<=\.)(?=\s|$))\s*")  # 「.」は後ろが空白か終わりのときだけ文の終わり（「192.0.2.1」「8.8.8.8」の途中で切らない。決定者が画面で見つけた）


def new_conversation_id() -> str:
    """会話の id を作る。形は「C」＋作業の ID と同じ形（例 C20261130-101500-ab12）。"""
    return "C" + new_task_id()[1:]


# --- 引き継ぐもの ---


@dataclass(frozen=True)
class HandoffFact:
    """前の依頼から引き継ぐ事実1件。command は印（［前の依頼］）つきの出元のコマンド。"""

    statement: str
    command: str


@dataclass(frozen=True)
class PreviousCondition:
    id: str
    text: str
    satisfied: bool = False


@dataclass(frozen=True)
class PreviousSummary:
    """前の依頼の要点（依頼の整理の部品の入力 ``previous_request`` の元）。"""

    ask: str
    purpose: str = ""
    conditions: tuple[PreviousCondition, ...] = ()
    devices: tuple[str, ...] = ()

    def to_input(self) -> dict[str, Any]:
        return {
            "ask": self.ask, "purpose": self.purpose, "devices": list(self.devices),
            "conditions": [{"id": item.id, "text": item.text, "satisfied": item.satisfied} for item in self.conditions],
        }


@dataclass(frozen=True)
class Handoff:
    """続けての質問に引き継ぐもの（コードが作る。LLM の生の履歴は持たない）。

    turn は、これから始める依頼が会話の何番目か（1 始まり）。device は前の依頼の機器。base_info は、同じ機器のときだけ入る（基本情報のコマンドは打ち直さない）。
    notes は、事実として調査メモに入れる注記（古い事実を引き継がなかった・送り先の決まりで外した・前の依頼で送れたか不明）。
    """

    conversation_id: str
    previous_task_id: str
    turn: int
    device: str
    facts: tuple[HandoffFact, ...] = ()
    omitted: int = 0  # 上限で引き継がなかった古い事実の数
    excluded: int = 0  # 送り先の決まりで引き継がなかった事実の数
    previous: PreviousSummary | None = None
    unknown_commands: tuple[str, ...] = ()
    base_info: tuple[tuple[str, str], ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def devices(self) -> tuple[str, ...]:
        return self.previous.devices if self.previous is not None else ((self.device,) if self.device else ())

    def previous_request(self) -> dict[str, Any] | None:
        return self.previous.to_input() if self.previous is not None else None


# --- 作業記録の読み取り ---


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _tasks_dir(data_dir: Path) -> Path:
    return data_dir / TASKS_DIR_NAME


def _first(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((row for row in rows if row.get("type") == EVENT_REQUEST), None)


def _conversation_key(task_id: str, first: dict[str, Any]) -> str:
    """会話の id。無い古い作業は、その作業の ID を会話の id にする（1件だけの会話）。"""
    return _text(first.get("conversation_id")) or task_id


def _scan(data_dir: Path) -> list[tuple[str, list[dict[str, Any]], dict[str, Any]]]:
    """機器を調べた作業（作業の ID の古い順）と、その行・最初の行。読めないファイルは飛ばす。"""
    try:
        names = sorted(path.name for path in _tasks_dir(data_dir).glob("*.jsonl"))
    except OSError:
        return []
    found: list[tuple[str, list[dict[str, Any]], dict[str, Any]]] = []
    for name in names:
        task_id = name[: -len(".jsonl")]
        if not is_task_id(task_id):
            continue
        try:
            rows = TaskRecord(data_dir, task_id).read()
        except (TaskRecordError, OSError, UnicodeDecodeError):
            continue
        first = _first(rows)
        if first is None or not isinstance(first.get("device"), str) or "files" in first or "caller" in first:
            continue
        found.append((task_id, rows, first))
    return found


def _fact_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in rows if row.get("type") == EVENT_FACT and _text(row.get("statement"))]


def _source_command(row: dict[str, Any]) -> str:
    source = row.get("source")
    return _text(source.get("command")) if isinstance(source, dict) else ""


def _marked(command: str) -> str:
    """引き継いだ事実の根拠のコマンドに印を付ける。すでに付いているものは付け足さない（前の前から引き継いだもの）。"""
    if command.startswith(MARK_PREVIOUS):
        return command
    return f"{MARK_PREVIOUS} {command}" if command else MARK_PREVIOUS


def _fact_device(command: str, default: str) -> str:
    """事実の出元の機器：乗り込み先で打ったコマンドは「[機器名] コマンド」の形。印を除いて読む。"""
    text = command
    while True:
        stripped = text.lstrip()
        for mark in (MARK_PREVIOUS, "［人が打った］"):
            if stripped.startswith(mark):
                text = stripped[len(mark):]
                break
        else:
            break
    found = _TAG.match(text.lstrip())
    return found.group(1) if found else default


def _report_of(rows: list[dict[str, Any]], task_id: str) -> Any | None:
    from commandpilot.flows.report_record import report_from_events  # 循環を避ける（investigate → conversation → report_record → investigate）

    try:
        return report_from_events(rows, task_id)
    except Exception:  # noqa: BLE001 - 読めない報告は「報告が無い」として扱う
        return None


def _satisfied_ids(report: Any | None) -> dict[str, bool]:
    if report is None:
        return {}
    return {item.id: bool(item.satisfied) for item in report.criteria_results}


def _devices_of(first: dict[str, Any], report: Any | None) -> tuple[str, ...]:
    names = [_text(first.get("device"))]
    if report is not None:
        names.extend(item.dest for item in report.hops if item.dest)
    return tuple(dict.fromkeys(name for name in names if name))


def _previous_summary(rows: list[dict[str, Any]], first: dict[str, Any], report: Any | None) -> PreviousSummary:
    intake = next((row for row in reversed(rows) if row.get("type") == EVENT_INTAKE), None)
    satisfied = _satisfied_ids(report)
    conditions: list[PreviousCondition] = []
    purpose = ""
    if intake is not None:
        purpose = _text(intake.get("purpose"))
        for item in intake.get("conditions") or []:
            if isinstance(item, dict) and _text(item.get("id")):
                conditions.append(PreviousCondition(_text(item["id"]), _text(item.get("text")), satisfied.get(_text(item["id"]), False)))
    elif report is not None:  # 整理の結果の行が無い古い記録：報告の完了の条件から
        conditions = [PreviousCondition(item.id, item.text, bool(item.satisfied)) for item in report.criteria_results]
    return PreviousSummary(_text(first.get("ask")), purpose, tuple(conditions), _devices_of(first, report))


def build_handoff(
    data_dir: Path, task_id: str, *, allowed_for_profile: Callable[[str], bool] | None = None, device: str = "",
    max_facts: int = MAX_FACTS, max_chars: int = MAX_FACT_CHARS,
) -> Handoff:
    """前の作業（作業の ID）の記録から、続けての質問に引き継ぐものを作る（再起動の後も同じ関数）。

    allowed_for_profile：機器名 → その機器のフォルダが、続けての質問で使うプロファイルを許しているか。偽の機器の事実と基本情報は引き継がない（渡さなければ全部引き継ぐ）。
    device：続けての質問の機器。前の作業の機器と同じときだけ、基本情報を引き継ぐ（空なら前の作業の機器とみなす）。
    記録が読めなければ ``TaskRecordError``。
    """
    rows = TaskRecord(data_dir, task_id).read()
    first = _first(rows)
    if first is None:
        raise TaskRecordError("依頼を受けた行が見つかりません")
    previous_device = _text(first.get("device"))
    report = _report_of(rows, task_id)
    key = _conversation_key(task_id, first)
    turn = int(first["turn"]) + 1 if isinstance(first.get("turn"), int) and not isinstance(first.get("turn"), bool) else 2

    def allowed(name: str) -> bool:
        if allowed_for_profile is None:
            return True
        try:
            return bool(allowed_for_profile(name))
        except Exception:  # noqa: BLE001 - 判定できないときは引き継がない（安全側）
            return False

    cited = set(item.fact_id for item in report.evidence) if report is not None else set()
    seen: set[str] = set()
    candidates: list[tuple[int, dict[str, Any]]] = []
    excluded = 0
    for index, row in enumerate(_fact_rows(rows)):
        statement = _text(row["statement"])
        if statement in seen:
            continue
        seen.add(statement)
        if not allowed(_fact_device(_source_command(row), previous_device)):
            excluded += 1
            continue
        candidates.append((index, row))

    # 引き継ぐ事実を選ぶ：報告の根拠にした事実を先に（新しい順）、残りは新しい順。上限（件数と文字数）に入るものを残す
    def priority(item: tuple[int, dict[str, Any]]) -> tuple[int, int]:
        return (0 if _text(item[1].get("fact_id")) in cited else 1, -item[0])

    kept: list[tuple[int, dict[str, Any]]] = []
    used = 0
    for item in sorted(candidates, key=priority):
        # 調査メモに書き出したときの1行の長さで数える（番号・「（根拠：コマンド「…」）」の整形の文と改行を含み、印を付けた後の根拠のコマンドは
        # メモに見せる長さ SOURCE_SHOWN_CHARS で切る）。全文で数えると、長いコマンドの事実が1件で300文字ほどを使い、18件しか引き継げなかった
        # （決定者が NAS で試して、2026-12-09）。整形の文を数えないと、メモに入れたときに上限を超えて、引き継いだはずの事実が省かれる。全文は作業記録と報告の根拠に残る
        size = command_fact_chars(_text(item[1]["statement"]), _marked(_source_command(item[1])), len(kept) + 1)
        if len(kept) >= max_facts or used + size > max_chars:
            continue
        kept.append(item)
        used += size
    kept.sort(key=lambda item: item[0])
    omitted = len(candidates) - len(kept)
    facts = tuple(HandoffFact(_text(row["statement"]), _marked(_source_command(row))) for _index, row in kept)

    sent, _memo = unfinished.collect_sent(rows)
    unknown = tuple(dict.fromkeys(item.command for item in sent if item.state in unfinished.UNKNOWN_STATES and item.command))
    base: tuple[tuple[str, str], ...] = ()
    if (not device or device == previous_device) and allowed(previous_device):
        row = next((row for row in reversed(rows) if row.get("type") == EVENT_BASE_INFO), None)
        if row is not None:
            base = tuple(
                (_text(item.get("key")), _text(item.get("text")))
                for item in row.get("items") or [] if isinstance(item, dict) and _text(item.get("key"))
            )

    notes: list[str] = []
    if omitted:
        notes.append(f"前の依頼の事実のうち古い {omitted} 件は引き継いでいません")
    if excluded:
        notes.append(f"送り先の決まりのため、前の依頼の事実のうち {excluded} 件は引き継いでいません")
    if unknown:
        notes.append("前の依頼で送れたか不明：" + "、".join(f"「{command}」" for command in unknown) + "（自動では送り直していません）")
    return Handoff(
        key, task_id, turn, previous_device, facts, omitted, excluded, _previous_summary(rows, first, report), unknown, base, tuple(notes),
    )


# --- 答えの数行 ---


def _first_sentences(text: str, count: int = 2, limit: int = SUMMARY_CHARS) -> str:
    flat = " ".join(text.split())
    parts = [part for part in _SENTENCE_END.split(flat) if part]
    head = "".join(parts[:count]) if parts else flat
    return head if len(head) <= limit else head[: limit - 1] + "…"


def _whole(text: str, limit: int) -> str:
    """文を全部（空白・改行を1つの空白にまとめる）。長すぎるときだけ切る。"""
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def answer_lines(
    report: Any | None, *, end_kind: str, end_text: str, reason: str = "", commands: int = 0, devices: tuple[str, ...] = (), facts: int = 0,
) -> list[str]:
    """答えの行（コードが報告から作る。LLM は呼ばない）。

    報告がある：結論の全文・わかったこと（根拠の事実）・まだ分からないこと・次にできること（それぞれ8項目まで）・調べたこと（コマンドの数・機器・事実の数）・
    完了の条件の数（止めたときは止めた理由を添える）。決定者 2026-12-08 に、3行までから広げた（短すぎて分からない）。
    報告が無い終わり方（失敗・中断）：終わり方の文と理由の2行。
    """
    if report is None:
        return [end_text, reason or NO_REASON_TEXT]
    where = f"（{'・'.join(devices)}）" if devices else ""
    # 決定者 2026-12-08：答えが短すぎる。結論は全文、わかったこと（根拠）・まだ分からないこと・次にできることも、チャットに出す（普通のチャットの AI くらいの量）
    lines = [_whole(report.conclusion, ANSWER_CONCLUSION_CHARS) or end_text]
    found = [_whole(getattr(item, "statement", ""), ANSWER_ITEM_CHARS) for item in getattr(report, "evidence", ())]
    found = [text for text in found if text]
    if found:
        lines.append("わかったこと：")
        lines += [f"・{text}" for text in found[:ANSWER_ITEMS]]
        if len(found) > ANSWER_ITEMS:
            lines.append(f"・ほか {len(found) - ANSWER_ITEMS} 件（［詳しいレポート］）")
    for title, items in (("まだ分からないこと：", getattr(report, "unknowns", ())), ("次にできること：", getattr(report, "next_steps", ()))):
        texts = [_whole(text, ANSWER_ITEM_CHARS) for text in items]
        texts = [text for text in texts if text]
        if texts:
            lines.append(title)
            lines += [f"・{text}" for text in texts[:ANSWER_ITEMS]]
    lines.append(f"調べたこと：コマンド {commands} 個{where}・事実 {facts} 件")
    criteria = f"完了条件：{achievement(report)['text'] or 'なし'}"
    if end_kind != "completed":
        stopped = reason or end_text
        criteria = f"{criteria}。止めた理由：{stopped}"
    lines.append(criteria)
    return lines


def _end_of(rows: list[dict[str, Any]]) -> tuple[str, str]:
    """作業記録の終わり方（end_kind, 止めた理由の文）。"""
    finished = next((row for row in reversed(rows) if row.get("type") == EVENT_FINISHED), None)
    stopped = next((row for row in reversed(rows) if row.get("type") == EVENT_STOPPED), None)
    text = _text(stopped.get("text")) if stopped is not None else ""
    if finished is None:
        closed = any(row.get("type") == EVENT_CLOSED for row in rows)
        return (END_CLOSED if closed else END_UNFINISHED), text
    code = finished.get("exit_code")
    reason = _text(finished.get("stop_reason"))
    kind = {0: "completed", 2: "rejected", 4: "incomplete", 5: "awaiting_approval", 130: "interrupted"}.get(code if isinstance(code, int) else -1)
    if kind is None:
        if code == 1:
            kind = "send_unknown" if reason == "send_unknown" else "failed"
        elif code == 3:
            kind = "limit" if reason == "llm_limit" else "needs_human"
        else:
            kind = "failed"
    return kind, text


def _turn_view(task_id: str, rows: list[dict[str, Any]], first: dict[str, Any]) -> TurnView:
    kind, reason = _end_of(rows)
    report = _report_of(rows, task_id)
    commands = sum(1 for row in rows if row.get("type") == "command_sent")
    facts = sum(1 for row in rows if row.get("type") == EVENT_FACT and row.get("counted") is True)
    text = END_TEXTS.get(kind, kind)
    lines = answer_lines(report, end_kind=kind, end_text=text, reason=reason, commands=commands, devices=_devices_of(first, report), facts=facts)
    return TurnView(task_id, _text(first.get("ask")), tuple(lines), kind, text, report is not None, _text(first.get("at")))


@dataclass(frozen=True)
class TurnView:
    """会話の中の1つの依頼（作業1つ）。answer_lines は答えの数行、has_report は［詳しいレポート］を開けるか。"""

    task_id: str
    ask: str
    answer_lines: tuple[str, ...]
    end_kind: str
    end_text: str
    has_report: bool
    started_at: str = ""


@dataclass(frozen=True)
class ConversationSummary:
    """前の会話の一覧の1件。unfinished_task_id は、最後の作業が終わっていないときのその ID。"""

    conversation_id: str
    device: str
    title: str
    started_at: str
    last_at: str
    task_ids: tuple[str, ...]
    unfinished_task_id: str = ""
    unknown_count: int = 0


@dataclass(frozen=True)
class ConversationView:
    conversation_id: str
    device: str
    turns: tuple[TurnView, ...] = ()
    unfinished_task_id: str = ""
    unknown_count: int = 0
    last_task_id: str = ""
    title: str = field(default="")


def _group(data_dir: Path) -> dict[str, list[tuple[str, list[dict[str, Any]], dict[str, Any]]]]:
    groups: dict[str, list[tuple[str, list[dict[str, Any]], dict[str, Any]]]] = {}
    for task_id, rows, first in _scan(data_dir):
        groups.setdefault(_conversation_key(task_id, first), []).append((task_id, rows, first))
    return groups


def _unfinished_of(task_id: str, rows: list[dict[str, Any]]) -> tuple[str, int]:
    item = unfinished.build(task_id, rows)
    if item is None:
        return "", 0
    return task_id, len(item.unknown_items)


def _title(first: dict[str, Any]) -> str:
    ask = " ".join(_text(first.get("ask")).split())
    return ask if len(ask) <= TITLE_CHARS else ask[: TITLE_CHARS - 1] + "…"


def list_conversations(data_dir: Path, device: str, *, limit: int = LIST_LIMIT) -> list[ConversationSummary]:
    """機器の前の会話の一覧（新しい順・``limit`` 件まで）。作業記録から毎回作る。"""
    summaries: list[ConversationSummary] = []
    for key, tasks in _group(data_dir).items():
        tasks.sort(key=lambda item: item[0])
        last_id, last_rows, _ = tasks[-1]
        _id0, _rows0, first = tasks[0]
        if _text(first.get("device")) != device:
            continue
        times = [_text(row.get("at")) for row in last_rows if _text(row.get("at"))]
        pending, unknown = _unfinished_of(last_id, last_rows)
        summaries.append(ConversationSummary(
            key, _text(first.get("device")), _title(first), _text(first.get("at")), times[-1] if times else "",
            tuple(item[0] for item in tasks), pending, unknown,
        ))
    summaries.sort(key=lambda item: item.task_ids[-1], reverse=True)
    return summaries[:limit]


def read_conversation(data_dir: Path, conversation_id: str) -> ConversationView | None:
    """1つの会話の中身（依頼・答えの数行・終わり方）。無ければ None。詳しいレポートは ``flows/report_record.py`` で作業ごとに読み直す。"""
    tasks = _group(data_dir).get(conversation_id)
    if not tasks:
        return None
    tasks.sort(key=lambda item: item[0])
    turns = tuple(_turn_view(task_id, rows, first) for task_id, rows, first in tasks)
    last_id, last_rows, _ = tasks[-1]
    pending, unknown = _unfinished_of(last_id, last_rows)
    first = tasks[0][2]
    return ConversationView(conversation_id, _text(first.get("device")), turns, pending, unknown, last_id, _title(first))


__all__ = [
    "END_CLOSED",
    "END_TEXTS",
    "END_UNFINISHED",
    "EVENT_BASE_INFO",
    "EVENT_BASE_INHERITED",
    "EVENT_HANDOFF",
    "EVENT_INTAKE",
    "MARK_PREVIOUS",
    "MAX_FACTS",
    "MAX_FACT_CHARS",
    "ConversationSummary",
    "ConversationView",
    "Handoff",
    "HandoffFact",
    "PreviousCondition",
    "PreviousSummary",
    "TurnView",
    "answer_lines",
    "build_handoff",
    "list_conversations",
    "new_conversation_id",
    "read_conversation",
]
