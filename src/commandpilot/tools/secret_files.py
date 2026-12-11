"""秘密ファイルを読むコマンドの見分け（ADR-0014 決定4・ADR-0017 決定6）。LLM を使わない、決まった処理だけの部品。

秘密ファイルの小さな一覧：``/etc/shadow``・``/etc/gshadow``・秘密鍵（``~/.ssh/id_*``・``*.key``・``*.pem``）・``.env``・
``~/.aws/credentials``・``.netrc``・``.pgpass``。コマンドの語のどれかが、この一覧のファイルを指していれば、
そのコマンドの出力は LLM に渡さない（承認は増やさず、調査も止めない）。

- コマンドは、シェルの引用符・バックスラッシュの意味に従って語に分ける（``.e"nv"`` は ``.env``）。``| ; & < > ( )`` も語の区切り。
  引用符が閉じていないなど、分けられないときは、引用符と ``\\`` を取り除いて空白と記号で分けた語も見る
- 語は、パスの「.」と重なった「/」と「..」を整理してから判定する（``/etc/./shadow``・``/etc//shadow`` も ``/etc/shadow``）
- ``--file=/etc/shadow`` のように ``=`` がある語は、語全体と ``=`` の後ろの両方を見る
- 変数（``$HOME``）やワイルドカード（``/etc/sha*``）の展開は、ログからは分からないので見ない。公開鍵 ``*.pub`` は秘密ではないので当てない

``cd`` で移った先から見た相対のパス（``cd ~/.ssh; cat id_rsa``）も見る。``/etc/shadow-``・``/etc/shadow.bak``・``/etc/sudoers``・
``/etc/ssh/ssh_host_*_key``・``~/.ssh`` の中の公開用でない名前・``~/.kube/config``・``~/.docker/config.json``・``/etc/wireguard/*`` も秘密とみる
（2026-12-09 のバグ調査の直し）。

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


# .ssh の中で、公開しても困らない名前（それ以外は、名前が自由な秘密鍵かもしれないので秘密とみる。2026-12-09 のバグ調査の直し）
_SHADOW_NAME = re.compile(r"g?shadow(?:[-~]|\.[^/]+)?")
_SSH_PUBLIC_NAMES = frozenset({"known_hosts", "known_hosts.old", "authorized_keys", "authorized_keys2", "config", "rc", "environment"})


def _is_secret_path(word: str) -> bool:
    path = posixpath.normpath(word.replace("\\", "/"))
    if path in (".", "/", ""):
        return False
    name = posixpath.basename(path).lower()
    parent = posixpath.basename(posixpath.dirname(path)).lower()
    if name in (".netrc", ".pgpass"):
        return True
    if _SHADOW_NAME.fullmatch(name):  # /etc/shadow・/etc/shadow-・/etc/shadow~・/etc/shadow.bak など（控え・ロックも。/etc/shadowx は当てない）
        return parent == "etc"
    if name == "sudoers":
        return parent == "etc"
    if parent in ("sudoers.d", "wireguard"):
        return True
    if name.startswith("ssh_host_") and name.endswith("_key"):  # /etc/ssh/ssh_host_rsa_key（公開鍵は .pub で終わる）
        return True
    if name == ".env" or name.startswith(".env."):
        return True
    if name.endswith((".key", ".pem")):
        return True
    if name == "credentials" and parent == ".aws":
        return True
    if name == "config" and parent == ".kube":
        return True
    if name == "config.json" and parent == ".docker":
        return True
    return parent == ".ssh" and not name.endswith(".pub") and name not in _SSH_PUBLIC_NAMES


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
    """コマンドの語が、秘密ファイルを指すものを含むか。

    ``cd /etc && cat shadow`` のように、``cd``・``pushd`` で移った先から見た相対のパスも見る（移った先と語をつないだパスも照らす）。
    """
    cwd: str | None = None
    previous = ""
    for word in _words(command):
        if previous in ("cd", "pushd") and word not in ("-", ";", "&&", "||", "&", "|"):
            cwd = word if word.startswith(("/", "~")) else posixpath.join(cwd or "", word)
        previous = word
        candidates = [word]
        if "=" in word:  # ``--file=/etc/shadow`` のように、=の後ろもパスとして見る
            candidates.append(word.split("=", 1)[1])
        if cwd is not None:
            candidates += [posixpath.join(cwd, item) for item in list(candidates) if item and not item.startswith(("/", "~", "$", "-"))]
        if any(item and _is_secret_path(item) for item in candidates):
            return True
    return False
