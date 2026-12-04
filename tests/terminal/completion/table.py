"""記録の表（tests/fixtures/completion/）を読み、偽の時計で1件ずつ流す道具（REQ-35）。

記録は REQ-12 の ``tests/fixtures/transcripts/`` の形にそろえ、送った位置（``command_sent_at``）より前の塊は「送る前に届いた
文字」（覚えているプロンプトを作る）、後の塊は「送った後に届いた文字」とする。足したもの：塊の前の間の秒数（``gaps``）、
最後に待つ秒数（``final_wait``）、送った文字と番号（``sent``・``marker_id``）、前提（``setup``）、正しい判定（``expect``）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from commandpilot.terminal.completion import CommandWatch, Verdict, prepare_command
from commandpilot.terminal.completion.defaults import STALL_SECONDS
from commandpilot.terminal.completion.prompt import learn_prompt
from commandpilot.terminal.completion.types import PromptState
from commandpilot.terminal.normalize import last_line, matching_copy

TABLE_DIR = Path(__file__).resolve().parent.parent.parent / "fixtures" / "completion"
STALL = STALL_SECONDS  # 塊の間がこの秒数以上なら、塊の前で確かめる
REQUIRED_CATEGORIES = frozenset(
    {
        "linux_end",
        "no_marker_device",
        "password",
        "confirm",
        "pager",
        "mixup",
        "continuation",
        "fullscreen",
        "shell_change",
        "syslog",
        "unknown",
        "pager_limit",
        "pager_manual",
        "long_stall",
    }
)


def load_table() -> list[dict[str, Any]]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(TABLE_DIR.glob("*.json"))]


def known_state(record: dict[str, Any]) -> PromptState:
    """送る前に届いた文字から、覚えているプロンプトを作る（最初のプロンプトから覚える）。"""
    before = "".join(record["chunks"][: record["command_sent_at"]])
    state = learn_prompt(last_line(matching_copy(before)))
    assert state is not None, record["name"]
    return state


@dataclass
class RunResult:
    verdicts: list[Verdict] = field(default_factory=list)
    display: str = ""
    sent: str = ""
    marker_id: str | None = None
    skip_reason: str | None = None

    @property
    def final(self) -> Verdict:
        assert self.verdicts, "判定が1つも出ていません"
        return self.verdicts[-1]

    @property
    def answers(self) -> list[str]:
        return [v.answer for v in self.verdicts if v.answer is not None]

    @property
    def earlier(self) -> list[str]:
        return [v.waiting for v in self.verdicts[:-1] if v.waiting is not None]


def make_watch(record: dict[str, Any], start_state: PromptState | None = None) -> tuple[CommandWatch, Any]:
    setup = record["setup"]
    ids = iter([record["marker_id"]]) if record["marker_id"] else iter(())
    prepared = prepare_command(
        record["command"],
        shell=setup["shell_kind"],
        use_marker=setup["use_marker"],
        id_factory=lambda: next(ids),
    )
    options: dict[str, Any] = {}
    if setup["page_limit"] is not None:
        options["page_limit"] = setup["page_limit"]
    watch = CommandWatch(
        prepared,
        state=start_state or known_state(record),
        started_at=0.0,
        planned_renames=setup["planned_renames"],
        link=setup["link"],
        actor=setup["actor"],
        auto_answer=setup["auto_answer"],
        extra_pagers=setup["extra_pagers"],
        in_alt_screen=setup["in_alt_screen"],
        **options,
    )
    return watch, prepared


def run(record: dict[str, Any]) -> RunResult:
    """送った後の塊を、塊の間の時間ずつ時計を進めて流す。間が止まったとみなす時間以上なら、塊の前で確かめる。"""
    watch, prepared = make_watch(record)
    result = RunResult(sent=prepared.text, marker_id=prepared.marker_id, skip_reason=prepared.skip_reason)
    now = 0.0
    pieces: list[str] = []
    sent_at = record["command_sent_at"]
    for index in range(sent_at, len(record["chunks"])):
        now += record["gaps"][index]
        if record["gaps"][index] >= STALL:
            verdict = watch.check(now)
            if verdict is not None:
                result.verdicts.append(verdict)
        received = watch.receive(record["chunks"][index], now)
        pieces.append(received.display)
        if received.verdict is not None:
            result.verdicts.append(received.verdict)
    now += record["final_wait"]
    verdict = watch.check(now)
    if verdict is not None:
        result.verdicts.append(verdict)
    pieces.append(watch.flush())
    result.display = "".join(pieces)
    return result
