"""呼び出し回数と月の合計の数え上げ（ADR-0019 決定1・2）。データのフォルダの1つのファイル ``llm-usage.json`` に持つ。

- PC 全体の回数：呼び出しの時刻を持ち、「今から見た直前の60秒・3,600秒・86,400秒」の間の数で上限（1分・1時間・1日）を確かめる
- 月ごとの合計：呼び出しの数・入力と出力のトークン・料金（円）・トークンが分からなかった呼び出しの数。月の区切りは PC の地方時
- プロファイルごとの月の合計（REQ-62）：``profile_months``（プロファイルの id → 月 → 同じ合計の欄）にも数える。欄が無い古いファイルも読める
  （版は変えない）。月の上限は縛り方に合わせて、そのプロファイルの合計で確かめる（費用・トークン・回数。縛らないは確かめない）。
  1分・1時間・1日の回数は PC 全体で、書いたときだけ確かめる
- 1作業ごとの回数は、ここでは持たない（作業記録の「部品を呼んだ」の行から数える。関所が行う）
- ロック：ファイルそのものに、Mac は ``fcntl``、Windows は ``msvcrt`` でロックを掛け、ロックの中で読んで書き直す。
  上限の確認と「1回を数える」は同じロックの中で行う（同時に数えても数が欠けない）
- 新しく作るときは、中身を書いた一時ファイルを ``os.link`` で置く（空のファイルが見える瞬間を作らない）。ハードリンクの無い場所（exFAT など）では、隣のロックの中で、まだ無いときだけ置く。
  既存のファイルが空・壊れている・数が有限でない（NaN など）ときは、新規とは扱わず ``UsageFileError``（場所付き）にして、
  呼ぶ側が送らずに知らせる。自動では作り直さない（回数と月額がゼロに戻らないように）
- 書き直しは、先頭から書いてから長さを切る（途中で止まっても、空にはならず、次回は壊れたものとして検出される）。
  一時ファイルに書いて置き換える形にはしない：ロックはファイルそのものに掛けているので、置き換えると、待っていた別のプロセスが
  古いファイル（消えた側）のロックを取って古い中身を読み、数が欠けるため
- 数えすぎ・止める側に倒す（2026-12-09 の直し）：1回のトークン数は MAX_TOKENS_PER_CALL まで（越えた値は「分からない」）、
  1回の料金は MAX_COST_YEN で頭打ち、数が有限でない・大きすぎて読めない（OverflowError）ファイルは壊れたもの（UsageFileError）。
  費用・トークンで縛る呼び出し（人が選んだ・確認で分かった縛り方）で使用量が分からなかったときは、関所が assume_worst で精算し、その月は上限に来たとみなす。
  月の合計は、予約した月（送信中の記録の時刻）に足す（回数と料金が別の月に入らないように）。
  時計が戻ったとき：未来の時刻の呼び出しは「今」に直して数え（直前の1分・1時間・1日に入る）、今より後の月の合計も今月に足して確かめる
- 料金を保存できなかったとき：呼ぶ側が ``defer_usage`` で預ける（計数ファイルの隣の ``llm-usage.pending.jsonl`` に追記。別のプロセス・再起動の後にも残る）。預かった分は、次の確認のロックの中で足してから上限を確かめる。
  足せない間は ``UsageFileError`` になり、送らない（未保存の料金を失わない）。足した使用量には印（usage_id）を付けて計数ファイルの applied に残し、
  書き込みの後の同期の失敗などで預け直しになっても、同じ印は1回しか足さない（二重加算しない）。印は直近1,000件に切り詰めるが、
  預かり（ファイル・控え）にまだ残っている使用量の印は捨てない（預かりから外せなかった行が、後で二重に足されないように）
- 預かりファイルにも書けないときの2つ目の預け先は ``llm-usage.unsettled/<印>.json``（使用量1件が1ファイル。ロックを使わず、
  足し終えた分はそのファイルだけを消すので、同時に預けられた別の使用量を巻き込まない。作れて書けなかったときは空のファイルが
  残り、金額の分からない未精算として、確かめて消すまで送りを止める）。どのファイルも作れないときだけ、プロセスの中の控え
- 送る前の予約（reserve）の書き込みで、その呼び出しを「送信中」（inflight）として計数ファイルに残す。答えを受けて足したとき・
  送れなかったとき（release）・精算を預けたときに、その印は外れる。料金を数える形式の予約は、このプロセスで送信中のもの以外の
  「送信中」が残っていれば止まる（UnsettledError）：送信後に全部の預け先が使えなくなっても、別のプロセス・再起動の後に未精算と分かる。
  別のプロセスが送信中のときも止まる。時間が経っても自動では外さない（実際の精算か、人の確認による resolve_inflight・release で
  外すまで止まる。時間経過で外すと、保存できなかった料金が後で月の上限をすり抜けるため）
"""

from __future__ import annotations

import errno
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import IO, Any, Final

from commandpilot.llm.clients.reply import MAX_TOKENS_PER_CALL
from commandpilot.llm.gateway import reasons
from commandpilot.settings import file_lock
from commandpilot.settings.llm_usage import (
    DEFAULT_MONTHLY_CALLS as DEFAULT_CALLS_FALLBACK,
)
from commandpilot.settings.llm_usage import (
    DEFAULT_MONTHLY_TOKENS as DEFAULT_TOKENS_FALLBACK,
)
from commandpilot.settings.llm_usage import LIMIT_CALLS, LIMIT_NONE, LIMIT_TOKENS, LIMIT_YEN, Limits

