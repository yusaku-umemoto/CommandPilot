"""REQ-82：利用者に見える文に、「窓」「読み取りコマンド」「読み取り」「読み取り専用」が残っていないこと（静的な試験）。

見るのは文字列だけ（コメントと docstring は見ない）。取り出しは ``test_static_req64.py`` の関数を使う。

- 「窓」：CLI（``cli/*.py``）の文字列。OS のウィンドウそのものなら「ウィンドウ」、ダイアログ・設定なら「画面」にする（画面側は REQ-64 の試験も見張っている）
- 「読み取り」：画面の HTML・JS と、``src/commandpilot`` の Python の文字列、規則のファイルの ``note``。「参照系」に揃える
- 「読み取り専用」：どこにも出ない（「参照」の言い方にする）

当たっても正当な文は ``ALLOWED_READING`` / ``ALLOWED_WINDOW`` に理由を付けて外す。
LLM へ送る文・別の意味の「読み取り」（ファイルを読む・出力の解析）は、理由を書いてここに入れる。
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.gui.test_static_req64 import STATIC, SRC, html_text, js_strings, python_strings

WINDOW = "窓"
READING = "読み取り"
READ_ONLY = "読み取り専用"

# 部品の指示文・断片（LLM へ送る文。変えると版を上げ直す決まり）は、Python の検査の対象から外す
EXCLUDED_PREFIXES = ("parts/", "fragments/")

# 当たっても正当な「読み取り」：(ファイル, 文の一部) → 理由
ALLOWED_READING: dict[tuple[str, str], str] = {
    ("flows/llm_notice_texts.py", ""): "LLM へ送る文の固定した写し（実験室で測ってから直す決まり。tests/fixtures/req64/llm_notice_texts.json と1字も違わない）",
    ("flows/investigate.py", "読み取りのコマンドを挙げてください"): "次の一手の LLM への知らせ（LLM へ送る文。部品の指示文の版を上げ直す決まりに合わせて今回は変えない）",
    ("flows/attachments/texts.py", "読み取りの途中で想定外の失敗がありました"): "ファイルを読む（資料の添付）意味の「読み取り」。分類の名前ではない",
    ("flows/attachments/texts.py", "読み取りで注意があります"): "ファイルを読む（資料の添付）意味の「読み取り」。分類の名前ではない",
    ("flows/logs_investigate.py", "出力の読み取り"): "機器の出力を解析する意味の「読み取り」。分類の名前ではない",
    ("flows/logs_investigate.py", "読み取りに失敗したため飛ばしました"): "出力を解析する意味の「読み取り」。分類の名前ではない",
}

# 当たっても正当な「窓」：(ファイル, 文の一部) → 理由
ALLOWED_WINDOW: dict[tuple[str, str], str] = {
    ("settings/devices/table.py", "窓の大きさを知らせない"): "LEGACY_LABELS：古い取り込みの CSV の見出しを別名として読み続けるために残す（画面には出ない）",
}


def _is_allowed(allowed: dict[tuple[str, str], str], file: str, text: str) -> bool:
    return any(path == file and part in text for (path, part) in allowed)


def _hits(word: str, file: str, strings: list[str], allowed: dict[tuple[str, str], str]) -> list[str]:
    found = []
    for text in strings:
        index = text.find(word)
        if index < 0 or _is_allowed(allowed, file, text):
            continue
        found.append(f"{file}: 「{word}」 … {text[max(0, index - 20): index + len(word) + 20]!r}")
    return found


def _py_files() -> list[str]:
    return [str(p.relative_to(SRC)) for p in sorted(SRC.rglob("*.py"))]


def yaml_strings(path: Path) -> list[str]:
    """規則のファイルの中の文字列の値（# のコメントは YAML として読まれないので入らない）。"""
    found: list[str] = []

    def walk(node) -> None:
        if isinstance(node, str):
            found.append(node)
        elif isinstance(node, dict):
            for key, value in node.items():
                walk(key)
                walk(value)
        elif isinstance(node, (list, tuple)):
            for item in node:
                walk(item)

    walk(yaml.safe_load(path.read_text("utf-8")))
    return found


# ---- 取り出し関数そのものの確かめ ----


def test_the_python_string_reader_skips_docstrings_and_comments():
    source = '"""窓の docstring"""\n\n# 窓のコメント\n\n\ndef f():\n    """読み取りの docstring"""\n    return "文字列の読み取り"\n'
    import ast
    import tempfile

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "sample.py"
        path.write_text(source, "utf-8")
        assert python_strings(path) == ["文字列の読み取り"]
        assert ast.parse(source)  # 取り出しの前提：文法として読める


