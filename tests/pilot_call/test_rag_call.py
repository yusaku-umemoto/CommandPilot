"""PartsPilot-rag の呼び出し（pilot_call/rag.py。REQ-74）：偽の PartsPilot の CLI で、一覧・検索・索引の更新と、止まる場合を確かめる。"""

from __future__ import annotations

import os
import tempfile
import threading
import time
from pathlib import Path

import pytest

from commandpilot.pilot_call import rag
from commandpilot.pilot_call.rag import RagError
from tests.pilot_call.rag_support import CASE, CASE_B, default_scenario, fast_service, make_cli, pid_of, requests_of, write_scenario


@pytest.fixture
def cli(tmp_path):
    return make_cli(tmp_path / "bin", default_scenario())


def codes(service, call):
    with pytest.raises(RagError) as info:
        call(service)
    return info.value.code


def test_cases_lists_names_and_marks(cli):
    service = fast_service(cli)
    listed = service.cases()
    rows = {row.name: row for row in listed.rows}
    assert set(rows) == {CASE, CASE_B}
    assert rows[CASE].indexed and not rows[CASE].stale
    assert not rows[CASE_B].indexed
    assert listed.skipped == 0


def test_bad_case_names_are_dropped_and_counted(tmp_path):
    names = ["ok", "a/b", "a\\b", ".hidden", "_work", "ctl\x07x", "x" * 241, "", 5]
    cases = [{"case": n, "indexed": True} for n in names]
    cli = make_cli(tmp_path / "bin", default_scenario(cases=cases))
    listed = fast_service(cli).cases()
    assert [row.name for row in listed.rows] == ["ok"]
    assert listed.skipped == len(names) - 1


def test_request_file_shape(cli):
    service = fast_service(cli)
    service.cases()
    service.query(CASE, ["語1", "語2"])
    service.index(CASE)
    status, query, index = requests_of(cli)
    for body, operation in ((status, "rag-status"), (query, "rag-query"), (index, "rag-index")):
        assert body["schema"] == "pilot.call-request"
        assert body["schema_version"] == "1"
        assert body["operation"] == operation
        assert body["llm"] == "off"
        assert body["caller"]["product"] == "CommandPilot"
        assert body["caller"]["correlation_id"].startswith("cp-rag-")
        assert Path(body["output_dir"]).is_absolute()
    assert query["params"] == {"case": CASE, "text": ["語1", "語2"], "limit": 8}
    assert index["params"] == {"case": CASE}
    assert status["params"] == {}


def test_query_returns_hits_with_stable_keys_and_sources(cli):
    service = fast_service(cli)
    first = service.query(CASE, ["x"])
    again = service.query(CASE, ["y"])
    assert [h.key for h in first.hits] == [h.key for h in again.hits]
    assert len({h.key for h in first.hits}) == 3 and all(len(h.key) == 16 for h in first.hits)
    table = first.hits[0]
    assert table.file == "net.xlsx" and table.sheet == "Net" and table.range == "A1:C3"
    assert table.secret_cells == ("B2",)
    assert table.source == "net.xlsx / Net / A1:C3"
    assert first.hits[2].source == "design.md / 概要"
    assert not first.review


def test_query_review_when_index_is_stale(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario(outcome="review"))
    result = fast_service(cli).query(CASE, ["x"])
    assert result.review and len(result.hits) == 3


def test_index_review_is_flagged(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario(index_outcome="review"))
    assert fast_service(cli).index(CASE).review is True


def test_more_than_eight_hits_are_dropped(tmp_path):
    rows = [{"source": {"file": f"f{i}.md"}, "display": f"本文{i}"} for i in range(12)]
    cli = make_cli(tmp_path / "bin", default_scenario(hits={CASE: rows}, ignore_limit=True))
    assert len(fast_service(cli).query(CASE, ["x"]).hits) == 8


def test_source_fields_are_cleaned_and_limited(tmp_path):
    row = {"source": {"file": "a\x1b[31m.md", "heading": "長" * 500, "sheet": "‮シート"}, "display": "本文"}
    cli = make_cli(tmp_path / "bin", default_scenario(hits={CASE: [row]}))
    hit = fast_service(cli).query(CASE, ["x"]).hits[0]
    assert hit.file == "a[31m.md" and len(hit.heading) == 240 and hit.sheet == "シート"


def test_oversized_display_is_marked_not_carried(tmp_path):
    row = {"source": {"file": "a.md"}, "display": "あ" * (rag.MAX_DISPLAY_CHARS + 1)}
    cli = make_cli(tmp_path / "bin", default_scenario(hits={CASE: [row]}))
    hit = fast_service(cli).query(CASE, ["x"]).hits[0]
    assert hit.oversized and hit.display == ""


