"""Cisco IOS・IOS-XE（機種 cisco-ios）の分類（ADR-0014・ADR-0030。REQ-47）。値はすべて架空（アドレスは 192.0.2.0/24）。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import classify, classify_batch
from tests.safety.classify.support import C, D, EXTERNAL, HEAVY, LOSS, NEVER, R, U, cisco_rules, default_rules, run_cisco


def _eligible(line: str, mode: str | None = None) -> bool:
    return run_cisco(line, mode).judge_eligible


# ---- 読み取り ----


@pytest.mark.parametrize("line", [
    "show version",
    "show ip interface brief | include up",
    "show running-config | section interface",
    "terminal length 0",
    "display version",
    "sh run",
    "sh ip int br | i up",
    "sho ver",
    "sh run | sec interface",
    "term len 0",
    "ter len 0",
    "term wid 0",
    "show running-config | include write",  # 引数には当てない
    "show clock",
    "SHOW VERSION",
    "sh run | beg interface | exc !",
    "disp version",
])
def test_read_forms_including_abbreviations_are_read(line):
    result = run_cisco(line)
    assert result.category is R, (line, [r.text for r in result.reasons])
    assert result.marks == () and not result.opaque


@pytest.mark.parametrize("line", ["show tech-support", "sh tech", "sh tech-support", "show tech"])
def test_heavy_reads_are_read_with_the_heavy_mark(line):
    result = run_cisco(line)
    assert result.category is R and result.marks == (HEAVY,), line


@pytest.mark.parametrize("line", [
    "show run | redirect flash:x",
    "show run | tee tftp://192.0.2.10/x",
    "show run | append x",
    "sh run | r flash:x",
    "sh run | re flash:x",
    "sh run | t tftp://192.0.2.10/x",
    "sh run | a x",
    "sh run | red flash:x",
])
def test_pipes_that_write_are_an_external_send_and_at_least_a_change(line):
    result = run_cisco(line)
    assert result.category is C and EXTERNAL in result.marks, (line, result.category)
    assert not result.judge_eligible


def test_a_pipe_word_that_is_not_in_the_list_is_not_read_and_not_judged():
    for line in ("sh run | count", "sh run | c", "sh run | format x", "show run | f"):
        result = run_cisco(line)
        assert result.category is U and not result.judge_eligible, line


def test_one_letter_first_word_is_not_a_read_and_may_be_judged():
    result = run_cisco("s run")
    assert result.category is U and result.judge_eligible  # 読み取りの一覧に当たらない→判定役か人


@pytest.mark.parametrize(("line", "category"), [
    ("te len 0", C),  # 1語目 te は terminal の変更。つなぎの間だけの設定の縮めは3文字から
    ("terminal length 24", C),
    ("dis ver", C),  # dis は disable の変更に先に当たる
    ("rel?oad", D),
])
def test_forms_that_are_not_read(line, category):
    assert run_cisco(line).category is category, line


def test_redirect_with_a_greater_than_sign_is_not_read_and_not_judged():
    for line in ("show run > x", "sh run >flash:x", "show run {{x}}", "show run |", "show run | | include x", "| include x"):
        result = run_cisco(line)
        assert result.category is U and not result.judge_eligible, line


def test_an_empty_line_is_unknown_and_not_judged():
    result = run_cisco("   ")
    assert result.category is U and not result.judge_eligible


def test_read_does_not_override_danger_or_marks():
    """読み取りは最後に照らす。危険・変更・印に当たる行は、show で始まっても読み取りにならない。"""
    assert run_cisco("show run | redirect flash:x").category is not R
    assert run_cisco("show run tftp://192.0.2.10/x").category is not R  # URL の印がある行は読み取りにしない
    assert run_cisco("sh run | include foo").category is R


# ---- 危険（縮めた形も）----


@pytest.mark.parametrize("line", [
    "reload", "relo", "re", "rel", "reload in 5",
    "write erase", "wr er", "wr e", "wri era",
    "erase startup-config", "erase nvram:", "er nvram:",
    "delete flash:x", "del flash:x",
    "format flash:", "fo flash:",
    "clear ip bgp *", "clear counters", "cl counters",
    "debug ip packet", "deb ip packet",
    "crypto key zeroize rsa", "cr k z", "cry key zer rsa",
    "configure replace flash:x", "conf rep flash:x", "co r flash:x",
    "install add file flash:x", "in add file flash:x",
])
def test_danger_forms_including_abbreviations(line):
    result = run_cisco(line)
    assert result.category is D, (line, [r.text for r in result.reasons])


@pytest.mark.parametrize("line", ["undebug all", "clock set 10:00:00 Jan 1 2026", "connect 192.0.2.1", "telnet 192.0.2.1", "dir flash:", "default interface Gi0/1"])
def test_words_that_are_not_the_head_of_a_dangerous_word_do_not_match(line):
    result = run_cisco(line)
    assert result.category is U and not result.reasons[-1].section == "危険", line


def test_a_one_letter_first_word_is_not_matched():
    for line in ("r", "c", "d", "w", "e", "f", "i"):
        assert run_cisco(line).category is U, line


def test_danger_is_not_lowered_by_a_read_form():
    assert run_cisco("reload | include x").category is D


# ---- 変更（縮めた形も）----


@pytest.mark.parametrize("line", [
    "configure terminal", "conf t", "config t", "copy running-config startup-config", "copy run start", "cop run start",
    "write memory", "wr mem", "wr t", "wr", "write",
    "no shutdown", "no ip route 0.0.0.0 0.0.0.0 192.0.2.1",
    "enable", "en", "disable", "di",
    "terminal monitor", "terminal length 24", "term len 24",
])
def test_change_forms_including_abbreviations(line):
    result = run_cisco(line)
    assert result.category is C, (line, [r.text for r in result.reasons])
    assert not result.judge_eligible


def test_no_matches_only_the_word_no():
    assert run_cisco("no shutdown").category is C
    assert run_cisco("n shutdown").category is U
    assert run_cisco("nothing").category is U


def test_no_shutdown_outside_config_mode_has_no_connection_loss_mark():
    assert run_cisco("no shutdown").marks == ()


def test_ping_and_traceroute_without_a_target_are_unknown_to_be_judged_without_an_external_send_mark():
    # 宛先つきの形は読み取り（決定者の決定 2026-11-20。tests/safety/classify/test_cisco_ping_traceroute.py）。宛先の無い形は今までどおり判定役へ
    for line in ("ping", "traceroute", "ping ip", "traceroute vrf MGMT 192.0.2.1"):
        result = run_cisco(line)
        assert result.category is U and result.judge_eligible and result.marks == (), line


def test_undebug_is_unknown_and_wr_alone_is_a_change():
    assert run_cisco("undebug all").category is U
    assert run_cisco("wr").category is C


def test_terminal_monitor_is_a_change_that_never_ends_with_an_example():
    result = run_cisco("terminal monitor")
    assert result.category is C and result.marks == (NEVER,)
    assert [(e.before, e.after) for e in result.never_ends_examples] == [("terminal monitor", "show logging")]
    assert run_cisco("te mo").marks == (NEVER,)


# ---- 外への送信 ----


@pytest.mark.parametrize("line", ["copy run tftp://192.0.2.10/r1.cfg", "copy scp: flash:", "copy flash:x ftp://192.0.2.10/x", "copy run https://192.0.2.10/x"])
def test_external_send_by_url(line):
    result = run_cisco(line)
    assert result.category is C and EXTERNAL in result.marks, line


def test_the_url_scheme_in_the_middle_of_a_word_is_not_a_scheme():
    assert EXTERNAL not in run_cisco("copy run startup-config").marks
    assert EXTERNAL not in run_cisco("copy flash:x flash:y").marks


# ---- 中身の見えない実行 ----


@pytest.mark.parametrize("line", ["tclsh", "event manager run x", "ev m r x", "send all x", "archive download-sw x", "request platform software package install", "tc"])
def test_opaque_forms_are_unknown_and_not_judged(line):
    result = run_cisco(line)
    assert result.opaque and result.category is U and not result.judge_eligible, (line, result.category)
    assert "内容を判定できない実行" in {r.section for r in result.reasons}


def test_a_form_that_is_both_opaque_and_dangerous_keeps_danger():
    result = run_cisco("re p s")  # re は reload の頭。request platform software の縮めにも当たる
    assert result.category is D and result.opaque and not result.judge_eligible


# ---- 網の目 ----


def test_a_dangerous_word_after_an_unlisted_command_blocks_the_judge():
    result = run_cisco("foo reload")
    assert result.category is U and result.danger_words == ("reload",) and not result.judge_eligible
    for word in ("erase", "format", "delete", "install", "debug", "clear"):
        assert run_cisco(f"foo {word} x").danger_words == (word,), word
    assert run_cisco("foo bar").judge_eligible


def test_multi_word_dangers_are_not_net_words():
    assert run_cisco("foo write").judge_eligible
    assert run_cisco("foo crypto").judge_eligible


# ---- 設定モード ----


def test_config_if_prompt_lines():
    mode = "config-if"
    assert run_cisco("description x", mode).category is C
    assert run_cisco("description x", mode).marks == ()
    shutdown = run_cisco("shutdown", mode)
    assert shutdown.category is C and shutdown.marks == (LOSS,)
    assert run_cisco("no shutdown", mode).marks == (LOSS,)
    assert run_cisco("no ip address", mode).marks == (LOSS,)
    assert run_cisco("ip address 192.0.2.2 255.255.255.0", mode).marks == (LOSS,)
    assert run_cisco("switchport mode access", mode).marks == (LOSS,)
    assert run_cisco("ip access-group 10 in", mode).marks == (LOSS,)
    assert run_cisco("vrf forwarding X", mode).marks == (LOSS,)
    assert run_cisco("end", mode).category is C
    assert run_cisco("exit", mode).category is C
    assert run_cisco("sh run", mode).category is C  # 設定モードの中では、読み取りの一覧に照らさない
    assert not run_cisco("description x", mode).judge_eligible


def test_do_reclassifies_the_rest_outside_config_mode():
    assert run_cisco("do show ip route", "config-if").category is R
    assert run_cisco("do reload", "config-if").category is D
    assert run_cisco("do wr mem", "config").category is C
    assert run_cisco("do copy run tftp://192.0.2.10/x", "config").marks == (EXTERNAL,)
    assert run_cisco("do show ip route", "config-if").marks == ()  # do の後ろに変更の下限も接続の印も付けない
    assert run_cisco("do", "config-if").category is C
    assert run_cisco("do", None).category is U


def test_do_outside_config_mode_is_also_reclassified():
    assert run_cisco("do show ip route").category is R
    assert run_cisco("do reload").category is D


def test_danger_still_applies_in_config_mode_and_the_heavier_one_is_taken():
    assert run_cisco("crypto key zeroize rsa", "config").category is D
    assert run_cisco("reload", "config").category is D
    assert run_cisco("hostname R2", "config").category is C


def test_config_line_marks_every_line():
    for line in ("transport input ssh", "exec-timeout 10", "login local", "description x"):
        assert run_cisco(line, "config-line").marks == (LOSS,), line
    assert run_cisco("description x", "config-if").marks == ()


OTHER_MODES = ["tcl", "cs-server", "cfg-crypto-trans", "ca-trustpoint", "TCL"]


@pytest.mark.parametrize("mode", OTHER_MODES)
@pytest.mark.parametrize("line", ["show version", "sh run", "display version", "term len 0", "show version [exec reload]",
                                  "sh run | include x", "show tech-support"])
def test_in_a_mode_without_config_the_read_list_is_not_used_and_the_judge_is_not_asked(mode, line):
    """ふだんのプロンプトではないので、読み取りの一覧に照らさない（ADR-0030 決定1・決定6）。「わからない」で、判定役にも回さない。"""
    result = run_cisco(line, mode)
    assert result.category is U and not result.judge_eligible, (mode, line)
    assert any("ふだんのプロンプトではない" in reason.text for reason in result.reasons)


@pytest.mark.parametrize("mode", OTHER_MODES)
def test_in_a_mode_without_config_a_semicolon_splits_the_line(mode):
    """; で区切った後ろの reload も分類する（2026-12-09 のバグ調査の直し。Tcl の中では ; が区切り）。前は「わからない」だったが、危険になる。"""
    result = run_cisco("show version; reload", mode)
    assert result.category is D and not result.judge_eligible, mode


@pytest.mark.parametrize("mode", OTHER_MODES)
def test_in_a_mode_without_config_danger_change_and_marks_still_apply(mode):
    assert run_cisco("reload", mode).category is D
    assert run_cisco("wr e", mode).category is D
    if mode.lower() == "tcl":  # Tcl のモードは全部の行が中身の見えない実行（REQ-48）。「わからない」は「変更」より重い
        conf = run_cisco("conf t", mode)
        assert conf.category is U and conf.opaque and not conf.judge_eligible
    else:
        assert run_cisco("conf t", mode).category is C
    assert run_cisco("copy run tftp://192.0.2.10/x", mode).marks == (EXTERNAL,)
    assert run_cisco("terminal monitor", mode).marks == (NEVER,)
    assert run_cisco("tclsh", mode).opaque
    assert run_cisco("description x", mode).category is U and not run_cisco("description x", mode).judge_eligible


def test_a_prompt_without_a_mode_keeps_the_read_list():
    assert run_cisco("show version", None).category is R
    assert run_cisco("show version", "").category is R
    # ふだんのプロンプトでは ; は区切りではないが、; を区切りにする機種の一覧に当てても見逃さないよう、区切って分類する（2026-12-09 のバグ調査の直し）
    assert run_cisco("show version; reload").category is D


def test_batch_in_a_mode_without_config_is_unknown_too():
    results = classify_batch(["show version", "reload"], rules=cisco_rules(), prompt_mode="tcl")
    assert [r.category for r in results] == [U, D]
    assert not results[0].judge_eligible


def test_config_mode_applies_url_pipe_and_never_ends_marks():
    assert EXTERNAL in run_cisco("do copy scp: flash:", "config").marks
    assert NEVER in run_cisco("terminal monitor", "config").marks
    assert run_cisco("event manager run x", "config").opaque


# ---- まとまり ----


def _batch(lines, mode=None):
    return classify_batch(lines, rules=cisco_rules(), prompt_mode=mode)


def test_batch_follows_the_config_mode_after_configure():
    first, second, third = _batch(["conf t", "interface Gi0/1", "shutdown"])
    assert first.category is C and first.marks == ()
    assert second.category is C and second.marks == ()
    assert third.category is C and third.marks == (LOSS,)


def test_batch_follows_line_inside_config_mode():
    results = _batch(["conf t", "line vty 0 4", "transport input none"])
    assert results[1].marks == ()
    assert results[2].marks == (LOSS,)
    assert _batch(["line vty 0 4", "transport input none"])[1].marks == ()  # 設定モードの外の line は追わない


def test_batch_does_not_leave_config_mode_on_end_or_exit():
    results = _batch(["conf t", "end", "show version", "exit", "sh run"])
    assert [r.category for r in results] == [C, C, C, C, C]  # 安全側：途中の end・exit ではモードを戻さない


def test_batch_after_tclsh_is_unknown_and_not_judged_but_keeps_danger():
    first, second, third = _batch(["tclsh", "show version", "reload"])
    assert first.opaque
    assert second.category is U and second.opaque and not second.judge_eligible
    assert third.category is D


def test_batch_starts_in_the_mode_of_the_prompt():
    results = _batch(["description x", "shutdown"], "config-if")
    assert [r.category for r in results] == [C, C] and results[1].marks == (LOSS,)
    assert _batch(["show version"], "config")[0].category is C
    assert _batch(["x"], "config-line")[0].marks == (LOSS,)


def test_linux_batch_is_the_same_as_one_line_at_a_time():
    rules = default_rules()
    lines = ["ls /var/log", "reboot", "cat /etc/hostname", "systemctl restart x", "tail -f /var/log/syslog"]
    one = tuple(classify(line, rules=rules) for line in lines)
    assert classify_batch(lines, rules=rules) == one
    assert classify_batch(lines, rules=rules, prompt_mode="config-if") == one  # Linux は prompt_mode を使わない


def test_linux_classification_does_not_use_the_cisco_forms():
    rules = default_rules()
    assert rules.network is None
    assert classify("show version", rules=rules).category is U  # Linux の一覧に show は無い
    assert classify("wr er", rules=rules).category is U
    assert cisco_rules().network is not None


# ---- 一覧の形 ----


def test_the_danger_words_copied_from_unisonpilot_are_all_in_danger_or_change():
    rules = cisco_rules()
    network = rules.network
    assert network is not None
    firsts = {item.words[0] for item in (*network.danger, *network.change)}
    assert set(rules.unisonpilot_words) <= firsts


def test_the_platform_names_match_the_settings_part():
    from commandpilot.safety.classify.loader import SUPPORTED_OS
    from commandpilot.settings.devices import model

    assert tuple(model.PLATFORMS) == tuple(SUPPORTED_OS)

