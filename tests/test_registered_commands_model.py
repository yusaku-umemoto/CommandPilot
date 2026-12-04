"""登録コマンド1件の形・検査・読み書き・行への分け方・変数の置き換え（REQ-26）。値はすべて架空。"""

from __future__ import annotations

import pytest

from commandpilot.settings.paths import Locations
from commandpilot.settings.registered import model
from commandpilot.settings.registered.model import (
    CommandError,
    RegisteredCommand,
    check_command,
    check_commands,
    command_from_mapping,
    command_to_mapping,
    render_body,
    split_lines,
)
from commandpilot.settings.registered.store import (
    COMMANDS_NAME,
    RegisteredFileError,
    commands_path,
    load_commands,
    render_commands,
    save_commands,
)
from commandpilot.terminal import registered_run


def cmd(**kw) -> RegisteredCommand:
    base = {"name": "版を見る", "body": "show version"}
    base.update(kw)
    return RegisteredCommand(**base)


# ---- 欄の検査 ----


def test_defaults_prompt_mode_with_thirty_seconds_and_zero_interval():
    item = check_command(cmd())
    assert item.mode == model.MODE_PROMPT == registered_run.MODE_PROMPT
    assert item.effective_prompt_timeout == 30 and item.effective_line_interval_ms == 0
    assert item.wait_seconds is None  # N に既定値は持たない


def test_the_mode_names_are_the_same_in_the_settings_and_the_sender():
    assert (model.MODE_PROMPT, model.MODE_WAIT, model.MODE_CONTINUOUS) == (
        registered_run.MODE_PROMPT, registered_run.MODE_WAIT, registered_run.MODE_CONTINUOUS)


def test_wait_mode_needs_n_and_has_no_default():
    with pytest.raises(CommandError) as info:
        check_command(cmd(mode="wait"), "command[2]")
    assert info.value.where == "command[2].wait_seconds"
    assert check_command(cmd(mode="wait", wait_seconds=2.5)).wait_seconds == 2.5


@pytest.mark.parametrize("wait", [0, -1, 3601, float("nan"), float("inf"), True, "3"])
def test_wait_seconds_range(wait):
    with pytest.raises(CommandError):
        check_command(cmd(mode="wait", wait_seconds=wait))


def test_wait_seconds_limits_are_accepted():
    assert check_command(cmd(mode="wait", wait_seconds=0.01)).wait_seconds == 0.01
    assert check_command(cmd(mode="wait", wait_seconds=3600)).wait_seconds == 3600


@pytest.mark.parametrize("interval, ok", [(0, True), (60000, True), (-1, False), (60001, False), (1.5, False), (True, False)])
def test_line_interval_range(interval, ok):
    if ok:
        assert check_command(cmd(mode="continuous", line_interval_ms=interval)).line_interval_ms == interval
    else:
        with pytest.raises(CommandError):
            check_command(cmd(mode="continuous", line_interval_ms=interval))


def test_continuous_without_interval_means_zero():
    item = check_command(cmd(mode="continuous"))
    assert item.line_interval_ms is None and item.effective_line_interval_ms == 0


@pytest.mark.parametrize("timeout, ok", [(1, True), (3600, True), (0, False), (3601, False), (2.5, False)])
def test_prompt_timeout_range(timeout, ok):
    if ok:
        assert check_command(cmd(prompt_timeout_seconds=timeout)).prompt_timeout_seconds == timeout
    else:
        with pytest.raises(CommandError):
            check_command(cmd(prompt_timeout_seconds=timeout))


@pytest.mark.parametrize("fields", [
    {"mode": "prompt", "wait_seconds": 1},
    {"mode": "prompt", "line_interval_ms": 10},
    {"mode": "wait", "wait_seconds": 1, "prompt_timeout_seconds": 5},
    {"mode": "wait", "wait_seconds": 1, "line_interval_ms": 5},
    {"mode": "continuous", "wait_seconds": 1},
    {"mode": "continuous", "prompt_timeout_seconds": 5},
])
def test_a_field_of_another_mode_is_an_error(fields):
    with pytest.raises(CommandError):
        check_command(cmd(**fields))


def test_name_rules_and_the_name_is_trimmed():
    assert check_command(cmd(name="  版を見る  ")).name == "版を見る"
    for bad in ("", "   ", "a" * 65, "a\nb", "a\x00b"):
        with pytest.raises(CommandError):
            check_command(cmd(name=bad))
    assert check_command(cmd(name="a" * 64)).name == "a" * 64


