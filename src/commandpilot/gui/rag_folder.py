"""フォルダの設定の窓の「RAG で検索する案件」が使う、PartsPilot-rag の2つの操作（REQ-75。ADR-0039 決定3）。

- ``cases``：案件の一覧（``rag-status``。時間の上限は呼び出し口の 30 秒）。窓を開いたとき裏で読む。索引が古い・未索引・読めない資料があるの印つき。
  PC の中だけで動き、LLM は使わない。名前が使えない案件は除く（除いた数を返す）
- ``index``：「索引を更新」（``rag-index``。REQ-74 の呼び出しを使い直す）。渡せる案件は、最後に読んだ一覧にある名前だけ（画面から来た文字を、そのまま PartsPilot へ渡さない）

どちらも、窓に1つの呼び出し口（``pilot_call/rag.py``）を使い、同時には1つだけ動かす。誤りは符号から作った文で返す（``flows/attachments/texts.py``）。
タブ・AI の作業とは関係しない（機器のフォルダの設定の窓から呼ぶ）。
"""

from __future__ import annotations

import threading
from typing import Any, Final

from commandpilot.flows.attachments import texts as attach_texts
from commandpilot.gui import ai_view
from commandpilot.gui.ai_asker import failure
from commandpilot.pilot_call import rag as rag_mod
from commandpilot.settings import rag_cases

CODE_BUSY: Final = "busy"  # ほかの案件資料の操作が動いている
CODE_UNKNOWN_CASE: Final = "unknown_case"  # 最後に読んだ一覧に無い名前
DUPLICATE_REASON: Final = "同じ識別子の案件が複数あるため結べません（PartsPilot でフォルダーを写した案件です。写した方の識別子を作り直してください）"
NO_ID_REASON: Final = "識別子がまだ無いため結べません（PartsPilot で索引を作ってください）"


class RagFolderOps:
    """窓に1つ。案件の一覧を読む・索引を更新する。呼び出しは別のスレッドから来るので、ロックで1つだけ動かす。"""

    def __init__(self, service: Any) -> None:
        self._rag = service
        self._lock = threading.Lock()
        self._known: frozenset[str] = frozenset()

    @staticmethod
    def _row(row: rag_mod.CaseRow, by_id: bool) -> dict[str, Any]:
        """一覧の1行。value は保存する値（識別子で結ぶ PartsPilot なら case_id、古い PartsPilot なら名前）。結べない案件は bindable が偽で、reason に理由を持つ
        （識別子で結ぶ PartsPilot で、同じ識別子の案件が複数ある・識別子がまだ無い）。"""
        reason = ""
        if by_id and row.duplicate_id:
            reason = DUPLICATE_REASON
        elif by_id and row.case_id is None:
            reason = NO_ID_REASON
        value = row.case_id if by_id and not reason and row.case_id is not None else row.name
        return {
            "name": ai_view.shown(row.name), "value": value, "case_id": row.case_id, "bindable": reason == "", "reason": reason,
            "indexed": row.indexed, "stale": row.stale, "unreadable": row.unreadable,
        }

    def _call(self, call: Any) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            return failure(CODE_BUSY, attach_texts.rag_text(CODE_BUSY))
        try:
            return call()
        except rag_mod.RagError as exc:
            return failure(exc.code, ai_view.shown(attach_texts.rag_text(exc.code)), rag_code=exc.code)
        finally:
            self._lock.release()

    def cases(self) -> dict[str, Any]:
        """案件の一覧。読めなければ、理由の文と符号（``rag_code``）を返す。"""

        def call() -> dict[str, Any]:
            by_id = bool(self._rag.supports_case_id())  # 識別子（case_id・allowed_cases）で結べる PartsPilot か。古い PartsPilot は名前で結ぶ
            listed = self._rag.cases()
            self._known = frozenset(row.name for row in listed.rows)
            rag_cases.remember_case_names({row.case_id: row.name for row in listed.rows if row.case_id})  # 確認の画面に、識別子だけでなく名前も出すため（メモリの中だけ）
            notice = attach_texts.SKIPPED_CASES_TEMPLATE.format(count=listed.skipped) if listed.skipped else ""
            return {
                "ok": True, "by_id": by_id, "cases": [self._row(row, by_id) for row in listed.rows], "skipped": listed.skipped, "notice": notice,
            }

        return self._call(call)

    def index(self, case: object) -> dict[str, Any]:
        """「この案件の索引を更新」。案件は、最後に読んだ一覧にある名前だけ。PartsPilot の設定・索引の中身は、こちらからは書き換えない。"""
        if not isinstance(case, str) or case not in self._known:
            return failure(CODE_UNKNOWN_CASE, attach_texts.rag_text(CODE_UNKNOWN_CASE))

        def call() -> dict[str, Any]:
            result = self._rag.index(case)
            return {"ok": True, "review": result.review, "notice": attach_texts.INDEX_REVIEW_NOTICE if result.review else ""}

        return self._call(call)

    def cancel(self) -> None:
        """動いている操作を止める（窓を閉じるとき）。"""
        self._rag.cancel()


__all__ = ["CODE_BUSY", "CODE_UNKNOWN_CASE", "DUPLICATE_REASON", "NO_ID_REASON", "RagFolderOps"]
