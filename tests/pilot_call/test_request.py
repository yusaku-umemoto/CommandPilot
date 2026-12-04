"""依頼のファイルの読み取りの、共通の部品（``pilot_call/request.py``）を直接呼ぶ（REQ-43）。値はすべて架空。

誤りの code は合意 v1.1 の標準。文には場所だけを書き、値は入れない。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from commandpilot.pilot_call import request as request_file
from commandpilot.pilot_call.request import Header, RequestError, parse_document, parse_header, parse_secret_flag, read_request_bytes

OPERATION = "records-list"


def parse_request(data: bytes, operation: str = OPERATION) -> Header:
    """どの操作も、この順で共通の部品を呼ぶ。"""
    document = parse_document(data)
    header = parse_header(document, operation)
    parse_secret_flag(document, operation)
    return header


def document(**more: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema": "pilot.call-request",
        "schema_version": "1",
        "operation": OPERATION,
        "caller": {"product": "ConvoyPilot", "version": "0.9.0", "correlation_id": "CP-20261117-0001"},
    }
    base.update(more)
    return base


def parse(doc: dict[str, Any]):
    return parse_request(json.dumps(doc, ensure_ascii=False).encode("utf-8"))


def with_id(correlation_id: Any) -> dict[str, Any]:
    return document(caller={"product": "ConvoyPilot", "version": "0.9.0", "correlation_id": correlation_id})


def code_of(doc: dict[str, Any] | bytes) -> str:
    data = doc if isinstance(doc, bytes) else json.dumps(doc, ensure_ascii=False).encode("utf-8")
    with pytest.raises(RequestError) as caught:
        parse_request(data)
    return caught.value.code


# --- 標準の code ---


def test_a_good_request_is_read():
    request = parse(document())
    assert request.correlation_id == "CP-20261117-0001" and request.product == "ConvoyPilot"


def test_the_old_code_is_gone():
    assert not hasattr(request_file, "CODE_INVALID")


def test_a_missing_file_is_request_not_found(tmp_path: Path):
    with pytest.raises(RequestError) as caught:
        read_request_bytes(tmp_path / "nothing.json")
    assert caught.value.code == "request_not_found"


def test_a_file_under_a_file_is_request_not_found(tmp_path: Path):
    parent = tmp_path / "plain.txt"
    parent.write_text("x", encoding="utf-8")
    with pytest.raises(RequestError) as caught:
        read_request_bytes(parent / "request.json")
    assert caught.value.code == "request_not_found"


def test_a_folder_is_request_invalid(tmp_path: Path):
    with pytest.raises(RequestError) as caught:
        read_request_bytes(tmp_path)
    assert caught.value.code == "request_invalid"


def test_too_large_is_request_too_large():
    assert code_of(b" " * (1024 * 1024 + 1)) == "request_too_large"


@pytest.mark.parametrize("data", [b"\xef\xbb\xbf{}", b"\xff\xfe", b"{ not json", b"[]", b"123"])
def test_broken_content_is_request_invalid(data: bytes):
    assert code_of(data) == "request_invalid"


def test_schema_version_other_than_1_is_unsupported_schema_version():
    assert code_of(document(schema_version="2")) == "unsupported_schema_version"
    assert code_of(document(schema_version="")) == "unsupported_schema_version"


@pytest.mark.parametrize("value", [1, None, ["1"], True])
def test_schema_version_that_is_not_text_is_request_invalid(value):
    assert code_of(document(schema_version=value)) == "request_invalid"


def test_schema_version_missing_is_request_invalid():
    doc = document()
    del doc["schema_version"]
    assert code_of(doc) == "request_invalid"


@pytest.mark.parametrize("name", ["compare", "probe", "nothing", "", "Records-List", "investigate"])
def test_operation_other_than_the_called_one_is_operation_mismatch(name: str):
    assert code_of(document(operation=name)) == "operation_mismatch"


def test_operation_is_compared_with_the_called_operation():
    request = parse_request(json.dumps(document(operation="probe")).encode("utf-8"), "probe")
    assert request.correlation_id == "CP-20261117-0001"
    with pytest.raises(RequestError) as caught:
        parse_request(json.dumps(document()).encode("utf-8"), "probe")
    assert caught.value.code == "operation_mismatch"


@pytest.mark.parametrize("value", [1, None, ["records-list"]])
def test_operation_that_is_not_text_is_request_invalid(value):
    assert code_of(document(operation=value)) == "request_invalid"


def test_secret_on_stdin_true_is_secret_not_supported_and_other_values_are_request_invalid():
    assert code_of(document(secret_on_stdin=True)) == "secret_not_supported"
    assert code_of(document(secret_on_stdin="yes")) == "request_invalid"
    assert code_of(document(secret_on_stdin=1)) == "request_invalid"
    assert parse(document(secret_on_stdin=False)).product == "ConvoyPilot"


def test_other_shape_errors_are_request_invalid():
    assert code_of(document(schema="other.request")) == "request_invalid"
    assert code_of(document(caller="x")) == "request_invalid"


# --- correlation_id の字 ---


@pytest.mark.parametrize("correlation_id", ["CP-20261117-0001", "a.b_c:d-e", "A", "0", "a" * 128, "-", ":", "."])
def test_correlation_ids_that_pass(correlation_id: str):
    assert parse(with_id(correlation_id)).correlation_id == correlation_id


@pytest.mark.parametrize(
    "correlation_id",
    [
        "",
        "a" * 129,
        "has space",
        " lead",
        "a/b",
        "back\\slash",
        "日本語-001",
        "tab\there",
        "line\nbreak",
        "trailing\n",  # 末尾の改行も通さない
        "nul\x00x",
        "del\x7fx",
        "１２３",  # 全角の数字は英数字とみなさない
        "ａｂｃ",
        "é",
        123,
        None,
        ["a"],
    ],
)
def test_correlation_ids_that_do_not_pass(correlation_id: Any):
    with pytest.raises(RequestError) as caught:
        parse(with_id(correlation_id))
    assert caught.value.code == "request_invalid"
    assert "caller.correlation_id" in caught.value.message  # 場所は書く
    if isinstance(correlation_id, str) and correlation_id.strip():
        assert correlation_id.strip() not in caught.value.message  # 値は書かない


def test_correlation_id_missing_is_request_invalid():
    assert code_of(document(caller={"product": "ConvoyPilot", "version": "0.9.0"})) == "request_invalid"


def test_messages_never_contain_the_given_values():
    secret = "SECRET-VALUE-0123"
    for doc in (
        document(schema=secret),
        document(schema_version=secret),
        document(operation=secret),
        document(caller={"product": secret * 20, "version": "1", "correlation_id": "x"}),
        with_id(secret + "/"),
    ):
        with pytest.raises(RequestError) as caught:
            parse(doc)
        assert secret not in caught.value.message