USAGE_FILE_NAME = "llm-usage.json"
SCHEMA_VERSION = 1
MINUTE_SECONDS = 60
HOUR_SECONDS = 3_600
DAY_SECONDS = 86_400
MAX_COST_YEN: Final = 1_000_000_000_000.0  # 1回の料金の頭打ち（これを越える値はこの値として数える。数えるファイルの数を有限に保つ）
_O_BINARY: Final = getattr(os, "O_BINARY", 0)  # Windows で改行を変えずに読み書きする（監査ログ safety/audit/audit.py と同じ書き方）


class UsageFileError(Exception):
    """llm-usage.json が壊れている・使えない。場所と理由を持つ（ファイルの中の値は入れない）。"""

    def __init__(self, path: Path, reason: str) -> None:
        self.path = path
        self.reason = reason
        super().__init__(f"{path}: {reason}")


class UnsettledError(UsageFileError):
    """送信中のまま精算されていない呼び出しがある（別のプロセスの送信中、または精算できないまま止まった送信）。

    料金を数える形式（月の上限額を見る呼び出し）だけ、精算が済むまで次を送らない。
    """


@dataclass(frozen=True)
class LimitHit:
    """上限に来た。limit は reasons.LIMIT_* の名前、value は上限の値、current は今の数。"""

    limit: str
    value: float
    current: float


@dataclass(frozen=True)
class MonthTotals:
    """月ごとの合計。cost_yen はトークンの分かった呼び出しの分だけ。"""

    month: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost_yen: float
    unknown_usage_calls: int


@dataclass(frozen=True)
class UnsettledCall:
    """精算されていない「送信中」の記録1件（このプロセスで送信中のものは含まない）。人が精算するときに見せる。"""

    usage_id: str
    when: float  # 予約した時刻
    profile_id: str | None


@dataclass(frozen=True)
class _Deferred:
    """保存できなかった使用量（月の合計に足す前のもの）。"""

    input_tokens: int | None
    output_tokens: int | None
    cost_yen: float | None
    when: float
    usage_id: str  # 月の合計に足したかを見分ける印。足した印は計数ファイルの applied に残る
    release: bool = False  # 真なら、金額を足さず「送信中」の記録を外すだけ（送ったが答えが無かった呼び出し）
    assume_worst: bool = False  # 真なら、金額が分からないまま精算した呼び出し（人の精算、または費用・トークンで縛るのに使用量が返らなかった。月の上限の判定で、安全側に倒す）
    profile_id: str | None = None  # プロファイルごとの月の合計にも足すための印（None なら PC 全体にだけ足す。古い預かりの行）

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.usage_id,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_yen": self.cost_yen,
            "when": self.when,
            "release": self.release,
            "profile_id": self.profile_id,
        }
        if self.assume_worst:  # 預けた後も「上限に来たとみなす」を失わない（無い行は偽。古い行もそのまま読める）
            data["assume_worst"] = True
        return data


# 預けた使用量を計数ファイルの隣（llm-usage.pending.jsonl）にも書けなかったときの、プロセスの中の控え。
# 同じプロセスの中の、同じファイルを使う全部の UsageStore で共有する
_DEFERRED: dict[str, list[_Deferred]] = {}
_DEFERRED_LOCK = threading.Lock()
MAX_APPLIED_IDS = 1000  # 計数ファイルに残す「足した印」の数（古いものから捨てる）
_LIVE: set[str] = set()  # このプロセスで、いま送信中の呼び出しの印（他のプロセス・再起動前の「送信中」と見分ける）
_LIVE_LOCK = threading.Lock()


def _live_add(usage_id: str) -> None:
    with _LIVE_LOCK:
        _LIVE.add(usage_id)


def _live_remove(usage_id: str) -> None:
    with _LIVE_LOCK:
        _LIVE.discard(usage_id)


def _is_live(usage_id: str) -> bool:
    with _LIVE_LOCK:
        return usage_id in _LIVE


def usage_file_path(data_dir: Path) -> Path:
    return data_dir / USAGE_FILE_NAME


CREATE_LOCK_NAME: Final = ".llm-usage.lock"  # ハードリンクの無い場所で、最初に作るときだけ使う
_LINK_UNSUPPORTED_ERRNO: Final = frozenset({errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM, errno.ENOSYS})
_LINK_UNSUPPORTED_WINERROR: Final = frozenset({1, 50})  # ERROR_INVALID_FUNCTION・ERROR_NOT_SUPPORTED


def _link_unsupported(exc: OSError) -> bool:
    """os.link の失敗が「この場所はハードリンクを使えない」ものか。書けない・空きが無いなどは含めない。"""
    winerror = getattr(exc, "winerror", None)
    return winerror in _LINK_UNSUPPORTED_WINERROR if winerror is not None else exc.errno in _LINK_UNSUPPORTED_ERRNO


def month_key(epoch_seconds: float) -> str:
    """月の区切り（PC の地方時の年月）。"""
    return time.strftime("%Y-%m", time.localtime(epoch_seconds))


