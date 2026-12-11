"""画面の静的ファイルの検査（REQ-19）：CSP・自分の JavaScript の書き方の縛り・写したファイルがバイトで同じこと・台帳と NOTICE。"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from commandpilot.gui.bridge import PUBLIC_NAMES
from tests.dev_tree import dev_tree_only

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "src" / "commandpilot" / "gui" / "static"
VENDOR = STATIC / "vendor"
PROTOTYPE_VENDOR = ROOT / "prototype" / "src" / "commandpilot" / "gui" / "static" / "vendor"
DRIFTPILOT_CSS = ROOT / "third_party_src" / "driftpilot-7921456" / "src" / "driftpilot" / "gui_web" / "static" / "pilot.css"

# ADR-0009 決定2 の目標の CSP
TARGET_CSP = ("default-src 'none'; script-src 'self' 'unsafe-eval'; style-src 'self'; img-src 'self' data:; "
              "font-src 'self'; connect-src 'none'; object-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'")
# 目標に style-src 'unsafe-inline' だけを足した形（消せないときの形。理由の書き置きが要る）
FALLBACK_CSP = TARGET_CSP.replace("style-src 'self';", "style-src 'self' 'unsafe-inline';")

HTML_FILES = sorted(STATIC.rglob("*.html"))
OWN_JS_FILES = sorted(p for p in STATIC.rglob("*.js") if VENDOR not in p.parents)

COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
CSP_META = re.compile(r'<meta\s+http-equiv="Content-Security-Policy"\s+content="([^"]*)"\s*>', re.IGNORECASE)


def parse_csp(text: str) -> dict[str, tuple[str, ...]]:
    directives: dict[str, tuple[str, ...]] = {}
    for part in text.split(";"):
        words = part.split()
        if words:
            assert words[0] not in directives, f"同じ指示が2回: {words[0]}"
            directives[words[0]] = tuple(sorted(words[1:]))
    return directives


def csp_of(html: str) -> str:
    found = CSP_META.findall(COMMENT.sub("", html))
    assert len(found) == 1, "CSP の meta はちょうど1つ"
    return found[0]


def note_before_csp(html: str) -> str:
    """CSP の meta のすぐ上の HTML の書き置き。"""
    meta = CSP_META.search(COMMENT.sub("", html))
    assert meta is not None
    position = html.index(meta.group(0))
    notes = list(COMMENT.finditer(html[:position]))
    return notes[-1].group(0) if notes else ""


def test_the_pages_exist():
    assert STATIC / "index.html" in HTML_FILES and OWN_JS_FILES == [STATIC / "terminal.js"]


@pytest.mark.parametrize("path", HTML_FILES, ids=lambda p: p.name)
def test_every_html_has_the_target_csp_or_the_target_plus_style_unsafe_inline(path):
    html = path.read_text("utf-8")
    csp = parse_csp(csp_of(html))
    assert csp in (parse_csp(TARGET_CSP), parse_csp(FALLBACK_CSP))
    assert "'unsafe-eval'" in csp["script-src"]  # pywebview の js_api が使う例外。ほかの script の例外は無い
    assert csp["script-src"] == ("'self'", "'unsafe-eval'") and "'unsafe-inline'" not in csp["script-src"]
    if csp == parse_csp(FALLBACK_CSP):
        note = note_before_csp(html)
        # 消せない理由の書き置き：xterm.js のどの部分が <style> や style 属性を使うか
        for word in ("xterm.js", "<style>", "style 属性", "'unsafe-inline'", "目標"):
            assert word in note, word
        assert "style-src 'self'" in note  # 目標の形を試すための1行の差し替えが書いてある


def test_the_csp_checker_notices_other_shapes():
    assert parse_csp(TARGET_CSP) != parse_csp(TARGET_CSP.replace("script-src 'self' 'unsafe-eval'", "script-src 'self' 'unsafe-inline'"))
    assert parse_csp(FALLBACK_CSP) != parse_csp(TARGET_CSP)
    with pytest.raises(AssertionError):
        csp_of("<html></html>")
    with pytest.raises(AssertionError):
        csp_of("<!-- <meta http-equiv=\"Content-Security-Policy\" content=\"x\"> -->")  # コメントの中は数えない


@pytest.mark.parametrize("path", HTML_FILES, ids=lambda p: p.name)
def test_html_has_no_inline_script_style_or_event_attribute(path):
    html = COMMENT.sub("", path.read_text("utf-8"))
    assert "<style" not in html.lower()
    assert not re.search(r"\sstyle\s*=", html, re.IGNORECASE)
    assert not re.search(r"\son[a-z]+\s*=", html, re.IGNORECASE)
    assert not re.search(r"javascript:", html, re.IGNORECASE)
    assert not re.search(r"https?://", html)
    for tag in re.finditer(r"<script\b([^>]*)>(.*?)</script>", html, re.DOTALL | re.IGNORECASE):
        assert "src=" in tag.group(1) and not tag.group(2).strip(), "インラインのスクリプトは置かない"


@pytest.mark.parametrize("path", HTML_FILES, ids=lambda p: p.name)
def test_the_files_the_html_loads_exist(path):
    html = COMMENT.sub("", path.read_text("utf-8"))
    for ref in re.findall(r'(?:src|href)="([^"]+)"', html):
        assert (path.parent / ref).is_file(), ref


# ---- 自分の JavaScript の書き方の縛り（vendor/ は除く） ----

FORBIDDEN = {
    "eval(": re.compile(r"\beval\s*\("),
    "new Function": re.compile(r"\bnew\s+Function\b"),
    "Function(": re.compile(r"(?<![\w.])Function\s*\("),
    "setTimeout に文字": re.compile(r"\bsetTimeout\s*\(\s*['\"`]"),
    "setInterval に文字": re.compile(r"\bsetInterval\s*\(\s*['\"`]"),
    "innerHTML": re.compile(r"\binnerHTML\b"),
    "outerHTML": re.compile(r"\bouterHTML\b"),
    "insertAdjacentHTML": re.compile(r"\binsertAdjacentHTML\b"),
    "document.write": re.compile(r"\bdocument\s*\.\s*write(ln)?\b"),
    "convertEol を使う": re.compile(r"\bconvertEol\s*:"),
}


def strip_js_comments(source: str) -> str:
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    return re.sub(r"(?m)^\s*//.*$|(?<=[;{}\s])//[^\n'\"`]*$", "", source)


def violations(source: str) -> list[str]:
    code = strip_js_comments(source)
    return [name for name, pattern in FORBIDDEN.items() if pattern.search(code)]


@pytest.mark.parametrize("path", OWN_JS_FILES, ids=lambda p: p.name)
def test_own_javascript_has_none_of_the_forbidden_forms(path):
    assert violations(path.read_text("utf-8")) == []


@pytest.mark.parametrize("source, expected", [
    ("eval('1')", "eval("),
    ("x = new Function('a', 'return a')", "new Function"),
    ("setTimeout('f()', 10)", "setTimeout に文字"),
    ("setInterval(\"f()\", 10)", "setInterval に文字"),
    ("el.innerHTML = x", "innerHTML"),
    ("el.outerHTML = x", "outerHTML"),
    ("el.insertAdjacentHTML('beforeend', x)", "insertAdjacentHTML"),
    ("document.write(x)", "document.write"),
    ("new Terminal({convertEol: true})", "convertEol を使う"),
])
def test_the_forbidden_form_checker_finds_each_form(source, expected):
    assert expected in violations(source)


def test_the_forbidden_form_checker_allows_function_callbacks_and_comments():
    assert violations("setTimeout(() => f(), 10); // eval( は使わない\n/* innerHTML */ el.textContent = x;") == []


def test_the_screen_text_goes_in_through_textcontent_only():
    source = (STATIC / "terminal.js").read_text("utf-8")
    assert "textContent" in source and "createElement" in source


def test_the_javascript_calls_only_the_public_names_and_defines_the_receive_entry():
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    called = set(re.findall(r"\bapi\(\)\.(\w+)\(", source))
    assert called == set(PUBLIC_NAMES)  # 公開の名前だけを呼び、公開の名前は全部使っている
    assert re.search(r"window\.commandpilot\s*=\s*\{", source) and "receive(event)" in source
    assert source.count("window.commandpilot") == 1  # 受け取り口は1つ


def test_the_javascript_returns_the_drawn_count_and_keeps_a_lone_ctrl_c_out_of_the_queue():
    source = (STATIC / "terminal.js").read_text("utf-8")
    assert "display_done(count, gen)" in source and "terminal.write(promptColorize(tab, event.text), () =>" in source
    assert "'\\x03'" in source  # Ctrl+C の1文字は、ためずに送る
    assert "api().resize(" in source and "sendSize" in source


def test_the_page_has_the_fields_the_band_and_the_log_row():
    html = (STATIC / "index.html").read_text("utf-8")
    for element_id in ("kind", "host", "port", "username", "password", "legacy", "device", "baudrate", "encoding", "enter",
                       "backspace", "connect", "disconnect", "band", "band-accept", "band-cancel", "terminal", "status-main",
                       "status-log", "open-log-folder"):
        assert f'id="{element_id}"' in html, element_id
    assert "ホストキーを登録して接続" in html and "ログフォルダを開く" in html
    for value in ("UTF-8", "Shift_JIS", "EUC-JP", "CRLF", "BS", "DEL"):
        assert value in html
    assert 'type="password"' in html


def test_the_page_has_the_tabs_the_device_list_and_the_two_small_windows():
    """REQ-20：タブの列・機器一覧の欄・必ず承認オフの帯・質問の窓・貼り付けの確認の窓。窓は HTML に静的に置く（見た目は app.css のクラス）。"""
    html = (STATIC / "index.html").read_text("utf-8")
    for element_id in ("tabs", "new-tab", "new-same", "reconnect", "devices-toggle", "devices-pane", "device-filter",
                       "device-tree", "device-connect", "devices-error", "lowered-banner",
                       "prompt-dialog", "prompt-title", "prompt-fields", "prompt-ok", "prompt-cancel",
                       "paste-dialog", "paste-summary", "paste-body", "paste-send", "paste-cancel"):
        assert f'id="{element_id}"' in html, element_id
    for word in ("同じ機器をもう1つのタブで開く", "再接続", "新しいタブ", "回答", "キャンセル", "送信", "貼り付けの確認"):
        assert word in html, word
    # 窓は15：ログのファイルを切り替える窓（REQ-31）を足した。内訳 質問・貼り付けの確認（REQ-20）、資格情報・特権のパスワードの確認（REQ-23）、
    # 設定・フォルダの設定・下げる変更の確認・ホスト鍵の受け入れ直し（REQ-25）、登録コマンドの一覧・送る前の確認・一覧の編集（REQ-26）、機器の窓・名前の窓・消す確認の窓（REQ-28）
    assert len(re.findall(r"<dialog\b", html)) == 26 and 'role="tablist"' in html  # REQ-86 で詳しいレポートの窓（ai-report-dialog）が1つ増えた  # REQ-84 でコマンドの分類ルールの窓（rules-dialog）が1つ増えた  # REQ-82 でポートを変えて再接続の画面（port-change-dialog）が1つ増えた  # REQ-57 で窓が1つ増え、REQ-72 で資料を送る前の確認の窓（ai-attach-dialog）が1つ、REQ-74 で案件資料の検索の窓（ai-project-dialog）が1つ増え、REQ-75 でその窓をやめて19になり、REQ-78 で機器一覧を取り込む窓（import-dialog）が1つ増えて20になった。style 属性などの禁止は、上の検査が見る  # REQ-78 で機器一覧を取り込む窓（import-dialog）が1つ増えた  # REQ-81 で設定を閉じるときの知らせの窓（settings-unsaved-dialog）と、プロファイルの新規作成の窓（llm-new-dialog）が2つ増えた  # REQ-90 で更新の確認の画面（update-confirm-dialog）が1つ増えた


def test_the_page_has_the_credentials_window_and_the_privileged_question_window():
    """REQ-23：資格情報の窓（一覧・足す・直す・入れ直す・消す）と、特権のパスワードを送るかの窓。パスワードの欄は type=password。"""
    html = (STATIC / "index.html").read_text("utf-8")
    for element_id in ("credentials-open", "settings-panel-credentials", "cred-rows", "cred-name", "cred-username", "cred-auth",
                       "cred-keyfile", "cred-secret", "cred-enable", "cred-add", "cred-update", "cred-set-secret",
                       "cred-set-enable", "cred-remove", "cred-message", "privileged-dialog",
                       "privileged-detail", "privileged-send", "privileged-cancel"):
        assert f'id="{element_id}"' in html, element_id
    assert "enable パスワードを送信しますか？" in html
    for secret_field in ("cred-secret", "cred-enable"):
        assert re.search(rf'<input id="{secret_field}"[^>]*type="password"', html), secret_field  # 伏せて見せる
    # 「送らない」が既定の入力の位置になる（最初に押されるのは「送らない」の側。送るは primary にしない）
    assert re.search(r'id="privileged-cancel"[^>]*pilot-button--primary', html)
    assert not re.search(r'id="privileged-send"[^>]*pilot-button--primary', html)


def test_the_javascript_reads_each_secret_field_in_one_place_and_empties_it_at_once():
    """パスワードの欄の値を読むのは takeSecret の1か所だけ。ほかの所で cred-secret・cred-enable の欄の value を読まない。"""
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    assert not re.search(r"\$\('cred-(secret|enable)'\)\.value", source)
    assert source.count("const value = input.value;") == 1 and "input.value = '';" in source
    # 呼ぶのは、足す・欄を空にする（新規入力・窓を閉じる・パスワードなしの印を付けた）・別の認証情報を選ぶ・入れ直す（欄の id を渡す）の所だけ
    assert source.count("takeSecret('cred-secret')") == 4 and source.count("takeSecret('cred-enable')") == 3
    assert source.count("takeSecret(id)") == 1
    # 一覧・名前・ユーザー名・機器が出す文字は textContent だけで入れる
    for expected in ("td.textContent = text", "$('cred-selected').textContent", "$('cred-message').textContent = text",
                     "$('privileged-detail').textContent"):
        assert expected in source, expected
    assert "$('cred-remove').textContent = '削除を確定'" in source  # 消すは2回押し（1回目は使っている機器を見せる）


def test_the_privileged_window_puts_the_focus_on_cancel_and_esc_means_cancel():
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    opened = source.index("privDialog.showModal()")
    assert "$('privileged-cancel').focus()" in source[opened:opened + 300]
    assert re.search(r"privDialog\.addEventListener\('cancel', event => \{\s*event\.preventDefault\(\);\s*answerPriv\(false\);", source)
    assert "privileged_answer(now.gen, now.id, send)" in source
    assert "case 'privileged':" in source and "case 'privileged_close':" in source


def test_the_javascript_has_one_terminal_per_tab_and_routes_notices_by_the_session_number():
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    assert source.count("new Terminal(") == 1 and "const newTabObject" in source  # 端末の作成は、タブを作る1か所だけ
    assert "tabByGen" in source and "tab.terminal.write(promptColorize(tab, event.text)" in source  # 知らせは番号でタブへ振り分ける
    assert "api().send_input(tab.gen" in source and "api().disconnect(tab.gen" in source
    assert "api().resize(tab.gen" in source and "api().paste(tab.gen" in source  # 呼び出しにセッションの番号を付ける
    assert "enqueue(" in source  # 打鍵と貼り付けは、タブごとに1本の順番の列で送る


def test_the_javascript_handles_paste_copy_and_right_click_in_the_screen():
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    assert "addEventListener('paste'" in source and "}, true)" in source  # xterm.js より先に受ける（capture）
    assert "event.preventDefault()" in source and "event.stopPropagation()" in source
    assert "addEventListener('contextmenu'" in source
    assert "navigator.clipboard.readText" not in source  # REQ-70：画面の側ではクリップボードを読まない（Windows の WebView2 が毎回許可の窓を出すため）
    assert "onSelectionChange" in source and "navigator.clipboard.writeText(" in source
    # REQ-31：クリップボードは Python の側で読む（右クリックと、画面の側で読めなかった Ctrl+V）。読めない理由の文は Python が返す
    assert "api().paste_clipboard(tab.gen)" in source and "クリップボードを読めませんでした" not in source
    assert "showModal()" in source and "$('paste-body').value = result.text" in source  # 貼り付けの中身は value（直せる欄）に出す。HTML としては入れない


def test_names_and_device_texts_are_put_in_with_textcontent_only():
    """機器の名前・フォルダの名前・機器が出した質問の文・貼り付けの中身は、textContent だけで入れる。"""
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    for expected in ("summary.textContent = folder.name", "name.textContent = device.name", "text.textContent = question.text",
                     "$('prompt-title').textContent", "$('prompt-detail').textContent", "loweredBanner.textContent = tab.lowered"):
        assert expected in source, expected
    assert "type = (event.kind !== 'interactive' || !question.echo) ? 'password' : 'text'" in source  # 見せない印の質問は伏せる


def test_the_paste_body_has_a_rule_stronger_than_the_wide_dialog_rule_so_it_scrolls():
    """pilot.css は大きい窓の本文の子を `flex: none` にする。貼り付けの中身の欄はそれより強い決まりで残りの高さを使い、欄の中でスクロールする。"""
    css = (STATIC / "app.css").read_text("utf-8")
    pilot = (STATIC / "pilot.css").read_text("utf-8")
    assert ".pilot-dialog--wide .pilot-dialog-body > * {" in pilot  # 打ち消す相手の決まり
    match = re.search(r"\.pilot-dialog--wide \.pilot-dialog-body > \.cp-paste-body\s*\{([^}]*)\}", css)
    assert match is not None, "app.css に大きい窓の本文の中の .cp-paste-body の決まりが無い"
    assert "flex: 1 1 0" in match.group(1) and "min-height" in match.group(1)
    body = re.search(r"(?m)^\.cp-paste-body\s*\{([^}]*)\}", css)
    assert body is not None and "overflow: auto" in body.group(1) and "flex:" not in body.group(1)


def test_the_paste_window_puts_the_focus_on_cancel_when_it_opens():
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    opened = source.index("pasteDialog.showModal()")
    assert "$('paste-cancel').focus()" in source[opened:opened + 400]  # 開いた直後の Enter で送らない


def test_only_the_connect_form_and_the_accept_button_use_the_password_in_the_field():
    """つなぎ直し・同じ設定でもう1本・機器一覧からの接続は、入力欄のパスワードを付けない（要るときは小さな窓で聞く）。"""
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    assert "connectTab(tabForNewConnection(), formRequest(), null, true)" in source  # 接続の欄の送信だけが入力欄を使う（REQ-82：使っているタブでは新しいタブ）
    assert "else if (fromField) params.password = $('password').value" in source
    assert "= $('password').value" in source and source.count("params.password = $('password').value") == 1  # 読むのは1か所だけ
    assert "connectTab(tab, source.request, null);" in source and "await connectTab(tab, request, null);" in source
    assert "connectTab(tab, { device_name: name }, null);" in source


def test_the_javascript_shows_the_lowered_settings_with_one_band_and_a_frame_class():
    """下げた設定（承認：自動・承認必須を無効・ホストキー自動受け入れ：オン・ホストキーを自動で受け入れ済み）は、1つの帯と枠で常に出す（REQ-25）。"""
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    css = (STATIC / "app.css").read_text("utf-8")
    assert "cp-terminal--lowered" in source and ".cp-terminal--lowered" in css
    assert "loweredBanner.hidden" in source and "tab.lowered = result.lowered" in source
    assert "api().set_window_title(" in source
    assert "approve-off" not in source and "approveOff" not in source  # 承認必須を無効にしたときだけの古い作りは残さない


# ---- 写したファイル ----


def test_pilot_css_is_byte_identical_to_the_driftpilot_copy():
    assert (STATIC / "pilot.css").read_bytes() == DRIFTPILOT_CSS.read_bytes()


@pytest.mark.parametrize("name", ["xterm.js", "xterm.css", "addon-fit.js", "LICENSE-xterm.txt"])
@dev_tree_only
def test_the_xterm_files_are_byte_identical_to_the_prototype(name):
    assert (VENDOR / name).read_bytes() == (PROTOTYPE_VENDOR / name).read_bytes()


def test_the_xterm_license_text_names_both_packages_and_versions():
    text = (VENDOR / "LICENSE-xterm.txt").read_text("utf-8")
    assert "@xterm/xterm 6.0.0" in text and "@xterm/addon-fit 0.11.0" in text and "Permission is hereby granted" in text


def test_app_css_is_the_commandpilot_only_look_and_does_not_redefine_pilot_css():
    css = (STATIC / "app.css").read_text("utf-8")
    assert "pilot.css" in css and css.count(".cp-") >= 5
    assert not re.search(r"^\s*\.pilot-[\w-]+\s*\{", css, re.MULTILINE)  # pilot.css の部品を上書きしない


# ---- 台帳と NOTICE ----

MANIFEST = tomllib.loads((ROOT / "vendor.toml").read_text("utf-8"))


def test_vendor_toml_records_pilot_css_as_a_driftpilot_part():
    parts = {part["name"]: part for part in MANIFEST["part"]}
    part = parts["driftpilot-pilot-css"]
    assert part["owner"] == "DriftPilot" and part["commit"] == "7921456" and part["license"] == "Apache-2.0"
    assert part["dest"] == "src/commandpilot/gui/static/" and "pilot.css" in part["source"]
    assert any("直していない" in change for change in part["local_changes"])
    assert "tests/gui/test_static.py" in part["contract_tests"]


def test_vendor_toml_records_xterm_as_an_outside_library():
    libraries = {lib["name"]: lib for lib in MANIFEST["library"]}
    lib = libraries["xterm"]
    assert lib["license"] == "MIT" and lib["dest"] == "src/commandpilot/gui/static/vendor/"
    assert lib["versions"] == {"@xterm/xterm": "6.0.0", "@xterm/addon-fit": "0.11.0"}
    assert sorted(lib["files"]) == sorted(["xterm.js", "xterm.css", "addon-fit.js", "LICENSE-xterm.txt"])
    for name in lib["files"]:
        assert (ROOT / lib["dest"] / name).is_file()


def test_notice_shows_xterm_and_pilot_css():
    notice = (ROOT / "NOTICE").read_text("utf-8")
    assert "xterm.js (MIT License)" in notice and "6.0.0" in notice and "addon-fit" in notice and "0.11.0" in notice
    assert "Copyright (c) 2017-2019, The xterm.js authors" in notice
    assert "src/commandpilot/gui/static/pilot.css" in notice and "gui_web/static/pilot.css" in notice


def test_python_sends_to_the_screen_only_through_the_receive_expression():
    """画面へ式を渡すのは、`evaluate_js` を呼ぶ1か所（起動の中の送る関数）だけ。"""
    sources = {p.name: p.read_text("utf-8") for p in (ROOT / "src" / "commandpilot" / "gui").glob("*.py")}
    assert [name for name, text in sources.items() if re.search(r"\.evaluate_js\(", text)] == ["launch.py"]
    assert len(re.findall(r"\.evaluate_js\(", sources["launch.py"])) == 1
    assert "receive_script(" in sources["notifier.py"]  # 渡す式は、受け取り口を呼ぶ式だけを作る部品が作る


# ---- REQ-25：設定の窓・フォルダの設定・下げる変更の確認・ホスト鍵の受け入れ直し ----

NEW_PUBLIC_NAMES = ("replace_and_connect", "settings_view", "folder_settings", "protected_plan", "protected_apply")


def test_the_five_new_public_doors_are_in_the_list_and_the_javascript_calls_each_of_them():
    assert len(PUBLIC_NAMES) == 138 and len(set(PUBLIC_NAMES)) == 138  # REQ-26 で登録コマンドの7つ、REQ-27 でキーの判断と表示とキーの保存の2つが増えた（下の検査）
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    for name in NEW_PUBLIC_NAMES:
        assert name in PUBLIC_NAMES and f"api().{name}(" in source, name


def test_the_page_has_the_settings_folder_confirm_and_replace_windows():
    html = (STATIC / "index.html").read_text("utf-8")
    for element_id in ("settings-open", "settings-dialog", "settings-stage-moved", "settings-auto-accept",
                       "settings-edits", "settings-save-all", "settings-close", "settings-message", "settings-problem",
                       "folder-settings-open", "folder-dialog", "folder-llm-mode", "folder-llm-list", "folder-must",
                       "folder-auto", "folder-edits", "folder-save", "folder-close",
                       "protect-dialog", "protect-items", "protect-lowerings", "protect-apply", "protect-cancel",
                       "replace-dialog", "replace-stage", "replace-old", "replace-new", "replace-name", "replace-ok",
                       "replace-cancel", "replace-message", "band-replace", "band-settings"):
        assert f'id="{element_id}"' in html, element_id
    for word in ("承認モード", "親フォルダから継承", "変更する", "再登録して接続", "ホストキーを再登録"):
        assert word in html, word


def test_the_confirm_and_replace_windows_put_the_focus_on_cancel_and_the_dangerous_button_is_not_primary():
    html = (STATIC / "index.html").read_text("utf-8")
    # 「変更する」「受け入れ直して接続」は primary にしない。「やめる」が primary（既定の入力の位置）
    assert re.search(r'id="protect-cancel"[^>]*pilot-button--primary', html)
    assert not re.search(r'id="protect-apply"[^>]*pilot-button--primary', html)
    assert re.search(r'id="replace-cancel"[^>]*pilot-button--primary', html)
    assert not re.search(r'id="replace-ok"[^>]*pilot-button--primary', html)
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    opened = source.index("protectDialog.showModal()")
    assert "$('protect-cancel').focus()" in source[opened:opened + 200]
    opened = source.index("replaceDialog.showModal()")
    assert "$('replace-cancel').focus()" in source[opened:opened + 200]  # 名前の欄ではなく「やめる」
    assert re.search(r"protectDialog\.addEventListener\('cancel', event => \{\s*event\.preventDefault\(\);\s*answerProtect\(false\);", source)
    assert re.search(r"replaceDialog\.addEventListener\('cancel', event => \{\s*event\.preventDefault\(\);\s*answerReplace\(false\);", source)
    assert "api().protected_apply(now.token)" in source


def test_a_lowering_change_is_written_only_after_the_confirm_window_and_a_raise_is_written_at_once():
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    # 計画を頼み、applied（上げる変更）ならすぐ終わり、そうでなければ確認の窓を開く。書く口（protected_apply）を呼ぶのは確認の窓の答えだけ
    assert source.count("api().protected_apply(") == 1 and source.count("api().protected_plan(") == 1
    assert "if (result.applied)" in source and "openProtect(result, say, done, undefined, resolve)" in source  # REQ-81：確認が終わったこと（適用・取りやめ・失敗）を、約束で知らせる
    answer = source[source.index("const answerProtect"):source.index("const submitProtected")]
    assert "if (!apply)" in answer and answer.index("if (!apply)") < answer.index("api().protected_apply(")


def test_the_replace_window_sends_the_typed_name_and_discards_the_confirmation_on_cancel():
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    assert "api().replace_and_connect(params, replace.passcode, replace.name)" in source
    assert "info.replace_passcode" in source
    assert "api().cancel_host_key(info.replace_passcode)" in source  # やめるときは確認を捨てる
    assert "replace_name_mismatch" in source and "result.remaining" in source and "result.discarded" in source
    assert "result.replace_available === true" in source  # 新しい鍵を取り直せたときだけ受け入れ直しを出す
    # 受け入れ直しの窓は、違う鍵の帯の「受け入れ直す」からだけ開く（打ち間違えたときの開き直しは、確認の続き）
    assert source.count("openReplaceDialog(current)") == 1 and "bandReplace.addEventListener('click'" in source


def test_the_new_windows_put_every_text_in_with_textcontent_only():
    """設定・フォルダの設定・確認・受け入れ直しの窓の文字（機器の名前・フォルダの名前・指紋・Python が作った例と警告）は textContent だけ。"""
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    for expected in ("p.textContent = text", "$('replace-old').textContent", "$('replace-new').textContent",
                     "$('replace-name-label').textContent", "$('folder-path').textContent", "$('settings-problem').textContent",
                     "option.textContent = stage.label", "name.textContent = `承認必須：${row.label}`"):
        assert expected in source, expected
    assert violations(source) == []


def test_the_folder_settings_can_be_opened_from_a_selected_folder_in_the_device_tree():
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    assert "summary.dataset.path = path" in source and "selectedFolder = path" in source
    assert "api().folder_settings(path)" in source and "openFolderSettings(selectedFolder)" in source
    # 変えた設定だけを頼む（値が同じものは入れない）。どれも「親フォルダから継承」を選べる
    assert "if (value !== row.own)" in source and "if (!llmSame)" in source
    html = (STATIC / "index.html").read_text("utf-8")
    assert html.count('value="inherit">親フォルダから継承') >= 2


def test_the_startup_band_tells_about_hand_edited_settings_and_opens_the_settings_window():
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    assert "info.manual_edit_count > 0" in source and "画面で確認するまで、下げた値は適用されていません" in source
    assert "'manual_edit', { settings: true }" in source and "bandSettings.addEventListener('click', openSettings)" in source
    assert "info.audit_problem" in source


# ---- REQ-26：登録コマンドの窓・送る前の確認・帯の中止 ----

COMMAND_PUBLIC_NAMES = ("commands_available", "commands_places", "commands_save", "commands_remove", "command_prepare",
                        "command_send", "command_stop")


def test_the_seven_command_doors_are_in_the_list_and_the_javascript_calls_each_of_them():
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    for name in COMMAND_PUBLIC_NAMES:
        assert name in PUBLIC_NAMES and f"api().{name}(" in source, name


def test_the_page_has_the_command_windows_and_the_stop_buttons():
    html = (STATIC / "index.html").read_text("utf-8")
    for element_id in ("commands-open", "commands-dialog", "commands-rows", "commands-prepare", "commands-edit",
                       "command-confirm-dialog", "command-confirm-target", "command-confirm-mode", "command-confirm-warning",
                       "command-confirm-body", "command-confirm-send", "command-confirm-cancel", "settings-panel-commands",
                       "cmd-place", "cmd-name", "cmd-mode", "cmd-body", "cmd-wait", "cmd-interval", "cmd-timeout", "cmd-add",
                       "cmd-update", "cmd-remove", "band-stop", "band-stop-ctrlc"):
        assert f'id="{element_id}"' in html, element_id
    for word in ("登録コマンド", "登録元", "送信を中止", "中止して Ctrl+C を送信", "送信内容を確認"):
        assert word in html, word
    # 「送る」は primary にしない。「やめる」が primary（開いた直後の Enter で送らない）
    assert re.search(r'id="command-confirm-cancel"[^>]*pilot-button--primary', html)
    assert not re.search(r'id="command-confirm-send"[^>]*pilot-button--primary', html)


def test_the_command_window_shows_the_text_with_textcontent_and_sends_only_from_the_confirm_window():
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    for expected in ("$('command-confirm-body').textContent = result.text", "$('command-confirm-warning').textContent = result.warning",
                     "td.textContent = text"):
        assert expected in source, expected
    assert violations(source) == []
    # 送る口（command_send）を呼ぶのは確認の窓の答えだけ。やめるが先に判定される
    assert source.count("api().command_send(") == 1
    answer = source[source.index("const answerCommand"):source.index("$('command-confirm-send')")]
    assert answer.index("if (!send)") < answer.index("api().command_send(")
    opened = source.index("cmdConfirmDialog.showModal()")
    assert "$('command-confirm-cancel').focus()" in source[opened:opened + 300]
    assert re.search(r"cmdConfirmDialog\.addEventListener\('cancel', event => \{\s*event\.preventDefault\(\);[^}]*answerCommand\(false\);", source)


def test_the_tab_right_click_and_the_menu_button_open_the_command_list_and_the_band_has_two_stops():
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    assert "label.addEventListener('contextmenu'" in source and "openTabMenu(tab, event.clientX, event.clientY)" in source  # REQ-30：右クリックはメニューを開く
    assert "$('tab-menu-commands').addEventListener('click', () => openCommands(current))" in source  # 登録コマンドの一覧は、メニューの1項目
    assert "$('commands-open').addEventListener('click', () => openCommands(current))" in source
    assert "api().command_stop(current.gen, sendCtrlC)" in source
    assert "stopCommand(false)" in source and "stopCommand(true)" in source
    assert "case 'registered':" in source


def test_the_number_fields_normalize_full_width_digits_and_never_turn_unreadable_text_into_no_value():
    """数の欄は、全角の数字を半角に直して読む。数として読めない文字は null にせず、そのまま Python へ渡して断らせる。"""
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    body = source[source.index("const readNumber"):source.index("const updateCommandFields")]
    assert "normalize('NFKC')" in body
    assert "Number(text) : raw" in body  # 読めないときは元の文字のまま
    assert "? null" not in body and "NaN" not in body
    assert body.count("return null") == 1 and "raw === ''" in body  # null を返すのは、空の欄だけ


def test_the_confirm_window_shows_the_numbers_of_the_mode_like_the_list_window():
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    assert "$('command-confirm-mode').textContent = `送信方法：${modeText(result)}" in source
    mode_text = source[source.index("const modeText"):source.index("const renderCommandRows")]
    for expected in ("1行ずつ送信（${item.wait_seconds} 秒待つ）", "連続して送信（間隔 ${item.line_interval_ms} ミリ秒）",
                     "最大 ${item.prompt_timeout_seconds} 秒"):
        assert expected in mode_text, expected


def test_the_stop_buttons_follow_the_sending_mark_of_the_tab_not_the_band():
    """送っている間の印（tab.sending）を見て中止の2つのボタンを出す。ほかの知らせで帯が置き換わっても消えない。"""
    source = strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))
    render = source[source.index("const renderBand"):source.index("const showBand")]
    assert "bandStop.hidden = !tab.sending" in render and "bandStopCtrlC.hidden = !tab.sending" in render
    assert "tab.band === null && tab.sending" in render  # 帯が消されても、送っている間は帯（とボタン）を出す
    assert "options.stop" not in source  # 帯の1件に付ける形はやめた
    assert "tab.sending = event.running === true" in source  # 始まりで立て、終わり・止まりで外す
    assert "sending: false," in source
    # 切断・再接続・機器からの切断・閉じるでも外す（終わりの知らせが届かなくても、ボタンが残らない。片付けは settleTab の1か所。REQ-93）
    assert "tab.sending = false;" in block_after(source, "const settleTab = tab =>", 200)
    assert source.count("settleTab(tab);") == 3  # 手動の切断・再接続・機器からの切断
    assert "tab.sending = false;" in block_after(source, "const closeTab = async tab =>", 2000)


# ---- REQ-27：フォント・色・キー（Ctrl+C・Ctrl+V・選んだらコピー・右クリックで貼り付け） ----

KEY_PUBLIC_NAMES = ("input_action", "comfort_save")


def js_source() -> str:
    return strip_js_comments((STATIC / "terminal.js").read_text("utf-8"))


def block_after(source: str, marker: str, length: int = 900) -> str:
    start = source.index(marker)
    return source[start:start + length]


def test_the_two_new_doors_are_public_and_the_javascript_calls_each_of_them():
    assert len(PUBLIC_NAMES) == 138 and len(set(PUBLIC_NAMES)) == 138
    source = js_source()
    for name in KEY_PUBLIC_NAMES:
        assert name in PUBLIC_NAMES and f"api().{name}(" in source, name
    assert source.count("api().input_action(") == 1 and source.count("api().comfort_save(") == 2  # 口は2か所からだけ呼ぶ（表示とキーの保存と、REQ-89 の「更新」タブのチェックの保存。後者は auto_update_check だけを渡す）


def test_only_a_ctrl_c_or_v_with_no_other_modifier_is_taken_and_cmd_alt_shift_and_composition_are_not():
    source = js_source()
    kind = block_after(source, "const ctrlKeyKind", 600)
    # Ctrl が付いていて、Cmd（Mac）・Alt・Shift が付いていない。日本語の変換中は受け止めない
    assert "!event.ctrlKey || event.metaKey || event.altKey || event.shiftKey" in kind and "return null" in kind
    assert "event.isComposing" in kind and "event.keyCode === 229" in kind
    assert "'ctrl_c'" in kind and "'ctrl_v'" in kind
    handler = block_after(source, "terminal.attachCustomKeyEventHandler(", 400)
    assert "const key = ctrlKeyKind(event)" in handler and "if (key === null) return true" in handler  # ほかのキーは端末の部品へ
    assert "event.preventDefault()" in handler and "return false" in handler  # 端末の部品にも、ブラウザの既定にも渡さない
    assert "event.type === 'keydown'" in handler and "handleCtrlKey(tab, key)" in handler
    assert "metaKey" not in handler  # Cmd のキーを自分で扱わない（Mac の Cmd+C・Cmd+V は OS のとおり）


def test_ctrl_c_copies_the_pressed_selection_and_clears_it_and_throws_away_unsent_keys_only_without_a_selection():
    source = js_source()
    handle = block_after(source, "const handleCtrlKey", 1200)
    assert "const selected = terminal.hasSelection()" in handle
    assert "const text = selected ? terminal.getSelection() : ''" in handle  # 押したときに選んでいた文字
    assert "if (!selected) tab.inputBuffer = ''" in handle  # 選ばずに押したときだけ、送っていない打鍵を捨てる
    assert "askKey(tab, key, selected)" in handle
    action = block_after(source, "const doKeyAction", 900)
    assert "reply.action === 'copy'" in action and "copySelection(tab, copyText)" in action
    assert "tab.terminal.clearSelection()" in action  # 選びを外す
    assert "clearAfterCopy" in action
    assert "reply.action === 'paste' && tab.connected" in action and "pasteFromClipboard(tab)" in action


def test_ctrl_v_goes_through_the_order_queue_of_the_tab_and_a_paste_uses_the_existing_paste_flow():
    source = js_source()
    handle = block_after(source, "const handleCtrlKey", 1200)
    # 先に打った文字の後に届くよう、タブの順番の列から。貼り付けは、今の貼り付けの流れ（複数行の確認つき）
    assert "enqueue(tab, async () => {" in handle and "askKey(tab, key, selected)" in handle
    paste = block_after(source, "const pasteFromClipboard", 400)
    assert "pasteFromPython(tab)" in paste and "navigator.clipboard" not in paste  # REQ-70：Ctrl+V も右クリックも Python の側で読む
    from_python = block_after(source, "const pasteFromPython", 900)
    assert "api().paste_clipboard(tab.gen)" in from_python and "tab.pasting" in from_python  # 貼り付けは1回に1つだけ
    start = block_after(source, "const startPaste", 500)
    assert "api().paste(tab.gen, text)" in start and "askPaste(tab, result, gen)" in start


def test_the_fast_path_for_a_ctrl_c_character_from_the_device_input_stays():
    source = js_source()
    on_data = block_after(source, "terminal.onData(data => {", 500)
    assert "data === '\\x03'" in on_data and "api().send_input(tab.gen, data)" in on_data


def test_select_to_copy_and_right_click_ask_python_and_the_right_click_menu_never_opens():
    source = js_source()
    selection = block_after(source, "terminal.onSelectionChange(", 700)
    assert "setTimeout(" in selection and "terminal.hasSelection()" in selection  # 少し待って、選んだ文字があるときだけ
    assert "askKey(tab, 'selection', true)" in selection
    assert "navigator.clipboard.writeText" not in selection  # コピーするかは Python の答えで決める（doKeyAction）
    right = block_after(source, "pane.addEventListener('contextmenu'", 400)
    assert "event.preventDefault()" in right  # メニューは常に出さない
    assert "askKey(tab, 'right_click'" in right
    assert "pasteFromClipboard" not in right  # 貼り付けは Python の答え（doKeyAction）のときだけ


def test_the_display_values_are_applied_to_every_open_tab_and_to_new_tabs_without_reconnecting():
    source = js_source()
    apply = block_after(source, "const applyDisplay", 900)
    assert "for (const tab of tabs)" in apply
    for expected in ("tab.terminal.options.fontFamily = display.font_stack", "tab.terminal.options.fontSize = display.font_size",
                     "tab.terminal.options.theme = themeOf(display.color_scheme)"):
        assert expected in apply, expected
    assert "fit(current)" in apply  # 今のタブの大きさを合わせ直す
    assert "api().connect" not in apply and "disconnect" not in apply  # つなぎ直さない
    new_tab = block_after(source, "const terminal = new Terminal({", 400)
    assert "fontFamily: display.font_stack" in new_tab and "fontSize: display.font_size" in new_tab
    assert "theme: themeOf(display.color_scheme)" in new_tab
    assert "applyDisplay(info.display)" in source  # 起動のとき
    assert "applyDisplay(result.display)" in source  # 保存したとき
    assert '"ＭＳ ゴシック", "MS Gothic", "Osaka−等幅", Osaka-Mono, Consolas' in source  # Python から受け取るまでの値は、新しい既定の字体（REQ-31）


def test_the_dark_theme_is_the_old_black_and_the_light_theme_is_black_on_white():
    source = js_source()
    themes = block_after(source, "const THEMES", 500)
    assert "dark: { background: '#0c0c0c', foreground: '#f2f2f2' }" in themes
    assert "background: '#ffffff'" in themes and "foreground: '#1b1b1b'" in themes
    assert "terminalHost.classList.toggle('cp-terminal--light'" in source


def test_the_light_look_of_the_terminal_frame_is_in_the_css():
    css = (STATIC / "app.css").read_text("utf-8")
    assert re.search(r"\.cp-terminal--light\s*\{\s*background:\s*#ffffff;\s*\}", css)
    assert "background: #0c0c0c;" in css  # 暗い色（今の見た目）は変わらない
    assert "data-theme" not in (STATIC / "terminal.js").read_text("utf-8")  # 窓のほかの部分は OS の明暗のまま


def test_the_settings_window_has_the_display_and_key_section_saved_by_the_one_save_button():
    html = (STATIC / "index.html").read_text("utf-8")
    for element_id in ("display-font-family", "display-font-note", "display-font-size", "display-color", "display-ctrl-v",
                       "display-copy-on-select", "display-right-click", "settings-save-all", "display-message"):
        assert f'id="{element_id}"' in html, element_id
    dialog = html[html.index('<dialog id="settings-dialog"'):html.index('<dialog id="folder-dialog"')]
    assert "表示とキー</button>" in dialog and "安全</button>" in dialog  # REQ-30：どちらもタブにある（並びの決まりは、タブの検査が見る）
    for word in ("Cmd+C・Cmd+V", "Ctrl+V", "vi", "ダーク", "ライト", "貼り付け", "Ctrl+V を機器へ送信する"):
        assert word in dialog, word
    assert 'value="dark"' in dialog and 'value="light"' in dialog and 'value="paste"' in dialog and 'value="send"' in dialog
    # 保存のボタンは下の［保存］の1つだけ（REQ-81 件23）。表示とキーの保存は comfort_save だけを呼び、安全の確認の流れには混ぜない
    assert 'id="settings-save-all"' in dialog and 'id="display-save"' not in dialog and 'id="settings-save"' not in dialog
    source = js_source()
    save = block_after(source, "const saveDisplay = async", 1400)
    assert "api().comfort_save({" in save and "protected_plan" not in save and "submitProtected" not in save
    safety = block_after(source, "const saveSafety = async", 2400)
    assert "comfort_save" not in safety


def test_the_font_size_field_is_read_like_the_number_fields_and_the_save_is_disabled_when_the_file_cannot_be_read():
    source = js_source()
    save = block_after(source, "const saveDisplay = async", 1400)
    assert "font_size: readNumber('display-font-size')" in save  # 全角の数字は半角に直し、読めない文字はそのまま Python へ
    assert "normalize('NFKC')" in block_after(source, "const readNumber", 300)
    load = block_after(source, "const loadSettings", 900)
    assert "$('settings-save-all').disabled = !result.ok" not in load  # 読めなくても［保存］は押せる（AI・音声入力は別のファイル）。読めなかった欄は、読み込んだ値の記録が無いので保存しない
    assert "fillDisplay(result.display)" in load


def test_the_display_and_key_texts_go_in_through_textcontent_or_value_only():
    source = js_source()
    fill = block_after(source, "const fillDisplay", 900)
    assert "$('display-font-note').textContent" in fill and "$('display-font-family').value = values.font_family" in fill
    assert ".innerHTML" not in fill and violations(source) == []
    assert "displaySay" in source and "sayTo('display-message'" in source  # 保存の結果の文は sayTo（textContent）で出す


# ---- REQ-28：機器一覧の編集（機器の窓・名前の窓・消す確認の窓・移す／聞く形の確認） ----

DEVICE_EDIT_PUBLIC_NAMES = ("device_detail", "device_save", "device_remove", "device_duplicate", "folder_add", "folder_rename",
                            "folder_remove")
DEVICE_FIELD_IDS = ("name", "kind", "host", "port", "username", "encoding", "hostname", "folder", "key-file", "jump-hosts",
                    "keepalive", "legacy-ssh", "data-bits", "parity", "stop-bits", "flow-control", "dtr", "rts", "enter",
                    "backspace", "no-resize-notice", "platform", "shell", "no-marker", "credential", "login-username", "login-password",
                    "hop-vrf", "hop-source")  # REQ-67：乗り込むときのオプション


def test_the_device_window_has_the_platform_choice_and_the_note_that_cisco_ios_does_not_use_the_marker():
    """REQ-47：機種の選択（linux・cisco-ios）。cisco-ios のときは、シェルの種類と終わりの目印の欄を隠し、使わないことを出す（2026-11-20 の画面の整理。設定の誤りにはしない）。"""
    html = (STATIC / "index.html").read_text("utf-8")
    select = re.search(r'<select id="dev-platform"[^>]*>(.*?)</select>', html, re.DOTALL)
    assert select is not None
    assert re.findall(r'value="([^"]+)"', select.group(1)) == ["linux", "cisco-ios"]
    assert "Cisco IOS・IOS-XE" in select.group(1)
    assert re.search(r'id="dev-platform-note"[^>]*hidden', html)
    assert "AI が実行したコマンドの終了を、プロンプトの再表示で判定します" in html
    source = js_source()
    update = block_after(source, "const updatePlatformNote", 300)
    assert "'cisco-ios'" in update and "$('dev-linux-ai').hidden" in update and "$('dev-platform-note').hidden" in update
    assert "devEl('platform').addEventListener('change', updatePlatformNote)" in source
    assert "devEl('shell').addEventListener('change', updatePlatformNote)" in source
    opened = block_after(source, "const openDeviceDialog", 1200)
    assert "updatePlatformNote();" in opened  # 窓を開いたときにも切り替える


def test_the_seven_device_edit_doors_are_public_and_the_javascript_calls_each_of_them():
    source = js_source()
    assert len(PUBLIC_NAMES) == 138 and len(set(PUBLIC_NAMES)) == 138  # 34 に機器一覧の編集の7つが増えた
    for name in DEVICE_EDIT_PUBLIC_NAMES:
        assert name in PUBLIC_NAMES and f"api().{name}(" in source, name


def test_the_page_has_the_device_edit_buttons_the_device_window_the_name_window_and_the_remove_window():
    html = (STATIC / "index.html").read_text("utf-8")
    for element_id in ("device-add", "device-edit", "device-duplicate", "device-remove", "folder-add", "folder-rename",
                       "folder-remove", "device-dialog", "dev-title", "dev-save", "dev-cancel", "dev-message", "dev-safety",
                       "name-dialog", "name-input", "name-ok", "name-cancel", "name-error",
                       "remove-dialog", "remove-ok", "remove-cancel", "protect-moves", "protect-prompts", "protect-intro"):
        assert f'id="{element_id}"' in html, element_id
    for field in DEVICE_FIELD_IDS:  # 欄ごとに、入力と「誤りの理由を出す行」を置く
        assert f'id="dev-{field}"' in html and f'id="dev-error-{field}"' in html, field
    for word in ("追加", "編集", "複製", "削除", "名前変更", "基本", "SSH", "シリアル", "詳細設定",
                 "自動ログイン", "認証情報", "ユーザー名プロンプトのパターン", "パスワードプロンプトのパターン", "機器名", "IP アドレス/ホスト名", "プロンプトのホスト名（AI の送信前に接続先を確認）",
                 "AI による調査の設定"):
        assert word in html, word
    assert 'data-dev-kinds="ssh"' in html and 'data-dev-kinds="serial"' in html  # 方式に合わない欄のまとまりは隠す


def test_every_device_field_is_sent_by_the_save_and_the_wrong_fields_show_their_reason_under_the_field():
    source = js_source()
    fields = re.search(r"const DEV_FIELDS = \[(.*?)\];", source, re.DOTALL)
    assert fields is not None
    names = re.findall(r"'(\w+)'", fields.group(1))
    assert sorted(name.replace("_", "-") for name in names) == sorted(DEVICE_FIELD_IDS)  # 画面が送る欄は、窓に置いた欄と同じ
    save = block_after(source, "const saveDevice", 1100)
    assert "api().device_save(now.original, collectDevice())" in save
    assert "showDeviceErrors(errors, result.message)" in save and "closeDeviceDialog()" in save
    assert save.index("showDeviceErrors(errors") < save.index("closeDeviceDialog()")  # 誤りのときは閉じない
    shown = block_after(source, "const showDeviceErrors", 700)
    assert "devErrorEl(field).textContent = text" in shown and "devErrorEl(field).hidden = text === ''" in shown


def test_a_move_or_a_new_login_prompt_goes_through_the_one_confirm_window_and_only_its_answer_writes():
    source = js_source()
    save = block_after(source, "const saveDevice", 1100)
    assert "if (result.applied)" in save and "openProtect(result, editSay, afterEdit)" in save
    assert source.count("api().protected_apply(") == 1 and source.count("api().protected_plan(") == 1  # 書く口は確認の窓の答えだけ
    opened = block_after(source, "const openProtect", 1800)
    assert "result.moves || []" in opened and "result.prompts || []" in opened
    assert "moves.map(moveBox)" in opened and "promptBox(item, result.prompt_warning" in opened
    assert "await now.done(result)" in source


def test_the_confirm_and_remove_windows_put_the_focus_on_cancel_and_the_dangerous_buttons_are_not_primary():
    html = (STATIC / "index.html").read_text("utf-8")
    assert re.search(r'id="remove-cancel"[^>]*pilot-button--primary', html)  # 「やめる」が primary（既定の入力の位置）
    assert not re.search(r'id="remove-ok"[^>]*pilot-button--primary', html)
    assert not re.search(r'id="protect-apply"[^>]*pilot-button--primary', html)  # 「移す／変更する」は目立たない色
    assert re.search(r'id="protect-cancel"[^>]*pilot-button--primary', html)
    source = js_source()
    opened = source.index("removeDialog.showModal()")
    assert "$('remove-cancel').focus()" in source[opened:opened + 200]
    opened = source.index("protectDialog.showModal()")
    assert "$('protect-cancel').focus()" in source[opened:opened + 200]
    assert re.search(r"removeDialog\.addEventListener\('cancel', event => \{\s*event\.preventDefault\(\);[^}]*closeRemoveDialog\(\);", source)
    assert "'移す' : '変更する'" in source  # 確認のボタンの文字：機器を移すときは「移す」、聞く形などは「変更する」


def test_the_confirm_window_text_uses_the_same_word_as_the_apply_button():
    """ボタンが「移す」のときに、説明文が「変更する」を押すと言わない：説明文はボタンの文字（applyText）から作る。"""
    source = js_source()
    opened = block_after(source, "const openProtect", 2200)
    assert "$('protect-apply').textContent = applyText" in opened
    assert opened.count("［${applyText}］を押してください") == 2  # 下げる確認と、そうでない確認の両方
    intro = opened[opened.index("$('protect-intro').textContent"):opened.index("$('protect-items')")]
    assert "「変更する」" not in intro and "「移す」" not in intro  # 言葉を直に書かず、ボタンの文字を使う
    assert "item.setting === 'folder'" in opened  # 移す以外の変更（設定の値）を含むときは「変更する」


def test_removing_asks_first_and_shows_the_registered_command_count_for_a_folder():
    source = js_source()
    machine = block_after(source, "$('device-remove').addEventListener('click'", 500)
    assert "openRemoveDialog(" in machine and "api().device_remove(name)" in machine
    folder = block_after(source, "$('folder-remove').addEventListener('click'", 900)
    assert "folderCommandCounts.get(path)" in folder and "登録コマンド" in folder and "api().folder_remove(path)" in folder
    assert "folderCommandCounts.set(folder.path, folder.command_count)" in source
    run = block_after(source, "$('remove-ok').addEventListener('click'", 400)
    assert run.index("closeRemoveDialog()") < run.index("callApi(now.run)")  # 確認の窓を出したあとにだけ消す口を呼ぶ


def test_the_name_window_is_used_for_duplicate_folder_add_and_folder_rename():
    source = js_source()
    for call in ("api().device_duplicate(source, name)", "api().folder_add(parent, name)", "api().folder_rename(path, name)"):
        assert call in source, call
    assert source.count("openNameDialog(") == 3  # 呼び出しは3つ（機器の複製・フォルダを追加・フォルダの名前変更）
    answer = block_after(source, "const answerName", 700)
    assert "result.errors && result.errors.name" in answer  # 誤りは窓の中に出し、閉じない
    assert "!event.isComposing" in block_after(source, "$('name-input').addEventListener('keydown'", 200)


def test_the_tab_follows_a_renamed_device_so_reconnect_and_one_more_use_the_new_name():
    source = js_source()
    notice = block_after(source, "case 'notice':", 700)
    assert "event.renamed_to" in notice and "tab.request = { ...tab.request, device_name: event.renamed_to }" in notice
    assert notice.index("event.renamed_to") < notice.index("showBand(")


def test_the_device_edit_texts_go_in_through_textcontent_or_value_only():
    """機器の名前・フォルダのパス・聞く形・Python が作った警告と表の文字は、textContent（か value）だけで入れる。"""
    source = js_source()
    for expected in ("option.textContent = text", "$('dev-title').textContent", "$('name-error').textContent",
                     "$('remove-body').textContent", "cell.textContent = text", "p.textContent = text"):
        assert expected in source, expected
    assert "$('dev-host-label').textContent" in source and violations(source) == []
    boxes = block_after(source, "const moveBox", 2600)
    assert "innerHTML" not in boxes and "cell.textContent = text" in boxes


# ---- REQ-30：画面の整理（接続の欄・詳しい設定・タブのメニュー・設定のタブ・ダイアログのスクロール・機器一覧の入口と幅とドラッグ） ----

MOVE_PUBLIC_NAMES = ("folder_move", "comfort_extra_save")


def html_source() -> str:
    return (STATIC / "index.html").read_text("utf-8")


def part_of(html: str, start: str, end: str) -> str:
    return html[html.index(start):html.index(end, html.index(start))]


def test_the_two_new_doors_of_req30_are_public_and_the_javascript_calls_each_of_them_from_one_place_or_two():
    source = js_source()
    for name in MOVE_PUBLIC_NAMES:
        assert name in PUBLIC_NAMES and f"api().{name}(" in source, name
    assert source.count("api().folder_move(") == 1  # フォルダを移す口は、ドラッグで落としたときの1か所だけ
    assert source.count("api().comfort_extra_save(") == 3  # 接続の保存・端末ログの保存・機器一覧の幅の保存


# ---- 上の接続の欄 ----


def test_the_connect_form_has_no_disconnect_same_device_or_reconnect_button():
    html = html_source()
    form = part_of(html, '<form id="connect-form"', "</form>")
    for element_id in ("disconnect", "new-same", "reconnect", "tab-menu"):
        assert f'id="{element_id}"' not in form, element_id
    for word in ("切断", "同じ機器をもう1つのタブで開く", "同じ設定でもう1本", "つなぎ直し"):
        assert word not in form, word
    # 「設定」は、接続の欄の外（上の帯の右）に残る：接続中も見える。資格情報は設定の窓のタブ、登録コマンド ▾ は機器一覧の中（REQ-85 件19。もとはタブの列）
    top = part_of(html, '<header class="cp-top">', "</header>")
    for element_id in ("credentials-open", "settings-open"):
        assert f'id="{element_id}"' in top and f'id="{element_id}"' not in form, element_id
    assert 'id="commands-open"' in part_of(html, '<aside id="devices-pane"', '</aside>')
    assert 'id="commands-open"' not in part_of(html, '<div class="cp-tabrow">', '<div id="tab-menu"')
    assert top.index('<form id="connect-form"') < top.index('class="cp-top-buttons"')


def test_the_four_fine_settings_are_inside_the_closed_details_of_the_connect_form():
    html = html_source()
    form = part_of(html, '<form id="connect-form"', "</form>")
    details = part_of(form, '<details id="connect-advanced"', "</details>")
    assert re.match(r'<details id="connect-advanced" class="cp-advanced">', details)  # open が無い：ふだんは閉じている
    assert "<summary>今回の接続設定</summary>" in details
    for element_id in ("legacy", "encoding", "enter", "backspace"):
        assert f'id="{element_id}"' in details, element_id
        assert form.index(f'id="{element_id}"') > form.index('<details id="connect-advanced"'), element_id
    outside = form.replace(details, "")
    for element_id in ("legacy", "encoding", "enter", "backspace"):
        assert f'id="{element_id}"' not in outside, element_id  # 詳しい設定の外には、置かない
    for element_id in ("kind", "host", "port", "username", "password", "device-select", "device", "connect"):
        assert f'id="{element_id}"' in outside, element_id  # ふだん見える欄（シリアルのポートはプルダウン。手で入れる欄は「手で入れる…」のときだけ）
    assert 'id="baudrate"' in details  # シリアルの速度は詳しい設定の中（2026-11-20 の画面の整理）
    assert "レガシー SSH" in details and 'data-kinds="ssh"' in details  # レガシー SSH は、今までどおり SSH のときだけ


def test_the_connect_values_still_go_to_the_connection_with_the_same_names_and_reading():
    source = js_source()
    request = block_after(source, "const formRequest", 500)
    for expected in ("legacy: $('legacy').checked", "encoding: $('encoding').value", "enter: $('enter').value",
                     "backspace: $('backspace').value", "kind: kind.value", "host: $('host').value"):
        assert expected in request, expected


def test_the_connect_form_is_never_hidden_and_the_submit_picks_a_new_tab_when_the_current_one_is_used():
    """REQ-82 件28：接続の欄は、接続中もいつも出す（隠す行も、出し直すときに詳しい設定を閉じる仕組みも無い）。"""
    source = js_source()
    assert "form.hidden" not in source and "connectFormShown" not in source
    render = block_after(source, "const render = ()", 2400)
    assert "el.disabled = !canConnect" in render and "connectButton.disabled = !canConnect;" in render  # 押せないのは、設定ファイルを読めないときだけ
    submit = block_after(source, "form.addEventListener('submit'", 400)
    assert "tabForNewConnection()" in submit and "disconnect" not in submit  # 使っているタブは切らず、新しいタブでつなぐ
    # 接続・切断・つながらなかった・機器から切れた・タブの切り替えは、どれも render() を通る
    assert "render();" in block_after(source, "const activate", 200)
    assert source.count("tab.connected = true;") == 1 and "tab.connected = true;\n      tab.status = `接続中：" in source
    connect = block_after(source, "tab.connected = true;", 2200)
    assert "render();" in connect
    assert "tab.connected = false;" in block_after(source, "const settleTab = tab =>", 100)  # 片付けは1か所（REQ-93）
    closed = block_after(source, "case 'closed':", 700)
    assert "settleTab(tab);" in closed and "render();" in closed
    disconnect = block_after(source, "const disconnectCurrent", 1400)
    assert "settleTab(tab);" in disconnect and "render();" in disconnect


def test_the_disconnect_button_is_in_the_status_row_and_shown_only_while_connected():
    html = html_source()
    status = part_of(html, '<div id="status"', "</div>\n  <!-- 再起動の後の記録の窓")
    assert 'id="disconnect"' in status and 'id="status-main"' in status
    assert status.index('id="status-log"') < status.index('id="disconnect"')  # 状態の行の右
    assert re.search(r'id="disconnect"[^>]*\shidden', status)  # 初めは見えない
    source = js_source()
    assert "disconnectButton.hidden = !tab.connected;" in source
    assert "disconnectButton.addEventListener('click', disconnectCurrent)" in source
    assert "tabMenuDisconnect.addEventListener('click', disconnectCurrent)" in source  # タブのメニューの「切断」も同じ処理


# ---- タブの右クリックのメニュー ----


def test_the_tab_menu_has_the_four_items_and_is_a_small_frame_not_a_dialog():
    html = html_source()
    menu = part_of(html, '<div id="tab-menu"', "</div>")
    assert 'role="menu"' in menu and "hidden" in menu.split(">")[0]
    items = re.findall(r'<button id="([\w-]+)"[^>]*role="menuitem"[^>]*>([^<]*)</button>', menu)
    assert items == [("tab-menu-commands", "登録コマンド"), ("tab-menu-disconnect", "切断"),
                     ("new-same", "同じ機器をもう1つのタブで開く"), ("reconnect", "再接続"),
                     ("tab-menu-change-port", "ポートを変えて再接続…")]  # REQ-82 件31
    assert len(re.findall(r"<dialog\b", html)) == 26  # REQ-86 で詳しいレポートの窓（ai-report-dialog）が1つ増えた  # REQ-84 でコマンドの分類ルールの窓（rules-dialog）が1つ増えた  # REQ-82 でポートを変えて再接続の画面（port-change-dialog）が1つ増えた  # 2026-11-21：REQ-57 で LLM のプロファイルの確かめの窓（llm-confirm-dialog）が1つ増えた。以前の注記：メニューは窓（ダイアログ）ではない（REQ-33 の3つ：起動の窓・切り替えの窓・閉じるときの知らせの窓だけが増えた）  # REQ-78 で機器一覧を取り込む窓（import-dialog）が1つ増えた  # REQ-81 で設定を閉じるときの知らせの窓（settings-unsaved-dialog）と、プロファイルの新規作成の窓（llm-new-dialog）が2つ増えた  # REQ-90 で更新の確認の画面（update-confirm-dialog）が1つ増えた
    assert re.search(r'id="new-same"[^>]*disabled', menu) and re.search(r'id="reconnect"[^>]*disabled', menu)  # 押せる条件は今までと同じ
    for element_id in ("new-same", "reconnect"):
        assert html.count(f'id="{element_id}"') == 1  # 上の欄には残らない


def test_each_tab_menu_item_does_what_the_old_button_did():
    source = js_source()
    # 右クリックでそのタブを今のタブにしてからメニューを開く。メニューの項目は今のタブに対して動く
    contextmenu = block_after(source, "label.addEventListener('contextmenu'", 300)
    assert "activate(tab)" in contextmenu and "openTabMenu(tab, event.clientX, event.clientY)" in contextmenu
    assert contextmenu.index("activate(tab)") < contextmenu.index("openTabMenu(")
    assert "$('tab-menu-commands').addEventListener('click', () => openCommands(current))" in source
    new_same = block_after(source, "newSameButton.addEventListener('click'", 400)
    assert "source.request === null" in new_same and "connectTab(tab, source.request, null);" in new_same
    assert "addTab()" in new_same  # 新しいタブで、同じ設定で開く
    reconnect = block_after(source, "reconnectButton.addEventListener('click'", 300)
    assert "tab.request === null || tab.busy || tab.keyConfirm !== null" in reconnect and "reconnectTab(tab, tab.request)" in reconnect
    reconnect_tab = block_after(source, "const reconnectTab = async", 900)  # REQ-82：ポートを変えて再接続と共有の1つの関数
    assert "await api().disconnect(tab.gen)" in reconnect_tab and "await connectTab(tab, request, null);" in reconnect_tab
    render = block_after(source, "const render = ()", 1500)
    assert "tabMenuDisconnect.disabled = !tab.connected;" in render
    assert "newSameButton.disabled = tab.request === null || !canConnect;" in render
    assert "reconnectButton.disabled = tab.request === null || tab.busy || tab.keyConfirm !== null || !canConnect;" in render


def test_a_menu_closes_on_outside_click_escape_blur_and_after_an_item_is_chosen():
    source = js_source()
    assert "const hideMenus" in source and "tabMenu.hidden = true" in source and "folderMenu.hidden = true" in source
    assert "document.addEventListener('pointerdown'" in source and "}, true);" in source  # 外をクリック
    assert "event.key === 'Escape'" in source and "window.addEventListener('blur', hideMenus)" in source
    assert "menu.addEventListener('click', hideMenus)" in source  # 項目を選んだら閉じる
    show = block_after(source, "const showMenu", 700)
    assert "window.innerWidth - menu.offsetWidth" in show and "window.innerHeight - menu.offsetHeight" in show  # 窓の外へはみ出さない
    css = (STATIC / "app.css").read_text("utf-8")
    assert re.search(r"\.cp-menu\s*\{[^}]*position:\s*fixed", css) and ".cp-menu[hidden]" in css


# ---- 設定の窓のタブ ----

SETTINGS_FIELDS = {
    "display": ("display-font-family", "display-font-size", "display-color", "display-ctrl-v", "display-copy-on-select",
                "display-right-click"),
    "connect": ("connect-default-legacy", "connect-default-encoding", "connect-default-enter", "connect-default-backspace"),
    "log": ("log-dir", "log-timestamp", "log-omit-pager"),
    "safety": ("settings-stage-moved", "settings-auto-accept"),   # REQ-86：承認モードの選択（settings-stage）は AI の欄の入力欄のそばへ移り、ここには移した旨の1行だけが残る
    "ai": (),
    # REQ-32：書き出す5つのチェック・暗号化・合言葉2つ・ファイルの場所・取り込みの場所と合言葉。これらの欄は、すべて「保存」のタブの中
    "storage": ("storage-kind-devices", "storage-kind-credentials", "storage-kind-passwords", "storage-kind-host-keys",
                "storage-kind-commands", "storage-encrypt", "storage-passphrase", "storage-passphrase-again", "storage-plain-confirm",
                "storage-export-file", "storage-import-file", "storage-import-passphrase"),
}


def settings_panels() -> dict[str, str]:
    dialog = part_of(html_source(), '<dialog id="settings-dialog"', '<dialog id="folder-dialog"')
    return {name: body for name, body in re.findall(
        r'<section id="settings-panel-(\w+)"[^>]*data-settings-panel="\w+"[^>]*>(.*?)</section>', dialog, re.DOTALL)}


def test_the_settings_window_has_the_six_tabs_each_with_its_panel_and_the_ai_tab_says_it_is_coming():
    dialog = part_of(html_source(), '<dialog id="settings-dialog"', '<dialog id="folder-dialog"')
    tabs = re.findall(r'<button id="settings-tab-(\w+)"[^>]*role="tab"[^>]*data-settings-tab="(\w+)"[^>]*>([^<]*)</button>', dialog)
    assert [(name, key, label) for name, key, label in tabs] == [
        ("display", "display", "表示とキー"), ("connect", "connect", "接続"), ("credentials", "credentials", "認証情報"),
        ("commands", "commands", "登録コマンド"), ("log", "log", "端末ログ"),
        ("safety", "safety", "安全"), ("ai", "ai", "AI"), ("voice", "voice", "音声入力"), ("storage", "storage", "保存モード"), ("update", "update", "更新")]  # noqa  # 保存モードは REQ-32 の「保存」（2026-11-20 に「設定の覚え方」へ言い換え）。音声入力は REQ-81 で AI タブから移した
    panels = settings_panels()
    assert list(panels) == ["display", "connect", "credentials", "commands", "log", "safety", "ai", "voice", "storage", "update"]
    assert 'role="tablist"' in dialog and dialog.count('role="tabpanel"') == 10  # REQ-89：「更新」を最後に足した
    assert "これから足します" not in panels["ai"] and "役割ごとのプロファイル" in panels["ai"]  # REQ-57：登録の欄ができた（以前は「これから足します」）
    assert 'aria-selected="true"' in dialog.split('data-settings-tab="connect"')[0]  # 初めは「表示とキー」
    for key in ("connect", "credentials", "commands", "log", "safety", "ai", "voice", "storage", "update"):
        assert re.search(rf'id="settings-panel-{key}"[^>]*\shidden', dialog), key  # ほかの中身は初めは隠れている
    assert 'id="settings-tabs"' in dialog and dialog.index('id="settings-tabs"') < dialog.index('class="pilot-dialog-body"')


def test_every_existing_setting_field_and_the_seven_new_ones_are_in_one_of_the_tabs():
    panels = settings_panels()
    seen: dict[str, str] = {}
    for key, fields in SETTINGS_FIELDS.items():
        for field in fields:
            assert f'id="{field}"' in panels[key], (key, field)
            assert field not in seen
            seen[field] = key
    assert len(seen) == 27  # 今ある8つ（表示とキー6・安全2。接続先確認モードは公開の前に隠した）と足す7つ（接続4・端末ログ3）と、保存の12（REQ-32）
    dialog = part_of(html_source(), '<dialog id="settings-dialog"', '<dialog id="folder-dialog"')
    body = dialog[dialog.index('class="pilot-dialog-body"'):dialog.index('class="pilot-dialog-buttons"')]
    in_panels = "".join(panels.values())
    # 本文にある入力の欄（input・select・textarea）は、すべてどれかのタブの中にある（タブの外に取り残された項目が無い）
    for field in re.findall(r'<(?:input|select|textarea) id="([\w-]+)"', body):
        assert f'id="{field}"' in in_panels, field
    for note in ("settings-edits", "settings-message", "display-message", "connect-message", "log-message"):
        assert f'id="{note}"' in in_panels, note  # 手で書き換えられた設定の一覧・結果の文も、タブの中
    assert 'id="settings-problem"' not in in_panels  # 読めなかった理由は、タブの外（下の検査）


def test_the_reason_a_setting_could_not_be_read_is_outside_the_tabs_so_every_tab_shows_it():
    """設定を読めないとき、どの保存も押せない。その理由（と監査ログの問題）は、どのタブで開いても見える行（タブの外）に出す。"""
    dialog = part_of(html_source(), '<dialog id="settings-dialog"', '<dialog id="folder-dialog"')
    problem = dialog.index('id="settings-problem"')
    assert dialog.index('class="pilot-dialog-title"') < problem < dialog.index('id="settings-tabs"')  # 題とタブの列の間
    assert 'role="alert"' in dialog[problem:problem + 200]
    assert all(f'id="settings-problem"' not in body for body in settings_panels().values())
    source = js_source()
    shown = block_after(source, "const showSettingsProblem", 200)
    assert "hidden = !text" in shown and "textContent = text" in shown
    load = block_after(source, "const loadSettings", 700)
    assert "showSettingsProblem(result.message)" in load and "showSettingsProblem(problems.join('\\n'))" in source


def test_there_is_one_save_button_in_the_button_row_and_no_tab_has_its_own():
    """REQ-81 件23：保存のボタンは、設定の画面の下の［保存］の1つだけ（タブごと・欄ごとの保存のボタンは無い）。"""
    dialog = part_of(html_source(), '<dialog id="settings-dialog"', '<dialog id="folder-dialog"')
    row = dialog[dialog.index('class="pilot-dialog-buttons"'):]
    assert re.findall(r'<button id="([\w-]+)"', row) == ["settings-save-all", "settings-close"]
    assert "data-settings-save" not in dialog
    for gone in ("display-save", "connect-save", "log-save", "settings-save", "llm-roles-save", "llm-save", "llm-limits-save", "voice-save"):
        assert f'id="{gone}"' not in dialog, gone
    assert 'id="settings-save-result"' in row and re.search(r'id="settings-save-all"[^>]*pilot-button--primary', row)
    source = js_source()
    show = block_after(source, "const showSettingsTab", 900)
    assert "panel.hidden = panel.dataset.settingsPanel !== name" in show
    assert "settingsSave" not in show and "aria-selected" in show


def test_a_tab_can_be_added_by_putting_a_button_and_a_panel_in_the_html_only():
    source = js_source()
    # タブの名前を JavaScript に1つずつ書かない：ボタンと中身と保存の印の組を data 属性でそろえて動かす
    assert "document.querySelectorAll('#settings-tabs [data-settings-tab]')" in source
    assert "button.addEventListener('click', () => showSettingsTab(button.dataset.settingsTab))" in source
    show = block_after(source, "const showSettingsTab", 900)
    for name in ("'display'", "'connect'", "'log'", "'safety'", "'ai'"):
        assert name not in show, name
    assert "event.key === 'ArrowLeft'" in source and "event.key === 'ArrowRight'" in source  # 矢印キーでも移れる


def test_the_settings_window_opens_on_display_and_on_safety_from_the_band_or_when_something_waits_for_a_check():
    source = js_source()
    opener = block_after(source, "const openSettings", 700)
    assert "const toSafety = from instanceof Event;" in opener
    assert "showSettingsTab(toSafety ? 'safety' : 'display')" in opener
    assert "if (!toSafety && settingsManualEdits > 0) showSettingsTab('safety')" in opener
    assert "$('settings-open').addEventListener('click', () => openSettings())" in source
    assert "bandSettings.addEventListener('click', openSettings)" in source
    assert "settingsManualEdits = result.manual_edits.length" in source


def test_the_connect_and_log_tabs_save_with_the_new_door_and_the_safety_tab_keeps_its_confirm_flow():
    source = js_source()
    connect = block_after(source, "const saveConnect = async", 1400)
    for expected in ("default_legacy_ssh: $('connect-default-legacy').checked", "default_encoding: $('connect-default-encoding').value",
                     "default_enter: $('connect-default-enter').value", "default_backspace: $('connect-default-backspace').value",
                     "api().comfort_extra_save(", "applyConnectDefaults(result.comfort_extra)"):
        assert expected in connect, expected
    assert "protected_plan" not in connect and "submitProtected" not in connect
    log = block_after(source, "const saveLog = async", 1100)
    for expected in ("terminal_log_dir: $('log-dir').value.trim()", "terminal_log_timestamp: $('log-timestamp').checked",
                     "terminal_log_omit_pager: $('log-omit-pager').checked", "次回の接続から適用されます"):
        assert expected in log, expected
    assert "protected_plan" not in log and "submitProtected" not in log
    safety = block_after(source, "const saveSafety = async", 3200)
    assert "submitProtected({ mode: 'set', changes }, settingsSay, async () => {" in safety and "afterSettingsChange()" in safety
    assert "comfort_extra_save" not in safety
    fill = block_after(source, "const applyConnectDefaults", 700)
    for expected in ("$('legacy').checked = extra.default_legacy_ssh === true", "$('encoding').value = extra.default_encoding",
                     "$('enter').value = extra.default_enter", "$('backspace').value = extra.default_backspace"):
        assert expected in fill, expected
    start = block_after(source, "applyDisplay(info.display);", 600)
    assert "applyConnectDefaults(info.comfort_extra)" in start  # 起動のときにも既定値を入れる
    load = block_after(source, "const loadSettings", 700)
    assert "fillExtra(result.comfort_extra, 'connect')" in source and "fillExtra(result.comfort_extra, 'log')" in source  # REQ-81：まとめた［保存］で、片方を保存してももう片方の打ちかけを消さない


def test_the_log_tab_says_that_it_works_from_the_next_connection_and_shows_the_current_place():
    panels = settings_panels()
    assert "次回の接続から適用されます" in panels["log"] and "現在の接続のログには影響しません" in panels["log"]
    assert 'id="log-current"' in panels["log"]
    assert "現在の保存先（次回の接続から使用）：${extra.log_directory}" in js_source()


# ---- ダイアログのスクロール（窓より高いときの不具合の直し） ----


def test_the_wide_dialog_body_scrolls_vertically_and_the_title_and_the_button_row_stay_outside_it():
    css = (STATIC / "app.css").read_text("utf-8")
    pilot = (STATIC / "pilot.css").read_text("utf-8")
    assert re.search(r"\.pilot-dialog--wide \.pilot-dialog-body \{[^}]*overflow:\s*hidden", pilot)  # 原因：pilot.css は本文を隠す
    body = re.search(r"dialog\.pilot-dialog--wide \.pilot-dialog-body\s*\{([^}]*)\}", css)
    assert body is not None, "app.css に、幅の広い窓の本文をスクロールさせる決まりが無い"
    assert "overflow-y: auto" in body.group(1) and "overflow-x: hidden" in body.group(1)
    assert "dialog.pilot-dialog > .pilot-dialog-title" in css and "dialog.pilot-dialog > .pilot-dialog-buttons" in css
    assert re.search(r"dialog\.pilot-dialog\[open\]\s*\{[^}]*display:\s*flex;[^}]*flex-direction:\s*column", css)
    assert re.search(r"dialog\.pilot-dialog\s*\{[^}]*max-height:\s*calc\(100vh", css)  # 窓の高さを越えない
    assert re.search(r"dialog\.pilot-dialog \.pilot-dialog-body\s*\{[^}]*min-height:\s*0", css)
    assert re.search(r"dialog\.pilot-dialog > \.pilot-dialog-buttons\s*\{[^}]*flex-wrap:\s*wrap", css)  # ボタンが多くても行が切れない
    assert (STATIC / "pilot.css").read_bytes() == DRIFTPILOT_CSS.read_bytes()  # pilot.css は元と同じ（直さない）


def test_the_dialogs_that_were_cut_off_have_their_title_and_buttons_outside_the_scrolling_body():
    html = html_source()
    for dialog_id in ("settings-dialog", "commands-dialog", "device-dialog",
                      "protect-dialog", "command-confirm-dialog", "paste-dialog", "folder-dialog"):
        dialog = part_of(html, f'<dialog id="{dialog_id}"', "</dialog>")
        body = dialog.index('class="pilot-dialog-body')
        assert dialog.index('class="pilot-dialog-title"') < body < dialog.index('class="pilot-dialog-buttons"'), dialog_id
        assert 'pilot-dialog--wide' in dialog.split(">")[0], dialog_id
        assert dialog.count("</div>\n    <div class=\"pilot-dialog-buttons\">") == 1, dialog_id  # ボタンの行は本文の外


def test_the_paste_and_command_confirm_bodies_keep_their_minimum_height_and_still_grow_in_the_dialog():
    css = (STATIC / "app.css").read_text("utf-8")
    match = re.search(r"\.pilot-dialog--wide \.pilot-dialog-body > \.cp-paste-body\s*\{([^}]*)\}", css)
    assert match is not None and "flex: 1 1 0" in match.group(1)
    assert "min-height: calc(var(--pilot-control-height) * 3)" in match.group(1)  # 全文の欄の最小の高さは今のまま


# ---- 機器一覧：入口・幅・ドラッグ ----


def test_the_add_device_button_is_above_the_tree_and_the_folder_menu_has_two_items():
    html = html_source()
    pane = part_of(html, '<aside id="devices-pane"', "</aside>")
    # 2026-11-20 の画面の整理：機器の枠（追加・編集・複製・削除）とフォルダの枠（追加・名前変更・削除・設定）を、木の下に置く
    device_group = part_of(pane, 'aria-label="機器"', "</fieldset>")
    folder_group = part_of(pane, 'aria-label="フォルダ"', "</fieldset>")
    assert all(f'id="{i}"' in device_group for i in ("device-add", "device-edit", "device-duplicate", "device-remove"))
    assert all(f'id="{i}"' in folder_group for i in ("folder-add", "folder-rename", "folder-remove", "folder-settings-open"))
    menu = part_of(html, '<div id="folder-menu"', "</div>")
    assert re.findall(r'<button id="([\w-]+)"[^>]*role="menuitem"[^>]*>([^<]*)</button>', menu) == [
        ("folder-menu-add-device", "この中に機器を追加"), ("folder-menu-add-folder", "フォルダを追加"),
        ("folder-menu-import", "機器一覧を取り込む…"),  # REQ-78
        ("folder-menu-rename", "名前変更"), ("folder-menu-remove", "削除"), ("folder-menu-settings", "フォルダの設定（AI・承認）")]
    # 機器の右クリックのメニューと、何も無い所の右クリックのメニュー（2026-11-20）
    device_menu = part_of(html, '<div id="device-menu"', "</div>")
    assert re.findall(r'<button id="([\w-]+)"[^>]*role="menuitem"', device_menu) == [
        "device-menu-connect", "device-menu-edit", "device-menu-duplicate", "device-menu-remove", "device-menu-add"]
    tree_menu = part_of(html, '<div id="tree-menu"', "</div>")
    assert re.findall(r'<button id="([\w-]+)"[^>]*role="menuitem"', tree_menu) == ["tree-menu-add-device", "tree-menu-add-folder", "tree-menu-import"]  # REQ-95
    source = js_source()
    assert "$('device-add').addEventListener('click', () => openDeviceDialog('', undefined))" in source
    contextmenu = block_after(source, "summary.addEventListener('contextmenu'", 400)
    assert "event.preventDefault()" in contextmenu and "folderMenuPath = path" in contextmenu
    assert "showMenu(folderMenu, event.clientX, event.clientY)" in contextmenu
    assert "if (folderMenuPath !== null) openDeviceDialog('', folderMenuPath)" in source  # そのフォルダを、機器の窓のフォルダの欄に入れる
    assert "if (folderMenuPath !== null) addFolderIn(folderMenuPath)" in source  # 今の名前の窓と口を使う
    assert "api().folder_add(parent, name)" in block_after(source, "const addFolderIn", 600)
    opened = block_after(source, "const openDeviceDialog", 1200)
    assert "const preset = typeof folder === 'string' ? folder : selectedFolder;" in opened
    assert "devEl('folder').value = preset" in opened


def test_the_devices_pane_has_a_splitter_that_can_be_dragged_or_moved_with_the_arrow_keys_and_the_width_is_saved():
    html = html_source()
    workspace = part_of(html, '<div id="workspace"', '<div id="status"')
    assert workspace.index('id="devices-pane"') < workspace.index('id="devices-splitter"') < workspace.index('id="terminal"')
    assert 'role="separator"' in workspace and 'aria-orientation="vertical"' in workspace and 'tabindex="0"' in workspace
    source = js_source()
    drag = block_after(source, "splitter.addEventListener('pointerdown'", 1400)
    assert "document.addEventListener('pointermove', move)" in drag and "document.addEventListener('pointerup', up)" in drag
    assert "savePaneWidth(width)" in drag and "if (width !== null)" in drag  # 動かさなければ書かない
    keys = block_after(source, "splitter.addEventListener('keydown'", 900)
    assert "'ArrowLeft'" in keys and "'ArrowRight'" in keys and "savePaneWidth(width)" in keys
    save = block_after(source, "const savePaneWidth", 500)
    assert "api().comfort_extra_save({ devices_pane_width: width })" in save
    start = block_after(source, "applyConnectDefaults(info.comfort_extra)", 300)
    assert "applyPaneWidth(info.comfort_extra.devices_pane_width" in start  # 次の起動で、同じ幅で開く
    show = part_of(source, "const applyPanes", "const applyPaneWidth")
    assert "devicesPane.style.width = paneWidth === 0 && layout.devicesWidth === paneDefault ? ''" in show  # 0 は既定
    assert "comfort_extra_save" not in show and "savePaneWidth" not in show  # 縮める・たたむのは表示だけ（設定の値は直さない。REQ-94 件10）
    assert "window.addEventListener('resize', () => applyPanes())" in source
    css = (STATIC / "app.css").read_text("utf-8")
    assert re.search(r"\.cp-splitter\s*\{[^}]*cursor:\s*col-resize", css) and "width: 16em;" in css  # 既定は今の 16em


def test_dropping_a_device_or_a_folder_always_goes_through_the_confirm_window_and_never_writes_directly():
    source = js_source()
    drop = block_after(source, "const dropOn", 1100)
    assert "api().device_save(item.name, { folder: target })" in drop  # 機器は、フォルダの欄だけを渡す
    assert "api().folder_move(item.path, target)" in drop
    assert "if (result.applied)" in drop and "openProtect(result, editSay, afterEdit)" in drop  # 確認が返れば、確認の窓
    assert source.count("api().protected_apply(") == 1  # 書く口は、確認の窓の答えだけ
    assert "protected_apply" not in drop
    assert source.count("dropOn(") == 2  # 呼ぶのは、フォルダの枠へ落としたときと、余白へ落としたときだけ
    for call in ("dropOn(item, path)", "dropOn(item, '')"):
        assert call in source, call


def test_the_drag_rules_forbid_a_folder_into_itself_below_itself_and_its_current_parent_and_never_use_text_plain():
    source = js_source()
    can = block_after(source, "const canDrop", 700)
    assert "return target !== '' && deviceFolders.get(dragItem.name) !== target" in can  # 機器は最上位へは置けない・今のフォルダへは何もしない
    assert "target !== parentOf(dragItem.path)" in can and "target !== dragItem.path" in can
    assert "!target.startsWith(`${dragItem.path}/`)" in can  # 自分の下へは入れない
    for event_name in ("dragover", "drop"):
        assert f"details.addEventListener('{event_name}'" in source
    over = block_after(source, "details.addEventListener('dragover'", 500)
    assert "if (!canDrop(path)) return;" in over and over.index("if (!canDrop(path)) return;") < over.index("event.preventDefault()")
    assert "event.stopPropagation()" in over  # いちばん内側のフォルダが受ける
    dropped = block_after(source, "details.addEventListener('drop'", 400)
    assert "if (!canDrop(path)) return;" in dropped
    assert "deviceTree.addEventListener('drop'" in source and "if (!canDrop('')) return;" in block_after(source, "deviceTree.addEventListener('drop'", 200)
    assert "summary.draggable = !isSerialFolder(path)" in source and "item.draggable = true" in source  # REQ-80：「シリアル」フォルダだけは引っぱれない
    assert "const DRAG_TYPE = 'application/x-commandpilot-drag'" in source
    assert "setData(DRAG_TYPE, item.type)" in source and "text/plain" not in strip_js_comments(source)  # 端末の入力欄へ文字として落とさない
    assert "deviceFolders.set(device.name, path)" in source and "deviceFolders.clear()" in source


def test_the_folder_move_confirm_shows_the_folder_line_the_note_and_the_per_device_tables_with_textcontent_only():
    source = js_source()
    box = block_after(source, "const folderMoveBox", 800)
    assert "`フォルダ ${item.from} → ${item.to ? item.to : '（最上位）'}`" in box
    assert "配下の機器：${item.device_count} 台（配下のフォルダ内も含みます）" in box and "lineOf('cp-setting-note', note)" in box
    assert "innerHTML" not in box and violations(source) == []
    opened = block_after(source, "const openProtect", 2800)
    assert "const folderMoves = result.folder_moves || [];" in opened
    assert "folderMoves.map(item => folderMoveBox(item, result.move_note || ''))" in opened
    assert "moves.map(moveBox)" in opened  # 中の機器ごとの前と後の表は、機器の移動と同じ
    assert "'移す' : '変更する'" in opened and "(moves.length > 0 || folderMoves.length > 0)" in opened
    assert "フォルダを移動します。" in opened
    assert '<div id="protect-folders"' in html_source()
    after = block_after(source, "const afterEdit", 900)
    assert "(result.folders_moved || [])" in after  # 移したフォルダを選んでいたときは、新しいパスに選び直す


# ---- 設定の書き出し・取り込み（REQ-32）----

CONFIG_PUBLIC_NAMES = ("config_export", "config_import_preview", "config_import", "config_import_cancel", "config_choose_file")


def test_the_storage_tab_has_the_export_part_with_the_five_checks_the_masked_passphrases_and_the_warning():
    storage = settings_panels()["storage"]
    # 書き出す5つ：既定は、パスワード以外の4つ
    for kind in ("devices", "credentials", "host_keys", "commands"):
        assert re.search(rf'<input id="storage-kind-[\w-]+"[^>]*data-storage-kind="{kind}"[^>]*\schecked', storage), kind
    assert re.search(r'<input id="storage-kind-passwords"[^>]*data-storage-kind="passwords"(?![^>]*\schecked)[^>]*>', storage)
    assert re.search(r'<input id="storage-encrypt"[^>]*type="checkbox"[^>]*\schecked', storage)  # 暗号化は既定で有効
    # 合言葉の欄は2つ（書き出し）と1つ（取り込み）。どれも伏せる（type=password）
    for secret_field in ("storage-passphrase", "storage-passphrase-again", "storage-import-passphrase"):
        assert re.search(rf'<input id="{secret_field}"[^>]*type="password"', storage), secret_field
    # 暗号化しない選び方では、警告と確かめのチェックが要る（初めは隠れている）
    assert re.search(r'id="storage-plain-box"[^>]*\shidden', storage) and "内容が平文で保存されます" in storage
    assert 'id="storage-plain-confirm"' in storage and "パスフレーズを忘れると、このファイルは復号できません" in storage
    for element_id in ("storage-export-file", "storage-export-choose", "storage-export", "storage-export-overwrite", "storage-import-file",
                       "storage-import-choose", "storage-import-preview", "storage-import-apply", "storage-import-cancel",
                       "storage-import-view", "storage-import-result", "storage-open-credentials"):
        assert f'id="{element_id}"' in storage, element_id
    assert re.search(r'id="storage-import-buttons"[^>]*\shidden', storage) and re.search(r'id="storage-open-credentials"[^>]*\shidden', storage)
    assert re.search(r'id="storage-export"[^>]*>エクスポート<', storage) and re.search(r'id="storage-import-preview"[^>]*>内容をプレビュー<', storage)
    assert len(re.findall(r"<dialog\b", html_source())) == 26  # REQ-86 で詳しいレポートの窓（ai-report-dialog）が1つ増えた  # REQ-84 でコマンドの分類ルールの窓（rules-dialog）が1つ増えた  # REQ-82 でポートを変えて再接続の画面（port-change-dialog）が1つ増えた  # 2026-11-21：REQ-57 で LLM のプロファイルの確かめの窓（llm-confirm-dialog）が1つ増えた。以前の注記：取り込みの確認は下げる変更の確認の窓を使う。増えたのは REQ-33 の3つ（起動の窓・切り替えの窓・閉じるときの知らせの窓）  # REQ-78 で機器一覧を取り込む窓（import-dialog）が1つ増えた  # REQ-81 で設定を閉じるときの知らせの窓（settings-unsaved-dialog）と、プロファイルの新規作成の窓（llm-new-dialog）が2つ増えた  # REQ-90 で更新の確認の画面（update-confirm-dialog）が1つ増えた
    assert 'id="protect-hostkeys"' in html_source()


def test_the_storage_tab_has_no_save_button_and_the_six_tabs_keep_their_own_saves():
    dialog = part_of(html_source(), '<dialog id="settings-dialog"', '<dialog id="folder-dialog"')
    row = dialog[dialog.index('class="pilot-dialog-buttons"'):]
    assert "storage" not in row  # 書き出す・取り込むは、タブの中のボタンから


def test_the_five_config_doors_are_public_and_the_javascript_calls_each_of_them():
    source = js_source()
    for name in CONFIG_PUBLIC_NAMES:
        assert name in PUBLIC_NAMES and f"api().{name}(" in source, name


def test_the_passphrases_are_read_only_by_takeSecret_and_the_confirmed_mark_is_sent_only_after_the_confirm_window():
    source = strip_js_comments(js_source())
    assert not re.search(r"\$\('storage-(passphrase|passphrase-again|import-passphrase)'\)\.value", source)
    for field in ("storage-passphrase", "storage-passphrase-again", "storage-import-passphrase"):
        assert f"takeSecret('{field}')" in source, field
    # 取り込みの1回目は confirmed を付けない（確認を出させるだけ）。付けて送るのは、確認の窓で押した「取り込む」の関数だけ
    assert source.count("api().config_import(token, false)") == 1 and source.count("api().config_import(confirmedToken, true)") == 1
    assert "api().config_import(" in source and source.count("api().config_import(") == 2
    apply_block = block_after(source, "$('storage-import-apply').addEventListener", 1200)
    assert "if (result.confirm)" in apply_block and "openProtect(result" in apply_block
    # 書き出しの結果・取り込みの結果の文は textContent だけで入れる
    storage = block_after(source, "const storageSay", 9000)
    assert "innerHTML" not in storage and "lineOf('cp-protect-item', text)" in storage and violations(source) == []


def test_the_menu_event_opens_the_storage_tab():
    source = js_source()
    receive = block_after(source, "const receive = event", 400)
    assert "event.type === 'open_settings'" in receive and "openStorage()" in receive
    opener = block_after(source, "const openStorage", 400)
    assert "showSettingsTab('storage')" in opener and "settingsDialog.showModal()" in opener


def test_the_new_texts_of_req30_go_in_through_textcontent_or_value_only():
    source = js_source()
    assert violations(source) == []
    assert "$('log-current').textContent" in source and "$('log-dir').value = extra.terminal_log_dir" in source
    assert ".innerHTML" not in source and "insertAdjacentHTML" not in source
    css = (STATIC / "app.css").read_text("utf-8")
    assert not re.search(r"^\s*\.pilot-[\w-]+\s*\{", css, re.MULTILINE)  # pilot.css の部品を上書きしない（dialog 付きの強い決まりで足す）


def test_the_device_list_reloads_when_the_window_comes_back_and_has_no_reload_button():
    """2026-11-20：読み直しのボタンは出さず、窓に戻ってきたときに自動で読み直す。"""
    assert 'id="device-reload"' not in html_source()
    source = js_source()
    focus = block_after(source, "window.addEventListener('focus'", 200)
    assert "loadDevices()" in focus and "$('devices-pane').hidden" in focus


def test_gui_principles_fixes_keyboard_primary_button_reason_empty_state_words_and_quiet_notices():
    """2026-11-20：UnisonPilot の GUI の鉄則に合わせた直し（18 キーボード・13 主ボタン1つ・14 押せない理由・20 空の状態・6 利用者の言葉・3 知らせの順位）。"""
    html = html_source()
    source = js_source()
    keys = block_after(source, "deviceTree.addEventListener('keydown'", 1800)
    for key in ("'ArrowDown'", "'ArrowUp'", "' '", "'Enter'", "'F2'", "'Delete'", "'ContextMenu'", "'F10'"):
        assert key in keys, key
    assert "connectSelected()" in keys and "$('device-edit').click()" in keys and "$('device-remove').click()" in keys
    assert 'id="device-connect-hint"' in html and "'機器を選択すると有効になります'" in source
    assert "$('device-connect').classList.toggle('pilot-button--primary', deviceFirst)" in source
    assert "connectButton.classList.toggle('pilot-button--primary', !deviceFirst)" in source
    assert "'絞り込みを消す'" in source and "'機器を追加'" in source
    assert "送信ゲート" not in html and "端末ログ ①" not in source
    band = block_after(source, "const showBand", 800)
    assert "level === 'info'" in band and "8000" in band
