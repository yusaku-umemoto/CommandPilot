"""作業の記録の退避の4つの操作の ``result`` の行の ``summary`` を組み立てる（REQ-61、合意 v1.2 の12.4）。

``summary.categories`` は種類ごとの表。ファイルの名前は入れない（種類ごとの件数と大きさだけ）。

- ``records-list``：``count``・``bytes``・``where``（場所の説明。フォルダの絶対パスは入れない）・``deletable_count``・``kept_count``・``in_use_count``
  （``in_use_count`` は足した項目。知らない項目は読み飛ばす決まりなので、呼ぶ側の邪魔にならない。``count`` は ``deletable_count`` ＋ ``kept_count`` ＋ ``in_use_count``）
- ``records-export``：``count``・``bytes``（ZIP に入れた分）・``skipped``（読めなくて入れなかった数）
- ``records-delete``：``deleted``・``kept``（``{"count": 数, "codes": {code: 数}}``）・``in_use``・``trash_unavailable``・``changed``
- ``records-import``：``restored``・``same``・``renamed``・``skipped``
- 知らない種類を頼まれたときは、その種類を ``{"status": "skipped", "code": "category_not_supported"}`` にして続ける（断らない）
"""

from __future__ import annotations

from typing import Any

from commandpilot.flows.pilot_records import (
    CATEGORY,
    CODE_CATEGORY_NOT_SUPPORTED,
    DeleteData,
    ExportData,
    ImportData,
    ListData,
    RecordsOutcome,
)

WHERE_DEFAULT = (
    "作業記録（データのフォルダの tasks）・端末ログ（データのフォルダの logs）・監査ログ（データのフォルダの audit。写しを書き出すだけで、消しません）"
)
WHERE_CUSTOM = (
    "作業記録（データのフォルダの tasks）・端末ログ（設定した端末ログの置き場所。CommandPilot が書いたものだけ）・"
    "監査ログ（データのフォルダの audit。写しを書き出すだけで、消しません）"
)


def _skipped_categories(outcome: RecordsOutcome) -> dict[str, Any]:
    return {name: {"status": "skipped", "code": CODE_CATEGORY_NOT_SUPPORTED} for name in outcome.unsupported}


def result_summary(outcome: RecordsOutcome) -> dict[str, Any]:
    """result の行の summary。扱う種類（work_records）が頼まれていなければ、その表は入れない。"""
    categories: dict[str, Any] = {}
    data = outcome.data
    if isinstance(data, ListData) and outcome.selected:
        categories[CATEGORY] = {
            "count": data.count,
            "bytes": data.bytes,
            "where": WHERE_CUSTOM if data.custom_log_dir else WHERE_DEFAULT,
            "deletable_count": data.deletable,
            "kept_count": data.kept,
            "in_use_count": data.in_use,
        }
    elif isinstance(data, ExportData) and outcome.selected:
        categories[CATEGORY] = {"count": data.count, "bytes": data.bytes, "skipped": data.skipped}
    elif isinstance(data, DeleteData) and outcome.selected:
        categories[CATEGORY] = {
            "deleted": data.deleted,
            "kept": {"count": data.kept_count, "codes": dict(sorted(data.kept.items()))},
            "in_use": data.in_use,
            "trash_unavailable": data.trash_unavailable,
            "changed": data.changed,
        }
    elif isinstance(data, ImportData):
        for name, table in data.categories.items():
            categories[name] = {key: table[key] for key in ("restored", "same", "renamed", "skipped")}
    categories.update(_skipped_categories(outcome))
    return {"categories": categories}


__all__ = ["WHERE_CUSTOM", "WHERE_DEFAULT", "result_summary"]
