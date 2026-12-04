"""分類のテストの共通の道具。値はすべて架空（アドレスは 192.0.2.0/24 など）。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from commandpilot.safety.classify import (
    UNKNOWN_MANAGEMENT,
    Category,
    Classification,
    ManagementPath,
    Mark,
    Rules,
    classify,
    load_rules,
)

R, C, D, U = Category.READ, Category.CHANGE, Category.DANGER, Category.UNKNOWN
SECRET, EXTERNAL, HEAVY, LOSS, NEVER = (Mark.SECRET_FILE, Mark.EXTERNAL_SEND, Mark.HEAVY_READ, Mark.CONNECTION_LOSS, Mark.NEVER_ENDS)
# 管理の経路が分かっているとき（接続元 192.0.2.1 へ eth0 の 192.0.2.10 から出る）
KNOWN = ManagementPath(known=True, interface="eth0", addresses=("192.0.2.10",), gateway="192.0.2.254")


@lru_cache(maxsize=1)
def default_rules() -> Rules:
    return load_rules("linux")


def run(line: str, management: ManagementPath = UNKNOWN_MANAGEMENT, rules: Rules | None = None) -> Classification:
    return classify(line, rules=rules or default_rules(), management=management)


@lru_cache(maxsize=1)
def cisco_rules() -> Rules:
    """機種 cisco-ios の既定の一覧（利用者の追加なし）。"""
    return load_rules("cisco-ios")


def run_cisco(line: str, mode: str | None = None, rules: Rules | None = None) -> Classification:
    """Cisco の1行を分類する。``mode`` はプロンプトのモードの部分（``R1(config-if)#`` なら ``config-if``）。"""
    return classify(line, rules=rules or cisco_rules(), prompt_mode=mode)


def write_user_rules(directory: Path, name: str, text: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path
