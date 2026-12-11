"""秘密の「控え」（secret-index.json。REQ-69）。

Mac のキーチェーンは、鍵を作ったアプリ以外が読むたびに確認を出す。画面が「保存済みか」を見せるためだけに鍵を読むと、
開くたび・選ぶたびに確認が出る。そこで、鍵（OS の認証情報ストアに置く物）を保存・置き換え・削除するときに、**秘密でない控え**を
設定のフォルダの ``secret-index.json`` に書き、画面と CLI の表示は鍵を読まずにこの控えを使う。

- 控えに書くのは、鍵の名前（service と username）・保存済みかどうか・控えを書いた日時・API キーなら末尾4文字だけ。
  パスワード・特権のパスワードは末尾も書かない（``tail`` はいつも ``None``）。秘密の値そのものは、どの口からも受け取らない
- 項目が無い＝「分からない」（この版より前に保存した鍵など）。分からないときは勝手に読みに行かず、使うときか「確かめる」で直す
- 控えは目安。食い違ったら、鍵を使う（読む）ときに分かった時点で直す
- 書き方：同じフォルダの一時ファイルに書いて fsync し、置き換える。プロセスの中のロックと、別のロックのファイルで、
  画面と CLI が同時に書いても壊れないようにする。フォルダは作らない（無ければ書かない）。壊れたファイルは全部「分からない」として扱う
- 書けないときも例外にしない（保存・削除そのものは成り立っているため）
- 設定の書き出し（.cpconf）には入れない（鍵そのものと同じ扱い）

keyring は import しない。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from commandpilot.settings import file_lock

INDEX_NAME: Final = "secret-index.json"
LOCK_NAME: Final = ".secret-index.lock"
SCHEMA_VERSION: Final = "1"
TAIL_MAX_CHARS: Final = 4

_PROCESS_LOCK = threading.RLock()


@dataclass(frozen=True)
class IndexEntry:
    """控えの1件。``saved`` が偽なら「未設定」。``tail`` は API キーの末尾4文字（パスワード類・12文字未満のキーは ``None``）。"""

    service: str
    username: str
    saved: bool
    recorded_at: str
    tail: str | None = None


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _entry_from(item: Any) -> IndexEntry | None:
    if not isinstance(item, dict):
        return None
    service, username, saved = item.get("service"), item.get("username"), item.get("saved")
    recorded_at, tail = item.get("recorded_at"), item.get("tail")
    if not isinstance(service, str) or not isinstance(username, str) or type(saved) is not bool:
        return None
    if not isinstance(recorded_at, str):
        return None
    if tail is not None and (not isinstance(tail, str) or len(tail) > TAIL_MAX_CHARS):
        return None
    return IndexEntry(service, username, saved, recorded_at, tail if saved else None)


def _to_item(entry: IndexEntry) -> dict[str, Any]:
    return {"service": entry.service, "username": entry.username, "saved": entry.saved,
            "recorded_at": entry.recorded_at, "tail": entry.tail}


class SecretIndex:
    """控えのファイルの読み書き。場所は呼ぶ側が決めて渡す（既定の場所を持たない。テストが本物のフォルダに書かないため）。"""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    def __repr__(self) -> str:
        return f"SecretIndex({str(self._path)!r})"

    @classmethod
    def in_dir(cls, settings_dir: Path) -> SecretIndex:
        return cls(Path(settings_dir) / INDEX_NAME)

    @classmethod
    def beside(cls, sibling: Path) -> SecretIndex:
        """同じフォルダにあるファイル（credentials.toml・llm-profiles.json など）の隣の控え。"""
        return cls(Path(sibling).parent / INDEX_NAME)

    @property
    def path(self) -> Path:
        return self._path

    # ------------------------------------------------ 読む
    def _load(self) -> dict[tuple[str, str], IndexEntry]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
            return {}
        items = data.get("secrets")
        if not isinstance(items, list):
            return {}
        entries: dict[tuple[str, str], IndexEntry] = {}
        for item in items:
            entry = _entry_from(item)
            if entry is not None:
                entries[(entry.service, entry.username)] = entry
        return entries

    def lookup(self, service: str, username: str) -> IndexEntry | None:
        """控えの1件。無ければ ``None``（「分からない」）。"""
        return self._load().get((service, username))

    def entries(self) -> tuple[IndexEntry, ...]:
        return tuple(self._load().values())

    # ------------------------------------------------ 書く
    def _update(self, change: Callable[[dict[tuple[str, str], IndexEntry]], bool]) -> None:
        """読んで・変えて・書く（変わったときだけ）。フォルダが無い・書けないときは何もしない。"""
        folder = self._path.parent
        if not folder.is_dir():
            return
        with _PROCESS_LOCK:
            try:
                with open(folder / LOCK_NAME, "ab") as lock_handle:
                    file_lock.lock(lock_handle)
                    try:
                        entries = self._load()
                        if change(entries):
                            self._write(entries)
                    finally:
                        file_lock.unlock(lock_handle)
            except OSError:
                return

    def _write(self, entries: dict[tuple[str, str], IndexEntry]) -> None:
        text = json.dumps(
            {"schema_version": SCHEMA_VERSION, "secrets": [_to_item(e) for e in entries.values()]},
            ensure_ascii=False, indent=2) + "\n"
        tmp_name: str | None = None
        # シンボリックリンクなら、リンクを普通のファイルで置き換えずに、リンクの先（実体）へ書く
        target = Path(os.path.realpath(self._path)) if self._path.is_symlink() else self._path
        try:
            fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
        except BaseException:
            if tmp_name is not None:
                Path(tmp_name).unlink(missing_ok=True)
            raise

    def record_saved(self, service: str, username: str, *, tail: str | None = None) -> None:
        """「保存済み」を書く（保存した日時つき）。``tail`` は API キーの末尾4文字だけ（パスワード類は渡さない）。"""
        safe_tail = tail if isinstance(tail, str) and 0 < len(tail) <= TAIL_MAX_CHARS else None

        def change(entries: dict[tuple[str, str], IndexEntry]) -> bool:
            entries[(service, username)] = IndexEntry(service, username, True, _now(), safe_tail)
            return True

        self._update(change)

    def record_missing(self, service: str, username: str) -> None:
        """「未設定」を書く。"""

        def change(entries: dict[tuple[str, str], IndexEntry]) -> bool:
            entries[(service, username)] = IndexEntry(service, username, False, _now(), None)
            return True

        self._update(change)

    def sync(self, service: str, username: str, *, saved: bool, tail: str | None = None) -> None:
        """使うとき（読んだとき）に、鍵の実際の状態へ控えを直す。状態が変わったときだけ書く。"""
        safe_tail = tail if saved and isinstance(tail, str) and 0 < len(tail) <= TAIL_MAX_CHARS else None

        def change(entries: dict[tuple[str, str], IndexEntry]) -> bool:
            current = entries.get((service, username))
            if current is not None and current.saved == saved and current.tail == safe_tail:
                return False
            entries[(service, username)] = IndexEntry(service, username, saved, _now(), safe_tail)
            return True

        self._update(change)

    def forget(self, service: str, username: str) -> None:
        """項目を消す（名前をファイルに残さない）。"""

        def change(entries: dict[tuple[str, str], IndexEntry]) -> bool:
            return entries.pop((service, username), None) is not None

        self._update(change)

    def forget_where(self, predicate: Callable[[IndexEntry], bool]) -> None:
        """条件に合う項目をまとめて消す。"""

        def change(entries: dict[tuple[str, str], IndexEntry]) -> bool:
            doomed = [key for key, entry in entries.items() if predicate(entry)]
            for key in doomed:
                del entries[key]
            return bool(doomed)

        self._update(change)
