"""設定の「更新」タブの［更新する］の中身（REQ-90 §4・§5。ADR-0043 決定3・4・5）。`bridge.Api` の4つの口（update_start・update_cancel・
update_answer・update_launch_notice）がここを呼ぶ。画面は要求を作って結果を描くだけにして、処理は update/ に任せる。

- ``start``：［更新する］。Python が持っている最後の確認の結果が「新しい版がある」で、配布版（Windows の zip・Mac の dmg）のときだけ動く。
  画面から URL・パス・版は受けない。取ってくる・確認する・展開するは裏のスレッドで行い、進み具合・確認の画面・理由を画面への知らせで返す
- ``cancel``：準備の途中の［やめる］（取ってきた物を捨てる）
- ``answer``：確認の画面の答え。［入れ替える］のときは、②（ファイルに書き戻す形）なら先に書き戻し（ふつうに閉じるときと同じ処理）、書けたときだけ
  新しい版を ``--apply-update`` で起動し、今の版を閉じる。［やめる］は取ってきた物を捨てる
- ``launch_notice``：起動のときの結果（「X.Y.Z に更新しました」・「更新できなかったので…」）を1回だけ返す

画面の知らせ（type）：``update_progress``（段・進み具合の文）・``update_ready``（確認の画面の中身）・``update_failed``（止めた理由。何も入れ替えない）・
``update_cancelled``（やめた）。本物のネットワーク・新しい版の起動はここでは行わない（差し替えられる関数 ``UpdateHooks`` を使う。テストは偽物）。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final

from commandpilot import __version__
from commandpilot.settings.config import STORAGE_FILE, STORAGE_MEMORY
from commandpilot.settings.transfer import bundle as bundles
from commandpilot.update import apply as _apply
from commandpilot.update import prepare as _prepare
from commandpilot.update.check import STATE_NEWER, UpdateStatus, install_kind
from commandpilot.update.errors import CONTENT_FAILED, NOT_STARTED, UpdateCancelled, UpdateError

EVENT_PROGRESS: Final = "update_progress"
EVENT_READY: Final = "update_ready"
EVENT_FAILED: Final = "update_failed"
EVENT_CANCELLED: Final = "update_cancelled"

PROGRESS_INTERVAL_SECONDS: Final = 0.2  # 同じ段の中で、進み具合を送る間隔
_MIB: Final = 1024 * 1024

# 画面に出す決まった文（画面の言葉の決まり tests/gui/test_static_req64.py に合わせてある）
TEXT_DOWNLOADING: Final = "ダウンロードしています… {done:.1f} / {total:.1f} MB"
TEXT_VERIFYING: Final = "署名と SHA-256 を確認しています…"
TEXT_PREPARING: Final = "入れ替えの準備をしています…"
TEXT_CONFIRM: Final = "CommandPilot を閉じて {version} に入れ替えます"
TEXT_TABS: Final = "接続中の端末のタブ（{count}）は切断されます"
TEXT_AI_RUNS: Final = "実行中の AI の作業（{count}）は止まります"
TEXT_REOPEN: Final = "入れ替えた後に新しい版が開きます"
TEXT_MEMORY_MODE: Final = "閉じると今の設定は消えます"
TEXT_OMITTED: Final = "ファイルに入れていない種類（{labels}）は、閉じると消えます"
TEXT_YES: Final = "入れ替える"
TEXT_NO: Final = "やめる"
TEXT_DONE: Final = "{version} に更新しました"
TEXT_FAILED_NOTICE: Final = "更新できなかったので、元の版に戻しました。記録：{log}"
TEXT_NOT_DISTRIBUTED: Final = "ソースから動かしているので、この画面からは更新できません"
TEXT_NOT_CHECKED: Final = "新しい版が見つかっていません。先に［更新を確認］を押してください"
TEXT_BUSY: Final = "更新の準備を進めています"
TEXT_NO_PREPARED: Final = "入れ替える更新の準備ができていません"
TEXT_BAD_ANSWER: Final = "内部エラー：パラメーターが不正です（yes）"

_STAGE_TEXT: Final = {
    _prepare.STAGE_VERIFYING: TEXT_VERIFYING,
    _prepare.STAGE_PREPARING: TEXT_PREPARING,
}


def _failure(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "code": code, "message": message}


@dataclass
class UpdateHooks:
    """差し替えられる関数（テスト用。省くと本物）。``start_thread`` を偽にすると、準備を呼んだスレッドで最後まで動かす。"""

    prepare: Callable[..., Any] = _prepare.prepare_update
    start_applier: Callable[[Any], bool] = _prepare.start_applier
    discard: Callable[[Any], None] = _prepare.discard
    kind: Callable[[], str] = install_kind
    write_started_ok: Callable[[str], bool] = field(default=lambda path: _apply.write_started_ok(path))
    start_thread: bool = True
    clock: Callable[[], float] = time.monotonic


def storage_notes(session: Any) -> list[str]:
    """確認の画面に添える、設定の覚え方についての文。②でファイルに入れていない種類があるときはその種類が閉じると消えること、
    ③のときは今の設定が消えること。①・覚え方の部品が無いときは何も添えない。"""
    if session is None:
        return []
    mode = getattr(session, "mode", "")
    if mode == STORAGE_MEMORY:
        return [TEXT_MEMORY_MODE]
    if mode == STORAGE_FILE:
        omitted = tuple(session.omitted_kinds())
        if omitted:
            labels = "・".join(bundles.KIND_LABELS.get(kind, kind) for kind in omitted)
            return [TEXT_OMITTED.format(labels=labels)]
    return []


class UpdateControl:
    """［更新する］の流れ。準備は同時に1つだけ。"""

    def __init__(self, *, event: Callable[[dict[str, Any]], None], status: Callable[[], UpdateStatus | None],
                 counts: Callable[[], tuple[int, int]], notes: Callable[[], list[str]],
                 save_before_close: Callable[[], str | None], close_app: Callable[[], None],
                 hooks: UpdateHooks | None = None, update_started: str | None = None,
                 update_failed: str | None = None) -> None:
        self._event = event
        self._status = status
        self._counts = counts
        self._notes = notes
        self._save_before_close = save_before_close
        self._close_app = close_app
        self._hooks = hooks if hooks is not None else UpdateHooks()
        self._started_arg = update_started
        self._failed_arg = update_failed
        self._lock = threading.Lock()
        self._busy = False
        self._cancel: threading.Event | None = None
        self._prepared: Any = None
        self._notice_given = False
        self._last_stage = ""
        self._last_sent = 0.0

    # ------------------------------------------------------------ 画面から

    def start(self) -> dict[str, Any]:
        """［更新する］。配布版で、最後の確認の結果が「新しい版がある」のときだけ動く（画面からは何も受け取らない）。"""
        kind = self._hooks.kind()
        if kind not in _prepare.SUPPORTED_KINDS:
            return _failure("not_distributed", TEXT_NOT_DISTRIBUTED)
        status = self._status()
        if status is None or status.state != STATE_NEWER or not status.latest:
            return _failure("not_checked", TEXT_NOT_CHECKED)
        with self._lock:
            if self._busy or self._prepared is not None:
                return _failure("busy", TEXT_BUSY)
            self._busy = True
            self._cancel = threading.Event()
            self._last_stage = ""
            cancel = self._cancel
        if self._hooks.start_thread:
            threading.Thread(target=self._run, args=(status, kind, cancel), name="update-prepare", daemon=True).start()
        else:
            self._run(status, kind, cancel)
        return {"ok": True, "started": True}

    def cancel(self) -> dict[str, Any]:
        """準備の途中の［やめる］。準備を止めて取ってきた物を捨てる。確認の画面を出した後に呼ばれたときも、取ってきた物を捨てる。"""
        with self._lock:
            cancel = self._cancel if self._busy else None
            prepared = None
            if cancel is None:
                prepared, self._prepared = self._prepared, None
        if cancel is not None:
            cancel.set()
        elif prepared is not None:
            self._discard(prepared)
        return {"ok": True}

    def answer(self, yes: object) -> dict[str, Any]:
        """確認の画面の答え。［入れ替える］（真）のときだけ、書き戻し → 新しい版の起動 → 閉じる、の順に進む。"""
        if not isinstance(yes, bool):
            return _failure("invalid_input", TEXT_BAD_ANSWER)
        with self._lock:
            prepared, self._prepared = self._prepared, None
        if prepared is None:
            return _failure("not_prepared", TEXT_NO_PREPARED)
        if not yes:
            self._discard(prepared)
            return {"ok": True, "cancelled": True}
        problem = self._save_before_close()  # ②の書き戻し（ふつうに閉じるときと同じ処理）。書けなければ入れ替えない
        if problem is not None:
            self._discard(prepared)
            return _failure("update_save_failed", problem)
        try:
            started = bool(self._hooks.start_applier(prepared))
        except Exception:  # noqa: BLE001 - 起動できなければ入れ替えない
            started = False
        if not started:
            self._discard(prepared)
            return _failure("update_not_started", NOT_STARTED)
        self._close_app()  # 保存の流れの「閉じる」と同じ道。②でも閉じるときのダイアログで止まらない
        return {"ok": True, "closing": True}

    def launch_notice(self) -> dict[str, Any]:
        """起動のときの結果を1回だけ返す（2回目からは何も返さない）。「更新できた」の引数のときは、決まった準備の場所の started-ok だけを書く。"""
        with self._lock:
            if self._notice_given:
                return {"ok": True, "notice": None}
            self._notice_given = True
        notice: dict[str, str] | None = None
        if self._started_arg is not None:
            if self._hooks.write_started_ok(self._started_arg):
                notice = {"kind": "done", "text": TEXT_DONE.format(version=__version__)}
        elif self._failed_arg is not None:
            log = _apply.read_failed_log_arg(self._failed_arg)
            if log is not None:
                notice = {"kind": "failed", "text": TEXT_FAILED_NOTICE.format(log=log)}
        return {"ok": True, "notice": notice}

    # ------------------------------------------------------------ 内部

    def _discard(self, prepared: Any) -> None:
        try:
            self._hooks.discard(prepared)
        except Exception:  # noqa: BLE001 - 消せなくても止めない（次の起動で掃除する）
            pass

    def _send(self, event: dict[str, Any]) -> None:
        try:
            self._event(event)
        except Exception:  # noqa: BLE001 - 画面が閉じかけでも止めない
            pass

    def _progress(self, stage: str, done: int, total: int) -> None:
        """進み具合を送る。同じ段の中では 0.2 秒あけ、段が変わったときと取り終えたときはすぐ送る。"""
        now = self._hooks.clock()
        finished = total > 0 and done >= total
        with self._lock:
            if stage == self._last_stage and not finished and now - self._last_sent < PROGRESS_INTERVAL_SECONDS:
                return
            self._last_stage = stage
            self._last_sent = now
        if stage == _prepare.STAGE_DOWNLOADING:
            text = TEXT_DOWNLOADING.format(done=done / _MIB, total=total / _MIB)
        else:
            text = _STAGE_TEXT.get(stage, TEXT_PREPARING)
        self._send({"type": EVENT_PROGRESS, "stage": stage, "text": text, "done": int(done), "total": int(total), "cancellable": True})

    def _run(self, status: UpdateStatus, kind: str, cancel: threading.Event) -> None:
        prepared: Any = None
        try:
            prepared = self._hooks.prepare(status, cancel=cancel, progress=self._progress, kind=kind)
            if cancel.is_set():
                raise UpdateCancelled
        except UpdateCancelled:
            if prepared is not None:
                self._discard(prepared)
            self._finish()
            self._send({"type": EVENT_CANCELLED})
            return
        except UpdateError as exc:
            self._finish()
            self._send({"type": EVENT_FAILED, "message": exc.message})
            return
        except Exception:  # noqa: BLE001 - 想定外の例外でも、画面は決まった文を出して何も入れ替えない
            self._finish()
            self._send({"type": EVENT_FAILED, "message": CONTENT_FAILED})
            return
        version = str(getattr(prepared, "to_version", status.latest))
        tabs, ai_runs = self._counts()
        lines = [TEXT_TABS.format(count=tabs), TEXT_AI_RUNS.format(count=ai_runs), TEXT_REOPEN, *self._notes()]
        with self._lock:
            cancelled = cancel.is_set()  # 確かめた後・覚える前に［やめる］が来た：確認の画面を出さずに捨てる
            if not cancelled:
                self._prepared = prepared
            self._busy = False
            self._cancel = None
        if cancelled:
            self._discard(prepared)
            self._send({"type": EVENT_CANCELLED})
            return
        self._send({"type": EVENT_READY, "version": version, "text": TEXT_CONFIRM.format(version=version), "lines": lines,
                    "tabs": tabs, "ai_runs": ai_runs, "yes": TEXT_YES, "no": TEXT_NO})

    def _finish(self) -> None:
        with self._lock:
            self._busy = False
            self._cancel = None
