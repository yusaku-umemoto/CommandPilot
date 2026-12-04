"""機種 cisco-ios：configure だけの行に確認の質問への答えを付けたときの分類（REQ-49）。値はすべて架空。

分類の口（``classify_batch``）を、送信ゲートを通さず直接見る。
"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import classify_batch, load_rules
from commandpilot.safety.classify.network import REPLY_REASON_TEXT
from tests.safety.classify.support import C, D, cisco_rules, default_rules


def one(line: str, reply: str | None = None, mode: str | None = None):
    return classify_batch([line], rules=cisco_rules(), prompt_mode=mode, reply=reply)[0]


@pytest.mark.parametrize("line", ["configure", "conf", "co", "config"])
@pytest.mark.parametrize("reply", ["memory", "mem", "m", "network", "net", "n", "overwrite-network", "o", "MEMORY", " memory "])
def test_a_configure_only_line_with_a_dangerous_reply_is_danger(line, reply):
    result = one(line, reply)
    assert result.category is D, (line, reply)
    assert any(reason.text == REPLY_REASON_TEXT for reason in result.reasons)
    assert result.judge_eligible is False


@pytest.mark.parametrize("reply", ["terminal", "t", "term"])
def test_a_terminal_reply_stays_a_change_and_carries_the_reason(reply):
    result = one("configure", reply)
    assert result.category is C
    assert any(reason.text == REPLY_REASON_TEXT for reason in result.reasons)


@pytest.mark.parametrize("reply", [None, "", "   "])
def test_no_reply_or_an_empty_reply_is_not_reclassified(reply):
    result = one("configure", reply)
    assert result.category is C
    assert all(reason.text != REPLY_REASON_TEXT for reason in result.reasons)
    assert result == one("configure")


def test_the_reason_does_not_hold_the_text_of_the_reply_but_names_the_list_item():
    result = one("configure", "overwrite-network")
    assert "configure overwrite-network" in {reason.item for reason in result.reasons}  # 当たった一覧の項目名は出る
    (added,) = [reason for reason in result.reasons if reason.section == "確認プロンプトへの応答"]
    assert added.text == REPLY_REASON_TEXT and "overwrite-network" not in added.text and "overwrite-network" not in added.item
    other = one("configure", "zzz-fake-reply-text")
    assert all("zzz-fake-reply-text" not in reason.text and "zzz-fake-reply-text" not in reason.item for reason in other.reasons)


def test_lines_with_other_words_or_a_pipe_are_not_reclassified():
    for line in ("conf t", "configure terminal", "configure memory", "show version", "conf t | include x"):
        assert one(line, "memory") == one(line), line
    assert one("configure memory", "terminal").category is D  # 元の分類は変わらない（重いほうを採る）


def test_do_conf_in_a_config_prompt_with_a_dangerous_reply_is_danger():
    assert one("do conf", "memory", mode="config").category is D
    assert one("do conf", "terminal", mode="config").category is C
    assert one("do conf", "memory").category is D
    assert one("conf", "memory", mode="config").category is D


def test_in_a_batch_the_first_line_becomes_danger_and_the_following_lines_stay_as_they_are():
    lines = ["configure", "interface Gi0/1", "shutdown"]
    plain = classify_batch(lines, rules=cisco_rules())
    with_reply = classify_batch(lines, rules=cisco_rules(), reply="memory")
    assert with_reply[0].category is D and plain[0].category is C
    assert with_reply[1:] == plain[1:]


def test_every_configure_only_line_in_a_batch_is_reclassified():
    result = classify_batch(["show clock", "conf", "show version", "co"], rules=cisco_rules(), reply="network")
    assert [line.category.value for line in result] == ["read", "danger", "change", "danger"]
    assert result[1].category is D and result[3].category is D and result[0].category.value == "read"


def test_a_reclassified_line_is_never_sent_to_the_judge():
    assert one("configure", "memory").judge_eligible is False
    assert one("configure", "terminal").judge_eligible is False


def test_the_mode_after_configure_is_still_a_config_mode_whatever_the_reply():
    result = classify_batch(["configure", "show version"], rules=cisco_rules(), reply="memory")
    assert result[1].category is C  # 設定モードの中の行は変更


def test_linux_does_not_use_the_reply():
    rules = default_rules()
    for line in ("reboot", "ls", "configure"):
        assert classify_batch([line], rules=rules, reply="memory") == classify_batch([line], rules=rules), line
    assert classify_batch(["reboot"], rules=rules, reply="y")[0].category is D
    assert classify_batch(["ls"], rules=rules, reply="y")[0].category.value == "read"


def test_the_default_list_of_cisco_still_loads_with_thirteen_error_patterns():
    assert len(load_rules("cisco-ios").network.error_patterns) == 13
