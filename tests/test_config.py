"""設定（settings/config.py）のテスト。"""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

import pytest

from commandpilot.settings.config import (
    ApprovalStage,
    ApprovalUnit,
    Comfort,
    Config,
    ConfigError,
    PagerAutoAnswer,
    Safety,
    load_config,
    render_config,
    save_config,
)

GOOD = """\
schema_version = "1"

[safety]
approval_stage = "auto"
target_check_mode = true

[comfort]
approval_unit = "per_plan"
pager_auto_answer.ai = false
pager_auto_answer.human = true
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults():
    config = Config()
    assert config.schema_version == "1"
    assert config.safety.approval_stage is ApprovalStage.SEMI_AUTO
    assert config.safety.target_check_mode is False
    assert config.comfort.approval_unit is ApprovalUnit.PER_STEP
    assert config.comfort.pager_auto_answer.ai is True
    assert config.comfort.pager_auto_answer.human is False


def test_missing_file_gives_defaults_and_is_not_created(tmp_path: Path):
    path = tmp_path / "sub" / "config.toml"
    assert load_config(path) == Config()
    assert not path.exists()
    assert not path.parent.exists()


def test_load_valid_values(tmp_path: Path):
    config = load_config(write(tmp_path, GOOD))
    assert config == Config(
        safety=Safety(ApprovalStage.AUTO, True),
        comfort=Comfort(ApprovalUnit.PER_PLAN, PagerAutoAnswer(ai=False, human=True)),
    )


def test_omitted_items_use_defaults(tmp_path: Path):
    assert load_config(write(tmp_path, 'schema_version = "1"\n')) == Config()
    config = load_config(write(tmp_path, 'schema_version = "1"\n[comfort]\npager_auto_answer.human = true\n'))
    assert config.comfort.pager_auto_answer == PagerAutoAnswer(ai=True, human=True)


def test_bom_is_accepted(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_bytes(b"\xef\xbb\xbf" + GOOD.encode("utf-8"))
    assert load_config(path).safety.approval_stage is ApprovalStage.AUTO


@pytest.mark.parametrize(
    ("text", "location"),
    [
        ('schema_version = "1"\nextra = 1\n', "extra"),
        ('schema_version = "1"\n[other]\nx = 1\n', "other"),
        ('schema_version = "1"\n[safety]\nunknown = true\n', "safety.unknown"),
        ('schema_version = "1"\n[comfort]\nunknown = true\n', "comfort.unknown"),
        ('schema_version = "1"\n[comfort]\npager_auto_answer.xxx = true\n', "comfort.pager_auto_answer.xxx"),
    ],
)
def test_unknown_item_is_error_with_location(tmp_path: Path, text: str, location: str):
    path = write(tmp_path, text)
    with pytest.raises(ConfigError) as info:
        load_config(path)
    assert info.value.location == location
    assert location in str(info.value)
    assert str(path) in str(info.value)


@pytest.mark.parametrize(
    ("text", "location"),
    [
        ('schema_version = "1"\n[safety]\napproval_stage = "full"\n', "safety.approval_stage"),
        ('schema_version = "1"\n[safety]\napproval_stage = 1\n', "safety.approval_stage"),
        ('schema_version = "1"\n[safety]\ntarget_check_mode = 1\n', "safety.target_check_mode"),
        ('schema_version = "1"\n[safety]\ntarget_check_mode = "true"\n', "safety.target_check_mode"),
        ('schema_version = "1"\n[comfort]\napproval_unit = "per_all"\n', "comfort.approval_unit"),
        ('schema_version = "1"\n[comfort]\npager_auto_answer.ai = "yes"\n', "comfort.pager_auto_answer.ai"),
        ('schema_version = "1"\nsafety = 3\n', "safety"),
        ('schema_version = "1"\n[comfort]\npager_auto_answer = true\n', "comfort.pager_auto_answer"),
    ],
)
def test_unknown_value_or_wrong_type_is_error(tmp_path: Path, text: str, location: str):
    with pytest.raises(ConfigError) as info:
        load_config(write(tmp_path, text))
    assert info.value.location == location


@pytest.mark.parametrize(
    "text",
    ['schema_version = "2"\n', "schema_version = 1\n", '[safety]\napproval_stage = "manual"\n'],
)
def test_schema_version_mismatch_is_error(tmp_path: Path, text: str):
    with pytest.raises(ConfigError) as info:
        load_config(write(tmp_path, text))
    assert info.value.location == "schema_version"


def test_broken_toml_and_bad_encoding_are_errors(tmp_path: Path):
    with pytest.raises(ConfigError):
        load_config(write(tmp_path, "this is = = not toml"))
    path = tmp_path / "bin.toml"
    path.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(ConfigError):
        load_config(path)


def test_save_then_load_roundtrip(tmp_path: Path):
    path = tmp_path / "nested" / "config.toml"
    original = Config(
        safety=Safety(ApprovalStage.MANUAL, True),
        comfort=Comfort(ApprovalUnit.PER_PLAN, PagerAutoAnswer(ai=False, human=True)),
    )
    save_config(original, path)
    assert load_config(path) == original
    assert [p.name for p in path.parent.iterdir()] == ["config.toml"]  # 一時ファイルが残らない


# ---- 端末ログの設定（REQ-15） ----


def test_terminal_log_defaults():
    comfort = Config().comfort
    assert comfort.terminal_log_dir == ""
    assert comfort.terminal_log_timestamp is False  # 既定はオフ（決定者の決定 2026-11-20）
    assert comfort.terminal_log_omit_pager is False
    assert comfort.password_prompts == ()


def test_terminal_log_values_are_loaded(tmp_path: Path):
    log_dir = str(tmp_path / "term-logs")
    text = (
        'schema_version = "1"\n[comfort]\n'
        f"terminal_log_dir = {json.dumps(log_dir)}\n"
        "terminal_log_timestamp = false\n"
        "terminal_log_omit_pager = true\n"
        'password_prompts = ["Kennwort", "パスワード"]\n'
    )
    comfort = load_config(write(tmp_path, text)).comfort
    assert comfort.terminal_log_dir == log_dir
    assert comfort.terminal_log_timestamp is False
    assert comfort.terminal_log_omit_pager is True
    assert comfort.password_prompts == ("Kennwort", "パスワード")


def test_terminal_log_items_can_be_left_out_and_an_empty_dir_means_the_default(tmp_path: Path):
    assert load_config(write(tmp_path, 'schema_version = "1"\n[comfort]\nterminal_log_dir = ""\n')).comfort == Config().comfort
    assert load_config(write(tmp_path, 'schema_version = "1"\n[comfort]\npassword_prompts = []\n')).comfort == Config().comfort


def test_a_home_relative_log_dir_is_accepted_as_written(tmp_path: Path):
    config = load_config(write(tmp_path, 'schema_version = "1"\n[comfort]\nterminal_log_dir = "~/term-logs"\n'))
    assert config.comfort.terminal_log_dir == "~/term-logs"


@pytest.mark.parametrize(
    "line, location",
    [
        ("terminal_log_dir = 5", "comfort.terminal_log_dir"),
        ("terminal_log_dir = true", "comfort.terminal_log_dir"),
        ('terminal_log_dir = "   "', "comfort.terminal_log_dir"),
        ('terminal_log_dir = "relative/logs"', "comfort.terminal_log_dir"),
        ('terminal_log_dir = "logs"', "comfort.terminal_log_dir"),
        ('terminal_log_timestamp = "yes"', "comfort.terminal_log_timestamp"),
        ("terminal_log_timestamp = 1", "comfort.terminal_log_timestamp"),
        ('terminal_log_omit_pager = "true"', "comfort.terminal_log_omit_pager"),
        ('password_prompts = "Kennwort"', "comfort.password_prompts"),
        ("password_prompts = [1, 2]", "comfort.password_prompts"),
        ('password_prompts = ["ok", ""]', "comfort.password_prompts"),
        ('password_prompts = ["ok", "   "]', "comfort.password_prompts"),
    ],
)
def test_bad_terminal_log_values_are_errors_with_location(tmp_path: Path, line: str, location: str):
    path = write(tmp_path, f'schema_version = "1"\n[comfort]\n{line}\n')
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    assert caught.value.location == location
    assert caught.value.path == path


def test_terminal_log_items_roundtrip_through_save_and_load(tmp_path: Path):
    original = Config(
        comfort=Comfort(
            terminal_log_dir=str(tmp_path / 'we "quote" \\ back'),
            terminal_log_timestamp=False,
            terminal_log_omit_pager=True,
            password_prompts=("Kennwort", 'a "b" \\ c', "日本語"),
        ),
    )
    path = tmp_path / "nested" / "config.toml"
    save_config(original, path)
    assert load_config(path) == original


def test_a_windows_style_path_is_written_with_toml_escapes():
    text = render_config(Config(comfort=Comfort(terminal_log_dir="C:\\Users\\me\\logs")))
    assert 'terminal_log_dir = "C:\\\\Users\\\\me\\\\logs"' in text
    assert tomllib.loads(text)["comfort"]["terminal_log_dir"] == "C:\\Users\\me\\logs"


def test_the_rendered_default_config_has_the_terminal_log_items():
    text = render_config(Config())
    assert 'terminal_log_dir = ""' in text
    assert "terminal_log_timestamp = false" in text
    assert "terminal_log_omit_pager = false" in text
    assert "password_prompts = []" in text
    assert tomllib.loads(text)["comfort"]["password_prompts"] == []


def test_save_overwrites_and_renders_adr_form(tmp_path: Path):
    path = write(tmp_path, GOOD)
    save_config(Config(), path)
    text = path.read_text(encoding="utf-8")
    assert text == render_config(Config())
    assert 'approval_stage = "semi_auto"' in text
    assert "pager_auto_answer.ai = true" in text
    assert "pager_auto_answer.human = false" in text
    assert load_config(path) == Config()


# ---- REQ-20：貼り付けの待ち時間 ----


def test_paste_delays_default_to_zero():
    comfort = Config().comfort
    assert comfort.paste_line_delay_ms == 10 and comfort.paste_char_delay_ms == 0  # 行の間は Tera Term と同じ 10 ミリ秒（2026-11-20）


def test_paste_delays_are_loaded_and_each_can_be_left_out(tmp_path: Path):
    both = load_config(write(tmp_path, 'schema_version = "1"\n[comfort]\npaste_line_delay_ms = 200\npaste_char_delay_ms = 5\n')).comfort
    assert (both.paste_line_delay_ms, both.paste_char_delay_ms) == (200, 5)
    line_only = load_config(write(tmp_path, 'schema_version = "1"\n[comfort]\npaste_line_delay_ms = 50\n')).comfort
    assert (line_only.paste_line_delay_ms, line_only.paste_char_delay_ms) == (50, 0)
    zero = load_config(write(tmp_path, 'schema_version = "1"\n[comfort]\npaste_char_delay_ms = 0\n')).comfort
    assert zero == Config().comfort
    big = load_config(write(tmp_path, 'schema_version = "1"\n[comfort]\npaste_line_delay_ms = 600000\n')).comfort
    assert big.paste_line_delay_ms == 600000  # 上限は設けない


@pytest.mark.parametrize("key", ["paste_line_delay_ms", "paste_char_delay_ms"])
@pytest.mark.parametrize("value", ["true", "false", "-1", "1.5", '"10"', "[1]"])
def test_a_bad_paste_delay_is_an_error_with_the_location(tmp_path: Path, key: str, value: str):
    path = write(tmp_path, f'schema_version = "1"\n[comfort]\n{key} = {value}\n')
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    assert caught.value.location == f"comfort.{key}" and caught.value.path == path


def test_paste_delays_roundtrip_and_are_rendered(tmp_path: Path):
    original = Config(comfort=Comfort(paste_line_delay_ms=120, paste_char_delay_ms=3))
    text = render_config(original)
    assert "paste_line_delay_ms = 120" in text and "paste_char_delay_ms = 3" in text
    assert tomllib.loads(text)["comfort"]["paste_char_delay_ms"] == 3
    path = tmp_path / "nested" / "config.toml"
    save_config(original, path)
    assert load_config(path) == original
    default_text = render_config(Config())
    assert "paste_line_delay_ms = 10" in default_text and "paste_char_delay_ms = 0" in default_text


# ---- REQ-25：ホスト鍵の自動許可（全体の設定） ----


def test_host_key_auto_accept_defaults_to_false_and_can_be_left_out(tmp_path: Path):
    assert Config().safety.host_key_auto_accept is False
    assert load_config(write(tmp_path, 'schema_version = "1"\n[safety]\napproval_stage = "auto"\n')).safety.host_key_auto_accept is False


def test_host_key_auto_accept_is_loaded_rendered_and_roundtrips(tmp_path: Path):
    config = load_config(write(tmp_path, 'schema_version = "1"\n[safety]\nhost_key_auto_accept = true\n'))
    assert config.safety.host_key_auto_accept is True
    text = render_config(config)
    assert "host_key_auto_accept = true" in text and tomllib.loads(text)["safety"]["host_key_auto_accept"] is True
    assert "host_key_auto_accept = false" in render_config(Config())
    path = tmp_path / "nested" / "config.toml"
    save_config(config, path)
    assert load_config(path) == config


@pytest.mark.parametrize("value", ["1", '"true"', "[true]"])
def test_a_bad_host_key_auto_accept_is_an_error_with_the_location(tmp_path: Path, value: str):
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, f'schema_version = "1"\n[safety]\nhost_key_auto_accept = {value}\n'))
    assert caught.value.location == "safety.host_key_auto_accept"


# ---- 表示とキー（REQ-27）----

from dataclasses import replace  # noqa: E402

from commandpilot.settings.config import (  # noqa: E402
    ColorScheme,
    CtrlV,
    check_font_family,
    default_font_families,
    font_stack,
    parse_display_keys,
    replace_display_keys,
    save_display_keys,
)


def comfort_of(tmp_path: Path, body: str) -> Comfort:
    return load_config(write(tmp_path, f'schema_version = "1"\n[comfort]\n{body}\n')).comfort


def test_the_display_and_key_settings_have_the_decided_defaults(tmp_path: Path):
    comfort = Config().comfort
    assert comfort.font_family == "" and comfort.font_size == 14
    assert comfort.color_scheme is ColorScheme.DARK and comfort.ctrl_v is CtrlV.PASTE
    assert comfort.copy_on_select is True and comfort.right_click_paste is True
    missing = tmp_path / "none.toml"
    assert load_config(missing).comfort == comfort and not missing.exists()  # ファイルが無くても既定で動き、作らない


def test_the_defaults_are_used_when_the_keys_are_left_out(tmp_path: Path):
    assert comfort_of(tmp_path, 'approval_unit = "per_plan"') == replace(Comfort(), approval_unit=ApprovalUnit.PER_PLAN)


def test_good_display_and_key_values_are_loaded(tmp_path: Path):
    comfort = comfort_of(
        tmp_path,
        'font_family = "Fira Code"\nfont_size = 20\ncolor_scheme = "light"\nctrl_v = "send"\n'
        "copy_on_select = false\nright_click_paste = false",
    )
    assert comfort.font_family == "Fira Code" and comfort.font_size == 20
    assert comfort.color_scheme is ColorScheme.LIGHT and comfort.ctrl_v is CtrlV.SEND
    assert comfort.copy_on_select is False and comfort.right_click_paste is False
    assert comfort_of(tmp_path, "font_size = 8").font_size == 8 and comfort_of(tmp_path, "font_size = 48").font_size == 48


@pytest.mark.parametrize("body, location", [
    ('color_scheme = "blue"', "comfort.color_scheme"),
    ("color_scheme = 1", "comfort.color_scheme"),
    ('ctrl_v = "copy"', "comfort.ctrl_v"),
    ("ctrl_v = true", "comfort.ctrl_v"),
    ("font_size = 7", "comfort.font_size"),
    ("font_size = 49", "comfort.font_size"),
    ("font_size = 14.5", "comfort.font_size"),
    ("font_size = true", "comfort.font_size"),
    ('font_size = "14"', "comfort.font_size"),
    ("font_size = 0", "comfort.font_size"),
    ("font_size = -14", "comfort.font_size"),
    ('copy_on_select = "yes"', "comfort.copy_on_select"),
    ("copy_on_select = 1", "comfort.copy_on_select"),
    ('right_click_paste = "yes"', "comfort.right_click_paste"),
    ("right_click_paste = 1", "comfort.right_click_paste"),
    ("font_family = 12", "comfort.font_family"),
    ('font_family = "   "', "comfort.font_family"),
    ('font_family = "Fira\\nCode"', "comfort.font_family"),
    ('font_family = "Fira\\tCode"', "comfort.font_family"),
    ('font_family = "Fira\\u007fCode"', "comfort.font_family"),
    ("font_family = '\"Fira Code\"'", "comfort.font_family"),
    ('font_family = "Fira\' Code"', "comfort.font_family"),
    ('font_family = "Fira\\\\Code"', "comfort.font_family"),
    ('font_family = "Fira Code; color: red"', "comfort.font_family"),
    ('font_family = "Fira Code, monospace"', "comfort.font_family"),
    ('font_family = "Fira{Code"', "comfort.font_family"),
    ('font_family = "Fira}Code"', "comfort.font_family"),
    ('font_family = "Fira<Code"', "comfort.font_family"),
    ('font_family = "Fira>Code"', "comfort.font_family"),
])
def test_an_unknown_value_or_a_wrong_type_is_an_error_with_the_location(tmp_path: Path, body: str, location: str):
    with pytest.raises(ConfigError) as caught:
        comfort_of(tmp_path, body)
    assert caught.value.location == location


def test_the_display_and_key_settings_are_rendered_and_roundtrip(tmp_path: Path):
    config = replace(Config(), comfort=replace(
        Comfort(), font_family="Fira Code", font_size=18, color_scheme=ColorScheme.LIGHT, ctrl_v=CtrlV.SEND,
        copy_on_select=False, right_click_paste=False))
    table = tomllib.loads(render_config(config))["comfort"]
    assert table["font_family"] == "Fira Code" and table["font_size"] == 18 and table["color_scheme"] == "light"
    assert table["ctrl_v"] == "send" and table["copy_on_select"] is False and table["right_click_paste"] is False
    path = tmp_path / "nested" / "config.toml"
    save_config(config, path)
    assert load_config(path) == config
    default_table = tomllib.loads(render_config(Config()))["comfort"]  # 既定も書き出す（空の字体の名前は空のまま）
    assert default_table["font_family"] == "" and default_table["font_size"] == 14 and default_table["color_scheme"] == "dark"
    assert default_table["ctrl_v"] == "paste" and default_table["copy_on_select"] is True and default_table["right_click_paste"] is True
    assert load_config(write(tmp_path, render_config(Config()))) == Config()


def test_the_font_stack_is_the_os_default_when_empty_and_puts_the_name_first_when_written():
    # REQ-31：既定の字体を Tera Term に近づけた（Windows は「ＭＳ ゴシック」、Mac は「Osaka−等幅」。無ければ次の字体）
    assert default_font_families("win32") == ("ＭＳ ゴシック", "MS Gothic", "Consolas", "Cascadia Mono")
    assert default_font_families("darwin") == ("Osaka−等幅", "Osaka-Mono", "Menlo", "Monaco")
    assert default_font_families("linux") == ("Consolas", "Cascadia Mono", "Menlo")  # そのほかは今までと同じ並び
    assert font_stack("", "win32") == '"ＭＳ ゴシック", "MS Gothic", Consolas, "Cascadia Mono", monospace'
    assert font_stack("", "darwin") == '"Osaka−等幅", Osaka-Mono, Menlo, Monaco, monospace'  # 全角・空白を含む名前だけ引用符で囲む
    assert font_stack("", "linux") == 'Consolas, "Cascadia Mono", Menlo, monospace'
    assert font_stack("Fira Code", "win32") == '"Fira Code", "ＭＳ ゴシック", "MS Gothic", Consolas, "Cascadia Mono", monospace'
    assert font_stack("Fira Code", "darwin") == '"Fira Code", "Osaka−等幅", Osaka-Mono, Menlo, Monaco, monospace'
    assert font_stack("  JetBrains-Mono ", "darwin") == '"JetBrains-Mono", "Osaka−等幅", Osaka-Mono, Menlo, Monaco, monospace'  # 前後の空白は取る。名前は常に引用符つき
    assert font_stack("Menlo", "darwin") == '"Menlo", "Osaka−等幅", Osaka-Mono, Monaco, monospace'  # OS の既定と同じ名前は重ねない
    assert font_stack("") == font_stack("", sys.platform)  # 起動した OS のもの


@pytest.mark.parametrize("name", ["0xProto", "Input.Mono", "M+1m", "inherit", "initial", "Fira Code", "Menlo", "monospace", "x"])
def test_a_written_font_name_is_always_quoted_so_the_whole_stack_stays_valid(name: str):
    """引用符で囲まない名前は CSS の識別子でなければならない。数字で始まる・「.」「+」を含む・予約語は識別子ではなく、
    指定全体（後ろに続けた OS の既定も）が捨てられる。確かめを通る名前は、常に引用符で囲む。"""
    check_font_family(name)  # 確かめは通る名前
    for platform in ("win32", "darwin", "linux"):
        stack = font_stack(name, platform)
        assert stack.startswith(f'"{name}", ') and stack.endswith(", monospace")
        assert stack.count(f'"{name}"') == 1  # OS の既定と同じ名前でも重ねない


def test_the_unquoted_parts_of_the_font_stack_are_plain_identifiers():
    import re

    ident = re.compile(r"^-?[A-Za-z_][A-Za-z0-9_-]*$")
    for platform in ("win32", "darwin", "linux"):
        for name in ("", "0xProto", "Input.Mono", "inherit", "Fira Code"):
            for part in font_stack(name, platform).split(", "):
                assert part.startswith('"') or ident.match(part), (platform, name, part)


def test_parse_display_keys_checks_only_the_given_keys_and_rejects_unknown_ones():
    assert parse_display_keys({}) == {}
    assert parse_display_keys({"font_size": 12, "ctrl_v": "send", "color_scheme": "light"}) == {
        "font_size": 12, "ctrl_v": CtrlV.SEND, "color_scheme": ColorScheme.LIGHT}
    bad = (({"approval_unit": "per_plan"}, "comfort.approval_unit"), ({"safety": 1}, "comfort.safety"),
           ({"font_size": 99}, "comfort.font_size"), ({"font_size": True}, "comfort.font_size"),
           ({"font_size": None}, "comfort.font_size"), ({"font_family": None}, "comfort.font_family"),
           ({"color_scheme": "blue"}, "comfort.color_scheme"), ({"ctrl_v": "copy"}, "comfort.ctrl_v"),
           ({"copy_on_select": "yes"}, "comfort.copy_on_select"), ({"right_click_paste": 1}, "comfort.right_click_paste"))
    for values, location in bad:
        with pytest.raises(ConfigError) as caught:
            parse_display_keys(values)
        assert caught.value.location == location, values


def test_replace_display_keys_changes_only_the_given_keys():
    base = replace(Config(), comfort=replace(Comfort(), approval_unit=ApprovalUnit.PER_PLAN, paste_line_delay_ms=30,
                                              font_size=20))
    updated = replace_display_keys(base, {"ctrl_v": "send"})
    assert updated.comfort == replace(base.comfort, ctrl_v=CtrlV.SEND) and updated.safety == base.safety


def test_save_display_keys_rewrites_only_the_six_keys_and_keeps_the_rest_as_in_the_file(tmp_path: Path):
    path = write(tmp_path, """\
