"""設定の書き出し・取り込みの誤り（REQ-32）。"""

from __future__ import annotations


class TransferError(Exception):
    """書き出し・取り込みができない。``code`` は理由の種類、文は利用者向け（秘密・合言葉は入れない）。

    ``progress`` は、取り込みの途中で失敗したときの「どこまで変わったか」（空なら何も変わっていない）。
    """

    def __init__(self, code: str, message: str, progress: tuple[str, ...] = (), backup: str = "") -> None:
        self.code = code
        self.message = message
        self.progress = progress
        self.backup = backup
        super().__init__(message)