def test_description_rules():
    assert check_command(cmd(description="x" * 200)).description == "x" * 200
    for bad in ("x" * 201, "a\nb"):
        with pytest.raises(CommandError):
            check_command(cmd(description=bad))


def test_body_rules():
    for bad in ("", "  \n\t ", "a" * 20_001, "show\x00version", "a\x1bb", "\n".join(["x"] * 201)):
        with pytest.raises(CommandError):
            check_command(cmd(body=bad))
    check_command(cmd(body="\n".join(["x"] * 200)))  # 200 行までよい
    check_command(cmd(body="a\tb\r\nc\rd\n"))  # タブと改行は使える


def test_an_unknown_mode_is_an_error():
    with pytest.raises(CommandError):
        check_command(cmd(mode="burst"))


def test_names_must_not_repeat_in_one_list_ignoring_case():
    with pytest.raises(CommandError) as info:
        check_commands([cmd(name="Show"), cmd(name="SHOW")])
    assert "command[1].name" in str(info.value)
    assert len(check_commands([cmd(name="a"), cmd(name="b")])) == 2


def test_error_messages_name_the_place_only_and_not_the_value():
    secret = "SECRET-BODY-VALUE" + "\x00"
    with pytest.raises(CommandError) as info:
        check_command(cmd(body=secret), "command[0]")
    assert "SECRET-BODY-VALUE" not in str(info.value) and str(info.value).startswith("command[0].body")


# ---- 表との行き来 ----


def test_from_mapping_rejects_unknown_and_missing_and_wrongly_typed_fields():
    with pytest.raises(CommandError, match=r"command\[1\]\.color"):
        command_from_mapping({"name": "a", "body": "b", "color": 1}, "command[1]")
    with pytest.raises(CommandError, match=r"\.body"):
        command_from_mapping({"name": "a"}, "command[0]")
    with pytest.raises(CommandError, match=r"\.wait_seconds"):
        command_from_mapping({"name": "a", "body": "b", "mode": "wait", "wait_seconds": "x"}, "command[0]")
    with pytest.raises(CommandError, match=r"\.line_interval_ms"):
        command_from_mapping({"name": "a", "body": "b", "mode": "continuous", "line_interval_ms": 1.5}, "command[0]")
    with pytest.raises(CommandError):
        command_from_mapping(["name"], "command[0]")


def test_to_mapping_writes_only_the_fields_that_have_values():
    assert command_to_mapping(cmd()) == {"name": "版を見る", "body": "show version", "mode": "prompt"}
    full = command_to_mapping(cmd(mode="wait", wait_seconds=2, description="d"))
    assert full == {"name": "版を見る", "description": "d", "body": "show version", "mode": "wait", "wait_seconds": 2}


# ---- 行への分け方 ----


def test_split_lines_by_crlf_cr_lf_and_the_last_newline_adds_no_empty_line():
    assert split_lines("a\r\nb\rc\nd") == ("a", "b", "c", "d")
    assert split_lines("show version\n") == ("show version",)
    assert split_lines("show version") == ("show version",)
    assert split_lines("a\n\nb") == ("a", "", "b")  # 途中の空行は Enter だけを送る
    assert split_lines("a\n\n") == ("a", "")


# ---- 変数 ----


def test_device_and_host_are_replaced():
    assert render_body("show {{device}} {{host}}\nping {{host}}", device_name="core1", host="192.0.2.10") == (
        "show core1 192.0.2.10\nping 192.0.2.10")


@pytest.mark.parametrize("body", ["echo {{hostname}}", "echo {{ device }}", "echo {{DEVICE}}", "echo {{x}} {{device}}",
                                  "echo {{", "echo {{device}"])
def test_an_unknown_variable_or_a_leftover_brace_pair_is_an_error(body):
    with pytest.raises(CommandError):
        render_body(body, device_name="core1", host="192.0.2.10")


def test_the_unknown_variable_is_named_in_the_error():
    with pytest.raises(CommandError, match=r"\{\{hostname\}\}"):
        render_body("echo {{hostname}}", device_name="core1", host="192.0.2.10")


