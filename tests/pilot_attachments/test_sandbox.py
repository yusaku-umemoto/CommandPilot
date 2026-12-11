"""子プロセスで読む部分：時間切れ・メモリの上限・落ちた子・誤りの伝わり方。

Mac は親の見張り、Linux は RLIMIT_AS、Windows はジョブオブジェクト（印 windows。DELL での確かめは後）。
"""

from __future__ import annotations

import os
import sys
import time

import pytest

import pilot_attachments.api as api
from pilot_attachments import AttachmentError, ExtractOptions, Limits, extract
from pilot_attachments._sandbox import MAC_WATCH_INTERVAL, _mac_footprint, _run

from . import builders as b
from . import child_helpers as helpers

MIB = 1024 * 1024


def test_child_returns_a_value_from_another_process():
    pid = _run(helpers.current_pid, (), Limits())
    assert pid != os.getpid()
    assert _run(helpers.add, (2, 3), Limits()) == 5


def test_timeout_stops_a_child_that_never_ends():
    started = time.monotonic()
    with pytest.raises(AttachmentError) as caught:
        _run(helpers.sleep_forever, (), Limits(timeout_seconds=1))
    assert caught.value.code == "timeout"
    assert time.monotonic() - started < 24
    assert _run(helpers.add, (1, 1), Limits()) == 2  # 親は動き続ける


def test_attachment_error_in_the_child_arrives_unchanged():
    with pytest.raises(AttachmentError) as caught:
        _run(helpers.raise_attachment_error, (), Limits())
    assert caught.value.code == "encrypted"
    assert caught.value.params == {"detail": "from child"}


def test_unexpected_exception_in_the_child_is_worker_failed():
    with pytest.raises(AttachmentError) as caught:
        _run(helpers.raise_value_error, (), Limits())
    assert caught.value.code == "worker_failed"
    assert caught.value.params == {"exception": "ValueError"}


def test_child_that_dies_is_worker_failed():
    with pytest.raises(AttachmentError) as caught:
        _run(helpers.exit_abruptly, (), Limits())
    assert caught.value.code == "worker_failed"
    assert caught.value.params["exit_code"] == 3


@pytest.mark.skipif(sys.platform != "darwin", reason="Mac の見張り")
def test_mac_watch_stops_a_child_over_the_memory_limit_and_the_parent_keeps_running():
    assert MAC_WATCH_INTERVAL <= 0.05
    started = time.monotonic()
    with pytest.raises(AttachmentError) as caught:
        _run(helpers.allocate_gradually, (), Limits(memory_bytes=256 * MIB, timeout_seconds=20))
    assert caught.value.code == "memory_limit"
    assert time.monotonic() - started < 60
    # 親は止まらず、次の読み取りが通る
    document = extract("after.txt", b"still alive")
    assert document.sections[0].text == "still alive"


@pytest.mark.skipif(sys.platform != "darwin", reason="Mac だけ")
def test_mac_footprint_reads_a_process_size():
    used = _mac_footprint(os.getpid())
    assert used is not None and used > 10 * MIB


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux の RLIMIT_AS")
def test_linux_address_space_limit():
    with pytest.raises(AttachmentError) as caught:
        _run(helpers.allocate_at_once, (1500,), Limits(memory_bytes=512 * MIB))
    assert caught.value.code == "memory_limit"


@pytest.mark.windows
@pytest.mark.skipif(sys.platform != "win32", reason="Windows のジョブオブジェクト（DELL での確かめが後）")
def test_windows_job_object_limit():
    with pytest.raises(AttachmentError) as caught:
        _run(helpers.allocate_at_once, (1500,), Limits(memory_bytes=512 * MIB))
    assert caught.value.code == "memory_limit"
    assert extract("after.txt", b"still alive").sections


def test_extract_always_goes_through_a_child(monkeypatch):
    calls = []
    real = api._run

    def spy(function, args, limits):
        calls.append(function.__name__)
        return real(function, args, limits)

    monkeypatch.setattr(api, "_run", spy)
    document = extract("a.txt", b"hello world")
    assert calls == ["_extract_in_process"]
    assert document.kind == "text" and document.sections[0].text == "hello world"


def test_extract_default_options_and_bad_input_do_not_start_a_child(monkeypatch):
    def boom(*_args):
        raise AssertionError("子を起こしてはいけない")

    monkeypatch.setattr(api, "_run", boom)
    for name, data, code in (("a.txt", b"", "empty_file"), ("bad\u202e.txt", b"x", "invalid_name"), ("a.exe", b"x", "unsupported_type")):
        with pytest.raises(AttachmentError) as caught:
            extract(name, data)
        assert caught.value.code == code
    with pytest.raises(AttachmentError) as caught:
        extract("a.txt", b"x" * 101, ExtractOptions(limits=Limits(max_file_bytes=100)))
    assert caught.value.code == "file_too_large"


def test_extract_error_from_the_reading_reaches_the_caller():
    with pytest.raises(AttachmentError) as caught:
        extract("locked.pdf", b.encrypted_pdf())
    assert caught.value.code == "encrypted"


def test_extract_with_pdf_and_image_in_the_child():
    document = extract("p.pdf", b.pdf(["hello from the child"]), ExtractOptions(pdf_image_pages=(1,)))
    assert "hello from the child" in document.sections[0].text
    assert len(document.images) == 1
    image = extract("i.png", b.png()).images[0]
    assert image.mime in ("image/png", "image/jpeg")
