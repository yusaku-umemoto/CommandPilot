"""公開する関数：``extract`` と ``sanitize_image``。"""

from __future__ import annotations

from ._extract import _extract_in_process, check_input, check_options
from ._sandbox import _run
from .errors import AttachmentError
from .limits import Limits
from .types import Document, ExtractOptions, Image


def extract(name: str, data: bytes, options: ExtractOptions | None = None) -> Document:
    """資料を読んで ``Document`` にする。いつも子プロセスの中で読む（時間とメモリの上限つき）。

    ファイルの大きさの上限を超えたもの・空のもの・名前が悪いものは、子を起こす前に断る。
    上限を超えた中身は、全体を失敗にせず切り詰めて ``Document.warnings`` に符号を入れる。
    """
    options = check_options(options if options is not None else ExtractOptions())
    check_input(name, data, options.limits)
    return _run(_extract_in_process, (name, bytes(data), options), options.limits)


def sanitize_image(data: bytes, limits: Limits | None = None) -> Image:
    """画像のメタデータ（EXIF・XMP・コメント）を除き、長い辺を上限まで縮めて作り直す。

    子プロセスは起こさず、同じプロセスで動く（Pillow の解凍爆弾の守りと、画素を読む前の大きさの確かめで守る）。
    """
    from .readers import image as image_reader  # noqa: PLC0415

    limits = limits if limits is not None else Limits()
    if not isinstance(limits, Limits):
        raise AttachmentError("invalid_options", {"field": "limits"})
    if not isinstance(data, (bytes, bytearray)):
        raise AttachmentError("invalid_options", {"field": "data"})
    if len(data) == 0:
        raise AttachmentError("empty_file")
    if len(data) > limits.max_file_bytes:
        raise AttachmentError("file_too_large", {"size": len(data), "limit": limits.max_file_bytes})
    return image_reader.sanitize(bytes(data), limits).image