@pytest.mark.parametrize(
    "row",
    [
        {"source": {}, "display": "本文"},  # 出典が分からない
        {"source": {"file": "  "}, "display": "本文"},
        {"source": {"file": "a.md", "secret_cells": "B2"}, "display": "本文"},  # 秘密の印が文字の並びでない
        {"source": {"file": "a.md", "secret_cells": [1]}, "display": "本文"},
        {"source": "a.md", "display": "本文"},
        {"source": {"file": "a.md"}, "display": 5},
    ],
)
def test_broken_rows_make_a_broken_result(tmp_path, row):
    cli = make_cli(tmp_path / "bin", default_scenario(hits={CASE: [row]}))
    assert codes(fast_service(cli), lambda s: s.query(CASE, ["x"])) == "bad_output"


def test_empty_display_rows_are_skipped(tmp_path):
    rows = [{"source": {"file": "a.md"}, "display": "   "}, {"source": {"file": "b.md"}, "display": "本文"}]
    cli = make_cli(tmp_path / "bin", default_scenario(hits={CASE: rows}))
    assert [h.file for h in fast_service(cli).query(CASE, ["x"]).hits] == ["b.md"]


def test_no_cli_found_stops_with_reason(tmp_path):
    service = fast_service(tmp_path / "missing")
    assert codes(service, lambda s: s.cases()) == "not_found"


def test_capabilities_without_rag_operations(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario(operations=["rag-status", "rag-query"]))
    assert codes(fast_service(cli), lambda s: s.cases()) == "no_rag"
    cli2 = make_cli(tmp_path / "bin2", default_scenario(operations=["voice-serve"]))
    assert codes(fast_service(cli2), lambda s: s.cases()) == "no_rag"


def test_other_product_is_not_used(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario(product="Other"))
    assert codes(fast_service(cli), lambda s: s.cases()) == "not_found"


def test_found_cli_is_remembered_until_setting_changes(tmp_path):
    first = make_cli(tmp_path / "a", default_scenario())
    second = make_cli(tmp_path / "b", default_scenario())
    where = [str(first)]
    calls: list[str] = []

    from commandpilot.pilot_call import peer

    def find(path: str):
        calls.append(path)
        return peer.find_peer("PartsPilot", configured=path)

    service = rag.RagService(lambda: where[0], find=find, list_timeout=5, index_timeout=5, stop_wait=1)
    service.cases()
    service.cases()
    assert calls == [str(first)]
    where[0] = str(second)
    service.cases()
    assert calls == [str(first), str(second)]


@pytest.mark.parametrize("bad", ["", "   \n", "a\nb\nc\nd\ne\nf", "あ" * 501])
def test_bad_terms_are_refused_without_a_child(cli, bad):
    with pytest.raises(RagError) as info:
        rag.parse_terms(bad)
    assert info.value.code == "bad_input"
    assert requests_of(cli) == []


def test_terms_are_trimmed_and_limited():
    assert rag.parse_terms(" 語1 \n\n語2\n") == ["語1", "語2"]
    assert rag.parse_terms("a\nb\nc\nd\ne") == ["a", "b", "c", "d", "e"]


