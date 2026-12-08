"""AI の欄の使い方の質問（REQ-99。``flows/usage_guide.py``）：guide の場所・節の分け方・節の選び方（上限・当たらないとき）。LLM は呼ばない（部品を呼ぶ所は ``tests/gui/test_app_usage_req99.py``）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandpilot.flows import usage_guide as guide
from commandpilot.flows.usage_guide import Section

REPO_GUIDE = Path(__file__).resolve().parents[2] / "guide" / "ja"

SAMPLE = """# 題1

はじめの文

## 見出しA

Aの本文
二行目

### 小見出しA1

A1の本文

**太字の小見出し**
太字の下の本文

## 見出しB

```
# コードの中の見出しは分けない
**これも分けない**
```
Bの本文

## 空の見出し

## 見出しC
Cの本文
"""


# --- guide の場所 ---


def test_the_package_guide_comes_first_and_the_repository_guide_second():
    dirs = guide.guide_dirs()
    assert dirs[0] == guide.package_guide_dir() and dirs[1] == guide.repository_guide_dir()
    assert dirs[0].parts[-3:] == ("commandpilot", "guide", "ja") and dirs[1].parts[-2:] == ("guide", "ja")
    assert dirs[1].resolve() == REPO_GUIDE.resolve()  # ソースから動かすときは、リポジトリの guide/ja


def test_the_first_folder_with_markdown_files_is_used(tmp_path: Path):
    empty, package, repo = tmp_path / "empty", tmp_path / "package", tmp_path / "repo"
    for folder in (empty, package, repo):
        folder.mkdir()
    (package / "a.md").write_text("# a\n本文", encoding="utf-8")
    (repo / "b.md").write_text("# b\n本文", encoding="utf-8")
    assert guide.find_guide_dir([tmp_path / "none", empty, package, repo]) == package  # 無い・空のフォルダは飛ばす（パッケージの中が先）
    assert guide.find_guide_dir([tmp_path / "none", empty, repo]) == repo  # パッケージの中に無ければ、リポジトリ
    assert guide.find_guide_dir([tmp_path / "none", empty]) is None  # どちらも無い
    assert guide.find_guide_dir([]) is None


def test_the_real_guide_is_found_from_the_source_tree():
    folder = guide.find_guide_dir()
    assert folder is not None and (folder / "basics.md").is_file()


# --- 節に分ける ---


def test_headings_and_bold_only_lines_split_the_sections_with_the_path_as_the_title():
    sections = guide.split_sections("x.md", SAMPLE)
    titles = [section.title for section in sections]
    assert titles == [
        "x.md ＞ 題1",
        "x.md ＞ 題1 ＞ 見出しA",
        "x.md ＞ 題1 ＞ 見出しA ＞ 小見出しA1",
        "x.md ＞ 題1 ＞ 見出しA ＞ 小見出しA1 ＞ 太字の小見出し",
        "x.md ＞ 題1 ＞ 見出しB",
        "x.md ＞ 題1 ＞ 見出しC",
    ]
    bodies = {section.title.rsplit(" ＞ ", 1)[-1]: section.body for section in sections}
    assert bodies["題1"] == "はじめの文" and bodies["見出しA"] == "Aの本文\n二行目" and bodies["太字の小見出し"] == "太字の下の本文"
    assert all(section.file == "x.md" for section in sections)


def test_the_code_fence_is_not_split_and_an_empty_section_is_not_made():
    sections = guide.split_sections("x.md", SAMPLE)
    section_b = next(section for section in sections if section.title.endswith("見出しB"))
    assert "# コードの中の見出しは分けない" in section_b.body and "**これも分けない**" in section_b.body and "Bの本文" in section_b.body
    assert not any(section.title.endswith("空の見出し") for section in sections)


def test_a_bold_phrase_inside_a_sentence_is_not_a_split():
    sections = guide.split_sections("x.md", "## 見出し\n\nこの文の **一部だけ** が太字です\n")
    assert len(sections) == 1 and sections[0].title == "x.md ＞ 見出し" and "一部だけ" in sections[0].body


def test_a_bold_line_resets_at_the_next_heading():
    sections = guide.split_sections("x.md", "## 見出し1\n**太字**\n本文1\n## 見出し2\n本文2\n")
    assert [section.title for section in sections] == ["x.md ＞ 見出し1 ＞ 太字", "x.md ＞ 見出し2"]


def test_the_real_guide_files_split_and_the_new_facts_are_in_their_own_sections():
    sections = guide.load_sections(REPO_GUIDE)
    assert {section.file for section in sections} == {"basics.md", "cli.md", "settings.md"}
    assert all(section.body.strip() for section in sections)
    titles = [section.title for section in sections]
    assert any("端末ログ ＞ 保存先" in title for title in titles) and any("{{host}}" in title for title in titles)


# --- 節を選ぶ ---


@pytest.mark.parametrize("question, expected", [
    ("ログはどこに保存される？", ("ログ", "保存")),
    ("登録コマンドの {{host}} って何？", ("登録", "コマンド", "{{host}}")),
    ("SSH の timeout は？", ("ssh", "timeout")),
    ("端末設定の変え方", ("端末設定", "端末", "末設", "設定")),
    ("あいうえお？", ()),
])
def test_the_words_of_the_question(question: str, expected: tuple[str, ...]):
    assert guide.question_words(question) == expected


def test_the_words_are_in_one_form_and_without_repeats():
    assert guide.question_words("ＳＳＨ ssh SSH") == ("ssh",)


def test_the_two_example_questions_pick_the_sections_that_answer_them():
    sections = guide.load_sections(REPO_GUIDE)
    where = guide.select_sections("ログはどこに保存される？", sections)
    assert where and "端末ログ ＞ 保存先" in where[0].title and "logs" in where[0].body
    host = guide.select_sections("登録コマンドの {{host}} って何？", sections)
    assert host and "{{host}}" in host[0].title and "ホスト" in host[0].body
    assert len(where) <= guide.MAX_SECTIONS and len(host) <= guide.MAX_SECTIONS


def test_a_title_hit_counts_three_times_a_body_hit_once():
    title_hit = Section("a.md", "a.md ＞ ログの保存", "本文")
    body_hit = Section("a.md", "a.md ＞ そのほか", "ログと保存の話")
    words = ("ログ", "保存")
    assert guide.score(words, title_hit) == 6 and guide.score(words, body_hit) == 2
    chosen = guide.select_sections("ログの保存", [body_hit, title_hit])
    assert [section.title for section in chosen] == [title_hit.title, body_hit.title]


def test_a_section_without_a_hit_is_not_chosen_and_nothing_hits_nothing():
    sections = [Section("a.md", "a.md ＞ 表示", "文字の大きさ")]
    assert guide.select_sections("ログはどこ", sections) == ()
    assert guide.select_sections("あいうえお", sections) == ()  # 取り出せる言葉が無い
    assert guide.select_sections("ログ", []) == ()


def test_at_most_four_sections_are_chosen_and_the_order_of_equal_scores_is_the_original_order():
    sections = [Section("a.md", f"a.md ＞ ログ{index}", "本文") for index in range(7)]
    chosen = guide.select_sections("ログ", sections)
    assert len(chosen) == guide.MAX_SECTIONS == 4
    assert [section.title for section in chosen] == [f"a.md ＞ ログ{index}" for index in range(4)]


def test_one_section_is_cut_at_6000_chars_and_the_total_at_12000_chars():
    assert (guide.MAX_SECTION_CHARS, guide.MAX_TOTAL_CHARS) == (6000, 12000)
    big = [Section("a.md", f"a.md ＞ ログ{index}", "あ" * 20_000) for index in range(4)]
    chosen = guide.select_sections("ログ", big)
    assert [len(section.body) for section in chosen] == [6000, 6000]  # 合計 12,000 文字で止まる（3つ目は入らない）
    mixed = [Section("a.md", "a.md ＞ ログ1", "い" * 7000), Section("a.md", "a.md ＞ ログ2", "う" * 4000), Section("a.md", "a.md ＞ ログ3", "え" * 4000)]
    assert [len(section.body) for section in guide.select_sections("ログ", mixed)] == [6000, 4000, 2000]  # 最後の節は、残りの文字数で切る
    assert sum(len(section.body) for section in guide.select_sections("ログ", big)) <= guide.MAX_TOTAL_CHARS


def test_the_chosen_sections_keep_the_title_and_the_file_and_do_not_change_the_originals():
    original = Section("a.md", "a.md ＞ ログ", "あ" * 7000)
    chosen = guide.select_sections("ログ", [original])
    assert chosen[0].title == original.title and chosen[0].file == "a.md" and len(original.body) == 7000


def test_the_answer_text_is_cleaned_and_cut():
    assert guide.clean_answer("  一行目\r\n二行目\r三行目  ") == "一行目\n二行目\n三行目"
    cut = guide.clean_answer("あ" * 2000)
    assert len(cut) == guide.MAX_ANSWER_CHARS + 1 and cut.endswith("…")
