"""送る前の確認（REQ-72 §2、ADR-0037 決定3〜5）：送り先の一覧・既定の選び方・プレビュー・1回だけ使える札。

資料を LLM へ送る前に、人が確認の画面で次を確かめる。この確認を経ない資料は、調べる流れから送れない。

- **送り先**：役割（fast・strong）と部品ごとの設定から、資料を渡す部品（依頼の整理・次の一手・報告）の送り先を全部
- **実際に送る文**：関所の ``preview_request`` を、本物と同じ秘密の語で通したもの（伏せ字を選んだなら、その後）
- **画像**：縮小して見せる。「画像には伏せ字が効きません」。送り先が画像を送れない形式なら選べず、理由を出す
- **既定**：送り先が全部「PC 内」なら原文、1つでも外部なら伏せる。画像は既定で送らない

札（``ConfirmGate``）は、確認した内容の SHA-256 と送り先に結ぶ。1回だけ使える・10分で切れる・出してから1秒たつまでは受けない・
内容・選択・送り先が変わったら使えない・取り消せる。使うときは、先に札を取り外してから確かめる（失敗しても札は戻らない）。
"""

from __future__ import annotations

import hashlib
import json
import secrets as token_source
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from commandpilot.flows.attachments import payload as pl
from commandpilot.flows.attachments.payload import (
    ATTACHMENT_PARTS,
    IMAGE_PARTS,
    ConfirmedAttachments,
    ConfirmedDocument,
    ConfirmedImage,
    DestinationKey,
    Material,
)
from commandpilot.flows.attachments.reading import Item, options_key, thumbnail
from commandpilot.flows.role_profiles import RoleRouter, part_label
from commandpilot.llm.gateway import Gateway, GatewayRequest, NotSent, Preview, preview_request
from commandpilot.llm.gateway.connect import traits_of
from commandpilot.parts.loader import LoadedPart, run_part
from commandpilot.parts.runtime import STOP_DRY_RUN, PartHalted
from commandpilot.safety.masking import MaskCounts, count_masked, mask_text
from commandpilot.settings.llm_limits import InputLimits

TICKET_TTL_SECONDS: Final = 600.0  # 札の期限（10分）
MIN_WAIT_SECONDS: Final = 1.0  # 札を出してから受けるまでの最短（今の AI の欄の確認の決まり）

CODE_MISSING: Final = "missing"
CODE_EXPIRED: Final = "expired"
CODE_TOO_SOON: Final = "too_soon"
CODE_CHANGED: Final = "changed"
CODE_NO_INTAKE: Final = "no_intake"

REFUSAL_TEXTS: Final[Mapping[str, str]] = {
    CODE_MISSING: "資料の送信の確認がありません。「調査を開始」から確認の画面を開いてください",
    CODE_EXPIRED: "確認の有効期限（10分）が過ぎました。もう一度、確認の画面を開いてください",
    CODE_TOO_SOON: "確認の画面を出してから1秒たっていません。内容を確認してから押してください",
    CODE_CHANGED: "資料・選択・依頼の文・送り先のどれかが、確認したときから変わりました。もう一度、確認の画面を開いてください",
}

RAW_WARNING: Final = "資料の中のパスワードや鍵も伏せずに送ります"
IMAGE_WARNING: Final = "画像には伏せ字が効きません"
API_KEY_NOTE: Final = "接続の API キーは、確認のためには読みません。送るときに、関所が伏せます"


@dataclass(frozen=True)
class Destination:
    """資料が届きうる送り先1つ。local は、人が「PC 内の LLM」の印を付けたプロファイルか。"""

    key: DestinationKey
    role: str
    profile_name: str
    api_format: str
    local: bool
    images_ok: bool

    @property
    def part(self) -> str:
        return self.key.part

    @property
    def profile_id(self) -> str:
        return self.key.profile_id


def compute_destinations(
    router: RoleRouter, parts: Mapping[str, LoadedPart], gateway: Gateway, is_local: Callable[[str], bool]
) -> tuple[Destination, ...]:
    """資料を渡す部品（依頼の整理・次の一手・報告）それぞれの送り先。役割と部品ごとの設定を、流れと同じ決め方（``RoleRouter.decide``）で当てる。"""
    found: list[Destination] = []
    for part in ATTACHMENT_PARTS:
        loaded = parts.get(part)
        role = loaded.spec.model if loaded is not None else ""
        decision = router.decide(part, role)
        info = gateway.profile_info(decision.called_id)
        api_format = info.api_format if info is not None else ""
        found.append(
            Destination(
                DestinationKey(part, decision.called_id, (info.model or "") if info is not None else ""),
                role,
                info.name if info is not None else decision.called_id,
                api_format,
                is_local(decision.called_id),
                traits_of(api_format).images if info is not None else False,
            )
        )
    return tuple(found)


