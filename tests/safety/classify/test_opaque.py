"""中身の見えない実行（ADR-0030 決定1。REQ-38）：LLM（判定役）に聞かず「わからない」に固定する形と、判定役に聞いてよい行（judge_eligible）の決まり。値はすべて架空。"""

from __future__ import annotations

import shutil

import pytest

from commandpilot.cli import render_rules
from commandpilot.safety.classify import Category, Mark, RuleFormatError, load_rules
from commandpilot.safety.classify.loader import RULES_DIR
from tests.safety.classify.support import C, D, R, SECRET, U, default_rules, run, write_user_rules

SECTION = "内容を判定できない実行"

OPAQUE_LINES = [
    "./check.sh",
    "/opt/acme/bin/status",
    "~/bin/x",
    "source ~/.bashrc",
    ". ./env.sh",
    "eval ls",
    "exec ls",
    'bash -c "ls"',
    "sh -c ls",
    "zsh -c ls",
    "dash -c ls",
    "ksh -c ls",
    "python3 -c 'print(1)'",
    "python -c 'print(1)'",
    "perl -e 1",
    "ruby -e 1",
    "node -e 1",
    "node -p 1",
    "make",
    "npm run build",
    "npx x",
    "yarn",
    "pnpm",
    "ansible",
    "ansible-playbook site.yml",
    "xargs rm < list",
    "nohup ls",
    "env cat f",
    "nice cat f",
    "setsid ls",
    # 決定者の答え（2回目のレビュー）で足した形
    # (a) ほかのコマンドを後ろに付けて動かすもの（代表）
    "time rm -rf /",
    "command reboot",
    "command -p reboot",
    "builtin echo x",
    "doas reboot",
    "su -c reboot",
    "su",
    "runuser -u x ls",
    "pkexec ls",
    "sg grp ls",
    "busybox reboot",
    "chroot / rm -rf /",
    "strace rm -rf /",
    "ltrace ls",
    "gdb -batch x",
    "watch ls",
    "flock /tmp/l ls",
    "unbuffer ls",
    "script -c ls out",
    "systemd-run ls",
    "at now",
    "batch",
    "screen -ls",
    "tmux ls",
    "expect -c x",
    "ionice cat f",
    "stdbuf -oL cat f",
    "taskset 1 ls",
    "chrt 1 ls",
    # (b) 処理系にファイルや文を渡すもの
    "bash script.sh",
    "sh ./run",
    "fish -c ls",
    "csh -c ls",
    "tcsh script",
    "python3 x.py",
    "python x.py arg",
    "python3 -m http.server",
    "perl x.pl",
    "ruby x.rb",
    "node x.js",
    "php x.php",
    "php -r 'echo 1;'",
    "lua x.lua",
    "lua -e 'print(1)'",
    "tclsh x.tcl",
    "Rscript x.R",
    "Rscript -e 'print(1)'",
    "pwsh x.ps1",
    "pwsh -Command ls",
    "pwsh -File x.ps1",
    # (c) find の -exec・-ok・-delete
    "find . -exec rm {} \\;",
    "find . -execdir sh -c x {} \\;",  # 後ろが中身を出さない読むだけのコマンド（ls など）なら読み取り（2026-11-20）
    "find . -ok rm {} \\;",
    "find . -okdir rm {} \\;",
    "find . -delete",
]


@pytest.mark.parametrize("line", OPAQUE_LINES)
def test_an_opaque_form_is_unknown_and_never_asks_the_judge(line):
    result = run(line)
    assert result.category is U, [r.text for r in result.reasons]
    assert result.opaque is True
    assert result.judge_eligible is False
    assert any(reason.section == SECTION for reason in result.reasons)
    assert result.llm_judgment is None


def test_the_reason_says_which_form_matched():
    result = run('bash -c "ls"')
    reason = next(r for r in result.reasons if r.section == SECTION)
    assert reason.source == "linux.yaml" and "bash" in reason.item and "LLM に問い合わせず" in reason.text
    path = next(r for r in run("./check.sh").reasons if r.section == SECTION)
    assert path.item == "./check.sh" and "/usr/bin" in path.text
    prefix = next(r for r in run("nohup ls").reasons if r.section == SECTION)
    assert prefix.item == "nohup"


# ---- 危険・読み取りとの関係 ----


