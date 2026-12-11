"""案件資料の検索の呼び出しの穴（バグ調査）：覚えた CLI の取り直し・検索語の区切り・secret_cells の上限・相関 ID・result.json。値はすべて架空。"""

from __future__ import annotations

import os

import pytest

from commandpilot.pilot_call import peer, rag
from commandpilot.pilot_call.rag import RagError, RagService
from tests.pilot_call.rag_support import CASE, default_scenario, make_cli, requests_of, write_scenario


def make(cli):
    finds = []

    def find(where):
        finds.append(where)
        return peer.find_peer("PartsPilot", configured=where)

    return RagService(lambda: str(cli), find=find, list_timeout=5, index_timeout=5, stop_wait=1), finds


def test_cli_is_found_again_when_the_file_changes(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario())
    service, finds = make(cli)
    service.cases()
    service.cases()
    assert len(finds) == 1
    stat = cli.stat()
    cli.write_text(cli.read_text() + "# changed\n")
    os.utime(cli, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    service.cases()
    assert len(finds) == 2


def test_failure_retries_once_only_when_capabilities_changed(tmp_path):
    scenario = default_scenario(mode={"rag-status": "bad_json"})
    cli = make_cli(tmp_path / "bin", scenario)
    service, finds = make(cli)
    with pytest.raises(RagError):
        service.cases()
    assert len(finds) == 2 and len(requests_of(cli)) == 1  # 取り直したが、同じだったのでやり直さない
    before = len(requests_of(cli))
    write_scenario(cli, {**scenario, "features": {"rag-status": ["case_id"]}})
    with pytest.raises(RagError):
        service.cases()  # 取り直すと capabilities が変わっている → もう1回だけやり直す
    assert len(requests_of(cli)) == before + 2


@pytest.mark.parametrize("text", ["a\x0bb\x0cc", "a\x1cb", "a\x85b", "a\u2028b", "a\u2029b"])
def test_parse_terms_refuses_exotic_line_breaks(text):
    with pytest.raises(RagError):
        rag.parse_terms(text)
    assert rag.parse_terms("a\nb") == ["a", "b"]


def _data(cells):
    return {"results": [{"source": {"file": "f", "secret_cells": cells}, "display": "x"}], "case_id": None, "case": CASE}


def test_secret_cells_are_bounded():
    assert rag.parse_hits(_data(["A1"] * 10), CASE)
    with pytest.raises(RagError):
        rag.parse_hits(_data([f"A{i}" for i in range(rag.MAX_SECRET_CELLS + 1)]), CASE)
    with pytest.raises(RagError):
        rag.parse_hits(_data(["A" * (rag.MAX_SECRET_CELL_CHARS + 1)]), CASE)


def test_result_row_with_wrong_correlation_is_refused(tmp_path):
    service = RagService(lambda: "")
    lines = [b'{"type":"accepted","correlation_id":"c1"}\n', b'{"type":"result","outcome":"ok","correlation_id":"other"}\n']
    with pytest.raises(RagError) as info:
        service._judge(0, lines, "c1", tmp_path)
    assert info.value.code == rag.CODE_BAD_OUTPUT


def test_result_json_symlink_and_directory_are_refused(tmp_path):
    real = tmp_path / "real.json"
    real.write_text("{}")
    (tmp_path / "link.json").symlink_to(real)
    (tmp_path / "dir.json").mkdir()
    for name in ("link.json", "dir.json"):
        with pytest.raises(RagError):
            rag._read_result(tmp_path / name)
    assert rag._read_result(real) == {}