def default_raw(destinations: Sequence[Destination]) -> bool:
    """既定：送り先が全部 PC 内なら原文、1つでも外部なら伏せる。"""
    return bool(destinations) and all(d.local for d in destinations)


def images_choice(destinations: Sequence[Destination]) -> tuple[bool, str]:
    """画像を選べるか（画像を渡す部品の送り先が、全部画像を送れる形式のときだけ）。選べないときは理由（プロファイル名つき）。"""
    blocked: list[str] = []
    for d in destinations:
        if d.part in IMAGE_PARTS and not d.images_ok and d.profile_name not in blocked:
            blocked.append(d.profile_name)
    if not blocked:
        return True, ""
    names = "・".join(f"「{name}」" for name in blocked)
    return False, f"{names}は画像を送れない形式（CLI・custom-http-json）なので、画像は送れません"


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def material_of_item(item: Item) -> Material | None:
    """添付のファイル1つを、文字の資料にする（読めていないファイルは None）。原文と伏せた後は同じ（伏せ字は関所がかける）。"""
    document = item.document
    if document is None:
        return None
    text = pl.document_text(document)
    return Material(
        key=f"a:{item.sha256}:{pl.sha256_of(text)[:16]}", origin=pl.ORIGIN_ATTACHMENT, name=item.name, kind=document.kind,
        sha256=item.sha256, raw_text=text, masked_text=text, sections=len(document.sections),
        options=pl.options_text(options_key(item.options)),
    )


def build_confirmed(
    items: Sequence[Item],
    *,
    raw: bool,
    send_images: bool,
    destinations: Sequence[Destination],
    ask: str,
    device: str,
    profile_id: str,
    extra: Sequence[Material] = (),
) -> ConfirmedAttachments:
    """今の添付の一覧と、足す資料（選んだ案件の箇所・引き継いだ前の資料。``extra``）から、確認済みの中身を作る。
    内容の SHA-256（札に結ぶ）は、次をまとめた正規化 JSON から求める：
    資料ごとの印（key）・出どころ・SHA-256・読み方の指定・原文の SHA-256・送る文の SHA-256・引き継ぎか、画像の SHA-256、
    選んだもの（伏せる／原文・画像）、依頼の文の SHA-256・機器名・選んだプロファイル、送り先。
    同じ印（key）の資料は1つだけ（先に出てきたものを残す。引き継ぎは、添付・選んだ箇所より後ろ）。"""
    materials: list[Material] = []
    images: list[ConfirmedImage] = []
    for item in items:
        material = material_of_item(item)
        if material is None or item.document is None:
            continue
        materials.append(material)
        for image in item.document.images:
            images.append(
                ConfirmedImage(
                    f"{item.name}#{image.id}", image.mime, image.data, image.width, image.height,
                    hashlib.sha256(image.data).hexdigest(),
                )
            )
    materials.extend(sorted(extra, key=lambda m: m.carried))  # 引き継ぎは後ろ（同じ並びの中の順は変えない）
    seen: set[str] = set()
    unique: list[Material] = []
    for material in materials:
        if material.key in seen:
            continue
        seen.add(material.key)
        unique.append(material)
    documents = tuple(_confirmed_document(m, raw) for m in unique)
    keys = tuple(d.key for d in destinations)
    summary = {
        "documents": [
            {
                "key": d.key, "origin": d.origin, "sha256": d.sha256, "options": d.options, "text_sha256": d.text_sha256,
                "raw_sha256": pl.sha256_of(m.raw_text), "carried": d.carried,
            }
            for d, m in zip(documents, unique, strict=True)
        ],
        "images": [i.sha256 for i in images],
        "raw": raw,
        "send_images": send_images,
        "ask_sha256": pl.sha256_of(ask),
        "device": device,
        "profile_id": profile_id,
        "destinations": [k.as_dict() for k in keys],
    }
    fingerprint = hashlib.sha256(_canonical(summary).encode("utf-8")).hexdigest()
    return ConfirmedAttachments(documents, tuple(images), raw, send_images, fingerprint, keys, tuple(unique))


