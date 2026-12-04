"""確認済みの資料の中身（ConfirmedAttachments）と、部品ごとの区切り・画像への変換（REQ-72 §4、ADR-0037 決定2・4）。

確認の画面で見せた中身と、実際に送る中身を同じにするため、送る側（調べる流れ）はこの確認済みの中身だけを使う。

- 資料の文は、区切りごとに出典（ファイル名・ページ・シート・行など）を頭に付けて1つの文にする
- 渡す部品：依頼の整理（intake）と報告（report）には全文、次の一手（next_step）には長さの上限つき。ほかの部品には渡さない
- 画像は、利用者が選んだときだけ。依頼の整理と報告にだけ渡し、次の一手には渡さない（決定者 2026-11-27）
- 次の一手へは、全部の資料をつないだ1つの区切りにし、伏せ字の後で ``NEXT_STEP_CUT_OVER`` 文字に切る
  （先頭 4,000＋末尾 8,000。入力の上限が 60,000 のときの値で、プロファイルの読める量に比例して伸び縮みする）
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Final

from commandpilot.llm.gateway import AttachmentMark, DataBlock, GatewayRequest, ImagePart
from pilot_attachments import Document, Source

PART_INTAKE: Final = "intake"
PART_NEXT_STEP: Final = "next_step"
PART_REPORT: Final = "report"

FULL_TEXT_PARTS: Final = (PART_INTAKE, PART_REPORT)  # 全文と画像を渡す部品
LIMITED_TEXT_PARTS: Final = (PART_NEXT_STEP,)  # 長さの上限つきで文だけ渡す部品
ATTACHMENT_PARTS: Final = (PART_INTAKE, PART_NEXT_STEP, PART_REPORT)
IMAGE_PARTS: Final = FULL_TEXT_PARTS

NEXT_STEP_CUT_OVER: Final = 12_000  # 伏せ字の後で、この長さを超えたら先頭 4,000＋末尾 8,000 に切る（60,000 のときの値）
SOURCE_PREFIX: Final = "参考の資料："
NEXT_STEP_NAME: Final = "資料（全部）"

MODE_MASKED: Final = "masked"
MODE_RAW: Final = "raw"


def source_label(source: Source) -> str:
    """出典を1行の文にする（ファイル名と、使う項目だけ）。"""
    parts = [source.file]
    if source.part:
        parts.append(f"部分 {source.part}")
    if source.page is not None:
        parts.append(f"ページ {source.page}")
    if source.slide is not None:
        parts.append(f"スライド {source.slide}")
    if source.sheet:
        parts.append(f"シート {source.sheet}")
    if source.cell_range:
        parts.append(f"セル {source.cell_range}")
    if source.line_start is not None:
        end = source.line_end if source.line_end is not None else source.line_start
        parts.append(f"{source.line_start}行" if end == source.line_start else f"{source.line_start}-{end}行")
    if source.shape_id:
        parts.append(f"図形 {source.shape_id}")
    if source.json_pointer is not None:
        parts.append(f"位置 {source.json_pointer or '/'}")
    return "、".join(parts)


def document_text(document: Document) -> str:
    """読み取りの結果の文を、出典を頭に付けた区切りごとに1つの文にする。文の区切りが無ければ空。"""
    chunks = [f"[出典：{source_label(section.source)}]\n{section.text.rstrip()}" for section in document.sections]
    return "\n\n".join(chunks)


ORIGIN_ATTACHMENT: Final = "attachment"  # 「資料を添付…」で添えた資料
ORIGIN_PROJECT: Final = "project"  # 「案件資料を検索…」で選んだ箇所（REQ-74）


@dataclass(frozen=True)
class Material:
    """文字の資料1つ（添付のファイル・案件の検索の箇所。REQ-74）。画像は持たない。

    送る文は、「原文を送る」なら ``raw_text``、「伏せる」なら ``masked_text``（PartsPilot が秘密の印を付けたセルを先に伏せたもの。
    関所の伏せ字は、このあとにかかる）。添付のファイルから作るときは、2つは同じ。
    key は同じ資料を見分ける印（2つ足さない・外す・引き継ぎの照合）。carried は、前の依頼から引き継いだ資料か。
    """

    key: str
    origin: str
    name: str  # 関所の区切りの名前（添付はファイル名、案件の箇所は「案件／出典」）
    kind: str
    sha256: str  # 添付は元のファイルの SHA-256、案件の箇所は表示の文の SHA-256
    raw_text: str
    masked_text: str
    sections: int = 1
    options: str = ""
    secret_cells: int = 0  # 秘密の印のセルの数（案件の箇所だけ）
    case: str = ""
    source: str = ""
    carried: bool = False

    def sent_text(self, raw: bool) -> str:
        return self.raw_text if raw else self.masked_text


@dataclass(frozen=True)
class ConfirmedDocument:
    name: str
    kind: str
    sha256: str  # 元のファイルの SHA-256
    text: str  # 送る文（関所の伏せ字の前。添付は出典つき）
    text_sha256: str
    sections: int
    options: str  # 読み方の指定（札に結ぶための正規化した文字）
    origin: str = ORIGIN_ATTACHMENT
    case: str = ""
    source: str = ""
    secret_cells: int = 0
    carried: bool = False
    key: str = ""

    @property
    def chars(self) -> int:
        return len(self.text)


@dataclass(frozen=True)
class ConfirmedImage:
    name: str
    mime: str
    data: bytes
    width: int
    height: int
    sha256: str


@dataclass(frozen=True)
class DestinationKey:
    """資料が届きうる送り先1つ（部品・プロファイルの id・モデル）。確認した一覧と、送る直前の送り先を比べるときの印。"""

    part: str
    profile_id: str
    model: str

    def as_dict(self) -> dict[str, str]:
        return {"part": self.part, "profile_id": self.profile_id, "model": self.model}


@dataclass(frozen=True)
class ConfirmedAttachments:
    """人が確認の画面で確かめた中身。調べる流れは、これだけを関所へ渡す。

    raw：「原文を送る」を選んだか（資料の区切りの中身だけ、伏せ字をかけない）。send_images：画像を送るか。
    fingerprint：確認した内容の SHA-256（札に結ぶ）。destinations：確認した送り先の全部。
    """

    documents: tuple[ConfirmedDocument, ...]
    images: tuple[ConfirmedImage, ...]
    raw: bool
    send_images: bool
    fingerprint: str
    destinations: tuple[DestinationKey, ...] = ()
    # REQ-74：確認した文字の資料（原文と伏せた後の両方。引き継ぎのために、送れた後に持つ。メモリの中だけ。画像は入れない）
    materials: tuple[Material, ...] = ()

    @property
    def secret_cell_total(self) -> int:
        """秘密の印のセルの合計（案件の箇所だけ数える）。"""
        return sum(d.secret_cells for d in self.documents)

    @property
    def mode(self) -> str:
        return MODE_RAW if self.raw else MODE_MASKED

    def allows(self, key: DestinationKey) -> bool:
        return key in self.destinations

    # --- 部品ごとの区切りと画像 ---

    def blocks_for(self, part_name: str) -> tuple[DataBlock, ...]:
        """その部品へ渡す資料の区切り。渡さない部品は空。"""
        if part_name in FULL_TEXT_PARTS:
            return tuple(
                DataBlock(
                    f"{SOURCE_PREFIX}{doc.name}", doc.text, attachment=AttachmentMark(doc.name, self.raw)
                )
                for doc in self.documents
                if doc.text
            )
        if part_name in LIMITED_TEXT_PARTS:
            joined = joined_text(self.documents)
            if not joined:
                return ()
            return (
                DataBlock(
                    f"{SOURCE_PREFIX}{NEXT_STEP_NAME}", joined, cut_over=NEXT_STEP_CUT_OVER,
                    attachment=AttachmentMark(NEXT_STEP_NAME, self.raw),
                ),
            )
        return ()

    def images_for(self, part_name: str) -> tuple[ImagePart, ...]:
        """その部品へ渡す画像。選んだときだけ、依頼の整理と報告にだけ。"""
        if not self.send_images or part_name not in IMAGE_PARTS:
            return ()
        return tuple(ImagePart(i.name, i.mime, i.data, i.width, i.height, i.sha256) for i in self.images)

    def apply(self, request: GatewayRequest) -> GatewayRequest:
        """部品の依頼に、資料の区切りと画像を足す。渡さない部品の依頼は、そのまま返す。"""
        blocks = self.blocks_for(request.part_name)
        images = self.images_for(request.part_name)
        if not blocks and not images:
            return request
        return replace(request, data=(*request.data, *blocks), images=(*request.images, *images))

    def record_view(self) -> dict[str, object]:
        """作業記録・監査ログに書く要約（名前・SHA-256・文字数・区切りの数。本文・画像・パスは入れない）。
        資料ごとに、出どころ（origin）と引き継ぎか（carried）、案件の箇所なら案件・出典・印のセルの数も書く。"""
        return {
            "documents": [_document_view(d) for d in self.documents],
            "mode": self.mode,
            "images_sent": self.send_images and bool(self.images),
            "image_count": len(self.images) if self.send_images else 0,
        }


def _document_view(d: ConfirmedDocument) -> dict[str, object]:
    row: dict[str, object] = {
        "name": d.name, "sha256": d.sha256, "chars": d.chars, "sections": d.sections, "origin": d.origin, "carried": d.carried,
    }
    if d.origin == ORIGIN_PROJECT:
        row.update(case=d.case, source=d.source, secret_cells=d.secret_cells)
    return row


def joined_text(documents: Sequence[ConfirmedDocument]) -> str:
    """次の一手へ渡すための、全部の資料をつないだ文（資料の名前を頭に付ける）。"""
    texts = [f"■ {doc.name}\n{doc.text}" for doc in documents if doc.text]
    return "\n\n".join(texts)


def options_text(options_key: Sequence[object]) -> str:
    return json.dumps(list(options_key), ensure_ascii=False, sort_keys=True, default=str)


def sha256_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
