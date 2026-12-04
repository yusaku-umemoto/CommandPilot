"""秘密ファイルのパスの形を照らす（ADR-0014 決定4。REQ-36）。

一覧（``marks.secret_file.paths``）の形は3種類：
- ``/`` で始まる：絶対のパス（``/etc/shadow``・``/etc/ssh/ssh_host_*_key``・``/etc/NetworkManager/system-connections/*``）
- ``~/`` で始まる：家のフォルダの下（``~/.ssh/id_*``）。``~/X``・``$HOME/X``・``/root/X``・``/home/<利用者>/X``・相対の ``X`` に当てる
  （パスの末尾が ``/X`` か、``X`` そのもの）
- それ以外：どのフォルダでも、ファイルの名前で照らす（``*.key``・``.env``・``.bash_history``）

語のほかに、``名前=値`` の右側（``dd if=/etc/shadow``）も照らす。ワイルドカードや ``$`` を含む語は、フォルダの部分が秘密ファイルのフォルダと
同じで、名前が重なりうるときに当てる（``cat /etc/sh*``）。
"""

from __future__ import annotations

import posixpath
from fnmatch import fnmatchcase

_GLOB_CHARS = "*?[$"


def normalize_path(path: str) -> str:
    """パスを整える（..・.・重なった / をまとめる）。POSIX の決まりで posixpath.normpath は先頭の // を残すので、ここで1つにする。"""
    normalized = posixpath.normpath(path)
    return "/" + normalized.lstrip("/") if normalized.startswith("//") else normalized


def _candidates(text: str) -> list[str]:
    result = [text]
    if "=" in text:
        result.append(text.split("=", 1)[1])
    return [item for item in result if item]


def _strip_relative(path: str) -> str:
    while path.startswith(("./", "../")):
        path = path[2:] if path.startswith("./") else path[3:]
    return path


def _overlap(first: str, second: str) -> bool:
    """名前の形が重なりうるか（片方がワイルドカードを含んでよい）。"""
    return fnmatchcase(first, second) or fnmatchcase(second, first)


def _matches_absolute(candidate: str, pattern: str) -> bool:
    """絶対のパスの形。先頭に何が付いていてもよい（``/mnt/backup/etc/shadow``・``/proc/self/root/etc/shadow`` のような、同じ中身を指す形を見逃さない）。"""
    if candidate.startswith("/"):
        normalized = normalize_path(candidate)
    elif candidate.startswith(("~", "$")):
        return False
    else:
        normalized = "/" + _strip_relative(posixpath.normpath(candidate))
    tail = "*" + pattern
    if fnmatchcase(normalized, tail) or (pattern.endswith("/*") and fnmatchcase(normalized, "*" + pattern[:-2])):
        return True
    if any(char in candidate for char in _GLOB_CHARS):
        cand_dir, cand_base = posixpath.split(normalized)
        pat_dir, pat_base = posixpath.split(pattern)
        same_dir = cand_dir == pat_dir or fnmatchcase(pat_dir, cand_dir) or fnmatchcase(cand_dir, "*" + pat_dir)
        if same_dir and _overlap(pat_base, cand_base):
            return True
    return False


def _matches_home(candidate: str, tail: str) -> bool:
    trimmed = candidate.rstrip("/")
    if fnmatchcase(trimmed, tail) or fnmatchcase(trimmed, "*/" + tail):
        return True
    if tail.endswith("/*") and (fnmatchcase(trimmed, tail[:-2]) or fnmatchcase(trimmed, "*/" + tail[:-2])):
        return True
    if any(char in candidate for char in _GLOB_CHARS):
        cand_dir, cand_base = posixpath.split(trimmed)
        tail_dir, tail_base = posixpath.split(tail)
        if tail_dir and (cand_dir == tail_dir or cand_dir.endswith("/" + tail_dir)) and _overlap(tail_base, cand_base):
            return True
    return False


def _matches_name(candidate: str, pattern: str) -> bool:
    base = candidate.rstrip("/").rsplit("/", 1)[-1]
    return fnmatchcase(base, pattern)


def secret_match(text: str, patterns: tuple[str, ...]) -> str | None:
    """語が、秘密ファイルの形のどれかに当たるか。当たった形を返す。"""
    for candidate in _candidates(text):
        for pattern in patterns:
            if pattern.startswith("/"):
                hit = _matches_absolute(candidate, pattern)
            elif pattern.startswith("~/"):
                hit = _matches_home(candidate, pattern[2:])
            else:
                hit = _matches_name(candidate, pattern)
            if hit:
                return pattern
    return None
