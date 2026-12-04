"""``user-rules/overrides.json``（コマンドの分類の上書き。REQ-84）を、読む・書く。

形の読み書き（``parse_file_text``・``dump_file_text``）は分類の部品（safety/classify/overrides.py。計算だけ）にあり、ここはファイルの出し入れだけを持つ。
**書く口（``write_file``）を呼んでよいのは、保護された設定の変更の処理（change.py）だけ**（tests/test_protected_rules.py が見張る）。読む口は、効く値を読む guard.py などが使う。
保存モードの扱いは llm-usage.toml と同じ（メモリの置き場所には載せず、手元のファイルを一時ファイルに書いてから名前を付け替える）。
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from commandpilot.safety.classify.overrides import (
    MAX_FILE_BYTES,
    OVERRIDES_LABEL,
    RuleOverride,
    dump_file_text,
    parse_file_text,
)
from commandpilot.safety.classify.types import UserRuleError


def read_file(path: Path | None) -> tuple[dict[str, tuple[RuleOverride, ...]], tuple[UserRuleError, ...]]:
    """``user-rules/overrides.json`` を読む。無ければ空。読めない・大きすぎるときは、全部を使わず誤りにする（同梱の分類のまま）。"""
    if path is None:
        return {}, ()
    try:
        if not path.exists():
            return {}, ()
        if path.stat().st_size > MAX_FILE_BYTES:
            return {}, (UserRuleError(OVERRIDES_LABEL, "", f"大きすぎます（{MAX_FILE_BYTES // 1024} KB まで）"),)
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return {}, (UserRuleError(OVERRIDES_LABEL, "", "UTF-8 の文字として読めません"),)
    except OSError as exc:
        return {}, (UserRuleError(OVERRIDES_LABEL, "", f"読めません（{exc.strerror or type(exc).__name__}）"),)
    return parse_file_text(text)


def write_file(path: Path, by_os: Mapping[str, Sequence[RuleOverride]]) -> None:
    """``user-rules/overrides.json`` を書く（一時ファイルに書いてから名前を付け替える）。書く口は保護された設定の変更の処理だけ。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(dump_file_text(by_os))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
