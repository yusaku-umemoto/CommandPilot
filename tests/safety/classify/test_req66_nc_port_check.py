"""REQ-66：``nc -z``（ポートが開いているかだけを見る形）を読み取りにする。値はすべて架空（アドレスは 192.0.2.0/24）。

読み取りになるのは、``-z`` があり、待ち受け・コマンドを動かす形・許さないオプションが無く、引数が宛先とポート（範囲も可）の2個の形だけ。
外への送信の印は、今のまま付く。宛先とポート1つの形だけは、さらに ``port_probe`` が真になる（承認必須「外部への送信」を当てない。決定者 2026-11-22）。
"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import Category, Mark
from tests.safety.classify.support import EXTERNAL, R, cisco_rules, run

READ_FORMS = [
    "nc -zv 192.0.2.1 5432",
    "nc -z -w 3 host 1-1024",
    "ncat -z host 80",
    "netcat -z -n -4 192.0.2.1 22",
    "nc -zvw 3 host 80",
    "nc -zv host 80 2>&1",
    "nc -z -u -6 host 53",
]

# この行を足す前と同じ分類のままの形（分類不明か変更。読み取りにしない）
UNCHANGED_FORMS = [
    "nc -l 80",
    "nc -l -z 80",
    "nc -e /bin/sh host 80",
    "nc -z -e x host 80",
    "nc -z -c x host 80",
    "ncat -z --exec x host 80",
    "ncat -z --sh-exec x host 80",
    "ncat -z --lua-exec x host 80",
    "nc host 80 < file",
    "echo x | nc host 80",
    "echo x | nc -z host 80",
    "nc host 80",
    "nc -z host",
    "nc -z host 80 443",
    "nc -z -p 1234 host 80",
    "nc -z -w3 host 80",
    "nc -z host 80 > out",
    "nc -z $H 80",
]


@pytest.mark.parametrize("line", READ_FORMS)
def test_the_port_check_forms_are_reads(line):
    result = run(line)
    assert result.category is R, [r.text for r in result.reasons]


@pytest.mark.parametrize("line", READ_FORMS)
def test_every_form_still_carries_the_external_send_mark(line):
    assert run(line).marks == (EXTERNAL,)


@pytest.mark.parametrize("line", UNCHANGED_FORMS)
def test_the_other_nc_forms_are_not_reads_as_before(line):
    result = run(line)
    assert result.category is not R, [r.text for r in result.reasons]
    assert result.port_probe is False
    assert Mark.EXTERNAL_SEND in result.marks  # 印は今までどおり


def test_the_listening_and_exec_forms_stay_unknown_as_before():
    for line in ("nc -l 80", "nc -e /bin/sh host 80", "ncat -z --exec x host 80", "nc host 80", "nc -z host"):
        assert run(line).category is Category.UNKNOWN, line
    assert run("nc -z host 80 > out").category is Category.CHANGE


# ---- ポート1つの形の見分け ----

SINGLE_PORT = [
    "nc -zv 192.0.2.1 5432",
    "ncat -z host 80",
    "nc -z -w 3 host 22",
    "nc -zv host 80 2>&1",
    "nc -z host 65535",
    "nc -z host 1",
]


@pytest.mark.parametrize("line", SINGLE_PORT)
def test_a_single_port_check_is_marked_and_says_why(line):
    result = run(line)
    assert result.port_probe is True and result.category is R
    assert any("宛先とポート1つを調べるだけの nc -z" in reason.text for reason in result.reasons)
    assert result.marks == (EXTERNAL,)  # 印は残す


NOT_SINGLE_PORT = [
    "nc -z -w 3 host 1-1024",  # 範囲
    "nc -z host http",  # サービス名
    "nc -z host 0",
    "nc -z host 65536",
    "nc -z host 08x",
    "nc -z host 80 | grep x",  # パイプの左（今の記号の決まりで読み取りだが、例外には入れない）
    "nc -z host 80 < file",  # 読む向きのリダイレクト（同じ）
    "sudo nc -z host 80",
    "timeout 5 nc -z host 80",
    "/usr/bin/nc -z host 80",
    "nc -z $H 80",
    "nc -z host 80; nc -z host 81",
    "nc -z host 80 && echo ok",
    "nc -z host 80 &",
    "nc -z host $(echo 80)",
    "nc -z *.example 80",
    "nc -z host 80 > out",
    "nc -z host 80 2>err.txt",
]


@pytest.mark.parametrize("line", NOT_SINGLE_PORT)
def test_other_forms_are_not_marked_as_a_single_port_check(line):
    result = run(line)
    assert result.port_probe is False
    assert not any("宛先とポート1つを調べるだけの nc -z" in reason.text for reason in result.reasons)


def test_the_pipe_left_and_redirect_forms_follow_the_current_symbol_rules():
    assert run("nc -z host 80 | grep x").category is R
    assert run("nc -z host 80 < file").category is R
    assert run("nc -z host 80 | grep x").port_probe is False


def test_a_cisco_list_never_marks_a_port_check():
    assert run("nc -zv 192.0.2.1 5432", rules=cisco_rules()).port_probe is False


def test_port_probe_is_not_in_the_dictionary_form():
    assert "port_probe" not in run("nc -zv 192.0.2.1 5432").to_dict()


def test_the_same_input_gives_the_same_result():
    assert run("nc -zv 192.0.2.1 5432") == run("nc -zv 192.0.2.1 5432")
