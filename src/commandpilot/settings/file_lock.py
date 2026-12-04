"""ファイルのロック（排他）。Mac は ``fcntl``、Windows は ``msvcrt``。標準ライブラリだけ。

呼び出し回数の数えるファイル（llm/gateway/usage.py）と、作業記録の排他（tasks/record.py）が使う。
ロックは開いたファイルごと（同じプロセスの別のハンドルとも排他になる）。ロックを持ったまま落ちたときは、OS が放す。
"""

from __future__ import annotations

import sys
from typing import IO

if sys.platform == "win32":  # pragma: no cover - Windows だけ
    import msvcrt

    def lock(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)

    def unlock(handle: IO[bytes]) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def lock(handle: IO[bytes]) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)

    def unlock(handle: IO[bytes]) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
