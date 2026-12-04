"""接続先の軽い確認（ADR-0016 決定1）と画面の状態の部品（ADR-0013 決定2 の1）の細部（REQ-37）。"""

from __future__ import annotations

import pytest

from commandpilot.safety.gate import port, reasons, screen, target
from commandpilot.terminal.completion.prompt import learn_prompt
from commandpilot.terminal.completion.types import INITIAL_PROMPT_STATE, PromptState


def state(line: str) -> PromptState:
    learned = learn_prompt(line)
    assert learned is not None, line
    return learned


@pytest.mark.parametrize(
    ("line", "host"),
    [
        ("core-sw01#", "core-sw01"),
        ("core-sw01(config)#", "core-sw01"),
        ("core-sw01(config-if)#", "core-sw01"),
        ("Router>", "Router"),
        ("admin@web01:~$", "web01"),
        ("admin@web01:/var/log$", "web01"),
        ("[root@host01 ~]#", "host01"),
        ("[root@host01 /etc]#", "host01"),
        ("admin@router1>", "router1"),
        ("admin@router1#", "router1"),
        ("a@b@host9:~$", "host9"),  # 最後の @ の後ろ
        ("host.example.local#", "host.example.local"),
    ],
)
def test_the_hostname_is_read_from_the_learned_prompt(line, host):
    assert target.prompt_hostname(state(line)) == host


@pytest.mark.parametrize("base", [None, "admin@", "admin@:~", "admin@ x", "@:"])
def test_a_prompt_without_a_readable_hostname_gives_none(base):
    prompt = PromptState(base=base, terminators=frozenset({">", "#", "$"}), privilege="$", mode=None)
    assert target.prompt_hostname(prompt) is None


@pytest.mark.parametrize(
    ("seen", "registered", "expected"),
    [
        ("core-sw01", "core-sw01", True),
        ("CORE-SW01", "core-sw01", True),
        ("core-sw01", "Core-Sw01.Example.Local", True),  # 登録名の最初のドットより前
        ("core-sw01.example.local", "core-sw01.example.local", True),
        ("core-sw01.example", "core-sw01.example.local", False),  # 途中までのドット付きは合わない
        ("core", "core-sw01.example.local", False),
        ("core-sw01x", "core-sw01", False),
        ("", "core-sw01", False),
        ("core-sw01", "", False),
        (" core-sw01 ", "core-sw01", True),
    ],
)
def test_hosts_match(seen, registered, expected):
    assert target.hosts_match(seen, registered) is expected


def test_check_target_three_results():
    prompt = state("core-sw01#")
    assert target.check_target(prompt, "core-sw01.example.local").status == target.MATCH
    assert target.check_target(prompt, "other").status == target.MISMATCH
    for unregistered in (None, "", "  "):
        found = target.check_target(prompt, unregistered)
        assert found.status == target.UNVERIFIED and found.registered_host is None and found.prompt_host == "core-sw01"
    unreadable = PromptState("admin@:~", frozenset({">", "#", "$"}), "$", None)
    assert target.check_target(unreadable, "x").status == target.MISMATCH
    assert target.check_target(unreadable, None).status == target.UNVERIFIED  # 未登録なら読めなくても止めない
    assert target.check_target(prompt, "x").to_dict() == {"status": "mismatch", "prompt_host": "core-sw01", "registered_host": "x"}


# ---- 画面の状態 ----


def test_check_screen_order_and_codes():
    prompt = state("core-sw01#")
    ok = screen.check_screen(screen.ScreenState("core-sw01#", prompt))
    assert ok.ok and ok.reason is None
    bad = screen.check_screen(screen.ScreenState("core-sw01#", prompt, has_unsent_typing=True))
    assert (bad.reason, bad.handover_kind) == (reasons.UNSENT_TYPING, port.HANDOVER_UNSENT_TYPING)
    bad = screen.check_screen(screen.ScreenState("core-sw01#", prompt, in_fullscreen=True))
    assert (bad.reason, bad.handover_kind) == (reasons.FULLSCREEN, port.HANDOVER_FULLSCREEN)
    bad = screen.check_screen(screen.ScreenState("password:", prompt))
    assert (bad.reason, bad.handover_kind) == (reasons.NOT_AT_PROMPT, port.HANDOVER_NOT_AT_PROMPT)
    bad = screen.check_screen(screen.ScreenState("core-sw01#", INITIAL_PROMPT_STATE))
    assert bad.reason == reasons.NOT_AT_PROMPT and "覚えていません" in bad.detail


def test_a_renamed_host_prompt_is_not_the_learned_prompt():
    """ホスト名が変わったプロンプト（計画にない改名）は、いつものプロンプトではない（REQ-35 の照合）。"""
    prompt = state("core-sw01#")
    assert screen.check_screen(screen.ScreenState("core-sw02#", prompt)).reason == reasons.NOT_AT_PROMPT


def test_the_truncated_prompt_with_a_mode_is_still_the_prompt():
    prompt = state("core-sw01#")
    assert screen.check_screen(screen.ScreenState("core-sw01(config-router)#", prompt)).ok