def test_the_yaml_reader_reads_values_but_not_comments(tmp_path):
    path = tmp_path / "rules.yaml"
    path.write_text("# 読み取りのコメント\nread:\n  - {command: ls, note: \"参照系の説明\"}\n", "utf-8")
    assert yaml_strings(path) == ["read", "command", "ls", "note", "参照系の説明"]


def test_the_hit_finder_honors_the_allowed_list_and_reports_the_rest():
    allowed = {("a.py", "窓の大きさ"): "理由"}
    assert _hits(WINDOW, "a.py", ["窓の大きさを知らせない"], allowed) == []
    assert len(_hits(WINDOW, "a.py", ["設定の窓で直す"], allowed)) == 1
    assert len(_hits(WINDOW, "b.py", ["窓の大きさを知らせない"], allowed)) == 1


def test_the_allowed_lists_have_a_reason_for_each_entry():
    assert all(reason.strip() for reason in ALLOWED_READING.values())
    assert all(reason.strip() for reason in ALLOWED_WINDOW.values())


def test_every_allowed_entry_still_matches_a_real_string():
    """直したあとに残った古い例外は消す（例外の一覧が増え続けないように）。"""
    for allowed, word in ((ALLOWED_READING, READING), (ALLOWED_WINDOW, WINDOW)):
        for file, part in allowed:
            strings = python_strings(SRC / file)
            assert any(word in text and part in text for text in strings), (file, part)


# ---- 件11：「窓」 ----


@pytest.mark.parametrize("file", [name for name in _py_files() if name.startswith("cli/")])
def test_the_cli_strings_have_no_window_word(file: str):
    hits = _hits(WINDOW, file, python_strings(SRC / file), ALLOWED_WINDOW)
    assert not hits, "\n".join(hits[:50])


@pytest.mark.parametrize("file", [name for name in _py_files() if not name.startswith(EXCLUDED_PREFIXES)])
def test_the_python_strings_have_no_window_word(file: str):
    hits = _hits(WINDOW, file, python_strings(SRC / file), ALLOWED_WINDOW)
    assert not hits, "\n".join(hits[:50])


def test_the_html_and_js_have_no_window_word():
    hits = _hits(WINDOW, "gui/static/index.html", [html_text()], {})
    hits += _hits(WINDOW, "gui/static/terminal.js", js_strings((STATIC / "terminal.js").read_text("utf-8")), {})
    assert not hits, "\n".join(hits[:50])


# ---- 件12：「読み取り」 ----


@pytest.mark.parametrize("file", [name for name in _py_files() if not name.startswith(EXCLUDED_PREFIXES)])
def test_the_python_strings_have_no_reading_word(file: str):
    hits = _hits(READING, file, python_strings(SRC / file), ALLOWED_READING)
    assert not hits, "\n".join(hits[:50])


def test_the_html_and_js_have_no_reading_word():
    hits = _hits(READING, "gui/static/index.html", [html_text()], {})
    hits += _hits(READING, "gui/static/terminal.js", js_strings((STATIC / "terminal.js").read_text("utf-8")), {})
    assert not hits, "\n".join(hits[:50])


@pytest.mark.parametrize("path", sorted((SRC / "safety" / "rules").glob("*.yaml")), ids=lambda p: p.name)
def test_the_rule_files_have_no_reading_word_in_their_values(path: Path):
    hits = _hits(READING, f"safety/rules/{path.name}", yaml_strings(path), {})
    assert not hits, "\n".join(hits[:50])


def test_the_classification_label_is_the_new_word():
    from commandpilot.safety.classify import CATEGORY_LABELS, MARK_LABELS, Category, Mark

    assert CATEGORY_LABELS[Category.READ] == "参照系"
    assert MARK_LABELS[Mark.HEAVY_READ] == "高負荷の参照系"
    assert Category.READ.value == "read"  # 内部の名前は変えない


# ---- 「読み取り専用」はどこにも出ない ----


def test_the_read_only_phrase_is_nowhere():
    hits: list[str] = []
    for file in _py_files():
        hits += _hits(READ_ONLY, file, python_strings(SRC / file), {})
    hits += _hits(READ_ONLY, "gui/static/index.html", [html_text()], {})
    hits += _hits(READ_ONLY, "gui/static/terminal.js", js_strings((STATIC / "terminal.js").read_text("utf-8")), {})
    for path in sorted((SRC / "safety" / "rules").glob("*.yaml")):
        hits += _hits(READ_ONLY, path.name, yaml_strings(path), {})
    assert not hits, "\n".join(hits[:50])
