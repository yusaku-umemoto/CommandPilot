"""端末ログ（ADR-0008）。①生ログ（Tera Term と同じ形のテキスト）と②注釈付きログ（JSONL）を、つないだら自動で書く。

端末ログには伏せ字をかけない（証跡のため。伏せ字は LLM・CLI・pilot-call の結果へ出すときだけ。ADR-0017・ADR-0025）。
"""

from commandpilot.terminal.logs.logger import (
    TerminalLogger,
    connection_info,
    open_terminal_log,
)
from commandpilot.terminal.logs.naming import EVENTS_SUFFIX, RAW_SUFFIX, LogPaths, sanitize_name
from commandpilot.terminal.logs.writer import ConnectionInfo, LogSwitchError, TerminalLogWriter

__all__ = [
    "EVENTS_SUFFIX",
    "RAW_SUFFIX",
    "ConnectionInfo",
    "LogPaths",
    "LogSwitchError",
    "TerminalLogWriter",
    "TerminalLogger",
    "connection_info",
    "open_terminal_log",
    "sanitize_name",
]
