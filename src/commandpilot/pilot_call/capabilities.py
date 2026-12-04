"""``pilot-call capabilities`` の中身（シリーズの合意 3章）。できる操作・版・受け付ける ``llm`` の値を JSON 1つで返す。

作業の記録の退避の4つの操作（合意 v1.2 の12章。REQ-61）は LLM を使わないので、``llm`` は ``["off"]`` だけ（``allowed`` は ``llm_not_supported``）。
扱う種類（``categories``）は ``work_records`` だけ（作業記録と端末ログ。監査ログは書き出すが消さない）。
CommandPilot の操作は秘密を受けないので、``secret_on_stdin`` は書かない。標準エラーには何も書かない（合意 v1.1 の11章の5）。
"""

from __future__ import annotations

from typing import Any

from commandpilot import PRODUCT_NAME, __version__

PROTOCOL_VERSIONS = [1]
RECORDS_OPERATION_NAMES = ("records-list", "records-export", "records-delete", "records-import")
RECORDS_CATEGORIES = ["work_records"]


def capabilities() -> dict[str, Any]:
    operations: dict[str, Any] = {}
    for name in RECORDS_OPERATION_NAMES:
        operations[name] = {
            "protocol_versions": list(PROTOCOL_VERSIONS),
            "kind": "task",
            "llm": ["off"],
            "categories": list(RECORDS_CATEGORIES),
        }
    return {"product": PRODUCT_NAME, "version": __version__, "operations": operations}
