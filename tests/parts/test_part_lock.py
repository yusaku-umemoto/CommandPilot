"""版の上げ忘れを見つける（versions.lock。ADR-0020 決定2）。

わざと指示文・断片を変えて、それぞれの理由で落ちる（問題が見つかる）ことを確かめる。書き換えるのは一時フォルダへ写した見本だけ。
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from commandpilot.parts import lock as lock_mod
from commandpilot.parts.lock import (
    KIND_FRAGMENT_CHANGED,
    KIND_FRAGMENT_UNRECORDED,
    KIND_PART_MISSING,
    KIND_PROMPT_CHANGED,
    LockData,
    check_lock,
    read_lock,
    render_lock,
    update_lock,
)
from commandpilot.parts.spec import PartPlaces, read_spec
from tests.parts.helpers import PART, copy_places, fixture_places


def kinds(places: PartPlaces) -> set[str]:
    return {problem.kind for problem in check_lock(places)}


@pytest.fixture
def places(tmp_path: Path) -> PartPlaces:
    return copy_places(tmp_path)


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


# --- 今のファイルとロックが合っている ---


def test_the_product_lock_matches_the_product_parts():
    assert check_lock(PartPlaces()) == []


def test_the_fixture_lock_matches_the_fixture_parts():
    assert check_lock(fixture_places()) == []


def test_a_copy_of_the_fixtures_matches_too(places: PartPlaces):
    assert check_lock(places) == []


# --- わざと変えると落ちる ---


def test_changing_prompt_md_without_raising_the_version_is_found(places: PartPlaces):
    edit(places.parts_dir / PART / "prompt.md", "1文で要約", "2文で要約")
    problems = check_lock(places)
    assert [p.kind for p in problems] == [KIND_PROMPT_CHANGED]
    assert "部品の版" in problems[0].message and "上げてください" in problems[0].message
    assert PART in problems[0].subject


def test_rewriting_a_recorded_fragment_version_is_found_with_its_own_reason(places: PartPlaces):
    edit(places.fragments_dir / "sample_rule" / "v1.md", "足さないでください", "足してもかまいません")
    problems = check_lock(places)
    assert KIND_FRAGMENT_CHANGED in {p.kind for p in problems}
    changed = next(p for p in problems if p.kind == KIND_FRAGMENT_CHANGED)
    assert "新しい版のファイルを作ってください" in changed.message and "v1" in changed.subject
    assert KIND_PROMPT_CHANGED in {p.kind for p in problems}  # 使う部品の指示文も変わっている


def test_rewriting_an_unused_recorded_fragment_version_is_also_found(places: PartPlaces):
    """v2 は使われていなくても、できた版の断片は書き換えられない。"""
    edit(places.fragments_dir / "sample_rule" / "v2.md", "一字も変えずに", "少し変えて")
    assert kinds(places) == {KIND_FRAGMENT_CHANGED}


def test_deleting_a_recorded_fragment_version_is_found(places: PartPlaces):
    (places.fragments_dir / "sample_rule" / "v2.md").unlink()
    problems = check_lock(places)
    assert [p.kind for p in problems] == [KIND_FRAGMENT_CHANGED]
    assert "消えました" in problems[0].message


def test_switching_the_fragment_version_without_raising_the_part_version_is_found(places: PartPlaces):
    edit(places.parts_dir / PART / "part.toml", 'sample_rule = "v1"', 'sample_rule = "v2"')
    problems = check_lock(places)
    assert [p.kind for p in problems] == [KIND_PROMPT_CHANGED]


def test_a_part_version_missing_from_the_lock_is_found(places: PartPlaces):
    edit(places.parts_dir / PART / "part.toml", "version = 1", "version = 2")
    problems = check_lock(places)
    assert [p.kind for p in problems] == [KIND_PART_MISSING]
    assert "lock を更新してください" in problems[0].message


def test_a_fragment_file_missing_from_the_lock_is_found(places: PartPlaces):
    (places.fragments_dir / "sample_rule" / "v3.md").write_text("新しい版\n", encoding="utf-8")
    problems = check_lock(places)
    assert [p.kind for p in problems] == [KIND_FRAGMENT_UNRECORDED]
    assert "lock を更新してください" in problems[0].message


def test_a_broken_lock_file_is_reported(places: PartPlaces):
    places.lock_file.write_text("[parts\n", encoding="utf-8")
    assert kinds(places) == {lock_mod.KIND_LOCK_BROKEN}


# --- 版を上げて更新すると通る。版が同じでハッシュが違うと更新は断られる ---


def test_raising_the_version_and_updating_makes_it_pass_and_keeps_the_old_record(places: PartPlaces):
    edit(places.parts_dir / PART / "prompt.md", "1文で要約", "2文で要約")
    edit(places.parts_dir / PART / "part.toml", "version = 1", "version = 2")
    assert kinds(places) == {KIND_PART_MISSING}
    result = update_lock(places)
    assert result.written and result.refused == () and result.added == (f"部品 {PART} 版 2",)
    assert check_lock(places) == []
    lock = read_lock(places.lock_file)
    assert set(lock.parts[PART]) == {1, 2}  # 古い版の記録は消さない
    assert lock.parts[PART][1][0] != lock.parts[PART][2][0]


def test_updating_a_new_fragment_version_adds_only_that(places: PartPlaces):
    (places.fragments_dir / "sample_rule" / "v3.md").write_text("新しい版\n", encoding="utf-8")
    result = update_lock(places)
    assert result.added == ("断片 sample_rule v3",) and check_lock(places) == []


def test_update_refuses_when_the_hash_differs_but_the_version_is_the_same(places: PartPlaces):
    edit(places.parts_dir / PART / "prompt.md", "1文で要約", "2文で要約")
    before = places.lock_file.read_text(encoding="utf-8")
    result = update_lock(places)
    assert not result.written and [p.kind for p in result.refused] == [KIND_PROMPT_CHANGED]
    assert "上げてください" in result.refused[0].message
    assert places.lock_file.read_text(encoding="utf-8") == before  # 何も書かない


def test_update_refuses_when_a_recorded_fragment_was_rewritten(places: PartPlaces):
    edit(places.fragments_dir / "sample_rule" / "v2.md", "一字も変えずに", "少し変えて")
    before = places.lock_file.read_text(encoding="utf-8")
    result = update_lock(places)
    assert not result.written and KIND_FRAGMENT_CHANGED in {p.kind for p in result.refused}
    assert places.lock_file.read_text(encoding="utf-8") == before


def test_update_with_nothing_new_writes_nothing(places: PartPlaces):
    before = places.lock_file.read_text(encoding="utf-8")
    result = update_lock(places)
    assert not result.written and result.added == () and result.refused == ()
    assert places.lock_file.read_text(encoding="utf-8") == before


# --- 改行・書き出し・開発用のコマンド ---


def test_crlf_files_give_the_same_hash(places: PartPlaces):
    before = read_spec(places.parts_dir / PART, places.fragments_dir).prompt_sha256
    for path in (places.parts_dir / PART / "prompt.md", places.fragments_dir / "sample_rule" / "v1.md"):
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    after = read_spec(places.parts_dir / PART, places.fragments_dir).prompt_sha256
    assert after == before and check_lock(places) == []


def test_render_and_read_round_trip():
    lock = LockData(
        {"a": {1: ("h1", {}), 2: ("h2", {"x": "v1", "y": "v2"})}, "b": {1: ("h3", {"x": "v1"})}},
        {"x": {"v1": "f1", "v2": "f2", "v10": "f10"}, "y": {"v2": "f3"}},
    )
    text = render_lock(lock)
    assert tomllib.loads(text)["fragments"]["x"]["v10"] == "f10"  # 書き出した文字を TOML として読み直せる
    assert text.index("v2 =") < text.index("v10 =")  # 版は数の順
    assert render_lock(lock) == text  # 同じ中身なら同じ文字


def test_the_dev_module_check_and_update(places: PartPlaces, capsys):
    args = ["--parts-dir", str(places.parts_dir), "--fragments-dir", str(places.fragments_dir), "--lock-file", str(places.lock_file)]
    assert lock_mod.main(["check", *args]) == 0
    edit(places.parts_dir / PART / "prompt.md", "1文で要約", "2文で要約")
    assert lock_mod.main(["check", *args]) == 1
    assert "上げてください" in capsys.readouterr().err
    assert lock_mod.main(["update", *args]) == 1  # 版が同じなので断る
    edit(places.parts_dir / PART / "part.toml", "version = 1", "version = 2")
    assert lock_mod.main(["update", *args]) == 0
    assert lock_mod.main(["check", *args]) == 0
