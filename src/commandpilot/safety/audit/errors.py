"""監査ログの誤り（CommandPilot が書いた。写し元の AuditError を、新しい入口・保存の仕方に合わせて書き直した）。

文には場所・欄の名前・理由だけを入れ、値は入れない（秘密が文に混じらないため）。
"""

from __future__ import annotations

AUDIT_ERROR_CODES = frozenset({
    "unknown_kind",  # 知らない kind
    "payload_invalid",  # 欄が表に合わない
    "secret_field",  # 秘密の欄名
    "entrance_not_allowed",  # その kind をこの入口からは書けない
    "chain_broken",  # 最後の行が読めない（追記すると鎖が壊れるので書かない）
    "write_failed",  # 書けない
    "read_failed",  # 読めない
})


class AuditError(Exception):
    """監査ログを書く・読むときの誤り。`code` は `AUDIT_ERROR_CODES` のどれか。"""

    def __init__(self, code: str, message: str | None = None) -> None:
        if code not in AUDIT_ERROR_CODES:
            raise ValueError(f"知らない code: {code!r}")
        self.code = code
        super().__init__(message or code)
