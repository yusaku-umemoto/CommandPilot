"""見えない端末の画面（ADR-0009 決定1）。pyte を包み、機器から受け取った文字を人の画面と同じ順で流して、ある時点の写しを返す。

pyte を import してよいのはこのフォルダだけ（tests/test_import_rules.py）。
"""

from commandpilot.terminal.screen.model import (
    UNAVAILABLE_BEHIND,
    UNAVAILABLE_BROKEN,
    ScreenModel,
    ScreenSnapshot,
    ScreenUnavailable,
)

__all__ = [
    "UNAVAILABLE_BEHIND",
    "UNAVAILABLE_BROKEN",
    "ScreenModel",
    "ScreenSnapshot",
    "ScreenUnavailable",
]