# 手で書いたコメント
schema_version = "1"

[safety]
approval_stage = "auto"
target_check_mode = true
host_key_auto_accept = true

[comfort]
approval_unit = "per_plan"
pager_auto_answer.ai = false
pager_auto_answer.human = true
terminal_log_timestamp = false
password_prompts = ["Token:"]
paste_line_delay_ms = 40
font_size = 20
""")
    updated = save_display_keys(path, {"font_family": "Fira Code", "color_scheme": "light", "ctrl_v": "send",
                                       "copy_on_select": False, "right_click_paste": False, "font_size": 16})
    reread = load_config(path)
    assert reread == updated
    # 6つの欄だけが変わる
    assert (reread.comfort.font_family, reread.comfort.font_size, reread.comfort.color_scheme) == ("Fira Code", 16, ColorScheme.LIGHT)
    assert (reread.comfort.ctrl_v, reread.comfort.copy_on_select, reread.comfort.right_click_paste) == (CtrlV.SEND, False, False)
    # 安全の欄とほかの使い勝手の欄は、ファイルにあった値のまま（手で下げた値も、そのまま）
    assert reread.safety == Safety(approval_stage=ApprovalStage.AUTO, target_check_mode=True, host_key_auto_accept=True)
    assert reread.comfort.approval_unit is ApprovalUnit.PER_PLAN and reread.comfort.pager_auto_answer == PagerAutoAnswer(False, True)
    assert reread.comfort.terminal_log_timestamp is False and reread.comfort.password_prompts == ("Token:",)
    assert reread.comfort.paste_line_delay_ms == 40
    assert "手で書いたコメント" not in path.read_text("utf-8")  # 全体を書き直すので、コメントは消える


def test_save_display_keys_with_one_key_leaves_the_other_display_keys_as_in_the_file(tmp_path: Path):
    path = write(tmp_path, 'schema_version = "1"\n[comfort]\nfont_size = 20\ncolor_scheme = "light"\n')
    save_display_keys(path, {"ctrl_v": "send"})
    comfort = load_config(path).comfort
    assert (comfort.font_size, comfort.color_scheme, comfort.ctrl_v) == (20, ColorScheme.LIGHT, CtrlV.SEND)


def test_save_display_keys_creates_the_file_when_it_is_missing(tmp_path: Path):
    path = tmp_path / "new" / "config.toml"
    save_display_keys(path, {"font_size": 12})
    assert load_config(path) == replace(Config(), comfort=replace(Comfort(), font_size=12))


def test_save_display_keys_does_not_save_when_the_file_is_broken_or_a_value_is_bad(tmp_path: Path):
    broken = write(tmp_path, "this is = = not toml\n")
    before = broken.read_bytes()
    with pytest.raises(ConfigError):
        save_display_keys(broken, {"font_size": 12})
    assert broken.read_bytes() == before
    unknown = write(tmp_path, 'schema_version = "1"\n[comfort]\nno_such_key = 1\n')  # 知らない項目があるファイルも読めない
    before = unknown.read_bytes()
    with pytest.raises(ConfigError):
        save_display_keys(unknown, {"font_size": 12})
    assert unknown.read_bytes() == before
    good = write(tmp_path, 'schema_version = "1"\n[comfort]\nfont_size = 20\n')
    before = good.read_bytes()
    with pytest.raises(ConfigError):
        save_display_keys(good, {"font_size": 12, "color_scheme": "blue"})  # 1つでも誤りなら、どれも書かない
    assert good.read_bytes() == before
    assert not list(tmp_path.glob(".*.tmp"))  # 一時ファイルを残さない


# ---- REQ-30：接続の既定値・機器一覧の幅（[comfort] に足した5項目）と、「接続」「端末ログ」のタブの保存 ----

from commandpilot.settings.config import (  # noqa: E402
    COMFORT_EXTRA_FIELDS,
    CONNECT_BACKSPACES,
    CONNECT_ENCODINGS,
    CONNECT_ENTERS,
    CONNECT_FIELDS,
    DISPLAY_KEY_FIELDS,
    LAYOUT_FIELDS,
    PANE_WIDTH_MAX,
    PANE_WIDTH_MIN,
    TERMINAL_LOG_FIELDS,
    check_pane_width,
    parse_comfort_fields,
    replace_comfort_fields,
    save_comfort_fields,
)


def test_the_five_new_comfort_items_have_the_decided_defaults_and_are_rendered_and_read_back(tmp_path: Path):
    comfort = Config().comfort
    assert (comfort.default_legacy_ssh, comfort.default_encoding, comfort.default_enter, comfort.default_backspace,
            comfort.devices_pane_width) == (False, "utf-8", "CR", "DEL", 0)
    text = render_config(Config())
    for line in ('default_legacy_ssh = false', 'default_encoding = "utf-8"', 'default_enter = "CR"',
                 'default_backspace = "DEL"', 'devices_pane_width = 0'):
        assert line in text.split("[comfort]")[1], line  # 5項目は [comfort] の表に書く
    assert load_config(write(tmp_path, text)) == Config()
    changed = replace(Config(), comfort=replace(Comfort(), default_legacy_ssh=True, default_encoding="shift_jis",
                                                default_enter="CRLF", default_backspace="BS", devices_pane_width=320))
    assert load_config(write(tmp_path, render_config(changed))) == changed  # 書き出して読み戻すと同じ
    left_out = comfort_of(tmp_path, 'approval_unit = "per_plan"')
    assert (left_out.default_encoding, left_out.devices_pane_width) == ("utf-8", 0)  # 書かなければ既定


def test_good_values_of_the_new_items_are_loaded(tmp_path: Path):
    comfort = comfort_of(tmp_path, 'default_legacy_ssh = true\ndefault_encoding = "euc-jp"\ndefault_enter = "LF"\n'
                                   'default_backspace = "BS"\ndevices_pane_width = 2000')
    assert (comfort.default_legacy_ssh, comfort.default_encoding, comfort.default_enter, comfort.default_backspace,
            comfort.devices_pane_width) == (True, "euc-jp", "LF", "BS", 2000)
    assert comfort_of(tmp_path, f"devices_pane_width = {PANE_WIDTH_MIN}").devices_pane_width == PANE_WIDTH_MIN
    assert comfort_of(tmp_path, "devices_pane_width = 0").devices_pane_width == 0


@pytest.mark.parametrize("body, location", [
    ('default_legacy_ssh = "yes"', "comfort.default_legacy_ssh"),
    ("default_legacy_ssh = 1", "comfort.default_legacy_ssh"),
    ('default_encoding = "latin-1"', "comfort.default_encoding"),
    ('default_encoding = "UTF-8"', "comfort.default_encoding"),  # 選べる値と同じ書き方だけ
    ("default_encoding = 8", "comfort.default_encoding"),
    ('default_enter = "cr"', "comfort.default_enter"),
    ('default_enter = "CRCR"', "comfort.default_enter"),
    ("default_enter = true", "comfort.default_enter"),
    ('default_backspace = "BACK"', "comfort.default_backspace"),
    ("default_backspace = 127", "comfort.default_backspace"),
    ("devices_pane_width = 159", "comfort.devices_pane_width"),
    ("devices_pane_width = 2001", "comfort.devices_pane_width"),
    ("devices_pane_width = -1", "comfort.devices_pane_width"),
    ("devices_pane_width = 300.5", "comfort.devices_pane_width"),
    ('devices_pane_width = "300"', "comfort.devices_pane_width"),
    ("devices_pane_width = true", "comfort.devices_pane_width"),
])
def test_a_wrong_value_of_the_new_items_is_an_error_with_the_location(tmp_path: Path, body: str, location: str):
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, f'schema_version = "1"\n[comfort]\n{body}\n'))
    assert caught.value.location == location


def test_an_unknown_item_next_to_the_new_ones_is_still_refused(tmp_path: Path):
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, 'schema_version = "1"\n[comfort]\ndefault_legacy = true\n'))
    assert caught.value.location == "comfort.default_legacy"
    with pytest.raises(ConfigError):  # 新しい項目は [comfort] だけ。[safety] には置けない
        load_config(write(tmp_path, 'schema_version = "1"\n[safety]\ndevices_pane_width = 300\n'))


def test_the_choices_are_the_same_as_the_device_fields_and_the_connect_form():
    from commandpilot.settings.devices import model

    assert CONNECT_ENCODINGS == model.ENCODINGS and CONNECT_ENTERS == model.ENTERS and CONNECT_BACKSPACES == model.BACKSPACES
    assert Config().comfort.default_encoding == model.DEFAULT_ENCODING == "utf-8"
    assert Config().comfort.default_enter == model.DEFAULT_ENTER and Config().comfort.default_backspace == model.DEFAULT_BACKSPACE
    html = (Path(__file__).resolve().parents[1] / "src" / "commandpilot" / "gui" / "static" / "index.html").read_text("utf-8")
    import re

    def values_of(select_id: str) -> tuple[str, ...]:
        match = re.search(rf'<select id="{select_id}"[^>]*>(.*?)</select>', html, re.DOTALL)
        assert match is not None, select_id
        return tuple(re.findall(r'value="([^"]*)"', match.group(1)))

    for select_id, choices in (("encoding", CONNECT_ENCODINGS), ("connect-default-encoding", CONNECT_ENCODINGS),
                               ("dev-encoding", CONNECT_ENCODINGS), ("enter", CONNECT_ENTERS),
                               ("connect-default-enter", CONNECT_ENTERS), ("dev-enter", CONNECT_ENTERS),
                               ("backspace", CONNECT_BACKSPACES), ("connect-default-backspace", CONNECT_BACKSPACES),
                               ("dev-backspace", CONNECT_BACKSPACES)):
        assert values_of(select_id) == choices, select_id  # 接続の欄・設定の窓・機器の窓の選択肢は同じ


def test_check_pane_width_takes_zero_or_a_range_of_integers():
    assert [check_pane_width(value) for value in (0, 160, 1000, 2000)] == [0, 160, 1000, 2000]
    for bad in (1, 159, 2001, -160, True, False, 300.0, "300", None):
        with pytest.raises(ConfigError) as caught:
            check_pane_width(bad)
        assert caught.value.location == "comfort.devices_pane_width"
    assert (PANE_WIDTH_MIN, PANE_WIDTH_MAX) == (160, 2000)


def test_the_field_groups_do_not_overlap_and_cover_the_new_items():
    assert COMFORT_EXTRA_FIELDS == (*CONNECT_FIELDS, *TERMINAL_LOG_FIELDS, *LAYOUT_FIELDS)
    assert not set(COMFORT_EXTRA_FIELDS) & set(DISPLAY_KEY_FIELDS)  # 表示とキーの6つとは、別の保存の口
    assert not any(name.startswith("safety") or name in ("approval_stage", "target_check_mode", "host_key_auto_accept")
                   for name in COMFORT_EXTRA_FIELDS)
    from dataclasses import fields

    assert {name for name in COMFORT_EXTRA_FIELDS} <= {f.name for f in fields(Comfort)}


def test_parse_comfort_fields_checks_only_the_given_fields_and_rejects_the_others():
    assert parse_comfort_fields({}) == {}
    assert parse_comfort_fields({"default_encoding": "shift_jis", "devices_pane_width": 300, "terminal_log_dir": "",
                                 "terminal_log_timestamp": False}) == {
        "default_encoding": "shift_jis", "devices_pane_width": 300, "terminal_log_dir": "", "terminal_log_timestamp": False}
    absolute = str(Path(sys.executable).anchor or "/") + "logs"
    assert parse_comfort_fields({"terminal_log_dir": absolute}) == {"terminal_log_dir": absolute}
    for values, location in (
            ({"default_encoding": "latin-1"}, "comfort.default_encoding"),
            ({"default_legacy_ssh": "true"}, "comfort.default_legacy_ssh"),
            ({"devices_pane_width": 10}, "comfort.devices_pane_width"),
            ({"terminal_log_dir": "relative/logs"}, "comfort.terminal_log_dir"),  # 絶対パスでなければ断る
            ({"terminal_log_dir": "   "}, "comfort.terminal_log_dir"),
            ({"terminal_log_dir": 3}, "comfort.terminal_log_dir"),
            ({"terminal_log_timestamp": "yes"}, "comfort.terminal_log_timestamp"),
            ({"terminal_log_omit_pager": 1}, "comfort.terminal_log_omit_pager"),
            # 表示とキー・安全の欄・知らない欄は、この口では書かせない
            ({"font_size": 12}, "comfort.font_size"),
            ({"ctrl_v": "send"}, "comfort.ctrl_v"),
            ({"approval_stage": "auto"}, "comfort.approval_stage"),
            ({"password_prompts": ["x:"]}, "comfort.password_prompts"),
            ({"paste_line_delay_ms": -1}, "comfort.paste_line_delay_ms"),  # 2026-11-20：画面から書けるようにした。負の数は断る
            ({"no_such": 1}, "comfort.no_such")):
        with pytest.raises(ConfigError) as caught:
            parse_comfort_fields(values)
        assert caught.value.location == location, values


def test_replace_comfort_fields_changes_only_the_given_fields_and_never_the_safety_fields():
    base = replace(Config(), safety=Safety(approval_stage=ApprovalStage.AUTO, host_key_auto_accept=True),
                   comfort=replace(Comfort(), font_size=20, default_enter="LF"))
    updated = replace_comfort_fields(base, {"devices_pane_width": 400})
    assert updated.comfort == replace(base.comfort, devices_pane_width=400) and updated.safety == base.safety


def test_save_comfort_fields_writes_only_the_given_fields_and_keeps_the_safety_and_display_fields_as_in_the_file(tmp_path: Path):
    path = write(tmp_path, """\