def _empty_month() -> dict[str, Any]:
    return {
        "calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_yen": 0.0,
        "unknown_usage_calls": 0,
        "unknown_settled_calls": 0,  # 人が「料金もトークンも分からない」と精算した呼び出し（月の上限の判定では、上限に来たとみなす）
    }


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _is_finite(value: Any) -> bool:
    if not _is_number(value):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # float にできないほど大きな整数（壊れた・書き換えられたファイル）
        return False


def _clean_tokens(value: Any) -> int | None:
    """1回のトークン数として数えてよい値（0以上 MAX_TOKENS_PER_CALL 以下の整数）。それ以外は「分からない」（None）。"""
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_TOKENS_PER_CALL:
        return value
    return None


def _clean_cost(value: Any) -> float | None:
    """1回の料金として数えてよい値。負・有限でない値は「分からない」（None）、大きすぎる値は MAX_COST_YEN で頭打ち（数えすぎの側）。"""
    if not _is_number(value):
        return None
    try:
        number = float(value)
    except OverflowError:
        return MAX_COST_YEN
    if math.isnan(number) or number < 0:
        return None
    return min(number, MAX_COST_YEN)


def _month_view(months: dict[str, Any], now: float) -> dict[str, Any]:
    """上限の判定に使う今月の合計。今より後の月の記録（時計が戻った）があれば、それも足す（安全側。上限をすり抜けないように）。"""
    current = month_key(now)
    total = {**_empty_month(), **months.get(current, {})}
    for name, entry in months.items():
        if name > current and isinstance(entry, dict):
            for key, default in _empty_month().items():
                total[key] = total[key] + entry.get(key, default)
    return total


def _reject_constant(name: str) -> Any:
    raise ValueError(name)  # NaN・Infinity は数えるファイルの値ではない


