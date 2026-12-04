"""REQ-84：分類を決めたもの（LLM・許可リスト・パターン・該当なし・規則）の5つのラベル。値はすべて架空。"""

from __future__ import annotations

from dataclasses import replace

from commandpilot.safety.classify import Category, LlmJudgment, StandingRead, classify
from commandpilot.safety.classify.decision import KIND_LABELS, decide
from tests.safety.classify.support import cisco_rules, default_rules, run


def test_pattern_returns_the_matched_item() -> None:
    result = run("apt-get install squid")
    decision = decide(result)
    assert decision.kind == "pattern" and decision.label == "パターン"
    assert len(decision.patterns) == 1
    assert decision.patterns[0].source == "linux.yaml" and decision.patterns[0].section == "変更"
    assert decision.patterns[0].ident == next(reason.entry_id for reason in result.reasons if reason.section == "変更")


def test_simulate_is_a_read_pattern() -> None:
    assert (run("apt-get -s install squid").category, decide(run("apt-get -s install squid")).kind) == (Category.READ, "pattern")


def test_unmatched_is_only_for_a_pure_list_miss() -> None:
    assert decide(run("zzz-unknown-tool --x")).kind == "unmatched"
    assert decide(run("zzz-unknown-tool $(date)")).kind == "rule"  # $( ) などコードの決まりでも「分類不明」になる行は規則


def test_rule_for_redirect_and_expansion() -> None:
    assert decide(run("ls > /tmp/x")).kind == "rule"
    expanded = run("echo $HOME")
    assert expanded.category is Category.UNKNOWN  # 引数の $ の展開は、一覧の項目ではなくコードの決まりで「分類不明」
    assert decide(expanded).kind == "rule"


def test_llm_judgment_wins() -> None:
    base = run("zzz-unknown-tool --x")
    judged = replace(base, category=Category.READ, llm_judgment=LlmJudgment(reason="読むだけ", model="m"))
    assert decide(judged).kind == "llm"


def test_allowlist() -> None:
    standing = StandingRead(folder="f", words=("zzz-unknown-tool",), rest=True, options=("--x",))
    result = classify("zzz-unknown-tool --x", rules=default_rules(), standing_reads=(standing,))
    assert result.category is Category.READ
    assert decide(result).kind == "allowlist"


def test_multi_part_line_shows_only_heaviest_section_items() -> None:
    result = run("ls -l; apt-get install squid")
    decision = decide(result)
    assert result.category is Category.CHANGE
    assert decision.kind == "pattern"
    assert [pattern.section for pattern in decision.patterns] == ["変更"]


def test_the_entry_id_is_not_written_to_the_task_record() -> None:
    result = run("apt-get install squid")
    assert any(reason.entry_id for reason in result.reasons)
    for reason in result.to_dict()["reasons"]:  # type: ignore[union-attr]
        assert set(reason) == {"source", "section", "item", "text"}  # 作業記録に書く形には、識別子を出さない
    assert "unmatched" not in result.to_dict()


def test_labels_are_the_five() -> None:
    assert set(KIND_LABELS.values()) == {"LLM", "許可リスト", "パターン", "該当なし", "規則"}


def test_cisco_labels() -> None:
    rules = cisco_rules()
    assert decide(classify("show version", rules=rules)).kind == "pattern"
    assert decide(classify("reload", rules=rules)).kind == "pattern"
    assert decide(classify("zzz-unknown-tool", rules=rules)).kind == "unmatched"
