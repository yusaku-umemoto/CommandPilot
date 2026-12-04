"""出力を LLM に渡してよいかの印（ADR-0017 決定2・6）・終了コードの検査（ADR-0013 決定2 の6）・伏せ字の記号の探し方（REQ-37）。"""

from __future__ import annotations

import pytest

from commandpilot.safety.classify import Category, Classification, Mark
from commandpilot.safety.gate import exit_check, llm_flag
from commandpilot.safety.gate.step import SendMode, Step
from commandpilot.safety.gate.mask_symbols import find_mask_symbols, has_mask_symbol
from tests.safety.gate.support import default_rules, judge, make_gate, screen

# ---- LLM に渡してよいか ----


def test_the_output_of_a_secret_file_is_not_given_to_the_llm():
    gate, _, _ = make_gate()
    result = judge(gate, "cat /etc/shadow")
    assert result.ready and result.llm.allowed is False and result.llm.reasons == (llm_flag.SECRET_FILE,)
    assert result.llm.texts and "秘密ファイル" in result.llm.texts[0]


def test_a_folder_without_llm_permission_does_not_give_the_output():
    gate, _, _ = make_gate()
    result = judge(gate, "ls /var/log", device="lab1", prompt="LAB-SW01#")
    assert result.ready and result.llm.allowed is False and result.llm.reasons == (llm_flag.NO_FOLDER_PERMISSION,)


def test_the_output_of_a_device_in_a_folder_with_permission_may_be_given():
    gate, _, _ = make_gate()
    result = judge(gate, "ls /var/log")
    assert result.llm.allowed is True and result.llm.reasons == ()
    assert judge(gate, "ls /var/log", device="web01", prompt="web01#").llm.allowed is True  # 親の許可を引き継ぐ


def test_an_adhoc_connection_does_not_give_the_output():
    gate, _, _ = make_gate()
    result = gate.evaluate(Step("box", ("ls",), adhoc=True), screen("box#"))
    assert result.llm.allowed is False and result.llm.reasons == (llm_flag.ADHOC_CONNECTION,)


def test_several_reasons_are_listed():
    gate, _, _ = make_gate()
    result = judge(gate, "cat /etc/shadow", device="lab1", prompt="LAB-SW01#")
    assert result.llm.allowed is False and set(result.llm.reasons) == {llm_flag.SECRET_FILE, llm_flag.NO_FOLDER_PERMISSION}


def test_the_password_screen_flag_is_available_for_the_next_request():
    line = Classification("ls", Category.READ, (), ())
    flag = llm_flag.llm_flag([line], has_folder_permission=True, password_screen=True)
    assert flag.allowed is False and flag.reasons == (llm_flag.PASSWORD_SCREEN,)
    assert llm_flag.llm_flag([line], has_folder_permission=True).allowed is True


def test_the_secret_mark_of_one_line_in_a_batch_marks_the_whole_batch():
    gate, _, _ = make_gate()
    assert judge(gate, ["ls", "cat /etc/shadow"]).llm.allowed is False


def test_the_flag_is_on_stopped_results_too_when_the_lines_are_known():
    gate, _, _ = make_gate()
    result = judge(gate, "tail -f /etc/shadow")
    assert not result.ready and result.llm is not None and result.llm.allowed is False


def test_the_secret_command_marks():
    gate, _, _ = make_gate()
    assert judge(gate, "cat /etc/ssh/ssh_host_rsa_key").llm.allowed is False
    assert judge(gate, "kubectl get secret db -o yaml").llm.allowed is False


# ---- 終了コード ----


def check(command: str, code: int | None):
    return exit_check.check_exit_code(command, code, rules=default_rules())


def test_exit_code_zero_is_expected_for_anything():
    assert check("ls", 0).expected and check("frobnicate x", 0).expected


@pytest.mark.parametrize(
    "command",
    ["grep x f", "grep -q x f", "diff a b", "test -f x", "[ -f x ]", "cmp a b", "ps aux | grep x", "sudo grep x f", "timeout 5 grep x f",
     "env LC_ALL=C grep x f", "grep x f 2>/dev/null", "/usr/bin/grep x f", "cat f | grep x | grep y"],
)
def test_exit_code_one_is_expected_for_the_listed_commands(command):
    verdict = check(command, 1)
    assert verdict.status == exit_check.EXPECTED and verdict.exit_code == 1


