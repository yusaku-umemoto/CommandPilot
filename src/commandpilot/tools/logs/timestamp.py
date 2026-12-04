"""Tera Term の行頭の時刻（例：``[Sun Nov 15 09:30:12.345 2026] ``）を取り出す。

- 月と曜日の名前は自前の表で読む（PC の言語の設定に左右されない）
- 日が1桁の形、日の前の空白が2つの形、小数の秒が無い形も受ける
- 日付として成り立たないもの（2月30日など）は時刻とみなさず、そのまま文字として残す
- 曜日と日付が合っているかは確かめない
- 時刻はタイムゾーンを持たない（ログを取った PC の手元の時刻）
"""

from __future__ import annotations

import re
from datetime import datetime

_WEEKDAYS = frozenset({"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"})
_MONTHS = {
    name: number
    for number, name in enumerate(
        ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), start=1
    )
}
_STAMP = re.compile(
    r"\[(?P<wd>[A-Za-z]{3}) (?P<mon>[A-Za-z]{3}) {1,2}(?P<day>[0-9]{1,2}) "
    r"(?P<h>[0-9]{2}):(?P<m>[0-9]{2}):(?P<s>[0-9]{2})(?:\.(?P<frac>[0-9]{1,9}))? (?P<year>[0-9]{4})\] ?"
)


def parse_timestamp(line: str) -> tuple[datetime | None, str]:
    """行頭の時刻を取り出す。(時刻、時刻の前置きを除いた残り) を返す。時刻が無ければ (None, 元の行)。"""
    match = _STAMP.match(line)
    if match is None or match["wd"] not in _WEEKDAYS or match["mon"] not in _MONTHS:
        return None, line
    micro = int((match["frac"] or "0").ljust(6, "0")[:6])
    try:
        when = datetime(
            int(match["year"]), _MONTHS[match["mon"]], int(match["day"]),
            int(match["h"]), int(match["m"]), int(match["s"]), micro,
        )
    except ValueError:  # 2月30日・25時など
        return None, line
    return when, line[match.end() :]
