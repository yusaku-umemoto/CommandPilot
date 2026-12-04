"""REQ-63：「常に承認」（人が承認の画面で境目を選んだ、先頭の語の並び）。当たる・当たらない・申し出の対象。値はすべて架空。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import Category, Classification, Mark, StandingRead, classify, classify_batch
from tests.safety.classify.support import C, R, U, cisco_rules, default_rules

FOLDER = "東京/本社"


def stand(*words: str, rest: bool = True, options: tuple[str, ...] = ()) -> StandingRead:
    return StandingRead(FOLDER, tuple(words), rest, options)


def run(line: str, *reads: StandingRead) -> Classification:
    return classify(line, rules=default_rules(), standing_reads=reads)


# ---- 先頭の語の並びの比べ方 ----


def test_the_boundary_is_the_leading_words_and_the_rest_may_be_anything():
    status = stand("acmectl", "status")
    assert run("acmectl status nginx", status).category is R
    assert run("acmectl status", status).category is R
    assert run("acmectl status web1 web2", status).category is R


def test_a_different_sub_word_is_asked_again():
    status = stand("acmectl", "status")
    assert run("acmectl stop nginx", status).category is U
    assert run("acmectl", status).category is U
    assert run("acmectl-other status", status).category is U
    assert run("other acmectl status", status).category is U


def test_this_line_only_matches_the_exact_number_of_words():
    exact = stand("acmectl", "status", "nginx", rest=False)
    assert run("acmectl status nginx", exact).category is R
    assert run("acmectl status nginx --all", exact).category is U
    assert run("acmectl status", exact).category is U
    assert run("acmectl status nginx extra", exact).category is U


def test_a_new_option_after_the_boundary_is_asked_again():
    status = stand("acmectl", "status", options=("-v",))
    assert run("acmectl status nginx -v", status).category is R
    assert run("acmectl status -v nginx", status).category is R
    assert run("acmectl status nginx --force", status).category is U
    assert run("acmectl status nginx -x", status).category is U
    assert run("acmectl status -v -x", status).category is U
    # オプションが無かったとき承認したものには、オプションの付いた形は当たらない
    plain = stand("acmectl", "status")
    assert run("acmectl status -v", plain).category is U


def test_the_boundary_can_be_just_the_command_name():
    anything = stand("acmectl")
    assert run("acmectl status", anything).category is R
    assert run("acmectl stop", anything).category is R
    assert run("acmectl --help", anything).category is U  # 承認のときに無かったオプション


def test_an_empty_standing_read_never_matches():
    assert not StandingRead(FOLDER, (), True).matches(("acmectl",))
    assert run("acmectl status", StandingRead(FOLDER, (), True)).category is U


def test_matching_compares_the_original_words_without_guessing():
    status = stand("acmectl", "status")
    assert run("ACMECTL status", status).category is U
    assert run('acmectl "status" web', status).category is R  # 引用符を外した語で比べる
    assert run("acmectl status", stand("acmectl", "stat")).category is U  # 語の頭の一致では当たらない


def test_the_matching_words_are_recorded_with_the_reason():
    status = stand("acmectl", "status")
    result = run("acmectl status nginx", status)
    assert result.standing == status
    assert result.judge_eligible is False
    reason = next(reason for reason in result.reasons if reason.section == "許可リスト（常に許可）")
    assert FOLDER in reason.text and "acmectl status" in reason.text and "に一致しました" in reason.text
    assert result.to_dict()["standing"] == {"folder": FOLDER, "words": ["acmectl", "status"], "rest": True, "options": []}


def test_without_a_standing_read_nothing_changes():
    result = run("acmectl status nginx")
    assert result.category is U and result.standing is None and result.judge_eligible is True
    assert result.to_dict()["standing"] is None


def test_a_path_call_is_compared_by_the_path_word():
    path_call = stand("/opt/acme/bin/acmectl", "status")
    assert run("/opt/acme/bin/acmectl status web", path_call).category is R
    assert run("/opt/acme/bin/acmectl stop", path_call).category is U
    assert run("/opt/acme/bin/acmectl status", stand("acmectl", "status")).category is U
    assert run("/opt/acme/bin/acmectl status web", path_call).opaque is False


def test_the_first_matching_read_is_used_among_several():
    reads = (stand("acmectl", "stop"), stand("acmectl", "status"))
    assert run("acmectl status", *reads).standing == reads[1]


# ---- パイプは部分ごとに見る ----


def test_a_pipe_is_looked_at_part_by_part():
    status = stand("acmectl", "status")
    assert run("acmectl status | grep ok", status).category is R
    assert run("acmectl status | head -n 5", status).category is R
    assert run("acmectl stop | grep ok", status).category is U


def test_a_pipe_to_something_that_is_not_a_filter_is_not_read():
    status = stand("acmectl", "status")
    assert run("acmectl status | tee /tmp/x", status).category is not R
    assert run("acmectl status | othertool x", status).category is U
    # パイプの右の部分には当てない（右が覚えた並びでも読み取りにならない）
    assert run("ls | acmectl status", status).category is U


def test_the_standing_read_of_the_left_part_does_not_loosen_the_right_part():
    status = stand("acmectl", "status")
    assert run("acmectl status | sed -i s/a/b/ x", status).category is not R


# ---- 効かない場面 ----


@pytest.mark.parametrize(
    "line",
    [
        "acmectl status > /tmp/out",
        "acmectl status >> /tmp/out",
        "acmectl status; ls",
        "ls; acmectl status",
        "acmectl status && ls",
        "acmectl status || ls",
        "acmectl status &",
        "acmectl status $(whoami)",
        "acmectl status `whoami`",
        "acmectl status $HOME",
        "acmectl status *",
        "acmectl status ~/x*",
    ],
)
def test_marks_redirects_and_shell_symbols_still_win(line):
    result = run(line, stand("acmectl", "status"))
    assert result.category is not R, line
    assert result.standing is None or result.category is not R


@pytest.mark.parametrize(
    ("line", "mark"),
    [
        ("acmectl status /etc/shadow", Mark.SECRET_FILE),
        ("acmectl status http://203.0.113.5/x", Mark.EXTERNAL_SEND),
    ],
)
def test_marks_are_kept_when_the_part_matches(line, mark):
    result = run(line, stand("acmectl", "status"))
    assert result.category is R  # 印は分類を変えない。承認の要否は印を見る側（外への送信・秘密ファイル）が決める
    assert mark in result.marks


def test_a_harmless_stderr_redirect_does_not_block():
    assert run("acmectl status 2>/dev/null", stand("acmectl", "status")).category is R
    assert run("acmectl status 2>&1", stand("acmectl", "status")).category is R


def test_names_in_the_lists_are_not_touched():
    for line, reads in [
        ("rm -rf /tmp/x", [stand("rm")]),
        ("rm -rf /tmp/x", [stand("rm", "-rf")]),
        ("systemctl restart nginx", [stand("systemctl", "restart")]),
        ("cp a b", [stand("cp")]),
        ("ls /x", [stand("ls")]),
        ("curl http://203.0.113.5/", [stand("curl")]),
        ("python3 -c 'print(1)'", [stand("python3")]),
        ("tail -f /var/log/x", [stand("tail")]),
        ("ping 192.0.2.1", [stand("ping")]),
        ("sudo acmectl status", [stand("sudo", "acmectl", "status"), stand("acmectl", "status")]),
    ]:
        before = run(line)
        after = run(line, *reads)
        assert after.category is before.category, line
        assert after.standing is None, line
        assert after.opaque is before.opaque, line


@pytest.mark.parametrize(
    "line",
    ["alias ls=foo", "export PATH=/x", "trap x EXIT", "exit", "exec acmectl", "sh", "bash", "su", "sudo -i", "sudo -s", "sudo su", "script", "tmux",
     "hash -p /x ls", "enable -n test", "function foo { ls; }", "ssh 192.0.2.1", "PATH=/x acmectl status", "LD_PRELOAD=/x acmectl status",
     "eval ls", "source x", ". x", "bash -c ls"],
)
def test_the_rules_added_by_req63_and_the_older_opaque_forms_are_never_overridden(line):
    words = tuple(line.split())
    reads = [stand(*words[:count]) for count in range(1, len(words) + 1)] + [stand(*words, rest=False)]
    result = run(line, *reads)
    assert result.category is U, line
    assert result.standing is None, line


def test_sudo_and_other_prefixes_are_not_stripped_for_a_standing_read():
    status = stand("acmectl", "status")
    assert run("sudo acmectl status", status).category is not R
    assert run("env FOO=1 acmectl status", status).category is not R
    assert run("timeout 5 acmectl status", status).category is not R
    assert run("FOO=1 acmectl status", status).category is not R


def test_a_danger_command_name_inside_the_arguments_is_asked_again():
    status = stand("acmectl", "status")
    assert run("acmectl status reboot", status).category is U
    assert run("acmectl status reboot", status).standing is None


def test_a_standing_read_does_not_apply_to_a_network_device_list():
    assert classify("acmectl status", rules=cisco_rules(), standing_reads=[stand("acmectl", "status")]).standing is None
    batch = classify_batch(["show version"], rules=cisco_rules(), standing_reads=[stand("show")])
    assert batch[0].standing is None


# ---- classify_batch ----


def test_classify_batch_passes_the_standing_reads_to_each_line():
    status = stand("acmectl", "status")
    lines = classify_batch(["acmectl status web", "acmectl stop web", "ls"], rules=default_rules(), standing_reads=[status])
    assert [line.category for line in lines] == [R, U, R]
    assert lines[0].standing == status and lines[1].standing is None


# ---- 申し出の対象 ----


def test_candidates_are_the_original_words_of_an_unlisted_command():
    result = run("acmectl status nginx")
    assert result.standing_candidates == (("acmectl", "status", "nginx"),)


def test_a_path_call_is_a_candidate():
    assert run("/opt/acme/bin/acmectl status").standing_candidates == (("/opt/acme/bin/acmectl", "status"),)


def test_candidates_of_a_pipe_are_the_left_part_only():
    assert run("acmectl status | grep ok").standing_candidates == (("acmectl", "status"),)
    assert run("ls | acmectl status").standing_candidates == ()


@pytest.mark.parametrize(
    "line",
    [
        "ls -l",  # 一覧にある
        "rm -rf /tmp/x",
        "sudo acmectl status",
        "FOO=1 acmectl status",
        "acmectl status; ls",
        "acmectl status && ls",
        "acmectl status $(whoami)",
        "acmectl status $HOME",
        "acmectl status *",
        "acmectl status reboot",
        "alias x=y",
        "export PATH=/x",
        "bash",
        "bash -c ls",
        "ssh 192.0.2.1",
        "python3 x.py",
        "",
    ],
)
def test_lines_that_cannot_be_offered_have_no_candidates(line):
    assert run(line).standing_candidates == (), line


def test_reclassifying_with_the_candidate_as_this_line_only_tells_whether_an_offer_makes_sense():
    """ゲートの確かめの形：候補を「この行だけ」で覚えたと仮定して分類し直し、行が読み取りになるかを見る。"""

    def offerable(line: str) -> bool:
        first = run(line)
        if len(first.standing_candidates) != 1:
            return False
        trial = StandingRead(FOLDER, first.standing_candidates[0], rest=False)
        return run(line, trial).category is R

    assert offerable("acmectl status nginx")
    assert offerable("acmectl status nginx | grep ok")
    assert offerable("acmectl status 2>/dev/null")
    assert not offerable("acmectl status > /tmp/out")
    assert not offerable("acmectl status /etc/shadow --x > /tmp/y")
    assert not offerable("acmectl status | tee /tmp/x")
    assert not offerable("acmectl status | othertool x")
    assert not offerable("acmectl status $(whoami)")
    assert not offerable("ls")
    assert not offerable("rm -rf /x")


def test_a_change_listed_command_is_never_a_candidate_even_with_options():
    for line in ["systemctl restart nginx", "cp a b", "mv a b", "chmod 600 x"]:
        result = run(line)
        assert result.category in (C, Category.DANGER, U) and result.standing_candidates == (), line
