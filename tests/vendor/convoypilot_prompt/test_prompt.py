"""プロンプトの照合（ADR-0003 決定4〜6・決定11、ADR-0022 決定2・決定4）。"""

import pytest

from commandpilot.terminal.completion.prompt import (
    accepts_planned_rename,
    base_shape_ok,
    hostname_candidate,
    is_login_question,
    learn_prompt,
    match_prompt,
    planned_rename_target,
    split_prompt_line,
)
from commandpilot.terminal.completion.types import INITIAL_PROMPT_STATE, HostnameCandidate, PromptState


def _state(base):
    return PromptState(base=base, terminators=frozenset({">", "#"}), privilege="#", mode=None)


KYOTEN = _state("KYOTEN-A-SW01")


# ---- 学習（決定4、ADR-0022 決定2）


@pytest.mark.parametrize("line,privilege,mode", [
    ("EXAMPLE-SW01#", "#", None),
    ("EXAMPLE-SW01>", ">", None),
    ("EXAMPLE-SW01(config)#", "#", "config"),
])
def test_learn_prompt(line, privilege, mode):
    state = learn_prompt(line)
    assert state is not None
    assert state.base == "EXAMPLE-SW01"
    assert state.privilege == privilege
    assert state.mode == mode
    assert state.terminators == {">", "#"}


@pytest.mark.parametrize("line,mode", [("Si-R G200# ", None), ("Si-R G200(config)# ", "config")])
def test_learn_prompt_sir(line, mode):
    state = learn_prompt(line)
    assert state is not None
    assert state.base == "Si-R G200"
    assert state.mode == mode


@pytest.mark.parametrize("line", [
    "Si-R  G200#", " SW01#", "SW01 #", "rommon 1 >", "#", "a\tb#", "Password:", "Username: ", "Login: ",
    "switch:", "Proceed with reload? [confirm]", "--More--", "", "SW\x0101#",
])
def test_learn_prompt_rejects(line):
    assert learn_prompt(line) is None


@pytest.mark.parametrize("line,term", [("EXAMPLE-SW01$", "$"), ("EXAMPLE-SW01%", "%")])
def test_learn_prompt_extra_terminators(line, term):
    state = learn_prompt(line)
    assert state is not None
    assert state.terminators == {">", "#", term}
    assert state.privilege == term


# ---- ログインの質問（ADR-0022 決定4）


@pytest.mark.parametrize("line,expected", [
    ("Login:", True),
    ("login: ", True),
    ("USERNAME:", True),
    ("Password:", True),
    ("Password for x?", False),
    ("EXAMPLE-SW01#", False),
])
def test_is_login_question(line, expected):
    assert is_login_question(line) is expected


# ---- 形と分け方


def test_base_shape_ok():
    assert base_shape_ok("Si-R G200")
    assert not base_shape_ok("")
    assert not base_shape_ok(" a")
    assert not base_shape_ok("a ")
    assert not base_shape_ok("a  b")
    assert not base_shape_ok("a\tb")
    assert not base_shape_ok("a\x7fb")
    assert not base_shape_ok("a\x85b")


def test_split_prompt_line():
    assert split_prompt_line("SW01(config-if)# ") == ("SW01", "config-if", "#")
    assert split_prompt_line("SW01#") == ("SW01", None, "#")
    assert split_prompt_line("SW01(con fig)#") == ("SW01(con fig)", None, "#")
    assert split_prompt_line("SW01()#") == ("SW01()", None, "#")
    assert split_prompt_line("#") is None
    assert split_prompt_line("  ") is None


# ---- いつものプロンプト（ADR-0003 決定5 の例の表）


@pytest.mark.parametrize("line,truncated", [
    ("KYOTEN-A-SW01#", False),
    ("KYOTEN-A-SW01>", False),
    ("KYOTEN-A-SW01(config-if-range)#", False),
    ("KYOTEN-A(config-if)#", True),
    ("KYOTEN-A-SW01# ", False),
])
def test_match_prompt_examples_prompt(line, truncated):
    m = match_prompt(line, KYOTEN)
    assert m is not None
    assert m.truncated is truncated
    assert m.privilege == line.rstrip()[-1]


@pytest.mark.parametrize("line", [
    "KYOTEN-A#",
    "KYOT(config)#",
    "Proceed with reload? [confirm]",
    "Destination filename [startup-config]?",
    "KYOTEN-B-SW02(config)#",
    "--More--",
    "switch:",
    "Password:",
    "rommon 1 >",
    "##########",
    "KYOTEN-A-SW01#\n",
])
def test_match_prompt_examples_not_prompt(line):
    assert match_prompt(line, KYOTEN) is None


def test_match_prompt_mode_and_privilege():
    m = match_prompt("KYOTEN-A-SW01(config-if-range)#", KYOTEN)
    assert m.mode == "config-if-range"
    assert match_prompt("KYOTEN-A-SW01>", KYOTEN).privilege == ">"


