"""本物の PartsPilot の案件資料の検索（rag-status・rag-query・rag-index）を呼ぶテスト（REQ-74。印 ``partspilot``。既定では流れない）。

流すには（PartsPilot の資料のフォルダに、案件のフォルダが1つ以上あること）：

    PARTSPILOT_CLI=/path/to/partspilot-cli pytest -m partspilot tests/pilot_call/test_rag_partspilot.py

PartsPilot の CLI は ``PARTSPILOT_CLI`` で決める。見つからない・検索（PartsPilot-rag）が入っていない・案件が無いときは、スキップする。
読むだけの操作（一覧・検索）しかしない。索引の更新（rag-index）は、PartsPilot の索引を書き換えるので、``PARTSPILOT_RAG_INDEX_TEST=1`` のときだけ流す。
本物の資料の中身は、試験の出力にも書かない（件数と形だけを確かめる）。
"""

from __future__ import annotations

import os

import pytest

from commandpilot.pilot_call import peer
from commandpilot.pilot_call.rag import OPERATIONS, RagError, RagService

pytestmark = pytest.mark.partspilot


@pytest.fixture(scope="module")
def service() -> RagService:
    configured = os.environ.get("PARTSPILOT_CLI", "")
    found = peer.find_peer("PartsPilot", configured=configured)
    if not isinstance(found, peer.PeerCli) or not all(found.has(operation) for operation in OPERATIONS):
        pytest.skip("PartsPilot の CLI（案件資料の検索あり）が見つかりません（PARTSPILOT_CLI で指定できます）")
    return RagService(lambda: configured)


def test_the_case_list_comes_back_in_the_decided_shape(service):
    listed = service.cases()
    assert all(row.name and isinstance(row.indexed, bool) for row in listed.rows)
    if not listed.rows:
        pytest.skip("PartsPilot の資料のフォルダに案件がありません")


def test_a_search_of_an_indexed_case_has_sources_and_keeps_the_limits(service):
    rows = [row for row in service.cases().rows if row.indexed]
    if not rows:
        pytest.skip("索引のある案件がありません")
    result = service.query(rows[0].name, ["ネットワーク", "network"])
    assert len(result.hits) <= 8
    for hit in result.hits:
        assert hit.file and hit.key and len(hit.key) == 16 and isinstance(hit.secret_cells, tuple)


def test_an_unknown_case_is_refused_with_a_reason(service):
    with pytest.raises(RagError) as info:
        service.query("存在しない案件-0000", ["x"])
    assert info.value.code in ("input_not_found", "index_not_found", "bad_input")


def test_a_search_by_case_id_passes_both_case_id_and_allowed_cases(service):
    """REQ-75：識別子が使える PartsPilot（features の case_id・allowed_cases。PartsPilot-rag 0.2.7〜）では、識別子で検索できる。使えない古い PartsPilot はスキップ。"""
    if not service.supports_case_id():
        pytest.skip("この PartsPilot は案件の識別子（case_id・allowed_cases）に対応していません（古い版）")
    rows = [row for row in service.cases().rows if row.indexed and row.case_id and not row.duplicate_id]
    if not rows:
        pytest.skip("識別子のある索引済みの案件がありません（PartsPilot で索引を作ってください）")
    chosen = rows[0]
    result = service.query(chosen.name, ["ネットワーク", "network"], case_id=chosen.case_id, allowed_cases=[chosen.case_id])
    assert len(result.hits) <= 8 and all(hit.case == chosen.name for hit in result.hits)
    others = [row for row in rows[1:]]
    if others:  # 結んでいない案件を allowed_cases に入れずに検索すると、PartsPilot が断る
        with pytest.raises(RagError) as info:
            service._call("rag-query", {"case_id": others[0].case_id, "allowed_cases": [chosen.case_id], "text": ["x"], "limit": 8}, 30.0)
        assert info.value.code == "case_not_allowed"


@pytest.mark.skipif(os.environ.get("PARTSPILOT_RAG_INDEX_TEST") != "1", reason="索引を書き換えるので、PARTSPILOT_RAG_INDEX_TEST=1 のときだけ")
def test_the_index_can_be_updated(service):
    rows = service.cases().rows
    if not rows:
        pytest.skip("案件がありません")
    assert service.index(rows[0].name).review in (True, False)