def test_bad_case_name_is_refused_without_a_child(cli):
    service = fast_service(cli)
    assert codes(service, lambda s: s.index("../x")) == "bad_input"
    assert codes(service, lambda s: s.query("a/b", ["x"])) == "bad_input"
    assert requests_of(cli) == []


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def wait_dead(pid: int, seconds: float = 3.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not alive(pid):
            return True
        time.sleep(0.05)
    return not alive(pid)


def test_timeout_closes_stdin_and_leaves_no_child(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario(mode={"rag-status": "sleep_until_stdin_closed"}))
    service = fast_service(cli, list_timeout=0.3)
    assert codes(service, lambda s: s.cases()) == "timeout"
    assert wait_dead(pid_of(cli))


def test_timeout_kills_a_child_that_ignores_the_stop_signal(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario(mode={"rag-status": "hang"}))
    service = fast_service(cli, list_timeout=0.3, stop_wait=0.3)
    started = time.monotonic()
    assert codes(service, lambda s: s.cases()) == "timeout"
    assert time.monotonic() - started < 20
    assert wait_dead(pid_of(cli))


def test_index_has_a_longer_limit_than_list(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario())
    assert rag.INDEX_TIMEOUT_SECONDS == 120.0 and rag.LIST_TIMEOUT_SECONDS == 30.0
    service = rag.RagService(lambda: str(cli))
    assert service._list_timeout == 30.0 and service._index_timeout == 120.0  # noqa: SLF001


def test_cancel_stops_the_child(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario(mode={"rag-index": "sleep_until_stdin_closed"}))
    service = fast_service(cli, index_timeout=30)
    result: dict = {}

    def run():
        try:
            service.index(CASE)
        except RagError as exc:
            result["code"] = exc.code

    thread = threading.Thread(target=run)
    thread.start()
    time.sleep(0.5)
    service.cancel()
    thread.join(5)
    assert result.get("code") == "cancelled"
    assert wait_dead(pid_of(cli))


def test_too_large_stdout_stops_the_child(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario(mode={"rag-status": "big_stdout"}))
    assert codes(fast_service(cli), lambda s: s.cases()) == "too_large"
    assert wait_dead(pid_of(cli))


def test_many_small_lines_over_the_total_limit(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario(mode={"rag-status": "many_lines"}))
    assert codes(fast_service(cli), lambda s: s.cases()) == "too_large"


def test_broken_stdout_json(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario(mode={"rag-status": "bad_json"}))
    assert codes(fast_service(cli), lambda s: s.cases()) == "bad_output"


@pytest.mark.parametrize("mode", ["wrong_cid", "no_accepted", "last_not_result", "wrong_outcome", "bad_result_json", "deep_result_json",
                                   "symlink_result", "result_elsewhere"])
def test_bad_outputs_stop_with_reason(tmp_path, mode):
    cli = make_cli(tmp_path / "bin", default_scenario(mode={"rag-status": mode}))
    assert codes(fast_service(cli), lambda s: s.cases()) == "bad_output"


def test_too_large_result_json(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario(mode={"rag-status": "big_result"}))
    assert codes(fast_service(cli), lambda s: s.cases()) == "too_large"


@pytest.mark.parametrize("code", ["index_not_found", "input_not_found", "config_invalid", "internal_error"])
def test_error_line_codes_are_passed(tmp_path, code):
    cli = make_cli(tmp_path / "bin", default_scenario(mode={"rag-query": f"error:{code}"}))
    assert codes(fast_service(cli), lambda s: s.query(CASE, ["x"])) == code


def test_unknown_error_code_becomes_internal(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario(mode={"rag-query": "error:weird_code"}))
    assert codes(fast_service(cli), lambda s: s.query(CASE, ["x"])) == "internal_error"


def test_query_result_for_another_case_is_broken(tmp_path):
    scenario = default_scenario()
    cli = make_cli(tmp_path / "bin", scenario)
    service = fast_service(cli)
    write_scenario(cli, {**scenario, "hits": {CASE: []}})
    assert service.query(CASE, ["x"]).hits == ()


def test_spawn_failure(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario())

    def failing(argv):
        raise OSError("no")

    service = rag.RagService(lambda: str(cli), spawn=failing, list_timeout=2, stop_wait=1)
    assert codes(service, lambda s: s.cases()) == "spawn_failed"


def test_temp_dirs_are_removed_on_success_and_failure(tmp_path, monkeypatch):
    seen: list[Path] = []
    real = tempfile.mkdtemp

    def tracking(*args, **kwargs):
        path = real(*args, **kwargs)
        if kwargs.get("prefix", "").startswith("commandpilot-rag-"):
            seen.append(Path(path))
        return path

    monkeypatch.setattr(tempfile, "mkdtemp", tracking)
    cli = make_cli(tmp_path / "bin", default_scenario(mode={"rag-index": "bad_json"}))
    service = fast_service(cli)
    service.cases()
    assert codes(service, lambda s: s.index(CASE)) == "bad_output"
    assert len(seen) == 2 and all(not path.exists() for path in seen)


# ---- REQ-93 の14：取り消しと子のプロセスは、呼び出しごと ----
def test_two_calls_at_once_are_cancelled_one_by_one(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario(mode={"rag-index": "sleep_until_stdin_closed"}))
    service = fast_service(cli, index_timeout=30)
    signals = {name: threading.Event() for name in ("a", "b")}
    results: dict[str, str] = {}

    def run(name: str) -> None:
        try:
            service.index(CASE, cancel=signals[name])
            results[name] = "ok"
        except RagError as exc:
            results[name] = exc.code

    threads = {name: threading.Thread(target=run, args=(name,)) for name in signals}
    for thread in threads.values():
        thread.start()
    time.sleep(0.5)
    signals["a"].set()
    threads["a"].join(5)
    assert results == {"a": "cancelled"}  # b は動いたまま
    assert service.cases().rows  # 新しく始めた呼び出しが、ほかの取り消しの合図に当たらない・消さない
    assert threads["b"].is_alive()
    service.cancel()  # 窓を閉じるとき：残りを全部止める
    threads["b"].join(5)
    assert results == {"a": "cancelled", "b": "cancelled"}


def test_a_signal_set_before_the_call_stops_it(tmp_path):
    cli = make_cli(tmp_path / "bin", default_scenario(mode={"rag-index": "sleep_until_stdin_closed"}))
    signal = threading.Event()
    signal.set()
    with pytest.raises(RagError) as caught:
        fast_service(cli, index_timeout=30).index(CASE, cancel=signal)
    assert caught.value.code == "cancelled"