def test_device_variable_is_an_error_without_a_device_name_but_host_works():
    with pytest.raises(CommandError):
        render_body("echo {{device}}", device_name=None, host="192.0.2.10")
    with pytest.raises(CommandError):
        render_body("echo {{device}}", device_name="", host="192.0.2.10")
    assert render_body("ping {{host}}", device_name=None, host="192.0.2.10") == "ping 192.0.2.10"


def test_a_value_that_brings_braces_back_is_an_error():
    with pytest.raises(CommandError):
        render_body("echo {{device}}", device_name="a{{b", host="h")


# ---- commands.toml ----


def test_a_missing_file_is_an_empty_list_and_is_not_created(tmp_path):
    path = tmp_path / "settings" / COMMANDS_NAME
    assert load_commands(path) == ()
    assert not path.exists() and not path.parent.exists()


def test_round_trip_with_multiple_lines_quotes_and_japanese(tmp_path):
    items = (
        cmd(name="複数行", body='show "version"\r\nshow \\ clock\n\n  indent\tTab\nend\n', description="説明 \"引用\" と ' と \\"),
        cmd(name="待つ", mode="wait", wait_seconds=2.5, body="a\nb"),
        cmd(name="続けて", mode="continuous", line_interval_ms=200, body="x\ny"),
        cmd(name="既定", mode="continuous", body="z"),
        cmd(name="長い待ち", prompt_timeout_seconds=120, body="copy running-config startup-config"),
        cmd(name="整数のN", mode="wait", wait_seconds=3, body="q"),
    )
    path = tmp_path / "settings" / COMMANDS_NAME
    save_commands(path, items)
    loaded = load_commands(path)
    assert loaded == items
    assert render_commands(loaded) == path.read_text("utf-8")
    assert path.read_text("utf-8").startswith('schema_version = "1"\n')


def test_saving_writes_through_a_temp_file_and_leaves_no_temp_file(tmp_path):
    path = tmp_path / COMMANDS_NAME
    save_commands(path, (cmd(),))
    assert [p.name for p in tmp_path.iterdir()] == [COMMANDS_NAME]


def test_saving_a_duplicate_name_is_refused_and_keeps_the_old_file(tmp_path):
    path = tmp_path / COMMANDS_NAME
    save_commands(path, (cmd(name="a"),))
    before = path.read_bytes()
    with pytest.raises(RegisteredFileError):
        save_commands(path, (cmd(name="x"), cmd(name="X")))
    assert path.read_bytes() == before


@pytest.mark.parametrize("text, where", [
    ('schema_version = "2"\n', "schema_version"),
    ("", "schema_version"),
    ('schema_version = "1"\nextra = 1\n', "extra"),
    ('schema_version = "1"\n[[command]]\nname = "a"\n', "command[0].body"),
    ('schema_version = "1"\n[[command]]\nname = "a"\nbody = "b"\nmode = "wait"\n', "command[0].wait_seconds"),
    ('schema_version = "1"\n[[command]]\nname = "a"\nbody = "b"\nwait_seconds = 3\n', "command[0].wait_seconds"),
    ('schema_version = "1"\n[[command]]\nname = "a"\nbody = "b"\nfoo = 3\n', "command[0].foo"),
    ('schema_version = "1"\n[[command]]\nname = "a"\nbody = "b"\n[[command]]\nname = "A"\nbody = "c"\n', "command[1].name"),
    ("not toml [", "TOML"),
])
def test_a_bad_file_names_the_place(tmp_path, text, where):
    path = tmp_path / COMMANDS_NAME
    path.write_text(text, encoding="utf-8")
    with pytest.raises(RegisteredFileError) as info:
        load_commands(path)
    assert where in str(info.value)


def test_a_bad_file_error_does_not_leak_the_values(tmp_path):
    path = tmp_path / COMMANDS_NAME
    path.write_text('schema_version = "1"\n[[command]]\nname = "a"\nbody = "b"\nmode = "SECRET-MODE-VALUE"\n', encoding="utf-8")
    with pytest.raises(RegisteredFileError) as info:
        load_commands(path)
    assert "SECRET-MODE-VALUE" not in str(info.value)


def test_the_file_sits_in_the_settings_folder(tmp_path):
    locations = Locations(tmp_path / "s", tmp_path / "s" / "config.toml", tmp_path / "d")
    assert commands_path(locations) == tmp_path / "s" / "commands.toml"
