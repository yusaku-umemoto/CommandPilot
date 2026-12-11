"""子プロセスの結果の受け渡し（pickle でなく JSON）・メモリの見張り・xlsx の負の番号（バグ調査）。"""

from __future__ import annotations

import sys

import pytest

from pilot_attachments import ExtractOptions, Limits, extract
from pilot_attachments import _sandbox
from pilot_attachments.types import Document, Image, Section, Source


def test_document_roundtrips_through_json():
    doc = Document("a.txt", "text", "ab", (Section("s1", Source("a.txt", line_start=1), "x"),), (Image("i1", Source("a.txt"), "image/png", b"\x00\xff", 1, 2),), ("w",))
    import json

    assert _sandbox._decode(json.loads(json.dumps(_sandbox._encode(("ok", doc))))) == ("ok", doc)


def test_decode_refuses_unknown_shapes():
    for bad in ({"$d": "Popen", "f": {}}, {"x": 1}, {"$b": 5}):
        with pytest.raises(ValueError):
            _sandbox._decode(bad)


def test_encode_refuses_arbitrary_objects():
    with pytest.raises(TypeError):
        _sandbox._encode(object())


def test_extract_still_works_through_the_child():
    assert extract("a.txt", b"hello").sections[0].text == "hello"


def test_exit_minus_nine_is_not_called_memory_limit_on_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    proc = type("P", (), {"exitcode": -9})()
    assert _sandbox._exit_failure(proc).code == "worker_failed"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux")
def test_linux_footprint_reads():
    import os

    assert _sandbox._linux_footprint(os.getpid()) > 1_000_000
