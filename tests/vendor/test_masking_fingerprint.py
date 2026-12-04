"""伏せる表の指紋と、写しが写し元と同じことを確かめる（持ち主の約束を守っている印。REQ-03、ADR-0003）。

伏せる表の持ち主は DriftPilot。CommandPilot では表も判定のコードも直さない。直すと指紋が変わり、このテストが落ちる。
"""

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

from commandpilot.safety.masking import MaskingFingerprint, masking_fingerprint
from commandpilot.safety.masking import mask_patterns as ours_patterns

ROOT = Path(__file__).resolve().parents[2]
SOURCE_SRC = ROOT / "third_party_src" / "driftpilot-7921456" / "src"
SOURCE_DIR = SOURCE_SRC / "driftpilot" / "llm_analyzer"
SOURCE_FOLD = SOURCE_SRC / "driftpilot" / "coverage_report" / "fold.py"
DEST = ROOT / "src" / "commandpilot" / "safety" / "masking"

# 写し元（DriftPilot 7921456）の指紋。表を写し直すときは、持ち主の値に合わせてここも直す
OWNER_DIGEST = "3bc1c0537251faaa"
OWNER_COUNT = 175

_PROBE = """
import json, sys
sys.path.insert(0, sys.argv[1])
from driftpilot.llm_analyzer import mask_patterns as m
fp = m.masking_fingerprint()
print(json.dumps({
    "digest": fp.digest,
    "count": fp.count,
    "secret_words": list(m.SECRET_WORDS),
    "pattern_ids": [p.id for p in m.MASK_PATTERNS],
    "gate_heads": [h[0] for h in m.GATE_HEADS],
}))
"""


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_the_copied_table_has_the_fingerprint_of_the_owner():
    fingerprint = masking_fingerprint()
    assert fingerprint == MaskingFingerprint(OWNER_DIGEST, OWNER_COUNT)
    assert re.fullmatch(r"[0-9a-f]{16}", fingerprint.digest)


def test_the_fingerprint_is_the_same_as_the_one_computed_from_the_source_copy():
    """別のプロセスで third_party_src の写し元から計算する。-I -B で、写し元のフォルダにキャッシュを書かない。"""
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", _PROBE, str(SOURCE_SRC)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    source = json.loads(done.stdout)
    assert (source["digest"], source["count"]) == (masking_fingerprint().digest, masking_fingerprint().count)
    assert source["secret_words"] == list(ours_patterns.SECRET_WORDS)
    assert source["pattern_ids"] == [p.id for p in ours_patterns.MASK_PATTERNS]
    assert source["gate_heads"] == [h[0] for h in ours_patterns.GATE_HEADS]
    assert not list(SOURCE_SRC.rglob("__pycache__"))  # 写し元に何も書かなかった


def test_masking_py_differs_from_the_source_only_by_the_two_imports():
    theirs = _read(SOURCE_DIR / "masking.py")
    expected = theirs.replace(
        "from driftpilot.coverage_report.fold import fold_word",
        "from commandpilot.safety.masking.fold import fold_word",
    ).replace(
        "from driftpilot.llm_analyzer.mask_patterns import (",
        "from commandpilot.safety.masking.mask_patterns import (",
    )
    assert expected != theirs
    assert _read(DEST / "masking.py") == expected


def test_mask_patterns_py_differs_from_the_source_only_by_the_language_choice():
    """i18n の import と、英語の表・言語で分ける3つの関数の中身と、secret_show_command の組のキーの段だけが違う。表・秘密語・形の一覧・指紋の計算は同じ。"""
    ours = _read(DEST / "mask_patterns.py")
    theirs = _read(SOURCE_DIR / "mask_patterns.py")
    assert "i18n" not in ours
    for gone in ("MASK_NOTES_EN", "_SOURCES_EN", "_EXAMPLE_MARK_EN", "_EXAMPLE_MARK_JA"):
        assert not re.search(rf"^{gone}\b", ours, re.MULTILINE), gone  # 表そのものは写していない（コメントの言及は構わない）
    assert "driftpilot" not in ours
    theirs = theirs.replace("from driftpilot import i18n\n\n", "", 1)
    # secret_show_command の組のキーの段（DriftPilot の segmentation を使う）は外した（vendor.toml）
    theirs = theirs.replace(
        "    from driftpilot.segmentation.pairing import command_key  # import の輪を作らないよう、使うときに読む\n\n"
        "    return _matches_secret_words(command_key(command))\n",
        "    # CommandPilot の直し：写し元はこのあと組のキー(DriftPilot の segmentation の command_key)でも照らす。\n"
        "    # CommandPilot はこの関数を使わず、command_key も写していないので、その段を外した(使うときは command_key を写して戻す)\n"
        "    return None\n",
        1,
    )
    # 前半（英語の表の前まで）と、後半（_ID の定義から最後まで）は同じ
    cut_start = theirs.index("# --- 利用者に見える説明の英語の版")
    cut_end = theirs.index("_ID = re.compile")
    assert ours.startswith(theirs[:cut_start])
    assert ours.endswith(theirs[cut_end:])
    middle = ours[len(theirs[:cut_start]) : len(ours) - len(theirs[cut_end:])]
    assert "def shown_note" in middle and "def shown_source" in middle and "def shown_example" in middle
    assert "return p.note" in middle and "return p.source" in middle and "return p.example" in middle


def test_fold_word_is_the_same_as_the_source():
    """fold.py は fold_word とそれが使う正規表現だけを写している。本文は写し元と同じ。"""
    ours_text, theirs_text = _read(DEST / "fold.py"), _read(SOURCE_FOLD)
    ours_tree, theirs_tree = ast.parse(ours_text), ast.parse(theirs_text)

    def function(tree: ast.Module, text: str, name: str) -> str:
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
        return ast.get_source_segment(text, node) or ""

    def regexes(tree: ast.Module, text: str) -> dict[str, str]:
        return {
            n.targets[0].id: ast.get_source_segment(text, n) or ""
            for n in tree.body
            if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id.startswith("_")
        }

    assert function(ours_tree, ours_text, "fold_word") == function(theirs_tree, theirs_text, "fold_word")
    assert regexes(ours_tree, ours_text) == regexes(theirs_tree, theirs_text)
    defined = {n.name for n in ours_tree.body if isinstance(n, ast.FunctionDef)}
    assert defined == {"fold_word"}  # fold_line・scope_label は写さない
    assert "FOLD_VERSION" not in ours_text.replace("FOLD_VERSION は写さない", "")


def test_the_copied_files_have_no_name_of_the_other_side():
    for name in ("masking.py", "mask_patterns.py", "fold.py"):
        assert "driftpilot" not in _read(DEST / name).replace("DriftPilot", ""), name
    for path in (SOURCE_DIR / "masking.py", SOURCE_DIR / "mask_patterns.py", SOURCE_FOLD):
        assert "commandpilot" not in _read(path), path.name