def test_danger_stays_danger_under_an_opaque_prefix():
    result = run("env rm -rf /")
    assert result.category is D and result.opaque is True and result.judge_eligible is False


def test_a_path_outside_the_fixed_places_is_unknown_even_for_a_listed_read():
    result = run("/usr/local/bin/cat f")
    assert result.category is U and result.opaque is True


@pytest.mark.parametrize("line", ["/usr/bin/cat f", "/bin/cat f", "/usr/sbin/ss -t", "/sbin/ip addr", "cat f"])
def test_the_fixed_places_and_bare_names_are_not_opaque(line):
    result = run(line)
    assert result.opaque is False
    assert result.category is R


@pytest.mark.parametrize("line", ["timeout 5 cat f", "sudo -n cat f", "sudo -n timeout 5 cat f"])
def test_timeout_and_sudo_n_still_classify_what_follows(line):
    result = run(line)
    assert result.category is R and result.opaque is False and result.judge_eligible is False


def test_a_bare_env_is_still_a_read():
    assert run("env").category is R and run("env").opaque is False


# ---- xargs は後ろのどの語からでも危険・印を調べる ----


def test_xargs_checks_danger_from_every_word():
    result = run("ls | xargs rm -rf")
    assert result.category is D and result.opaque is True
    assert run("xargs -n1 rm -rf").category is D
    assert run("xargs -I{} shred {}").category is D


def test_xargs_checks_marks_from_every_word():
    result = run("xargs cat /etc/shadow")
    assert Mark.SECRET_FILE in result.marks and result.category is U and result.opaque is True


# ---- 判定役に聞いてよい行 ----


@pytest.mark.parametrize("line", ["lsns", "sudo -n lsns", "lsns | grep x", "lsns 2>/dev/null", "timeout 5 lsns"])
def test_a_plain_unlisted_command_may_ask_the_judge(line):
    result = run(line)
    assert result.category is U and result.judge_eligible is True and result.opaque is False


@pytest.mark.parametrize(
    "line",
    [
        "lsns > x",
        "lsns; lsns",
        "lsns && lsns",
        "lsns || lsns",
        "$(lsns)",
        "`lsns`",
        "lsns &",
        "lsns | tee x",
        "lsns | foo",
        "cat /etc/shadow",
        "lsns $HOME",
        "lsns /etc/shadow",
        "env lsns",
        "./lsns",
        "FOO=1 PATH=/tmp lsns",
        "sudo -i",
        "lsns 'unterminated",
        "rm -rf /",
        "touch x",
        "tail -f /var/log/messages",
        "",
    ],
)
def test_a_line_with_anything_else_never_asks_the_judge(line):
    assert run(line).judge_eligible is False


def test_a_listed_line_does_not_ask_the_judge():
    assert run("ls").judge_eligible is False and run("ls").category is R


# ---- 決定的・辞書の形 ----


def test_the_result_is_the_same_every_time_and_the_dict_has_the_new_fields():
    first, second = run("env cat f"), run("env cat f")
    assert first == second
    data = first.to_dict()
    assert data["opaque"] is True and data["llm_judgment"] is None and data["judge_eligible"] is False
    plain = run("lsns").to_dict()
    assert plain["opaque"] is False and plain["judge_eligible"] is True


# ---- rules check の表示 ----


def test_rules_check_shows_the_opaque_line():
    assert "中身の見えない実行: はい" in render_rules.render_one(run("./check.sh"))
    assert "中身の見えない実行" not in render_rules.render_one(run("ls"))


# ---- 利用者の追加 ----


def user_rules(tmp_path, text: str):
    directory = tmp_path / "user-rules"
    write_user_rules(directory, "linux.yaml", text)
    return load_rules("linux", user_rules_dir=directory)


def test_a_user_can_add_opaque_commands_and_prefixes(tmp_path):
    rules = user_rules(
        tmp_path,
        "version: 1\nopaque:\n  commands:\n    - {command: lsns, note: 自分の環境では使わせない}\n  prefixes: [timeout]\n",
    )
    assert rules.user_errors == ()
    hit = run("lsns", rules=rules)
    assert hit.category is U and hit.opaque is True and hit.judge_eligible is False
    reason = next(r for r in hit.reasons if r.section == SECTION)
    assert reason.source == "ユーザー追加ルール user-rules/linux.yaml"
    prefixed = run("timeout 5 cat f", rules=rules)
    assert prefixed.category is U and prefixed.opaque is True
    assert run("timeout 5 cat f").opaque is False  # timeout は既定では前置きに数えない（後ろを今のまま分類する）
    assert run("ls", rules=rules).category is R  # 既定の一覧は効いたまま
    assert run("./check.sh", rules=rules).opaque is True


