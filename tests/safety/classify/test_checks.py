"""データで書けない、名前つきの判定（ADR-0014 決定2。REQ-36）：sed・awk・kill・回数・書き先。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify.checks import (
    CHECKS,
    CheckContext,
    awk_program_is_safe,
    destination_is_danger_target,
    kill_targets_init_or_all,
    missing_count,
    no_shell_macro,
    path_matches_target,
    sed_script_is_safe,
    writes_to_danger_target,
)

CTX = CheckContext(danger_targets=("/etc/*", "/dev/sd*", "/dev/nvme*", "/dev/vd*", "/proc/sysrq-trigger"))


def sed(*args: str) -> bool:
    return sed_script_is_safe(tuple(args), CTX)


def awk(*args: str) -> bool:
    return awk_program_is_safe(tuple(args), CTX)


def test_the_registry_has_the_names_the_data_uses():
    assert set(CHECKS) == {
        "sed_script_is_safe", "awk_program_is_safe", "kill_targets_init_or_all", "missing_count", "writes_to_danger_target",
        "destination_is_danger_target", "no_shell_macro", "kubectl_get_shows_secret_data", "apt_simulate_without_value",
        "find_exec_runs_reads", "find_runs_other_commands", "sets_dangerous_variable",
        # 2026-12-09 のバグ調査の直しで足した
        "sfdisk_lists_only", "sfdisk_changes", "sgdisk_prints_only", "sgdisk_changes", "service_name_is_plain", "nft_script_flushes_ruleset",
        "kills_everything", "stdin_is_terminal", "names_raw_device", "ps_shows_environment", "ping_runs_long", "ping_is_heavy",
        "names_private_ssh_file", "moves_danger_directory",
    }


# ---- kubectl get（secret の中身を出す形）。値は架空 ----

KUBECTL_SECRET_DATA = [
    ("get", "secret", "db", "-o", "yaml"),
    ("get", "secrets", "-ojson"),
    ("-n", "app", "get", "secret/db", "--output=jsonpath={.data}"),
    ("get", "secret,configmap", "-o", "yaml"),
    ("get", "secret", "-o=yaml"),
    ("get", "secret", "--output", "yaml"),
    ("get", "secret", "-Ao", "yaml"),
    ("get", "secret", "-o", "YAML"),
    ("get", "secret", "-o", "kyaml"),
    ("get", "secret", "-o", "go-template={{.data}}"),
    ("get", "secret", "-o", "go-template-file=t.tpl"),
    ("get", "secret", "-o", "custom-columns=D:.data"),
    ("get", "secret", "-o", "template={{.data}}"),
    ("get", "secret", "-o", "templatefile=t.tpl"),
    ("get", "secret", "-o", "jsonpath-file=p.txt"),
    ("get", "secret", "--template={{.data}}"),
    ("get", "Secret", "-o", "json"),
    ("get", "secrets.v1.", "-o", "json"),
    ("get", "pod/a", "secret/b", "-o", "yaml"),
    ("--request-timeout", "5", "get", "secret", "-o", "yaml"),
    ("-o", "yaml", "get", "secret"),
    ("get", "$R", "-o", "yaml"),
    ("get", "secret", "-o", "$F"),
    ("get", "-f", "x.yaml", "-o", "yaml"),
    ("get", "--raw", "/api/v1/namespaces/app/secrets/db"),
    ("get", "--raw=/API/V1/SECRETS"),
    ("get", "--raw", "$P"),
    ("get", "--raw", "/api/v1/namespaces/app/%73ecrets/db"),
    ("get", "--raw", "/api/v1/namespaces/app/secr%65ts/db"),
    ("get", "--raw=/api/v1/namespaces/app/%53ECRETS"),
    ("get", "--raw", "/api/v1/namespaces/app/%2573ecrets/db"),
    ("get", "-o", "yaml", "--", "secret"),
]
KUBECTL_NO_SECRET_DATA = [
    ("get", "secrets"),
    ("describe", "secret", "db"),
    ("get", "configmap", "x", "-o", "yaml"),
    ("get", "secret", "db"),
    ("get", "secret", "-o", "wide"),
    ("get", "secret", "-o", "name"),
    ("get", "pods", "-o", "yaml"),
    ("get", "pods", "-o", "jsonpath={.items[*].metadata.name}"),
    ("get", "pods", "-l", "app=secret", "-o", "yaml"),
    ("get", "--raw", "/metrics"),
    ("config", "get-contexts", "-o", "name"),
    (),
    ("get",),
    ("get", "--", "secret", "-o", "yaml"),  # -- の後ろは全部が資源の名前（-o は出力の形ではない）
]


@pytest.mark.parametrize("args", KUBECTL_SECRET_DATA, ids=[" ".join(a) for a in KUBECTL_SECRET_DATA])
def test_kubectl_get_that_shows_secret_data_is_found(args):
    assert CHECKS["kubectl_get_shows_secret_data"](args, CTX) is True


@pytest.mark.parametrize("args", KUBECTL_NO_SECRET_DATA, ids=[" ".join(a) or "(none)" for a in KUBECTL_NO_SECRET_DATA])
def test_kubectl_forms_that_do_not_show_secret_data_are_not_found(args):
    assert CHECKS["kubectl_get_shows_secret_data"](args, CTX) is False


# ---- sed ----


@pytest.mark.parametrize(
    "args",
    [
        ("-n", "1,20p", "f"),
        ("-n", "$p", "f"),
        ("s/a/b/", "f"),
        ("s/a/b/g", "f"),
        ("s|a|b|", "f"),
        ("s/a/b/;s/c/d/", "f"),
        ("-n", "/start/,/end/p", "f"),
        ("-n", "/a/{p;q}", "f"),
        ("/x/d", "f"),
        ("1!G;h;$!d", "f"),
        ("-e", "s/a/b/", "-e", "s/c/d/", "f"),
        ("--expression=s/a/b/", "f"),
        ("-E", "s/(a)/\\1/", "f"),
        ("-r", "s/a+/b/", "f"),
        ("-ne", "2p", "f"),
        ("-n", "-e", "p", "f"),
        ("s/a/e/", "f"),  # 置き換えの文字 e は命令ではない
        ("s/a\\/w/b/", "f"),
        ("y/abc/xyz/", "f"),
        ("5q", "f"),
        ("s/[/]/x/", "f"),
        ("/a/I p", "f"),
        ("a text", "f"),  # a は追記の命令（標準出力へ）
        ("-s", "p", "f", "g"),
    ],
)
def test_sed_scripts_that_only_print_or_substitute_are_safe(args):
    assert sed(*args) is True


@pytest.mark.parametrize(
    "args",
    [
        ("-i", "s/a/b/", "f"),
        ("-i.bak", "s/a/b/", "f"),
        ("--in-place", "s/a/b/", "f"),
        ("--in-place=.bak", "s/a/b/", "f"),
        ("-ni", "p", "f"),
        ("-f", "script.sed", "f"),
        ("--file=script.sed", "f"),
        ("-n", "w /tmp/x", "f"),
        ("w /tmp/x", "f"),
        ("-n", "/a/w /tmp/x", "f"),
        ("1W /tmp/x", "f"),
        ("1e id", "f"),
        ("e id", "f"),
        ("s/a/b/e", "f"),
        ("s/a/b/w /tmp/x", "f"),
        ("s/a/b/gw /tmp/x", "f"),
        ("r /etc/passwd", "f"),
        ("1R /etc/passwd", "f"),
        ("p;w /tmp/x", "f"),
        ("p\nw /tmp/x", "f"),
        ("-e", "p", "-e", "w /tmp/x", "f"),
        ("/a/{w /tmp/x}", "f"),
        ("s/a/b", "f"),  # 閉じていない
        ("--unknown-option", "p", "f"),
        ("-x", "p", "f"),
        (),
        ("-n",),
        ("-e",),
        ("Z", "f"),  # 知らない命令
    ],
)
def test_sed_scripts_that_write_read_or_run_something_or_cannot_be_read_are_not_safe(args):
    assert sed(*args) is False


# ---- awk ----


@pytest.mark.parametrize(
    "args",
    [
        ("{print $1}", "f"),
        ("$3 > 5", "f"),
        ("$3 > 5 {print $1}", "f"),
        ("/error|warn/", "f"),
        ("/error/ {print $0}", "f"),
        ("NR==1", "f"),
        ("{ if ($3 > 5) print $1 }", "f"),
        ("{ if ($3 >= 5 && $4 < 3) print $1, $2 }", "f"),
        ("{ s += $1 } END { print s }", "f"),
        ("{ print $1/2 }", "f"),
        ("{ print ($1 && $2) }", "f"),
        ("-F:", "{print $1}", "/etc/group"),
        ("-F", ":", "{print $1}", "/etc/group"),
        ("-v", "x=1", "{print x}", "f"),
        ("-F/", "{print $1}", "f"),
        ("BEGIN { printf \"%d\\n\", 3 }",),
        ("{ a[$1]++ } END { for (k in a) print k, a[k] }", "f"),
        ("length($0) > 10", "f"),
        ("-e", "{print $1}", "f"),
        ("--source", "{print $1}", "f"),
    ],
)
def test_awk_programs_that_only_compute_and_print_are_safe(args):
    assert awk(*args) is True


@pytest.mark.parametrize(
    "args",
    [
        ('BEGIN{system("id")}',),
        ('{ system("id") }', "f"),
        ("{ system ( \"id\" ) }", "f"),
        ("{ print > \"/tmp/x\" }", "f"),
        ("{ print $1 > \"/tmp/x\" }", "f"),
        ("{ print $1 >> \"/tmp/x\" }", "f"),
        ("{ printf \"%s\\n\", $1 > \"/tmp/x\" }", "f"),
        ("{ printf(\"%s\\n\", $1) > \"/tmp/x\" }", "f"),
        ("{ print $1 | \"sh\" }", "f"),
        ("{ print $1 | \"cat\" }", "f"),
        ("{ \"date\" | getline x }", "f"),
        ("{ getline x < \"/etc/passwd\" }", "f"),
        ("{ print |& \"cat\" }", "f"),
        ("@load \"x\"", "f"),
        ("@include \"x\"", "f"),
        ("-f", "p.awk", "f"),
        ("-i", "inplace", "{print}", "f"),
        ("--load", "x", "{print}", "f"),
        ("--include=x", "{print}", "f"),
        ("--file=p.awk", "f"),
        (),
        ("-F:",),
    ],
)
def test_awk_programs_that_run_write_read_or_cannot_be_read_are_not_safe(args):
    assert awk(*args) is False


# ---- kill ----


@pytest.mark.parametrize(
    "args",
    [("1",), ("-9", "1"), ("-KILL", "1"), ("-SIGKILL", "1"), ("-s", "KILL", "1"), ("-9", "-1"), ("-TERM", "-1"), ("--", "-1"), ("-9", "--", "-1"), ("--signal=KILL", "1"), ("-9", "100", "1"), ("-n", "9", "1")],
)
def test_kill_of_init_or_all_is_found_after_skipping_the_signal(args):
    assert kill_targets_init_or_all(args, CTX) is True


@pytest.mark.parametrize(
    "args",
    [("-9", "123"), ("123",), ("-1", "123"), ("-HUP", "1234"), ("-9", "11"), ("-9", "100"), ("-l",), (), ("-s", "KILL", "123"), ("-9", "-12")],
)
def test_kill_of_an_ordinary_process_is_not_init_or_all(args):
    assert kill_targets_init_or_all(args, CTX) is False


# ---- 回数 ----


@pytest.mark.parametrize(
    ("args", "missing"),
    [
        ((), True),
        (("1",), True),
        (("1", "5"), False),
        (("-x", "1"), True),
        (("-x", "1", "3"), False),
        (("-d", "sda", "1", "3"), False),
        (("-S", "M", "1"), True),
        (("-S", "5", "1", "3"), False),
        (("-P", "0", "1"), True),
        (("-P", "ALL", "1", "3"), False),
        (("-n", "DEV", "1"), True),
        (("-n", "DEV", "1", "3"), False),
    ],
)
def test_missing_count_looks_for_the_interval_and_the_count(args, missing):
    assert missing_count(args, CTX) is missing


# ---- 書き先 ----


@pytest.mark.parametrize(
    ("path", "hit"),
    [
        ("/etc/hosts", True),
        ("/etc/ssh/sshd_config", True),
        ("/etc/../etc/hosts", True),
        ("/etc//hosts", True),
        ("/dev/sda", True),
        ("/dev/sda1", True),
        ("/dev/nvme0n1", True),
        ("/dev/vdb", True),
        ("/proc/sysrq-trigger", True),
        ("/tmp/x", False),
        ("/etcetera/x", False),
        ("/dev/null", False),
        ("/dev/stdout", False),
        ("x", False),
        ("/etc", True),  # cp x /etc/ はフォルダ /etc の中へ書く
    ],
)
def test_danger_write_targets(path, hit):
    assert (path_matches_target(path, CTX.danger_targets) is not None) is hit


@pytest.mark.parametrize(
    "path",
    ["//etc/hosts", "///etc/hosts", "/etc//hosts", "//dev/sda", "//dev//sda1", "/tmp/../etc/x", "//proc/sysrq-trigger"],
)
def test_danger_write_targets_are_found_after_tidying_the_path_including_a_leading_double_slash(path):
    assert path_matches_target(path, CTX.danger_targets) is not None


def dest(*args: str) -> bool:
    return destination_is_danger_target(tuple(args), CTX)


@pytest.mark.parametrize(
    "args",
    [("x", "/etc/y"), ("x", "/etc/"), ("/dev/zero", "/dev/sda"), ("-t", "/etc", "x"), ("--target-directory=/etc", "x"), ("--target", "/etc", "x"), ("-rt", "/etc", "x"),
     ("-t/etc", "x"), ("-S", ".bak", "x", "/etc/y"), ("-m", "644", "f", "/etc/f"), ("-sf", "x", "/etc/y"), ("a", "b", "/dev/nvme0n1"), ("--", "x", "/etc/y")],
)
def test_the_destination_of_a_copy_is_checked(args):
    assert dest(*args) is True


@pytest.mark.parametrize(
    "args",
    [("/etc/hosts", "/tmp/x"), ("/etc/a", "/etc/b", "/tmp"), ("-t", "/tmp", "/etc/x"), ("x", "/tmp/etc/y"), ("x",), (), ("-S", ".bak", "x", "/tmp/y"), ("--suffix=.bak", "x", "/tmp/y")],
)
def test_a_copy_from_a_dangerous_place_is_not_a_write_to_it(args):
    assert dest(*args) is False


@pytest.mark.parametrize(
    "program",
    [
        'BEGIN{min=4; x = min /2; system("id"); y = 1/1}',
        'BEGIN{y=4; x = y++ /2; system("id"); z = 1/1}',
        'BEGIN{y=4; x = y-- /2; system("id"); z = 1/1}',
        'BEGIN{min=4; x = min /2; print > "/etc/x"; y = 1/1}',
        'BEGIN{min=4; x = min /2; print $1 | "sh"; y = 1/1}',
        'BEGIN{min=4; x = min /2; "id" | getline; y = 1/1}',
        'BEGIN{x = (4) /2; system("id"); y = 1/1}',
        'BEGIN{x = a[1] /2; system("id"); y = 1/1}',
        'BEGIN{f="sys" "tem"; @f("id")}',
        'BEGIN{ @f("id") }',
        'BEGIN{ @ f("id") }',
        'BEGIN{min=4; x = min /2; @f("id"); y = 1/1}',
        "@namespace \"x\"",
    ],
)
def test_awk_does_not_lose_a_dangerous_form_behind_a_division_or_an_indirect_call(program):
    assert awk(program) is False


@pytest.mark.parametrize(
    "program",
    ["{print $1/2}", "{x = a /2; y = b /3}", "{print $1 / 2 / 3}", "{if (a in b) print /x/}", "$3 / 2 > 5", "{ i++ ; print i / 2 }",
     "/a/ {print} /b/ {print}", "NR % 2 == 0"],
)
def test_awk_divisions_and_regexes_that_are_harmless_stay_safe(program):
    assert awk(program) is True


@pytest.mark.parametrize(
    "program",
    [
        'BEGIN{} /"/ || 1 {system("id")} /"/ {}',
        'BEGIN{} /"/ || 1 {print > "/etc/x"} /"/ {}',
        'BEGIN{x=1; if (x) /"/ || 1; system("id"); y=""; z = /"/}',
        'BEGIN{x=1; if (x) /"/ || 1; print > "/etc/x"; y=""; z = /"/}',
        'BEGIN{x=1; if (x) {} else /"/ || 1; system("id"); y=""; z = /"/}',
        '{} /"/ {print $1 | "sh"} /"/ {}',
        '/@example\\.test/ {print $1}',
        '{print "system"}',
    ],
)
def test_awk_does_not_lose_a_dangerous_form_behind_a_regex_with_a_double_quote(program):
    assert awk(program) is False


@pytest.mark.parametrize(
    "program",
    ['$3 > 5', '{print $1 / 1024}', 'NR>1 {print $5}', '{print $1/1024 " KB", $2/1024 " MB"}', '{ if (x) print 1/2 "a" 1/3 }', '/error|warn/ {print $0}', '/a/ {print} /b/ {print}',
     'BEGIN{} /x/ {print} END{print NR}', '{x = (a) / 2; y = (b) / 3}'],
)
def test_awk_ordinary_programs_still_pass_after_the_regex_with_quote_fix(program):
    assert awk(program) is True


@pytest.mark.parametrize(
    "program",
    [
        '{switch ($0) {case /"/: print | "sh"; break; default: y = /"/}}',
        '{switch ($0) {case /"/: print > "/etc/x"; break; default: y = /"/}}',
        '{foo /"/ print | "sh" /"/}',
        '{exit /"/ || 1; print | "sh"; y = /"/}',
    ],
)
def test_awk_case_labels_and_unknown_words_before_a_regex_with_a_quote_are_not_safe(program):
    assert awk(program) is False


@pytest.mark.parametrize(
    "program",
    ['{switch ($0) {case /a/: print 1; break; default: print 2}}', '{switch ($1) {case 1: print "one"; break; default: print "other"}}', '{x = a[1]/2 "x" b[1]/3}'],
)
def test_awk_switch_without_a_quote_in_a_regex_is_safe(program):
    assert awk(program) is True


@pytest.mark.parametrize(
    "program",
    [
        '{x=1; if (x) /\\/"/ || 1; print | "sh"; z = /\\/"/}',
        '{x=1; if (x) /[/]"/ || 1; print | "sh"; z = /[/]"/}',
        '{x=1; if (x) /[^/]"/ || 1; system("id"); z = /[^/]"/}',
        '{x=1; if (x) /a\\/b\\/"/ || 1; print > "/etc/x"; z = /"/}',
        '{foo /\\/"/ || 1; print | "sh"; z = /\\/"/}',
    ],
)
def test_awk_the_quote_search_after_an_undecided_slash_skips_escaped_and_bracketed_slashes(program):
    assert awk(program) is False


@pytest.mark.parametrize(
    "program",
    ['{if ($0 ~ /[]/"]/) n++; print | "sh"; y = $0 ~ /[]/"]/}', '{if ($0 ~ /[[:alpha:]/"]/) n++; print | "sh"; y = $0 ~ /[[:alpha:]/"]/}',
     '{if ($0 ~ /[]/"]/) n++; print > "/etc/x"; y = $0 ~ /[]/"]/}', '{print $1 " -> " $2}', '{print ($1>5)}', '{print "a > b"}', '/@/', 'BEGIN{x="close"}', '{print}; /x/ || 1; {fflush()}'],
)
def test_awk_judges_by_the_characters_alone_not_by_reading_strings_regexes_and_brackets(program):
    assert awk(program) is False


@pytest.mark.parametrize("program", ["$3 > 5", "NR>1", "NR>1 {print $5}", "{print $1}", '{print $NF/1024 " KB"}', "/error|warn/", "$3 > 5 || $4 < 2 {print $1}"])
def test_awk_programs_with_the_symbols_only_before_print_or_without_print_are_safe(program):
    assert awk(program) is True


def test_an_awk_symbol_after_the_first_print_is_not_safe_even_if_it_is_a_comparison():
    assert awk("{print $1} $3 > 5") is False
    assert awk("{print $1} /a|b/") is False


def test_a_name_ending_in_a_keyword_is_not_taken_for_the_keyword_before_a_regex():
    """min や begin は ``in`` で終わるが、``in`` という語ではない（語の区切りを見る）。"""
    assert awk('BEGIN{min=4; x = min /2; system("id"); y = 1/1}') is False
    assert awk('BEGIN{x = 1; if (x in a) print /x/; y = 1}') is True


@pytest.mark.parametrize("args", [("-q", "--qf", "%{lua:os.execute(\"id\")}", "bash"), ("--qf=%{expand:x}",), ("--predefine=%{lua:x}",), ("--qf", "%{?lua:x}")])
def test_no_shell_macro_also_looks_for_lua_and_expand(args):
    assert no_shell_macro(args, CTX) is False


def test_no_shell_macro_lets_the_ordinary_query_formats_through():
    for fmt in ("%{name}-%{version}\n", "%{NAME} %{SIZE}\n", "[%{FILENAMES}\n]", "%{packager}", "%-30{name}"):
        assert no_shell_macro(("-q", "--qf", fmt), CTX) is True, fmt


def test_no_shell_macro_looks_for_the_percent_paren():
    assert no_shell_macro(("-q", "bash"), CTX) is True
    assert no_shell_macro(("-q", "--qf", "%{name}\n", "bash"), CTX) is True
    assert no_shell_macro(("-q", "--qf", "%(id)", "bash"), CTX) is False
    assert no_shell_macro(("--qf=%(id)",), CTX) is False


@pytest.mark.parametrize(
    "args",
    [
        ("-W", "exec", "/tmp/x.awk", "f"),
        ("-Wexec=/tmp/x.awk", "f"),
        ("-W", "version"),
        ("--so=BEGIN{system(\"id\")}", "f"),
        ("--sou=BEGIN{system(\"id\")}", "f"),
        ("--fi=/tmp/x.awk", "f"),
        ("--fil", "/tmp/x.awk", "f"),
        ("--lo=x",),
        ("--inc=x",),
        ("--exec=x",),
        ("--dump-variables=/tmp/x", "{print}", "f"),
        ("--profile=/tmp/x", "{print}", "f"),
        ("--pretty-print=/tmp/x", "{print}", "f"),
        ("--field-sep=:", "{print}", "f"),
        ("--unknown", "{print}", "f"),
        ("--field-separator",),
        ("-o/etc/x", "{print}", "f"),
        ("-p/etc/x", "{print}", "f"),
        ("-d/etc/x", "{print}", "f"),
        ("-D", "{print}", "f"),
        ("-Dfile", "{print}", "f"),
        ("-L", "{print}", "f"),
        ("-V",),
        ("-v",),
        ("-F",),
        ("-e",),
        ("-bo", "{print}", "f"),
    ],
)
def test_awk_unknown_long_options_and_the_w_o_p_d_options_are_not_safe(args):
    assert awk(*args) is False


@pytest.mark.parametrize(
    "args",
    [
        ("--source", "{print $1}", "f"),
        ("--source={print $1}", "f"),
        ("--field-separator=:", "{print $1}", "f"),
        ("--field-separator", ":", "{print $1}", "f"),
        ("--assign", "x=1", "{print x}", "f"),
        ("--assign=x=1", "{print x}", "f"),
        ("--posix", "{print}", "f"),
        ("--traditional", "{print}", "f"),
        ("-b", "{print}", "f"),
        ("-bn", "{print}", "f"),
        ("-F:", "-v", "x=1", "{print x}", "f"),
    ],
)
def test_awk_known_options_are_still_safe(args):
    assert awk(*args) is True


def test_writes_to_danger_target_looks_at_the_non_option_arguments():
    assert writes_to_danger_target(("-a", "/etc/x"), CTX) is True
    assert writes_to_danger_target(("-a", "/tmp/x"), CTX) is False
    assert writes_to_danger_target(("/tmp/x", "/etc/y"), CTX) is True
    assert writes_to_danger_target((), CTX) is False
