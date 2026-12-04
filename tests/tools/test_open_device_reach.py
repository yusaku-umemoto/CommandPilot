"""機器を開く道具の失敗の見分け（REQ-67。tools/open_device.py）。「届かない」だけが経路 B へ進んでよい。

127.0.0.1 の偽の SSH サーバーと、偽の端末だけを使う。値はすべて架空。
"""

from __future__ import annotations

import pytest

from commandpilot.terminal.reach import Reach
from commandpilot.tools import open_device as od
from commandpilot.tools.open_device import OpenDeviceError, open_device, wait_for_prompt
from tests.terminal.fake_ssh_hosts import make_key, record_host_key
from tests.tools.test_open_device import (  # noqa: F401 - fixture として使う
    Secrets,
    closed_port,
    devices_of,
    fake_open,
    host,
    known,
    log_settings,
    ssh_device,
    telnet_device,
)


def test_a_closed_port_is_refused_so_unreachable(known, log_settings):
    class Gone:
        port = closed_port()

    device = ssh_device(Gone)
    with pytest.raises(OpenDeviceError) as caught:
        open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, ask_secret=Secrets(), prompt_timeout=3)
    assert caught.value.reach == Reach("refused", True)


def test_an_unrecorded_key_is_a_stop(host, known, log_settings):
    device = ssh_device(host)
    with pytest.raises(OpenDeviceError) as caught:
        open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, ask_secret=Secrets(), prompt_timeout=2)
    assert caught.value.reach == Reach("host_key_unknown", False)


def test_a_changed_key_is_a_stop(host, known, log_settings):
    record_host_key(known, host, device="core1")
    host.replace_host_key(make_key("ecdsa"))
    device = ssh_device(host)
    with pytest.raises(OpenDeviceError) as caught:
        open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, ask_secret=Secrets(), prompt_timeout=2)
    assert caught.value.reach == Reach("host_key_changed", False)


def test_a_wrong_password_is_a_stop(host, known, log_settings):
    record_host_key(known, host, device="core1")
    device = ssh_device(host)
    with pytest.raises(OpenDeviceError) as caught:
        open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, ask_secret=Secrets("Wrong-Pass-9"),
                    prompt_timeout=3)
    assert caught.value.reach == Reach("auth", False)


def test_a_bad_device_setting_has_no_reach(host, known, log_settings):
    device = ssh_device(host, username=None)
    with pytest.raises(OpenDeviceError) as caught:
        open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, ask_secret=Secrets(), prompt_timeout=2)
    assert caught.value.reach is None  # つなぐ前の誤り。経路 B へは進めない


def test_no_first_prompt_in_time_is_a_stop(known, log_settings):
    opener, made, fakes = fake_open("Welcome to fake linux\r\n")
    device = telnet_device()
    try:
        with pytest.raises(OpenDeviceError) as caught:
            open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, opener=opener, prompt_timeout=0.6,
                        quiet_seconds=0.05, poll_seconds=0.01)
        assert caught.value.kind == od.KIND_NO_PROMPT
        assert caught.value.reach == Reach("no_prompt", False)
    finally:
        for fake in fakes:
            fake.close()


def test_a_close_before_the_first_prompt_is_a_stop(known, log_settings):
    opener, made, fakes = fake_open("Welcome to fake linux\r\n")
    device = telnet_device()
    try:
        def closing(target, **kwargs):  # noqa: ANN001, ANN003, ANN202
            terminal = opener(target, **kwargs)
            terminal.fake.end()
            terminal.fake.session.close()
            return terminal

        with pytest.raises(OpenDeviceError) as caught:
            open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, opener=closing, prompt_timeout=3,
                        quiet_seconds=0.05, poll_seconds=0.01)
        assert caught.value.reach == Reach("other", False)
    finally:
        for fake in fakes:
            fake.close()


def test_the_wait_for_the_first_prompt_is_a_public_function():
    assert callable(wait_for_prompt) and "wait_for_prompt" in od.__all__


# ---- TCP の接続の待ち ----


def test_the_connect_timeout_is_given_to_the_opener_only_when_asked(known, log_settings):
    seen: list[dict] = []
    opener, made, fakes = fake_open("core1# ")

    def spy(target, **kwargs):  # noqa: ANN001, ANN003, ANN202
        seen.append(kwargs)
        return opener(target, **kwargs)

    device = telnet_device()
    try:
        for kwargs in ({}, {"connect_timeout": 5.0}):
            opened = open_device(devices_of(device), device, log_settings=log_settings, known_hosts=known, opener=spy,
                                 prompt_timeout=3, quiet_seconds=0.05, poll_seconds=0.01, **kwargs)
            opened.link.close()
    finally:
        for fake in fakes:
            fake.close()
    assert "connect_timeout" not in seen[0]  # 省いたとき（今までの呼び方）は何も足さない
    assert seen[1]["connect_timeout"] == 5.0
