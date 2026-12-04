"""REQ-83：同じ行に並んだプロンプト（先に打った行のエコーのあと、何も出さないコマンドの終わり）を、プロンプトとして読む。"""

from __future__ import annotations

import pytest

from commandpilot.terminal.completion import FINISHED, CommandWatch, prepare_command
from commandpilot.terminal.completion.prompt import learn_prompt
from commandpilot.terminal.completion.prompt_track import (
    MAX_REPEATED_PROMPTS,
    NOT_PROMPT,
    PROMPT,
    is_prompt_line,
    judge_last_line,
    repeated_prompt_tail,
)

STATE = learn_prompt("CPSH3936a82a$")
IOS = learn_prompt("core-sw01#")
assert STATE is not None and IOS is not None


@pytest.mark.parametrize(
    "line",
    [
        "CPSH3936a82a$ CPSH3936a82a$",
        "CPSH3936a82a$ CPSH3936a82a$ CPSH3936a82a$",
        "CPSH3936a82a$   CPSH3936a82a$ ",
        "CPSH3936a82a$\tCPSH3936a82a$",
    ],
)
def test_repeated_prompts_are_read_as_the_prompt(line):
    verdict = judge_last_line(line, STATE)
    assert verdict.kind == PROMPT and verdict.state.base == STATE.base
    assert is_prompt_line(line, STATE)


def test_repeated_prompts_with_a_mode_are_read_as_the_prompt():
    line = "core-sw01(config)# core-sw01(config)#"
    verdict = judge_last_line(line, IOS)
    assert verdict.kind == PROMPT and verdict.state.mode == "config"
    mixed = "core-sw01# core-sw01(config)#"
    assert judge_last_line(mixed, IOS).kind == PROMPT and judge_last_line(mixed, IOS).state.mode == "config"


@pytest.mark.parametrize(
    "line",
    [
        "CPSH3936a82a$ ls",  # 後ろに文字がある
        "CPSH3936a82a$ CPSH3936a82a$ ls",
        "CPSH3936a82a$ OTHER$",  # 違うプロンプトの混じった行
        "CPSH3936a82a$ CPSH3936a82a",  # 終わりの文字が無い
        "CPSH3936a82a$CPSH3936a82a$",  # 空白をはさまない
        "CPSH3936a$ CPSH3936a82a$",  # 切り詰めた形
        "",
    ],
)
def test_other_lines_are_not_read_as_repeated_prompts(line):
    assert repeated_prompt_tail(line, STATE) is None
    assert judge_last_line(line, STATE).kind == NOT_PROMPT
    assert not is_prompt_line(line, STATE)


def test_truncated_forms_with_a_mode_are_not_accepted_in_a_row():
    assert repeated_prompt_tail("core-sw01(config)# core-sw(config)#", IOS) is None


def test_the_number_of_repeated_prompts_is_limited():
    ok = " ".join(["CPSH3936a82a$"] * MAX_REPEATED_PROMPTS)
    too_many = " ".join(["CPSH3936a82a$"] * (MAX_REPEATED_PROMPTS + 1))
    assert repeated_prompt_tail(ok, STATE) == "CPSH3936a82a$"
    assert repeated_prompt_tail(too_many, STATE) is None


def test_an_unlearned_state_never_matches():
    from commandpilot.terminal.completion.types import INITIAL_PROMPT_STATE

    assert repeated_prompt_tail("a$ a$", INITIAL_PROMPT_STATE) is None


def test_a_batch_ending_with_repeated_prompts_is_finished_by_the_prompt():
    sent = "tail x\nss -tln | grep 3128"
    watch = CommandWatch(prepare_command(sent, use_marker=False), state=STATE, started_at=0.0)
    verdict = watch.receive("tail x\r\nss -tln | grep 3128\r\nout\r\nCPSH3936a82a$ CPSH3936a82a$ ", 1.0).verdict
    if verdict is None:  # 受け取りで決まらなければ、止まったあとの確かめで決まる
        verdict = watch.check(1.0 + 5.0)
    assert verdict is not None and verdict.kind == FINISHED
    assert verdict.output is not None and "CPSH3936a82a$" not in verdict.output and "out" in verdict.output
