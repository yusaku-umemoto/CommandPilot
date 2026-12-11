"""設定の覚え方（REQ-33）の、画面の口の中身。`bridge.Api` の9つの口（storage_*）がここを呼ぶ。

画面は要求を作って結果を描くだけにして、処理は core（safety/storage/）に任せる。

- ``view``：今のモード・状態・ファイルの場所・書き戻していないか（合言葉・秘密は返さない）
- ``unlock``：合言葉で②の前回のファイルを読む。違う・壊れている・書き換えられているときは、何も読まずに理由を返す
- ``start_empty``：初期状態で始める（書き戻し先は無い）
- ``create_file``：前回のファイルが無いとき・書き戻し先が無いときに、新しくファイルを作る（書き出しと同じ欄）
- ``mode_plan`` / ``mode_apply``：モードの切り替え。計画の札は1回だけ使える。①から②③へは消すかを聞く。②③から①へは取り込みと同じ確認の窓を通る
- ``retry``：書き戻せなかったものをもう一度書く
- ``open_folder``：ファイルの場所を開く
- ``close``：閉じるときの知らせの「閉じる」。窓を閉じる

合言葉は、受け取ったら使うだけで、返り値・知らせ・誤りの文に入れない。モードを変えられるのは画面と TTY の CLI だけ。監査ログの入口は画面（gui）。
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from commandpilot.gui.config_transfer import MAX_PASSPHRASE_INPUT, ConfigTransfer, parse_file_spec
from commandpilot.safety.storage import switch
from commandpilot.safety.storage.session import (
    S_NEEDS_PASSPHRASE,
    CloseReport,
    FileSpec,
    Outcome,
    StorageSession,
)
from commandpilot.settings.config import STORAGE_FILE, STORAGE_PERSISTENT
from commandpilot.settings.transfer import bundle as bundles

FolderOpener = Callable[[Path], None]

MEMORY_HINT: Final = "「指定したファイルに保存」と「保存しない」では、ローカルの設定フォルダに機器一覧・認証情報・登録コマンド・SSH ホストキーを保存しません。機器のパスワードも OS の認証情報ストアに保存しません。"


def _failure(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "code": code, "message": message, **extra}


@dataclass
class _Plan:
    token: str
    after: str


class StorageControl:
    def __init__(self, session: StorageSession, transfer: ConfigTransfer, *, event: Callable[[dict[str, Any]], None],
                 folder_opener: FolderOpener, window_closer: Callable[[], None] | None = None,
                before_close: Callable[[], None] | None = None) -> None:
        self._session = session
        self._transfer = transfer
        self._event = event
        self._folder_opener = folder_opener
        self._window_closer = window_closer
        self._before_close = before_close  # 窓を閉じる前の後始末（Mac の destroy は「閉じる前」の知らせを通らないので、ここで済ませる）
        self._lock = threading.Lock()
        self._plan: _Plan | None = None
        self._close_allowed = False
        session.on_change = self._on_session_change

    @property
    def session(self) -> StorageSession:
        return self._session

    def _on_session_change(self) -> None:
        self._event({"type": "storage_state", "storage": self.state()})

    # ---------------------------------------------------------------- 見る
    def state(self) -> dict[str, Any]:
        """起動の情報・知らせに入れる、覚え方の状態。"""
        view = self._session.view()
        view["hint"] = MEMORY_HINT if self._session.in_memory else ""
        view["password_advice"] = switch.PASSWORD_ADVICE  # ファイルを作る窓に出す、パスワードを入れるかの案内（文だけ）
        return view

    def view(self) -> dict[str, Any]:
        return {"ok": True, **self.state()}

    # ---------------------------------------------------------------- ②の起動
    def unlock(self, passphrase: object) -> dict[str, Any]:
        if not isinstance(passphrase, str) or len(passphrase) > MAX_PASSPHRASE_INPUT:
            return _failure("invalid_input", "内部エラー：パラメーターが不正です（passphrase）", **self.state())
        try:
            outcome = self._session.unlock(passphrase or None)
        finally:
            del passphrase
        return self._outcome(outcome)

    def start_empty(self) -> dict[str, Any]:
        return self._outcome(self._session.start_empty())

    def create_file(self, request: object) -> dict[str, Any]:
        spec, error = parse_file_spec(request, self._transfer.check_save_target)  # 保存先の確かめは書き出しと同じ
        if error is not None or spec is None:
            return error or _failure("invalid_input", "入力内容を読み取れません")
        try:
            outcome = self._session.create_file(spec)
        finally:
            spec = None
        return self._outcome(outcome)

    def retry(self) -> dict[str, Any]:
        return self._outcome(self._session.retry())

    def _outcome(self, outcome: Outcome) -> dict[str, Any]:
        if outcome.ok:
            return {"ok": True, **self.state()}
        state = self.state()
        state.pop("error", None)
        return _failure(outcome.code, outcome.message, **state)

    # ---------------------------------------------------------------- モードの切り替え
    def mode_plan(self, after: object) -> dict[str, Any]:
        try:
            plan = switch.plan_switch(self._session, after, store=self._session.os_store)
        except switch.SwitchError as exc:
            return _failure(exc.code, exc.message)
        token = secrets.token_urlsafe(16)
        with self._lock:
            self._plan = _Plan(token, plan.after)
        return {"ok": True, "token": token, "plan": plan.as_dict(), "kinds": list(bundles.ALL_KINDS),
                "kind_labels": dict(bundles.KIND_LABELS)}

    def mode_apply(self, request: object) -> dict[str, Any]:
        """確かめた切り替えを行う。``request`` は ``{token, remove_local, confirm_forget, <ファイルの欄>}``。②③から①へは、
        1回目が、足す・変わる・消えるものの中身（``restore_preview: true``）だけを返す（何も書かない）。人が「戻す」を押した2回目（``restore_token``）で、
        確認が要るとき（保護された設定が変わる・ホスト鍵の記録を足す）は確認の中身（``confirm: true``）を返し、確認の窓で押した3回目
        （``restore_token`` と ``confirmed: true``）でだけ戻す。確認が要らないときは、2回目で戻す。"""
        if not isinstance(request, dict):
            return _failure("invalid_input", "入力内容を読み取れません")
        restore_token = request.get("restore_token")
        if restore_token is not None:
            return self._restore_finish(restore_token, request.get("confirmed"))
        token = request.get("token")
        with self._lock:
            plan = self._plan
        if not isinstance(token, str) or plan is None or not secrets.compare_digest(plan.token.encode(), token.encode()):
            return _failure("plan_invalid", "モード変更の計画が見つかりません。もう一度、［モードを変更］からやり直してください")
        before, after = self._session.mode, plan.after
        if before == after:
            return _failure("same_mode", "すでにそのモードです")
        if after == STORAGE_PERSISTENT:
            return self._restore_start(plan)
        spec: FileSpec | None = None
        if after == STORAGE_FILE:
            spec, error = parse_file_spec(request, self._transfer.check_save_target)
            if error is not None:
                return error
        remove_local = request.get("remove_local")
        if before == STORAGE_PERSISTENT and not isinstance(remove_local, bool):
            return _failure("invalid_input", "ローカルの設定を削除するか、残すかを選択してください")
        if before == STORAGE_FILE and request.get("confirm_forget") is not True:
            return _failure("forget_unconfirmed", "終了すると現在の設定は破棄されます。確認したうえで、もう一度押してください")
        with self._lock:
            self._plan = None  # 札は1回だけ。ここから先は、成功しても失敗しても使い切る
        try:
            if before == STORAGE_PERSISTENT:
                result = switch.switch_from_persistent(self._session, after, spec=spec, remove_local=remove_local is True,
                                                       in_process=True, store=self._session.os_store)
            else:
                result = switch.switch_between_memory_modes(self._session, after, spec=spec)
        except switch.SwitchError as exc:
            return _failure(exc.code, exc.message, changed=exc.changed, **self.state())
        finally:
            spec = None
        return {"ok": True, "applied": True, "result": result.as_dict(), **self.state()}

    def _restore_start(self, plan: _Plan) -> dict[str, Any]:
        started = self._transfer.restore_start()
        if not started.get("ok"):
            return started
        with self._lock:
            self._plan = None
        # 手元を置き換える前に、足す・変わる・消えるものを必ず見せる（メモリが空のとき、残しておいた手元の設定が消えることも、ここで分かる）。
        # 画面は、人が「戻す」を押したあとに、restore_token で2回目を呼ぶ（確認が要るときは、その返り値が確認の中身）
        return {"ok": True, "applied": False, "restore_preview": True, "restore_token": started["token"],
                "needs_confirm": started["needs_confirm"], "preview": started["preview"], "kind_labels": dict(bundles.KIND_LABELS),
                "after": plan.after}

    def _restore_finish(self, token: object, confirmed: object) -> dict[str, Any]:
        applied = self._transfer.restore_apply(token, confirmed)
        if applied.get("ok") and applied.get("applied"):
            return {**applied, **self.state()}
        if applied.get("confirm"):
            return {**applied, "restore_token": applied["token"]}
        return applied

    # ---------------------------------------------------------------- 閉じる
    def on_closing(self) -> bool:
        """窓を閉じようとしたとき。真なら閉じてよい。②は1回目に最新の中身を書き出して知らせ（閉じるのを止める）、「閉じる」を押したあとに閉じる。"""
        with self._lock:
            if self._close_allowed:
                return True
        report = self._session.closing()
        if report is None:
            return True
        self._event({"type": "storage_closing", "report": report.as_dict(), "storage": self.state()})
        return False

    def close_report(self) -> CloseReport | None:
        return self._session.closing()

    def close(self) -> dict[str, Any]:
        """閉じるときの知らせの「閉じる」。もう止めずに、窓を閉じる。"""
        with self._lock:
            self._close_allowed = True
        closer, cleanup = self._window_closer, self._before_close

        def finish() -> None:
            if cleanup is not None:
                try:
                    cleanup()  # 端末を閉じる・端末ログの最後を書く・画面への知らせを止める（何度呼んでもよい）
                except Exception:  # noqa: BLE001 - 後始末の失敗で、窓を閉じられなくしない
                    pass
            if closer is not None:
                closer()

        if closer is not None or cleanup is not None:
            threading.Thread(target=finish, daemon=True).start()
        return {"ok": True}

    def open_folder(self) -> dict[str, Any]:
        """ファイルの場所（フォルダ）を開く。"""
        session = self._session
        place = session.target.file.parent if session.target is not None else (Path(session.last_file).parent if session.last_file else None)
        if place is None:
            return _failure("not_found", "開けるフォルダがありません")
        try:
            self._folder_opener(place)
        except OSError as exc:
            return _failure("open_error", str(exc))
        return {"ok": True, "folder": str(place)}

    @property
    def waiting_passphrase(self) -> bool:
        return self._session.state == S_NEEDS_PASSPHRASE