def test_match_prompt_short_base_needs_exact():
    assert match_prompt("SW(config)#", _state("SW01")) is None
    assert match_prompt("SW01(config)#", _state("SW01")) is not None


def test_match_prompt_sir():
    sir = _state("Si-R G200")
    assert match_prompt("Si-R G200# ", sir) is not None
    assert match_prompt("Si-R G200(config)# ", sir).mode == "config"
    assert match_prompt("Si-R G2(config)#", sir) is None


def test_match_prompt_before_learning():
    assert match_prompt("EXAMPLE-SW01#", INITIAL_PROMPT_STATE) is None


def test_match_prompt_learned_terminator():
    state = learn_prompt("EXAMPLE-SW01$")
    assert match_prompt("EXAMPLE-SW01$", state) is not None
    assert match_prompt("EXAMPLE-SW01%", state) is None


def test_match_prompt_min_truncated_base_argument():
    assert match_prompt("KYOT(config)#", KYOTEN, min_truncated_base=4).truncated is True


# ---- ホスト名の候補（決定5 の1・2）


@pytest.mark.parametrize("line,expected", [
    ("KYOTEN-A#", HostnameCandidate(base="KYOTEN-A", mode=None, privilege="#", prefix_excluded=False)),
    ("KYOT(config)#", HostnameCandidate(base="KYOT", mode="config", privilege="#", prefix_excluded=True)),
    ("KYOTEN-B-SW02(config)#",
     HostnameCandidate(base="KYOTEN-B-SW02", mode="config", privilege="#", prefix_excluded=False)),
    ("KYOTEN-A-SW01-NEW(config)#",
     HostnameCandidate(base="KYOTEN-A-SW01-NEW", mode="config", privilege="#", prefix_excluded=True)),
    ("Switch>", HostnameCandidate(base="Switch", mode=None, privilege=">", prefix_excluded=False)),
])
def test_hostname_candidate(line, expected):
    assert hostname_candidate(line, KYOTEN) == expected


@pytest.mark.parametrize("line", [
    "##########", "!!!!", "rommon 1 >", "Si-R G200#", "KYOTEN-A-SW01#", "KYOTEN-A(config)#", "Password:",
    "....#",
])
def test_hostname_candidate_none(line):
    assert hostname_candidate(line, KYOTEN) is None


def test_hostname_candidate_before_learning():
    assert hostname_candidate("EXAMPLE-SW02#", INITIAL_PROMPT_STATE) is None


# ---- 計画にある改名（決定5 の3）


def test_planned_rename_target():
    commands = ("hostname",)
    assert planned_rename_target(["interface Gi1/0/1", "hostname EXAMPLE-SW02"], commands) == "EXAMPLE-SW02"
    assert planned_rename_target(["host EXAMPLE-SW02"], commands) == "EXAMPLE-SW02"
    assert planned_rename_target(["hostname a b"], commands) is None
    assert planned_rename_target(["hostname EXAMPLE-SW02"], ()) is None
    assert planned_rename_target(["hostname EXAMPLE-SW02", "hostname EXAMPLE-SW03"], commands) == "EXAMPLE-SW03"
    assert planned_rename_target([], commands) is None


def test_planned_rename_target_any_of_the_commands():
    """hostnameCommand は並び（REQ-53）。どれかの語＋名前の2語の行を改名とみなす。"""
    commands = ("hostname", "sysname")
    assert planned_rename_target(["hostname TEST-SW02"], commands) == "TEST-SW02"
    assert planned_rename_target(["sysname TEST-SW02"], commands) == "TEST-SW02"
    assert planned_rename_target(["sysname TEST-SW02", "hostname TEST-SW03"], commands) == "TEST-SW03"
    assert planned_rename_target(["sysname TEST-SW02"], ("hostname",)) is None
    assert planned_rename_target(["show clock"], commands) is None


def test_planned_rename_target_refuses_a_bare_string():
    with pytest.raises(TypeError):
        planned_rename_target(["hostname TEST-SW02"], "hostname")


def test_accepts_planned_rename():
    target = "EXAMPLE-SW02-LONGNAME"
    assert accepts_planned_rename(hostname_candidate("EXAMPLE-SW02-LONGNAME#", KYOTEN), target)
    assert accepts_planned_rename(hostname_candidate("EXAMPLE-SW02-L(config)#", KYOTEN), target)
    assert not accepts_planned_rename(hostname_candidate("EXAMPLE-SW02-L#", KYOTEN), target)
    assert not accepts_planned_rename(hostname_candidate("EXAMP(config)#", KYOTEN), target)
    assert not accepts_planned_rename(hostname_candidate("OTHER-NAME#", KYOTEN), target)
