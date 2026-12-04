"""試験の道具：擬似端末（pty）でシェルを開き、目印つきのコマンドを送って、合図を見つける部品で終了コードを読む（REQ-35）。

待ち時間の上限（``deadline``）は、この試験の道具の中だけに置く。製品の部品は時間で打ち切らない（ADR-0011 決定5）。
Windows には擬似端末が無いので使えない。
"""

from __future__ import annotations

import os
import select
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass

from commandpilot.terminal.completion import MarkerScanner, prepare

QUIET_SECONDS = 0.6  # 起動したあと、これだけ静かになったら入力できるとみなす（道具の中だけの値）
DEADLINE_SECONDS = 20.0  # 1コマンドを待つ上限（道具の中だけの値）


@dataclass(frozen=True)
class Outcome:
    command: str
    sent: str
    exit_code: int | None
    shown: str  # 画面へ渡す文字（合図を取り除いたもの）。エコーを含む


class PtyShell:
    def __init__(self, argv: Sequence[str], env: dict[str, str] | None = None) -> None:
        import pty  # Windows には無い

        self._master, slave = pty.openpty()
        self._process = subprocess.Popen(
            list(argv), stdin=slave, stdout=slave, stderr=slave, close_fds=True, start_new_session=True, env=env
        )
        os.close(slave)
        self._drain(QUIET_SECONDS)

    def _read(self, timeout: float) -> str:
        ready, _, _ = select.select([self._master], [], [], timeout)
        if not ready:
            return ""
        try:
            return os.read(self._master, 65536).decode("utf-8", errors="replace")
        except OSError:  # 子が終わった
            return ""

    def _drain(self, quiet: float) -> str:
        collected: list[str] = []
        end = time.monotonic() + DEADLINE_SECONDS
        while time.monotonic() < end:
            got = self._read(quiet)
            if not got:
                break
            collected.append(got)
        return "".join(collected)

    def run(self, command: str, shell: str) -> Outcome:
        """目印を付けて送り、自分の番号の合図が見つかるまで受け取る。付けない場合は ``exit_code`` が ``None``（受け取りは静かになるまで）。"""
        prepared = prepare(command, shell=shell)
        os.write(self._master, (prepared.text + "\r").encode("utf-8"))
        if prepared.marker_id is None:
            return Outcome(command, prepared.text, None, self._drain(QUIET_SECONDS))
        scanner = MarkerScanner(prepared.marker_id)
        shown: list[str] = []
        end = time.monotonic() + DEADLINE_SECONDS
        while time.monotonic() < end:
            got = self._read(0.2)
            if not got:
                continue
            result = scanner.feed(got)
            shown.append(result.text)
            if result.exit_code is not None:
                shown.append(self._drain(0.2))  # 合図のあとのプロンプトなども受け取っておく
                return Outcome(command, prepared.text, result.exit_code, "".join(shown))
        shown.append(scanner.flush())
        return Outcome(command, prepared.text, None, "".join(shown))

    def close(self) -> None:
        import signal

        try:
            os.killpg(self._process.pid, signal.SIGHUP)  # 対話のシェルは SIGTERM を無視するので、端末が切れた合図を送る
            self._process.wait(timeout=2)
        except Exception:  # noqa: BLE001 - 片づけなので、失敗しても試験の結果を隠さない
            self._process.kill()
        try:
            os.close(self._master)
        except OSError:
            pass
