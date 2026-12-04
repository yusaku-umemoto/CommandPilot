"""「実際に送る処理」のテストの共通の道具（REQ-42）。値はすべて架空。

- ``FakeRecord``：作業記録の口の偽（``append``・``task_id``。書けなくもできる）。本物の ``TaskRecord`` も同じ形で使える
- ``make_run_gate``：送信ゲートを、偽の端末向けの設定（短い止まり・短い長い停止）で作る
- ``world``：偽の端末・ゲート・偽の人・作業記録・監査ログを1つにまとめる
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from commandpilot.safety.audit import AuditLog
from commandpilot.safety.gate import port
from commandpilot.safety.gate.gate import SendGate
from commandpilot.safety.gate.waiting import WaitSettings
from commandpilot.safety.protected.guard import Effective
from commandpilot.settings.config import ApprovalStage, ApprovalUnit, Comfort, Config, PagerAutoAnswer, Safety
from commandpilot.tools.run_step import run_step
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.support import FakeClock, FakeHuman, counter_ids, default_rules, make_device, make_world, sample_devices

FAST_STALL = 0.05
FAST_LONG = 0.4


class FakeRecord:
    """作業記録の口の偽。書いた行を覚える。``fail`` を真にすると書けない。"""

    def __init__(self, task_id: str = "T20261117-090000-ab12") -> None:
        self._task_id = task_id
        self.rows: list[dict[str, Any]] = []
        self.fail = False
        self.fail_kinds: set[str] = set()
        self.fail_when = None  # (種類, 欄) を受けて、真なら書けない

    @property
    def task_id(self) -> str:
        return self._task_id

    def append(self, kind: str, fields: dict[str, Any]) -> dict[str, Any]:
        if self.fail or kind in self.fail_kinds or (self.fail_when is not None and self.fail_when(kind, fields)):
            raise OSError("書けない")
        row = {"seq": len(self.rows) + 1, "type": kind, **fields}
        self.rows.append(row)
        return row

    def kinds(self) -> list[str]:
        return [row["type"] for row in self.rows]

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [row for row in self.rows if row["type"] == kind]


def fast_config(*, stage: ApprovalStage = ApprovalStage.SEMI_AUTO, unit: ApprovalUnit = ApprovalUnit.PER_STEP,
                pager_ai: bool = True, page_limit: int = 500, line_delay_ms: int = 0, **comfort: Any) -> Config:
    return Config(
        safety=Safety(approval_stage=stage),
        comfort=Comfort(
            approval_unit=unit,
            pager_auto_answer=PagerAutoAnswer(ai=pager_ai),
            stall_seconds=FAST_STALL,
            stall_seconds_serial=FAST_STALL,
            pager_page_limit=page_limit,
            paste_line_delay_ms=line_delay_ms,
            **comfort,
        ),
    )


@dataclass
class World:
    device: FakeDevice
    gate: SendGate
    human: Any
    record: FakeRecord
    audit_path: Path
    audit: AuditLog
    clock: FakeClock
    protected: Effective
    config: Config
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def link(self):  # noqa: ANN201
        return self.device.gate_link

    def run(self, step, **kw):  # noqa: ANN001, ANN201
        return run_step(self.gate, self.link, step, **kw)

    def audit_rows(self) -> list[dict[str, Any]]:
        from commandpilot.safety.audit import read_audit_log

        return [{"kind": entry.kind, "payload": entry.payload, "task_id": entry.task_id, "entrance": entry.entrance}
                for entry in read_audit_log(self.audit_path).entries]


def make_run_gate(
    device: FakeDevice,
    tmp_path: Path,
    *,
    human: Any | None = None,
    stage: ApprovalStage = ApprovalStage.SEMI_AUTO,
    unit: ApprovalUnit = ApprovalUnit.PER_STEP,
    pager_ai: bool = True,
    page_limit: int = 500,
    line_delay_ms: int = 0,
    comfort: dict[str, Any] | None = None,
    device_options: dict[str, Any] | None = None,
    entrance: str = "cli",
    record: FakeRecord | None = None,
    long_stall: float = FAST_LONG,
    with_audit: bool = True,
    devices=None,  # noqa: ANN001
    rules=None,  # noqa: ANN001  分類の一覧（既定は Linux。機種 cisco-ios のテストは load_rules("cisco-ios") を渡す）
    read_judge=None,  # noqa: ANN001
    ai_shell: dict[str, Any] | None = None,  # REQ-63：渡すと、AI 用のシェルの部品を作ってゲートに渡す（中身は AiShell の作るときの引数。立ち上げは試験が world.extra["ai_shell"].start() で行う）
    standing_reads=None,  # noqa: ANN001
    hop=None,  # noqa: ANN001  REQ-65：渡すと、乗り込みの設定（HopScope）をゲートに渡す
) -> World:
    human = human if human is not None else FakeHuman()
    clock = FakeClock()
    devices = devices if devices is not None else sample_devices()
    if device_options:
        devices.devices[:] = [replace(item, **device_options) if item.name == "core1" else item for item in devices.devices]
    protected, base = make_world(stage=stage, unit=unit, devices=devices)
    config = replace(
        base,
        comfort=replace(
            base.comfort, pager_auto_answer=PagerAutoAnswer(ai=pager_ai), stall_seconds=FAST_STALL, stall_seconds_serial=FAST_STALL,
            pager_page_limit=page_limit, paste_line_delay_ms=line_delay_ms, **(comfort or {}),
        ),
    )
    record = record if record is not None else FakeRecord()
    audit_path = tmp_path / "audit" / "audit.jsonl"
    audit = AuditLog(audit_path, entrance=entrance)
    waiting = WaitSettings(poll_seconds=0.01, long_stall_seconds=long_stall, snapshot_seconds=2.0)
    shell = None
    if ai_shell is not None:
        from commandpilot.safety.gate.ai_shell import AiShell

        options = {"device": "core1", "hostname": "core-sw01.example.local", **ai_shell}
        shell = AiShell(device.gate_link, record_sink=record, waiting=waiting, stall_seconds=FAST_STALL, nonce_factory=nonce_ids(), **options)
    gate = SendGate(
        rules=rules if rules is not None else default_rules(), protected=protected, config=config, human=human, clock=clock,
        id_factory=counter_ids(), task_id=record.task_id, record=record, audit=audit if with_audit else None,
        waiting=waiting, read_judge=read_judge, ai_shell=shell, standing_reads=standing_reads, hop=hop,
    )
    world = World(device, gate, human, record, audit_path, audit, clock, protected, config)
    if shell is not None:
        world.extra["ai_shell"] = shell
    return world


def nonce_ids() -> Any:
    """AI 用のシェルの乱数の並び（a0000001・a0000002…。8桁の16進）。"""
    numbers = itertools.count(1)
    return lambda: f"{0xA0000000 + next(numbers):08x}"


def marker_ids() -> Any:
    """目印の番号の並び（counter_ids と同じ）。"""
    numbers = itertools.count(1)
    return lambda: f"{next(numbers):08x}"


__all__ = ["FAST_LONG", "FAST_STALL", "FakeRecord", "World", "fast_config", "make_device", "make_run_gate", "port"]
