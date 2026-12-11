"""CLI の外側の例外・検索語の区切り（バグ調査）。値はすべて架空。"""

from __future__ import annotations

import io

import pytest

from commandpilot.cli import attach_cmd, main as main_module
from commandpilot.pilot_call.rag import RagError
from commandpilot.settings.paths import ENV_DATA


def test_unexpected_exception_prints_no_traceback(tmp_path, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("/secret/path value")

    monkeypatch.setattr(main_module, "run_selfcheck", boom)
    out, err = io.StringIO(), io.StringIO()
    code = main_module.main(["selfcheck"], environ={ENV_DATA: str(tmp_path)}, stdout=out, stderr=err)
    text = err.getvalue()
    assert "/secret/path" not in text and "Traceback" not in text
    assert code == 2


def test_attach_terms_refuse_exotic_breaks():
    for text in ("a\x0bb", "a\x0cb", "a\x1db", "a\x85b", "a\u2028b"):
        with pytest.raises(RagError):
            attach_cmd._terms([text])
