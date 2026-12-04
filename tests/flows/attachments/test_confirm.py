"""送る前の確認と札（REQ-72 §2。flows/attachments/confirm.py）。偽の関所の口・架空の資料だけ。"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from commandpilot.flows import investigate as flow
from commandpilot.flows.attachments import confirm as cf
from commandpilot.flows.attachments import reading
from commandpilot.flows.attachments.payload import DestinationKey
from commandpilot.flows.role_profiles import RoleRouter, RoleSettings
from commandpilot.llm.gateway import ProfileInfo
from commandpilot.settings.llm_limits import DEFAULT_INPUT_LIMITS
from tests.flows.attachments.support import MARK, in_process
from tests.pilot_attachments import builders as b

ASK = "web01 の nginx が 502 を返す原因を調べてください"
PARTS = flow.load_parts()


class StubGateway:
    """プロファイルの表だけを持つ関所の口（RoleRouter と compute_destinations が使う3つ）。許可は allowed の id だけ。"""

    def __init__(self, profiles: dict[str, ProfileInfo], allowed: set[str] | None = None) -> None:
        self.profiles = profiles
        self.allowed = set(profiles) if allowed is None else allowed

    def can_send(self, profile_id: str, permission, *, check_key: bool = True):  # noqa: ANN001, ANN201
        return None if profile_id in self.allowed else "folder_not_allowed"

    def profile_info(self, profile_id: str):  # noqa: ANN201
        return self.profiles.get(profile_id)

    def profile_summary(self, profile_id: str):  # noqa: ANN201
        info = self.profiles.get(profile_id)
        return (info.name, "https://example.invalid") if info else None


def info(profile_id: str, api_format: str = "anthropic-messages", model: str = "model-a") -> ProfileInfo:
    return ProfileInfo(profile_id, f"名前-{profile_id}", api_format, model)


def make_gateway(**more) -> StubGateway:
    return StubGateway({"main": info("main"), "other": info("other", "chat-completions", "model-o")}, **more)


def router(gateway: StubGateway, roles: RoleSettings | None = None) -> RoleRouter:
    return RoleRouter(gateway=gateway, device="core1", main_id="main", roles=roles or RoleSettings())  # type: ignore[arg-type]


def text_set(*pairs: tuple[str, str]) -> reading.AttachmentSet:
    attachments = reading.AttachmentSet(extractor=in_process)
    for name, text in pairs:
        assert attachments.add(name, text.encode()).ok
    return attachments


class Rebuild:
    """札を使うときに、今の内容・依頼の文・送り先で確認済みの中身を作り直す関数（画面の側と同じことをする）。"""

    def __init__(self, attachments: reading.AttachmentSet, gateway: StubGateway, *, ask: str = ASK, roles=None, local=lambda _id: False) -> None:  # noqa: ANN001
        self.attachments, self.gateway, self.ask, self.roles, self.local = attachments, gateway, ask, roles, local
        self.profile_id = "main"

    def __call__(self, raw: bool, send_images: bool, use_carry: bool = False):  # noqa: ANN204
        destinations = cf.compute_destinations(router(self.gateway, self.roles), PARTS, self.gateway, self.local)  # type: ignore[arg-type]
        return cf.build_confirmed(
            self.attachments.items(), raw=raw, send_images=send_images, destinations=destinations, ask=self.ask, device="core1",
            profile_id=self.profile_id,
        )


@dataclass
class Clock:
    now: float = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


def issue(gate: cf.ConfirmGate, rebuild: Rebuild, *, raw: bool = False, images: bool = False):
    return gate.issue(rebuild(raw, images))


# --- 札の決まり ---


def test_a_ticket_is_used_once(clock: Clock):
    rebuild = Rebuild(text_set(("a.txt", "one\n")), make_gateway())
    gate = cf.ConfirmGate(clock=clock)
    ticket = issue(gate, rebuild)
    clock.now += 2
    first = gate.redeem(ticket.token, rebuild)
    assert first.ok and first.confirmed is not None and first.confirmed.documents[0].name == "a.txt"
    again = gate.redeem(ticket.token, rebuild)
    assert not again.ok and again.code == cf.CODE_MISSING and again.text == cf.REFUSAL_TEXTS[cf.CODE_MISSING]


def test_the_ticket_expires_after_ten_minutes(clock: Clock):
    rebuild = Rebuild(text_set(("a.txt", "one\n")), make_gateway())
    gate = cf.ConfirmGate(clock=clock)
    ticket = issue(gate, rebuild)
    clock.now += cf.TICKET_TTL_SECONDS + 1
    refused = gate.redeem(ticket.token, rebuild)
    assert not refused.ok and refused.code == cf.CODE_EXPIRED
    ticket = issue(gate, rebuild)
    clock.now += cf.TICKET_TTL_SECONDS - 1  # 期限の内側
    assert gate.redeem(ticket.token, rebuild).ok


def test_it_is_not_accepted_in_the_first_second(clock: Clock):
    rebuild = Rebuild(text_set(("a.txt", "one\n")), make_gateway())
    gate = cf.ConfirmGate(clock=clock)
    ticket = issue(gate, rebuild)
    clock.now += 0.5
    refused = gate.redeem(ticket.token, rebuild)
    assert not refused.ok and refused.code == cf.CODE_TOO_SOON
    # 取り外してから確かめるので、失敗した札はもう使えない（もう一度出す必要がある）
    clock.now += 5
    assert gate.redeem(ticket.token, rebuild).code == cf.CODE_MISSING


def test_a_wrong_or_missing_token_is_refused_and_still_takes_the_ticket_away(clock: Clock):
    rebuild = Rebuild(text_set(("a.txt", "one\n")), make_gateway())
    gate = cf.ConfirmGate(clock=clock)
    assert gate.redeem("nothing", rebuild).code == cf.CODE_MISSING
    ticket = issue(gate, rebuild)
    clock.now += 2
    assert gate.redeem("wrong", rebuild).code == cf.CODE_MISSING
    assert gate.redeem(ticket.token, rebuild).code == cf.CODE_MISSING  # 間違った札で試した後は、本物も使えない
    assert gate.redeem(None, rebuild).code == cf.CODE_MISSING


def test_a_new_ticket_makes_the_old_one_unusable(clock: Clock):
    rebuild = Rebuild(text_set(("a.txt", "one\n")), make_gateway())
    gate = cf.ConfirmGate(clock=clock)
    old = issue(gate, rebuild)
    new = issue(gate, rebuild)
    assert old.token != new.token
    clock.now += 2
    assert gate.redeem(old.token, rebuild).code == cf.CODE_MISSING


def test_cancel_throws_the_ticket_away(clock: Clock):
    rebuild = Rebuild(text_set(("a.txt", "one\n")), make_gateway())
    gate = cf.ConfirmGate(clock=clock)
    ticket = issue(gate, rebuild)
    assert gate.pending
    gate.cancel()
    assert not gate.pending
    clock.now += 2
    assert gate.redeem(ticket.token, rebuild).code == cf.CODE_MISSING


# --- 変わったら使えない ---


def redeem_after(change, clock: Clock, *, raw: bool = False, images: bool = False, files=(("a.txt", "one\n"),), roles=None):  # noqa: ANN001
    attachments = text_set(*files)
    gateway = make_gateway()
    rebuild = Rebuild(attachments, gateway, roles=roles)
    gate = cf.ConfirmGate(clock=clock)
    ticket = issue(gate, rebuild, raw=raw, images=images)
    change(attachments, gateway, rebuild)
    clock.now += 2
    return gate.redeem(ticket.token, rebuild)


def test_unchanged_is_accepted(clock: Clock):
    assert redeem_after(lambda *_: None, clock).ok


def test_a_change_of_content_is_refused(clock: Clock):
    def change(attachments, gateway, rebuild):  # noqa: ANN001, ANN202
        assert attachments.add("b.txt", b"another\n").ok

    assert redeem_after(change, clock).code == cf.CODE_CHANGED


def test_a_removed_attachment_is_refused(clock: Clock):
    def change(attachments, gateway, rebuild):  # noqa: ANN001, ANN202
        attachments.remove(attachments.items()[0].id)

    assert redeem_after(change, clock).code == cf.CODE_CHANGED


def test_a_change_of_reading_options_is_refused(clock: Clock):
    def change(attachments, gateway, rebuild):  # noqa: ANN001, ANN202
        assert attachments.set_options(attachments.items()[0].id, {"line_range": "1-1"}).ok

    assert redeem_after(change, clock, files=(("a.txt", "one\ntwo\nthree\n"),)).code == cf.CODE_CHANGED


def test_a_change_of_ask_is_refused(clock: Clock):
    def change(attachments, gateway, rebuild):  # noqa: ANN001, ANN202
        rebuild.ask = ASK + "（追記）"

    assert redeem_after(change, clock).code == cf.CODE_CHANGED


def test_a_change_of_chosen_profile_or_device_is_refused(clock: Clock):
    def change(attachments, gateway, rebuild):  # noqa: ANN001, ANN202
        rebuild.profile_id = "other"

    assert redeem_after(change, clock).code == cf.CODE_CHANGED


def test_a_change_of_model_is_refused(clock: Clock):
    def change(attachments, gateway, rebuild):  # noqa: ANN001, ANN202
        gateway.profiles["main"] = info("main", model="model-b")

    assert redeem_after(change, clock).code == cf.CODE_CHANGED


def test_a_change_of_the_profile_format_still_changes_the_destination_only_by_model_or_id(clock: Clock):
    # 形式だけが変わっても、送り先の印（部品・id・モデル）は同じ。形式が変わって画像を送れなくなる場合は、画像の選択の確かめで止まる
    def change(attachments, gateway, rebuild):  # noqa: ANN001, ANN202
        gateway.profiles["main"] = info("main", "chat-completions", "model-a")

    assert redeem_after(change, clock).ok


def test_a_change_of_role_settings_is_refused(clock: Clock):
    attachments = text_set(("a.txt", "one\n"))
    gateway = make_gateway()
    rebuild = Rebuild(attachments, gateway)
    gate = cf.ConfirmGate(clock=clock)
    ticket = issue(gate, rebuild)
    rebuild.roles = RoleSettings(fast="other")  # 依頼の整理（fast）の送り先が other に変わる
    clock.now += 2
    assert gate.redeem(ticket.token, rebuild).code == cf.CODE_CHANGED


def test_a_change_of_per_part_settings_is_refused(clock: Clock):
    attachments = text_set(("a.txt", "one\n"))
    gateway = make_gateway()
    rebuild = Rebuild(attachments, gateway)
    gate = cf.ConfirmGate(clock=clock)
    ticket = issue(gate, rebuild)
    rebuild.roles = RoleSettings(parts=(("report", "other"),))
    clock.now += 2
    assert gate.redeem(ticket.token, rebuild).code == cf.CODE_CHANGED


def test_the_choice_is_part_of_the_ticket(clock: Clock):
    """札は、出したときの選択（原文・画像）で作り直すので、選択を変えるには新しい札が要る。別の札の選択では受けない。"""
    attachments = text_set(("a.txt", "one\n"))
    rebuild = Rebuild(attachments, make_gateway())
    gate = cf.ConfirmGate(clock=clock)
    masked_ticket = issue(gate, rebuild, raw=False)
    raw_ticket = issue(gate, rebuild, raw=True)
    clock.now += 2
    accepted = gate.redeem(raw_ticket.token, rebuild)
    assert accepted.ok and accepted.confirmed.raw is True
    assert gate.redeem(masked_ticket.token, rebuild).code == cf.CODE_MISSING  # 古い札は、新しく出した時点で使えない
    assert rebuild(False, False).fingerprint != rebuild(True, False).fingerprint
    assert rebuild(False, False).fingerprint != rebuild(False, True).fingerprint


def test_the_ticket_holds_no_content(clock: Clock):
    rebuild = Rebuild(text_set(("a.txt", f"{MARK} body\n")), make_gateway())
    gate = cf.ConfirmGate(clock=clock)
    ticket = issue(gate, rebuild)
    assert MARK not in repr(ticket)  # 札に本文は入らない（指紋と選択と送り先だけ）


# --- 送り先・既定 ---


def test_destinations_cover_the_three_parts_with_role_and_part_settings():
    gateway = make_gateway()
    dests = cf.compute_destinations(router(gateway), PARTS, gateway, lambda _id: False)  # type: ignore[arg-type]
    assert [d.part for d in dests] == ["intake", "next_step", "report"]
    assert {d.profile_id for d in dests} == {"main"}
    roles = RoleSettings(fast="other", parts=(("report", "main"),))
    dests = cf.compute_destinations(router(gateway, roles), PARTS, gateway, lambda _id: False)  # type: ignore[arg-type]
    by_part = {d.part: d for d in dests}
    assert by_part["intake"].profile_id == "other" and by_part["intake"].key.model == "model-o"
    assert by_part["next_step"].profile_id == "main"  # strong は設定なし → 主
    assert by_part["report"].profile_id == "main"  # パーツごとの設定が役割より先
    assert all(d.profile_name.startswith("名前-") for d in dests)


def test_a_destination_that_cannot_be_used_falls_back_to_the_main_profile():
    gateway = make_gateway(allowed={"main"})
    dests = cf.compute_destinations(router(gateway, RoleSettings(fast="other")), PARTS, gateway, lambda _id: False)  # type: ignore[arg-type]
    assert {d.profile_id for d in dests} == {"main"}  # 流れと同じ決め方（許可の無い先には送らない）


def test_default_is_raw_only_when_every_destination_is_local():
    gateway = make_gateway()
    roles = RoleSettings(fast="other")
    both_local = cf.compute_destinations(router(gateway, roles), PARTS, gateway, lambda _id: True)  # type: ignore[arg-type]
    one_external = cf.compute_destinations(router(gateway, roles), PARTS, gateway, lambda pid: pid == "main")  # type: ignore[arg-type]
    none_local = cf.compute_destinations(router(gateway, roles), PARTS, gateway, lambda _id: False)  # type: ignore[arg-type]
    assert cf.default_raw(both_local) is True
    assert cf.default_raw(one_external) is False
    assert cf.default_raw(none_local) is False
    assert cf.default_raw(()) is False


def test_images_are_selectable_only_when_the_image_parts_can_send_them():
    gateway = StubGateway({"main": info("main"), "cli": info("cli", "claude-code-cli", ""), "http": info("http", "custom-http-json", "m")})
    dests = cf.compute_destinations(router(gateway), PARTS, gateway, lambda _id: False)  # type: ignore[arg-type]
    assert cf.images_choice(dests) == (True, "")
    cli = cf.compute_destinations(router(gateway, RoleSettings(fast="cli")), PARTS, gateway, lambda _id: False)  # type: ignore[arg-type]
    ok, reason = cf.images_choice(cli)
    assert not ok and "名前-cli" in reason and "画像を送れない形式" in reason
    # 依頼の整理（fast）が CLI でも、報告（strong）が API でも、画像を渡す部品の1つが送れないなら選べない
    mixed = cf.compute_destinations(router(gateway, RoleSettings(strong="http")), PARTS, gateway, lambda _id: False)  # type: ignore[arg-type]
    ok, reason = cf.images_choice(mixed)
    assert not ok and "名前-http" in reason


def test_next_step_does_not_count_for_images():
    gateway = StubGateway({"main": info("main"), "cli": info("cli", "claude-code-cli", "")})
    roles = RoleSettings(parts=(("next_step", "cli"),))  # 次の一手だけが CLI：次の一手には画像を渡さないので、画像は選べる
    dests = cf.compute_destinations(router(gateway, roles), PARTS, gateway, lambda _id: False)  # type: ignore[arg-type]
    assert cf.images_choice(dests) == (True, "")


def test_a_destination_key_is_part_profile_and_model():
    gateway = make_gateway()
    dests = cf.compute_destinations(router(gateway), PARTS, gateway, lambda _id: False)  # type: ignore[arg-type]
    assert dests[0].key == DestinationKey("intake", "main", "model-a")


# --- プレビュー ---


def preview(attachments, gateway=None, *, raw=None, images=False, local=lambda _id: False, secrets=()):  # noqa: ANN001, ANN202
    gateway = gateway or make_gateway()
    return cf.build_preview(
        attachments.items(), ask=ASK, device="core1", profile_id="main", raw=raw, send_images=images, parts=PARTS,
        router=router(gateway), gateway=gateway, is_local=local, limits_of=lambda _id: DEFAULT_INPUT_LIMITS,  # type: ignore[arg-type]
        known_secrets=secrets,
    )


def test_the_preview_has_destinations_prompt_excerpt_and_counts():
    attachments = text_set(("設計.txt", "hostname web01\nenable secret 5 $1$abcd$fakehashfakehashfake\n"))
    shown = preview(attachments)
    assert isinstance(shown, cf.PreviewData)
    assert shown.raw is False and shown.default_raw is False  # 外部だけ：既定は伏せる
    assert "参考の資料：設計.txt" in shown.prompt and "hostname web01" in shown.prompt
    assert "fakehashfakehashfake" not in shown.prompt
    assert shown.next_step_excerpt.startswith("■ 設計.txt") and "fakehashfakehashfake" not in shown.next_step_excerpt
    assert shown.counts.any and shown.counts.total_lines >= 1
    assert shown.attachments_chars[0][0] == "設計.txt" and shown.attachments_chars[0][3] is False
    assert cf.destinations_view(shown.destinations)[0]["profile"] == "名前-main"


def test_switching_to_raw_changes_the_preview_and_the_default_follows_local():
    attachments = text_set(("設計.txt", "enable secret 5 $1$abcd$fakehashfakehashfake\n"))
    masked = preview(attachments, raw=False)
    raw = preview(attachments, raw=True)
    assert "fakehashfakehashfake" not in masked.prompt and "fakehashfakehashfake" in raw.prompt
    assert raw.counts.total_lines == 0 and raw.raw is True
    assert masked.confirmed.fingerprint != raw.confirmed.fingerprint
    assert preview(attachments, local=lambda _id: True).raw is True  # 全部 PC 内：既定は原文
    assert preview(attachments, local=lambda _id: False).raw is False


def test_the_preview_of_raw_does_not_stop_on_a_secret_in_the_attachment():
    attachments = text_set(("設計.txt", "the device password is Tr0ub4dor-fake-9\n"))
    shown = preview(attachments, raw=True, secrets=("Tr0ub4dor-fake-9",))
    assert isinstance(shown, cf.PreviewData) and "Tr0ub4dor-fake-9" in shown.prompt
    masked = preview(attachments, raw=False, secrets=("Tr0ub4dor-fake-9",))
    assert isinstance(masked, cf.PreviewData) and "Tr0ub4dor-fake-9" not in masked.prompt


def test_images_are_chosen_only_when_asked_and_possible():
    attachments = reading.AttachmentSet(extractor=in_process)
    assert attachments.add("a.png", b.png()).ok
    assert attachments.add("a.txt", b"text\n").ok
    none = preview(attachments)
    assert none.send_images is False and none.image_thumbnails == () and none.images_selectable is True
    sent = preview(attachments, images=True)
    assert sent.send_images is True and [name for name, _url in sent.image_thumbnails] == ["a.png#i1"]
    assert sent.image_thumbnails[0][1].startswith("data:image/") and sent.image_tokens > 0
    assert sent.confirmed.images_for("intake") and sent.confirmed.images_for("report")
    assert sent.confirmed.images_for("next_step") == ()  # 次の一手には画像を渡さない
    assert sent.confirmed.images_for("read_output") == ()


def test_images_cannot_be_chosen_for_a_format_that_cannot_send_them_and_the_reason_is_given():
    gateway = StubGateway({"main": info("main", "claude-code-cli", "")})
    attachments = reading.AttachmentSet(extractor=in_process)
    assert attachments.add("a.png", b.png()).ok
    shown = preview(attachments, gateway, images=True)
    assert shown.images_selectable is False and shown.send_images is False  # 選んでも送らない
    assert "名前-main" in shown.images_reason and shown.image_thumbnails == ()


def test_a_too_long_attachment_gives_a_problem_with_a_message():
    big = "line of text\n" * 8000
    shown = preview(text_set(("big.txt", big)))
    assert isinstance(shown, cf.PreviewData)  # 切って収まる
    assert shown.truncated and shown.truncated[0][0] == "参考の資料：big.txt"