@pytest.mark.parametrize(
    "command",
    ["ls", "ls /nonexistent", "cat f", "grep x f && ls", "grep x f ; ls", "grep x f || true", "ls | grep x ; ls", "grep x f &",
     "ls ; grep x f", "grep x f | wc -l", "echo $(grep x f)", "$CMD x", "/tmp/grep x f", "'bash' -c 'grep x f'", "systemctl status x", ""],
)
def test_exit_code_one_is_unexpected_otherwise(command):
    assert check(command, 1).status == exit_check.UNEXPECTED


@pytest.mark.parametrize("code", [2, 3, 126, 127, 130, 255, -1])
@pytest.mark.parametrize("command", ["grep x f", "diff a b", "test -f x", "ls"])
def test_other_exit_codes_are_unexpected_for_every_command(command, code):
    assert check(command, code).status == exit_check.UNEXPECTED


def test_no_exit_code_means_no_verdict():
    verdict = check("ls", None)
    assert verdict.status == exit_check.NO_VERDICT and verdict.expected is False and verdict.text


def test_the_list_is_in_the_linux_rules_and_has_exactly_the_five_commands():
    names = set()
    for entry in default_rules().exit_code_one_ok:
        names.update(entry.commands)
    assert names == {"grep", "diff", "test", "[", "cmp"}
    assert all(entry.source == "linux.yaml" for entry in default_rules().exit_code_one_ok)


# ---- 伏せ字の記号の探し方 ----


def test_find_mask_symbols():
    assert find_mask_symbols("mysql -p<secret:3> <secret:3> <secret:10>") == ("<secret:3>", "<secret:10>")
    assert find_mask_symbols("a <既知の秘密> <値> <長い語>") == ("<既知の秘密>", "<値>", "<長い語>")
    assert find_mask_symbols("x <折り返しの続きがある秘密の行> <見えない文字のある行>") == ("<折り返しの続きがある秘密の行>", "<見えない文字のある行>")
    assert has_mask_symbol("<secret:1>") and not has_mask_symbol("cat < f > g")


@pytest.mark.parametrize("text", ["cat < f", "a <b> c", "echo '<name>'", "echo <secret:>", "echo <secret:x>", "ls <<EOF", "echo <S:1>", ""])
def test_ordinary_angle_brackets_are_not_symbols(text):
    assert find_mask_symbols(text) == ()


def test_the_symbols_are_the_ones_the_masking_part_really_makes():
    """伏せ字の部品が実際に作る記号を、探せている。"""
    from commandpilot.safety.masking import KNOWN_SECRET_MARK, mask_text

    masked = mask_text("enable secret 9 $9$abcdefghijk\n").text
    assert find_mask_symbols(masked) == ("<secret:1>",), masked
    assert find_mask_symbols(mask_text("export TOKEN=abc123456789\n").text) == ("<secret:1>",)
    assert find_mask_symbols(KNOWN_SECRET_MARK) == (KNOWN_SECRET_MARK,)
    shape = mask_text("username admin password hunter2xyz\nshow ver hunter2xyz\n", ["hunter2xyz"]).text
    assert find_mask_symbols(shape), shape  # 折り返しの続きがある秘密の行の形の印


# ---- 1手の中身 ----


def test_a_step_has_only_device_commands_and_how_to_send():
    import dataclasses

    names = {field.name for field in dataclasses.fields(Step)}
    assert names == {"device", "commands", "mode", "wait_seconds", "adhoc", "reply"}  # REQ-42：確認の質問への答えの文字（承認に見える名前ではない）


def test_a_step_checks_its_shape():
    assert Step.single("core1", "ls").mode is SendMode.PROMPT
    with pytest.raises(ValueError):
        Step("core1", ("ls", "pwd"))  # まとまり以外は1つだけ
    with pytest.raises(ValueError):
        Step("core1", ("ls",), SendMode.WAIT)  # N 秒待つには秒数が要る
    with pytest.raises(ValueError):
        Step("core1", ("ls",), SendMode.WAIT, wait_seconds=0)
    with pytest.raises(TypeError):
        Step("core1", ["ls"])  # type: ignore[arg-type]
    assert Step("core1", ("ls",), SendMode.WAIT, wait_seconds=2).wait_seconds == 2
    assert Step("core1", ("ls", "pwd"), SendMode.BATCH).batch is True