class UsageStore:
    """data/llm-usage.json の読み書き。呼ぶたびにロックを掛けて読み直す（保存できなかった使用量のほかは状態を持たない）。"""

    def __init__(self, path: Path, *, clock: Callable[[], float] = time.time) -> None:
        self._path = path
        self._clock = clock

    @property
    def path(self) -> Path:
        return self._path

    @property
    def _key(self) -> str:
        return os.path.abspath(self._path)

    # --- 作る・ロックする・読み書きする ---

    def _create_if_missing(self) -> None:
        """無ければ、中身（空の状態）を書いた一時ファイルを os.link で置く。同時に作っても、先に置いたものが残る。"""
        if self._path.exists():
            return
        payload = json.dumps(
            {"schema_version": SCHEMA_VERSION, "calls": [], "months": {}}, separators=(",", ":")
        ).encode("utf-8")
        temp = self._path.with_name(f".{self._path.name}.{uuid.uuid4().hex}.tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o600)
            try:
                os.write(fd, payload)
                os.fsync(fd)
            finally:
                os.close(fd)
            try:
                os.link(temp, self._path)
            except FileExistsError:
                pass  # 別のプロセスが先に作った
            except OSError as exc:
                if not _link_unsupported(exc):
                    raise
                self._place_without_link(temp)
        except OSError as exc:
            raise UsageFileError(self._path, f"作れません（{exc.strerror or type(exc).__name__}）") from exc
        finally:
            try:
                temp.unlink()
            except OSError:
                pass

    def _place_without_link(self, temp: Path) -> None:
        """ハードリンクの無い場所（exFAT・FAT32 など）：隣のロック用のファイルで順番を取り、まだ無いときだけ置く。
        先に置いたものは上書きしない（同じ場所では、ほかのプロセスも必ずここを通る）。"""
        with open(self._path.with_name(CREATE_LOCK_NAME), "ab") as handle:
            file_lock.lock(handle)
            try:
                if not self._path.exists():
                    os.replace(temp, self._path)
            finally:
                file_lock.unlock(handle)

    @contextmanager
    def _locked(self) -> Iterator[IO[bytes]]:
        self._create_if_missing()
        try:
            fd = os.open(self._path, os.O_RDWR | _O_BINARY)
        except OSError as exc:
            raise UsageFileError(self._path, f"開けません（{exc.strerror or type(exc).__name__}）") from exc
        handle = os.fdopen(fd, "r+b")
        try:
            try:
                file_lock.lock(handle)
            except OSError as exc:
                raise UsageFileError(self._path, f"ロックできません（{exc.strerror or type(exc).__name__}）") from exc
            try:
                yield handle
            finally:
                file_lock.unlock(handle)
        finally:
            handle.close()

    def _read(self, handle: IO[bytes]) -> dict[str, Any]:
        try:
            handle.seek(0)
            raw = handle.read()
        except OSError as exc:
            raise UsageFileError(self._path, f"読めません（{exc.strerror or type(exc).__name__}）") from exc
        if not raw.strip():
            # 新規はここへ来ない（作るときに中身を書く）。空の既存ファイルは、途中で止まった跡かもしれないので新規とは扱わない
            raise UsageFileError(self._path, "空です（壊れています。自動では作り直しません）")
        try:
            data = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
        except ValueError:
            raise UsageFileError(self._path, "JSON として読めません（壊れています。自動では作り直しません）") from None
        return self._validated(data)

    def _validated(self, data: Any) -> dict[str, Any]:
        def broken(what: str) -> UsageFileError:
            return UsageFileError(self._path, f"形が違います（{what}）。自動では作り直しません")

        if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
            raise broken("schema_version")
        calls = data.get("calls")
        if not isinstance(calls, list) or not all(_is_finite(t) for t in calls):
            raise broken("calls")
        months = data.get("months")
        if not isinstance(months, dict):
            raise broken("months")
        applied = data.get("applied", [])
        if not isinstance(applied, list) or not all(isinstance(item, str) for item in applied):
            raise broken("applied")
        data["applied"] = applied
        inflight = data.get("inflight", {})
        if not isinstance(inflight, dict) or not all(
            isinstance(entry, dict) and _is_finite(entry.get("when")) for entry in inflight.values()
        ):
            raise broken("inflight")
        data["inflight"] = inflight
        for name, item in months.items():
            self._validate_month(name, item, f"months.{name}", broken)
        profile_months = data.get("profile_months", {})
        if not isinstance(profile_months, dict) or not all(isinstance(per, dict) for per in profile_months.values()):
            raise broken("profile_months")
        for profile_id, per_profile in profile_months.items():
            for name, item in per_profile.items():
                self._validate_month(name, item, f"profile_months.{profile_id}.{name}", broken)
        data["profile_months"] = profile_months
        for entry in inflight.values():
            if not (entry.get("profile_id") is None or isinstance(entry.get("profile_id"), str)):
                raise broken("inflight")
        return data

    @staticmethod
    def _validate_month(name: str, item: Any, where: str, broken: Callable[[str], UsageFileError]) -> None:
        if not isinstance(item, dict):
            raise broken(where)
        for key, default in _empty_month().items():
            value = item.get(key, default)
            if not _is_finite(value) or value < 0:
                raise broken(f"{where}.{key}")

    def _write(self, handle: IO[bytes], data: dict[str, Any]) -> None:
        try:
            payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (ValueError, OverflowError, UnicodeError):  # 有限でない数など。書かずに止める（今のファイルは変えない）
            raise UsageFileError(self._path, "書けません（数が有限でない、または文字が書けない値があります）") from None
        try:
            handle.seek(0)
            handle.write(payload)  # 先に書いてから長さを切る（途中で止まっても空にならない）
            handle.truncate()
            handle.flush()
            os.fsync(handle.fileno())
        except OSError as exc:
            raise UsageFileError(self._path, f"書けません（{exc.strerror or type(exc).__name__}）") from exc

    # --- 保存できなかった使用量 ---

    @property
    def pending_path(self) -> Path:
        """預けた使用量を書くファイル（計数ファイルの隣。追記と、足し終えた分を外す書き直しだけ）。"""
        return self._path.with_name(f"{self._path.stem}.pending.jsonl")

    @contextmanager
    def _pending_locked(self, *, create: bool) -> Iterator[IO[bytes] | None]:
        """預けた使用量のファイルをロックして開く。create が偽で、ファイルが無いときは None。"""
        path = self.pending_path
        if not create and not path.exists():
            yield None
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_RDWR | os.O_CREAT | _O_BINARY, 0o600)
        except OSError as exc:
            raise UsageFileError(path, f"開けません（{exc.strerror or type(exc).__name__}）") from exc
        handle = os.fdopen(fd, "r+b")
        try:
            try:
                file_lock.lock(handle)
            except OSError as exc:
                raise UsageFileError(path, f"ロックできません（{exc.strerror or type(exc).__name__}）") from exc
            try:
                yield handle
            finally:
                file_lock.unlock(handle)
        finally:
            handle.close()

    def _read_pending(self, handle: IO[bytes]) -> list[_Deferred]:
        try:
            handle.seek(0)
            raw = handle.read()
        except OSError as exc:
            raise UsageFileError(self.pending_path, f"読めません（{exc.strerror or type(exc).__name__}）") from exc
        return self._parse_rows(raw, self.pending_path)

    @staticmethod
    def _parse_rows(raw: bytes, path: Path) -> list[_Deferred]:
        items: list[_Deferred] = []
        for number, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line, parse_constant=_reject_constant)
                tokens_in, tokens_out, cost = row["input_tokens"], row["output_tokens"], row["cost_yen"]
                when, usage_id = row["when"], row["id"]
                release = row.get("release", False)
                profile_id = row.get("profile_id")
                worst = row.get("assume_worst", False)
                valid = (
                    isinstance(usage_id, str)
                    and isinstance(release, bool)
                    and isinstance(worst, bool)
                    and (profile_id is None or isinstance(profile_id, str))
                    and _is_finite(when)
                    and all(v is None or (_is_finite(v) and v >= 0) for v in (tokens_in, tokens_out, cost))
                )
            except (ValueError, KeyError, TypeError, OverflowError):
                valid = False
            if not valid:  # 精算前の料金が読めない：送らずに止める（自動では捨てない）
                raise UsageFileError(path, f"{number} 行目が読めません（未精算の料金の記録が壊れています）")
            items.append(
                _Deferred(tokens_in, tokens_out, cost, float(when), usage_id, release, assume_worst=worst, profile_id=profile_id)
            )
        return items

    @property
    def unsettled_dir(self) -> Path:
        """預かりファイルに書けなかったときの、2つ目の預け先（1件ごとに別のファイルを作る。ロックを使わない別の経路）。"""
        return self._path.with_name(f"{self._path.stem}.unsettled")

    def _unsettled_file(self, usage_id: str) -> Path:
        safe = usage_id if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", usage_id) else "h" + hashlib.sha256(usage_id.encode()).hexdigest()
        return self.unsettled_dir / f"{safe}.json"

    @staticmethod
    def _line_of(item: _Deferred) -> bytes:
        return (json.dumps(item.to_json(), ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")

    def _write_unsettled(self, item: _Deferred) -> None:
        """2つ目の預け先に、この使用量だけの新しいファイルを作る。

        1件が1つのファイルなので、足し終えた分を外す（そのファイルだけを消す）ときに、同時に預けられた別の使用量を巻き込まない。
        作れたのに書けなかったときは、空のファイルが残る（金額の分からない未精算として、確かめて消すまで送りを止める）。
        """
        path = self._unsettled_file(item.usage_id)
        self.unsettled_dir.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o600)
        except FileExistsError:
            return  # 同じ印は、もう預けてある
        try:
            os.write(fd, self._line_of(item))
            os.fsync(fd)
        finally:
            os.close(fd)

    def _read_unsettled(self) -> list[_Deferred]:
        folder = self.unsettled_dir
        try:
            names = sorted(name for name in os.listdir(folder) if not name.startswith("."))
        except FileNotFoundError:
            return []
        except OSError as exc:
            raise UsageFileError(folder, f"読めません（{exc.strerror or type(exc).__name__}）") from exc
        items: list[_Deferred] = []
        for name in names:
            path = folder / name
            try:
                raw = path.read_bytes()
            except FileNotFoundError:
                continue  # 読む間に、足し終えた別のプロセスが消した
            except OSError as exc:
                raise UsageFileError(path, f"読めません（{exc.strerror or type(exc).__name__}）") from exc
            if not raw.strip():
                raise UsageFileError(
                    path,
                    "未精算の料金の記録があります（金額が分かりません）。確認してからこのファイルを削除するまで、送りません",
                )
            items += self._parse_rows(raw, path)
        return items

    def defer_usage(
        self,
        input_tokens: int | None,
        output_tokens: int | None,
        cost_yen: float | None,
        *,
        when: float | None = None,
        usage_id: str | None = None,
        release: bool = False,
        profile_id: str | None = None,
        assume_worst: bool = False,
    ) -> None:
        """月の合計に足せなかった使用量を預ける。次の確認（reserve）のロックの中で足す。足せない間は送らない。

        預け先は、順に次のとおり。どれも別のプロセス・再起動の後に残る。
        1. 計数ファイルの隣の預かりファイル（llm-usage.pending.jsonl。ロックして追記）
        2. そこに書けなかったときは、使用量1件ごとに別のファイル（llm-usage.unsettled/<印>.json）を作る。別の経路で、ロックは使わない。
           作れて書けなかったときは空のファイルが残り、金額が分からない未精算として、確かめて消すまで送りを止める
        3. どちらにも何も作れなかったときだけ、プロセスの中の控え。ただし、送る前の予約で計数ファイルに「送信中」の記録
           （inflight）を書いてあるので、別のプロセス・再起動の後は、それが精算されないまま残っている呼び出しとして見つかり、
           送りを止められる（reserve の usage_id）
        usage_id は足したかを見分ける印（同じ印は1回しか足さない）。release が真なら、金額を足さず「送信中」の記録を外すだけ。
        assume_worst が真なら、足すときに「上限に来たとみなす」呼び出しに数える（add_usage と同じ）。
        トークン数・料金は add_usage と同じく、数えてよい値に直してから預ける。
        """
        moment = self._clock() if when is None or not _is_finite(when) else float(when)
        item = _Deferred(
            _clean_tokens(input_tokens),
            _clean_tokens(output_tokens),
            _clean_cost(cost_yen),
            moment,
            usage_id or uuid.uuid4().hex,
            release,
            assume_worst=assume_worst,
            profile_id=profile_id,
        )
        try:
            line = self._line_of(item)
            with self._pending_locked(create=True) as handle:
                assert handle is not None
                handle.seek(0, os.SEEK_END)
                handle.write(line)
                handle.flush()
                os.fsync(handle.fileno())
        except (UsageFileError, OSError, ValueError):  # ValueError：書けない文字の印など（JSON にできない）
            try:
                self._write_unsettled(item)
            except (OSError, ValueError):
                with _DEFERRED_LOCK:
                    _DEFERRED.setdefault(self._key, []).append(item)
        _live_remove(item.usage_id)  # 送信は終わっている（精算が済んでいないだけ）

    def _pending_items(self) -> list[_Deferred]:
        """預かっている使用量（預かりファイル・2つ目のファイル・プロセスの中の控え）。読めなければ UsageFileError。"""
        with self._pending_locked(create=False) as handle:
            items = [] if handle is None else self._read_pending(handle)
        items += self._read_unsettled()
        with _DEFERRED_LOCK:
            memory = list(_DEFERRED.get(self._key, []))
        seen: set[str] = set()
        merged: list[_Deferred] = []
        for item in [*items, *memory]:
            if item.usage_id not in seen:
                seen.add(item.usage_id)
                merged.append(item)
        return merged

    def _rewrite_pending(self, ids: set[str]) -> None:
        """預かりファイルから、足し終えた使用量の行を外す（読み・書き直しは、追記と同じロックの中。先に書いてから長さを切る）。"""
        with self._pending_locked(create=False) as handle:
            if handle is None:
                return
            keep = [item for item in self._read_pending(handle) if item.usage_id not in ids]
            payload = b"".join(self._line_of(item) for item in keep)
            handle.seek(0)
            handle.write(payload)
            handle.truncate()
            handle.flush()
            os.fsync(handle.fileno())

    def _remove_unsettled(self, ids: set[str]) -> None:
        """足し終えた使用量の、2つ目のファイルを消す（その使用量のファイルだけ。あとから預けられた別のファイルには触らない）。"""
        for usage_id in ids:
            self._unsettled_file(usage_id).unlink(missing_ok=True)

    def _forget(self, done: list[_Deferred]) -> None:
        """足し終えた使用量を、預かりから外す。外せなくても、足した印は預かりに残る間は計数ファイルに残す（_apply）ので、二重には足さない。"""
        ids = {item.usage_id for item in done}
        with _DEFERRED_LOCK:
            remaining = [item for item in _DEFERRED.get(self._key, []) if item.usage_id not in ids]
            if remaining:
                _DEFERRED[self._key] = remaining
            else:
                _DEFERRED.pop(self._key, None)
        for remove in (self._rewrite_pending, self._remove_unsettled):
            try:
                remove(ids)
            except (UsageFileError, OSError):
                pass

    def pending_usage(self) -> int:
        """預かっていて、まだ足せていない使用量の数。"""
        return len(self._pending_items())

    @staticmethod
    def _apply(data: dict[str, Any], items: list[_Deferred], *, held: list[_Deferred] | None = None) -> None:
        """使用量を月の合計に足し、その呼び出しの「送信中」の記録を外す。

        足した印（applied）がある使用量は足さない（書き込みの後に失敗した分の二重加算を防ぐ）。印は直近 MAX_APPLIED_IDS 件に
        切り詰めるが、預かり（held。省略すると items）にまだ残っている使用量の印は、古くても捨てない
        （預かりから外せなかった行が、後で二重に足されないように）。
        """
        applied: list[str] = data["applied"]
        inflight: dict[str, Any] = data["inflight"]
        for item in items:
            marked = inflight.pop(item.usage_id, None)
            if item.usage_id in applied:
                continue
            if not item.release:
                if isinstance(marked, dict) and _is_finite(marked.get("when")):
                    item = replace(item, when=float(marked["when"]))  # 予約した月に足す（回数を数えた月と同じ月）
                UsageStore._add_to_month(data["months"], item)
                profile_id = item.profile_id
                if profile_id is None and isinstance(marked, dict):
                    profile_id = marked.get("profile_id")  # 人の確認による精算（resolve_inflight）は、予約のときの印を使う
                if profile_id is not None:
                    UsageStore._add_to_month(data["profile_months"].setdefault(profile_id, {}), item)
            applied.append(item.usage_id)
        if len(applied) > MAX_APPLIED_IDS:
            held_ids = {item.usage_id for item in (held if held is not None else items)}
            older = [i for i in applied[:-MAX_APPLIED_IDS] if i in held_ids]
            data["applied"] = older + applied[-MAX_APPLIED_IDS:]

    @staticmethod
    def _add_to_month(months: dict[str, Any], item: _Deferred) -> None:
        month = month_key(item.when)
        entry = {**_empty_month(), **months.get(month, {})}
        # 料金とトークンは別々に足す（片方が分からなくても、分かったほうは失わない）
        if item.input_tokens is not None:
            entry["input_tokens"] += item.input_tokens
        if item.output_tokens is not None:
            entry["output_tokens"] += item.output_tokens
        if item.cost_yen is not None:
            entry["cost_yen"] = min(entry["cost_yen"] + item.cost_yen, sys.float_info.max)  # 有限のまま（数えすぎの側）
        if item.cost_yen is None and (item.input_tokens is None or item.output_tokens is None):
            entry["unknown_usage_calls"] += 1  # 料金を出せなかった（料金もトークンも分からない、またはトークンが欠けている）
        if item.assume_worst:
            entry["unknown_settled_calls"] += 1
        months[month] = entry

    # --- 送信中の記録（inflight） ---

    def _block_on_unsettled(self, data: dict[str, Any]) -> None:
        """精算されていない「送信中」の記録が残っていれば、送らずに止める（このプロセスで送信中のものは除く）。

        別のプロセスが送信中のときも止まる（送信中なのか、答えを受けたのに精算できなかったのかは、記録からは分からない）。
        """
        if any(not _is_live(usage_id) for usage_id in data["inflight"]):
            raise UnsettledError(
                self._path,
                "送信中のまま精算されていない呼び出しがあります（別のプロセスの送信中、または料金を保存できないまま止まった送信）。"
                "精算が済むまで（実際の精算、または確認のうえの resolve_inflight・release まで）、料金を数える形式は送りません。時間が経っても自動では外れません",
            )

    def _forget_inflight_best_effort(self, handle: IO[bytes], data: dict[str, Any], usage_id: str) -> None:
        """予約の書き込みが失敗した（送らない）ときに、書けてしまっているかもしれない「送信中」の記録を外す。外せなくてもよい。"""
        try:
            data["inflight"].pop(usage_id, None)
            self._write(handle, data)
        except UsageFileError:
            pass

    # --- 使う口 ---

    def reserve(
        self,
        limits: Limits,
        *,
        check_money: bool,
        usage_id: str | None = None,
        profile_id: str | None = None,
        limit_kind: str | None = None,
        limit_value: float | None = None,
    ) -> LimitHit | None:
        """上限を確かめ、来ていなければ同じロックの中でこの1回を数える。来ていれば数えずに LimitHit を返す。

        預かっている使用量があれば、先に足す（足せなければ UsageFileError で、数えず・送らない）。
        PC 全体（直前の1分・1時間・1日）は、limits に書いてあるときだけ確かめる。
        月の上限は、縛り方（limit_kind）に合わせる（REQ-62）。profile_id があれば、そのプロファイルの今月の合計で確かめる：
        費用（yen）は月の円、トークン（tokens）は月の入力＋出力、回数（calls）は月の呼び出しの回数、縛らない（none）は確かめない。
        limit_kind を渡さないときは、今までどおり（check_money が真なら、PC 全体の月の円を limits.monthly_yen と比べる）。
        limit_value は月の上限の値（無ければ費用は limits.monthly_yen）。
        check_money が真のとき（費用・トークン）は、精算されていない「送信中」の記録があれば止める（UnsettledError）。
        数えられたら、usage_id でこの呼び出しを「送信中」として同じ書き込みの中で記録する（答えを受けて精算したとき、
        または精算を預けたときに外れる）。数えるときは、PC 全体とプロファイルの両方の月の回数を増やす。
        """
        now = self._clock()
        with self._locked() as handle:
            data = self._read(handle)
            pending = self._pending_items()  # 別のプロセスや再起動の前に預けた分も含む
            self._apply(data, pending)
            if check_money:
                self._block_on_unsettled(data)
            # 時計が戻ったとき：未来の時刻は「今」に直して書き戻す（直前の窓に数え、時間がたてば外れる。永久には数えない）
            clamped = any(float(t) > now for t in data["calls"])
            calls = [min(float(t), now) for t in data["calls"]]
            calls = [t for t in calls if now - t < DAY_SECONDS]
            kind = limit_kind if limit_kind is not None else (LIMIT_YEN if check_money else None)
            if profile_id is not None and limit_kind is not None:
                source_months = data["profile_months"].get(profile_id, {})
            else:
                source_months = data["months"]
            hit = self._limit_hit(limits, calls, source_months, now, kind, limit_value)
            marked = False
            if hit is None:
                month = month_key(now)
                entry = {**_empty_month(), **data["months"].get(month, {})}
                calls.append(now)
                entry["calls"] += 1
                data["months"][month] = entry
                if profile_id is not None:
                    per_profile = data["profile_months"].setdefault(profile_id, {})
                    profile_entry = {**_empty_month(), **per_profile.get(month, {})}
                    profile_entry["calls"] += 1
                    per_profile[month] = profile_entry
                if check_money and usage_id is not None:
                    data["inflight"][usage_id] = {"when": now, "profile_id": profile_id}
                    marked = True
            data["calls"] = calls
            if hit is None or pending or clamped:
                try:
                    self._write(handle, data)
                except UsageFileError:
                    if marked:
                        assert usage_id is not None
                        self._forget_inflight_best_effort(handle, data, usage_id)
                    raise
            if marked:
                assert usage_id is not None
                _live_add(usage_id)  # ロックを放す前に（ほかのプロセスでなく、このプロセスの送信中と見分けるため）
            if pending:  # 書けたので、預かりを外す（書けなければ上の _write が例外で、預かりは残る）
                self._forget(pending)
            return hit

    @staticmethod
    def _limit_hit(
        limits: Limits,
        calls: list[float],
        months: dict[str, Any],
        now: float,
        kind: str | None,
        limit_value: float | None = None,
    ) -> LimitHit | None:
        """calls は PC 全体の呼び出しの時刻。months は月の合計の表（プロファイルごとに確かめるときは、そのプロファイルの表）。"""
        for name, window, value in (
            (reasons.LIMIT_PER_MINUTE, MINUTE_SECONDS, limits.per_minute),
            (reasons.LIMIT_PER_HOUR, HOUR_SECONDS, limits.per_hour),
            (reasons.LIMIT_PER_DAY, DAY_SECONDS, limits.per_day),
        ):
            if value is None:
                continue  # 書いたときだけ効く
            current = sum(1 for t in calls if now - t < window)
            if current >= value:
                return LimitHit(name, value, current)
        if kind is None or kind == LIMIT_NONE:
            return None
        month = _month_view(months, now)
        unknown = month["unknown_settled_calls"] > 0  # 料金もトークンも分からないまま精算した呼び出しがある月は、安全側に倒して上限に来たとみなす
        if kind == LIMIT_YEN:
            cap = limits.monthly_yen if limit_value is None else limit_value
            spent = month["cost_yen"]
            if unknown:
                spent = max(spent, cap)
            if spent >= cap:
                return LimitHit(reasons.LIMIT_MONTHLY_YEN, cap, spent)
        elif kind == LIMIT_TOKENS:
            token_cap = DEFAULT_TOKENS_FALLBACK if limit_value is None else limit_value
            used = month["input_tokens"] + month["output_tokens"]
            if unknown:
                used = max(used, token_cap)
            if used >= token_cap:
                return LimitHit(reasons.LIMIT_MONTHLY_TOKENS, token_cap, used)
        elif kind == LIMIT_CALLS:
            call_cap = DEFAULT_CALLS_FALLBACK if limit_value is None else limit_value
            if month["calls"] >= call_cap:
                return LimitHit(reasons.LIMIT_MONTHLY_CALLS, call_cap, month["calls"])
        return None

    def _settle(self, item: _Deferred) -> None:
        with self._locked() as handle:
            data = self._read(handle)
            pending = self._pending_items()  # 預かりがあれば、一緒に足す（足した印の整理が、預かりに残る行を見られるように）
            self._apply(data, [*pending, item], held=pending)
            self._write(handle, data)
            if pending:
                self._forget(pending)
        _live_remove(item.usage_id)

    def add_usage(
        self,
        input_tokens: int | None,
        output_tokens: int | None,
        cost_yen: float | None,
        *,
        when: float | None = None,
        usage_id: str | None = None,
        profile_id: str | None = None,
        assume_worst: bool = False,
    ) -> None:
        """月の合計に足す（PC 全体と、profile_id があればそのプロファイルの両方）。
        トークンが分からない（None）ときは、合計に足さず「分からなかった呼び出し」を1つ足す。
        トークン数は MAX_TOKENS_PER_CALL を越えたら「分からない」、料金は有限でなければ「分からない」・大きすぎれば MAX_COST_YEN にする。
        assume_worst が真なら、その月の上限の判定で上限に来たとみなす（費用・トークンで縛るのに使用量が分からなかった呼び出し）。
        月は、その呼び出しの「送信中」の記録があれば、予約した時刻の月（回数を数えた月と同じ）。

        その呼び出しの「送信中」の記録も、同じ書き込みで外れる。足せなければ UsageFileError（呼ぶ側が同じ usage_id で
        defer_usage に預ける）。書き込みの後の同期の失敗などで「足したのに例外」になっても、同じ usage_id は計数ファイルに
        足した印として残っているので、預け直しで二重には足さない。
        """
        moment = self._clock() if when is None or not _is_finite(when) else float(when)
        self._settle(
            _Deferred(
                _clean_tokens(input_tokens),
                _clean_tokens(output_tokens),
                _clean_cost(cost_yen),
                moment,
                usage_id or uuid.uuid4().hex,
                assume_worst=assume_worst,
                profile_id=profile_id,
            )
        )

    def release(self, usage_id: str, *, when: float | None = None) -> None:
        """金額を足さずに、その呼び出しの「送信中」の記録だけを外す（送ったが答えが無かった呼び出し）。外せなければ UsageFileError。"""
        moment = self._clock() if when is None else when
        self._settle(_Deferred(None, None, None, moment, usage_id, release=True))

    def unsettled_calls(self) -> list[tuple[str, float]]:
        """精算されていない「送信中」の記録（このプロセスで送信中のものを除く）。(印, 予約した時刻) の並び。ファイルが無ければ空。"""
        if not self._path.exists():
            return []
        with self._locked() as handle:
            data = self._read(handle)
        return sorted(
            ((usage_id, float(entry["when"])) for usage_id, entry in data["inflight"].items() if not _is_live(usage_id)),
            key=lambda pair: pair[1],
        )

    def unsettled_details(self) -> list[UnsettledCall]:
        """精算されていない「送信中」の記録の詳しい並び（予約した時刻の順。このプロセスで送信中のものを除く）。ファイルが無ければ空。

        人が精算する画面・コマンドが見せるためのもの。精算は resolve_inflight（使用量が分かった・分からない）か
        release（送られていなかったと確かめた）で行う。
        """
        if not self._path.exists():
            return []
        with self._locked() as handle:
            data = self._read(handle)
        found = [
            UnsettledCall(usage_id, float(entry["when"]), entry.get("profile_id"))
            for usage_id, entry in data["inflight"].items()
            if not _is_live(usage_id)
        ]
        return sorted(found, key=lambda call: call.when)

    def resolve_inflight(
        self,
        usage_id: str,
        *,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cost_yen: float | None = None,
    ) -> None:
        """精算されていない呼び出しを、人の確認で精算する（時間が経っても自動では外れないため、外す口はここと release だけ）。

        分かった使用量（確認した料金）があれば渡す。料金とトークンは別々に月の合計へ足す（料金だけ・トークンだけでもよい）。
        料金もトークンも渡さないときは、足さずに「使用量が分からなかった呼び出し」に数え、その月の上限の判定では、
        安全側に倒して上限に来たとみなす（金額が分からないまま、上限を越えて送らないため）。
        送られていなかったと確認できたときは、金額を足さずに外す release を使う。
        """
        tokens_in, tokens_out, cost = _clean_tokens(input_tokens), _clean_tokens(output_tokens), _clean_cost(cost_yen)
        unknown = tokens_in is None and tokens_out is None and cost is None
        self._settle(_Deferred(tokens_in, tokens_out, cost, self._clock(), usage_id, assume_worst=unknown))

    def month_totals(self, month: str | None = None, *, profile_id: str | None = None) -> MonthTotals:
        """月ごとの合計（month は "2026-11" の形。省略すると今の月）。profile_id があれば、そのプロファイルの合計。
        ファイルが無くても作らない（0 を返す）。"""
        name = month if month is not None else month_key(self._clock())
        if not self._path.exists():
            return MonthTotals(name, 0, 0, 0, 0.0, 0)
        with self._locked() as handle:
            data = self._read(handle)
        table = data["months"] if profile_id is None else data["profile_months"].get(profile_id, {})
        entry = {**_empty_month(), **table.get(name, {})}
        return MonthTotals(
            name,
            int(entry["calls"]),
            int(entry["input_tokens"]),
            int(entry["output_tokens"]),
            float(entry["cost_yen"]),
            int(entry["unknown_usage_calls"]),
        )
