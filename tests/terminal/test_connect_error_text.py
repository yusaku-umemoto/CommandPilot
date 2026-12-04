"""つなげなかった理由の文：人が次に何を確かめればよいか分かる文にする（2026-11-20）。"""

from __future__ import annotations

import errno
import socket

import pytest

from commandpilot.terminal.connect_text import better_message, describe_connect_error


@pytest.mark.parametrize(
    ("exc", "word"),
    [
        (OSError(errno.EHOSTUNREACH, "No route to host"), "機器に届きません"),
        (ConnectionRefusedError(), "接続を断られました"),
        (socket.timeout(), "応答がありません"),
        (socket.gaierror(), "ホスト名が見つかりません"),
    ],
)
def test_the_reason_says_what_to_check(exc: BaseException, word: str) -> None:
    assert word in describe_connect_error(exc)


def test_an_unknown_error_keeps_the_old_text() -> None:
    assert describe_connect_error(ValueError()) == "接続できない（ValueError）"


def test_only_the_old_text_is_replaced() -> None:
    exc = RuntimeError("x")
    exc.__cause__ = ConnectionRefusedError()
    assert "接続を断られました" in better_message("接続できない（RuntimeError）", exc)
    assert better_message("SSH の方式が合わない（x）", exc) == "SSH の方式が合わない（x）"


def test_a_not_reached_error_is_tried_once_more_and_others_are_not() -> None:
    """2026-11-20：つながる前の「機器に届きません」だけ、1秒待って1回だけつなぎ直す（何も送っていない段階）。"""
    from commandpilot.terminal.errors import Unreachable
    from commandpilot.terminal.session import _with_one_retry

    calls: list[int] = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise Unreachable("connect_failed", "機器に届きません。電源を確かめてください（OSError）")
        return "link"

    assert _with_one_retry(flaky, sleep=lambda _s: None) == "link" and len(calls) == 2

    def refused():
        calls.append(1)
        raise Unreachable("connect_failed", "接続を断られました（ConnectionRefusedError）")

    calls.clear()
    try:
        _with_one_retry(refused, sleep=lambda _s: None)
    except Unreachable:
        pass
    assert len(calls) == 1