# ---- 形の印の畳んだ記号（レビューの指摘：伏せ字の部品が実際に出す形を全部拾う） ----


@pytest.mark.parametrize("symbol", ["<num>", "<ipv4>", "<mac>", "<range>", "<hash>"])
def test_the_folded_symbols_are_found(symbol):
    assert find_mask_symbols(f"head -n {symbol} /var/log/app.log") == (symbol,)


def test_the_folded_symbols_of_a_real_shape_line_are_found():
    from commandpilot.safety.masking import mask_text

    masked = mask_text("frob --secret-thing 10 192.0.2.4 foo password zzz\n").text
    assert "<num>" in masked and "<ipv4>" in masked, masked
    assert {"<num>", "<ipv4>"} <= set(find_mask_symbols(masked))


@pytest.mark.parametrize("command", ["head -n <num> /var/log/app.log", "ping <ipv4>", "ls <hash>", "echo <mac> <range>"])
def test_a_command_with_a_folded_symbol_is_not_sent_even_in_auto(command):
    from commandpilot.safety.gate import reasons
    from commandpilot.settings.config import ApprovalStage

    gate, human, _ = make_gate(stage=ApprovalStage.AUTO)
    result = judge(gate, command)
    assert result.status.value == "refused" and result.stop.code == reasons.MASK_SYMBOL and result.send == ()


@pytest.mark.parametrize(
    ("command", "shown"),
    [
        ("usermod -p '$6$…' u", "…"),
        ('curl -H "Authorization: …" http://192.0.2.10/', "…"),
        ("echo <password>", "<password>"),
        ("echo <secret> x", "<secret>"),
        ("echo <value>", "<value>"),
        ("snmp-server community <community> ro", "<community>"),
    ],
)
def test_the_ellipsis_and_the_secret_word_tags_are_stopped_and_the_reason_names_the_symbol(command, shown):
    from commandpilot.safety.gate import reasons
    from commandpilot.settings.config import ApprovalStage

    gate, human, _ = make_gate(stage=ApprovalStage.AUTO)
    result = judge(gate, command)
    assert result.status.value == "refused" and result.stop.code == reasons.MASK_SYMBOL and result.send == ()
    assert shown in result.stop_detail and human.questions == []


@pytest.mark.parametrize("command", ["echo '<name>'", "echo <hostname> <interface>", "cat < f", "echo ...", "echo a<b", "ls -l <not-a-secret>"])
def test_general_words_in_angle_brackets_and_three_dots_are_not_stopped(command):
    assert find_mask_symbols(command) == ()
    gate, _, _ = make_gate()
    assert judge(gate, command).stop is None or judge(gate, command).stop.code != "mask_symbol"


def test_a_tag_is_judged_by_the_masking_part_word_list_and_extra_words_can_be_given():
    from commandpilot.safety.masking.masking import normalize_words

    assert "password" in normalize_words()
    assert find_mask_symbols("echo <myword>") == ()
    assert find_mask_symbols("echo <myword>", extra_secret_words=["myword"]) == ("<myword>",)
    assert find_mask_symbols("echo <Password>") == ()  # 大文字・小文字は部品の判定と同じ（完全に同じ文字）


def test_the_masking_part_output_with_tags_and_ellipsis_is_found():
    from commandpilot.safety.masking import mask_text

    tag = mask_text("<password>S3cretXyz</password>\n").text
    assert find_mask_symbols(tag) and "<password>" in find_mask_symbols(tag), tag
    cut = mask_text("username a password b c d\nAuthorization: Bearer abcdefghijklmnop\n").text
    assert "…" in find_mask_symbols(cut), cut


def test_numbers_and_addresses_themselves_are_not_symbols():
    assert find_mask_symbols("head -n 10 /var/log/app.log; ping 192.0.2.1; echo 1,2-3") == ()
