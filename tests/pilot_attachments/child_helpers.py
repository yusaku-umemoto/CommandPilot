"""子プロセスの中で動かす関数（spawn した先から import できるよう、試験のファイルの外に置く）。"""

from __future__ import annotations

import os
import time

from pilot_attachments import AttachmentError


def add(a: int, b: int) -> int:
    return a + b


def sleep_forever() -> None:
    while True:
        time.sleep(0.05)


def allocate_gradually(step_mib: int = 8, limit_mib: int = 2048) -> str:
    """少しずつ確保して触る（実際に使うメモリを増やす）。止められなければ最後まで進んで "survived" を返す。"""
    held = []
    for _ in range(limit_mib // step_mib):
        held.append(bytearray(b"\x01") * (step_mib * 1024 * 1024))
        time.sleep(0.02)
    return "survived"


def allocate_at_once(mib: int) -> int:
    block = bytearray(b"\x01") * (mib * 1024 * 1024)
    return len(block)


def raise_attachment_error() -> None:
    raise AttachmentError("encrypted", {"detail": "from child"})


def raise_value_error() -> None:
    raise ValueError("boom")


def exit_abruptly() -> None:
    os._exit(3)


def current_pid() -> int:
    return os.getpid()
