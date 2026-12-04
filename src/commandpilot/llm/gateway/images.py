"""画像のトークンの見積もり（REQ-72、ADR-0037 決定4、ADR-0019）。

1回の入力の上限は、画像の分も引いてから長さを確かめる。形式ごとの数え方が違うので、1枚ごとに
Anthropic の式と OpenAI の式のうち大きい方を使う（安全側。ここは見積もりで、請求の数字ではない）。

- Anthropic：長い辺を 1568 px に縮めた後の 幅×高さ÷750
- OpenAI：2048 px の正方形に収め、短い辺を 768 px に縮めた後の、512 px のタイルの数 × 170 ＋ 85
"""

from __future__ import annotations

import math
from collections.abc import Iterable

ANTHROPIC_LONG_SIDE = 1568
ANTHROPIC_PIXELS_PER_TOKEN = 750
OPENAI_FIT_SIDE = 2048
OPENAI_SHORT_SIDE = 768
OPENAI_TILE = 512
OPENAI_TILE_TOKENS = 170
OPENAI_BASE_TOKENS = 85


def anthropic_image_tokens(width: int, height: int) -> int:
    if width <= 0 or height <= 0:
        return 0
    scale = min(1.0, ANTHROPIC_LONG_SIDE / max(width, height))
    return math.ceil(width * scale * height * scale / ANTHROPIC_PIXELS_PER_TOKEN)


def openai_image_tokens(width: int, height: int) -> int:
    if width <= 0 or height <= 0:
        return 0
    scale = min(1.0, OPENAI_FIT_SIDE / max(width, height))
    wide, high = width * scale, height * scale
    shrink = min(1.0, OPENAI_SHORT_SIDE / min(wide, high))
    wide, high = wide * shrink, high * shrink
    tiles = math.ceil(wide / OPENAI_TILE) * math.ceil(high / OPENAI_TILE)
    return OPENAI_BASE_TOKENS + OPENAI_TILE_TOKENS * tiles


def image_tokens(width: int, height: int) -> int:
    """画像1枚の見積もりのトークン（2つの式の大きい方）。"""
    return max(anthropic_image_tokens(width, height), openai_image_tokens(width, height))


def total_image_tokens(sizes: Iterable[tuple[int, int]]) -> int:
    return sum(image_tokens(width, height) for width, height in sizes)
