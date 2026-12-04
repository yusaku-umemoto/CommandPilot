"""「ログのフォルダを開く」：OS の標準のファイル管理アプリでフォルダを開く（Windows は `os.startfile`、Mac は `open`）。

- `open_folder`：フォルダが無ければ作ってから開く（端末ログ・設定の覚え方の「ファイルの場所を開く」）
- `open_existing_folder`：作らずに開く。`nearest_existing_folder` で、無い場所は「いちばん近い今あるフォルダ」へ寄せる（REQ-58。置き場所の欄）
- `open_file`：ファイルを OS の既定のアプリで開く（REQ-85。「ログを表示」）。ファイルが無ければ作らずに `OSError`
"""

from __future__ import annotations

import errno
import os
import subprocess
import sys
from pathlib import Path


def _launch(path: Path, what: str = "フォルダ") -> None:
    """OS の標準のアプリで開く（フォルダは作らない）。開けなければ `OSError`。"""
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]  # noqa: S606 - Windows だけにある
        return
    command = ["open", str(path)] if sys.platform == "darwin" else ["xdg-open", str(path)]
    try:
        subprocess.run(command, check=True, timeout=10, stdin=subprocess.DEVNULL, capture_output=True)  # noqa: S603
    except (subprocess.SubprocessError, FileNotFoundError) as exc:
        raise OSError(f"{what}を開けませんでした（{type(exc).__name__}）") from None


def open_folder(path: Path) -> None:
    """フォルダを開く。フォルダが無ければ作る。開けなければ `OSError`。"""
    path.mkdir(parents=True, exist_ok=True)
    _launch(path)


def nearest_existing_folder(path: Path) -> Path | None:
    """渡された場所から親へたどり、最初に見つかった今あるフォルダを返す（フォルダは作らない）。見つからなければ `None`。
    同じ名前のファイルがあるときは、ファイルではなくその親のフォルダを返す。"""
    current = Path(os.path.abspath(path))
    while True:
        try:
            if current.is_dir():
                return current
        except OSError:
            pass
        parent = current.parent
        if parent == current:
            return None
        current = parent


def open_existing_folder(path: Path) -> None:
    """フォルダを作らずに開く。フォルダが無ければ `OSError`（どこを開くかは呼ぶ側が `nearest_existing_folder` で決める）。"""
    if not path.is_dir():
        raise OSError(f"フォルダがありません：{path}")
    _launch(path)


def open_file(path: Path) -> None:
    """ファイルを OS の既定のアプリで開く（Mac は `open`、Windows は `os.startfile`、それ以外は `xdg-open`）。
    ファイルが無ければ作らずに `OSError`。"""
    if not path.is_file():
        raise FileNotFoundError(errno.ENOENT, "ファイルがありません", str(path))  # 場所は filename に分ける（呼ぶ側が文に場所を1回だけ入れる）
    _launch(path, "ファイル")
