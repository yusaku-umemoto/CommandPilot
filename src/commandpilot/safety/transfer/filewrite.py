"""書き出しファイル・控えを書く（REQ-32）。同じフォルダの一時ファイルに書いて fsync し、置き換える。一時ファイルは本人だけが読める（0600）。

書く先がシンボリックリンクなら、リンクを普通のファイルで置き換えずに、リンクの先（実体）へ書く（利用者が置いたリンクを残す。
モード②の書き戻し先を、同期のフォルダなどへのリンクにしている場合など）。"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from pathlib import Path

from commandpilot.safety.transfer.errors import TransferError


def write_new_file(target: Path, data: bytes, *, before_replace: Callable[[], None] | None = None) -> None:
    """同じフォルダの一時ファイルに書いて fsync し、置き換える（一時ファイルは本人だけが読める）。
    ``before_replace`` は、置き換える直前に呼ぶ関数（監査ログに書く。失敗したら例外のまま出て、置き換えない）。"""
    tmp_name: str | None = None
    if target.is_symlink():
        target = Path(os.path.realpath(target))
    try:
        if not target.parent.is_dir():
            raise TransferError("write_error", f"エクスポート先のフォルダがありません：{target.parent}")
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if before_replace is not None:
            before_replace()
        os.replace(tmp_name, target)
        tmp_name = None
    except OSError as exc:
        raise TransferError("write_error", f"{target.name}: 書けません（{exc.strerror or type(exc).__name__}）") from None
    finally:
        if tmp_name is not None:
            Path(tmp_name).unlink(missing_ok=True)
