"""伏せ字（ADR-0017）。判定と表は DriftPilot からの写し（vendor.toml の driftpilot-masking）。使う口は mask_text。

資料に添える文書のための足しの規則（鍵の形・YAML のブロック）と、伏せた件数の数え方（count_masked）は、
CommandPilot が書いた apply.py にある（REQ-72）。写した判定が見落とす形を伏せる上乗せ（2026-12-09 のバグ調査）も apply.py にある。
"""

from commandpilot.safety.masking.apply import (
    KNOWN_SECRET_MARK,
    MIN_PARTIAL_LENGTH,
    MaskCounts,
    MaskedText,
    MaskingConsistencyError,
    count_masked,
    mask_text,
)
from commandpilot.safety.masking.mask_patterns import MaskingFingerprint, masking_fingerprint

__all__ = [
    "KNOWN_SECRET_MARK",
    "MIN_PARTIAL_LENGTH",
    "MaskCounts",
    "MaskedText",
    "MaskingConsistencyError",
    "MaskingFingerprint",
    "count_masked",
    "mask_text",
    "masking_fingerprint",
]
