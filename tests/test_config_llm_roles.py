"""config.toml の ``[llm]``（役割ごと・部品ごとのプロファイル。settings/config.py。REQ-57 B-1）。値は架空。

見る：読み書き／読めない値（id の形でない・文字でない・表でない）は誤りにせず、その行を使わず警告を残す（値は入れない）／
知らない項目は誤り（ほかの表と同じ）／書き出して読み戻すと同じ／消えたプロファイルを指していても誤りにしない／保存は [llm] だけを入れ替える。
"""

from __future__ import annotations

import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from commandpilot.settings.config import (
    Config,
    ConfigError,
    LlmRoles,
    load_config,
    parse_config,
    render_config,
    save_comfort_fields,
    save_config,
    save_llm_roles,
)

FAST = "1" * 32
STRONG = "2" * 32
OTHER = "3" * 32
MARKER = "VALUE-MARKER-7f3a"


def parse(llm: dict | None = None, **top) -> Config:
    data: dict = {"schema_version": "1", **top}
    if llm is not None:
        data["llm"] = llm
    return parse_config(data)


def test_the_default_is_empty_and_a_file_without_the_table_reads_as_the_default():
    assert Config().llm == LlmRoles() and parse().llm == LlmRoles()
    assert parse().llm.fast_profile == "" and parse().llm.part_profiles == () and parse().llm.warnings == ()


def test_the_table_is_read():
    roles = parse({"fast_profile": FAST, "strong_profile": "default", "part_profiles": {"next_step": STRONG, "read_output": OTHER}}).llm
    assert (roles.fast_profile, roles.strong_profile) == (FAST, "default")
    assert roles.part_profiles == (("next_step", STRONG), ("read_output", OTHER)) and roles.warnings == ()
    assert roles.of_role("fast") == FAST and roles.of_role("strong") == "default" and roles.of_role("other") == ""
    assert roles.of_part("next_step") == STRONG and roles.of_part("report") == ""


def test_an_empty_value_is_the_same_as_unset_and_a_missing_profile_is_not_an_error():
    roles = parse({"fast_profile": "", "part_profiles": {"next_step": ""}}).llm
    assert roles.fast_profile == "" and roles.part_profiles == () and roles.warnings == ()  # 空は「役割の設定に従う」
    gone = parse({"fast_profile": "f" * 32}).llm  # 一覧に無い id でも、形が合えば誤りにしない（呼ぶときに主へ戻す）
    assert gone.fast_profile == "f" * 32 and gone.warnings == ()


@pytest.mark.parametrize("value", ["not-an-id", "ABCDEF" * 6, "g" * 32, "1" * 31, "1" * 33, "default ", 5, True, ["x"], {"a": 1}])
def test_an_unreadable_role_value_is_ignored_with_a_warning_that_has_no_value(value):
    roles = parse({"fast_profile": value, "strong_profile": STRONG}).llm
    assert roles.fast_profile == "" and roles.strong_profile == STRONG  # その行だけ使わない
    assert roles.warnings == ("[llm] fast_profile の値がプロファイルの id の形ではないので、この行は使いません",)


def test_an_unreadable_part_value_or_name_is_ignored_with_a_warning_that_has_no_value():
    roles = parse({"part_profiles": {"next_step": f"x{MARKER}", "read_output": 5, "Bad-Name": FAST, "report": STRONG}}).llm
    assert roles.part_profiles == (("report", STRONG),)
    text = "\n".join(roles.warnings)
    assert "next_step の値" in text and "read_output の値" in text and "パーツの名前の形が違う行" in text
    assert MARKER not in text and "Bad-Name" not in text


def test_a_part_profiles_that_is_not_a_table_is_ignored_with_a_warning():
    roles = parse({"fast_profile": FAST, "part_profiles": "next_step"}).llm
    assert roles.fast_profile == FAST and roles.part_profiles == ()
    assert roles.warnings == ("[llm] part_profiles が表（テーブル）ではないので、この項目は使いません",)


