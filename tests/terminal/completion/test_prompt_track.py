"""覚えたプロンプトの追い方（ADR-0011 決定4。REQ-35）：モードの追跡・改名・伏せ字の前の写しでの照合。"""

from __future__ import annotations

import re

from commandpilot.safety.masking import mask_text
from commandpilot.terminal.completion import FINISHED, CommandWatch, prepare_command
from commandpilot.terminal.completion.prompt import learn_prompt
from commandpilot.terminal.completion.prompt_track import (
    CHANGED,
    NOT_PROMPT,
    PROMPT,
    RENAMED,
    judge_last_line,
    last_prompt_line,
    learn_new_prompt,
    reception_copy,
)

STATE = learn_prompt("core-sw01#")
assert STATE is not None


def test_the_first_prompt_gives_the_base_the_mode_and_the_terminator():
    state = learn_prompt("core-sw01(config)#")
    assert (state.base, state.mode, state.privilege) == ("core-sw01", "config", "#")
    assert learn_prompt("user@r1>").terminators >= {">", "#"}


def test_the_mode_changes_are_followed_without_registration():
    state = STATE
    for line, mode in (
        ("core-sw01(config)#", "config"),
        ("core-sw01(config-if)#", "config-if"),
        ("core-sw01(config-if-range)#", "config-if-range"),
        ("core-sw01#", None),
    ):
        verdict = judge_last_line(line, state)
        assert verdict.kind == PROMPT and verdict.state.mode == mode and verdict.state.base == "core-sw01"
        state = verdict.state


def test_the_privilege_mark_is_followed():
    state = learn_prompt("core-sw01>")
    verdict = judge_last_line("core-sw01#", state)
    assert verdict.kind == PROMPT and verdict.state.privilege == "#"
    assert judge_last_line("core-sw01>", verdict.state).state.privilege == ">"


def test_an_unplanned_hostname_change_is_a_question_for_a_human_and_is_not_relearned():
    verdict = judge_last_line("other-sw03(config)#", STATE)
    assert verdict.kind == CHANGED and verdict.state == STATE
    assert verdict.candidate is not None and verdict.candidate.base == "other-sw03"
    # 計画にあるのは別の名前だけ
    assert judge_last_line("other-sw03(config)#", STATE, ["core-sw02"]).kind == CHANGED


def test_a_planned_rename_is_relearned():
    verdict = judge_last_line("core-sw02(config)#", STATE, ["core-sw02"])
    assert verdict.kind == RENAMED and verdict.state.base == "core-sw02" and verdict.state.mode == "config"
    assert verdict.state.terminators == STATE.terminators


def test_a_planned_rename_shown_in_a_truncated_form_relearns_the_whole_planned_name():
    state = learn_prompt("core-sw01-long-name#")
    verdict = judge_last_line("core-sw02-lo(config)#", state, ["core-sw02-long-name"])
    assert verdict.kind == RENAMED and verdict.state.base == "core-sw02-long-name"


def test_what_is_not_a_prompt_is_not_a_prompt():
    for line in ("", "show version", "Password:", "--More--", "Proceed with reload? [confirm]", "##########"):
        assert judge_last_line(line, STATE).kind == NOT_PROMPT, line


def test_nothing_is_a_prompt_before_the_first_prompt_is_learned():
    from commandpilot.terminal.completion.types import INITIAL_PROMPT_STATE

    assert judge_last_line("core-sw01#", INITIAL_PROMPT_STATE).kind == NOT_PROMPT


def test_a_new_shell_prompt_is_learned_but_questions_and_progress_displays_are_not():
    assert learn_new_prompt("root@web01:~#").base == "root@web01:~"
    assert learn_new_prompt("mysql>").base == "mysql"
    assert learn_new_prompt("bash-5.2$").base == "bash-5.2"
    for line in ("Enter choice 1-3 >>", "Progress: 45%", "Password:", "login:", "", "> ", "5 %"):
        assert learn_new_prompt(line) is None, line


# ---- 照合は伏せ字の前の写しで行う（ADR-0017）

def test_colors_and_carriage_return_overwrites_do_not_hide_the_prompt():
    raw = "\x1b[?2004h\x1b]0;title\x07\x1b[01;32mcore-sw01\x1b[00m#"
    assert last_prompt_line(raw) == "core-sw01#"
    assert last_prompt_line("output\r\nuser> \rcore-sw01#") == "core-sw01#"
    assert last_prompt_line("core-sw01#x\x08 \x08") == "core-sw01#"


def test_the_syslog_interrupt_lines_are_removed_from_the_copy_but_only_at_the_end():
    interrupt = "%LINK-3-UPDOWN: Interface GigabitEthernet1/0/2, changed state to down"
    assert last_prompt_line(f"out\r\ncore-sw01#\r\n{interrupt}\r\n") == "core-sw01#"
    assert last_prompt_line(f"out\r\n{interrupt}\r\ncore-sw01#") == "core-sw01#"
    assert interrupt in reception_copy(f"{interrupt}\r\nmore\r\ncore-sw01#")
    assert interrupt in reception_copy(f"core-sw01#\r\n{interrupt}\r\n", None)  # 形が無ければ除かない


def test_matching_uses_the_copy_before_masking_not_the_masked_text():
    """ホスト名を既知の秘密にすると、伏せ字をかけた写しでは大元が変わって当たらない。見張りは受け取ったままの文字で当てる。"""
    raw = "show clock\r\n10:00:00\r\ncore-sw01#"
    masked = mask_text(raw, known_secrets=["core-sw01"]).text
    assert "core-sw01" not in masked
    assert judge_last_line(last_prompt_line(raw), STATE).kind == PROMPT
    assert judge_last_line(last_prompt_line(masked), STATE).kind != PROMPT
    # 見張りは受け取ったままの文字を使うので、伏せ字の対象になるホスト名のままでも終わりを見つける
    watch = CommandWatch(prepare_command("show clock", use_marker=False), state=STATE, started_at=0.0)
    got = watch.receive(raw, 0.1)
    assert got.verdict is not None and got.verdict.kind == FINISHED and got.verdict.decided_by == "prompt"


def test_the_interrupt_pattern_can_be_changed_or_turned_off():
    watch = CommandWatch(
        prepare_command("show clock", use_marker=False), state=STATE, started_at=0.0, interrupt_pattern=None
    )
    # 形を使わないとき、syslog の行は最後の行になり、プロンプトに当たらない
    got = watch.receive("show clock\r\ncore-sw01#\r\n%LINK-3-UPDOWN: x\r\n", 0.1)
    assert got.verdict is None
    custom = re.compile(r"^%LINK-")
    assert last_prompt_line("core-sw01#\r\n%LINK-3-UPDOWN: x\r\n", custom) == "core-sw01#"
