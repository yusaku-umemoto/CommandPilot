"""関所へ渡す依頼と、関所が返す結果（REQ-04、ADR-0018 決定1）。

結果は4種類：答えた（``Answered``）／送らなかった（``NotSent``）／上限に来た（``LimitReached``）／失敗（``Failed``）。
上限に来たときに聞くのは呼ぶ側（関所は聞かない）。
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel

from commandpilot.llm.gateway.connect import ProfileInfo
from commandpilot.llm.gateway.schema import FieldError


@dataclass(frozen=True)
class Value:
    """整形する前の値1つ（事実の文・コマンド・ファイル名など）。

    ``DataBlock.pieces`` に入れると、関所は番号や「（根拠：…）」のような整形の文を付ける前に、この値だけを単独で伏せ字にかける。
    伏せ字の規則には、行の頭から探すものがある。値の前に「1. 」などを付けた後の行にかけると、規則に当たらず、秘密が残る。
    値は、改行を含む元の文のまま入れる。関所は元の文（改行つき）に伏せ字をかけてから、1行にそろえる
    （空白の連なりを1つにする。文の中の改行で、偽の「2. …」の行を作れないようにするため）。先に1行にすると、
    「説明の行 → 秘密の行」のように行頭から探す規則が外れて、秘密が残る。
    """

    text: str
    # 「項目名: 値」のように、text が複数の値をつないだ形のとき、その部分（項目名と値）。関所は、部分ごとに単独で
    # 全行にかけ、joiner でつないだ文にもう一度かける（部分なら値が行頭の形のとき、つないだ文なら項目名が秘密語のときに当たる。
    # 一部が伏せられても、残りの検査は省かない）。text は parts を joiner でつないだ文と同じにする
    parts: tuple[str, ...] = ()
    joiner: str = ""

    @property
    def line(self) -> str:
        """伏せ字の前の、1行にそろえた文（空白・改行の連なりを空白1つにする）。文字数の計算や content に使う。"""
        return one_line(self.text)


def one_line(text: str) -> str:
    return " ".join(text.split())


@dataclass(frozen=True)
class AttachmentMark:
    """利用者が添えた資料の区切りの印（REQ-72、ADR-0037 決定3）。

    name は資料の名前（パスは入れない）。raw が真のとき（確認の画面で「原文を送る」を選んだとき）に限り、関所はこの区切りの
    **中身にだけ**伏せ字（既知の秘密の語・パターン）をかけず、最後の漏れの確かめも外す。依頼の文・機器の出力・調査メモ・
    指示文・区切りの名前は、raw でも今までどおり伏せる。作業記録には、どちらでも中身を書かない（名前・文字数・SHA-256 だけ）。
    """

    name: str
    raw: bool = False


@dataclass(frozen=True)
class ConfirmedDeviceList:
    """確認の画面で人に見せた、機器の一覧の文の全文（REQ-101。ADR-0046 決定3・4 の変更）。

    **一括登録の流れだけが作って、``Gateway.ask_device_list_unmasked`` にだけ渡す。** 関所はこの文と、依頼の中の資料の区切りの中身が同じことを確かめ、
    同じときに限り、その区切りの中身にだけ伏せ字をかけずに送る（人が全部見て、送るかどうかを決めた文だから）。ほかの区切り・依頼の文は今までどおり伏せる。
    text は、区切りの印の無害化（``prompt.neutralize``）をかけても変わらない文（人に見せた文と、送る文を同じにするため）。

    image_sha256（REQ-102）は、確認の画面で見せた画像1枚の SHA-256（メタデータを除き縮めて作り直した後のバイト列のもの）。空でなければ、依頼の画像がちょうど1枚で、
    その SHA-256・画像が持つ SHA-256・バイト列から計算し直した SHA-256 がすべてこれと同じときだけ送る。空なら、依頼に画像が1枚も無いときだけ送る。
    """

    text: str
    image_sha256: str = ""

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ImagePart:
    """送る画像1枚（REQ-72、ADR-0037 決定4）。確認の画面で見せたものと同じバイト列。

    **画像には伏せ字をかけない**（文字ではないので、関所は中を見られない）。送るかどうかは、利用者が確認の画面で選んだものだけ。
    記録には、枚数と SHA-256 だけを書く（中身は書かない）。
    """

    name: str
    mime: str
    data: bytes
    width: int
    height: int
    sha256: str


@dataclass(frozen=True)
class DataBlock:
    """信用しないデータ1つ分（機器の出力・ログなど）。source は出どころの名前、content は中身。

    部品が中身を整形して作るとき（番号を付ける・根拠を添える）は ``DataBlock.of_pieces`` を使う。整形の文（部品が決めた
    固定の文字）と値（``Value``）を分けて渡し、関所は値ごとに整形の前に伏せ字を当てる。pieces を渡したときの content は、
    つなげた文（伏せ字の前）で、関所は伏せ字をこの content には当てず、pieces から作り直す。

    cut_over を決めると、伏せ字を当てた後の中身がその文字数を超えたときに、関所が先頭 4,000＋（中略：N行）＋末尾 8,000 に切る
    （全体の長さの確認とは別の、このデータだけの上限）。切るのは必ず伏せ字の後。全文で秘密を判定してから切るため
    （部品が先に切ると、秘密の開始行だけが省かれ、残った本文が伏せられなくなる）。
    """

    source: str
    content: str
    cut_over: int | None = None
    pieces: tuple[str | Value, ...] | None = None
    # 利用者が添えた資料の区切りなら、その印（REQ-72）。None なら今までどおり（全部伏せる）
    attachment: AttachmentMark | None = None

    @classmethod
    def of_pieces(cls, source: str, pieces: Sequence[str | Value], *, cut_over: int | None = None) -> DataBlock:
        """整形の文（str）と値（Value）の並びから作る。値は関所が整形の前に1つずつ伏せ字にかける。"""
        parts = tuple(pieces)
        content = "".join(part.line if isinstance(part, Value) else part for part in parts)
        return cls(source, content, cut_over, parts)


@dataclass(frozen=True)
class GatewayRequest:
    """部品が関所へ渡す依頼。

    instruction は信用する指示文、data は信用しないデータの並び、reply_model は答えの型（pydantic のモデル）、
    known_secrets は既知の秘密の語（機器のパスワードなど。伏せ字に使い、記録には書かない）。
    """

    part_name: str
    part_version: str
    fragment_version: str
    instruction: str
    data: tuple[DataBlock, ...]
    reply_model: type[BaseModel]
    known_secrets: tuple[str, ...] = ()
    role: str = ""  # 部品の役割（part.toml の model：fast・strong）。作業記録に残す（ADR-0018 決定5。REQ-57）
    # 送る画像（REQ-72。既定は空）。伏せ字はかからない。画像を送れない形式のプロファイルへは、送らずに断る（images_not_supported）
    images: tuple[ImagePart, ...] = ()


@dataclass(frozen=True)
class TextRequest:
    """部品が関所へ渡す「普通の文を返す」依頼（ADR-0018 への足し。音声入力の直しなど、部品が自分で作った messages を通す口）。

    messages は（役割, 文）の並び（役割は system・user・assistant）。関所は指示文・データの区切り・型を足さない
    （部品が作った文をそのまま、伏せ字・長さの確認・数え上げ・記録を当てて送る）。答えは型のない文。
    temperature・max_tokens は記録するだけで、送らない（送り方はプロファイルの設定に従う）。
    """

    part_name: str
    part_version: str
    purpose: str
    prompt_version: str
    messages: tuple[tuple[str, str], ...]
    temperature: float | None = None
    max_tokens: int | None = None
    known_secrets: tuple[str, ...] = ()
    role: str = ""


class TaskLog(Protocol):
    """作業記録の書き口（tasks/record.py の TaskRecord がこの形）。関所は tasks を import しない（ADR-0004）。"""

    @property
    def task_id(self) -> str: ...

    def exclusive(self) -> AbstractContextManager[None]:
        """作業ごとの回数を読んで「部品を呼んだ」を追記するまでを、同時に呼ばれても一体にするためのロック。"""
        ...

    def append(self, kind: str, fields: dict[str, Any]) -> Any: ...

    def read(self) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class Answered:
    """型に合った答え。calls はこの依頼で送った回数（直しがあれば2）、task_calls は作業の中の呼び出しの通し数。

    トークンと料金は、分かった分の合計（CLI の LLM と custom-http-json、使用量を返さない API は None）。
    """

    value: BaseModel
    text: str
    input_tokens: int | None
    output_tokens: int | None
    cost_yen: float | None
    calls: int
    task_calls: int
    repaired: bool
    profile: ProfileInfo | None = None
    usage_recorded: bool = True  # 月の合計に足せたか。偽なら預かってあり、足せるまで後続の送信は止まる

    # 注：使用量・料金は、答えの文が無い応答（拒否など）でも数える（Failed の calls と作業記録・月の合計に入る）


@dataclass(frozen=True)
class TextAnswered:
    """普通の文の答え（``Gateway.ask_text``）。text は伏せ字を当てた後の返事の文。トークンと料金は ``Answered`` と同じ決まり。"""

    text: str
    input_tokens: int | None
    output_tokens: int | None
    cost_yen: float | None
    calls: int
    task_calls: int
    profile: ProfileInfo | None = None
    usage_recorded: bool = True


@dataclass(frozen=True)
class NotSent:
    """送らなかった。reason は reasons の名前。detail は場所など（秘密・応答の中身は入れない）。

    calls が 1 以上のときは、1回目は送ってあり、型の直しの送信だけを送らなかった（直しの依頼が長すぎるなど）。
    """

    reason: str
    detail: str | None = None
    profile: ProfileInfo | None = None
    calls: int = 0  # 型の直しの途中で送れなくなったときだけ、それまでに送った回数（1）。それ以外は 0


@dataclass(frozen=True)
class LimitReached:
    """上限に来たので送らなかった。limit・value・current は reasons.LIMIT_* の名前・上限の値・今の数。

    型の直しの途中で来たときは during_repair が真で、1回目の合わなかった欄が first_misfit に入る。
    """

    limit: str
    value: float
    current: float
    during_repair: bool = False
    first_misfit: tuple[FieldError, ...] = ()
    profile: ProfileInfo | None = None


@dataclass(frozen=True)
class Failed:
    """送ったが、使える答えにならなかった。

    型に合わなかったとき：fields は最後の応答の合わなかった欄と理由、raw_response は最後の応答、first_response は1回目の応答。
    どれも伏せ字を当ててある。状態コード・待つ秒は API のエラーのとき。
    """

    reason: str
    fields: tuple[FieldError, ...] = ()
    raw_response: str | None = None
    first_response: str | None = None
    status_code: int | None = None
    retry_after: int | None = None
    calls: int = 1
    profile: ProfileInfo | None = None


GatewayResult = Answered | NotSent | LimitReached | Failed
TextResult = TextAnswered | NotSent | LimitReached | Failed


@dataclass(frozen=True)
class TruncatedData:
    """長さの確認で切ったデータ（出どころの名前と、省いた行数）。"""

    source: str
    omitted_lines: int


@dataclass(frozen=True)
class PreviewAttachment:
    """送る文に入る資料1つ分（切った後の）。raw は「原文を送る」の資料か。中身は持たない（中身は Preview.prompt の中）。"""

    name: str
    chars: int
    sha256: str
    raw: bool


@dataclass(frozen=True)
class Preview:
    """送らずに組み立てた中身（preview_request の結果）。

    prompt は伏せ字・区切り・長さの確認を済ませた、送る文そのもの。reply_schema は型を渡す形式のときに渡す型（JSON Schema）、
    example_included は指示文の後ろに例を足したか、truncated_data は切ったデータ。
    """

    prompt: str
    reply_schema: dict[str, Any] | None
    example_included: bool
    truncated_data: tuple[TruncatedData, ...]
    # REQ-72：資料と画像。images は GatewayRequest.images と同じ（伏せ字はかからない）。image_tokens は入力の上限から引いた見積もり
    attachments: tuple[PreviewAttachment, ...] = ()
    images: tuple[ImagePart, ...] = ()
    image_tokens: int = 0
    record_prompt: str = ""  # 作業記録に書く文（資料の中身を名前・文字数・SHA-256 に置き換えたもの）


@dataclass(frozen=True)
class TaskTotals:
    """作業ごとの合計（作業記録から数える）。"""

    calls: int
    input_tokens: int
    output_tokens: int
    cost_yen: float
    unknown_usage_calls: int


def task_totals(records: list[dict[str, Any]]) -> TaskTotals:
    """作業記録の行から、呼び出しの数・トークン・料金の合計を作る。"""
    calls = 0
    tokens_in = 0
    tokens_out = 0
    cost = 0.0
    unknown = 0
    for record in records:
        kind = record.get("type")
        if kind == "part_called":
            calls += 1
        elif kind == "part_answered":
            if record.get("result") == "send_failed" and record.get("input_tokens") is None:
                continue
            if record.get("input_tokens") is None or record.get("output_tokens") is None:
                unknown += 1
                continue
            tokens_in += int(record["input_tokens"])
            tokens_out += int(record["output_tokens"])
            if isinstance(record.get("cost_yen"), int | float):
                cost += float(record["cost_yen"])
    return TaskTotals(calls, tokens_in, tokens_out, cost, unknown)