schema_version = "1"

[safety]
approval_stage = "auto"
target_check_mode = true
host_key_auto_accept = true

[comfort]
approval_unit = "per_plan"
font_size = 20
color_scheme = "light"
password_prompts = ["Token:"]
default_enter = "LF"
""")
    updated = save_comfort_fields(path, {"default_encoding": "shift_jis", "devices_pane_width": 333})
    reread = load_config(path)
    assert reread == updated
    assert (reread.comfort.default_encoding, reread.comfort.devices_pane_width) == ("shift_jis", 333)
    assert reread.comfort.default_enter == "LF"  # 渡さなかった欄は、ファイルの値のまま
    assert reread.safety == Safety(approval_stage=ApprovalStage.AUTO, target_check_mode=True, host_key_auto_accept=True)
    assert (reread.comfort.font_size, reread.comfort.color_scheme, reread.comfort.password_prompts) == (
        20, ColorScheme.LIGHT, ("Token:",))
    assert reread.comfort.approval_unit is ApprovalUnit.PER_PLAN
    updated = save_comfort_fields(path, {"terminal_log_timestamp": False, "terminal_log_omit_pager": True,
                                         "default_legacy_ssh": True})
    assert (updated.comfort.default_encoding, updated.comfort.devices_pane_width) == ("shift_jis", 333)  # 前に書いた欄も残る
    assert (updated.comfort.terminal_log_timestamp, updated.comfort.terminal_log_omit_pager, updated.comfort.default_legacy_ssh) == (
        False, True, True)


def test_save_comfort_fields_does_not_save_when_the_file_is_broken_or_a_value_is_bad(tmp_path: Path):
    broken = write(tmp_path, "this is = = not toml\n")
    before = broken.read_bytes()
    with pytest.raises(ConfigError):
        save_comfort_fields(broken, {"devices_pane_width": 300})
    assert broken.read_bytes() == before
    good = write(tmp_path, 'schema_version = "1"\n[comfort]\nfont_size = 20\n')
    before = good.read_bytes()
    with pytest.raises(ConfigError):
        save_comfort_fields(good, {"devices_pane_width": 300, "default_enter": "XX"})  # 1つでも誤りなら、どれも書かない
    assert good.read_bytes() == before
    with pytest.raises(ConfigError):
        save_comfort_fields(good, {"font_size": 12})  # 表示とキーは、この口では書けない
    assert good.read_bytes() == before
    assert not list(tmp_path.glob(".*.tmp"))


def test_save_comfort_fields_creates_the_file_when_it_is_missing(tmp_path: Path):
    path = tmp_path / "new" / "config.toml"
    save_comfort_fields(path, {"devices_pane_width": 250})
    assert load_config(path) == replace(Config(), comfort=replace(Comfort(), devices_pane_width=250))
