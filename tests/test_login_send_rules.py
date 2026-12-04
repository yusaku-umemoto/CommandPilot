"""ログインの口（秘密を送る口）と、特権のパスワードの答えの口が、決めた場所からだけ呼ばれることを確かめる（REQ-23。ADR-0006・0013・0015）。

- 機器へ秘密を送る口 ``send_login`` を呼んでよいのは、ログインの見張り（terminal/login_watch.py）だけ
- 特権のパスワードの「送る」の答え（``LoginWatch.answer``）を呼んでよいのは、画面のつなぎ（gui/bridge.py の ``privileged_answer``）だけ。
  AI・CLI の引数・依頼のファイルから通せる口は作らない
- ログインの口の知らせへ渡すのは「何を送ったか」の名前だけ（文字そのものは渡さない）
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "commandpilot"


def _calls(attribute: str) -> set[str]:
    """属性の呼び出し（x.attribute(...)）がある src のファイル（src/commandpilot からの相対）。"""
    found: set[str] = set()
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == attribute:
                found.add(path.relative_to(SRC).as_posix())
    return found


def test_only_the_login_watch_calls_the_login_send_port():
    # session.py は同じ名前で送信の口へ渡すだけ（セッションの口 → 送信の口）。呼び出しの元は見張りだけ
    assert _calls("send_login") == {"terminal/login_watch.py", "terminal/session.py"}


def test_only_the_bridge_answers_the_privileged_question():
    callers = _calls("answer")
    assert "terminal/login_watch.py" not in callers
    assert "gui/bridge.py" in callers
    assert not any(name.startswith(("cli/", "flows/", "tools/", "parts/", "llm/", "pilot_call/", "safety/")) for name in callers)
    # watch.answer（特権のパスワードの答え）を呼ぶ場所は、公開の口 privileged_answer の中だけ
    text = (SRC / "gui" / "bridge.py").read_text(encoding="utf-8")
    assert text.count("watch.answer(") == 1 and "def privileged_answer" in text
    assert text.index("watch.answer(") > text.index("def privileged_answer")


def test_nothing_outside_the_gui_and_the_login_watch_builds_a_login_watch_or_a_spec():
    users = set()
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("LoginSpec", "LoginWatch"):
                users.add(path.relative_to(SRC).as_posix())
    # LoginSpec を作る場所は、ログインの見張りへの指定を作る safety/connect/login_spec.py（REQ-38 で gui/credential_use.py から移した）と、端末を開く処理だけ
    assert users <= {"terminal/open_terminal.py", "gui/credential_use.py", "safety/connect/login_spec.py"}, users


def test_the_login_send_sends_only_the_name_to_the_sent_handlers():
    """送った知らせ（端末ログが使う）へ渡すのは、source=login のとき、文字ではなく WHAT_* の名前。"""
    from commandpilot.terminal import sendport

    text = (SRC / "terminal" / "sendport.py").read_text(encoding="utf-8")
    assert "self._notify_sent(LOGIN, item.what)" in text and "self._notify_sent(LOGIN, item.text)" not in text
    assert sendport.LOGIN_WHATS == ("username", "password", "enable")
