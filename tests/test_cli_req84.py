"""REQ-84 の CLI：``rules check`` の決めたもの・``rules overrides``・``config rule-override``。値はすべて架空。

- ``rules check``：今の行は変えず、各結果の後ろに「決めたもの」と、パターンの識別子・ファイル・区分を足す。JSON にも ``decision`` が入る
- ``rules overrides``：上書きの一覧を出す（読むだけ）
- ``config rule-override <機種> <識別子> <分類>``：TTY でなければ何も書かず終了コード 2（ファイルも監査ログも変わらない）。TTY で yes と打ったときだけ書く
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandpilot.safety.classify import classify, load_rules
from commandpilot.safety.classify.overrides import refs_for_reasons
from commandpilot.safety.protected.rules_file import read_file
from tests.cli_edit_support import audit_entries, new_home, run, snapshot
from tests.transfer_support import Home

OS = "linux"


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return new_home(tmp_path / "cli")


def overrides_file(home: Home) -> Path:
    return home.world.config_file.parent / "user-rules" / "overrides.json"


def ident_of(command: str) -> str:
    rules = load_rules(OS)
    result = classify(command, rules=rules)
    return refs_for_reasons(rules, [reason.entry_id for reason in result.reasons if reason.entry_id])[0].ident


def test_rules_check_adds_the_decision_after_the_existing_lines(home: Home) -> None:
    code, out, err = run(["rules", "check", "apt-get install squid"], home, tty=False)
    assert code == 0, err
    lines = out.splitlines()
    assert lines[0] == "コマンド: apt-get install squid" and lines[1] == "分類: 変更"  # 今の行は変えない
    assert "決めたもの: パターン" in out
    assert f"パターン {ident_of('apt-get install squid')}" in out and "linux.yaml" in out
    code, out, _ = run(["rules", "check", "zzz-unknown-tool"], home, tty=False)
    assert "決めたもの: 該当なし" in out
    code, out, _ = run(["rules", "check", "apt-get -s install squid", "--json"], home, tty=False)
    data = json.loads(out)
    assert data["category"] == "read" and data["decision"]["kind"] == "pattern" and data["decision"]["patterns"][0]["file"] == "linux.yaml"


def test_rules_overrides_is_read_only_and_empty_at_first(home: Home) -> None:
    before = snapshot(home)
    code, out, _ = run(["rules", "overrides"], home, tty=False)
    assert code == 0 and "上書きはありません" in out and snapshot(home) == before
    code, out, _ = run(["rules", "overrides", "--os", "cisco-ios", "--json"], home, tty=False)
    assert code == 0 and json.loads(out)["overrides"] == []
    assert run(["rules", "overrides", "--os", "no-such"], home, tty=False)[0] == 2


def test_rule_override_without_a_tty_writes_nothing_and_exits_2(home: Home) -> None:
    before = snapshot(home)
    ident = ident_of("apt-get install squid")
    for category in ("read", "danger", "remove"):  # 重くする向きも TTY が要る
        code, out, err = run(["config", "rule-override", OS, ident, category], home, typed="yes\n", tty=False)
        assert code == 2 and "人が端末で打つときだけ" in err and out == ""
    assert snapshot(home) == before and not overrides_file(home).exists()


def test_rule_override_needs_yes_and_writes_the_file_and_the_audit_log(home: Home) -> None:
    ident = ident_of("apt-get install squid")
    before = snapshot(home)
    code, _, err = run(["config", "rule-override", OS, ident, "read"], home, typed="no\n")
    assert code == 2 and snapshot(home) == before and not overrides_file(home).exists()
    assert "警告" in err and "承認なしで送られる" in err and "変更 → 参照系" in err  # 画面と同じ確認の中身
    code, out, err = run(["config", "rule-override", OS, ident, "read"], home, typed="yes\n")
    assert code == 0, err
    data, errors = read_file(overrides_file(home))
    assert not errors and [(item.ident, item.original, item.new) for item in data[OS]] == [(ident, "change", "read")]
    entries = [entry for entry in audit_entries(home.world) if entry["kind"] == "rule_override_changed"]
    assert len(entries) == 1 and entries[0]["actor"]["entrance"] == "cli"
    assert entries[0]["payload"]["changes"][0]["weakening"] is True
    code, out, _ = run(["rules", "check", "apt-get install squid"], home, tty=False)
    assert "分類: 参照系" in out and "ユーザーの上書き：変更→参照系" in out  # 今効いている上書きが rules check に出る
    code, out, _ = run(["rules", "overrides"], home, tty=False)
    assert "変更 → 参照系" in out and "効いています" in out


def test_rule_override_remove_and_bad_arguments(home: Home) -> None:
    ident = ident_of("ls -l")
    assert run(["config", "rule-override", OS, ident, "danger"], home, typed="yes\n")[0] == 0  # 重くする向きも、TTY と yes が要る
    assert read_file(overrides_file(home))[0][OS][0].new == "danger"
    assert run(["config", "rule-override", OS, ident, "remove"], home, typed="yes\n")[0] == 0
    assert read_file(overrides_file(home))[0].get(OS, ()) == ()
    before = snapshot(home)
    assert run(["config", "rule-override", OS, "0123456789abcdef", "read"], home, typed="yes\n")[0] == 2
    assert run(["config", "rule-override", OS, ident, "bogus"], home, typed="yes\n")[0] == 2
    assert run(["config", "rule-override", "no-such", ident, "read"], home, typed="yes\n")[0] == 2
    assert snapshot(home) == before


def test_the_hand_written_override_is_found_and_adopt_works_for_the_rules_place(home: Home) -> None:
    from commandpilot.safety.classify.overrides import RuleOverride, dump_file_text

    rules = load_rules(OS)
    ref = refs_for_reasons(rules, [r.entry_id for r in classify("apt-get install squid", rules=rules).reasons if r.entry_id])[0]
    item = RuleOverride(OS, ref.file, ref.section, ref.ident, ref.item, "change", "read")
    overrides_file(home).parent.mkdir(parents=True, exist_ok=True)
    overrides_file(home).write_text(dump_file_text({OS: (item,)}), encoding="utf-8")
    code, out, _ = run(["rules", "check", "apt-get install squid"], home, tty=False)
    assert "分類: 変更" in out  # 確かめるまで効かない
    code, out, _ = run(["rules", "overrides"], home, tty=False)
    assert "確かめ待ち" in out
    code, out, _ = run(["config", "show"], home, tty=False)
    assert "rules:linux" in out and "overrides" in out
    code, _, err = run(["config", "adopt", "rules:linux", "overrides"], home, typed="yes\n")
    assert code == 0, err
    code, out, _ = run(["rules", "check", "apt-get install squid"], home, tty=False)
    assert "分類: 参照系" in out
    entries = [entry for entry in audit_entries(home.world) if entry["kind"] == "rule_override_changed"]
    assert len(entries) == 1
