"""部品の決まり（part.toml・指示文の組み立て・断片の版の固定・部品の読み込み）。ADR-0020 決定1・2。"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.parts.loader import discover_parts, find_part_folder, load_part, load_part_by_name
from commandpilot.parts.spec import (
    PRODUCT_PARTS_DIR,
    PartError,
    PartPlaces,
    part_folders,
    read_spec,
    sha256_text,
    unexpected_items,
)
from tests.parts.helpers import PART, copy_places, fixture_places


@pytest.fixture
def places(tmp_path: Path) -> PartPlaces:
    return copy_places(tmp_path)


def toml_path(places: PartPlaces) -> Path:
    return places.parts_dir / PART / "part.toml"


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


# --- 読めた中身 ---


def test_the_sample_part_is_read():
    spec = read_spec(fixture_places().parts_dir / PART, fixture_places().fragments_dir)
    assert (spec.name, spec.version, spec.model) == (PART, 1, "fast")
    assert (spec.input_name, spec.output_name) == ("EchoInput", "EchoOutput")
    assert spec.fragments == (("sample_rule", "v1"),) and spec.fragment_map == {"sample_rule": "v1"}
    assert spec.fragment_label == "sample_rule=v1"


def test_the_instruction_is_the_fragments_in_order_then_prompt_md():
    places = fixture_places()
    spec = read_spec(places.parts_dir / PART, places.fragments_dir)
    fragment = (places.fragments_dir / "sample_rule" / "v1.md").read_text(encoding="utf-8").rstrip("\n")
    prompt = (places.parts_dir / PART / "prompt.md").read_text(encoding="utf-8").rstrip("\n")
    assert spec.instruction == f"{fragment}\n\n{prompt}\n"
    assert spec.prompt_sha256 == sha256_text(spec.instruction)


def test_fragments_are_placed_in_the_order_written_in_part_toml(places: PartPlaces):
    (places.fragments_dir / "other_rule").mkdir()
    (places.fragments_dir / "other_rule" / "v1.md").write_text("もう1つの決まり\n", encoding="utf-8")
    edit(toml_path(places), 'fragments = { sample_rule = "v1" }', 'fragments = { sample_rule = "v1", other_rule = "v1" }')
    spec = read_spec(places.parts_dir / PART, places.fragments_dir)
    assert spec.instruction.index("見本の決まり") < spec.instruction.index("もう1つの決まり") < spec.instruction.index("要約してください")
    assert spec.fragment_label == "other_rule=v1,sample_rule=v1"  # 記録の文字は名前の順
    edit(toml_path(places), '{ sample_rule = "v1", other_rule = "v1" }', '{ other_rule = "v1", sample_rule = "v1" }')
    reordered = read_spec(places.parts_dir / PART, places.fragments_dir)
    assert reordered.instruction.index("もう1つの決まり") < reordered.instruction.index("見本の決まり")
    assert reordered.fragment_label == spec.fragment_label


def test_a_part_without_fragments_has_an_empty_label(places: PartPlaces):
    edit(toml_path(places), 'fragments = { sample_rule = "v1" }', "fragments = {}")
    spec = read_spec(places.parts_dir / PART, places.fragments_dir)
    assert spec.fragment_label == "" and spec.instruction == (places.parts_dir / PART / "prompt.md").read_text(encoding="utf-8")


# --- 断片の版の固定 ---


def test_a_newer_fragment_version_does_not_change_a_part_that_uses_v1(places: PartPlaces):
    before = read_spec(places.parts_dir / PART, places.fragments_dir)
    assert (places.fragments_dir / "sample_rule" / "v2.md").is_file()  # v2 はもうある
    (places.fragments_dir / "sample_rule" / "v3.md").write_text("さらに新しい版\n", encoding="utf-8")
    after = read_spec(places.parts_dir / PART, places.fragments_dir)
    assert after.instruction == before.instruction and after.prompt_sha256 == before.prompt_sha256
    assert "改" not in after.instruction  # v2 の文は入らない
    edit(toml_path(places), '"v1"', '"v2"')  # 使う版を替えたときだけ変わる
    assert read_spec(places.parts_dir / PART, places.fragments_dir).instruction != before.instruction


# --- part.toml の誤り ---


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('model = "fast"', 'model = "fast"\nextra = 1', "知らない項目"),
        ('name = "echo_summary"', 'name = "other"', "フォルダの名前"),
        ('name = "echo_summary"', 'name = "Echo-Summary"', "英小文字"),
        ('model = "fast"', 'model = "huge"', "model"),
        ("version = 1", 'version = "1"', "version"),
        ("version = 1", "version = true", "version"),
        ("version = 1", "version = 0", "version"),
        ("version = 1", "version = 1.5", "version"),
        ('input = "EchoInput"', 'input = "1bad"', "input"),
        ('fragments = { sample_rule = "v1" }', 'fragments = { sample_rule = "v9" }', "断片のファイルがありません"),
        ('fragments = { sample_rule = "v1" }', 'fragments = { sample_rule = "latest" }', "v1・v2 の形"),
        ('fragments = { sample_rule = "v1" }', 'fragments = { sample_rule = 1 }', "v1・v2 の形"),
        ('fragments = { sample_rule = "v1" }', 'fragments = "sample_rule"', "fragments"),
        ('fragments = { sample_rule = "v1" }', 'fragments = { missing_rule = "v1" }', "断片のファイルがありません"),
        ('fragments = { sample_rule = "v1" }', 'fragments = { "Bad-Name" = "v1" }', "断片の名前"),
        ('name = "echo_summary"\n', "", "name がありません"),
        ('model = "fast"\n', "", "model がありません"),
    ],
)
def test_part_toml_errors(places: PartPlaces, old: str, new: str, message: str):
    edit(toml_path(places), old, new)
    with pytest.raises(PartError, match=message):
        read_spec(places.parts_dir / PART, places.fragments_dir)


def test_a_part_toml_that_is_not_toml_is_an_error(places: PartPlaces):
    toml_path(places).write_text("name = \n[[", encoding="utf-8")
    with pytest.raises(PartError, match="TOML"):
        read_spec(places.parts_dir / PART, places.fragments_dir)


def test_a_missing_prompt_md_is_an_error(places: PartPlaces):
    (places.parts_dir / PART / "prompt.md").unlink()
    with pytest.raises(PartError, match="prompt.md"):
        read_spec(places.parts_dir / PART, places.fragments_dir)


# --- part.py の読み込み ---


def test_the_sample_part_loads():
    part = load_part_by_name(fixture_places(), PART)
    assert part.name == PART and part.input_model.__name__ == "EchoInput" and part.output_model.__name__ == "EchoOutput"
    assert callable(part.run) and part.cases_dir.name == "cases"


def test_a_type_name_that_does_not_exist_is_an_error(places: PartPlaces):
    edit(toml_path(places), 'output = "EchoOutput"', 'output = "NoSuchType"')
    with pytest.raises(PartError, match="NoSuchType"):
        load_part_by_name(places, PART)


def test_a_name_that_is_not_a_pydantic_type_is_an_error(places: PartPlaces):
    edit(toml_path(places), 'output = "EchoOutput"', 'output = "run"')
    with pytest.raises(PartError, match="pydantic"):
        load_part_by_name(places, PART)


def test_a_part_without_the_run_function_is_an_error(places: PartPlaces):
    edit(places.parts_dir / PART / "part.py", "def run(", "def other(")
    with pytest.raises(PartError, match="run"):
        load_part_by_name(places, PART)


def test_a_part_py_that_cannot_be_imported_is_an_error(places: PartPlaces):
    (places.parts_dir / PART / "part.py").write_text("raise RuntimeError('壊れた部品')\n", encoding="utf-8")
    with pytest.raises(PartError, match="読み込めません"):
        load_part_by_name(places, PART)


@pytest.mark.parametrize("missing", ["part.py", "cases"])
def test_a_part_without_a_required_item_is_an_error(places: PartPlaces, missing: str):
    target = places.parts_dir / PART / missing
    if target.is_dir():
        for child in target.iterdir():
            child.unlink()
        target.rmdir()
    else:
        target.unlink()
    with pytest.raises(PartError, match=missing):
        load_part(places.parts_dir / PART, places.fragments_dir)


def test_two_copies_of_a_part_do_not_mix(tmp_path: Path):
    """同じ名前の部品を別の場所から読んでも、混ざらない（部品ごとに別の名前で読み込む）。"""
    one, two = copy_places(tmp_path / "one"), copy_places(tmp_path / "two")
    edit(two.parts_dir / PART / "part.py", "summary: str\n    evidence", "summary: str\n    evidence_two")
    assert "evidence" in load_part_by_name(one, PART).output_model.model_fields
    assert "evidence_two" in load_part_by_name(two, PART).output_model.model_fields


# --- 探す・名前の確かめ ---


@pytest.mark.parametrize("name", ["../etc", "Echo", "echo-summary", "", "a/b", "echo summary", ".."])
def test_a_bad_part_name_is_refused_before_touching_the_path(name: str):
    with pytest.raises(PartError, match="英小文字"):
        find_part_folder(fixture_places(), name)


def test_an_unknown_part_name_is_not_found():
    with pytest.raises(PartError, match="見つかりません"):
        find_part_folder(fixture_places(), "no_such_part")


def test_discover_lists_parts_and_reports_the_unreadable_one(places: PartPlaces):
    broken = places.parts_dir / "broken_part"
    broken.mkdir()
    (broken / "part.toml").write_text('name = "broken_part"\n', encoding="utf-8")
    entries = discover_parts(places)
    assert [e.name for e in entries] == ["broken_part", PART]
    assert entries[0].part is None and "がありません" in (entries[0].error or "")
    assert entries[1].part is not None and entries[1].error is None


def test_a_folder_without_part_toml_is_not_a_part(places: PartPlaces):
    (places.parts_dir / "just_a_folder").mkdir()
    assert [p.name for p in part_folders(places.parts_dir)] == [PART]


# --- 製品の部品のフォルダ ---


def test_every_product_part_folder_holds_only_the_four_items():
    for folder in part_folders(PRODUCT_PARTS_DIR):
        assert unexpected_items(folder) == [], folder.name


def test_unexpected_items_are_found_except_pycache(places: PartPlaces):
    folder = places.parts_dir / PART
    assert unexpected_items(folder) == []
    (folder / "__pycache__").mkdir()
    assert unexpected_items(folder) == []
    (folder / "test_part.py").write_text("", encoding="utf-8")
    (folder / "notes.txt").write_text("", encoding="utf-8")
    assert unexpected_items(folder) == ["notes.txt", "test_part.py"]