def _confirmed_document(material: Material, raw: bool) -> ConfirmedDocument:
    text = material.sent_text(raw)
    return ConfirmedDocument(
        name=material.name, kind=material.kind, sha256=material.sha256, text=text, text_sha256=pl.sha256_of(text),
        sections=material.sections, options=material.options, origin=material.origin, case=material.case, source=material.source,
        secret_cells=material.secret_cells, carried=material.carried, key=material.key,
    )


# ---------------------------------------------------------------- プレビュー


@dataclass(frozen=True)
class Problem:
    """プレビューを作れない。何も送っていない。"""

    code: str
    text: str


@dataclass(frozen=True)
class PreviewData:
    """確認の画面に出すもの（送らずに組み立てた中身）。"""

    destinations: tuple[Destination, ...]
    default_raw: bool
    raw: bool
    send_images: bool
    images_selectable: bool
    images_reason: str
    prompt: str  # 依頼の整理に実際に送る文（伏せ字を選んだならその後）
    next_step_excerpt: str  # 次の一手へ送る抜粋（伏せ字の後で、長さの上限で切ったもの）
    image_thumbnails: tuple[tuple[str, str], ...]  # （名前, 縮小画像の data: の URL）
    image_tokens: int
    counts: MaskCounts
    confirmed: ConfirmedAttachments
    attachments_chars: tuple[tuple[str, int, str, bool], ...] = ()  # 送る文に入る資料ごとの（名前, 文字数, SHA-256, 原文か）
    truncated: tuple[tuple[str, int], ...] = ()  # 切ったデータ（名前, 省いた行数）
    # REQ-74：資料ごとの出どころ（attachment・project・carried の別、案件・出典・印のセルの数。送る文を持つ資料だけ。attachments_chars と同じ並び）
    sources: tuple[dict[str, object], ...] = ()
    secret_cells: int = 0  # 秘密の印のセルの合計
    carry_reason: str = ""  # 前の資料を使えない理由（使えるとき・前の資料が無いときは空）


def sources_view(confirmed: ConfirmedAttachments) -> tuple[dict[str, object], ...]:
    """確認の画面に出す、資料ごとの出どころ（送る文を持つ資料だけ。送る文の並びと同じ）。"""
    rows: list[dict[str, object]] = []
    for doc in confirmed.documents:
        if not doc.text:
            continue
        origin = "carried" if doc.carried else doc.origin
        rows.append({"origin": origin, "case": doc.case, "source": doc.source, "secret_cells": doc.secret_cells, "key": doc.key})
    return tuple(rows)


