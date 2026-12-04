"""AI が自分で案件資料を検索する手順（ADR-0039。REQ-75）。

入口（画面・CLI）が ``RagPlan`` を作って ``run_investigate(rag=...)`` に渡す。部品（依頼の整理・次の一手・報告）が「検索」を返したら、
この手順が PartsPilot-rag（``pilot_call/rag.py``。LLM は使わない）で、その機器のフォルダに結んだ案件だけを検索し、見つけた箇所を
部品の入力（``references``）に入れて同じ部品をやり直す。入れ子の順は「聞く手順（``ai_questions.py``）→ この手順 → 部品」。

決まり（長さ・回数・時間の上限は Claude の判断で、決定者には未確認）：

- 結んでいない案件は検索しない。案件が無い・入口が「使わない」・PartsPilot の CLI が無い・検索の操作が無いときは、部品に検索の口を見せない
- 1つの作業で検索は3回まで。4回目は検索せず、「もう検索できない」ことを渡して進ませる（以後は検索の口を見せない）。報告に「資料で確かめられなかった点」を残す
- 1回の検索は、結んだ案件を結んだ順に回って検索し、案件を順に回って1件ずつ取り、合計8件までを渡す（PartsPilot の点数は案件をまたいで比べられない）
- すでに渡した箇所（同じ案件・同じ中身）・壊れた箇所・長すぎる箇所（8,000 文字を超える）は渡さない。1つの作業で渡すのは合計 24,000 文字・24 件まで
- 見つけた箇所は、その作業で後から呼ぶ部品（依頼の整理・次の一手・報告）の全部に渡す（同じ箇所は1回だけ）
- 案件は、識別子が使える PartsPilot（features に case_id・allowed_cases）なら識別子で検索する（params.case_id と、その機器に結んだ識別子の並び params.allowed_cases の
  両方を渡す）。古い PartsPilot は名前で検索する。結んだ値が識別子か名前かは、一覧（rag-status）で照らして決める（設定の値は書き換えない）
- 誤り（索引が古い・未索引・見つからない・時間切れ・壊れた結果・断られた）は進み具合に出して、その案件の検索は空だったものとして続ける（作業は止めない）

原文で渡すか伏せるか（決定者 2026-11-28）：検索した資料を部品へ渡すたびに、その時点の3つの送り先（依頼の整理・次の一手・報告のそれぞれを、流れと同じ決め方で当てたもの。
REQ-72 の添付の既定と同じ。``flows/attachments/confirm.py`` の ``compute_destinations``）が全部「機密情報を送付可能な LLM」のときだけ原文。1つでも外部が混じれば、
関所の伏せ字に加えて、秘密の印のセル（data-secret）と「［秘密の可能性］」の値を伏せた文を渡す。CLI は常に伏せる。送る前の人の確認は挟まない。

作業記録 ``rag_searched`` には、検索の言葉・理由（書く口が伏せ字をかける）・案件ごとの件数と誤り・渡した箇所の案件・出典・文字数・SHA-256を書く（本文は書かない）。
監査ログ ``rag_documents_found`` は、箇所を部品へ渡す前に書く（書けなければその回の箇所は渡さない）。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from commandpilot.flows import progress as pg
from commandpilot.flows.attachments.payload import Material
from commandpilot.flows.attachments.project import Broken, material_of
from commandpilot.llm.gateway import NotSent, reasons
from commandpilot.parts.rag_search import BLOCK_REFERENCE_PREFIX, RagReference, SearchRequest
from commandpilot.parts.runtime import STOP_NOT_SENT, PartDone, PartHalted
from commandpilot.pilot_call import rag as rag_module
from commandpilot.pilot_call.rag import CaseRow, RagError, RagService
from commandpilot.settings import rag_cases

ENTRANCE_GUI: Final = "gui"
ENTRANCE_CLI: Final = "cli"

MAX_SEARCHES: Final = 3  # 1つの作業で検索する回数
MAX_HITS_PER_SEARCH: Final = 8  # 1回の検索で渡す箇所の数
MAX_HIT_CHARS: Final = 8_000  # 1つの箇所の長さ（超えたら渡さない）
MAX_TOTAL_CHARS: Final = 24_000  # 1つの作業で渡す合計の長さ
MAX_TOTAL_HITS: Final = 24  # 1つの作業で渡す箇所の数
STATUS_TIMEOUT_SECONDS: Final = 10.0  # 作業の始めの rag-status
SEARCH_BUDGET_SECONDS: Final = 60.0  # 1回の検索（案件をまたいで）
WATCH_INTERVAL_SECONDS: Final = 0.2  # 中止の印を見る間隔

SKIPPED_INVALID: Final = "invalid"  # 作業記録 rag_search_skipped の reason：検索が決まりに外れて捨てた
SKIPPED_LIMIT: Final = "limit"  # 同：回数の上限で検索しなかった

UNVERIFIED_PREFIX: Final = "資料で確かめられなかった点："
UNVERIFIED_INVALID: Final = UNVERIFIED_PREFIX + "AI の検索が決まり（数・長さ・文字）に合わず、検索できませんでした"
UNVERIFIED_LIMIT_TEMPLATE: Final = UNVERIFIED_PREFIX + "検索の回数（{limit}回）を超えました。AI が探そうとしたこと：{why}"
UNVERIFIED_TOO_LONG: Final = UNVERIFIED_PREFIX + "資料が LLM の入力に収まりませんでした"
UNVERIFIED_AUDIT: Final = UNVERIFIED_PREFIX + "監査ログに書けなかったため、資料を渡せませんでした"
UNAVAILABLE_TEMPLATE: Final = "資料の検索は使えません：{reason}"
NO_CASES_TEXT: Final = "検索できる案件がありません（{why}）"
STALE_TEXT: Final = "{case}：索引が古い可能性があります（結果は使います）"
SKIPPED_REST_TEXT: Final = "検索の時間（{seconds}秒）を超えたため、残りの案件は検索しませんでした"

# PartsPilot-rag の誤りの符号 → 進み具合に出す理由
ERROR_REASONS: Final[dict[str, str]] = {
    rag_module.CODE_NOT_FOUND: "PartsPilot の CLI が見つかりません",
    rag_module.CODE_NO_RAG: "PartsPilot に案件資料の検索（PartsPilot-rag）の操作がありません",
    rag_module.CODE_TIMEOUT: "時間切れでした",
    rag_module.CODE_TOO_LARGE: "結果が大きすぎました",
    rag_module.CODE_BAD_OUTPUT: "結果を読み取れませんでした",
    rag_module.CODE_INDEX_NOT_FOUND: "未索引です（PartsPilot で索引を作ってください）",
    rag_module.CODE_INPUT_NOT_FOUND: "PartsPilot に見つかりません",
    rag_module.CODE_CONFIG_INVALID: "PartsPilot が依頼を受け付けませんでした",
    rag_module.CODE_INTERNAL: "PartsPilot の中で失敗しました",
    rag_module.CODE_SPAWN_FAILED: "PartsPilot の CLI を起動できませんでした",
    rag_module.CODE_CANCELLED: "取り消されました",
    rag_module.CODE_BAD_INPUT: "検索の言葉か案件が使えません",
    rag_module.CODE_CASE_NOT_ALLOWED: "案件が結んだ案件に入っていないため、PartsPilot が断りました",
    rag_module.CODE_CASE_ID_DUPLICATE: "同じ識別子の案件が複数あります（PartsPilot でフォルダーを写した案件です）",
}
_DROP_CASE_CODES: Final = frozenset({rag_module.CODE_INDEX_NOT_FOUND, rag_module.CODE_INPUT_NOT_FOUND, rag_module.CODE_CASE_ID_DUPLICATE})


@dataclass(frozen=True)
class RagPlan:
    """入口（画面・CLI）が作って、流れへ渡す検索の設定。

    device：依頼した機器の名前。cases：その機器のフォルダに結んだ案件（案件の識別子か名前。結んだ順。設定の値のまま）。service：検索の呼び出し口
    （作業1つに1つ）。is_local：プロファイルの id が今「機密情報を送付可能な LLM」として効いているか（呼ぶたびに読み直す口。``make_local_check``）。
    None なら常に伏せる（CLI）。entrance：gui か cli。
    """

    device: str
    cases: tuple[str, ...]
    service: RagService
    is_local: Callable[[str], bool] | None = None
    entrance: str = ENTRANCE_GUI


def make_local_check(load: Callable[[], object | None]) -> Callable[[str], bool]:
    """画面用：プロファイルが今「機密情報を送付可能な LLM」として効いているかを、呼ぶたびに保護された設定（``Effective``）を読み直して答える口を作る。

    load は ``Effective`` を読み直す口。読めない・例外のときは偽（伏せる側）。
    """

    def is_local(profile_id: str) -> bool:
        try:
            effective = load()
            return effective is not None and effective.llm_local(profile_id) is True  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - 読めないときは伏せる側
            return False

    return is_local


@dataclass(frozen=True)
class _Bound:
    """使える結んだ案件1つ。name は表示と箇所の印、case_id は識別子で検索するときの識別子（名前で検索するときは None）。"""

    name: str
    case_id: str | None


@dataclass
class _Found:
    """検索で見つけて部品へ渡した箇所1つ（メモリの中だけ。本文は作業記録・監査ログに書かない）。"""

    material: Material
    raw_ok: bool  # 見つけた時点で原文にしてよかったか（あとから原文に変わることは無い）

    @property
    def chars(self) -> int:
        return len(self.material.raw_text)


@dataclass
class RagSearcher:
    """1つの作業の、検索の帳面と手順。流れが作業1つにつき1つ持つ（plan が None なら、何もせず検索の口を見せない）。"""

    plan: RagPlan | None
    mask: Callable[[str], str]
    record: Callable[..., None]  # (event, **fields)。流れの作業記録の書き口（伏せ字をかけて書く）
    notify: Callable[[pg.Progress], None]
    check_stop: Callable[[], None]  # 中止なら例外を出す
    stop_requested: Callable[[], bool]
    audit: Any  # AuditLog（record(kind, task_id=, **fields)）。書けなければ箇所を渡さない
    task_id: str
    raw_now: Callable[[], bool]  # 今の3つの送り先が全部「機密情報を送付可能な LLM」か（流れが決める。呼ぶたびに数え直す）
    clock: Callable[[], float] = time.monotonic
    started: bool = False
    available: bool = False  # 検索の口を見せられるか
    closed: bool = False  # もう検索の口を見せない印（回数の上限・入力に収まらなかった）
    dropped: bool = False  # 入力に収まらなかったので、資料を外した
    searches: int = 0
    bound: list[_Bound] = field(default_factory=list)
    allowed_ids: tuple[str, ...] = ()  # allowed_cases に渡す、その機器のフォルダに結んだ識別子の並び（識別子で検索するときだけ）
    use_ids: bool = False
    found: list[_Found] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)
    unverified: list[str] = field(default_factory=list)  # 資料で確かめられなかった点（報告に入れる文。頭に「資料で確かめられなかった点：」が付いている）

    # ---- 始めの確かめ ----

    def start(self) -> None:
        """作業の始めに1回：検索の口を見せられるかを確かめる（結んだ案件・PartsPilot の CLI と操作・案件の一覧）。"""
        if self.started:
            return
        self.started = True
        plan = self.plan
        if plan is None or not plan.cases:
            return
        service = plan.service
        try:
            self.use_ids = service.supports_case_id()
        except RagError as exc:
            reason = ERROR_REASONS.get(exc.code, "案件資料の検索を使えません")
            self._say(UNAVAILABLE_TEMPLATE.format(reason=reason), kind="unavailable", unverified=True, code=exc.code)
            return
        self.check_stop()
        try:
            listing = service.cases(STATUS_TIMEOUT_SECONDS)
        except RagError as exc:
            self.check_stop()
            self._say(
                UNAVAILABLE_TEMPLATE.format(reason="案件の一覧を読めませんでした（" + ERROR_REASONS.get(exc.code, "失敗しました") + "）"),
                kind="unavailable", code=exc.code,
            )
            return
        self._resolve(plan.cases, listing.rows)
        if not self.bound:
            self._say(NO_CASES_TEXT.format(why="結んだ案件が使えません"), kind="no_cases")
            return
        self.available = True
        self.record("rag_ready", cases=[item.name for item in self.bound], by_id=self.use_ids)

    def _resolve(self, wanted: Sequence[str], rows: Sequence[CaseRow]) -> None:
        """結んだ値（識別子か名前）を、一覧の案件に照らして、使える案件にする。使えないものは理由を出して外す（設定の値は書き換えない）。"""
        by_id = {row.case_id: row for row in rows if row.case_id is not None}
        rag_cases.remember_case_names({key: row.name for key, row in by_id.items()})  # 確認の画面の文に名前も出すため
        by_name = {row.name: row for row in rows}
        resolved_ids: list[str] = []
        for value in wanted:
            row = by_id.get(value) if rag_module.valid_case_id(value) else None
            if row is None:
                row = by_name.get(value)
            if row is None:
                self._say(f"{value}：PartsPilot の案件の一覧に見つかりません（結んだ案件は使いません）", kind="case_missing")
                continue
            if self.use_ids:
                if row.duplicate_id:
                    self._say(f"{row.name}：同じ識別子の案件が複数あるため使いません（PartsPilot で識別子を作り直してください）", kind="case_duplicate")
                    continue
                if row.case_id is None:
                    self._say(f"{row.name}：識別子がまだありません（PartsPilot で索引を作ってください）", kind="case_no_id")
                    continue
                if row.case_id not in resolved_ids:
                    resolved_ids.append(row.case_id)  # allowed_cases には、結んだ識別子の全部を入れる（未索引でも結んだ案件）
            if not row.indexed:
                self._say(f"{row.name}：未索引のため使いません（PartsPilot で索引を作ってください）", kind="case_unindexed")
                continue
            if any(item.name == row.name for item in self.bound):
                continue
            self.bound.append(_Bound(row.name, row.case_id if self.use_ids else None))
        self.allowed_ids = tuple(resolved_ids)

    # ---- 部品に見せるもの ----

    @property
    def can_search(self) -> bool:
        return self.available and not self.closed

    def references(self) -> tuple[RagReference, ...]:
        """部品の入力に入れる、見つけた箇所（作った時点の送り先で、原文か伏せた文かを決める）。"""
        if self.dropped or not self.found:
            return ()
        raw_now = self.raw_now()
        items: list[RagReference] = []
        for item in self.found:
            raw = raw_now and item.raw_ok
            items.append(RagReference(name=item.material.name, text=item.material.sent_text(raw), raw=raw))
        return tuple(items)

    # ---- 部品を呼んで、検索されたら検索してやり直す ----

    def run(self, phase: str, call: Callable[[tuple[RagReference, ...], bool], PartDone | PartHalted]) -> PartDone | PartHalted:
        """部品を呼び、検索を頼まれたら検索してやり直す。部品の結果を返す（検索の欄が残った答えは返さない）。"""
        self.start()
        while True:
            result = self._invoke(call, self.can_search)
            if isinstance(result, PartHalted):
                return result
            output: Any = result.output
            search = getattr(output, "search", None)
            discarded = bool(getattr(output, "search_discarded", False))
            if search is None and not discarded:
                return result  # 検索せずに進む
            if discarded:  # 決まりに外れて捨てた。この回は数えず、検索の口を見せずにやり直す（欄の無い型なので、また検索することは無い）
                self.record("rag_search_skipped", phase=phase, reason=SKIPPED_INVALID)
                self._add_unverified(UNVERIFIED_INVALID)
                return self._invoke(call, False)
            assert isinstance(search, SearchRequest)
            if self.searches >= MAX_SEARCHES:  # 4回目の検索：検索せず、以後は検索の口を見せない
                self.record("rag_search_skipped", phase=phase, reason=SKIPPED_LIMIT, why=search.why, limit=MAX_SEARCHES)
                self._add_unverified(UNVERIFIED_LIMIT_TEMPLATE.format(limit=MAX_SEARCHES, why=self.mask(search.why)))
                self.closed = True
                return self._invoke(call, False)
            self.searches += 1
            self._search(phase, search)
            # 見つけた箇所を足して、同じ部品をやり直す

    def _invoke(self, call: Callable[[tuple[RagReference, ...], bool], PartDone | PartHalted], can_search: bool) -> PartDone | PartHalted:
        """部品を1回呼ぶ。資料を載せたら入力に収まらなかったとき（関所が「長すぎる」で送らなかった）は、資料を外して1回だけやり直す。"""
        refs = self.references()
        result = call(refs, can_search)
        if refs and _is_too_long(result):
            self.dropped = True
            self.closed = True
            self.record("rag_references_dropped", reason="too_long")
            self._add_unverified(UNVERIFIED_TOO_LONG)
            self._note("資料が LLM の入力に収まらなかったため、資料を外して続けます", kind="dropped")
            return call((), False)
        return result

    # ---- 1回の検索 ----

    def _search(self, phase: str, request: SearchRequest) -> None:
        plan = self.plan
        assert plan is not None
        started = self.clock()
        outcomes: list[dict[str, Any]] = []
        per_case: list[list[Material]] = []
        for bound in list(self.bound):
            self.check_stop()
            if self.clock() - started >= SEARCH_BUDGET_SECONDS:
                self._note(SKIPPED_REST_TEXT.format(seconds=int(SEARCH_BUDGET_SECONDS)), kind="budget")
                outcomes.append({"case": bound.name, "error": "skipped"})
                continue
            try:
                result = self._query(plan.service, bound, request.texts)
            except RagError as exc:
                self.check_stop()
                reason = ERROR_REASONS.get(exc.code, "失敗しました")
                outcomes.append({"case": bound.name, "error": exc.code})
                self._say(f"{bound.name}：検索の結果が空でした（{reason}）", kind="error", unverified=True, code=exc.code)
                if exc.code in _DROP_CASE_CODES:
                    self.bound = [item for item in self.bound if item.name != bound.name]  # この作業では、もう使わない
                continue
            self.check_stop()
            if result.review:
                self._note(STALE_TEXT.format(case=bound.name), kind="stale")
            materials: list[Material] = []
            broken = 0
            for hit in result.hits:
                made = material_of(hit)
                if isinstance(made, Broken) or max(len(made.raw_text), len(made.masked_text)) > MAX_HIT_CHARS or made.key in self.seen:
                    broken += int(isinstance(made, Broken) or max(len(made.raw_text), len(made.masked_text)) > MAX_HIT_CHARS)
                    continue
                materials.append(made)
            outcomes.append({"case": bound.name, "hits": len(result.hits), "usable": len(materials), "broken_or_long": broken, "stale": result.review})
            per_case.append(materials)
        chosen = self._choose(per_case)
        self._give(phase, request, chosen, outcomes)

    def _query(self, service: RagService, bound: _Bound, terms: Sequence[str]) -> rag_module.QueryResult:
        """案件1つを検索する。待っている間は、中止の印を 0.2 秒ごとに見て、立ったら子プロセスを止める。"""
        done = threading.Event()

        def watch() -> None:
            while not done.wait(WATCH_INTERVAL_SECONDS):
                if self.stop_requested():
                    service.cancel()
                    return

        watcher = threading.Thread(target=watch, name="rag-stop-watch", daemon=True)
        watcher.start()
        try:
            if bound.case_id is not None:
                return service.query(bound.name, terms, case_id=bound.case_id, allowed_cases=self.allowed_ids)
            return service.query(bound.name, terms)
        finally:
            done.set()
            watcher.join(timeout=1.0)

    def _choose(self, per_case: Sequence[Sequence[Material]]) -> list[Material]:
        """案件を順に回って1件ずつ取り、合計8件（残りの数・文字数の範囲で）にする。"""
        room = MAX_TOTAL_HITS - len(self.found)
        chars = MAX_TOTAL_CHARS - sum(item.chars for item in self.found)
        limit = min(MAX_HITS_PER_SEARCH, room)
        chosen: list[Material] = []
        queues = [list(items) for items in per_case]
        index = 0
        while len(chosen) < limit and any(queues):
            queue = queues[index % len(queues)]
            index += 1
            while queue:
                candidate = queue.pop(0)
                if candidate.key in {item.key for item in chosen}:
                    continue
                size = len(candidate.raw_text)
                if size > chars:
                    continue  # この箇所は合計の長さに入らない。次の箇所を見る
                chars -= size
                chosen.append(candidate)
                break
        return chosen

    def _give(self, phase: str, request: SearchRequest, chosen: Sequence[Material], outcomes: Sequence[dict[str, Any]]) -> None:
        """選んだ箇所を、監査ログに書いてから、部品へ渡す箇所に足す（書けなければ渡さない）。作業記録と進み具合に残す。"""
        raw_now = self.raw_now() if chosen else False
        given: list[Material] = list(chosen)
        if chosen and not self._audit(phase, request, chosen, raw_now):
            self._add_unverified(UNVERIFIED_AUDIT)
            self.record("rag_blocked", phase=phase, reason="audit_unwritable")
            given = []
        for material in given:
            self.found.append(_Found(material, raw_now))
            self.seen.add(material.key)
        documents = [
            {"case": item.case, "source": item.source, "chars": len(item.raw_text if raw_now else item.masked_text),
             "sha256": item.sha256, "secret_cells": item.secret_cells}
            for item in given
        ]
        self.record(
            "rag_searched", phase=phase, number=self.searches, terms=list(request.texts), why=request.why, cases=list(outcomes),
            mode="raw" if raw_now else "masked", count=len(given), documents=documents,
        )
        self.notify(
            pg.RagProgress(
                pg.RAG_SEARCHED, terms=self.mask(request.why), count=len(given), sources=tuple(self.mask(item.name) for item in given)
            )
        )

    def _audit(self, phase: str, request: SearchRequest, chosen: Sequence[Material], raw: bool) -> bool:
        try:
            if self.audit is None:
                return False
            self.audit.record(
                "rag_documents_found", task_id=self.task_id, phase=phase, number=self.searches,
                terms=[self.mask(text) for text in request.texts], cases=sorted({item.case for item in chosen}),
                mode="raw" if raw else "masked",
                documents=[
                    {"case": item.case, "source": item.source, "chars": len(item.raw_text if raw else item.masked_text),
                     "sha256": item.sha256, "secret_cells": item.secret_cells}
                    for item in chosen
                ],
            )
            return True
        except Exception:  # noqa: BLE001 - 監査ログに書けないときは、箇所を渡さない
            return False

    # ---- 知らせ ----

    def _add_unverified(self, text: str) -> None:
        if text not in self.unverified:
            self.unverified.append(text)

    def _note(self, text: str, *, kind: str = "note") -> None:
        shown = self.mask(text)
        self.record("rag_note", kind=kind, text=text)
        self.notify(pg.RagProgress(pg.RAG_NOTE, text=shown))

    def _say(self, text: str, *, kind: str, unverified: bool = False, code: str = "") -> None:
        """進み具合に1行出し、作業記録に残す。unverified が真なら、報告の「資料で確かめられなかった点」にも足す。"""
        self._note(text, kind=kind)
        if unverified:
            self._add_unverified(UNVERIFIED_PREFIX + text)


def _is_too_long(result: PartDone | PartHalted) -> bool:
    """関所が「長すぎる」で送らなかった結果か。"""
    if not isinstance(result, PartHalted) or result.reason != STOP_NOT_SENT:
        return False
    sent = result.result
    return isinstance(sent, NotSent) and sent.reason == reasons.TOO_LONG


__all__ = [
    "BLOCK_REFERENCE_PREFIX",
    "ENTRANCE_CLI",
    "ENTRANCE_GUI",
    "ERROR_REASONS",
    "MAX_HITS_PER_SEARCH",
    "MAX_SEARCHES",
    "MAX_TOTAL_CHARS",
    "MAX_TOTAL_HITS",
    "RagPlan",
    "RagSearcher",
    "UNVERIFIED_PREFIX",
    "make_local_check",
]
