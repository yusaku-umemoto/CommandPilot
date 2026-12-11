"""クリップボードを Python の側で読む（REQ-31）。偽の AppKit と偽の Windows の API で、読む・空・文字でない・開けない、を確かめる。
本物のクリップボードを読むテストは ``ui`` の印（既定では流れない）。"""

from __future__ import annotations

import sys
import types

import pytest

from commandpilot.gui import clipboard
from commandpilot.gui.clipboard import read_clipboard_text, read_mac, read_windows


# ---- Mac（AppKit の NSPasteboard） ----


def fake_appkit(value, *, fail: bool = False):
    calls: list[str] = []

    class Board:
        def stringForType_(self, kind):
            calls.append(f"stringForType_:{kind}")
            if fail:
                raise RuntimeError("pasteboard unavailable")
            return value

    class NSPasteboard:
        @staticmethod
        def generalPasteboard():
            calls.append("generalPasteboard")
            return Board()

    module = types.SimpleNamespace(NSPasteboard=NSPasteboard, NSPasteboardTypeString="public.utf8-plain-text")
    return module, calls


def test_mac_reads_the_string_type_of_the_general_pasteboard():
    module, calls = fake_appkit("show version\nshow clock\n")
    assert read_mac(lambda: module) == "show version\nshow clock\n"  # 複数行の文字
    assert calls == ["generalPasteboard", "stringForType_:public.utf8-plain-text"]


@pytest.mark.parametrize("value", [None])
def test_mac_returns_none_when_no_string_is_on_the_pasteboard(value):
    module, _calls = fake_appkit(value)
    assert read_mac(lambda: module) is None


def test_mac_returns_none_when_appkit_is_missing_or_fails():
    assert read_mac(lambda: None) is None  # pyobjc が入っていない
    module, _calls = fake_appkit("x", fail=True)
    assert read_mac(lambda: module) is None


def test_the_module_loads_without_appkit_and_loading_it_is_lazy():
    assert clipboard._load_appkit is not None  # AppKit は関数の中で読む（モジュールを読み込むだけでは読まない）
    with open(clipboard.__file__, encoding="utf-8") as handle:
        source = handle.read()
    head = source.split("def _load_appkit")[0]
    assert "import AppKit" not in head


# ---- Windows（クリップボードの API） ----


class FakeWindowsApi:
    def __init__(self, text: str | None, *, open_after: int = 0, fail_read: bool = False) -> None:
        self.text = text
        self.opened = 0
        self.closed = 0
        self.open_attempts = 0
        self._open_after = open_after
        self._fail_read = fail_read

    def open_clipboard(self) -> bool:
        self.open_attempts += 1
        if self.open_attempts <= self._open_after:
            return False  # ほかのソフトが開いている
        self.opened += 1
        return True

    def close_clipboard(self) -> None:
        self.closed += 1

    def read_unicode_text(self) -> str | None:
        if self._fail_read:
            raise OSError("cannot read")
        return self.text


def test_windows_opens_reads_unicode_text_and_always_closes():
    api = FakeWindowsApi("貼り付け\r\n二行目\r\n")
    assert read_windows(api) == "貼り付け\r\n二行目\r\n"
    assert (api.opened, api.closed) == (1, 1)


def test_windows_retries_a_few_times_while_another_program_has_the_clipboard_open():
    waits: list[float] = []
    api = FakeWindowsApi("x", open_after=3)
    assert read_windows(api, attempts=5, wait_seconds=0.01, sleep=waits.append) == "x"
    assert api.open_attempts == 4 and waits == [0.01, 0.01, 0.01]
    assert api.closed == 1


def test_windows_gives_up_when_it_cannot_open_and_closes_nothing():
    api = FakeWindowsApi("x", open_after=99)
    assert read_windows(api, attempts=3, wait_seconds=0, sleep=lambda _s: None) is None
    assert api.open_attempts == 3 and api.closed == 0


def test_windows_returns_none_when_there_is_no_text_and_still_closes():
    api = FakeWindowsApi(None)  # 文字でないもの（画像など）が入っている
    assert read_windows(api) is None and api.closed == 1
    failing = FakeWindowsApi("x", fail_read=True)
    assert read_windows(failing) is None and failing.closed == 1


# ---- 入口 ----


def test_read_clipboard_text_picks_the_reader_by_os_and_turns_empty_into_none(monkeypatch):
    monkeypatch.setattr(clipboard, "read_mac", lambda: "from mac")
    monkeypatch.setattr(clipboard, "read_windows", lambda: "from windows")
    assert read_clipboard_text("darwin") == "from mac"
    assert read_clipboard_text("win32") == "from windows"
    assert read_clipboard_text("linux") is None  # ほかの OS は「読めない」
    monkeypatch.setattr(clipboard, "read_mac", lambda: "")
    assert read_clipboard_text("darwin") is None  # 空は None


def test_the_default_platform_is_the_running_os(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(clipboard, "read_mac", lambda: seen.append("mac") or "m")
    monkeypatch.setattr(clipboard, "read_windows", lambda: seen.append("win") or "w")
    monkeypatch.setattr(sys, "platform", "darwin")
    assert read_clipboard_text() == "m" and seen == ["mac"]


@pytest.mark.ui
@pytest.mark.skipif(sys.platform != "darwin", reason="本物の NSPasteboard は Mac だけ")
def test_the_real_mac_pasteboard_can_be_read_without_error():
    """本物のクリップボードを読む（窓を開くテストと同じ ui の印）。中身は何でもよい：例外にならず、文字か None が返る。"""
    value = read_clipboard_text("darwin")
    assert value is None or isinstance(value, str)
