"""AI の欄から頼む設定・画面を開く・使い方の質問（REQ-99）の、手元の言葉の確かめと、解決（``flows/app_action.py``）。画面は開かない。値はすべて架空。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from commandpilot.flows import app_action as flow
from commandpilot.parts import app_ops
from commandpilot.parts.app_ops import AppAction

TESTS_DIR = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- 設定の言葉


@pytest.mark.parametrize("text", [
    "show running-config を送る登録コマンドを作って", "登録コマンド「疎通確認」の説明を直して", "登録コマンドに {{device}} を入れたい", "登録コマンドの {{host}} って何？", "文字を 16 にして", "文字を１６にして",
    "フォントを Menlo にして", "文字の大きさを大きくして", "文字サイズを 14 に", "明るい配色にして", "テーマを変えて", "ダークモードにして", "ライトモードにして",
    "Enter の改行を CRLF にして", "改行を CRLF にして", "文字コードを shift_jis に", "バックスペースを BS にして", "ログの名前を 日付_機器名 にして", "ログの保存先を /var/log/cp にして",
    "接続の既定を変えたい", "デフォルトの文字コードを変えて", "既定の文字コードを euc-jp にして", "端末ログの名前を変えたい",
])
def test_requests_about_the_settings_are_looked_at(text: str):
    assert flow.looks_like_settings_request(text) is True
    assert flow.looks_like_app_request(text) is True


# 接続中のタブの、ふだんの調査の依頼（依頼書：ふだんの調査の依頼が見分けの部品を呼ぶようにならないこと。レビューで当たると分かった文）。
# 偽なら LLM を呼ばず、今までどおり調査へ進む
ORDINARY_INVESTIGATIONS = [
    "デフォルトルートを確認して", "既定のルートを見て", "BGP セッションが切断された原因を調べて", "パッケージをアップデートして", "QoS のプロファイルを確認して",
    "show run の結果をファイルに書き出して", "このファイルの文字コードを調べて", "sshd の設定でパスワード認証を使えるようにして", "ansible の {{ item }} が展開されない原因を調べて",
    "ログに何が出てる？", "nginx のログはどこに出力される？", "ospf の設定はどうすれば直る？", "ntp の設定方法を教えて", "承認待ちのジョブはある？",
    "nginx の設定を確認して", "web01 の nginx が 502 を返す原因を調べて", "インターフェースの状態を見て", "文字化けの原因を調べて", "disk の空きを調べて",
    "このエラーって何？", "このログのエラーって何？", "デフォルトゲートウェイの設定はどうなってる？", "既定のユーザーを調べて", "テーマパークの混雑を教えて",
    "ユーザーの権限を書き出して", "プロファイルの一覧を見たい", "ファームウェアのアップデート方法は？", "設定はどこにある？", "タブ区切りの出力にして", "",
]


@pytest.mark.parametrize("text", ORDINARY_INVESTIGATIONS)
def test_ordinary_investigation_requests_do_not_hit_the_new_words(text: str):
    assert flow.looks_like_settings_request(text) is False
    assert flow.looks_like_screen_request(text) is False
    assert flow.looks_like_usage_request(text) is False
    assert flow.looks_like_app_request(text) is (flow._legacy_app_request(text))  # 新しい言葉は、判定を変えない（今までの言葉で決まる）


@pytest.mark.parametrize("text", [
    "デフォルトルートを確認して", "既定のルートを見て", "BGP セッションが切断された原因を調べて", "パッケージをアップデートして", "QoS のプロファイルを確認して",
    "show run の結果をファイルに書き出して", "このファイルの文字コードを調べて", "sshd の設定でパスワード認証を使えるようにして", "ansible の {{ item }} が展開されない原因を調べて",
    "ログに何が出てる？", "nginx のログはどこに出力される？", "ospf の設定はどうすれば直る？", "ntp の設定方法を教えて", "承認待ちのジョブはある？",
])
def test_the_sentences_the_review_found_do_not_make_the_app_action_part_be_called(text: str):
    assert flow.looks_like_app_request(text) is False


# ---------------------------------------------------------------- 画面の言葉


@pytest.mark.parametrize("text", [
    "API キーを設定したい", "API キーを入れたい", "apiキーを変えて", "承認モードを変えたい", "承認必須にして", "常に許可の一覧を見せて", "常に許可を外して", "LLM プロファイルを切り替えたい",
    "既定のプロファイルを変えたい", "ホストキーを確認したい", "ホスト鍵を消したい", "設定を書き出したい", "設定を取り込みたい", "保存モードを変えて", "アプリのアップデートを確認して",
    "アプリの更新はどこ", "切断して", "切断したい", "この接続を切断してください", "古い SSH を使えるようにして", "レガシー SSH を使いたい", "sw1 のパスワードを変えたい",
    "パスワードを入れたい", "このフォルダで Claude を使えるようにして", "フォルダの設定を開いて", "認証情報を見たい",
])
def test_requests_that_open_a_screen_are_looked_at(text: str):
    assert flow.looks_like_screen_request(text) is True
    assert flow.looks_like_app_request(text) is True


@pytest.mark.parametrize("text", ["ログを調べて", "web01 の証明書の期限を調べて", "ディスクの空きを教えて", ""])
def test_investigation_requests_do_not_hit_the_screen_words(text: str):
    assert flow.looks_like_screen_request(text) is False


def test_a_disconnect_word_alone_is_not_a_screen_request_but_a_short_disconnect_request_is():
    for text in ("BGP セッションが切断された原因を調べて", "切断される原因を教えて", "切断ログを見て"):
        assert flow.looks_like_screen_request(text) is False, text
    assert flow.looks_like_screen_request("切断して") is True and flow.looks_like_screen_request("切断して。") is True


# ---------------------------------------------------------------- 使い方の質問


@pytest.mark.parametrize("text", [
    "ログはどこに保存される？", "ログはどこに保存されますか？", "登録コマンドの使い方を教えて", "登録コマンドの {{host}} って何？", "CommandPilot で機器一覧を取り込む方法は？", "このアプリの承認って何？",
    "AI の欄でできることは？ 使い方を知りたい", "タブはどうやって閉じる？", "設定画面とは？", "端末ログのファイル名の形式はどうやって変える？",
])
def test_a_question_about_using_the_app_needs_both_a_question_word_and_an_app_word(text: str):
    assert flow.looks_like_usage_request(text) is True
    assert flow.looks_like_app_request(text) is True


@pytest.mark.parametrize("text", [
    "このエラーって何？", "nginx の設定を確認して", "このログのエラーって何？", "そのログの意味を教えて", "機器のログの方法を調べて", "サーバーのログはどうすれば読める？",
    "エラーログとは？", "BGP とは？", "web01 にはどうやって疎通すればいい？ 原因を調べて", "ログを見せて", "ログに何が出てる？", "nginx のログはどこに出力される？",
    "ospf の設定はどうすれば直る？", "ntp の設定方法を教えて", "承認待ちのジョブはある？", "設定とは？", "設定はどこにある？",
])
def test_sentences_with_only_one_side_or_about_a_device_log_are_not_usage_questions(text: str):
    assert flow.looks_like_usage_request(text) is False


def test_the_registered_command_word_is_found_in_any_width():
    assert flow.mentions_registered_command("登録コマンドを作って") and flow.mentions_registered_command("これを登録コマンドにして\nshow a\nshow b")
    assert not flow.mentions_registered_command("show version を送って")


# ---------------------------------------------------------------- 貼り付けた一覧の見分けに、新しい言葉を使わない


def test_pasted_output_with_only_the_new_words_still_goes_to_the_investigation_when_connected():
    pasted = "interface Gi0/1\n  description uplink, core\n  speed 1000\nフォントの設定を確認して\n"
    assert flow.looks_like_pasted_list(pasted, connected=True) is False  # 設定・画面・使い方の言葉は、一覧かの見分けに使わない
    api = "ログの保存先を知りたい\na, b, c\nd, e, f\n"
    assert flow.looks_like_pasted_list(api, connected=True) is False


def test_a_registered_command_request_with_list_like_lines_is_the_only_new_case_that_is_a_pasted_list_when_connected():
    text = "次の3行の登録コマンドを作って\nshow a, b\nshow c, d\nshow e, f\n"
    assert flow.looks_like_pasted_list(text, connected=True) is True  # 呼ぶ側が「AI には送っていません」と答える
    assert flow.looks_like_pasted_list("登録コマンドを作って\nshow version\nshow clock", connected=True) is False  # 一覧のような行が無ければ、部品へ


def test_the_legacy_words_still_make_a_list_a_pasted_list_when_connected():
    text = "機器一覧に取り込んで\nsw1, 192.0.2.1\nsw2, 192.0.2.2\n"
    assert flow.looks_like_pasted_list(text, connected=True) is True


# ---------------------------------------------------------------- 現在の試験の文が、新しい言葉に当たらない（調査のまま）


def test_the_investigation_sentences_the_current_tests_ask_do_not_hit_the_new_words():
    """今の試験が頼んでいる文（tests/ の中の ``ASK`` で始まる文字の定数）のうち、今まで操作らしくなかったものは、新しい言葉（設定・画面・使い方）にも当たらない。"""
    found: list[str] = []
    for path in TESTS_DIR.rglob("*.py"):
        if path.name.endswith(("req98.py", "req99.py")) or path.name == "test_app_action.py":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id.startswith("ASK") for t in node.targets):
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    found.append(node.value.value)
    assert len(found) >= 10
    hit = [text for text in found if (flow.looks_like_settings_request(text) or flow.looks_like_screen_request(text) or flow.looks_like_usage_request(text))
           and not flow._legacy_app_request(text)]
    assert hit == []


# ---------------------------------------------------------------- 解決


def lists():
    return flow.build_lists("x", [], [], None, lambda item: True, folders=[("東京",), ("東京", "本社")], folder_allowed=lambda path: True)


def run(actions):
    return flow.resolve(actions, lists(), current_gen=None, tabs_now=lambda gen: None)


def test_the_new_operations_resolve_without_a_tab_or_devices():
    result = run([AppAction(op=app_ops.SET_DISPLAY, font_size=16)])
    assert isinstance(result, list) and result[0].gen is None and result[0].candidates == ()
    both = run([AppAction(op=app_ops.SET_DISPLAY, font_size=16), AppAction(op=app_ops.SET_CONNECT_DEFAULTS, enter="CRLF")])
    assert isinstance(both, list) and [item.action.op for item in both] == [app_ops.SET_DISPLAY, app_ops.SET_CONNECT_DEFAULTS]  # 別の設定どうしは、順に表を出す
    opened = run([AppAction(op=app_ops.OPEN_SCREEN, screen="api_key")])
    assert isinstance(opened, list) and opened[0].action.screen == "api_key"
    asked = run([AppAction(op=app_ops.USAGE_QUESTION)])
    assert isinstance(asked, list)


def test_the_same_settings_operation_twice_in_one_request_is_refused():
    result = run([AppAction(op=app_ops.SET_DISPLAY, font_size=16), AppAction(op=app_ops.SET_DISPLAY, color_scheme="light")])
    assert isinstance(result, flow.Refused) and result.text == flow.TEXT_SAME_SETTING
    twice = run([AppAction(op=app_ops.ADD_COMMAND, new_name="a", body="x"), AppAction(op=app_ops.ADD_COMMAND, new_name="b", body="y")])
    assert isinstance(twice, flow.Refused) and twice.text == flow.TEXT_SAME_SETTING


def test_the_folder_number_of_an_added_command_or_the_folder_settings_screen_becomes_a_path_and_one_outside_the_list_is_refused():
    result = run([AppAction(op=app_ops.ADD_COMMAND, new_name="a", body="x", folder=2)])
    assert isinstance(result, list) and result[0].folder == ("東京", "本社")
    screen = run([AppAction(op=app_ops.OPEN_SCREEN, screen="folder_settings", folder=1)])
    assert isinstance(screen, list) and screen[0].folder == ("東京",)
    outside = run([AppAction(op=app_ops.ADD_COMMAND, new_name="a", body="x", folder=3)])
    assert isinstance(outside, flow.Refused) and "フォルダが、一覧にありません" in outside.text


def test_the_texts_the_caller_shows_for_a_refused_list_like_request_do_not_name_internal_things():
    for text in (flow.TEXT_COMMAND_LIST_NOT_SENT, flow.TEXT_SAME_SETTING):
        assert "app_action" not in text and "AppAction" not in text and text.endswith(("ください", "ません"))
