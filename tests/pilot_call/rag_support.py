"""案件資料の検索（PartsPilot-rag）の試験の道具（REQ-74）。偽の PartsPilot の CLI は tests/fixtures/partspilot_rag/fake_cli.py。値はすべて架空。"""

from __future__ import annotations

from pathlib import Path

from commandpilot.pilot_call.rag import RagService
from tests.fixtures.partspilot_rag.fake_cli import make_cli, pid_of, requests_of, write_scenario  # noqa: F401

CASE = "架空案件A"
CASE_B = "架空案件B"

TABLE_SECRET = (
    '<table data-range="Net!A1:C3">\n<tr><th></th><th>A</th><th>B</th><th>C</th></tr>\n<thead>\n'
    "<tr><th>1</th><th>ホスト</th><th>パスワード</th><th>備考</th></tr>\n</thead>\n<tbody>\n"
    '<tr><th>2</th><td>sw1</td><td data-secret="1">SECRET-PW-1234</td><td>メモ1</td></tr>\n'
    '<tr><th>3</th><td colspan="2">結合セル</td><td>メモ2<br>二行目</td></tr>\n</tbody>\n</table>'
)
KEY_VALUE = (
    "Net!A1:B4（番地つきの「項目：値」）\nA1 ホスト名：B1 sw1\nA2 パスワード：［秘密の可能性］B2 SECRET-KV-5678\n"
    "二行目の続き SECRET-KV-TAIL\nA3 場所：B3 データセンター"
)
BROKEN_TABLE = "<table>\n<tr><td>閉じていない"
PLAIN = "（章）概要\nコアスイッチは sw1 です。PLAIN-BODY-0001"


def hit_row(file: str = "net.xlsx", display: str = PLAIN, *, secret_cells=(), sheet: str = "", range_: str = "", **extra) -> dict:
    source: dict = {"file": file}
    if sheet:
        source["sheet"] = sheet
    if range_:
        source["range"] = range_
    if secret_cells:
        source["secret_cells"] = list(secret_cells)
    source.update(extra)
    return {"source": source, "display": display, "kind": "block"}


def default_scenario(**more) -> dict:
    scenario = {
        "cases": [
            {"case": CASE, "indexed": True, "stale_files": [], "unreadable": []},
            {"case": CASE_B, "indexed": False},
        ],
        "hits": {
            CASE: [
                hit_row("net.xlsx", TABLE_SECRET, secret_cells=["B2"], sheet="Net", range_="A1:C3"),
                hit_row("net.xlsx", KEY_VALUE, secret_cells=["B2"], sheet="Net", range_="A1:B4"),
                hit_row("design.md", PLAIN, heading="概要"),
            ]
        },
    }
    scenario.update(more)
    return scenario


def make_hit(display: str, secret_cells=(), *, case: str = CASE, file: str = "net.xlsx", **fields):  # noqa: ANN201
    """検索の候補1つを直接作る（子プロセスを通さない試験用）。"""
    from commandpilot.pilot_call.rag import Hit, hit_key  # noqa: PLC0415

    values = {"sheet": "", "range": "", "cell": "", "shape": "", "part": "", "heading": "", "kind": "block", "oversized": False}
    values.update(fields)
    return Hit(key=hit_key(case, display), case=case, file=file, display=display, secret_cells=tuple(secret_cells), **values)


def fast_service(cli: Path, **more) -> RagService:
    """時間の上限を短くした呼び出し口（試験が待たされないように）。"""
    options = {"list_timeout": 5.0, "index_timeout": 5.0, "stop_wait": 1.0}
    options.update(more)
    return RagService(lambda: str(cli), **options)
