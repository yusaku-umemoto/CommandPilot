"""ログの読み込みと区切り（ADR-0026）。LLM を使わない、決まった処理だけの部品。ほかの commandpilot のフォルダを読まない。"""

from commandpilot.tools.logs.model import (
    KIND_CHUNK,
    KIND_COMMAND,
    ORDER_AS_GIVEN,
    ORDER_BY_TIME,
    LoadedLogs,
    LogFile,
    LogLine,
    LogReadError,
    Segment,
)
from commandpilot.tools.logs.prompt import PromptMatch, detect_prompts, match_prompt
from commandpilot.tools.logs.readable import make_readable
from commandpilot.tools.logs.reader import load_logs, read_log_file
from commandpilot.tools.logs.segments import DEFAULT_CHUNK_LINES, split_segments
from commandpilot.tools.logs.stream import (
    DEFAULT_KEEP_SEGMENTS,
    MAX_SEGMENT_CHARS,
    ScanStopped,
    ScannedFile,
    ScannedLogs,
    SkippedRange,
    scan_logs,
)
from commandpilot.tools.logs.timestamp import parse_timestamp

__all__ = [
    "DEFAULT_CHUNK_LINES",
    "DEFAULT_KEEP_SEGMENTS",
    "KIND_CHUNK",
    "MAX_SEGMENT_CHARS",
    "KIND_COMMAND",
    "ORDER_AS_GIVEN",
    "ORDER_BY_TIME",
    "LoadedLogs",
    "LogFile",
    "LogLine",
    "LogReadError",
    "PromptMatch",
    "ScanStopped",
    "ScannedFile",
    "ScannedLogs",
    "SkippedRange",
    "Segment",
    "detect_prompts",
    "load_logs",
    "make_readable",
    "match_prompt",
    "parse_timestamp",
    "read_log_file",
    "scan_logs",
    "split_segments",
]