def build_preview(
    items: Sequence[Item],
    *,
    ask: str,
    device: str,
    profile_id: str,
    raw: bool | None,
    send_images: bool,
    parts: Mapping[str, LoadedPart],
    router: RoleRouter,
    gateway: Gateway,
    is_local: Callable[[str], bool],
    limits_of: Callable[[str], InputLimits],
    known_secrets: Sequence[str] = (),
    extra: Sequence[Material] = (),
    carry_reason: str = "",
    previous_request: Mapping[str, Any] | None = None,
) -> PreviewData | Problem:
    """送らずに、確認の画面に出す中身を組み立てる。送る文は、本物と同じ関所の処理（``preview_request``）を通す。

    raw が None のときは既定（全部 PC 内なら原文）。画像を選んでも送り先が送れない形式なら、画像は送らない（send_images を偽にする）。
    ``known_secrets`` は、流れが関所へ渡す秘密の語と同じもの（API キーは読まない。送るときに関所が伏せる）。
    """
    destinations = compute_destinations(router, parts, gateway, is_local)
    use_raw = default_raw(destinations) if raw is None else raw
    selectable, reason = images_choice(destinations)
    use_images = bool(send_images and selectable)
    confirmed = build_confirmed(
        items, raw=use_raw, send_images=use_images, destinations=destinations, ask=ask, device=device, profile_id=profile_id,
        extra=extra,
    )
    intake = parts.get(pl.PART_INTAKE)
    by_part = {d.part: d for d in destinations}
    if intake is None or pl.PART_INTAKE not in by_part:
        return Problem(CODE_NO_INTAKE, "依頼の整理の処理を使えないので、プレビューを作れません")
    secrets = tuple(s for s in known_secrets if s)

    def sender(llm_request: GatewayRequest) -> Preview | NotSent:
        base = llm_request
        if secrets:
            base = _with_secrets(base, secrets)
        sent = confirmed.apply(base)
        dest = by_part[pl.PART_INTAKE]
        return preview_request(
            sent, typed_api=traits_of(dest.api_format).typed_api, limits=limits_of(dest.profile_id),
            images_supported=dest.images_ok,
        )

    # REQ-86：続けての質問のとき、本物と同じ「前の依頼」の区切りを入れる（確認の画面に出す文は、実際に送る文と同じにする）
    more = {"previous_request": dict(previous_request)} if previous_request else {}
    value = intake.input_model(user_text=ask, target_kind="device", targets=[device], **more)
    result = run_part(intake, value, sender)
    if not (isinstance(result, PartHalted) and result.reason == STOP_DRY_RUN and result.preview is not None):
        if isinstance(result, PartHalted) and isinstance(result.result, NotSent):
            return Problem(result.result.reason, _not_sent_text(result.result.reason))
        return Problem("preview_failed", "送る中身を作れませんでした")
    shown = result.preview
    excerpt = _next_step_excerpt(confirmed, parts, by_part, limits_of, secrets)
    counts = _count_all(confirmed, secrets) if not use_raw else MaskCounts(0, 0, 0, 0, 0)
    thumbs = tuple((image.name, thumbnail(image.data)) for image in confirmed.images) if use_images else ()
    return PreviewData(
        destinations=destinations,
        default_raw=default_raw(destinations),
        raw=use_raw,
        send_images=use_images,
        images_selectable=selectable,
        images_reason=reason,
        prompt=shown.prompt,
        next_step_excerpt=excerpt,
        image_thumbnails=thumbs,
        image_tokens=shown.image_tokens,
        counts=counts,
        confirmed=confirmed,
        attachments_chars=tuple((a.name, a.chars, a.sha256, a.raw) for a in shown.attachments),
        truncated=tuple((t.source, t.omitted_lines) for t in shown.truncated_data),
        sources=sources_view(confirmed),
        secret_cells=confirmed.secret_cell_total,
        carry_reason=carry_reason,
    )


def _with_secrets(request: GatewayRequest, secrets: tuple[str, ...]) -> GatewayRequest:
    from dataclasses import replace  # noqa: PLC0415

    return replace(request, known_secrets=tuple(dict.fromkeys((*request.known_secrets, *secrets))))


def _not_sent_text(reason: str) -> str:
    if reason == "too_long":
        return "資料が長すぎて、切っても送れる長さに収まりません。範囲を絞るか、資料を減らしてください"
    if reason == "secret_remains":
        return "機密候補を伏せた後にも既知の秘密の語が残るので送れません。資料の内容を確認してください"
    if reason == "images_not_supported":
        return "送り先が画像を送れない形式なので、画像は送れません"
    return "送る中身を作れませんでした"


def _next_step_excerpt(
    confirmed: ConfirmedAttachments,
    parts: Mapping[str, LoadedPart],
    by_part: Mapping[str, Destination],
    limits_of: Callable[[str], InputLimits],
    secrets: tuple[str, ...],
) -> str:
    """次の一手へ送る抜粋（伏せ字の後で、長さの上限で切ったもの）。同じ処理（``preview_request``）で作り、区切りの中身だけを取り出す。"""
    blocks = confirmed.blocks_for(pl.PART_NEXT_STEP)
    dest = by_part.get(pl.PART_NEXT_STEP)
    part = parts.get(pl.PART_NEXT_STEP)
    if not blocks or dest is None or part is None:
        return ""
    request = GatewayRequest(
        part_name=pl.PART_NEXT_STEP, part_version="", fragment_version="", instruction="", data=blocks,
        reply_model=part.output_model, known_secrets=secrets,
    )
    shown = preview_request(
        request, typed_api=traits_of(dest.api_format).typed_api, limits=limits_of(dest.profile_id), images_supported=True,
    )
    if isinstance(shown, NotSent):
        return ""
    return _first_block_text(shown.prompt)


def _first_block_text(prompt: str) -> str:
    start = prompt.find('">\n')
    end = prompt.rfind("</device_output>")
    if start < 0 or end < start:
        return ""
    return prompt[start + 3 : end]