def test_an_unknown_item_in_the_table_is_an_error_like_the_other_tables():
    with pytest.raises(ConfigError) as info:
        parse({"fast_profil": FAST})
    assert info.value.location == "llm.fast_profil" and "知らない項目" in info.value.message
    with pytest.raises(ConfigError):
        parse({"profiles": {}})
    with pytest.raises(ConfigError):
        parse(llm="not a table")  # type: ignore[arg-type]  # 表でない [llm] は誤り（読めない値の「行」ではない）


def test_rendering_and_reading_back_gives_the_same_roles():
    config = replace(Config(), llm=LlmRoles(FAST, STRONG, (("next_step", STRONG), ("read_judge", "default"))))
    text = render_config(config)
    assert "[llm]" in text and "[llm.part_profiles]" in text and f'fast_profile = "{FAST}"' in text and f'next_step = "{STRONG}"' in text
    again = parse_config(tomllib.loads(text))
    assert again == config and render_config(again) == text


def test_the_default_config_renders_an_empty_llm_table_that_reads_back_as_the_default():
    text = render_config(Config())
    assert 'fast_profile = ""' in text and 'strong_profile = ""' in text and "[llm.part_profiles]" in text
    assert parse_config(tomllib.loads(text)) == Config()


def test_save_writes_only_the_llm_table_and_keeps_the_other_values(tmp_path: Path):
    path = tmp_path / "config.toml"
    base = replace(Config(), comfort=replace(Config().comfort, font_size=20))
    save_config(base, path)
    config = save_llm_roles(path, FAST, "", {"next_step": STRONG})
    assert config.llm == LlmRoles(FAST, "", (("next_step", STRONG),)) and config.comfort.font_size == 20
    assert load_config(path) == config
    # ほかの保存（使い勝手の欄）は [llm] を残す
    save_comfort_fields(path, {"default_enter": "LF"})
    assert load_config(path).llm == config.llm and load_config(path).comfort.default_enter == "LF"
    # 空にして保存すると、[llm] は空に戻る
    assert save_llm_roles(path, "", "", {}).llm == LlmRoles()


def test_save_creates_the_file_when_it_is_missing_and_keeps_a_gone_profile_id(tmp_path: Path):
    path = tmp_path / "settings" / "config.toml"
    assert not path.exists()
    save_llm_roles(path, "f" * 32, "default", {})  # 一覧に無い id でも保存できる（呼ぶときに主へ戻す）
    assert load_config(path).llm.fast_profile == "f" * 32


@pytest.mark.parametrize("fast,strong,parts", [("bad", "", {}), ("", "bad", {}), ("", "", {"next_step": "bad"}), ("", "", {"Bad Name": FAST})])
def test_save_refuses_a_value_that_is_not_an_id_or_a_part_name_without_writing(tmp_path: Path, fast, strong, parts):
    path = tmp_path / "config.toml"
    save_config(Config(), path)
    before = path.read_bytes()
    with pytest.raises(ConfigError) as info:
        save_llm_roles(path, fast, strong, parts)
    assert path.read_bytes() == before


def test_save_does_not_write_when_the_file_cannot_be_read(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text("this is = not [valid", encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ConfigError):
        save_llm_roles(path, FAST, "", {})
    assert path.read_bytes() == before


def test_the_warnings_are_dropped_by_a_save_but_the_good_lines_stay(tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(f'schema_version = "1"\n[llm]\nfast_profile = "oops"\nstrong_profile = "{STRONG}"\n', encoding="utf-8")
    loaded = load_config(path)
    assert loaded.llm.fast_profile == "" and loaded.llm.strong_profile == STRONG and loaded.llm.warnings
    saved = save_llm_roles(path, "", loaded.llm.strong_profile, {})
    assert saved.llm.warnings == () and load_config(path).llm.strong_profile == STRONG