def test_a_user_opaque_form_never_lowers_danger(tmp_path):
    rules = user_rules(tmp_path, "version: 1\nopaque:\n  commands:\n    - {command: rm}\n")
    assert run("rm -rf /x", rules=rules).category is D
    assert run("touch x", rules=rules).category is C


def test_a_user_cannot_add_trusted_dirs(tmp_path):
    rules = user_rules(tmp_path, "version: 1\nopaque:\n  trusted_dirs: [/opt/acme/bin]\n  commands:\n    - {command: lsns}\n")
    assert len(rules.user_errors) == 1 and "trusted_dirs" in rules.user_errors[0].location
    assert "緩める向き" in rules.user_errors[0].message
    assert run("lsns", rules=rules).opaque is False  # そのファイルは使われない
    assert run("/opt/acme/bin/status", rules=rules).opaque is True  # 既定は効いたまま
    assert rules.opaque_dirs == default_rules().opaque_dirs


@pytest.mark.parametrize("prefixes", ["[cat]", "[ls, env]", "[1]", "env"])
def test_a_user_prefix_must_be_a_prefix_that_can_be_removed(tmp_path, prefixes):
    rules = user_rules(tmp_path, f"version: 1\nopaque:\n  prefixes: {prefixes}\n")
    assert rules.user_errors
    assert rules.opaque_prefixes == default_rules().opaque_prefixes


def test_a_user_opaque_section_rejects_unknown_and_weakening_keys(tmp_path):
    rules = user_rules(tmp_path, "version: 1\nopaque:\n  remove: [make]\n")
    assert rules.user_errors and "追加できません" in rules.user_errors[0].message
    rules = user_rules(tmp_path, "version: 1\nopaque:\n  surprise: 1\n")
    assert rules.user_errors and "知らない項目" in rules.user_errors[0].message
    assert run("make", rules=rules).opaque is True


# ---- 既定の一覧の形の誤り ----


def default_dir_with(tmp_path, opaque_text: str):
    target = tmp_path / "rules"
    target.mkdir()
    shutil.copy(RULES_DIR / "common.yaml", target / "common.yaml")
    text = (RULES_DIR / "linux.yaml").read_text(encoding="utf-8")
    head = text[: text.index("\nopaque:")]
    (target / "linux.yaml").write_text(head + "\n" + opaque_text, encoding="utf-8")
    return target


def test_the_default_list_has_the_opaque_section():
    rules = default_rules()
    assert [path for path, _ in rules.opaque_dirs] == ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    assert {name for name, _ in rules.opaque_prefixes} == {"env", "nice", "nohup", "setsid", "stdbuf", "ionice"}
    assert rules.opaque
    assert Category.UNKNOWN is run("make").category


def test_the_copied_default_with_the_same_opaque_section_loads(tmp_path):
    original = (RULES_DIR / "linux.yaml").read_text(encoding="utf-8")
    text = original[original.index("opaque:") :]
    rules = load_rules("linux", defaults_dir=default_dir_with(tmp_path, text))
    assert rules.opaque_dirs == default_rules().opaque_dirs


@pytest.mark.parametrize(
    "text",
    [
        "opaque:\n  surprise: 1\n",
        "opaque:\n  trusted_dirs: [usr/bin]\n",
        "opaque:\n  trusted_dirs: [/usr/bin/]\n",
        "opaque:\n  trusted_dirs: [1]\n",
        "opaque:\n  prefixes: [1]\n",
        "opaque:\n  prefixes: [cat]\n",
        "opaque:\n  prefixes: env\n",
        "opaque:\n  commands: make\n",
        "opaque:\n  commands:\n    - {command: make, surprise: 1}\n",
        "opaque: []\n",
    ],
)
def test_a_wrong_shape_in_the_default_opaque_section_is_a_startup_error(tmp_path, text):
    with pytest.raises(RuleFormatError) as caught:
        load_rules("linux", defaults_dir=default_dir_with(tmp_path, text))
    assert caught.value.file == "linux.yaml"