def _count_all(confirmed: ConfirmedAttachments, secrets: tuple[str, ...]) -> MaskCounts:
    """伏せ字の前と後の資料の文を比べて、伏せた件数を種類ごとに数える（伏せ字を選んだときの確認の画面に出す）。"""
    values = dropped = known = extra = 0
    for document in confirmed.documents:
        if not document.text:
            continue
        counts = count_masked(document.text, mask_text(document.text, secrets).text)
        values += counts.values_masked
        dropped += counts.lines_dropped
        known += counts.known_secrets
        extra += counts.extra_rules
    return MaskCounts(values, dropped, known, extra, values + dropped + known + extra)


# ---------------------------------------------------------------- 札


@dataclass(frozen=True)
class Ticket:
    """出した札。token は画面へ返す文字、残り（内容・選択・送り先）は Python の側にだけ置く。"""

    token: str
    raw: bool
    send_images: bool
    fingerprint: str
    destinations: tuple[DestinationKey, ...]
    issued_at: float
    use_carry: bool = False  # 前の依頼の資料を使う選択も札に結ぶ（使うときは、この値で作り直して照合する）


@dataclass(frozen=True)
class Redeemed:
    ok: bool
    code: str = ""
    text: str = ""
    confirmed: ConfirmedAttachments | None = None


@dataclass
class ConfirmGate:
    """1つのタブの札（1枚だけ）。新しく出すと、前の札は使えなくなる。時計は差し込める（試験用）。"""

    clock: Callable[[], float] = time.monotonic
    ttl: float = TICKET_TTL_SECONDS
    min_wait: float = MIN_WAIT_SECONDS
    _ticket: Ticket | None = field(default=None, init=False, repr=False)

    def issue(self, confirmed: ConfirmedAttachments, use_carry: bool = False) -> Ticket:
        ticket = Ticket(
            token_source.token_urlsafe(32), confirmed.raw, confirmed.send_images, confirmed.fingerprint, confirmed.destinations,
            self.clock(), use_carry,
        )
        self._ticket = ticket
        return ticket

    def cancel(self) -> None:
        self._ticket = None

    @property
    def pending(self) -> bool:
        return self._ticket is not None

    def redeem(
        self, token: object, rebuild: Callable[[bool, bool, bool], ConfirmedAttachments]
    ) -> Redeemed:
        """札を使う。先に取り外してから確かめる（失敗しても、この札はもう使えない）。

        rebuild(raw, send_images, use_carry) は、今の内容・依頼の文・送り先で確認済みの中身を作り直す関数（3つの値は、札に結んだもの）。
        作り直した内容の SHA-256 と送り先が、札に結んだものと同じときだけ受ける。
        """
        ticket, self._ticket = self._ticket, None
        if ticket is None or not isinstance(token, str) or not token_source.compare_digest(ticket.token, token):
            return self._refuse(CODE_MISSING)
        age = self.clock() - ticket.issued_at
        if age > self.ttl:
            return self._refuse(CODE_EXPIRED)
        if age < self.min_wait:
            return self._refuse(CODE_TOO_SOON)
        current = rebuild(ticket.raw, ticket.send_images, ticket.use_carry)
        if current.fingerprint != ticket.fingerprint or current.destinations != ticket.destinations:
            return self._refuse(CODE_CHANGED)
        return Redeemed(True, confirmed=current)

    @staticmethod
    def _refuse(code: str) -> Redeemed:
        return Redeemed(False, code, REFUSAL_TEXTS[code])


def destinations_view(destinations: Sequence[Destination]) -> list[dict[str, object]]:
    """確認の画面の送り先の行（部品・役割・プロファイル・モデル・PC 内か・形式）。"""
    return [
        {
            "part": d.part, "part_label": part_label(d.part), "role": d.role, "profile_id": d.profile_id,
            "profile": d.profile_name, "model": d.key.model, "api_format": d.api_format, "local": d.local,
            "images_ok": d.images_ok,
        }
        for d in destinations
    ]


__all__ = [
    "API_KEY_NOTE",
    "CODE_CHANGED",
    "CODE_EXPIRED",
    "CODE_MISSING",
    "CODE_TOO_SOON",
    "IMAGE_WARNING",
    "MIN_WAIT_SECONDS",
    "RAW_WARNING",
    "REFUSAL_TEXTS",
    "TICKET_TTL_SECONDS",
    "ConfirmGate",
    "Destination",
    "PreviewData",
    "Problem",
    "Redeemed",
    "Ticket",
    "build_confirmed",
    "build_preview",
    "compute_destinations",
    "default_raw",
    "destinations_view",
    "images_choice",
    "material_of_item",
    "sources_view",
]
