"""PartsPilot-rag（案件資料の検索）の呼び出し（ADR-0037 決定8。REQ-74）。

PartsPilot の CLI（``<CLI> pilot-call <操作> --request <ファイル>``。依頼は ``pilot.call-request`` の版 1）で、案件フォルダーを
PC の中で検索する。使う操作は ``rag-status``（案件の一覧）・``rag-query``（検索）・``rag-index``（索引の更新）の3つ。LLM は使わない（``llm`` は ``off``）。

- CLI の場所は、音声入力と同じ設定（``comfort.voice_partspilot_cli``）から ``peer.find_peer`` で探す。``capabilities`` に3つの操作が全部無ければ使えない
- 子プロセスは、シェルを使わず、標準入力を開いたままにして起こす（閉じることが「止めて」の合図）。標準出力は別のスレッドで上限まで読み、
  超えたら止める。時間の上限は、一覧・検索 30 秒、索引の更新 120 秒。時間切れ・中止では、標準入力を閉じて 5 秒待ち、終わらなければ子のまとめを終わらせる
- 終わりの判定：終了コード 0＝ok・1＝review・2＝error の行の ``code``。``accepted`` の行の相関 ID が合うこと、最後の行が ``result`` か ``error`` であること、
  ``result`` の outcome が終了コードと合うことを確かめる。``result.json`` は、自分が作った出力のフォルダの中のものだけを読む（子が書いたパスは使わない。
  シンボリックリンクは断る）。一時フォルダは、成功しても失敗しても必ず消す
- 結果は信用しないデータ：出典の欄は 240 文字までで制御文字を除く。出典の分からない行・``secret_cells`` が文字の並びでない行は、壊れた結果にする
- 誤り（``RagError``）は種類の符号だけを持つ。画面・CLI に出す文は、``flows/attachments/texts.py`` で符号から作る
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from commandpilot.pilot_call import peer
from commandpilot.settings.rag_cases import valid_case_name  # 案件の名前の確かめは1か所（settings/rag_cases.py。REQ-75）

PRODUCT: Final = "PartsPilot"
CALLER_PRODUCT: Final = "CommandPilot"
OPERATIONS: Final = ("rag-status", "rag-query", "rag-index")
OP_STATUS, OP_QUERY, OP_INDEX = OPERATIONS

# 上限（REQ-74 の「Claude の判断」）
LIST_TIMEOUT_SECONDS: Final = 30.0
INDEX_TIMEOUT_SECONDS: Final = 120.0
STOP_WAIT_SECONDS: Final = 5.0
MAX_STDOUT_BYTES: Final = 1024 * 1024  # 標準出力の合計 1 MiB
MAX_LINE_BYTES: Final = 1024 * 1024  # 1行も 1 MiB まで
MAX_RESULT_BYTES: Final = 4 * 1024 * 1024  # result.json
MAX_DISPLAY_CHARS: Final = 200_000  # 1つの箇所の表示の文
MAX_CASES: Final = 500
MAX_HITS: Final = 8
MAX_TERMS: Final = 5
MAX_TERMS_CHARS: Final = 500
MAX_SOURCE_FIELD: Final = 240
MAX_SECRET_CELLS: Final = 2000  # 1つの箇所の secret_cells の数。超える結果は壊れたものとして断る（切り捨てると伏せ漏れになる）
MAX_SECRET_CELL_CHARS: Final = 240  # secret_cells の1つの長さ

# 誤りの符号
CODE_NOT_FOUND: Final = "not_found"  # PartsPilot の CLI が見つからない
CODE_NO_RAG: Final = "no_rag"  # capabilities に案件資料の検索（3つの操作）が無い
CODE_TIMEOUT: Final = "timeout"
CODE_TOO_LARGE: Final = "too_large"
CODE_BAD_OUTPUT: Final = "bad_output"
CODE_INDEX_NOT_FOUND: Final = "index_not_found"
CODE_INPUT_NOT_FOUND: Final = "input_not_found"
CODE_CONFIG_INVALID: Final = "config_invalid"
CODE_INTERNAL: Final = "internal_error"
CODE_SPAWN_FAILED: Final = "spawn_failed"
CODE_CANCELLED: Final = "cancelled"
CODE_BAD_INPUT: Final = "bad_input"  # 案件の名前・検索語が使えない（こちらで断る。子は起こさない）
CODE_CASE_NOT_ALLOWED: Final = "case_not_allowed"  # REQ-75：案件が allowed_cases に無い（PartsPilot-rag 0.2.7〜）
CODE_CASE_ID_DUPLICATE: Final = "case_id_duplicate"  # REQ-75：その識別子を持つ案件が2つ以上ある（フォルダーを写した）
ERROR_CODES: Final = (
    CODE_NOT_FOUND, CODE_NO_RAG, CODE_TIMEOUT, CODE_TOO_LARGE, CODE_BAD_OUTPUT, CODE_INDEX_NOT_FOUND, CODE_INPUT_NOT_FOUND,
    CODE_CONFIG_INVALID, CODE_INTERNAL, CODE_SPAWN_FAILED, CODE_CANCELLED, CODE_BAD_INPUT, CODE_CASE_NOT_ALLOWED, CODE_CASE_ID_DUPLICATE,
)
_CHILD_CODES: Final = frozenset({
    CODE_INDEX_NOT_FOUND, CODE_INPUT_NOT_FOUND, CODE_CONFIG_INVALID, CODE_INTERNAL, CODE_CASE_NOT_ALLOWED, CODE_CASE_ID_DUPLICATE,
})
_UNKNOWN_OPERATION_CODES: Final = frozenset({CODE_BAD_OUTPUT, CODE_INTERNAL})  # 知らない操作・引数で断られたときに出うる符号（usage の誤りは JSON にならず bad_output）
FEATURE_CASE_ID: Final = "case_id"  # capabilities の features：案件の識別子（params.case_id）
FEATURE_ALLOWED_CASES: Final = "allowed_cases"  # 同：見てよい案件の制限（params.allowed_cases）
MAX_ALLOWED_CASES: Final = 100  # params.allowed_cases の上限（PartsPilot-rag の決まり）
WARN_CASE_ID_DUPLICATE: Final = "case_id_duplicate"  # rag-status の cases[].warnings の code

Spawn = Callable[[Sequence[str]], Any]
Find = Callable[[str], "peer.PeerCli | peer.PeerNotFound"]  # 設定の場所 → 見つけた CLI


class RagError(Exception):
    """案件資料の検索の誤り。code は ``ERROR_CODES`` の1つ。文言は持たない（製品の側で作る）。"""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class CaseRow:
    """rag-status の案件1つ。case_id は PartsPilot-rag の識別子（英小文字と数字の32文字。取り込む前・古い PartsPilot は None）、
    warnings は識別子についての知らせの code の並び（case_id_duplicate など）。"""

    name: str
    indexed: bool
    stale: bool
    unreadable: bool
    case_id: str | None = None
    warnings: tuple[str, ...] = ()

    @property
    def duplicate_id(self) -> bool:
        """同じ識別子の案件がほかにもある（フォルダーを写した）。結べない。"""
        return WARN_CASE_ID_DUPLICATE in self.warnings


@dataclass(frozen=True)
class CaseList:
    rows: tuple[CaseRow, ...]
    skipped: int  # 名前が使えなくて除いた数


@dataclass(frozen=True)
class Hit:
    """検索の候補1つ。key は（案件の名前＋表示の文）の SHA-256 の先頭 16 文字（索引を作り直しても、中身が同じなら変わらない）。"""

    key: str
    case: str
    file: str
    sheet: str
    range: str
    cell: str
    shape: str
    part: str
    heading: str
    display: str
    secret_cells: tuple[str, ...]
    kind: str = ""
    oversized: bool = False  # 表示の文が上限を超えた（選べない。display は空にしてある）

    @property
    def source(self) -> str:
        """出典を1行の文にする（ファイル／シート／範囲／セル／見出し／図形／部分のうち、あるものだけ）。"""
        items = (self.file, self.sheet, self.range, self.cell, self.heading, self.shape, self.part)
        return " / ".join(item for item in items if item)


@dataclass(frozen=True)
class QueryResult:
    hits: tuple[Hit, ...]
    review: bool  # 索引が古い・読めない資料がある（結果は使える）


@dataclass(frozen=True)
class IndexResult:
    review: bool  # 読めない資料があった


# ------------------------------------------------------------------ 入力の確かめ


def clean_text(value: str, limit: int = MAX_SOURCE_FIELD) -> str:
    """出典などの欄の文：制御文字・書式文字を除き、前後の空白を取り、limit 文字までにする。"""
    kept = "".join(ch for ch in value if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"))
    return kept.strip()[:limit]


EXOTIC_BREAK = re.compile("[\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")


def parse_terms(text: object) -> list[str]:
    """検索語の入力（複数行）を、1〜5 個の語にする（合計 500 文字まで）。使えなければ ``RagError(bad_input)``。"""
    if not isinstance(text, str) or len(text) > MAX_TERMS_CHARS:
        raise RagError(CODE_BAD_INPUT)
    normalized = unicodedata.normalize("NFC", text)
    if EXOTIC_BREAK.search(normalized):  # \v・\f・\x1c-\x1e・\x85・U+2028/2029 は行の区切りに数えない（断る。画面と CLI で語の数がずれないように）
        raise RagError(CODE_BAD_INPUT)
    terms = [term.strip() for term in normalized.splitlines() if term.strip()]
    if not 1 <= len(terms) <= MAX_TERMS:
        raise RagError(CODE_BAD_INPUT)
    return terms


def hit_key(case: str, display: str) -> str:
    return hashlib.sha256(f"{case}\0{display}".encode()).hexdigest()[:16]


# ------------------------------------------------------------------ 結果の読み取り


def _strings(value: object, limit: int = MAX_SOURCE_FIELD) -> str:
    return clean_text(value, limit) if isinstance(value, str) else ""


_CASE_ID = re.compile(r"[a-z0-9]{32}")


def valid_case_id(value: object) -> bool:
    """案件の識別子として使えるか（英小文字と数字の32文字）。"""
    return isinstance(value, str) and _CASE_ID.fullmatch(value) is not None


def _case_id(value: object) -> str | None:
    return value if valid_case_id(value) else None


def _warning_codes(value: object) -> tuple[str, ...]:
    """cases[].warnings（code の文字の並び。{"code": …} の形も読む）から、code だけを取り出す。"""
    if not isinstance(value, list):
        return ()
    codes: list[str] = []
    for item in value:
        code = item.get("code") if isinstance(item, dict) else item
        if isinstance(code, str) and code and len(code) <= 80:
            codes.append(code)
    return tuple(codes)


def parse_cases(data: dict[str, Any]) -> CaseList:
    rows = data.get("cases")
    if not isinstance(rows, list):
        raise RagError(CODE_BAD_OUTPUT)
    found: list[CaseRow] = []
    skipped = 0
    for row in rows:
        if not isinstance(row, dict):
            raise RagError(CODE_BAD_OUTPUT)
        name = row.get("case")
        if not valid_case_name(name):
            skipped += 1
            continue
        found.append(
            CaseRow(
                str(name), row.get("indexed") is True, bool(row.get("stale_files")), bool(row.get("unreadable")),
                case_id=_case_id(row.get("case_id")), warnings=_warning_codes(row.get("warnings")),
            )
        )
    if len(found) > MAX_CASES:
        found = found[:MAX_CASES]
    return CaseList(tuple(found), skipped)


def parse_hits(data: dict[str, Any], case: str, case_id: str | None = None) -> tuple[Hit, ...]:
    """検索の結果から箇所を取り出す。case は案件の名前（表示と箇所の印に使う）。case_id を渡したときは、結果の ``case_id`` が同じであることを確かめる
    （結果に ``case_id`` が無いときは、名前が同じであることで確かめる）。"""
    rows = data.get("results")
    if not isinstance(rows, list):
        raise RagError(CODE_BAD_OUTPUT)
    returned_id = data.get("case_id")
    if case_id is not None and returned_id is not None:
        if returned_id != case_id:
            raise RagError(CODE_BAD_OUTPUT)
    elif data.get("case") != case:
        raise RagError(CODE_BAD_OUTPUT)
    hits: list[Hit] = []
    for row in rows[:MAX_HITS]:  # 多く返ってきたら捨てる
        if not isinstance(row, dict):
            raise RagError(CODE_BAD_OUTPUT)
        source = row.get("source")
        display = row.get("display")
        if not isinstance(source, dict) or not isinstance(display, str) or not _strings(source.get("file")):
            raise RagError(CODE_BAD_OUTPUT)  # 出典の分からない行
        cells = source.get("secret_cells", [])
        if not isinstance(cells, list) or len(cells) > MAX_SECRET_CELLS or any(not isinstance(cell, str) or len(cell) > MAX_SECRET_CELL_CHARS for cell in cells):
            raise RagError(CODE_BAD_OUTPUT)
        if not display.strip():
            continue
        oversized = len(display) > MAX_DISPLAY_CHARS
        hits.append(
            Hit(
                key=hit_key(case, display), case=case, file=_strings(source.get("file")), sheet=_strings(source.get("sheet")),
                range=_strings(source.get("range")), cell=_strings(source.get("cell")), shape=_strings(source.get("shape")),
                part=_strings(source.get("part")), heading=_strings(source.get("heading")),
                display="" if oversized else display, secret_cells=tuple(dict.fromkeys(cells)),
                kind=_strings(row.get("kind"), 40), oversized=oversized,
            )
        )
    return tuple(hits)


# ------------------------------------------------------------------ 呼び出し


def _read_stdout(stream: Any, lines: list[bytes], state: dict[str, Any], done: threading.Event) -> None:
    """標準出力を、合計の上限まで1行ずつ読む。超えたら印を立てて読むのをやめる。"""
    total = 0
    try:
        while True:
            chunk = stream.readline(MAX_LINE_BYTES + 1)
            if not chunk:
                return
            total += len(chunk)
            if len(chunk) > MAX_LINE_BYTES or total > MAX_STDOUT_BYTES:
                state["too_large"] = True
                return
            lines.append(chunk)
    except (OSError, ValueError):
        pass
    finally:
        done.set()


def _signature(cli: Path) -> tuple[int, int] | None:
    """CLI の実行ファイルの（更新時刻の ns, 大きさ）。読めなければ None（None 同士は同じ扱い）。"""
    try:
        info = cli.stat()
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


class RagService:
    """案件資料の検索の呼び出し口。窓に1つ。見つけた CLI は覚え、設定の場所が変わったら探し直す。

    find・spawn・時間の上限は差し替えられる（試験用）。取り消しの合図と子のプロセスは**呼び出しごと**に持つ（同時に呼んでも、片方の始まりや取り消しが
    もう片方に及ばない。REQ-93）。3つの操作に ``cancel``（合図）を渡すと、その呼び出しだけを止められる。``cancel()`` は、今動いている呼び出しを全部止める
    （作業に1つの呼び出し口を止める・窓を閉じるとき）。
    """

    def __init__(
        self,
        configured: Callable[[], str],
        *,
        find: Find | None = None,
        spawn: Spawn | None = None,
        list_timeout: float = LIST_TIMEOUT_SECONDS,
        index_timeout: float = INDEX_TIMEOUT_SECONDS,
        stop_wait: float = STOP_WAIT_SECONDS,
    ) -> None:
        self._configured = configured
        self._find: Find = find if find is not None else (lambda where: peer.find_peer(PRODUCT, configured=where))
        self._spawn: Spawn = spawn if spawn is not None else peer.spawn
        self._list_timeout = list_timeout
        self._index_timeout = index_timeout
        self._stop_wait = stop_wait
        self._lock = threading.Lock()
        self._found: tuple[str, peer.PeerCli] | None = None
        self._found_sig: tuple[int, int] | None = None  # 見つけた CLI の（更新時刻, 大きさ）。変わったら capabilities を取り直す
        self._running: set[threading.Event] = set()  # 今動いている呼び出しの、取り消しの合図

    # ---------------------------------------------------------------- CLI

    def peer_cli(self) -> peer.PeerCli:
        """使う CLI。見つからない・3つの操作が全部は無いときは ``RagError``。同じ設定の場所なら、前に見つけたものを使う。"""
        where = self._configured()
        with self._lock:
            if self._found is not None and self._found[0] == where and _signature(self._found[1].cli) == self._found_sig:
                return self._found[1]
        found = self._find(where)
        if isinstance(found, peer.PeerNotFound):
            raise RagError(CODE_NOT_FOUND)
        if not all(found.has(operation) for operation in OPERATIONS):
            raise RagError(CODE_NO_RAG)
        with self._lock:
            self._found = (where, found)
            self._found_sig = _signature(found.cli)
        return found

    def check_cli(self, where: str) -> peer.PeerCli:
        """「CLI の場所を選ぶ…」で選んだ場所を確かめる（書く前の確かめ。何も覚えない）。選んだ場所そのものが PartsPilot の CLI で、
        3つの操作が全部あるときだけ通す。違えば ``RagError``（not_found・no_rag）。"""
        found = self._find(where)
        if isinstance(found, peer.PeerNotFound) or found.found_by != peer.FOUND_SETTINGS:
            raise RagError(CODE_NOT_FOUND)
        if not all(found.has(operation) for operation in OPERATIONS):
            raise RagError(CODE_NO_RAG)
        return found

    def forget(self) -> None:
        """覚えた CLI を捨てる（設定を変えたとき・呼び出しが「知らない操作・引数」で失敗したとき）。"""
        with self._lock:
            self._found = None
            self._found_sig = None

    def cancel(self) -> None:
        """今動いている呼び出しを全部止める（標準入力を閉じる合図→5秒待つ→子のまとめを終わらせる）。これから始まる呼び出しには及ばない。"""
        with self._lock:
            running = tuple(self._running)
        for signal in running:
            signal.set()

    # ---------------------------------------------------------------- 3つの操作

    def cases(self, timeout: float | None = None, *, cancel: threading.Event | None = None) -> CaseList:
        _outcome, data = self._call(OP_STATUS, {}, self._list_timeout if timeout is None else timeout, cancel)
        return parse_cases(data)

    def index(self, case: str, *, cancel: threading.Event | None = None) -> IndexResult:
        if not valid_case_name(case):
            raise RagError(CODE_BAD_INPUT)
        outcome, _data = self._call(OP_INDEX, {"case": case}, self._index_timeout, cancel)
        return IndexResult(review=outcome == "review")

    def supports_case_id(self) -> bool:
        """使う PartsPilot が案件の識別子（features の case_id と allowed_cases）を、rag-status と rag-query の両方で使えるか。
        CLI が見つからない・操作が無いときは ``RagError``。features の無い古い PartsPilot は偽（名前で呼ぶ）。"""
        cli = self.peer_cli()
        return all(
            cli.has_feature(operation, feature)
            for operation in (OP_STATUS, OP_QUERY)
            for feature in (FEATURE_CASE_ID, FEATURE_ALLOWED_CASES)
        )

    def query(
        self, case: str, terms: Sequence[str], *, case_id: str | None = None, allowed_cases: Sequence[str] | None = None,
        cancel: threading.Event | None = None,
    ) -> QueryResult:
        """案件1つを検索する。case は名前。case_id を渡すと、名前でなく識別子で呼ぶ（params.case_id と params.allowed_cases の両方を渡す。
        allowed_cases は、その機器のフォルダに結んだ識別子の並び）。渡さないときは、名前で呼ぶ（古い PartsPilot）。"""
        if not valid_case_name(case) or not 1 <= len(terms) <= MAX_TERMS:
            raise RagError(CODE_BAD_INPUT)
        params: dict[str, Any] = {"text": list(terms), "limit": MAX_HITS}
        if case_id is not None:
            allowed = list(dict.fromkeys(allowed_cases if allowed_cases is not None else ()))
            if not valid_case_id(case_id) or case_id not in allowed or len(allowed) > MAX_ALLOWED_CASES or not all(valid_case_id(item) for item in allowed):
                raise RagError(CODE_BAD_INPUT)  # 結んだ識別子の中に無い案件は、子を起こさずに断る
            params.update({"case_id": case_id, "allowed_cases": allowed})
        else:
            params["case"] = case
        outcome, data = self._call(OP_QUERY, params, self._list_timeout, cancel)
        return QueryResult(parse_hits(data, case, case_id), outcome == "review")

    # ---------------------------------------------------------------- 子を動かす

    def _call(self, operation: str, params: dict[str, Any], timeout: float, given: threading.Event | None = None) -> tuple[str, dict[str, Any]]:
        cli = self.peer_cli()
        try:
            return self._call_with(cli, operation, params, timeout, given)
        except RagError as exc:
            if exc.code not in _UNKNOWN_OPERATION_CODES:
                raise
            # 相手が入れ替わって「知らない操作・引数」になったかもしれない：覚えた CLI を捨てて探し直し、capabilities が変わっていたときだけ1回やり直す
            self.forget()
            again = self.peer_cli()
            if again == cli or (given is not None and given.is_set()):
                raise
            return self._call_with(again, operation, params, timeout, given)

    def _call_with(
        self, cli: peer.PeerCli, operation: str, params: dict[str, Any], timeout: float, given: threading.Event | None
    ) -> tuple[str, dict[str, Any]]:
        cancel = given if given is not None else threading.Event()
        with self._lock:
            self._running.add(cancel)
        directory = Path(tempfile.mkdtemp(prefix="commandpilot-rag-"))
        try:
            return self._run(cli, operation, params, timeout, directory, cancel)
        finally:
            with self._lock:
                self._running.discard(cancel)
            shutil.rmtree(directory, ignore_errors=True)

    def _run(self, cli: peer.PeerCli, operation: str, params: dict[str, Any], timeout: float, directory: Path, cancel: threading.Event) -> tuple[str, dict[str, Any]]:
        output_dir = directory / "out"
        output_dir.mkdir()
        correlation = f"cp-rag-{secrets.token_hex(6)}"
        request = directory / "request.json"
        request.write_text(json.dumps({
            "schema": "pilot.call-request", "schema_version": "1", "operation": operation,
            "caller": {"product": CALLER_PRODUCT, "correlation_id": correlation},
            "llm": "off", "output_dir": str(output_dir), "params": params,
        }, ensure_ascii=False), encoding="utf-8")
        try:
            process = self._spawn([str(cli.cli), "pilot-call", operation, "--request", str(request)])
        except (OSError, ValueError) as exc:
            raise RagError(CODE_SPAWN_FAILED) from exc
        lines: list[bytes] = []
        state: dict[str, Any] = {}
        done = threading.Event()
        reader = threading.Thread(target=_read_stdout, args=(process.stdout, lines, state, done), name="rag-reader", daemon=True)
        reader.start()
        failure: str | None = None
        try:
            failure = self._wait(done, state, timeout, cancel)
            if failure is not None:
                self._stop(process)
                raise RagError(failure)
            try:
                process.wait(timeout=self._stop_wait)
            except Exception:  # noqa: BLE001 - 出力は閉じたのに終わらない子
                peer.kill_tree(process)
                raise RagError(CODE_BAD_OUTPUT) from None
            reader.join(timeout=peer.KILL_WAIT_SECONDS)
            return self._judge(process.returncode, lines, correlation, output_dir)
        finally:
            if process.poll() is None:
                peer.kill_tree(process)
            for stream in (process.stdin, process.stdout):
                try:
                    if stream is not None:
                        stream.close()
                except (OSError, ValueError):
                    pass

    def _wait(self, done: threading.Event, state: dict[str, Any], timeout: float, cancel: threading.Event) -> str | None:
        """出力が閉じる（子が終わる）まで待つ。止める理由があれば、その符号を返す。"""
        deadline = time.monotonic() + timeout
        while not done.wait(0.02):
            if cancel.is_set():
                return CODE_CANCELLED
            if state.get("too_large"):
                return CODE_TOO_LARGE
            if time.monotonic() >= deadline:
                return CODE_TIMEOUT
        if state.get("too_large"):
            return CODE_TOO_LARGE
        if cancel.is_set():
            return CODE_CANCELLED
        return None

    def _stop(self, process: Any) -> None:
        """標準入力を閉じて（「止めて」の合図）待ち、終わらなければ子のまとめを終わらせる。"""
        stdin = process.stdin
        if stdin is not None:
            try:
                stdin.close()
            except (OSError, ValueError):
                pass
        try:
            process.wait(timeout=self._stop_wait)
        except Exception:  # noqa: BLE001 - 時間切れ
            peer.kill_tree(process)

    def _judge(self, code: int | None, lines: list[bytes], correlation: str, output_dir: Path) -> tuple[str, dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for raw in lines:
            if not raw.strip():
                continue
            try:
                row = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError, RecursionError):
                raise RagError(CODE_BAD_OUTPUT) from None
            if not isinstance(row, dict):
                raise RagError(CODE_BAD_OUTPUT)
            records.append(row)
        if not records:
            raise RagError(CODE_BAD_OUTPUT)
        last = records[-1]
        if any("correlation_id" in row and row["correlation_id"] != correlation for row in records):  # 相関 ID を持つ行（accepted 以外も）は、全部合うこと
            raise RagError(CODE_BAD_OUTPUT)
        kind = last.get("type")
        if kind not in ("result", "error"):
            raise RagError(CODE_BAD_OUTPUT)
        if kind == "error" or code not in (0, 1):
            if kind == "error":
                reported = last.get("code")
                raise RagError(reported if isinstance(reported, str) and reported in _CHILD_CODES else CODE_INTERNAL)
            raise RagError(CODE_BAD_OUTPUT)
        outcome = "ok" if code == 0 else "review"
        if last.get("outcome") != outcome:
            raise RagError(CODE_BAD_OUTPUT)
        accepted = [row for row in records[:-1] if row.get("type") == "accepted"]
        if not accepted or any(row.get("correlation_id") != correlation for row in accepted):
            raise RagError(CODE_BAD_OUTPUT)
        data = _read_result(output_dir / "result.json")
        if data.get("outcome") != outcome:
            raise RagError(CODE_BAD_OUTPUT)
        return outcome, data


def _read_result(path: Path) -> dict[str, Any]:
    """出力のフォルダの result.json を読む（シンボリックリンクは断る・大きさを確かめる・壊れた JSON・深すぎる JSON を断る）。"""
    try:
        if path.is_symlink():
            raise RagError(CODE_BAD_OUTPUT)
        # 確かめと開くの間にシンボリックリンクに差し替えられても追わない（O_NOFOLLOW。Windows には無いので、上の確かめだけ）。名前付きパイプ等で止まらないよう O_NONBLOCK
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise RagError(CODE_BAD_OUTPUT)
            raw = file.read(MAX_RESULT_BYTES + 1)
    except OSError:
        raise RagError(CODE_BAD_OUTPUT) from None
    if len(raw) > MAX_RESULT_BYTES:
        raise RagError(CODE_TOO_LARGE)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise RagError(CODE_BAD_OUTPUT) from None
    if not isinstance(data, dict):
        raise RagError(CODE_BAD_OUTPUT)
    return data


__all__ = [
    "CaseList",
    "CaseRow",
    "Hit",
    "IndexResult",
    "QueryResult",
    "RagError",
    "RagService",
    "clean_text",
    "hit_key",
    "parse_terms",
    "valid_case_name",
]
