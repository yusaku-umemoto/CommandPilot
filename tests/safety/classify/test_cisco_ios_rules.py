"""cisco-ios.yaml の形と、利用者の追加（ADR-0014 決定5。REQ-47）：形の誤りは起動時の誤り。利用者の追加は厳しくする向きだけ。"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from commandpilot.safety.classify import RuleFormatError, load_rules
from commandpilot.safety.classify.loader import RULES_DIR
from tests.safety.classify.support import C, D, EXTERNAL, LOSS, NEVER, R, U, cisco_rules, run_cisco, write_user_rules

SOURCE = "ユーザー追加ルール user-rules/cisco-ios.yaml"


def copy_defaults(tmp_path: Path, old: str | None = None, new: str = "") -> Path:
    target = tmp_path / "rules"
    target.mkdir()
    for name in ("common.yaml", "cisco-ios.yaml"):
        shutil.copy(RULES_DIR / name, target / name)
    if old is not None:
        path = target / "cisco-ios.yaml"
        text = path.read_text(encoding="utf-8")
        assert old in text, old
        path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return target


def user_rules(tmp_path: Path, cisco: str | None = None, common: str | None = None):
    directory = tmp_path / "user-rules"
    directory.mkdir(parents=True)
    if cisco is not None:
        write_user_rules(directory, "cisco-ios.yaml", cisco)
    if common is not None:
        write_user_rules(directory, "common.yaml", common)
    return load_rules("cisco-ios", user_rules_dir=directory)


# ---- 既定の一覧 ----


def test_the_default_cisco_list_is_read():
    rules = cisco_rules()
    network = rules.network
    assert rules.os_kind == "cisco-ios" and network is not None and rules.user_errors == ()
    assert network.read_words and network.read_pipe_words and network.session_lines and network.heavy
    assert network.danger and network.change and network.opaque and network.loss_config and network.never_ends
    assert {item.source for item in network.danger} == {"cisco-ios.yaml"}
    assert [item.item for item in network.danger] == [
        "reload", "write erase", "erase", "format", "delete", "install", "debug", "clear", "crypto key zeroize", "configure replace",
        "configure memory", "configure network", "configure overwrite-network"]
    assert [item.item for item in network.change] == ["configure", "copy", "write", "no", "enable", "disable", "terminal"]
    assert [item.item for item in network.opaque] == ["tclsh", "event manager run", "send", "archive download-sw", "request platform software", "guestshell"]
    assert [item.item for item in network.external_send] == ["write network"]
    assert {item.source for item in network.external_send} == {"cisco-ios.yaml"}
    assert [item.item for item in network.session_end] == ["logout", "exit", "quit", "disconnect"]
    assert [item.item for item in network.session_end if item.outside_config_only] == ["exit"]
    assert network.error_patterns == (
        "% Invalid input detected", "% Incomplete command", "% Ambiguous command", "% Unknown command", "% Bad", "% Error", "% Invalid",
        "%Invalid", "%Incomplete", "%Ambiguous", "%Unknown", "%Bad", "%Error")
    assert [item.item for item in network.loss_config] == [
        "shutdown", "ip address", "ip route", "access-list", "ip access-list", "ip access-group", "access-class", "switchport", "vrf", "ip vrf",
        "ipv6 address", "ipv6 route", "ipv6 access-list", "ipv6 traffic-filter"]
    assert [item.item for item in network.never_ends] == ["terminal monitor"]
    assert [item.item for item in network.change if item.except_session] == ["terminal"]


def test_common_url_schemes_and_pipe_words_are_read_for_cisco_too():
    rules = cisco_rules()
    assert {scheme for scheme, _ in rules.url_schemes} >= {"tftp:", "ftp:", "scp:"}
    assert sorted(rules.pipe_words) == ["append", "redirect", "tee"]


def test_linux_rules_have_no_network_part():
    assert load_rules("linux").network is None


def test_the_copy_in_tmp_is_read_the_same_way(tmp_path):
    rules = load_rules("cisco-ios", defaults_dir=copy_defaults(tmp_path))
    assert rules.network == cisco_rules().network


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("version: 1", "version: 2", "version"),
        ("  - {words: \"reload\", note: \"機器を再起動する\"}", "  - {words: \"reload\", oops: 1}", "知らない項目"),
        ("  - {words: \"reload\", note: \"機器を再起動する\"}", "  - {note: \"x\"}", "words がありません"),
        ("  - {words: \"reload\", note: \"機器を再起動する\"}", "  - {words: \"\"}", "語の並び"),
        ("  - {words: \"reload\", note: \"機器を再起動する\"}", "  - {words: [reload]}", "語の並び"),
        ("  - {words: \"reload\", note: \"機器を再起動する\"}", "  - {words: \"reload\", note: \"\"}", "空でない文字列"),
        ("  - {words: \"reload\", note: \"機器を再起動する\"}", "  - {words: \"reload\", except_session: true}", "except_session"),
        ("  - {words: \"configure\", note", "  - {words: \"configure\", except_session: 1, note", "true か false"),
        ("      example:\n        - {before: \"terminal monitor\", after: \"show logging\"}\n", "", "example"),
        ("{before: \"terminal monitor\", after: \"show logging\"}", "{before: \"terminal monitor\"}", "before と after"),
        ("    - display\n    - show", "    - display\n    - 1", "文字列でない値"),
        ("  words:\n    - display", "  oops: 1\n  words:\n    - display", "知らない項目"),
        # REQ-50：外への送信の語の並び（marks.external_send.words）の形
        ("{words: \"write network\", note", "{words: \"write network\", except_session: true, note", "except_session"),
        ("{words: \"write network\", note", "{words: \"write network\", outside_config_only: true, note", "outside_config_only"),
        ("{words: \"write network\", note", "{words: \"write network\", example: [{before: a, after: b}], note", "example"),
        ("{words: \"write network\", note", "{words: \"write network\", oops: 1, note", "知らない項目"),
        ("    words:\n      - {words: \"write network\"", "    oops: 1\n    words:\n      - {words: \"write network\"", "知らない項目"),
        ("    words:\n      - {words: \"write network\"", "    words:\n      - {note: \"x\"}\n      - {words: \"write network\"", "words がありません"),
    ],
)
def test_a_wrong_shape_in_the_default_list_is_a_startup_error(tmp_path, old, new, message):
    directory = copy_defaults(tmp_path, old, new)
    with pytest.raises(RuleFormatError) as caught:
        load_rules("cisco-ios", defaults_dir=directory)
    assert message in str(caught.value) or message in caught.value.message
    assert caught.value.file == "cisco-ios.yaml"


def test_a_section_that_is_not_a_list_is_a_startup_error(tmp_path):
    directory = copy_defaults(tmp_path)
    path = directory / "cisco-ios.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "\nopaque: x\n", encoding="utf-8")  # 後ろの定義が前を置き換える（YAML）
    with pytest.raises(RuleFormatError) as caught:
        load_rules("cisco-ios", defaults_dir=directory)
    assert "並びではありません" in caught.value.message


def test_a_missing_default_file_is_a_startup_error(tmp_path):
    directory = copy_defaults(tmp_path)
    (directory / "cisco-ios.yaml").unlink()
    with pytest.raises(RuleFormatError):
        load_rules("cisco-ios", defaults_dir=directory)


# ---- 利用者の追加 ----


def test_no_user_rules_means_nothing_changes(tmp_path):
    assert load_rules("cisco-ios", user_rules_dir=tmp_path / "none") == cisco_rules()


def test_a_user_danger_item_takes_effect_and_is_matched_by_abbreviation(tmp_path):
    rules = user_rules(tmp_path, "version: 1\ndanger:\n  - {words: \"snmp-server community\", note: コミュニティを変える}\n")
    assert rules.user_errors == ()
    hit = run_cisco("snmp-server community x RW", rules=rules)
    assert hit.category is D
    reason = next(r for r in hit.reasons if r.section == "危険")
    assert reason.source == SOURCE and reason.item == "snmp-server community" and "コミュニティを変える" in reason.text
    assert run_cisco("sn comm x", rules=rules).category is D
    assert run_cisco("reload", rules=rules).category is D  # 既定は効いたまま


def test_user_opaque_loss_never_ends_and_url_scheme_take_effect(tmp_path):
    text = (
        "version: 1\n"
        "opaque:\n  - {words: \"guestshell run\"}\n"
        "marks:\n"
        "  external_send:\n    url_schemes: [\"nfs:\"]\n"
        "  connection_loss:\n    config_mode:\n      - {words: \"snmp-server host\"}\n"
        "  never_ends:\n    - words: \"monitor capture\"\n      example:\n        - {before: monitor capture, after: show monitor capture}\n"
    )
    rules = user_rules(tmp_path, text)
    assert rules.user_errors == ()
    assert run_cisco("guestshell run x", rules=rules).opaque
    assert EXTERNAL in run_cisco("copy run nfs://192.0.2.10/x", rules=rules).marks
    assert run_cisco("snmp-server host 192.0.2.5 x", "config", rules=rules).marks == (LOSS,)
    assert run_cisco("monitor capture start", rules=rules).marks == (NEVER,)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("version: 1\nunisonpilot_read:\n  words: [conf]\n", "写した参照系の一覧には追加できません"),
        ("version: 1\nread:\n  - {words: show}\n", "参照系へは追加できません"),
        ("version: 1\nread_with_target:\n  - {words: telnet}\n", "参照系へは追加できません"),
        ("version: 1\nchange:\n  - {words: foo}\n", "変更の一覧へは追加できません"),
        ("version: 1\ndanger:\n  - {words: foo, remove: true}\n", "追加できません"),
        ("version: 1\nmarks:\n  heavy_read:\n    - {words: foo}\n", "知らない項目"),
        ("version: 1\nmarks:\n  never_ends:\n    - {words: foo}\n", "example"),
        ("version: 1\ndanger:\n  - {words: foo, except_session: true}\n", "except_session"),
        ("version: 1\nmarks:\n  external_send:\n    url_schemes: [nfs]\n", ":"),
        # REQ-50：語の並びで外への送信の印を付ける書き方は、既定の一覧だけ
        ("version: 1\nmarks:\n  external_send:\n    words:\n      - {words: \"copy run\"}\n", "既定の一覧だけで使えます"),
        ("version: 2\n", "version"),
        ("not: [valid", "YAML"),
    ],
)
def test_user_additions_that_loosen_or_are_wrong_are_refused_and_the_default_stays(tmp_path, text, message):
    rules = user_rules(tmp_path, text)
    assert rules.user_errors, text
    assert any(message in error.text() for error in rules.user_errors), [e.text() for e in rules.user_errors]
    assert all(error.file == "user-rules/cisco-ios.yaml" for error in rules.user_errors)
    assert rules.network == cisco_rules().network  # そのファイルだけを使わない（既定の一覧は効いたまま）
    assert run_cisco("sh run", rules=rules).category is R


def test_a_user_external_send_words_is_refused_with_a_concrete_message_and_the_default_mark_stays(tmp_path):
    rules = user_rules(tmp_path, "version: 1\nmarks:\n  external_send:\n    words:\n      - {words: \"copy run\"}\n")
    assert [error.text() for error in rules.user_errors] and "url_schemes を使ってください" in rules.user_errors[0].text()
    assert rules.network is not None and [item.item for item in rules.network.external_send] == ["write network"]
    assert EXTERNAL in run_cisco("wr net", rules=rules).marks
    assert EXTERNAL not in run_cisco("copy run start", rules=rules).marks  # 断った項目は効かない
    assert run_cisco("sh run", rules=rules).category is R


def test_the_user_common_file_is_read_for_cisco_url_schemes_and_command_forms(tmp_path):
    rules = user_rules(tmp_path, common=(
        "version: 1\n"
        "danger:\n  - {command: wipe-tool}\n"
        "marks:\n  external_send:\n    url_schemes: [\"nfs:\"]\n"
    ))
    assert rules.user_errors == ()
    assert EXTERNAL in run_cisco("copy run nfs://192.0.2.10/x", rules=rules).marks  # URL の形はそのまま効く
    assert run_cisco("wipe-tool", rules=rules).category is D  # 1語目をコマンド名として照らす
    assert run_cisco("wipe-tool", "config", rules=rules).category is D
    assert run_cisco("show version", rules=rules).category is R


def test_the_user_common_file_cannot_loosen_cisco_either(tmp_path):
    rules = user_rules(tmp_path, common="version: 1\nread:\n  - {command: foo}\n")
    assert rules.user_errors and rules.network == cisco_rules().network
    assert run_cisco("foo", rules=rules).category is U


def test_the_linux_only_pipe_filters_are_not_used_for_cisco():
    """既定の common.yaml の pipe_filters（grep・awk など Linux の道具）は、cisco-ios では使わない。"""
    assert run_cisco("show run | grep x").category is U
    assert run_cisco("show run | awk x").category is U
    assert not run_cisco("show run | grep x").judge_eligible


def test_a_cisco_change_item_is_not_lowered_by_user_additions(tmp_path):
    rules = user_rules(tmp_path, "version: 1\ndanger:\n  - {words: foo}\n")
    assert run_cisco("conf t", rules=rules).category is C
