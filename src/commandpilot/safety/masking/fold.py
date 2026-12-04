"""1語を畳み込む fold_word(DriftPilot の coverage_report/fold.py から fold_word とその正規表現だけを写した)。

伏せ字の「送らなかった行の形」に使う。fold_line・scope_label・FOLD_VERSION は写さない(ADR-0003)。
"""

import re

_IPV4 = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?")
_MAC = re.compile(r"[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}|[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}")
_RANGE = re.compile(r"[0-9,\-]+")
_CISCO_HASH = re.compile(r"\$\d+\$.*")
_HEX = re.compile(r"[0-9A-Fa-f]{20,}")
_BASE64 = re.compile(r"[A-Za-z0-9+/=]{20,}")
# GigabitEthernet1/0/10 のような名前。英字 + 数字 +(/数字)*+(.数字)?
_INTERFACE_NAME = re.compile(r"[A-Za-z]+\d+(?:/\d+)*(?:\.\d+)?")
_DIGITS = re.compile(r"\d+")


def fold_word(word: str) -> str:
    """1語を畳み込む。最初に当たった規則を適用する。"""
    if _IPV4.fullmatch(word):
        return "<ipv4>"
    if _MAC.fullmatch(word):
        return "<mac>"
    if _RANGE.fullmatch(word) and ("," in word or "-" in word):
        return "<range>"
    if _CISCO_HASH.fullmatch(word):
        return "<hash>"
    if _HEX.fullmatch(word):
        return "<hash>"
    if (
        _BASE64.fullmatch(word)
        and any(c.isdigit() for c in word)
        and any(c.isupper() for c in word)
        and any(c.islower() for c in word)
        and not _INTERFACE_NAME.fullmatch(word)
    ):
        return "<hash>"
    if _DIGITS.fullmatch(word):
        return "<num>"
    return word
