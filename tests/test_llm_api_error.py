"""API のエラー文の掃除（api_error.py）。

DriftPilot からの写しとの違い：伏せ字の部品を直接呼ぶ代わりに、掃除の関数を外から渡す。
- 掃除の関数を渡さない（既定）と、エラーの文は出ない。待つ秒だけ残る（秘密が漏れない側）
- 関数を渡す（登録する）と、各行がその関数を通る
伏せ字そのものは REQ-03・REQ-04 でつなぐ。ここでは、渡した関数が呼ばれることだけを確かめる。値はすべて架空。
"""

from __future__ import annotations

import json

import pytest

from commandpilot.llm.clients import api_error
from commandpilot.llm.clients.api_error import (
    CUT_MARK,
    KEY_MARK,
    LONG_RUN_MARK,
    ApiErrorText,
    clean_api_message,
    for_display,
    from_body,
    from_json,
    register_line_scrubber,
    registered_line_scrubber,
)

KEY = "sk-TEST-KEY-ERR-0123456789-z9"
HEADERS = {"retry-after": "30"}
BODY = {"error": {"message": f"Incorrect API key: {KEY}\nsecond line", "code": "invalid_api_key"}}


@pytest.fixture(autouse=True)
def _no_scrubber_registered():
    """どのテストも、登録なし（既定）から始め、終わったら元に戻す。"""
    register_line_scrubber(None)
    yield
    register_line_scrubber(None)


def upper(line: str) -> str:
    return line.upper()


# --- 既定：掃除の関数が無ければ、文は出ない ---


def test_default_has_no_scrubber():
    assert registered_line_scrubber() is None


def test_without_a_scrubber_the_message_is_not_shown_but_the_wait_is_kept():
    error = from_json(BODY, HEADERS, api_key=KEY)
    assert error == ApiErrorText(None, 30)
    assert KEY not in repr(error)


def test_without_a_scrubber_and_without_a_wait_there_is_no_error_text_at_all():
    assert from_json(BODY, None, api_key=KEY) is None
    assert from_body(json.dumps(BODY).encode("utf-8"), None, api_key=KEY) is None


def test_without_a_scrubber_the_wait_is_read_from_the_body_path_too():
    error = from_body(json.dumps(BODY).encode("utf-8"), {"retry-after-ms": "1500"}, api_key=KEY)
    assert error == ApiErrorText(None, 2)


def test_clean_api_message_without_a_scrubber_returns_none():
    assert clean_api_message("普通の文", scrub=None) is None
    assert clean_api_message("普通の文", scrub=None, api_key=KEY) is None


def test_for_display_without_a_scrubber_drops_the_message_and_keeps_the_wait():
    assert for_display(ApiErrorText("文", 5), None) == ApiErrorText(None, 5)
    assert for_display(ApiErrorText("文", None), None) is None
    assert for_display(None, upper) is None


# --- 関数を渡すと、その関数を通る ---


def test_a_registered_scrubber_is_applied_to_each_line():
    register_line_scrubber(upper)
    assert registered_line_scrubber() is upper
    error = from_json({"message": "first line\nsecond line"}, HEADERS, api_key=None)
    assert error == ApiErrorText("FIRST LINE\nSECOND LINE", 30)


def test_the_scrubber_sees_each_line_separately_and_only_ten_lines():
    seen: list[str] = []

    def record(line: str) -> str:
        seen.append(line)
        return line

    text = "\n".join(f"line {i}" for i in range(15))
    assert clean_api_message(text, scrub=record).splitlines() == [f"line {i}" for i in range(10)]
    assert seen == [f"line {i}" for i in range(10)]


def test_the_key_is_replaced_before_the_scrubber_sees_the_line():
    seen: list[str] = []

    def record(line: str) -> str:
        seen.append(line)
        return line

    register_line_scrubber(record)
    error = from_json(BODY, None, api_key=KEY)
    assert error is not None and error.message is not None
    assert KEY not in error.message and KEY_MARK in error.message
    assert all(KEY not in line for line in seen)  # 関数に渡る前にキーは置き換わっている


def test_the_scrubber_result_is_cleaned_further_by_the_fixed_rules():
    long_word = "A" * 40
    assert clean_api_message(f"a   b\tc {long_word}", scrub=lambda line: line) == f"a b c {LONG_RUN_MARK}"
    words = ("word " * 150).strip()
    assert clean_api_message(words, scrub=lambda line: line) == words[:500] + CUT_MARK
    assert clean_api_message("a\u200bb\x07c", scrub=lambda line: line) == "abc"  # 見えない文字（Cf・Cc）は外す


def test_the_registration_applies_to_http_error_bodies():
    register_line_scrubber(lambda line: line.replace("secret-word", "<伏せ>"))
    raw = json.dumps({"error": {"message": "problem with secret-word here"}}).encode("utf-8")
    assert from_body(raw, None, api_key=None) == ApiErrorText("problem with <伏せ> here", None)


def test_for_display_runs_the_given_scrubber_again():
    shown = for_display(ApiErrorText("hello", 7), upper)
    assert shown == ApiErrorText("HELLO", 7)


# --- 掃除の関数が失敗したら、文は出ない ---


def test_a_failing_scrubber_means_no_message():
    def boom(line: str) -> str:
        raise RuntimeError("scrubber failed")

    register_line_scrubber(boom)
    assert from_json({"message": "some text"}, HEADERS, api_key=None) == ApiErrorText(None, 30)
    assert clean_api_message("some text", scrub=boom) is None
    assert for_display(ApiErrorText("some text", 3), boom) == ApiErrorText(None, 3)


def test_a_scrubber_returning_a_non_string_means_no_message():
    assert clean_api_message("some text", scrub=lambda line: None) is None  # type: ignore[arg-type,return-value]
    assert clean_api_message("some text", scrub=lambda line: 123) is None  # type: ignore[arg-type,return-value]


def test_a_failure_on_a_later_line_hides_the_whole_message():
    def second_line_fails(line: str) -> str:
        if "second" in line:
            raise ValueError("no")
        return line

    assert clean_api_message("first\nsecond", scrub=second_line_fails) is None


def test_the_repr_never_shows_the_message():
    assert KEY not in repr(ApiErrorText(f"text with {KEY}", 1))
    assert "文あり" in repr(ApiErrorText("text", 1)) and "文なし" in repr(ApiErrorText(None, 1))


# --- 登録の口は api_error の1か所だけ ---


def test_only_api_error_holds_the_scrubber():
    import re
    from pathlib import Path

    root = Path(api_error.__file__).resolve().parents[2]  # src/commandpilot
    holders = sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if re.search(r"^_line_scrubber\b", path.read_text(encoding="utf-8"), re.MULTILINE)  # 掃除の関数を入れる変数
    )
    assert holders == ["llm/clients/api_error.py"]
