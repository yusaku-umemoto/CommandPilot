"""``commandpilot-cli attach search``：案件資料の検索（PartsPilot-rag）。案件の一覧・索引の更新・検索（ADR-0037 決定8。REQ-74。REQ-75 で、人が端末で確かめる・索引を更新する道具として残した）。

    attach search cases [--json]
    attach search index --case <案件> [--json]
    attach search query --case <案件> --text <語> [--text <語> …] [--json]

PartsPilot の CLI は、音声入力と同じ設定（``config.toml`` の ``comfort.voice_partspilot_cli``。画面の設定の「PartsPilot の CLI のパス」と同じ）から探す。
PC の中で動く。LLM には何も送らない。検索の候補には「箇所の番号」を付ける（案件の名前と表示の文の SHA-256 の先頭 16 文字。索引を作り直しても、
中身が同じなら変わらない）。
REQ-75（ADR-0039）：AI は自分で検索する（``flow run investigate`` が、機器のフォルダに結んだ案件だけを検索する）。この ``attach search`` は、
人が端末で「AI が何を見つけるか」を確かめる・索引を更新するための道具で、見つけた箇所を LLM へ送る口は無い（箇所の番号を調査に渡す指定は無くなった）。

候補の内容は、PartsPilot が秘密の印を付けたセルを「［伏せた：秘密の印］」にして出す（CLI は、LLM へ送るときも常に伏せる）。壊れた箇所は理由を出し、選べない。

終了コード：0 できた（索引が古い・読めない資料があるの review を含む）／1 PartsPilot で失敗した（時間切れ・大きすぎる・読めない結果・error の行）／
2 受け付けなかった（引数・PartsPilot の CLI が無い・検索が入っていない・一覧に無い案件）。出力の文は、制御文字を \\xNN にして出す。
"""

from __future__ import annotations

import argparse
import json
from typing import Any, TextIO

from commandpilot.cli.exit_codes import ExitCode
from commandpilot.cli.render_audit import safe
from commandpilot.flows.attachments import project as attach_project
from commandpilot.flows.attachments import texts as attach_texts
from commandpilot.pilot_call import rag as rag_mod
from commandpilot.pilot_call.rag import RagError, RagService
from commandpilot.settings.config import ConfigError, load_config
from commandpilot.settings.paths import Locations

# 受け付けなかった（2）にする誤りの符号。ほかの PartsPilot の失敗は 1
REJECT_CODES = frozenset({
    rag_mod.CODE_NOT_FOUND, rag_mod.CODE_NO_RAG, rag_mod.CODE_BAD_INPUT, rag_mod.CODE_SPAWN_FAILED, rag_mod.CODE_INPUT_NOT_FOUND,
    "unknown_case",
})
SHOWN_LIMIT = attach_project.SHOWN_CHARS


class ServiceUnavailable(Exception):
    """設定を読めない。何も呼んでいない。"""


def make_service(locations: Locations) -> RagService:
    """設定の CLI の場所（音声入力と同じ設定）で、案件資料の検索の呼び出し口を作る。設定を読めなければ ``ServiceUnavailable``。"""
    try:
        configured = load_config(locations.config_file).comfort.voice_partspilot_cli
    except ConfigError as exc:
        raise ServiceUnavailable(f"設定を読めません：{safe(str(exc))}") from exc
    return RagService(lambda: configured)


def exit_code_of(code: str) -> int:
    return int(ExitCode.REJECTED if code in REJECT_CODES else ExitCode.ANOMALY)


def safe_lines(text: str) -> str:
    """複数行の文を、行ごとに制御文字を \\xNN にして返す（改行は残す）。"""
    return "\n".join(safe(line) for line in text.split("\n"))


def case_listing(service: RagService, case: str) -> rag_mod.CaseRow:
    """案件が PartsPilot の一覧にあることを確かめる（無ければ ``RagError("unknown_case")``）。渡せる案件は、一覧にある名前だけ。"""
    if not rag_mod.valid_case_name(case):
        raise RagError(rag_mod.CODE_BAD_INPUT)
    for row in service.cases().rows:
        if row.name == case:
            return row
    raise RagError("unknown_case")


def _error(code: str, out: TextIO, err: TextIO, *, as_json: bool) -> int:
    text = attach_texts.rag_text(code)
    print(safe(text), file=err)
    exit_code = exit_code_of(code)
    if as_json:
        print(json.dumps({"ok": False, "code": code, "message": text, "exit_code": exit_code}, ensure_ascii=False), file=out)
    return exit_code


def hit_row(hit: rag_mod.Hit) -> dict[str, Any]:
    """検索の候補1つの要約（箇所の番号・出典・伏せた内容。壊れた箇所は理由）。原文は出さない。"""
    rendered = attach_project.render_hit(hit)
    row: dict[str, Any] = {"key": hit.key, "case": hit.case, "source": hit.source, "kind": hit.kind}
    if isinstance(rendered, attach_project.Broken):
        row.update(selectable=False, problem=rendered.code, problem_text=attach_texts.project_problem_text(rendered.code), text="",
                   truncated=False, secret_cells=0)
        return row
    shown = rendered.masked_text
    row.update(selectable=True, problem="", problem_text="", text=shown[:SHOWN_LIMIT], truncated=len(shown) > SHOWN_LIMIT,
               secret_cells=rendered.secret_count)
    return row


