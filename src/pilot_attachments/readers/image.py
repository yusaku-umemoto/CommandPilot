"""画像。Pillow で開いて、メタデータ（EXIF・XMP・ICC・コメント）を持たない新しい画像に作り直し、長い辺を上限まで縮める。

PDF のページの画像化（readers/pdf.py）も、最後はここの ``encode`` を通す。
"""

from __future__ import annotations

import io
import warnings
from dataclasses import dataclass
from typing import Any

from ..collector import Collector
from ..errors import AttachmentError
from ..limits import Limits
from ..types import ExtractOptions, Image, Source

_FORMATS = ("PNG", "JPEG", "WEBP")
_QUALITIES = (85, 75, 65, 55, 45)


def import_pillow() -> Any:
    try:
        from PIL import Image as pil_image  # noqa: PLC0415 （使う所の中で import する）
    except ImportError as exc:
        raise AttachmentError("dependency_missing", {"module": "Pillow"}) from exc
    return pil_image


@dataclass(frozen=True)
class Encoded:
    image: Image
    downscaled: bool


def _has_alpha(pil: Any) -> bool:
    if pil.mode in ("RGBA", "LA", "PA") or (pil.mode == "RGBa") or (pil.mode == "La"):
        return True
    return pil.mode in ("P", "L", "RGB", "1", "I", "I;16") and "transparency" in pil.info


def encode(pil_image: Any, limits: Limits) -> Encoded:
    """Pillow の画像を、メタデータの無い PNG（透け有り）か RGB の JPEG にして返す。長い辺と大きさを上限に収める。"""
    pil = import_pillow()
    alpha = _has_alpha(pil_image)
    try:
        converted = pil_image.convert("RGBA" if alpha else "RGB")
    except (ValueError, OSError) as exc:
        raise AttachmentError("broken_file", {"reason": "image_mode"}) from exc
    fresh = pil.new(converted.mode, converted.size)  # info を持たない新しい画像に写す
    fresh.paste(converted)
    width, height = fresh.size
    downscaled = False
    edge = limits.image_max_edge
    if max(width, height) > edge:
        fresh.thumbnail((edge, edge), pil.Resampling.LANCZOS)
        downscaled = True
    for _ in range(12):
        for quality in _QUALITIES if not alpha else (None,):
            buffer = io.BytesIO()
            if alpha:
                fresh.save(buffer, "PNG", optimize=False)
                mime = "image/png"
            else:
                fresh.save(buffer, "JPEG", quality=quality, optimize=True)
                mime = "image/jpeg"
            if buffer.tell() <= limits.image_max_bytes:
                data = buffer.getvalue()
                return Encoded(Image(id="i1", source=Source(file=""), mime=mime, data=data, width=fresh.width, height=fresh.height), downscaled)
        smaller = (max(1, int(fresh.width * 0.75)), max(1, int(fresh.height * 0.75)))
        fresh = fresh.resize(smaller, pil.Resampling.LANCZOS)
        downscaled = True
    raise AttachmentError("image_too_large", {"reason": "encoded_size"})


def sanitize(data: bytes, limits: Limits) -> Encoded:
    pil = import_pillow()
    pil.MAX_IMAGE_PIXELS = limits.image_source_pixels  # 解凍爆弾の守り（超えたら Pillow が警告・誤りを出す）
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", pil.DecompressionBombWarning)
            with pil.open(io.BytesIO(data), formats=list(_FORMATS)) as opened:
                width, height = opened.size  # 画素を読む前に大きさを確かめる
                if max(width, height) > limits.image_source_edge or width * height > limits.image_source_pixels:
                    raise AttachmentError("image_too_large", {"width": width, "height": height})
                opened.load()
                from PIL import ImageOps  # noqa: PLC0415

                oriented = ImageOps.exif_transpose(opened)  # 向きを当ててから、メタデータを捨てる
                return encode(oriented, limits)
    except AttachmentError:
        raise
    except (pil.DecompressionBombWarning, pil.DecompressionBombError) as exc:
        raise AttachmentError("image_too_large", {"reason": "decompression_bomb"}) from exc
    except pil.UnidentifiedImageError as exc:
        raise AttachmentError("broken_file", {"reason": "image_format"}) from exc
    except (OSError, SyntaxError, ValueError, EOFError, MemoryError) as exc:
        if isinstance(exc, MemoryError):
            raise
        raise AttachmentError("broken_file", {"reason": "image_data"}) from exc


def read(collector: Collector, data: bytes, options: ExtractOptions) -> None:
    encoded = sanitize(data, collector.limits)
    if encoded.downscaled:
        collector.warn("image_downscaled")
    collector.add_image(encoded.image)
