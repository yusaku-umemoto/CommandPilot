"""承認の結び付けと、持っている承認の帳面（ADR-0015 決定5、ADR-0013 決定2 の4。REQ-37）。

承認は、中身のハッシュ（照合用の値）に結び付ける：機器名・登録のホスト名・素のコマンド（まとまりは全部の行。そのままの文字）・行ごとの分類と印・
段階・単位。**終わりの目印の番号は送るたびに変わるので入れない**。中身が1つでも変われば、別の承認になる（承認し直し）。

帳面（``ApprovalLedger``）：
- ゲート1つ（1つの作業）の間だけ、メモリに持つ。ファイルにも監査ログにも書かない（再起動の後に続きから動かさない。ADR-0022）
- 承認は、ゲートが人の「OK」を受けたときだけ書き込む（ゲートの外から書く口は作らない）
- 単位が「1手ごと」では、1つの承認は1回の送信にだけ使い、送ったら消す（``consume``）
- 承認から ``reconfirm_minutes``（既定30分。設定で短くできるが、30分より長くはならない）を超えると、期限切れにはせず、**送る前に事前確認をやり直す**
  よう返す。承認は消さずに「やり直し待ち」にする
- 「事前確認をやり直した」の知らせ（``precheck_redone``）は、**時計を戻すだけ**で、承認はできない。次の場合は断る：その機器にやり直し待ちの承認が無い・
  やり直しを求めたあとに、同じ機器へ読み取り（ゲートを通したもの）が1つも終わっていない。条件を満たせば、その時刻から数え直す
- 経った時間は、差し替えられる時計で数える（試験は偽の時計を使う）
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from commandpilot.safety.classify import Classification
from commandpilot.safety.gate import reasons
from commandpilot.settings.config import DEFAULT_RECONFIRM_MINUTES, ApprovalStage, ApprovalUnit
from commandpilot.settings.devices.model import name_key

HASH_VERSION: Final = 1

# 承認の状態
NONE: Final = "none"  # 承認が無い（聞く）
VALID: Final = "valid"  # 有効な承認がある
RECONFIRM: Final = "reconfirm"  # 承認はあるが、事前確認のやり直し待ち


def effective_reconfirm_minutes(configured: int) -> int:
    """効く分数。設定は短くする向きにだけ効く（30分より長い値は30分）。1分より短くならない。"""
    return max(1, min(int(configured), DEFAULT_RECONFIRM_MINUTES))


def binding_hash(
    *,
    device: str,
    hostname: str | None,
    commands: Sequence[str],
    lines: Sequence[Classification],
    stage: ApprovalStage,
    unit: ApprovalUnit,
    reply: str | None = None,
    hop: str | None = None,
) -> str:
    """承認に結び付ける中身のハッシュ。目印の番号は入れない。

    確認の質問への答え（``reply``）と乗り込みの行き先（``hop``）は、コマンドの並びに文字で足さず、別の欄に入れる（まとまりの行 ``reply:y`` などと
    取り違えないため）。どちらも無いときの値は今までと同じ。
    """
    body: dict[str, object] = {
        "v": HASH_VERSION,
        "device": name_key(device),
        "hostname": hostname,
        "commands": list(commands),
        "lines": [{"category": line.category.value, "marks": sorted(mark.value for mark in line.marks)} for line in lines],
        "stage": stage.value,
        "unit": unit.value,
    }
    if reply is not None:
        body["reply"] = reply
    if hop is not None:
        body["hop"] = hop
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class _Record:
    approved_at: datetime
    waiting_since: datetime | None = None


@dataclass(frozen=True)
class LedgerNotice:
    """「事前確認をやり直した」の知らせの結果。断ったときは ``reason`` に reasons の名前。"""

    accepted: bool
    reason: str | None
    reset_count: int


class ApprovalLedger:
    def __init__(self, clock: Callable[[], datetime], reconfirm_minutes: int = DEFAULT_RECONFIRM_MINUTES) -> None:
        self._clock = clock
        self._limit = timedelta(minutes=effective_reconfirm_minutes(reconfirm_minutes))
        self._records: dict[tuple[str, str], _Record] = {}
        self._last_read: dict[str, datetime] = {}
        self._lock = threading.RLock()

    @property
    def limit_minutes(self) -> int:
        return int(self._limit.total_seconds() // 60)

    def status(self, device: str, digest: str) -> str:
        """承認の状態（``NONE``・``VALID``・``RECONFIRM``）。時間がたっていれば、やり直し待ちにして ``RECONFIRM``。"""
        with self._lock:
            record = self._records.get((name_key(device), digest))
            if record is None:
                return NONE
            if record.waiting_since is not None:
                return RECONFIRM
            now = self._clock()
            if now - record.approved_at > self._limit:
                record.waiting_since = now
                return RECONFIRM
            return VALID

    def grant(self, device: str, digest: str) -> None:
        """人の OK を受けた承認を書く（ゲートだけが呼ぶ）。"""
        with self._lock:
            self._records[(name_key(device), digest)] = _Record(self._clock())

    def consume(self, device: str, digest: str) -> None:
        """送ったので、承認を消す（1つの承認は1回の送信にだけ使う）。"""
        with self._lock:
            self._records.pop((name_key(device), digest), None)

    def note_read_finished(self, device: str) -> None:
        """同じ機器へ、ゲートを通した読み取りが終わったことを書き留める。"""
        with self._lock:
            self._last_read[name_key(device)] = self._clock()

    def precheck_redone(self, device: str) -> LedgerNotice:
        """「事前確認をやり直した」の知らせ。時計を戻すだけで、承認はできない。"""
        key = name_key(device)
        with self._lock:
            waiting = [record for (dev, _), record in self._records.items() if dev == key and record.waiting_since is not None]
            if not waiting:
                return LedgerNotice(False, reasons.RECONFIRM_NOT_WAITING, 0)
            last_read = self._last_read.get(key)
            eligible = [r for r in waiting if last_read is not None and r.waiting_since is not None and last_read >= r.waiting_since]
            if not eligible:
                return LedgerNotice(False, reasons.RECONFIRM_NO_READ, 0)
            now = self._clock()
            for record in eligible:
                record.approved_at = now
                record.waiting_since = None
            return LedgerNotice(True, None, len(eligible))
