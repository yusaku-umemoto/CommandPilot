"""秘密ファイルを読むコマンドの見分け（ADR-0014 決定4・ADR-0017 決定6）。LLM を使わない、決まった処理だけの部品。

秘密ファイルの小さな一覧：``/etc/shadow``・``/etc/gshadow``・秘密鍵（``~/.ssh/id_*``・``*.key``・``*.pem``）・``.env``・
``~/.aws/credentials``・``.netrc``・``.pgpass``。コマンドの語のどれかが、この一覧のファイルを指していれば、
そのコマンドの出力は LLM に渡さない（承認は増やさず、調査も止めない）。

- コマンドは、シェルの引用符・バックスラッシュの意味に従って語に分ける（``.e"nv"`` は ``.env``）。``| ; & < > ( )`` も語の区切り。
  引用符が閉じていないなど、分けられないときは、引用符と ``\\`` を取り除いて空白と記号で分けた語も見る
- 語は、パスの「.」と重なった「/」と「..」を整理してから判定する（``/etc/./shadow``・``/etc//shadow`` も ``/etc/shadow``）
- ``--file=/etc/shadow`` のように ``=`` がある語は、語全体と ``=`` の後ろの両方を見る
- 変数（``$HOME``）やワイルドカード（``/etc/sha*``）の展開は、ログからは分からないので見ない。公開鍵 ``*.pub`` は秘密ではないので当てない

これは、コマンドの分類（ADR-0014。一覧は ``safety/rules/*.yaml``）ができる前からある、最小の見分け。分類ができた今は、
ログの調査（``flows/log_secrets.py``）が、この見分けと分類（``secret_file`` の印。利用者が足したルールも）の**両方**を当てる（REQ-92。
この見分けで止まっていたものは、これからも止まる）。この見分けだけでは、``linux.yaml`` の ``secret_file`` の全部と利用者のルールは見ていない。
ログの区切りが「塊」（コマンドの無い区切り）のときは、コマンドが分からないので当てない。
"""

from __future__ import annotations

import posixpath
import re
import shlex

_FALLBACK_SPLIT = re.compile(r"[\s|;&<>()]+")
_QUOTES = re.compile(r"""["'`\\]""")


def _is_secret_path(word: str) -> bool:
    path = posixpath.normpath(word.replace("\\", "/"))
    if path in (".", "/", ""):
        return False
    name = posixpath.basename(path).lower()
    parent = posixpath.basename(posixpath.dirname(path)).lower()
    if name in (".netrc", ".pgpass"):
        return True
    if name in ("shadow", "gshadow"):
        return parent == "etc"
    if name == ".env" or name.startswith(".env."):
        return True
    if name.endswith((".key", ".pem")):
        return True
    if name == "credentials" and parent == ".aws":
        return True
    return parent == ".ssh" and name.startswith("id_") and not name.endswith(".pub")


def _words(command: str) -> list[str]:
    """コマンドの語。シェルの意味で分けた語と、引用符を除いて分けた語（閉じていない引用符への備え）の両方。"""
    words: list[str] = []
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        words.extend(lexer)
    except ValueError:  # 引用符が閉じていない
        pass
    words.extend(word for word in _FALLBACK_SPLIT.split(_QUOTES.sub("", command)) if word)
    return words


def reads_secret_file(command: str) -> bool:
    """コマンドの語が、秘密ファイルを指すものを含むか。"""
    for word in _words(command):
        candidates = [word]
        if "=" in word:  # ``--file=/etc/shadow`` のように、=の後ろもパスとして見る
            candidates.append(word.split("=", 1)[1])
        if any(item and _is_secret_path(item) for item in candidates):
            return True
    return False
