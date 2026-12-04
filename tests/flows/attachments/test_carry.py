"""引き継ぎの資料の、確認・札・作業記録の側の決まり（REQ-74。flows/attachments/confirm.py・payload.py）。画面のタブでの動きは tests/gui/test_bridge_ai_carry.py。"""

from __future__ import annotations

import dataclasses

from commandpilot.flows.attachments import confirm as cf
from commandpilot.flows.attachments import payload as pl
from tests.flows.attachments.test_confirm import ASK, PARTS, Clock, Rebuild, make_gateway, router, text_set  # noqa: F401


def carried_material(text: str = "前の資料の文字\nline2", raw_text: str | None = None) -> pl.Material:
    return pl.Material(
        key="a:prev", origin=pl.ORIGIN_ATTACHMENT, name="前.txt", kind="text", sha256="1" * 64, raw_text=raw_text or text, masked_text=text,
        sections=1, carried=True,
    )


class RebuildWithCarry(Rebuild):
    """札を使うときの作り直し。札に結んだ use_carry のときだけ、前の資料を足す。"""

    def __init__(self, *args, carried=(), **kw) -> None:  # noqa: ANN002, ANN003
        super().__init__(*args, **kw)
        self.carried = tuple(carried)

    def __call__(self, raw: bool, send_images: bool, use_carry: bool = False):  # noqa: ANN204
        destinations = cf.compute_destinations(router(self.gateway, self.roles), PARTS, self.gateway, self.local)  # type: ignore[arg-type]
        return cf.build_confirmed(
            self.attachments.items(), raw=raw, send_images=send_images, destinations=destinations, ask=self.ask, device="core1",
            profile_id=self.profile_id, extra=self.carried if use_carry else (),
        )


def test_a_carried_document_is_marked_and_comes_after_the_attachments():
    rebuild = RebuildWithCarry(text_set(("今.txt", "now\n")), make_gateway(), carried=[carried_material()])
    confirmed = rebuild(False, False, True)
    assert [(d.name, d.carried, d.origin) for d in confirmed.documents] == [("今.txt", False, "attachment"), ("前.txt", True, "attachment")]
    assert [row["origin"] for row in cf.sources_view(confirmed)] == ["attachment", "carried"]
    view = confirmed.record_view()["documents"]
    assert [row["carried"] for row in view] == [False, True]
    assert "前の資料の文字" not in str(view)  # 作業記録・監査ログの要約に本文は無い


def test_the_carried_text_follows_raw_or_masked_again():
    material = carried_material(text="表（伏せた）", raw_text="表（原文 SECRET-1）")
    rebuild = RebuildWithCarry(text_set(), make_gateway(), carried=[material])
    assert rebuild(False, False, True).documents[0].text == "表（伏せた）"
    assert rebuild(True, False, True).documents[0].text == "表（原文 SECRET-1）"
    assert rebuild(False, False, True).fingerprint != rebuild(True, False, True).fingerprint


def test_the_confirmed_content_keeps_both_texts_for_the_next_carry_and_no_images():
    rebuild = RebuildWithCarry(text_set(("今.txt", "now\n")), make_gateway(), carried=[carried_material()])
    confirmed = rebuild(False, False, True)
    assert [m.name for m in confirmed.materials] == ["今.txt", "前.txt"]
    assert all(dataclasses.is_dataclass(m) and not hasattr(m, "data") and not hasattr(m, "images") for m in confirmed.materials)
    assert confirmed.materials[0].raw_text == confirmed.materials[0].masked_text


def test_the_fingerprint_changes_when_the_carry_is_used_or_not():
    rebuild = RebuildWithCarry(text_set(("今.txt", "now\n")), make_gateway(), carried=[carried_material()])
    assert rebuild(False, False, True).fingerprint != rebuild(False, False, False).fingerprint
    assert rebuild(False, False, True).fingerprint == rebuild(False, False, True).fingerprint


def test_the_ticket_is_unusable_when_the_choice_to_use_the_carry_differs(clock=None):
    clock = Clock()
    rebuild = RebuildWithCarry(text_set(("今.txt", "now\n")), make_gateway(), carried=[carried_material()])
    gate = cf.ConfirmGate(clock=clock)
    ticket = gate.issue(rebuild(False, False, True), use_carry=True)
    assert ticket.use_carry is True
    clock.now += 2
    accepted = gate.redeem(ticket.token, rebuild)  # 札に結んだ use_carry（真）で作り直すので、受かる
    assert accepted.ok and [d.name for d in accepted.confirmed.documents] == ["今.txt", "前.txt"]
    ticket = gate.issue(rebuild(False, False, True), use_carry=True)
    clock.now += 2
    wrong = gate.redeem(ticket.token, lambda raw, images, carry: rebuild(raw, images, False))  # 作り直しが、前の資料を足さない
    assert not wrong.ok and wrong.code == cf.CODE_CHANGED
    ticket = gate.issue(rebuild(False, False, False), use_carry=False)
    clock.now += 2
    other = gate.redeem(ticket.token, lambda raw, images, carry: rebuild(raw, images, True))
    assert not other.ok and other.code == cf.CODE_CHANGED


def test_same_material_in_attachments_and_carry_is_sent_once():
    attachments = text_set(("今.txt", "now\n"))
    item_material = cf.material_of_item(attachments.items()[0])
    carried = dataclasses.replace(item_material, carried=True)
    rebuild = RebuildWithCarry(attachments, make_gateway(), carried=[carried])
    confirmed = rebuild(False, False, True)
    assert [(d.name, d.carried) for d in confirmed.documents] == [("今.txt", False)]  # 添えたほうを残す


def test_a_confirmed_content_without_materials_has_no_secret_cells():
    rebuild = RebuildWithCarry(text_set(("今.txt", "now\n")), make_gateway())
    confirmed = rebuild(False, False, False)
    assert confirmed.secret_cell_total == 0 and cf.sources_view(confirmed)[0]["secret_cells"] == 0