# ---- 2回目のレビューで足した形 ----


def test_a_prefix_that_is_stripped_keeps_danger_as_danger():
    assert run("ionice -c3 rm -rf /x").category is D
    assert run("stdbuf -oL rm -rf /x").category is D
    assert run("ionice -c3 rm -rf /x").opaque is True


@pytest.mark.parametrize(
    "line",
    ["bash --version", "python3 --version", "perl --version", "node --version", "php --version", "python3", "find . -name x -type f"],
)
def test_a_form_that_passes_no_file_and_no_statement_is_not_opaque(line):
    assert run(line).opaque is False, line


def test_a_shell_or_interpreter_with_no_file_and_no_statement_can_still_go_to_the_judge():
    assert run("bash --version").judge_eligible is True
    assert run("python3 --version").judge_eligible is True


def test_sudo_and_timeout_stay_as_they_were():
    assert run("sudo -n cat f").category is R and run("sudo -n cat f").opaque is False
    assert run("timeout 5 cat f").category is R and run("timeout 5 cat f").opaque is False
    assert run("sudo cat f").category is R  # sudo のオプションなしも、今のまま後ろを分類する
    assert run("sudo -u root cat f").category is U


# ---- 網の目の決まり：一覧に当たらない行の2語目以降に、危険の一覧のコマンド名がある ----

NET_LINES = [
    ("lsns rm", ("rm",)),
    ("lsns reboot", ("reboot",)),
    ("fooctl rm -rf /", ("rm",)),
    ("fooctl /usr/sbin/reboot", ("reboot",)),
    ("fooctl mkfs.ext4 /dev/sdb", ("mkfs.ext4",)),
    ("fooctl --opt x kill", ("kill",)),
    ("time rm -rf /", ("rm",)),
    ("command reboot", ("reboot",)),
    ("strace rm -rf /", ("rm",)),
]


@pytest.mark.parametrize(("line", "words"), NET_LINES)
def test_a_danger_command_name_after_the_first_word_keeps_a_line_from_the_judge(line, words):
    result = run(line)
    assert result.category is U
    assert result.danger_words == words
    assert result.judge_eligible is False
    assert any(reason.section == "後半に危険なコマンド名を含む" for reason in result.reasons)
    assert result.to_dict()["danger_words"] == list(words)


def test_a_quoted_string_is_one_word_and_is_not_counted_as_a_command_name():
    result = run('fooctl "rm -rf /"')
    assert result.danger_words == () and result.judge_eligible is True
    assert run("fooctl 'reboot now'").judge_eligible is True


def test_a_line_that_the_list_already_reads_is_not_changed_by_the_net():
    for line in ("grep reboot /var/log/messages", "cat rm", "ls reboot", "journalctl -u reboot.service"):
        result = run(line)
        assert result.category is R and result.danger_words == (), line


def test_a_line_before_the_net_still_goes_to_the_judge():
    # 本当に一覧に無い読み取り（lsblk・ss・ethtool は今の読み取りの一覧にあるので、判定役には回らない）
    for line in ("lsns", "sudo -n lsns", "lsns | grep x", "lsns 2>/dev/null"):
        assert run(line).judge_eligible is True, line
    for line in ("lsblk", "ss -tan", "ethtool eth0"):
        result = run(line)
        assert result.category is R and result.judge_eligible is False, line


def test_the_net_uses_the_user_added_danger_names_too(tmp_path):
    rules = user_rules(tmp_path, "version: 1\ndanger:\n  - {command: wipe-everything, note: 自分の環境の危険なコマンド}\n")
    assert rules.user_errors == ()
    result = run("fooctl wipe-everything", rules=rules)
    assert result.danger_words == ("wipe-everything",) and result.judge_eligible is False
    assert run("fooctl wipe-everything").judge_eligible is True  # 既定の一覧には無い


def test_the_net_reason_shows_in_rules_check():
    text = render_rules.render_one(run("fooctl rm -rf /"))
    assert "危険のコマンド名が後ろにある: rm" in text
    assert "危険のコマンド名が後ろにある" in render_rules.render_file([(1, run("fooctl rm"))])