def _render_cases(rows: tuple[rag_mod.CaseRow, ...], skipped: int) -> str:
    if not rows:
        return "案件がありません（PartsPilot の資料のフォルダに、案件のフォルダを置いてください）"
    lines = []
    for row in rows:
        marks = []
        if not row.indexed:
            marks.append("未索引")
        else:
            if row.stale:
                marks.append("索引が古い")
            if row.unreadable:
                marks.append("読めない資料あり")
        lines.append(safe(row.name) + (f"　［{'・'.join(marks)}］" if marks else ""))
    if skipped:
        lines.append(attach_texts.SKIPPED_CASES_TEMPLATE.format(count=skipped))
    return "\n".join(lines)


def _render_hits(case: str, rows: list[dict[str, Any]], review: bool) -> str:
    lines = [f"案件：{safe(case)}　候補：{len(rows)} 件"]
    if review:
        lines.append(attach_texts.STALE_NOTICE)
    if not rows:
        lines.append("候補がありません")
    for row in rows:
        lines += ["", f"箇所の番号：{row['key']}", f"出典：{safe(row['source'])}"]
        if not row["selectable"]:
            lines.append(f"選べません：{row['problem_text']}")
            continue
        if row["secret_cells"]:
            lines.append(f"秘密の印のセル：{row['secret_cells']} 件（［伏せた：秘密の印］で出します。LLM へ送るときも、CLI は常に伏せます）")
        lines.append("--- 内容 ---")
        lines.append(safe_lines(row["text"]) + ("\n（長いので、先頭 4,000 文字だけ出しました）" if row["truncated"] else ""))
    return "\n".join(lines)


def run(args: argparse.Namespace, locations: Locations, out: TextIO, err: TextIO) -> int:
    """``attach search <cases|index|query>``。終了コードは、モジュールの説明のとおり。"""
    as_json = bool(getattr(args, "json", False))
    try:
        service = make_service(locations)
    except ServiceUnavailable as exc:
        print(str(exc), file=err)
        if as_json:
            print(json.dumps({"ok": False, "code": "config_unreadable", "message": str(exc), "exit_code": 2}, ensure_ascii=False), file=out)
        return int(ExitCode.REJECTED)
    command = args.search_command
    try:
        if command == "cases":
            listed = service.cases()
            if as_json:
                rows = [
                    {"name": row.name, "indexed": row.indexed, "stale": row.stale, "unreadable": row.unreadable} for row in listed.rows
                ]
                print(json.dumps({"ok": True, "cases": rows, "skipped": listed.skipped}, ensure_ascii=False), file=out)
            else:
                print(_render_cases(listed.rows, listed.skipped), file=out)
            return int(ExitCode.OK)
        case = args.case
        if command == "index":
            case_listing(service, case)
            result = service.index(case)
            if as_json:
                print(json.dumps({"ok": True, "case": case, "review": result.review}, ensure_ascii=False), file=out)
            else:
                print(f"案件「{safe(case)}」の索引を更新しました", file=out)
                if result.review:
                    print(attach_texts.INDEX_REVIEW_NOTICE, file=err)
            return int(ExitCode.OK)
        terms = _terms(args.text)
        case_listing(service, case)
        found = service.query(case, terms)
        rows = [hit_row(hit) for hit in found.hits]
        if as_json:
            print(json.dumps({"ok": True, "case": case, "review": found.review, "hits": rows}, ensure_ascii=False), file=out)
        else:
            print(_render_hits(case, rows, found.review), file=out)
        return int(ExitCode.OK)
    except RagError as exc:
        return _error(exc.code, out, err, as_json=as_json)
    except Exception as exc:  # noqa: BLE001 - 思わぬ例外。トレースバック（パス・値を含み得る）は出さず、型の名前だけを出す
        message = f"内部エラーが起きました（{type(exc).__name__}）"
        print(message, file=err)
        if as_json:
            print(json.dumps({"ok": False, "code": "internal_error", "message": message, "exit_code": int(ExitCode.REJECTED)}, ensure_ascii=False), file=out)
        return int(ExitCode.REJECTED)


def _terms(texts: list[str] | None) -> list[str]:
    """``--text`` の並び（1回に1語。1〜5 回）を、検索語にする。改行・行の区切りになる文字を含むもの・多すぎるものは ``RagError(bad_input)``。"""
    given = list(texts or [])
    if any("\n" in text or "\r" in text or rag_mod.EXOTIC_BREAK.search(text) for text in given):  # 行の区切りになる文字（\v・\f・\x1c-\x1e・\x85・U+2028/2029 を含む）
        raise RagError(rag_mod.CODE_BAD_INPUT)
    return rag_mod.parse_terms("\n".join(given))


__all__ = ["REJECT_CODES", "ServiceUnavailable", "case_listing", "exit_code_of", "hit_row", "make_service", "run", "safe_lines"]
