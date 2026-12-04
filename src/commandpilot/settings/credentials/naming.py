"""種別のコード値・参照名（資格情報の名前）の形・keyring の `service` と `username` の決まり。

ConvoyPilot の core/credentials/naming.py（2e09088）を写して、CommandPilot 用に直した（vendor.toml に変えた点を書いた）。
keyring の項目の名前の形 ``cred/<名前>/<種類>`` は ADR-0005 決定5 のとおり ConvoyPilot と同じ。service は分ける（共有しない）。
"""

from __future__ import annotations

import re
import sys
import unicodedata
from typing import Final

CREDENTIAL_TYPES: Final = (
    "login",
    "enable",
    "admin",
    "ssh_key_passphrase",
    "jump_login",
    "console_server_login",
    "config_secret",
)
INDEXED_TYPES: Final = CREDENTIAL_TYPES
DEVICE_BOUND_TYPES: Final = ("login", "enable", "admin", "ssh_key_passphrase", "jump_login", "console_server_login")
ANSWER_TYPES: Final = ("login", "enable", "admin")
USERNAME_TYPES: Final = ("login", "jump_login", "console_server_login")

MAX_REF_CHARS: Final = 64
# 1文字目は英数字か日本語（ひらがな・カタカナ・漢字）。2文字目からは . _ - も使える。「/」と制御文字は使えない
_WORD = (
    "A-Za-z0-9"
    "ぁ-ゖゝゞ"  # ひらがな
    "ァ-ヺーヽヾ"  # カタカナ（長音符を含む）
    "㐀-䶿一-鿿々"  # 漢字（々を含む）
)
REF_PATTERN: Final = rf"^[{_WORD}][{_WORD}._-]{{0,{MAX_REF_CHARS - 1}}}$"

SERVICE_FROZEN: Final = "CommandPilot"
SERVICE_DEV: Final = "CommandPilot-dev"

_REF_RE = re.compile(REF_PATTERN)


def normalize_ref(ref: str) -> str:
    """NFKC にそろえた名前（全角の英数字を半角にするなど）。"""
    return unicodedata.normalize("NFKC", ref)


def is_valid_ref(ref: object) -> bool:
    """名前の形が正しいか。NFKC にそろえた形で受ける（そろえていない文字は断る）。"""
    return isinstance(ref, str) and normalize_ref(ref) == ref and _REF_RE.fullmatch(ref) is not None


def check_ref(ref: object) -> str:
    """名前を NFKC にそろえて返す。形が違えば `ValueError`（文に名前の中身は入れない）。"""
    if not isinstance(ref, str):
        raise ValueError("認証情報の名前は文字にしてください")
    text = normalize_ref(ref.strip())
    if not is_valid_ref(text):
        raise ValueError(
            f"認証情報の名前は、日本語・英数字・. _ - の {MAX_REF_CHARS} 文字までにしてください"
            "（1文字目は . _ - 以外。「/」・空白・制御文字は使えません）"
        )
    return text


def ref_key(ref: str) -> str:
    """同じ名前かを見る形（大文字小文字を区別しない。Windows の保管庫が区別しないため）。"""
    return normalize_ref(ref).casefold()


def keyring_service() -> str:
    """凍結した配布物なら `CommandPilot`、開発の実行・テストなら `CommandPilot-dev`（ADR-0005 決定5）。"""
    return SERVICE_FROZEN if getattr(sys, "frozen", False) else SERVICE_DEV


def credential_username(ref: str, credential_type: str) -> str:
    if not is_valid_ref(ref):
        raise ValueError("認証情報の名前の形が違います")
    if credential_type not in INDEXED_TYPES:
        raise ValueError(f"索引に載せる種別ではない: {credential_type!r}")
    return f"cred/{ref}/{credential_type}"
