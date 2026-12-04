"""監査ログ（ハッシュの連鎖。ADR-0022 決定2）。追記だけで、消す口・書き換える口は無い。

書く口は `AuditLog.record`、読む口は `verify_audit_log`・`read_audit_log`・`audit_head`。kind の表は kinds.py。
canonical.py は ConvoyPilot から写した（vendor.toml）。それ以外は CommandPilot が書いた・書き直した。
"""

from commandpilot.safety.audit.audit import (
    BROKEN_KINDS,
    GENESIS_PREV_HASH,
    AuditChainResult,
    AuditEntry,
    AuditHead,
    AuditLog,
    AuditReading,
    AuditRecord,
    audit_head,
    chain_hash,
    read_audit_log,
    verify_audit_log,
)
from commandpilot.safety.audit.errors import AUDIT_ERROR_CODES, AuditError
from commandpilot.safety.audit.kinds import AUDIT_KINDS, ENTRANCES, KINDS

__all__ = [
    "AUDIT_ERROR_CODES",
    "AUDIT_KINDS",
    "BROKEN_KINDS",
    "ENTRANCES",
    "GENESIS_PREV_HASH",
    "KINDS",
    "AuditChainResult",
    "AuditEntry",
    "AuditError",
    "AuditHead",
    "AuditLog",
    "AuditReading",
    "AuditRecord",
    "audit_head",
    "chain_hash",
    "read_audit_log",
    "verify_audit_log",
]
