"""コマンドの分類の部品（ADR-0014。REQ-36）。1行のコマンドを、決まった一覧で4つの分類と5つの印に分ける。

端末にも送信の経路にも LLM にもつながない。入力は1行の文字と一覧と管理の経路で、出力は分類・印・理由。使い方は
``rules = load_rules("linux", user_rules_dir=...)`` で一覧を読み、``classify(行, rules=rules, management=...)`` で分類する。
"""

from commandpilot.safety.classify.classifier import classify, classify_batch
from commandpilot.safety.classify.exit_ok import exit_one_is_expected
from commandpilot.safety.classify.loader import RuleFormatError, Rules, load_rules
from commandpilot.safety.classify.types import (
    CATEGORY_LABELS,
    MARK_LABELS,
    MARK_ORDER,
    UNKNOWN_MANAGEMENT,
    Category,
    Classification,
    LlmJudgment,
    ManagementPath,
    Mark,
    NeverEndsExample,
    Reason,
    StandingRead,
    UserRuleError,
)

__all__ = [
    "LlmJudgment",
    "CATEGORY_LABELS",
    "MARK_LABELS",
    "MARK_ORDER",
    "UNKNOWN_MANAGEMENT",
    "Category",
    "Classification",
    "ManagementPath",
    "Mark",
    "NeverEndsExample",
    "Reason",
    "RuleFormatError",
    "Rules",
    "StandingRead",
    "UserRuleError",
    "classify",
    "classify_batch",
    "exit_one_is_expected",
    "load_rules",
]
