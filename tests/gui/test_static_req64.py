"""REQ-64：GUI に出る日本語の文に、古い言葉（流す・印・鍵・指紋・資格情報・伏せ字・必ず承認・常に承認 など）が残っていないこと。

画面の文字列だけを調べる（コメントと docstring は見ない）。調べるのは、index.html（HTML のコメントを除く）、terminal.js（文字列の部分だけ）、
src/commandpilot の全部の Python のファイル（下の除くものを除く。画面に届く文は、gui だけでなく、端末・転送・認証情報・ゲートなどのモジュールにもある）。

調べない（今の言葉のまま残す）もの：
- ``flows/llm_notice_texts.py``：LLM に届く文の写し（実験室で測ってから直す。別の依頼）
- ``parts``・``fragments``：LLM への指示文
- ``flows/investigate.py``：LLM に渡す知らせを含む（画面の文は別のテストで確かめる）
- ``cli/``：CLI だけの文。``safety/masking``：マスキングで秘密を見つけるための語
- ``safety/gate/gate.py`` の「詳しく」の文：断るときの分は、LLM への知らせにそのまま入る
それでも当たる正当な文は、``ALLOWED`` に理由を付けて外す。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "commandpilot"
STATIC = SRC / "gui" / "static"

OLD_WORDS = re.compile(
    "|".join(
        [
            r"必ず承認|常に承認|ホスト鍵|指紋|伏せ字|合言葉|つなぎ直し|古いSSH|特権のパスワード",
            r"AI の番|送信の口|送れたか不明|画面の写し|見えない画面|覚え方|中身の見えない|手で書き換え",
            r"確かめ|窓|つな(?:ぐ|い|が)|知らせ|部品|利用者|保管庫|控え|字体|目印|聞く形|1手|次の一手|縛|読める量|承認の段階|計画を1回|流(?:す|し)|わからない",
            r"資格情報(?!マネージャー)",
            r"(?<!秘密)(?<!公開)鍵(?!導出|交換)",  # 鍵導出（KDF）・鍵交換は暗号の標準用語
            r"印：|の印|印（",
            r"AI 用のシェル|AI のシェル",
        ]
    )
)

# 調べる Python のファイル：src/commandpilot の全部から、次を除いたもの。
# - cli/：CLI だけの文（画面と共通の文は、共通のモジュールにある）
# - parts・fragments：LLM への指示文。flows/llm_notice_texts.py：LLM に届く文の写し
# - safety/masking：秘密を見つけるための語（古い言葉も探す対象）
# - flows/investigate.py：LLM に渡す知らせを含む（画面向けの文は別のテストで確かめる）
# - flows/part_tryout.py・logs_investigate.py・pilot_records.py・tools/open_device.py：CLI と pilot-call だけが使う（GUI のコードから読まれないことを、下のテストで確かめる）
EXCLUDED_PREFIXES = ("cli/", "parts/", "fragments/", "safety/masking", "flows/llm_notice_texts.py", "flows/investigate.py",
                     "flows/part_tryout.py", "flows/logs_investigate.py", "flows/pilot_records.py", "tools/open_device.py")
CHECKED_PY = tuple(
    str(p.relative_to(SRC))
    for p in sorted(SRC.rglob("*.py"))
    if not str(p.relative_to(SRC)).startswith(EXCLUDED_PREFIXES)
)

# 当たっても正当な文：(ファイル, 文の一部) → 理由。ここを増やすときは、理由に「なぜ古い言葉のままでよいか」を書く。
_COPIED = "ConvoyPilot の写し（vendor.toml・ADR-0003）。契約テストが文を固定している。画面には写しを直さず、出す側（terminal/connect_text.py の screen_text）で言い換える"
ALLOWED: dict[tuple[str, str], str] = {
    ("terminal/link/errors.py", "SSH のホスト鍵が記録"): _COPIED,
    ("terminal/link/hostkey.py", "記録したホスト鍵"): _COPIED + "（内部の例外。画面には ssh_open が別の文に置き換えて出す）",
    ("terminal/link/serial_device.py", "今つながっている変換器"): _COPIED,
    ("terminal/connect_text.py", "SSH のホスト鍵が記録"): "写しの文の言い換え表（COPIED_PHRASES）の、言い換える前の側。写しの文と一字違わず一致させる必要がある",
    ("terminal/connect_text.py", "今つながっている変換器"): "写しの文の言い換え表（COPIED_PHRASES）の、言い換える前の側",
    ("settings/credentials/errors.py", "資格情報"): "ConvoyPilot の写しで、写し元とバイト単位で同一に保つ決まり（tests/test_vendor_manifest.py）。画面には settings/credential_text.py の credential_text で言い換えて出す",
    ("settings/credential_text.py", "資格情報"): "写しの文の言い換え表（CREDENTIAL_PHRASES）の、言い換える前の側",
    ("settings/devices/table.py", "鍵ファイル"): "LEGACY_LABELS：古い取り込みの見出しを別名として読み続けるために残す（依頼書 やること 3）",
    ("settings/devices/table.py", "古いSSH"): "LEGACY_LABELS（同上）",
    ("settings/devices/table.py", "資格情報"): "LEGACY_LABELS（同上）",
    ("settings/devices/table.py", "窓の大きさを知らせない"): "LEGACY_LABELS（同上）",
    ("settings/devices/table.py", "目印を使わない"): "LEGACY_LABELS（同上）",
    ("settings/devices/ledger.py", "資格情報"): "UnisonPilot の台帳の見出しの別名（UnisonPilot の取り込みが受ける名前。依頼書 REQ-78）。古い名前でも読めるように残す（画面には出ない）",
    ("settings/devices/ledger.py", "古いSSH"): "UnisonPilot の台帳の見出しの別名（同上）",
    ("settings/devices/ledger.py", "鍵"): "パスワードらしい見出しの語を探すための語（REQ-100。SSH鍵・暗号鍵・公開鍵などの列の値を捨てる）。文の一覧を断る文には、一覧に書かれていた語として「鍵」が出る（利用者の文の語を出すもの。この文字列そのものは画面の文ではない）",
    ("settings/devices/importer.py", "保管庫"): "依頼書 REQ-78 が文言を指定している（取り込みの確認の「認証情報『…』が CommandPilot に登録されていません（パスワードは各ソフトの保管庫に別々に登録します）」）",
    ("flows/attachments/confirm.py", "資料の中のパスワードや鍵も伏せずに送ります"): "決定者が画面の文言を指定した（REQ-72 の事前の質問の答え。原文を選んだときの注意の文）",
    ("flows/attachments/confirm.py", "画像には伏せ字が効きません"): "依頼書 REQ-72 が画面の文言を指定している（画像は文字ではなく、伏せ字をかけられないという事実の文）",
    ("gui/ai_view.py", "画像には伏せ字が効きません"): "依頼書 REQ-102 が画面の文言を指定している（一括登録の確認の、画像は文字ではなく、伏せ字をかけられないという事実の文。REQ-72 の文言と同じ）",
    ("flows/attachments/project.py", "［伏せた：秘密の印］"): "依頼書 REQ-74 と計画が画面の文言を指定している（PartsPilot が付けた「秘密の印」のセルを伏せたことを示す語）",
    ("flows/rag_search.py", "資料で確かめられなかった点"): "依頼書 REQ-75 と ADR-0039 が文言を指定している（報告の「わからなかったこと」に入れる、資料で確かめられなかった点の見出し。AI の指示文にも同じ語がある）",
    ("gui/static/terminal.js", "確かめた項目"): "依頼書 REQ-77 が見出しの言葉を指定している（報告の表の見出し「確かめた項目」。CLI の出力・コピーと同じ言葉）",
    ("flows/report_layout.py", "確かめた項目"): "依頼書 REQ-77 が見出しの言葉を指定している（報告の表の見出し「確かめた項目」。画面・コピー・CLI の出力で共通）",
    ("safety/protected/describe.py", "秘密の印のセル"): "依頼書 REQ-75 が文言を指定している（PartsPilot が秘密の印を付けたセル（data-secret）を、原文で送るとき以外は伏せることを示す語。資料の画面の文言と同じ）",
    ("safety/gate/ai_shell.py", "起動を確かめられません"): "依頼書 REQ-79 が文言を指定している（端末ログが一時停止中で、AI 用シェルの起動の確認を決められなかったときの文。「起動できない」ではなく「確かめられない」と出すため）",
    ("safety/gate/hop_route.py", "では確かめられません"): "決定者が文言を指定した（ADR-0036 の 2026-11-28 の注記と依頼書 REQ-79 の第6節。人が「今の機器から乗り込む」を選んだときの、承認の画面の文）",
    ("flows/conversation.py", "前の依頼で送れたか不明"): "計画（REQ-86 計画 1-1）が文言を指定している。調査メモの事実として LLM に渡す注記で、画面の文ではない（investigate.py の LLM 向けの文と同じ扱い）",
    ("safety/gate/read_judge.py", "わからない"): "判定役（LLM）の答えの値と対応する開発者向けの文。画面には出ない（VERDICT_LABELS はどこからも使われていない）",
    ("flows/app_action.py", "ホスト鍵"): "REQ-99：利用者が入力欄に打つ言葉を拾うための手元の言葉の一覧（SCREEN_WORDS の「ホスト鍵」。「ホスト鍵を消したい」と打つ人の言い方を、画面を開く案内へ振るため）。画面には出ない",
}


# ---- 文字列の取り出し ----
def python_strings(path: Path) -> list[str]:
    """docstring を除く、Python の文字列の定数。"""
    tree = ast.parse(path.read_text("utf-8"))
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                docstrings.add(id(first.value))
    return [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings]


def html_text() -> str:
    return re.sub(r"<!--.*?-->", "", (STATIC / "index.html").read_text("utf-8"), flags=re.DOTALL)


def js_strings(source: str) -> list[str]:
    """JavaScript の文字列（'…'・"…"・`…`）の中身。コメントは見ない。正規表現のリテラルは文字列に見えないように、開始の位置で飛ばす。"""
    found: list[str] = []
    i, n = 0, len(source)
    last_significant = ""
    while i < n:
        c = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            while i < n and source[i] != "\n":
                i += 1
            continue
        if c == "/" and nxt == "*":
            end = source.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        if c == "/" and last_significant in ("", "(", ",", "=", ":", "[", "!", "&", "|", "?", "{", "}", ";", "+", "return"):
            # 正規表現のリテラル
            i += 1
            in_class = False
            while i < n:
                if source[i] == "\\":
                    i += 2
                    continue
                if source[i] == "[":
                    in_class = True
                elif source[i] == "]":
                    in_class = False
                elif source[i] == "/" and not in_class:
                    break
                i += 1
            i += 1
            while i < n and source[i].isalpha():
                i += 1
            last_significant = "/"
            continue
        if c in ("'", '"', "`"):
            quote = c
            i += 1
            start = i
            while i < n:
                if source[i] == "\\":
                    i += 2
                    continue
                if source[i] == quote:
                    break
                i += 1
            found.append(source[start:i])
            i += 1
            last_significant = "s"
            continue
        if not c.isspace():
            last_significant = c
            if c.isalpha() and source.startswith("return", i) and not (i + 6 < n and (source[i + 6].isalnum() or source[i + 6] == "_")):
                last_significant = "return"
                i += 6
                continue
        i += 1
    return found


def _hits(file: str, strings: list[str]) -> list[str]:
    hits = []
    for text in strings:
        for match in OLD_WORDS.finditer(text):
            if any(path == file and part in text for (path, part) in ALLOWED):
                continue
            hits.append(f"{file}: 「{match.group(0)}」 … {text[max(0, match.start() - 20): match.end() + 20]!r}")
    return hits


def test_the_javascript_string_reader_finds_the_strings_it_should():
    strings = js_strings("const a = 'x\\'y'; // 'コメント'\n/* \"これも\" */ const re = /['\"]/g; const t = `a${b}c`; f(\"d\");")
    assert strings == ["x\\'y", "a${b}c", "d"]


def test_the_javascript_string_reader_reads_the_real_file():
    strings = js_strings((STATIC / "terminal.js").read_text("utf-8"))
    assert len(strings) > 1000 and sum(1 for text in strings if re.search("[ぁ-ん]", text)) > 300


def test_index_html_has_no_old_words():
    hits = _hits("gui/static/index.html", [html_text()])
    assert not hits, "\n".join(hits[:50])


def test_terminal_js_has_no_old_words():
    hits = _hits("gui/static/terminal.js", js_strings((STATIC / "terminal.js").read_text("utf-8")))
    assert not hits, "\n".join(hits[:50])


@pytest.mark.parametrize("file", CHECKED_PY)
def test_the_python_file_has_no_old_words_in_its_strings(file: str):
    hits = _hits(file, python_strings(SRC / file))
    assert not hits, "\n".join(hits[:50])


def test_the_allowed_list_has_a_reason_for_each_entry():
    assert all(reason.strip() for reason in ALLOWED.values())


def test_the_files_left_out_of_the_check_are_not_read_by_the_gui_code():
    """検査から外した、CLI と pilot-call だけの文のファイルを、GUI・端末・ゲートのコードが読んでいないこと。"""
    left_out = ("part_tryout", "logs_investigate", "pilot_records", "tools.open_device")
    for path in sorted(SRC.rglob("*.py")):
        relative = str(path.relative_to(SRC))
        if relative.startswith(("cli/", "pilot_call/")) or relative == "tools/open_device.py":
            continue
        source = path.read_text("utf-8")
        for name in left_out:
            assert f"import {name}" not in source and f".{name} import" not in source and f"flows.{name}" not in source, (relative, name)
