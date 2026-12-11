"""作業記録の最小の口（REQ-04、ADR-0022 決定1）。``data/tasks/<作業の ID>.jsonl`` に1行ずつ追記するだけ。

- 作業の ID は ``T`` ＋日時＋4文字の乱数（例 ``T20261115-093012-a1b2``）。形に合わない ID は断る（パスの外へ出さないため）
- 書くのは追記だけ。前の行は書き換えない・消さない
- 1行は JSON の1つ。``seq``（通し番号）・``at``（時刻）・``type``（出来事の種類）に、呼ぶ側の欄を足す
- 出来事の種類はここでは決めない（関所が part_called・part_answered を書く。ほかの種類は後の依頼書）
- LLM の関所はこのモジュールを import しない。関所は ``append``・``read``・``task_id`` を持つ口（TaskLog の形）を受け取るだけ

秘密（既知の秘密の語・キー）は呼ぶ側が伏せてから渡す。ここでは中身を見ない。
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from commandpilot.settings import file_lock

TASKS_DIR_NAME = "tasks"
TASK_ID_PATTERN = re.compile(r"T\d{8}-\d{6}-[a-z0-9]{4}")
_RANDOM_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789"
RESERVED_FIELDS = ("seq", "at", "type")


class TaskRecordError(Exception):
    """作業記録の誤り（作業の ID の形・欄の名前・読めない行）。"""


def is_task_id(value: object) -> bool:
    return isinstance(value, str) and TASK_ID_PATTERN.fullmatch(value) is not None


def new_task_id(now: datetime | None = None, *, token: Callable[[], str] | None = None) -> str:
    """作業の ID を作る。now は地方時（省略すると今）。token は4文字の乱数（テスト用の差し替え）。"""
    moment = now if now is not None else datetime.now()
    suffix = token() if token is not None else "".join(secrets.choice(_RANDOM_CHARS) for _ in range(4))
    task_id = f"T{moment:%Y%m%d-%H%M%S}-{suffix}"
    if not is_task_id(task_id):
        raise TaskRecordError("作業の ID の形が合いません")
    return task_id


def task_log_path(data_dir: Path, task_id: str) -> Path:
    if not is_task_id(task_id):
        raise TaskRecordError("作業の ID の形が合いません")
    return data_dir / TASKS_DIR_NAME / f"{task_id}.jsonl"


class TaskRecord:
    """1つの作業の記録。追記と読み出しだけ。"""

    def __init__(self, data_dir: Path, task_id: str, *, clock: Callable[[], float] = time.time) -> None:
        self._path = task_log_path(data_dir, task_id)  # 形に合わない ID はここで断る
        self._task_id = task_id
        self._clock = clock
        self._thread_lock = threading.RLock()
        self._depth = 0  # exclusive の入れ子の深さ（中の append はファイルのロックを掛け直さない）
        self._cache: tuple[int, int] | None = None  # 最後に書いたあとの（ファイルの大きさ, 行の数）。追記のたびに全部を読まないため

    @property
    def task_id(self) -> str:
        return self._task_id

    @contextmanager
    def exclusive(self) -> Iterator[None]:
        """この作業の記録を、他のプロセス・スレッドと排他で使う（読んで数える→追記、を一体にするため）。

        記録そのもの（jsonl）は追記だけにしたいので、ロックは隣の ``<ID>.lock`` に掛ける。入れ子にしてよい。
        """
        with self._thread_lock:
            if self._depth > 0:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                handle = open(self._path.with_suffix(".lock"), "a+b")  # noqa: SIM115 - 下で閉じる
            except OSError as exc:
                raise TaskRecordError(f"作業記録のロックを開けません（{exc.strerror or type(exc).__name__}）") from exc
            try:
                try:
                    file_lock.lock(handle)
                except OSError as exc:
                    raise TaskRecordError(f"作業記録をロックできません（{exc.strerror or type(exc).__name__}）") from exc
                self._depth = 1
                try:
                    yield
                finally:
                    self._depth = 0
                    file_lock.unlock(handle)
            finally:
                handle.close()

    @property
    def path(self) -> Path:
        return self._path

    def read(self) -> list[dict[str, Any]]:
        """今までの行を順に返す（ファイルが無ければ空）。読めない行があれば ``TaskRecordError``。"""
        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        records: list[dict[str, Any]] = []
        for number, line in enumerate(raw.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError:
                raise TaskRecordError(f"{self._path} の {number} 行目が JSON として読めません") from None
            if not isinstance(item, dict):
                raise TaskRecordError(f"{self._path} の {number} 行目が JSON のオブジェクトではありません")
            records.append(item)
        return records

    def _count_for_append(self) -> tuple[int, int, bool]:
        """追記の前に、今の行の数（次の ``seq`` の元）・ファイルをどこまで残すか（バイトの位置）・最後の行に改行が足りないか、を返す。

        書いたあとの大きさと行の数を覚えておき、ファイルの大きさが変わっていなければ（ほかのプロセスが足していなければ）読み直さない
        （追記のたびに全部を読むと、行が増えるほど遅くなるため）。途中の行が壊れているときは ``TaskRecordError``（今までどおり）。
        最後の行が改行で終わっていない（書いている途中で落ちた）ときだけ、その行は特別に扱う：JSON として読めればそのまま残して
        次の書き込みの頭に改行を足し、読めなければ捨てる（残す位置をその行の前にする）。"""
        try:
            size = self._path.stat().st_size
        except FileNotFoundError:
            return 0, 0, False
        if self._cache is not None and self._cache[0] == size:
            return self._cache[1], size, False
        raw = self._path.read_bytes()
        size = len(raw)
        end = raw.rfind(b"\n") + 1
        body, tail = raw[:end], raw[end:]
        count = 0
        for number, line in enumerate(body.decode("utf-8", errors="replace").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError:
                raise TaskRecordError(f"{self._path} の {number} 行目が JSON として読めません") from None
            if not isinstance(item, dict):
                raise TaskRecordError(f"{self._path} の {number} 行目が JSON のオブジェクトではありません")
            count += 1
        if not tail:
            return count, size, False
        try:
            readable = isinstance(json.loads(tail.decode("utf-8")), dict)
        except ValueError:
            readable = False
        if readable:
            return count + 1, size, True
        return count, end, False

    def append(self, kind: str, fields: dict[str, Any]) -> dict[str, Any]:
        """1行を追記し、書いた行（seq・at・type を足したもの）を返す。"""
        if not kind or not isinstance(kind, str):
            raise TaskRecordError("出来事の種類は空でない文字にしてください")
        clash = [name for name in RESERVED_FIELDS if name in fields]
        if clash:
            raise TaskRecordError(f"欄の名前 {', '.join(clash)} は記録の口が付けます")
        with self.exclusive():  # 通し番号を数えて追記するまでを一体にする（同時に書いても番号が重ならない）
            count, keep, unterminated = self._count_for_append()
            seq = count + 1
            at = datetime.fromtimestamp(self._clock()).astimezone().isoformat(timespec="seconds")
            line_data = {"seq": seq, "at": at, "type": kind, **fields}
            line = json.dumps(line_data, ensure_ascii=False, separators=(",", ":")) + "\n"
            data = (b"\n" if unterminated else b"") + line.encode("utf-8")
            self._path.parent.mkdir(parents=True, exist_ok=True)
            # 追記だけ（O_APPEND）。1行を1回の書き込みで足す。Windows では改行を変えないよう O_BINARY を付ける（audit.py と同じ）
            fd = os.open(self._path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
            self._cache = None  # 書き終わるまでは覚えない（途中で落ちたら、次は読み直す）
            try:
                if keep < os.fstat(fd).st_size:  # 途中で切れた最後の行を捨てる（ロックの中なので、ほかは書かない）
                    os.ftruncate(fd, keep)
                written = 0
                while written < len(data):  # 書けた長さを確かめる（短く書けたら残りを続ける。進まなければ誤り）
                    step = os.write(fd, data[written:])
                    if step <= 0:
                        raise TaskRecordError(f"{self._path} に書き切れませんでした")
                    written += step
                os.fsync(fd)
                self._cache = (os.fstat(fd).st_size, seq)
            finally:
                os.close(fd)
            return line_data
