"""再起動の後に見せる「終わっていない作業」の組み立てと、記録を閉じる処理（ADR-0022 決定1・3。REQ-45）。

- 「終わっていない作業」は、作業記録（``data/tasks/*.jsonl``）から**毎回計算する**。状態を別に保存しない（ADR-0022 決定1）
- 対象：機器を調べる作業（最初の記録 ``request_received`` に機器名があるもの）のうち、「作業を終えた」（``task_finished``）も「記録を閉じた」（``task_closed``）も無いもの。
  画面で始めたものも CLI で始めたものも含む。ログの調査（``files`` を持つ）と、他のソフトから呼ばれた作業（``caller`` を持つ）は対象にしない
- 1件ごとに組み立てるもの：作業の ID・機器・依頼の文・始めた時刻・最後の時刻・送ったもの・**送れたか不明なもの**・調査メモの事実
  - 送れたか不明：「送れたか不明」（``send_unknown``）の出来事に加えて、「送ります」（``command_sending``）を書いたのに「送った」（``command_sent``）も
    「止まった」（``gate_stopped``）も無いまま記録が終わった行も入れる（安全側。成功とも「送っていない」とも決めない）
- 読めないファイルは、黙って飛ばさず「記録を読めません」の1件として出す（``readable`` が偽）
- 記録を閉じるのは、``task_closed`` を**追記するだけ**（どこから閉じたか・選んだもの。前の行は変えない）。続きから動かす口は作らない（ADR-0022 決定3）

作業記録に書く文は、書くときに伏せ字を通してある。ここでは機器・LLM の出力を足さない。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from commandpilot.tasks.record import TASKS_DIR_NAME, TaskRecord, TaskRecordError, is_task_id

EVENT_REQUEST: Final = "request_received"
EVENT_FINISHED: Final = "task_finished"
EVENT_CLOSED: Final = "task_closed"  # 記録を閉じた（REQ-45。再起動の後の画面から）。追記だけ

CLOSE_FROM_GUI: Final = "gui"
CHOICE_CLOSE: Final = "close"  # 「記録を閉じる」
CHOICE_NEW_REQUEST: Final = "new_request"  # 「新しく頼む」（閉じる記録を書いてから、依頼の欄を開く）
CHOICES: Final = (CHOICE_CLOSE, CHOICE_NEW_REQUEST)

SENT: Final = "sent"  # 送った
UNKNOWN: Final = "unknown"  # 送れたか不明（「送れたか不明」の出来事）
SENDING_ONLY: Final = "sending_only"  # 「送ります」だけで記録が終わっている（送れたか不明として扱う）
UNKNOWN_STATES: Final = (UNKNOWN, SENDING_ONLY)

MAX_ITEMS: Final = 200  # 1件に出す送ったもの・事実の数の上限（超えたら、あとの分を省く）


@dataclass(frozen=True)
class SentItem:
    """送ったもの1つ。state は SENT・UNKNOWN・SENDING_ONLY。"""

    command: str
    state: str
    scene: str = ""


@dataclass(frozen=True)
class UnfinishedTask:
    task_id: str
    device: str = ""
    ask: str = ""
    started_at: str = ""
    last_at: str = ""
    entrance: str = ""  # 始めた入口（画面は gui、CLI は空）
    sent: tuple[SentItem, ...] = ()
    memo: tuple[str, ...] = ()
    omitted: int = 0  # 上限で省いた数
    readable: bool = True
    problem: str = ""  # readable が偽のときの理由（ファイルの名前と、読めなかった理由。中身は入れない）

    @property
    def unknown_items(self) -> tuple[SentItem, ...]:
        return tuple(item for item in self.sent if item.state in UNKNOWN_STATES)

    @property
    def has_unknown(self) -> bool:
        return any(item.state in UNKNOWN_STATES for item in self.sent)


def _tasks_dir(data_dir: Path) -> Path:
    return data_dir / TASKS_DIR_NAME


def _is_device_investigation(first: dict[str, Any]) -> bool:
    """機器を調べる作業か（ログの調査・他のソフトから呼ばれた作業は除く）。"""
    return (
        first.get("type") == EVENT_REQUEST
        and isinstance(first.get("device"), str)
        and "files" not in first
        and "caller" not in first
    )


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def collect_sent(rows: list[dict[str, Any]]) -> tuple[list[SentItem], list[str]]:
    """作業記録の行から、送ったもの（送れたか不明・「送ります」だけの行を含む）と、調査メモの事実を集める。

    再起動の後の表示（``build``）と、作業の記録の退避（``tasks/archive.py``）が同じ数え方を使うために、外から呼べる形にしてある。
    """
    sent: list[SentItem] = []
    pending: list[str] = []  # 「送ります」を書いて、まだ「送った」「止まった」が無いコマンド
    memo: list[str] = []
    for row in rows:
        kind = row.get("type")
        if kind == "command_sending":
            commands = row.get("commands")
            if isinstance(commands, list):
                pending = [_text(item) for item in commands]
            elif "reply" in row:
                pending = ["（確認の質問への答え）"]
        elif kind == "command_sent":
            command = _text(row.get("command"))
            sent.append(SentItem(command, SENT))
            if command in pending:
                pending.remove(command)
        elif kind == "reply_sent":
            sent.append(SentItem("（確認の質問への答え）", SENT))
            pending = [item for item in pending if item != "（確認の質問への答え）"]
        elif kind == "send_unknown":
            sent.append(SentItem(_text(row.get("command")), UNKNOWN, _text(row.get("scene"))))
            pending = []
        elif kind == "gate_stopped":
            pending = []
        elif kind == "memo_added":
            statement = _text(row.get("statement"))
            if statement:
                memo.append(statement)
    for command in pending:
        sent.append(SentItem(command, SENDING_ONLY))
    return sent, memo


def has_delivery_unknown(rows: list[dict[str, Any]]) -> bool:
    """送れたか不明の行（「送れたか不明」の出来事、または「送ります」だけで終わっている行）があるか。作業の種類は問わない。"""
    sent, _ = collect_sent(rows)
    return any(item.state in UNKNOWN_STATES for item in sent)


def build(task_id: str, rows: list[dict[str, Any]]) -> UnfinishedTask | None:
    """作業記録の行から、終わっていない作業を作る。対象でない（終わった・閉じた・機器の調査でない）なら None。"""
    first = next((row for row in rows if row.get("type") == EVENT_REQUEST), None)
    if first is None or not _is_device_investigation(first):
        return None
    if any(row.get("type") in (EVENT_FINISHED, EVENT_CLOSED) for row in rows):
        return None
    sent, memo = collect_sent(rows)
    # 送れたか不明は、省かずに必ず残す（目立たせる対象）。送ったものは、上限を超えた分だけ省く
    kept: list[SentItem] = []
    sure_count = 0
    for item in sent:
        if item.state in UNKNOWN_STATES:
            kept.append(item)
        elif sure_count < MAX_ITEMS:
            kept.append(item)
            sure_count += 1
    omitted = (len(sent) - len(kept)) + max(0, len(memo) - MAX_ITEMS)
    times = [_text(row.get("at")) for row in rows if _text(row.get("at"))]
    return UnfinishedTask(
        task_id=task_id,
        device=_text(first.get("device")),
        ask=_text(first.get("ask")),
        started_at=_text(first.get("at")),
        last_at=times[-1] if times else "",
        entrance=_text(first.get("entrance")),
        sent=tuple(kept),
        memo=tuple(memo[:MAX_ITEMS]),
        omitted=omitted,
    )


def find_unfinished(data_dir: Path) -> tuple[UnfinishedTask, ...]:
    """``data_dir/tasks`` の作業記録から、終わっていない作業を古い順に並べる。読めないファイルは「記録を読めません」の1件として出す。"""
    directory = _tasks_dir(data_dir)
    try:
        names = sorted(path.name for path in directory.glob("*.jsonl"))
    except OSError as exc:
        return (UnfinishedTask("", readable=False, problem=f"作業記録のフォルダを読めません（{exc.strerror or type(exc).__name__}）"),)
    found: list[UnfinishedTask] = []
    for name in names:
        task_id = name[: -len(".jsonl")]
        if not is_task_id(task_id):
            continue
        try:
            rows = TaskRecord(data_dir, task_id).read()
        except (TaskRecordError, OSError, UnicodeDecodeError) as exc:
            found.append(UnfinishedTask(task_id, readable=False, problem=f"記録を読めません（{name}：{type(exc).__name__}）"))
            continue
        item = build(task_id, rows)
        if item is not None:
            found.append(item)
    return tuple(found)


def close_task(data_dir: Path, task_id: str, *, choice: str = CHOICE_CLOSE, source: str = CLOSE_FROM_GUI) -> None:
    """記録を閉じる：``task_closed`` を1行追記するだけ（前の行は変えない）。終わっていない作業でなければ断る。書けなければ ``TaskRecordError``。"""
    if choice not in CHOICES:
        raise TaskRecordError("閉じ方は close か new_request のどちらかです")
    task = TaskRecord(data_dir, task_id)  # 形に合わない ID はここで断る
    with task.exclusive():
        rows = task.read()
        if build(task_id, rows) is None:
            raise TaskRecordError("終わっていない作業ではないため、閉じません")
        try:
            task.append(EVENT_CLOSED, {"source": source, "choice": choice})
        except OSError as exc:
            raise TaskRecordError(f"作業記録に書けませんでした（{type(exc).__name__}）") from exc


__all__ = [
    "CHOICES",
    "CHOICE_CLOSE",
    "CHOICE_NEW_REQUEST",
    "CLOSE_FROM_GUI",
    "EVENT_CLOSED",
    "SENDING_ONLY",
    "SENT",
    "UNKNOWN",
    "SentItem",
    "UnfinishedTask",
    "build",
    "close_task",
    "collect_sent",
    "find_unfinished",
    "has_delivery_unknown",
]
