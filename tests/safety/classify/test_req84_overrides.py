"""REQ-84：利用者の分類の上書き（識別子・当て込み・理由の文・使わない上書きの誤り）。値はすべて架空。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import Category, classify, load_rules
from commandpilot.safety.classify.decision import decide
from commandpilot.safety.classify.overrides import (
    OVERRIDES_LABEL,
    OverrideFormatError,
    RuleOverride,
    dump_file_text,
    find_ref,
    from_canonical,
    is_weakening,
    list_refs,
    parse_file_text,
    refs_for_reasons,
    search_refs,
)
from tests.safety.classify.support import default_rules, run

LINUX = "linux"


def _ref_for(rules, command: str):
    result = classify(command, rules=rules)
    ids = [reason.entry_id for reason in result.reasons if reason.entry_id]
    refs = refs_for_reasons(rules, ids)
    assert refs, f"{command} に当たる項目が無い"
    return refs[0]


def _override(rules, command: str, new: str) -> RuleOverride:
    ref = _ref_for(rules, command)
    return RuleOverride(rules.os_kind, ref.file, ref.section, ref.ident, ref.item, ref.category, new)


def test_ids_are_unique_and_stable() -> None:
    for os_kind in ("linux", "cisco-ios"):
        first = list_refs(load_rules(os_kind))
        second = list_refs(load_rules(os_kind))
        assert [ref.ident for ref in first] == [ref.ident for ref in second]
        idents = [ref.ident for ref in first]
        assert len(idents) == len(set(idents)), f"{os_kind} の識別子が重なっています"
        assert all(len(ident) == 16 for ident in idents)


def test_change_to_read() -> None:
    rules = default_rules()
    item = _override(rules, "apt-get install squid", "read")
    again = load_rules(LINUX, overrides=[item])
    result = classify("apt-get install squid", rules=again)
    assert result.category is Category.READ
    assert any("ユーザーの上書き：変更→参照系" in reason.text for reason in result.reasons)
    assert decide(result).kind == "pattern"
    assert classify("apt-get install squid", rules=rules).category is Category.CHANGE  # 元の一覧は変わらない


def test_danger_to_change_and_read_to_danger_and_unknown() -> None:
    rules = default_rules()
    to_change = load_rules(LINUX, overrides=[_override(rules, "rm -rf /tmp/x", "change")])
    assert classify("rm -rf /tmp/x", rules=to_change).category is Category.CHANGE
    to_danger = load_rules(LINUX, overrides=[_override(rules, "ls -l", "danger")])
    assert classify("ls -l", rules=to_danger).category is Category.DANGER
    to_unknown = load_rules(LINUX, overrides=[_override(rules, "ls -l", "unknown")])
    result = classify("ls -l", rules=to_unknown)
    assert result.category is Category.UNKNOWN
    assert result.judge_eligible is False  # 判定役の LLM には回さない
    assert decide(result).kind == "pattern"


def test_override_does_not_touch_other_commands() -> None:
    rules = default_rules()
    again = load_rules(LINUX, overrides=[_override(rules, "ls -l", "danger")])
    assert classify("echo x", rules=again).category is Category.READ


def test_missing_target_and_wrong_original_are_not_used() -> None:
    rules = default_rules()
    ref = _ref_for(rules, "apt-get install squid")
    missing = RuleOverride(LINUX, ref.file, ref.section, "0123456789abcdef", ref.item, "change", "read")
    wrong = RuleOverride(LINUX, ref.file, ref.section, ref.ident, ref.item, "danger", "read")  # 元の分類を偽る
    again = load_rules(LINUX, overrides=[missing, wrong])
    assert classify("apt-get install squid", rules=again).category is Category.CHANGE
    assert len(again.user_errors) == 2
    assert all(error.file == OVERRIDES_LABEL for error in again.user_errors)


def test_duplicate_override_is_reported() -> None:
    rules = default_rules()
    first = _override(rules, "apt-get install squid", "read")
    second = _override(rules, "apt-get install squid", "unknown")
    again = load_rules(LINUX, overrides=[first, second])
    assert classify("apt-get install squid", rules=again).category is Category.READ
    assert len(again.user_errors) == 1


def test_other_os_override_is_ignored() -> None:
    rules = default_rules()
    item = _override(rules, "apt-get install squid", "read")
    cisco = load_rules("cisco-ios", overrides=[item])
    assert not cisco.user_errors


def test_cisco_items() -> None:
    rules = load_rules("cisco-ios")
    assert classify("reload", rules=rules).category is Category.DANGER
    danger = _override(rules, "reload", "change")
    again = load_rules("cisco-ios", overrides=[danger])
    assert classify("reload", rules=again).category is Category.CHANGE
    word = _override(rules, "show version", "change")  # 参照系の語
    moved = load_rules("cisco-ios", overrides=[word])
    result = classify("show version", rules=moved)
    assert result.category is Category.CHANGE
    assert any("ユーザーの上書き：参照系→変更" in reason.text for reason in result.reasons)
    assert classify("display version", rules=moved).category is Category.READ
    target = _override(rules, "ping 192.0.2.1", "unknown")
    unknown = load_rules("cisco-ios", overrides=[target])
    result = classify("ping 192.0.2.1", rules=unknown)
    assert result.category is Category.UNKNOWN
    assert result.judge_eligible is False
    weakened = _override(rules, "reload", "read")
    read = load_rules("cisco-ios", overrides=[weakened])
    assert classify("reload", rules=read).category is Category.READ


def test_an_override_to_unknown_keeps_the_command_out_of_the_standing_candidates() -> None:
    """上書きで分類不明にした項目の名前も「一覧に書かれた名前」。常に許可の候補にならず、許可リストがあっても参照系にならない。"""
    from commandpilot.safety.classify import StandingRead

    rules = default_rules()
    standing = StandingRead(folder="f", words=("modprobe",), rest=True)
    before = classify("modprobe foo", rules=rules, standing_reads=(standing,))
    assert before.category is Category.CHANGE and before.standing_candidates == ()
    again = load_rules(LINUX, overrides=[_override(rules, "modprobe foo", "unknown")])
    after = classify("modprobe foo", rules=again, standing_reads=(standing,))
    assert after.category is Category.UNKNOWN and after.standing is None
    assert classify("modprobe foo", rules=again).standing_candidates == ()


def test_weakening_direction() -> None:
    assert is_weakening("change", "read")
    assert is_weakening("danger", "unknown")
    assert is_weakening("unknown", "change")
    assert not is_weakening("read", "change")
    assert not is_weakening("change", "danger")


def test_file_round_trip_and_errors() -> None:
    rules = default_rules()
    item = _override(rules, "apt-get install squid", "read")
    text = dump_file_text({LINUX: [item]})
    parsed, errors = parse_file_text(text)
    assert not errors
    assert parsed[LINUX] == (item,)
    assert from_canonical(item.canonical()) == item
    broken, errors = parse_file_text("{not json")
    assert broken == {} and errors
    bad, errors = parse_file_text('{"version": 1, "overrides": {"linux": [{"file": "x"}]}}')
    assert bad == {"linux": ()} and len(errors) == 1
    same, errors = parse_file_text('{"version": 1, "overrides": {"linux": [' + ", ".join([_json(item)] * 2) + "]}}")
    assert len(same["linux"]) == 1 and len(errors) == 1
    with pytest.raises(OverrideFormatError):
        from_canonical('{"os": "linux", "file": "a"}')


def _json(item: RuleOverride) -> str:
    import json

    return json.dumps(item.fields())


def test_find_and_search() -> None:
    rules = default_rules()
    ref = _ref_for(rules, "apt-get install squid")
    assert find_ref(rules, ref.ident) is not None
    assert find_ref(rules, "ffffffffffffffff") is None
    assert any(found.ident == ref.ident for found in search_refs(rules, "apt-get"))
    item = _override(rules, "apt-get install squid", "read")
    again = load_rules(LINUX, overrides=[item])
    after = find_ref(again, ref.ident, [item])
    assert after is not None and after.category == "read" and after.original == "change"
