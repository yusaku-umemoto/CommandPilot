"""pilot-call のテストの共通の道具（REQ-29・REQ-61）。値はすべて架空。依頼のファイルは一時フォルダに作る。"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Any

from commandpilot.cli.main import main
from commandpilot.pilot_call.stdin_watch import StdinWatch
from commandpilot.settings.paths import ENV_DATA


def write_request(path: Path, document: dict[str, Any] | bytes) -> Path:
    path.write_bytes(document if isinstance(document, bytes) else json.dumps(document, ensure_ascii=False).encode("utf-8"))
    return path


class OpenStdin:
    """開いたままの標準入力（パイプ）。close_writer() で閉じる（止める合図）。"""

    def __init__(self) -> None:
        read_fd, write_fd = os.pipe()
        self.reader = os.fdopen(read_fd, "r", encoding="utf-8")
        self._writer = os.fdopen(write_fd, "w", encoding="utf-8")
        self._writer_closed = False

    def close_writer(self) -> None:
        if not self._writer_closed:
            self._writer_closed = True
            self._writer.close()

    def close(self) -> None:
        self.close_writer()
        self.reader.close()


class WatchHolder:
    """見張り役を取り出して、閉じられた印が立つのを待てるようにする（時間に頼らない）。"""

    def __init__(self) -> None:
        self.watch: StdinWatch | None = None

    def factory(self, stream: Any) -> StdinWatch:
        self.watch = StdinWatch(stream)
        return self.watch

    def wait_closed(self, timeout: float = 10.0) -> bool:
        assert self.watch is not None
        return self.watch.wait_closed(timeout)


def run_cli(
    argv: list[str], root: Path, *, stdin: OpenStdin | None = None, holder: WatchHolder | None = None
) -> tuple[int, str, str]:
    """main を呼ぶ。標準入力は、渡さなければ開いたままのパイプ。(終了コード、標準出力、標準エラー)。"""
    own = stdin is None
    stream = stdin or OpenStdin()
    out, err = io.StringIO(), io.StringIO()
    try:
        code = main(
            argv,
            environ={ENV_DATA: str(root)},
            stdout=out,
            stderr=err,
            stdin=stream.reader,
            stdin_watch_factory=(holder or WatchHolder()).factory,
        )
    finally:
        if own:
            stream.close()
    return code, out.getvalue(), err.getvalue()


def lines_of(out: str) -> list[dict[str, Any]]:
    """標準出力の行。どの行も1つの JSON。"""
    return [json.loads(line) for line in out.splitlines()]
