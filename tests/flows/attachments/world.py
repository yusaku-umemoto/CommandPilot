"""資料の添付の、調査の流れまで通す試験の道具立て（REQ-72）。偽の機器・偽の LLM・偽の人（tests/flows/investigate_support.py）に、資料を足す。"""

from __future__ import annotations

import time
from collections.abc import Sequence

from commandpilot.flows import investigate as flow
from commandpilot.flows.attachments import confirm as cf
from commandpilot.flows.attachments import reading
from commandpilot.flows.attachments.payload import ConfirmedAttachments, Material
from commandpilot.flows.folder_permission import ProtectedFolderPermission
from commandpilot.flows.role_profiles import RoleRouter, RoleSettings
from commandpilot.llm.gateway import Gateway
from commandpilot.llm.gateway.fake import FAKE_PROFILE_ID, _FakeKeyring, write_fake_profiles
from commandpilot.safety.audit import AuditLog
from commandpilot.safety.classify import load_rules
from commandpilot.safety.gate.waiting import WaitSettings
from commandpilot.settings.llm_limits import DEFAULT_INPUT_LIMITS
from commandpilot.settings.llm_usage import Limits, LlmUsageSettings
from tests.flows.attachments.support import in_process
from tests.flows.investigate_support import ASK, Brain, FlowWorld, make_flow_world, plan, sufficient  # noqa: F401

BASE_SCRIPTS = {"hostname": {"output": "web01\r\n"}, "uname -a": {"output": "Linux web01 6.1.0 x86_64\r\n"}}


def attach_set(*files: tuple[str, bytes]) -> reading.AttachmentSet:
    attachments = reading.AttachmentSet(extractor=in_process)
    for name, data in files:
        result = attachments.add(name, data)
        assert result.ok, (name, result)
    return attachments


def use_api_profile(world: FlowWorld, api_format: str = "anthropic-messages") -> None:
    """世界の LLM のプロファイルを、画像を送れる API の形式の偽にする（偽の接続を差し込むので、どこへも送らない）。"""
    profiles_file = world.root / "llm-profiles.json"
    write_fake_profiles(profiles_file, api_format)
    limit = 1_000_000
    world.gateway = Gateway(
        profiles_file=profiles_file, data_dir=world.root / "data",
        settings=LlmUsageSettings(Limits(per_minute=limit, per_hour=limit, per_day=limit, per_task=limit, monthly_yen=limit)),
        clock=time.time, environ={}, key_loader=lambda: _FakeKeyring,
        client_factory=lambda profile, wire, custom, api_key, environ: world.client,
        folder_permission=ProtectedFolderPermission(world.protected),
    )


def use_gui_audit(world: FlowWorld) -> None:
    """資料の送信の記録は、画面（入口 gui）だけが書ける。世界の監査ログを入口 gui のものにする。"""
    world.audit = AuditLog(world.root / "data" / "audit" / "audit.jsonl", entrance="gui")


def router_of(world: FlowWorld, roles: RoleSettings | None = None) -> RoleRouter:
    return RoleRouter(gateway=world.gateway, device="core1", main_id=FAKE_PROFILE_ID, roles=roles or RoleSettings())


def confirmed_for(
    world: FlowWorld,
    attachments: reading.AttachmentSet,
    *,
    raw: bool = False,
    images: bool = False,
    ask: str = ASK,
    local: bool = False,
    roles: RoleSettings | None = None,
    extra: Sequence[Material] = (),
) -> ConfirmedAttachments:
    destinations = cf.compute_destinations(router_of(world, roles), flow.load_parts(), world.gateway, lambda _id: local)
    selectable, _reason = cf.images_choice(destinations)
    return cf.build_confirmed(
        attachments.items(), raw=raw, send_images=images and selectable, destinations=destinations, ask=ask,
        device="core1", profile_id=FAKE_PROFILE_ID, extra=extra,
    )


def preview_for(
    world: FlowWorld,
    attachments: reading.AttachmentSet,
    *,
    raw: bool | None = None,
    images: bool = False,
    ask: str = ASK,
    local: bool = False,
    roles: RoleSettings | None = None,
    secrets: Sequence[str] = (),
    extra: Sequence[Material] = (),
    carry_reason: str = "",
):
    return cf.build_preview(
        attachments.items(), ask=ask, device="core1", profile_id=FAKE_PROFILE_ID, raw=raw, send_images=images,
        parts=flow.load_parts(), router=router_of(world, roles), gateway=world.gateway, is_local=lambda _id: local,
        limits_of=lambda _id: DEFAULT_INPUT_LIMITS, known_secrets=secrets, extra=extra, carry_reason=carry_reason,
    )


def run_with(world: FlowWorld, confirmed: ConfirmedAttachments | None, *, ask: str = ASK, **more):
    """世界の調査の流れを、確認済みの資料つきで動かす（FlowWorld.run と同じ道具立て）。"""
    return flow.run_investigate(
        flow.DeviceInvestigateRequest(ask=ask, device="core1", profile_id=FAKE_PROFILE_ID, attachments=confirmed),
        link=world.device.gate_link, protected=world.protected, config=world.config, rules=load_rules(world.platform),
        profile=world.profile, gateway=world.gateway, task=world.task, audit=world.audit, human=world.human,
        progress=world.progress, waiting=WaitSettings(poll_seconds=0.01, long_stall_seconds=0.4, snapshot_seconds=2.0),
        clock=world._clock, sleep=world._sleep, **more,
    )
