"""作業の記録の退避の4つの操作の依頼のファイルの読み取り（``pilot_call/records_request.py``）を直接呼ぶ（REQ-61）。値はすべて架空。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from commandpilot.pilot_call.records_request import RecordsRequest, parse_records_request, read_records_request
from commandpilot.pilot_call.request import RequestError

ABS = "/tmp/pilot-records"
CALLER = {"product": "PartsPilot", "version": "0.5.0", "correlation_id": "PP-20261121-0001"}


def document(operation: str, **more: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"schema": "pilot.call-request", "schema_version": "1", "operation": operation, "caller": dict(CALLER)}
    base.update(more)
    return base


def parse(operation: str, doc: dict[str, Any] | bytes) -> RecordsRequest:
    data = doc if isinstance(doc, bytes) else json.dumps(doc, ensure_ascii=False).encode("utf-8")
    return parse_records_request(data, operation)


def code_of(operation: str, doc: dict[str, Any] | bytes) -> str:
    with pytest.raises(RequestError) as caught:
        parse(operation, doc)
    return caught.value.code


# --- 正しい形 ---


def test_list_with_nothing_else_is_valid_and_means_all_categories():
    request = parse("records-list", document("records-list"))
    assert request == RecordsRequest("records-list", "PartsPilot", "0.5.0", "PP-20261121-0001")
    assert request.categories is None


def test_inputs_may_be_missing_null_or_empty_for_list_export_delete():
    for operation, extra in (("records-list", {}), ("records-export", {"output_dir": ABS}),
                             ("records-delete", {"params": {"method": "delete", "categories": ["work_records"]}})):
        for inputs in ({}, {"inputs": None}, {"inputs": []}):
            parse(operation, document(operation, **extra, **inputs))


def test_categories_are_read_and_deduplicated():
    request = parse("records-list", document("records-list", params={"categories": ["work_records", "app_logs", "work_records"]}))
    assert request.categories == ("work_records", "app_logs")


def test_export_reads_the_output_dir():
    request = parse("records-export", document("records-export", output_dir=ABS))
    assert request.output_dir == Path(ABS)


def test_delete_reads_method_manifest_and_categories():
    request = parse("records-delete", document("records-delete", params={"method": "trash", "manifest": ABS + "/manifest.json"}))
    assert request.method == "trash" and request.manifest == Path(ABS + "/manifest.json") and request.categories is None
    request = parse("records-delete", document("records-delete", params={"method": "delete", "categories": ["work_records"]}))
    assert request.method == "delete" and request.manifest is None and request.categories == ("work_records",)
    request = parse("records-delete", document("records-delete", params={"method": "delete", "manifest": ABS + "/m.json", "categories": ["work_records"]}))
    assert request.manifest is not None and request.categories == ("work_records",)


def test_import_reads_the_part():
    request = parse("records-import", document("records-import", inputs=[{"role": "part", "path": ABS + "/CommandPilot.zip"}]))
    assert request.part == Path(ABS + "/CommandPilot.zip")


def test_unknown_params_and_fields_are_ignored():
    parse("records-list", document("records-list", params={"anything": 1}, extra_field=[1, 2]))


def test_llm_off_is_accepted_explicitly():
    parse("records-list", document("records-list", llm="off"))


def test_read_records_request_reads_a_file(tmp_path: Path):
    path = tmp_path / "request.json"
    path.write_text(json.dumps(document("records-list")), encoding="utf-8")
    assert read_records_request(path, "records-list").correlation_id == "PP-20261121-0001"
    with pytest.raises(RequestError) as caught:
        read_records_request(tmp_path / "none.json", "records-list")
    assert caught.value.code == "request_not_found"


# --- 共通の誤り ---


@pytest.mark.parametrize("llm", ["allowed", "ALLOWED", "on", ""])
def test_llm_other_than_off_is_llm_not_supported(llm: str):
    assert code_of("records-list", document("records-list", llm=llm)) == "llm_not_supported"


def test_llm_that_is_not_text_is_request_invalid():
    assert code_of("records-list", document("records-list", llm=1)) == "request_invalid"


def test_secret_on_stdin_true_is_secret_not_supported():
    assert code_of("records-list", document("records-list", secret_on_stdin=True)) == "secret_not_supported"
    assert code_of("records-list", document("records-list", secret_on_stdin="no")) == "request_invalid"


def test_operation_mismatch_and_schema_version():
    assert code_of("records-list", document("records-export")) == "operation_mismatch"
    assert code_of("records-list", {**document("records-list"), "schema_version": "2"}) == "unsupported_schema_version"
    assert code_of("records-list", {**document("records-list"), "schema_version": 1}) == "request_invalid"
    assert code_of("records-list", {**document("records-list"), "schema": "other"}) == "request_invalid"


@pytest.mark.parametrize("caller", [None, [], {}, {"product": "", "version": "1", "correlation_id": "x"},
                                    {"product": "P", "version": "1", "correlation_id": "has space"},
                                    {"product": "P", "version": "1", "correlation_id": "a" * 129}])
def test_a_wrong_caller_is_request_invalid(caller):
    assert code_of("records-list", {**document("records-list"), "caller": caller}) == "request_invalid"


@pytest.mark.parametrize("data", [b"", b"[]", b"\xef\xbb\xbf{}", b"\xff\xfe", b"{not json"])
def test_a_broken_file_is_request_invalid(data: bytes):
    assert code_of("records-list", data) == "request_invalid"


def test_a_file_over_1mib_is_request_too_large():
    assert code_of("records-list", b" " * (1024 * 1024 + 1)) == "request_too_large"


# --- 操作ごとの誤り ---


@pytest.mark.parametrize("categories", [[], "work_records", ["Work_Records"], ["work-records"], [1], [""], ["a" * 33], ["x"] * 17, {"a": 1}])
def test_wrong_categories_are_request_invalid(categories):
    assert code_of("records-list", document("records-list", params={"categories": categories})) == "request_invalid"


def test_wrong_params_shape_is_request_invalid():
    assert code_of("records-list", document("records-list", params=[])) == "request_invalid"
    assert code_of("records-list", document("records-list", params="x")) == "request_invalid"


@pytest.mark.parametrize("operation", ["records-list", "records-export", "records-delete"])
@pytest.mark.parametrize("inputs", [[{"role": "part", "path": ABS + "/x.zip"}], "x", {"a": 1}])
def test_inputs_are_refused_for_list_export_delete(operation: str, inputs):
    extra = {"output_dir": ABS} if operation == "records-export" else {}
    params = {"method": "delete", "categories": ["work_records"]} if operation == "records-delete" else None
    doc = document(operation, inputs=inputs, **extra)
    if params:
        doc["params"] = params
    assert code_of(operation, doc) == "request_invalid"


@pytest.mark.parametrize("output_dir", [None, "", "relative/dir", 5, "/tmp/\x00x"])
def test_export_needs_an_absolute_output_dir(output_dir):
    doc = document("records-export")
    if output_dir is not None:
        doc["output_dir"] = output_dir
    assert code_of("records-export", doc) == "request_invalid"


@pytest.mark.parametrize("params", [None, {}, {"method": "erase", "categories": ["work_records"]}, {"method": "delete"},
                                    {"categories": ["work_records"]}, {"method": "delete", "manifest": "relative.json"},
                                    {"method": "delete", "manifest": 5}, {"method": 1, "categories": ["work_records"]}])
def test_delete_needs_a_valid_method_and_manifest_or_categories(params):
    doc = document("records-delete")
    if params is not None:
        doc["params"] = params
    assert code_of("records-delete", doc) == "request_invalid"


@pytest.mark.parametrize("inputs", [None, [], "x", [{"role": "part"}], [{"role": "part", "path": "relative.zip"}], [{"role": "log", "path": ABS + "/x.zip"}],
                                    [{"role": "part", "path": ABS + "/a.zip"}, {"role": "part", "path": ABS + "/b.zip"}], ["x"]])
def test_import_needs_exactly_one_part(inputs):
    doc = document("records-import")
    if inputs is not None:
        doc["inputs"] = inputs
    assert code_of("records-import", doc) == "request_invalid"


def test_error_messages_do_not_echo_values():
    secret = "SECRET-VALUE-123"
    for operation, doc in (("records-list", document("records-list", params={"categories": [secret]})),
                           ("records-export", document("records-export", output_dir=secret)),
                           ("records-delete", document("records-delete", params={"method": secret})),
                           ("records-import", document("records-import", inputs=[{"role": secret, "path": secret}]))):
        with pytest.raises(RequestError) as caught:
            parse(operation, doc)
        assert secret not in caught.value.message
