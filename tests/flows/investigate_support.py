"""調査の流れ（REQ-38）のテストの共通の道具。偽の端末（機器）・偽の LLM・偽の人・関所・作業記録・監査ログを1つにまとめる。

値はすべて架空（アドレスは 192.0.2.0/24）。本物の機器・LLM・外のネットワークには触れない。
偽の LLM の「頭」（``Brain``）は、送られた文の区切りを見て部品を見分け、台本どおりに答える。送られた文は ``calls`` に残る（渡した中身を確かめる）。
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from commandpilot.flows import investigate as flow
from commandpilot.flows.folder_permission import ProtectedFolderPermission
from commandpilot.flows.progress import CollectingProgress
from commandpilot.llm.gateway import Gateway
from commandpilot.llm.gateway.fake import FAKE_PROFILE_ID, FakeClient, write_fake_profiles
from commandpilot.profiles.loader import Profile
from commandpilot.safety.audit import AuditLog
from commandpilot.safety.classify import load_rules
from commandpilot.safety.gate.waiting import WaitSettings
from commandpilot.safety.protected.guard import Effective
from commandpilot.settings.config import ApprovalStage, ApprovalUnit, Comfort, Config, PagerAutoAnswer, Safety
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import DeviceList, Folder
from commandpilot.settings.llm_usage import Limits, LlmUsageSettings
from commandpilot.tasks.record import TaskRecord
from tests.flows.helpers import blocks_of
from tests.safety.gate.fake_device import FakeDevice
from tests.safety.gate.run_support import FAST_STALL
from tests.safety.gate.support import FakeHuman, make_device, make_world

ASK = "web01 の nginx が 502 を返す原因を調べてください"
PROMPT = "core-sw01# "
SECRET_WORD = "s3cr3t-value-xyz"  # 架空の秘密


def dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def part_of(prompt: str) -> str:
    """送られた文が、どの部品のものか（区切りの名前で見分ける）。"""
    sources = blocks_of(prompt)
    if "一覧の中身" in sources:  # REQ-97：機器の一覧の読み方の部品（一覧の中身の区切りで見分ける）
        return "device_list"
    if "操作の一覧" in sources:  # REQ-96：アプリの操作の部品（今の部品の見分けは変えない）
        return "app_action"
    if "利用者の文" in sources:
        return "intake"
    if "出す数の上限" in sources:
        return "next_step"
    if "知りたいこと" in sources:
        return "read_output"
    if "機種" in sources and "コマンド" in sources and "出力" not in sources:
        return "read_judge"
    if "調査メモ" in sources:
        return "report"
    raise AssertionError(f"知らない部品の文です: {list(sources)}")


def empty_reading() -> dict:
    """部品 device_list の「読み方」の、何も決めていない形（表以外の答えに入れる）。"""
    return {"sheet": 0, "header_row": 0, "columns": [], "fill_down_columns": [], "kind_values": [], "kind_default": "", "platform_values": [],
            "platform_default": "", "folder_plan": {"mode": "none", "fixed": "", "columns": [], "ranges": []}, "skip_rows": [], "skip_values": []}


def device_list_reply(kind: str, *, reading: dict | None = None, rows: list[dict] | None = None, questions: list[dict] | None = None, reason: str = "") -> dict:
    """部品 device_list の LLM の答え（kind は table・rows・ask・cannot）。使わない欄は空にする。"""
    return {"kind": kind, "reading": reading if reading is not None else empty_reading(), "rows": rows or [], "questions": questions or [], "reason": reason}


def plan(*commands: str, together: bool = False) -> dict:
    return {
        "sufficient": False,
        "condition_numbers": [],
        "commands": [{"command": command, "reason": f"{command} を調べる"} for command in commands],
        "send_together": together,
    }


def sufficient(*numbers: int) -> dict:
    return {"sufficient": True, "condition_numbers": list(numbers or (1,)), "commands": [], "send_together": False}


@dataclass
class Brain:
    """偽の LLM の頭。``plans`` は次の一手の答えを順に返す（足りなくなったら「十分」）。``facts`` は読み取りの答え（コマンド → 事実の並び。無ければ1件を作る）。

    ``judge`` はコマンド → 判定役の答え（read・change・unknown。無ければ unknown）。``respond`` を決めると、その部品の答えを台本の代わりに作る。
    """

    plans: list[Any] = field(default_factory=list)
    facts: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    judge: dict[str, str] = field(default_factory=dict)
    judge_reason: str = "名前と引数から、表示だけと言える"
    unknowns: dict[str, list[str]] = field(default_factory=dict)
    intake_kind: str = "investigate"
    report_fail: bool = False
    respond: dict[str, Callable[[str], Any]] = field(default_factory=dict)
    calls: list[tuple[str, dict[str, str]]] = field(default_factory=list)

    def __call__(self, prompt: str) -> str:
        part = part_of(prompt)
        sources = blocks_of(prompt)
        self.calls.append((part, sources))
        if part in self.respond:
            return dump(self.respond[part](prompt))
        if part == "device_list":  # REQ-97：決めていなければ「できない」と答える（何も登録されない）
            return dump(device_list_reply("cannot", reason="この一覧は読めません"))
        if part == "app_action":  # REQ-96：決めていなければ「調査の依頼」と答える（今までどおり調査になる）
            return dump({"kind": "investigate", "actions": [], "questions": [], "investigate_text": "", "reason": ""})
        if part == "intake":
            return dump({"purpose": "nginx が 502 を返す原因を調べる", "conditions": ["502 の原因が分かる", "原因を示す出力がある"], "kind": self.intake_kind})
        if part == "next_step":
            answer = self.plans.pop(0) if self.plans else sufficient(1, 2)
            return dump(answer) if not isinstance(answer, str) else answer
        if part == "read_judge":
            command = sources["コマンド"].strip()
            return dump({"verdict": self.judge.get(command, "unknown"), "reason": self.judge_reason})
        if part == "read_output":
            command = sources["コマンド"].strip()
            facts = self.facts.get(command)
            if facts is None:
                facts = [(f"{command} の出力を確認した", sources["出力"].strip().splitlines()[0] if sources["出力"].strip() else "出力なし")]
            return dump({"facts": [{"statement": s, "evidence": e} for s, e in facts], "unknowns": self.unknowns.get(command, [])})
        if self.report_fail:
            return "決まった形ではない答え"
        facts = len(re.findall(r"^\d+\. ", sources["調査メモ"].split("【打ったコマンド】")[0].split("【わかった事実】")[-1], re.MULTILINE))
        conditions = len(re.findall(r"^\d+\. ", sources["完了の条件"], re.MULTILINE))
        return dump(
            {
                "conclusion": "app が止まっていて、nginx の接続が拒否された",
                "fact_numbers": list(range(1, facts + 1)),
                "condition_results": [{"number": n, "satisfied": True} for n in range(1, conditions + 1)],
                "unknowns": ["app が止まった原因は分からない"],
                "next_steps": ["app のログを確認する"],
            }
        )

    def parts(self) -> list[str]:
        return [part for part, _ in self.calls]

    def of(self, part: str) -> list[dict[str, str]]:
        return [sources for name, sources in self.calls if name == part]


class SlowClient(FakeClient):
    pass


def make_devices(
    profile_id: str = FAKE_PROFILE_ID, *, llm: bool = True, platform: str = "linux", hostname: str = "core-sw01.example.local",
    allowed: tuple[str, ...] | str | None = None,
) -> DeviceList:
    """機器 core1（本番 > コア。ホスト名は既定で core-sw01.example.local。機種は既定で linux）。``llm`` が偽なら、フォルダに LLM の許可が無い。"""
    # allowed：フォルダが許すプロファイル（並び、または "all"）。既定は profile_id だけ（REQ-75 の試験が、作業で使わない別のプロファイルも許す形を作る）
    if allowed == "all":
        listed = model.LlmPermission(model.ALL_MODE)
    else:
        listed = model.LlmPermission(model.LIST_MODE, tuple(allowed) if allowed else (profile_id,))
    permission = listed if llm else model.PERMISSION_NONE
    core = Folder("コア")
    prod = Folder("本番", children=[core], llm_profiles=permission)
    return DeviceList(roots=[prod], devices=[make_device("core1", ("本番", "コア"), host="192.0.2.11", hostname=hostname, platform=platform)])


def flow_profile(*, base_info: tuple[str, ...] = ("hostname", "uname -a"), batch_size: int = 3, max_rounds: int = 15, name: str = "linux") -> Profile:
    return Profile(name, batch_size, max_rounds, "prompt", base_info)


@dataclass
class FlowWorld:
    device: FakeDevice
    brain: Brain
    gateway: Gateway
    task: TaskRecord
    audit: AuditLog
    human: Any
    protected: Effective
    config: Config
    profile: Profile
    progress: CollectingProgress
    root: Path
    client: FakeClient
    clock_value: list[float]
    platform: str = "linux"  # 機器の機種（一覧と接続先のホスト名の読み方が変わる）

    def run(self, ask: str = ASK, *, profile_id: str = FAKE_PROFILE_ID, device: str = "core1", request_more: dict[str, Any] | None = None,
            **more: Any) -> flow.InvestigateOutcome:
        """request_more（REQ-86）：依頼に足す欄（会話の引き継ぎ・会話の id）。more は run_investigate の引数（task を渡せば、次の作業の記録で動かす）。"""
        kwargs: dict[str, Any] = dict(
            link=self.device.gate_link, protected=self.protected, config=self.config, rules=load_rules(self.platform), profile=self.profile,
            gateway=self.gateway, task=self.task, audit=self.audit, human=self.human, progress=self.progress,
            waiting=WaitSettings(poll_seconds=0.01, long_stall_seconds=0.4, snapshot_seconds=2.0), clock=self._clock, sleep=self._sleep,
        )
        kwargs.update(more)
        return flow.run_investigate(
            flow.DeviceInvestigateRequest(ask=ask, device=device, profile_id=profile_id, **(request_more or {})), **kwargs,
        )

    def next_task(self, task_id: str) -> TaskRecord:
        """同じ設定フォルダに、次の作業（続けての質問）の記録を作る。"""
        return TaskRecord(self.root / "data", task_id)

    def _clock(self) -> float:
        return self.clock_value[0]

    def _sleep(self, seconds: float) -> None:
        self.clock_value[0] += seconds

    def records(self) -> list[dict]:
        return self.task.read()

    def kinds(self) -> list[str]:
        return [row["type"] for row in self.records()]

    def of(self, kind: str) -> list[dict]:
        return [row for row in self.records() if row["type"] == kind]


def make_flow_world(
    tmp_path: Path,
    *,
    brain: Brain | None = None,
    human: Any | None = None,
    stage: ApprovalStage = ApprovalStage.SEMI_AUTO,
    profile: Profile | None = None,
    llm_permission: bool = True,
    per_task: int = 1_000_000,
    scripts: dict[str, dict] | None = None,
    prompt: str = PROMPT,
    line_delay_ms: int = 0,
    platform: str = "linux",
    hostname: str = "core-sw01.example.local",
    allowed_profiles: tuple[str, ...] | str | None = None,
) -> FlowWorld:
    """偽の端末に台本（``scripts``：コマンド → ``FakeDevice.script`` の引数）を入れて、流れを動かす一式を作る。"""
    root = tmp_path / "root"
    root.mkdir(parents=True, exist_ok=True)
    brain = brain if brain is not None else Brain()
    human = human if human is not None else FakeHuman()
    device = FakeDevice(prompt=prompt, kind="telnet")
    for command, kwargs in (scripts or {}).items():
        device.script(command, **kwargs)
    devices = make_devices(llm=llm_permission, platform=platform, hostname=hostname, allowed=allowed_profiles)
    protected, base = make_world(stage=stage, devices=devices)
    config = Config(
        safety=Safety(approval_stage=stage),
        comfort=Comfort(
            approval_unit=ApprovalUnit.PER_STEP, pager_auto_answer=PagerAutoAnswer(ai=True), stall_seconds=FAST_STALL, stall_seconds_serial=FAST_STALL,
            pager_page_limit=500, paste_line_delay_ms=line_delay_ms,
        ),
    )
    config = Config(safety=Safety(approval_stage=stage, reconfirm_minutes=base.safety.reconfirm_minutes), comfort=config.comfort)
    profiles_file = root / "llm-profiles.json"
    write_fake_profiles(profiles_file)
    limit = 1_000_000
    client = FakeClient(brain)
    gateway = Gateway(
        profiles_file=profiles_file, data_dir=root / "data",
        settings=LlmUsageSettings(Limits(per_minute=limit, per_hour=limit, per_day=limit, per_task=per_task, monthly_yen=limit)),
        clock=time.time, environ={}, client_factory=lambda profile, wire, custom, api_key, environ: client,
        folder_permission=ProtectedFolderPermission(protected),
    )
    task = TaskRecord(root / "data", "T20261117-090000-ab12")
    audit = AuditLog(root / "data" / "audit" / "audit.jsonl", entrance="cli")
    return FlowWorld(device, brain, gateway, task, audit, human, protected, config, profile or flow_profile(), CollectingProgress(), root, client, [1_800_000_000.0], platform)


_MARKER_TAIL = re.compile(r" ?; ?printf .*$")


def sent_commands(device: FakeDevice) -> list[str]:
    """偽の機器が受け取った行から、終わりの目印を除いた素のコマンドの並び（送った順）。"""
    return [_MARKER_TAIL.sub("", line).strip() for line in device.link.lines]
