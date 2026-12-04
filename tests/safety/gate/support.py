"""送信ゲートのテストの共通の道具（REQ-37）。値はすべて架空（アドレスは 192.0.2.0/24 など）。

- ``FakeClock``：差し替えられる時計（``advance`` で進める）
- ``FakeHuman``：偽の「人に聞く口」。問いを全部記録し、決めた答えを返す
- ``make_world``：機器一覧（フォルダの引き継ぎつき）と、保護された設定の「今効いている値」を、メモリの中で作る
- ``make_gate``：送信ゲートを作る（本物の分類の一覧・決まった目印の番号）
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from commandpilot.safety.classify import Rules, load_rules
from commandpilot.safety.gate import port
from commandpilot.safety.gate.gate import SendGate
from commandpilot.safety.gate.result import GateResult
from commandpilot.safety.gate.screen import ScreenState
from commandpilot.safety.gate.step import Step
from commandpilot.safety.protected import guard, values
from commandpilot.safety.protected.guard import Effective
from commandpilot.safety.protected.history import SavedState
from commandpilot.settings.config import ApprovalStage, ApprovalUnit, Comfort, Config, Safety
from commandpilot.settings.devices import model
from commandpilot.settings.devices.model import Device, DeviceList, Folder
from commandpilot.terminal.completion.prompt import learn_prompt

PROFILE_ID = "a" * 32
T0 = datetime(2026, 11, 17, 9, 0, 0, tzinfo=UTC)

_RULES: list[Rules] = []


def default_rules() -> Rules:
    if not _RULES:
        _RULES.append(load_rules("linux"))
    return _RULES[0]


class FakeClock:
    """差し替えられる時計。"""

    def __init__(self, start: datetime = T0) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, *, minutes: float = 0, seconds: float = 0) -> None:
        self.now += timedelta(minutes=minutes, seconds=seconds)


def counter_ids(prefix: str = "") -> Callable[[], str]:
    """目印の番号を、呼ぶたびに 00000001・00000002… にする（送るたびに変わる番号の代わり）。"""
    numbers = itertools.count(1)
    return lambda: f"{prefix}{next(numbers):08x}"


@dataclass
class FakeHuman:
    """偽の「人に聞く口」。``answers`` に問いの種類ごとの答え（値か、問いを受ける関数か、順に返す並び）を入れる。

    答えを決めていない問いは、``default`` の答えにする（承認は ``APPROVE``）。``None`` を決めると ``NoAnswer`` を返す。
    """

    approval: object = port.ApprovalChoice.APPROVE
    send_unknown: object = port.SendUnknownChoice.UNSURE
    target: object = port.TargetChoice.CONTINUE
    stall: object = port.StallChoice.HUMAN_OPERATES
    handover: object = port.HandoverAck.SHOWN
    interactive: bool = True
    continue_answer: bool = False
    questions: list[object] = field(default_factory=list)
    ai_answers: list[object] = field(default_factory=list)  # AI の質問（REQ-73）への答え：1回の質問ごとに、答えの並び（AiAnswer）を順に返す。足りなければ「答えなし」（None）
    ai_sets: list[object] = field(default_factory=list)  # 聞かれた AI の質問のまとまり
    on_ai_question: object = None  # 質問を受けたときに呼ぶ関数（中止の印を立てるなど）

    def _answer(self, setting: object, question: object, no_answer: port.StopKind):
        self.questions.append(question)
        if isinstance(setting, list):
            setting = setting.pop(0) if setting else None
        if callable(setting) and not isinstance(setting, (port.ApprovalChoice, port.TargetChoice)):
            setting = setting(question)
        if setting is None:
            return port.NoAnswer(no_answer)
        return setting

    def ask_approval(self, question):
        return self._answer(self.approval, question, port.StopKind.AWAITING_APPROVAL)

    def ask_send_unknown(self, question):
        return self._answer(self.send_unknown, question, port.StopKind.SEND_UNKNOWN)

    def ask_target_mismatch(self, question):
        return self._answer(self.target, question, port.StopKind.NEEDS_HUMAN)

    def ask_long_stall(self, question):
        return self._answer(self.stall, question, port.StopKind.NEEDS_HUMAN)

    def hand_over(self, question):
        return self._answer(self.handover, question, port.StopKind.NEEDS_HUMAN)

    def ask_limit(self, question):  # 流れの口（HumanPort）の問い。ゲートのテストは使わないが、同じ偽で通せるようにする
        self.questions.append(question)
        return False

    def ask_continue(self, question):
        self.questions.append(question)
        return self.continue_answer

    def ask_ai_questions(self, question):  # AI の質問（REQ-73）
        self.ai_sets.append(question)
        if callable(self.on_ai_question):
            self.on_ai_question(question)
        return self.ai_answers.pop(0) if self.ai_answers else None

    def of_type(self, kind: type) -> list:
        return [q for q in self.questions if isinstance(q, kind)]

    @property
    def approvals_asked(self) -> int:
        return len(self.of_type(port.ApprovalQuestion))


def make_device(name: str, folder: tuple[str, ...], **kw) -> Device:
    base = dict(host="192.0.2.10", kind="ssh", port=22, username="admin", encoding="utf-8", hostname=None)
    base.update(kw)
    return Device(name=name, folder=folder, **base)


def sample_devices(
    *,
    root_must: dict[str, bool | str] | None = None,
    child_must: dict[str, bool | str] | None = None,
) -> DeviceList:
    """本番（LLM の許可あり）> コア、検証（LLM の許可なし）。

    機器：core1（本番 > コア。ホスト名 core-sw01.example.local）・web01（本番。ホスト名は未登録）・lab1（検証。ホスト名 LAB-SW01）・
    rtr1（本番 > コア。ホスト名 router1）。``root_must`` は本番の必ず承認、``child_must`` はコアの必ず承認（既定は引き継ぐ）。
    """
    core = Folder("コア")
    if child_must:
        core.must_approve = {**core.must_approve, **child_must}
    prod = Folder("本番", children=[core], llm_profiles=model.LlmPermission(model.LIST_MODE, (PROFILE_ID,)))
    if root_must:
        prod.must_approve = {**prod.must_approve, **root_must}
    lab = Folder("検証", llm_profiles=model.PERMISSION_NONE)
    return DeviceList(
        roots=[prod, lab],
        devices=[
            make_device("core1", ("本番", "コア"), host="192.0.2.11", hostname="core-sw01.example.local"),
            make_device("rtr1", ("本番", "コア"), host="192.0.2.12", hostname="router1"),
            make_device("web01", ("本番",), host="192.0.2.20"),
            make_device("lab1", ("検証",), host="198.51.100.5", hostname="LAB-SW01"),
        ],
    )


def make_world(
    *,
    stage: ApprovalStage = ApprovalStage.SEMI_AUTO,
    unit: ApprovalUnit = ApprovalUnit.PER_STEP,
    reconfirm_minutes: int = 30,
    devices: DeviceList | None = None,
    root_must: dict[str, bool | str] | None = None,
    child_must: dict[str, bool | str] | None = None,
) -> tuple[Effective, Config]:
    """機器一覧と設定を作り、「画面で保存した値」をファイルの値と同じにして、今効いている値を作る（手で下げた値は無い状態）。"""
    devices = devices if devices is not None else sample_devices(root_must=root_must, child_must=child_must)
    config = Config(safety=Safety(approval_stage=stage, reconfirm_minutes=reconfirm_minutes), comfort=Comfort(approval_unit=unit))
    recorded = {item.key: item.value for item in values.file_values(config, devices)}
    return guard.compute(config, devices, SavedState(recorded=recorded)), config


def make_gate(
    human: FakeHuman | object | None = None,
    *,
    stage: ApprovalStage = ApprovalStage.SEMI_AUTO,
    unit: ApprovalUnit = ApprovalUnit.PER_STEP,
    reconfirm_minutes: int = 30,
    clock: FakeClock | None = None,
    root_must: dict[str, bool | str] | None = None,
    child_must: dict[str, bool | str] | None = None,
    devices: DeviceList | None = None,
    task_id: str = "task-1",
) -> tuple[SendGate, object, FakeClock]:
    human = human if human is not None else FakeHuman()
    clock = clock if clock is not None else FakeClock()
    protected, config = make_world(
        stage=stage, unit=unit, reconfirm_minutes=reconfirm_minutes, devices=devices, root_must=root_must, child_must=child_must
    )
    gate = SendGate(
        rules=default_rules(), protected=protected, config=config, human=human, clock=clock, id_factory=counter_ids(), task_id=task_id
    )
    return gate, human, clock


def screen(line: str = "core-sw01#", *, typing: bool = False, fullscreen: bool = False, last_line: str | None = None) -> ScreenState:
    """``line`` のプロンプトを覚えた画面。``last_line`` で最後の行だけ違う文字にできる。"""
    state = learn_prompt(line)
    assert state is not None, line
    return ScreenState(last_line=last_line if last_line is not None else line, prompt=state, has_unsent_typing=typing, in_fullscreen=fullscreen)


def step(command: str | Iterable[str], device: str = "core1", **kw) -> Step:
    commands = (command,) if isinstance(command, str) else tuple(command)
    if len(commands) > 1 and "mode" not in kw:
        from commandpilot.safety.gate.step import SendMode

        kw["mode"] = SendMode.BATCH
    return Step(device, commands, **kw)


def judge(gate: SendGate, command: str | Iterable[str], device: str = "core1", prompt: str = "core-sw01#", **kw) -> GateResult:
    return gate.evaluate(step(command, device), screen(prompt, **kw))
