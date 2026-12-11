"""Cisco IOS・IOS-XE の分類：2回目（REQ-48）。設定全体を置き換える・読み込み直すコマンドを危険に、Tcl のモード、接続を終えるコマンド、guestshell。

値はすべて架空（アドレスは 192.0.2.0/24）。
"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import RuleFormatError, classify_batch, load_rules
from commandpilot.safety.classify.loader import RULES_DIR
from tests.safety.classify.support import C, D, EXTERNAL, LOSS, NEVER, U, cisco_rules, run_cisco
from tests.safety.classify.test_cisco_ios_rules import copy_defaults, user_rules


def _batch(lines, mode=None):
    return classify_batch(lines, rules=cisco_rules(), prompt_mode=mode)


# ---- 設定全体を置き換える・読み込み直す：危険 ----


@pytest.mark.parametrize("line", [
    "configure memory", "conf mem", "conf m", "configure network", "conf net", "conf n", "co n",
    "configure replace flash:x", "conf rep flash:x", "conf r flash:x", "co r flash:x",
    "configure overwrite-network", "conf o", "conf over", "conf overwrite-network", "CONFIGURE MEMORY",
    "configure memory | include x",
])
def test_the_forms_that_replace_or_reload_the_whole_config_are_danger(line):
    result = run_cisco(line)
    assert result.category is D, (line, [r.text for r in result.reasons])
    assert not result.judge_eligible


@pytest.mark.parametrize("line", ["configure terminal", "conf t", "config t", "conf term", "configure"])
def test_configure_terminal_stays_a_change_without_marks(line):
    result = run_cisco(line)
    assert result.category is C and result.marks == () and not result.judge_eligible, line


def test_danger_is_kept_in_config_mode_and_after_do():
    assert run_cisco("configure memory", "config").category is D
    assert run_cisco("do conf mem", "config").category is D
    assert run_cisco("do configure replace flash:x", "config-if").category is D


def test_in_a_batch_the_lines_after_configure_memory_are_still_followed_as_config_mode():
    first, second = _batch(["conf mem", "interface Gi0/1"])
    assert first.category is D and second.category is C  # 設定モードとして追う（厳しい側）


# ---- Tcl のモード ----


@pytest.mark.parametrize("mode", ["tcl", "TCL", "Tcl"])
@pytest.mark.parametrize("line", ["show version", "conf t", "puts x", "terminal length 0", "dir flash:"])
def test_every_line_in_the_tcl_mode_is_opaque_and_not_judged(mode, line):
    result = run_cisco(line, mode)
    assert result.opaque and result.category is U and not result.judge_eligible, (mode, line)
    assert "内容を判定できない実行" in {r.section for r in result.reasons}


@pytest.mark.parametrize("mode", ["tcl", "TCL", "Tcl"])
def test_in_the_tcl_mode_a_reload_after_a_semicolon_is_danger(mode):
    """; で区切った後ろの reload も分類するので、危険になる（2026-12-09 のバグ調査の直し。前は「わからない」）。"""
    result = run_cisco("show version; reload", mode)
    assert result.opaque and result.category is D and not result.judge_eligible, mode


def test_danger_and_marks_are_still_looked_at_in_the_tcl_mode_and_the_heavier_one_is_taken():
    reload = run_cisco("reload", "tcl")
    assert reload.category is D and reload.opaque
    assert run_cisco("copy run tftp://192.0.2.10/x", "tcl").marks == (EXTERNAL,)
    assert run_cisco("terminal monitor", "tcl").marks == (NEVER,)
    assert run_cisco("logout", "tcl").marks == (LOSS,) and run_cisco("logout", "tcl").opaque


def test_a_batch_in_the_tcl_mode_is_opaque_from_the_first_line_even_after_conf_t():
    results = _batch(["conf t", "interface Gi0/1", "shutdown"], "tcl")
    assert all(r.opaque and r.category is U and not r.judge_eligible for r in results)
    assert [r.marks for r in results] == [(), (), (LOSS,)]  # 設定モードを追うので、3行目に接続が切れるおそれの印
    results = _batch(["show version", "puts x"], "tcl")
    assert all(r.opaque for r in results)


def test_other_modes_without_config_are_not_made_opaque():
    for mode in ("cs-server", "cfg-crypto-trans", "ca-trustpoint"):
        result = run_cisco("conf t", mode)
        assert result.category is C and not result.opaque, mode
        assert not run_cisco("show version", mode).opaque


def test_the_tcl_mode_does_not_leak_into_the_next_call_without_the_mode():
    assert not run_cisco("show version", None).opaque
    assert not _batch(["show version"], None)[0].opaque


# ---- 接続を終えるコマンド ----


@pytest.mark.parametrize("line", [
    "logout", "lo", "log", "exit", "ex", "exi", "quit", "qu", "qui", "disconnect", "di", "dis", "disc", "LOGOUT", "disconnect 1",
])
def test_session_end_commands_are_a_change_with_the_connection_loss_mark_and_not_judged(line):
    result = run_cisco(line)
    assert result.category is C and result.marks == (LOSS,) and not result.judge_eligible and not result.opaque, line


def test_di_and_dis_are_both_disable_and_disconnect_so_they_are_a_change_with_the_mark():
    for line in ("di", "dis"):
        result = run_cisco(line)
        assert result.category is C and result.marks == (LOSS,)
    assert run_cisco("disa").marks == () and run_cisco("disa").category is C  # disable だけ


def test_exit_and_end_in_a_config_prompt_are_a_change_without_marks():
    for mode in ("config", "config-if", "config-line"):
        for line in ("exit", "end", "ex", "en"):
            result = run_cisco(line, mode)
            assert result.category is C, (mode, line)
            if mode != "config-line":
                assert result.marks == (), (mode, line)
    assert run_cisco("exit", "config-line").marks == (LOSS,)  # line の中は全部の行に印（今までどおり）


@pytest.mark.parametrize("line", ["logout", "quit", "disconnect", "lo", "qu"])
def test_logout_quit_and_disconnect_are_marked_even_in_a_config_prompt(line):
    result = run_cisco(line, "config-if")
    assert result.category is C and result.marks == (LOSS,)


def test_do_exit_and_do_logout_in_config_mode_are_marked():
    assert run_cisco("do exit", "config").marks == (LOSS,)
    assert run_cisco("do logout", "config-if").marks == (LOSS,)
    assert run_cisco("do exit", "config").category is C


def test_exit_in_a_mode_without_config_is_marked():
    for mode in ("cs-server", "ca-trustpoint"):
        assert run_cisco("exit", mode).marks == (LOSS,), mode


def test_a_word_that_only_starts_like_a_session_end_command_is_not_marked():
    for line in ("l", "e", "q", "d", "exitx", "logx", "quitx", "disconnectx"):
        assert run_cisco(line).marks == (), line


# ---- まとまりの中で、先に end・exit が出たあとの exit など ----


def _marks(lines, mode=None):
    return [r.marks for r in _batch(lines, mode)]


def test_configure_terminal_end_exit_marks_the_last_line():
    results = _batch(["configure terminal", "end", "exit"])
    assert [r.marks for r in results] == [(), (), (LOSS,)]
    assert [r.category for r in results] == [C, C, C]


def test_configure_terminal_exit_exit_marks_only_the_last_line():
    results = _batch(["configure terminal", "exit", "exit"])
    assert [r.marks for r in results] == [(), (), (LOSS,)]  # 2行目は、設定モードの中の exit なので印なし


def test_conf_t_exit_alone_has_no_mark():
    assert _marks(["conf t", "exit"]) == [(), ()]


def test_in_a_config_prompt_exit_exit_marks_the_second_line():
    assert _marks(["exit", "exit"], "config-if") == [(), (LOSS,)]


def test_conf_t_end_logout_marks_the_last_line():
    assert _marks(["conf t", "end", "logout"]) == [(), (), (LOSS,)]


def test_the_mark_stays_for_later_session_end_commands_and_the_old_batch_test_keeps_its_classes():
    results = _batch(["conf t", "end", "show version", "exit", "sh run"])
    assert [r.category for r in results] == [C, C, C, C, C]  # 分類は今までと同じ（モードは戻さない）
    assert LOSS in results[3].marks  # 4行目の exit に印
    assert [r.opaque for r in results] == [False] * 5


def test_en_and_ex_with_two_letters_count_as_end_and_exit():
    assert _marks(["conf t", "en", "ex"]) == [(), (), (LOSS,)]
    assert _marks(["conf t", "ex", "ex"]) == [(), (), (LOSS,)]


def test_a_session_end_command_outside_config_mode_is_marked_and_does_not_start_the_after_exit_rule():
    results = _batch(["show version", "exit", "show clock"])
    assert [r.marks for r in results] == [(), (LOSS,), ()]


def test_the_exit_before_any_end_in_a_batch_that_never_enters_config_is_marked():
    assert _marks(["show clock", "exit"]) == [(), (LOSS,)]


# ---- guestshell ----


@pytest.mark.parametrize("line", ["guestshell run bash", "guestshell", "gu run bash", "gu", "guest", "GUESTSHELL RUN PYTHON3"])
def test_guestshell_is_opaque_and_not_judged(line):
    result = run_cisco(line)
    assert result.opaque and result.category is U and not result.judge_eligible, line


def test_a_word_that_only_starts_with_g_is_not_guestshell():
    assert not run_cisco("g").opaque
    assert not run_cisco("ping 192.0.2.1").opaque


# ---- 一覧の読み込み ----


def test_error_patterns_and_session_end_are_read_from_the_default_list():
    network = cisco_rules().network
    assert network is not None
    assert network.error_patterns[0] == "% Invalid input detected" and len(network.error_patterns) == 13
    assert [item.item for item in network.session_end] == ["logout", "exit", "quit", "disconnect"]
    assert all(item.source == "cisco-ios.yaml" for item in network.session_end)


_ALL_PATTERNS = (
    'error_patterns:\n  - "% Invalid input detected"\n  - "% Incomplete command"\n  - "% Ambiguous command"\n  - "% Unknown command"\n'
    '  - "% Bad"\n  - "% Error"\n  - "% Invalid"\n  - "%Invalid"\n  - "%Incomplete"\n  - "%Ambiguous"\n'
    '  - "%Unknown"\n  - "%Bad"\n  - "%Error"'
)


@pytest.mark.parametrize(("old", "new"), [
    ('  - "% Invalid input detected"\n', "  - 1\n"),  # 文字でない値
    ('  - "% Invalid input detected"\n', '  - ""\n'),  # 空の文字
    (_ALL_PATTERNS, 'error_patterns: "% Invalid"'),  # 並びでない
    (_ALL_PATTERNS, "error_patterns: []"),  # 空の並び
])
def test_a_wrong_shape_of_error_patterns_is_a_startup_error(tmp_path, old, new):
    text = (RULES_DIR / "cisco-ios.yaml").read_text(encoding="utf-8")
    assert old in text
    with pytest.raises(RuleFormatError) as caught:
        load_rules("cisco-ios", defaults_dir=copy_defaults(tmp_path, old, new))
    assert "error_patterns" in str(caught.value)


@pytest.mark.parametrize(("old", "new", "word"), [
    ('      - {words: "logout", note: "接続を終える"}\n', "      - logout\n", "session_end"),  # 項目が対応表でない
    ('      - {words: "logout", note: "接続を終える"}\n', '      - {words: ""}\n', "words"),  # 空の語
    ('      - {words: "logout", note: "接続を終える"}\n', '      - {words: "logout", oops: 1}\n', "知らない項目"),
    ('      - {words: "logout", note: "接続を終える"}\n', '      - {words: "logout", outside_config_only: "yes"}\n', "outside_config_only"),
])
def test_a_wrong_shape_of_session_end_is_a_startup_error(tmp_path, old, new, word):
    with pytest.raises(RuleFormatError) as caught:
        load_rules("cisco-ios", defaults_dir=copy_defaults(tmp_path, old, new))
    assert word in str(caught.value)


def test_a_user_session_end_item_takes_effect():
    from pathlib import Path
    import tempfile

    with tempfile.TemporaryDirectory() as raw:
        rules = user_rules(Path(raw), cisco='version: 1\nmarks:\n  connection_loss:\n    session_end:\n      - {words: "telnet-close", note: "架空の終了"}\n')
    assert rules.user_errors == ()
    result = run_cisco("telnet-close", rules=rules)
    assert result.category is C and result.marks == (LOSS,)
    assert run_cisco("telnet-close", "config-if", rules=rules).marks == (LOSS,)  # 利用者の項目は設定モードの中でも当たる


def test_outside_config_only_and_error_patterns_in_a_user_file_are_refused(tmp_path):
    rules = user_rules(tmp_path / "a", cisco='version: 1\nmarks:\n  connection_loss:\n    session_end:\n      - {words: "foo", outside_config_only: true}\n')
    assert len(rules.user_errors) == 1 and "outside_config_only" in rules.user_errors[0].message + rules.user_errors[0].location
    assert run_cisco("foo", rules=rules).marks == ()  # そのファイルは使わない
    rules = user_rules(tmp_path / "b", cisco='version: 1\nerror_patterns:\n  - "% Foo"\n')
    assert len(rules.user_errors) == 1 and "error_patterns" in rules.user_errors[0].location
    assert rules.network is not None and "% Foo" not in rules.network.error_patterns
    assert rules.network.error_patterns == cisco_rules().network.error_patterns


def test_a_user_file_cannot_lower_session_end_and_default_items_still_apply(tmp_path):
    rules = user_rules(tmp_path, cisco='version: 1\nmarks:\n  connection_loss:\n    session_end:\n      - {words: "foo"}\n')
    assert rules.user_errors == ()
    assert run_cisco("logout", rules=rules).marks == (LOSS,)
    assert [item.item for item in rules.network.session_end] == ["logout", "exit", "quit", "disconnect", "foo"]
