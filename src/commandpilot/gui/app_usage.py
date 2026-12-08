"""AI の欄の「使い方の質問」に答える、画面の側の流れ（REQ-99。ADR-0046 決定1・4・5）。節の選び方・部品の呼び方は ``flows/usage_guide.py``（画面を知らない）、ここは「選んで・呼んで・見せる所」。
``gui/app_actions.py`` が、使い方の質問（``usage_question``）と見分けた依頼で呼ぶ。

- **LLM に送るのは、利用者の質問と、guide から選んだ節だけ**。機器の一覧・機器の出力・設定の値は送らない（この関数に、それらを受け取る引数が無い）。送り先・プロファイル・関所は、見分けの部品と同じ（呼ぶ側が渡す）
- guide が見つからない・質問に当たる節が1つも無い：LLM を呼ばず、会話に理由（「書かれていない」）を出す
- 答えは、知らせ ``ai_app_answer``（``kind``：``answer`` か ``not_written``・``text``・``sources``＝もとにした節の題）で画面へ送る。**文字として出す**（画面は textContent だけで入れる。HTML にしない）。
  本文は改行を残し、見えない文字を直す（``ai_view.shown_text``）。もとにした節の題は、部品が返した番号から、コードが引いた
- 部品が使えなかった（送らなかった・上限・失敗・番号が一覧に無い）：理由を会話に出す（答えは出さない）
- **答えの中の文から、操作は作らない**：答えは見分けの部品へ渡さず、会話にも「操作」として出さない（信用しないデータ）
- 作業記録（``Journal``）には、質問に当たった節の数・LLM を呼んだか・結果の種類だけを書く（答えの本文は書かない）。監査ログは、呼ぶ側が操作ごとに書く
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from commandpilot.flows import usage_guide as guide
from commandpilot.gui import ai_view
from commandpilot.llm.gateway import Gateway
from commandpilot.llm.gateway.permission import PermissionSource
from commandpilot.parts.spec import PartPlaces
from commandpilot.tasks.record import TaskRecord

if TYPE_CHECKING:
    from commandpilot.flows.app_action import Journal

STOP_ANSWERED: Final = "app_action_usage_answered"
STOP_NOT_WRITTEN: Final = "app_action_usage_not_written"
STOP_FAILED: Final = "app_action_usage_failed"

EVENT_ANSWER: Final = "ai_app_answer"
KIND_ANSWER: Final = guide.STATUS_ANSWER
KIND_NOT_WRITTEN: Final = guide.STATUS_NOT_WRITTEN

MAX_ANSWER_SHOWN: Final = guide.MAX_ANSWER_CHARS + 10  # 画面に出す答えの長さの上限（部品の上限 1500 文字＋切ったしるし）
MAX_SOURCE_SHOWN: Final = 300


def answer_event(kind: str, text: str, sources: Iterable[str]) -> dict[str, Any]:
    """画面へ送る知らせ。本文は改行を残し、見えない文字を直す。もとにした節の題は ``shown``（1行）。画面は textContent だけで入れる。"""
    return {"type": EVENT_ANSWER, "kind": kind, "text": ai_view.shown_text(text, MAX_ANSWER_SHOWN), "sources": [ai_view.shown(title, MAX_SOURCE_SHOWN) for title in sources]}


def _write(journal: Journal | None, event: str, **fields: Any) -> None:
    if journal is not None:
        journal.write(event, **fields)


def run_usage_question(*, question: str, gateway: Gateway | None, profile_id: str, permission: PermissionSource | None, task: TaskRecord,
                       places: PartPlaces | None, journal: Journal | None, send: Callable[[dict[str, Any]], None],
                       line: Callable[[str, str], None], guide_dirs: Sequence[Path] | None = None, known_secrets: Sequence[str] = ()) -> str:
    """使い方の質問に答える。終わった理由（``STOP_*``）を返す。人に見せる文は ``line``（文, level）で、答えは ``send`` の知らせ（``ai_app_answer``）で出す。
    ``guide_dirs`` は guide の探す場所（省くとパッケージの中 → リポジトリの順。試験が差し替える）。"""
    folder = guide.find_guide_dir(guide_dirs)
    if folder is None:
        line(guide.TEXT_NO_GUIDE, "warning")
        _write(journal, "app_action_usage", sections=0, called=False, result="no_guide")
        return STOP_FAILED
    sections = guide.select_sections(question, guide.load_sections(folder))
    if not sections:  # 質問に当たる節が1つも無い：LLM を呼ばず、書かれていないと答える（推測しない）
        send(answer_event(KIND_NOT_WRITTEN, guide.TEXT_NOT_WRITTEN, ()))
        _write(journal, "app_action_usage", sections=0, called=False, result=guide.STATUS_NOT_WRITTEN)
        return STOP_NOT_WRITTEN
    if gateway is None or permission is None:
        line(guide.TEXT_PART_FAILED, "error")
        _write(journal, "app_action_usage", sections=len(sections), called=False, result="no_gateway")
        return STOP_FAILED
    result = guide.ask_guide(question=question, sections=sections, gateway=gateway, profile_id=profile_id, permission=permission, task=task, places=places,
                             journal=journal, known_secrets=known_secrets)
    if result.status == guide.STATUS_ANSWER:
        send(answer_event(KIND_ANSWER, result.text, result.sources))
        _write(journal, "app_action_usage", sections=len(sections), called=True, result=guide.STATUS_ANSWER, used=list(result.used))
        return STOP_ANSWERED
    if result.status == guide.STATUS_NOT_WRITTEN:
        send(answer_event(KIND_NOT_WRITTEN, guide.TEXT_NOT_WRITTEN, ()))
        _write(journal, "app_action_usage", sections=len(sections), called=True, result=guide.STATUS_NOT_WRITTEN)
        return STOP_NOT_WRITTEN
    line(result.text or guide.TEXT_PART_FAILED, "error")
    _write(journal, "app_action_usage", sections=len(sections), called=True, result="failed")
    return STOP_FAILED


__all__ = [
    "EVENT_ANSWER",
    "STOP_ANSWERED",
    "STOP_FAILED",
    "STOP_NOT_WRITTEN",
    "answer_event",
    "run_usage_question",
]
