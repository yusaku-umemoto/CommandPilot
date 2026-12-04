"""REQ-84：apt・apt-get の「試しに流すだけ」のオプションつきは参照系（同梱の一覧）。付いていない形・設定を変えるオプションつきは今までどおり変更。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import Category
from tests.safety.classify.support import run


@pytest.mark.parametrize(
    "line",
    [
        "apt-get -s install squid",
        "apt-get --simulate install squid",
        "apt install -s squid",
        "apt-get -qs install squid",
        "apt-get --dry-run upgrade",
        "apt-get --just-print remove squid",
        "apt-get -y -s install squid",
        "apt-get -s --target-release stable install squid",
        "apt-get -s --no-install-recommends install squid",
        "apt-get --recon dist-upgrade",
        "apt-get --no-act purge squid",
        "apt-get -s autoremove",
    ],
)
def test_simulate_is_read(line: str) -> None:
    assert run(line).category is Category.READ


def test_plain_install_stays_change() -> None:
    assert run("apt-get install squid").category is Category.CHANGE
    assert run("apt install squid").category is Category.CHANGE


@pytest.mark.parametrize(
    "line",
    [
        "apt-get -s -o APT::Get::Simulate=false install squid",
        "apt-get -o Dir::Etc=/tmp -s install squid",
        "apt-get -s -c /tmp/apt.conf install squid",
        "apt-get -s -d install squid",
        "apt-get -s update",
        "apt-get -s clean",
        "apt-get -s install squid; rm -rf /tmp/x",
        "apt-get -s install squid && apt-get install squid",
        "apt-get install -s no squid",
        "apt-get install -s false -y squid",
        "apt install --simulate off squid",
        "apt-get --simulate=false install squid",
        "apt-get install --dry-run=no squid",
        "apt-get -ts -y install squid",
        "apt-get -s -t stable install squid",
        "apt-get install -s No squid",
        "apt-get install --just-print disable squid",
        "apt-get install --recon 0 squid",
        "apt-get --no-act=Off install squid",
        "apt-get install -s 00 squid",
        "apt-get install -s 0x0 squid",
        "apt-get install -s +0 squid",
        "apt-get install -s 000 -y squid",
        "apt-get install -s 4294967296 squid",
        'apt-get install -s " 0" squid',
        "apt install --dry-run 0X0 squid",
        "apt-get install -s 0b0 squid",
        'apt-get install -s " -0" squid',
    ],
)
def test_not_read(line: str) -> None:
    assert run(line).category is not Category.READ


def test_simulate_reason_names_the_file() -> None:
    result = run("apt-get -s install squid")
    assert any(reason.source == "linux.yaml" and reason.section == "参照系" for reason in result.reasons)
