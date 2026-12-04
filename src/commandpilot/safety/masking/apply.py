"""CommandPilot から伏せ字を使う口(CommandPilot が書いた。DriftPilot からの写しではない。REQ-03、ADR-0017)。

文字列と「既知の秘密の語」を受け取り、伏せた文字列と伏せる表の指紋を返す。判定は写した Masker(masking.py)に任せる。

伏せ方(1行に1行を返す。行の位置は変わらない):
- 秘密語に当たらない行・表の pass の行: そのまま
- 表の mask に当たった行: 値の位置を `<secret:N>` にする(同じ値は同じ番号。番号はこの1回の呼び出しの中だけで通じ、対応表は返さない)
- 表に無い行(写し元は「送らない」): 行ごと捨て、写し元が作る行の形の印(例: `[top] password …`)に置き換える
- PEM の秘密鍵のブロックと、端末の幅で割れた秘密の行のかたまり: 最初の行を形の印にし、2行目以降は `[場所] …` にする

既知の秘密の語(機器のパスワードそのものなど)は次の3つで守る。
1. 空白を含まない値は、写し元の秘密語に足す(その語を含む行は表に当たらなければ形の印になる)
2. 形の印の中で、既知の秘密の語を含む語(場所のラベルも含む)は `<既知の秘密>` にする
3. 最後の段で、出力全体の中にある4文字以上の既知の秘密の値を、部分の文字列でも `<既知の秘密>` にする
   (大文字・小文字は区別しない。値ごとに当たる範囲を全部集め、重なった範囲は1つにまとめて置き換える(順序に依存しない)。
   空白を含む値は、判定が「そのまま送る」とした行の置き換えと、ここの2回で守る(判定そのものは置き換える前の元の行に当てる)。写した判定器は行の形を作るとき空白・タブの連なりを1つの空白にそろえるので、値の中の空白は
   「空白・タブの1つ以上の連なり」として探す。4文字以上かどうかは渡された元の値の長さで見る。
   改行を含む値は、行の間を改行として探して置き換える。置き換えても改行は消さず、行の位置を保つ。
   改行を含む値の行ごとの部分も、別の値として守る)。
   3文字以下の値はこの段で置き換えない(`xabcx` のような部分の文字列が残る。限界。短い値は偶然の一致が多く、出力が読めなくなるため)

表と判定のコードは写したまま直さない。この口が足すのは上の2・3と、行ごとの出力の組み立てだけ。
"""

import hashlib
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from commandpilot.safety.masking.mask_patterns import MaskingFingerprint, masking_fingerprint
from commandpilot.safety.masking.masking import (
    WRAPPED_SHAPE,
    Masker,
    ancestors_by_indent,
    block_index,
    normalize_words,
    pem_blocks,
    pem_start_shape,
    scope_label,
)

# 既知の秘密の値を置き換える印
KNOWN_SECRET_MARK = "<既知の秘密>"
# この文字数以上の値だけ、出力全体の中で部分の文字列でも置き換える
MIN_PARTIAL_LENGTH = 4
# ブロックの2行目以降の行の形(中身も行頭の語も残さない)
_BLOCK_REST = "…"


@dataclass(frozen=True)
class MaskedText:
    """伏せた文字列と、そのとき使った伏せる表の指紋。"""

    text: str
    fingerprint: MaskingFingerprint


def _value_lines(value: str) -> list[str]:
    """値を行に分ける(出力の文字列と同じく、CRLF・CR は LF にそろえてから分ける)。"""
    return value.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _clean_secrets(known_secrets: Iterable[str]) -> list[str]:
    """既知の秘密の値を整える。空は無視し、文字列でないものはエラー。重複は除く(順序は保つ)。"""
    if isinstance(known_secrets, str | bytes):
        raise TypeError("既知の秘密の語は文字列の並びで渡してください(文字列1つではありません)")
    cleaned: list[str] = []
    for value in known_secrets:
        if not isinstance(value, str):
            raise TypeError(f"既知の秘密の語は文字列にしてください: {type(value).__name__}")
        candidates = [value, value.strip()]
        parts = _value_lines(value)
        if len(parts) > 1:
            # 改行を含む値は、出力でも行ごとに別々に伏せる(改行を消すと行の位置がずれるため、行ごとの部分も守る)
            candidates += [part.strip() for part in parts]
        for candidate in candidates:
            if candidate and candidate not in cleaned:
                cleaned.append(candidate)
    return cleaned


def _mark_words(shape: str, secrets: Sequence[str]) -> str:
    """形の印の中で、既知の秘密の語そのもの(大文字・小文字を問わない)を含む語を `<既知の秘密>` にする。

    場所のラベル(`[interface]` など)も同じ。括弧は残す。4文字以上の値は語の一部でも当たる
    (3文字以下は語が丸ごと同じときだけ。部分の文字列は置き換えない限界は最後の段と同じ)。
    """
    lowered = [s.lower() for s in secrets]
    out: list[str] = []
    for token in shape.split(" "):
        core = token.strip("[]")
        folded = core.lower()
        hit = bool(folded) and any(
            folded == s or (len(s) >= MIN_PARTIAL_LENGTH and s in folded) for s in lowered
        )
        if hit:
            lead = "[" if token.startswith("[") else ""
            tail = "]" if token.endswith("]") else ""
            token = f"{lead}{KNOWN_SECRET_MARK}{tail}"
        out.append(token)
    return " ".join(out)


def _partial_patterns(secrets: Sequence[str]) -> list[re.Pattern[str]]:
    """4文字以上の既知の秘密の値ごとの、出力の中で探す正規表現。

    写した判定器は行の形を作るとき、空白・タブの連なりを1つの空白にそろえる。空白を含む値は、語の間の空白を
    「空白・タブなどの1つ以上の連なり」として探す(値の側も出力の側も、連続した空白やタブでずれても当たる)。
    4文字以上かどうかは、渡された元の値の長さで見る(空白を縮めて数えて対象から外さない)。
    改行を含む値は、行の間を「改行(と前後の空白・空行)」として探す。1つの値の中の行の間だけで、行の外の改行は探さない。
    """
    blank = r"[^\S\n]+"
    line_gap = r"[^\S\n]*\n(?:[^\S\n]*\n)*[^\S\n]*"
    texts: dict[str, None] = {}
    for value in secrets:
        if len(value) < MIN_PARTIAL_LENGTH:
            continue
        segments = [line.split() for line in _value_lines(value)]
        segments = [words for words in segments if words]
        if not segments:
            continue
        joined = [blank.join(re.escape(w) for w in words) for words in segments]
        pattern_text = line_gap.join(joined)
        # 前後の空白つきで渡された値は、その空白も条件にする(広く当たりすぎない)。先頭・末尾の改行も、
        # 改行として探す(空の行区間を捨てて、改行を横方向の空白として探すと一致しなくなる)
        unified = "\n".join(_value_lines(value))
        lead = unified[: len(unified) - len(unified.lstrip())]
        trail = unified[len(unified.rstrip()) :]
        if lead:
            pattern_text = (line_gap if "\n" in lead else blank) + pattern_text
        if trail:
            pattern_text += line_gap if "\n" in trail else blank
        texts[pattern_text] = None
    # 重なった位置を取りこぼさないよう、先読みで全部の開始位置から探す(例: aaaa は aaaaa の先頭からも末尾からも当たる)
    return [re.compile(f"(?=({text}))", re.IGNORECASE) for text in texts]


def _replace_partial(text: str, secrets: Sequence[str]) -> str:
    """出力全体の中の4文字以上の既知の秘密の値を、部分の文字列でも置き換える(大文字・小文字は区別しない)。

    値ごとに当たる範囲を全部集め、重なった範囲は1つにまとめてから置き換える(長い値の一部だけが先に置き換わって
    残りが出ることがない。順序に依存しない)。置き換えても改行は消さず、範囲の中の改行はそのまま残す(行の位置を保つ)。
    """
    spans: list[tuple[int, int]] = []
    for pattern in _partial_patterns(secrets):
        spans.extend(m.span(1) for m in pattern.finditer(text))
    if not spans:
        return text
    spans.sort()
    merged: list[list[int]] = [list(spans[0])]
    for start, end in spans[1:]:
        if start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    out: list[str] = []
    last = 0
    for start, end in merged:
        out.append(text[last:start])
        out.append(re.sub(r"[^\n]+", KNOWN_SECRET_MARK, text[start:end]))
        last = end
    out.append(text[last:])
    return "".join(out)


def _mask_base(text: str, known_secrets: Iterable[str] = ()) -> MaskedText:
    """写した判定と既知の秘密の語だけで伏せる（足しの規則は mask_text が当てる）。"""
    if not isinstance(text, str):
        raise TypeError("伏せる対象は文字列にしてください")
    secrets = _clean_secrets(known_secrets)
    # 写し元の秘密語は空白を含む語を受け付けない。空白・改行を含む値は、判定が「そのまま送る」とした行の置き換えと最後の置き換えの2回で守る(判定は元の行に当てる)
    single_words = [s for s in secrets if len(s.split()) == 1 and s == s.strip()]
    masker = Masker(secret_words=normalize_words(single_words))

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    trailing_newline = normalized.endswith("\n")

    def split_lines(value: str) -> list[str]:
        if value == "":
            return []
        return value[:-1].split("\n") if trailing_newline else value.split("\n")

    lines = split_lines(normalized)
    # 判定(秘密の行・PEM のブロック・割れた行のかたまり)は、置き換える前の元の行に当てる。既知の秘密に「enable secret」や
    # 「-----BEGIN 」のような判定に必要な語を渡されても、従来の伏せ字が外れないようにするため。
    # 写し元の判定は行ごとに形の印へ畳むため、空白・改行を含む値は、元の文字列の上でも置き換えておく。判定が「そのまま送る」とした
    # 行は、その置き換えた行を出す(判定のあとでは行が畳まれて、値の途中が残ることがある)。伏せる・捨てる行は判定の出力を使い、
    # 最後の置き換えで守る。空白を含まない1語の値は秘密語として判定に渡す(その語を含む行を捨てる動きを保つ)。
    # 置き換えても改行は消さないので、行の数は変わらない
    pre_lines = split_lines(_replace_partial(normalized, [s for s in secrets if s not in single_words]))
    assert len(pre_lines) == len(lines)

    ancestors = ancestors_by_indent(lines, masker)
    blocks = block_index(lines, masker)
    pem_starts = {start for start, _ in pem_blocks(lines)}

    out: list[str] = []
    for index, line in enumerate(lines):
        if index in blocks:
            start = blocks[index]
            label = scope_label(ancestors[index])
            if index != start:
                out.append(_mark_words(f"[{label}] {_BLOCK_REST}", secrets))
            elif index in pem_starts:
                out.append(_mark_words(f"[{label}] {pem_start_shape(line)}", secrets))
            else:
                out.append(_mark_words(f"[{label}] {WRAPPED_SHAPE}", secrets))
            continue
        judged = masker.judge(line, ancestors[index])
        if judged.decision == "unsent":
            out.append(_mark_words(judged.shape or "", secrets))
        elif judged.decision in ("plain", "pass") and pre_lines[index] != line:
            out.append(pre_lines[index])
        else:
            out.append(judged.text or "")

    result = "\n".join(out)
    if trailing_newline:
        result += "\n"
    return MaskedText(_replace_partial(result, secrets), masking_fingerprint())


# --- 資料に添える文書のための足しの規則（REQ-72 §4、ADR-0037 決定6）---
# 写した表は直さない（持ち主は DriftPilot）。写した判定が見落とす形を、CommandPilot が書いたこの口で足す。
# 足しの規則の版：規則を変えたら上げる（伏せる表の指紋に入る）
EXTRA_RULES_VERSION = "attach-v1"
EXTRA_RULE_IDS = ("aws-access-key", "secret-key-prefix-sk", "yaml-secret-block")
EXTRA_KEY_MARK = "<秘密の鍵>"
EXTRA_BLOCK_MARK = "<秘密のブロック>"

# AKIA・ASIA に続く 16 文字の英大文字・数字（行の頭でなくても、前後が英数字でなければ当たる）
_AWS_KEY = re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])")
# sk-（sk-ant-・sk-proj- を含む）に続く 20 文字以上。ask-me のような語の一部には当たらない
_SK_KEY = re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_\-]{20,}")
# 秘密の語のキーに続く YAML のブロック（| と >、後ろの - と + と字下げの数字を含む）
_YAML_BLOCK_KEY = re.compile(
    r"^(?P<indent>[ \t]*)(?:-[ \t]+)?[\"']?[\w.\-]*"
    r"(?:password|passwd|passphrase|secret|token|api[_\-]?key|apikey|psk|private[_\-]?key|credential|auth)"
    r"[\w.\-]*[\"']?[ \t]*:[ \t]*[|>][+\-]?\d?[+\-]?[ \t]*(?:#.*)?$",
    re.IGNORECASE,
)


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _mask_yaml_blocks(text: str) -> str:
    """秘密の語のキーに続く YAML のブロックの、より深く字下げした行を全部 `<秘密のブロック>` にする（行の数は変えない）。"""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = list(lines)
    index = 0
    while index < len(lines):
        found = _YAML_BLOCK_KEY.match(lines[index])
        index += 1
        if found is None:
            continue
        key_indent = len(found.group("indent"))
        while index < len(lines) and (not lines[index].strip() or _indent_of(lines[index]) > key_indent):
            if lines[index].strip():
                out[index] = lines[index][: _indent_of(lines[index])] + EXTRA_BLOCK_MARK
            index += 1
    return "\n".join(out)


def _mask_key_tokens(text: str) -> str:
    return _SK_KEY.sub(EXTRA_KEY_MARK, _AWS_KEY.sub(EXTRA_KEY_MARK, text))


def _extra_fingerprint(base: MaskingFingerprint) -> MaskingFingerprint:
    """写しの指紋と、足しの規則の版を合わせた指紋（足しの規則も表の一部として数える）。"""
    digest = hashlib.sha256(f"{base.digest}+{EXTRA_RULES_VERSION}".encode()).hexdigest()[:16]
    return MaskingFingerprint(digest, base.count + len(EXTRA_RULE_IDS))


def mask_text(text: str, known_secrets: Iterable[str] = ()) -> MaskedText:
    """文字列を伏せる。伏せた文字列(行の数は元と同じ)と、伏せる表の指紋を返す。

    known_secrets は機器のパスワードなど、値そのものを伏せたい語の並び。空の文字列は無視する。
    改行は `\\n` にそろえ、元の文字列の最後に改行があれば残す。

    写した判定のほかに、足しの規則（AWS の鍵・sk- の鍵・YAML の秘密のブロック。上の EXTRA_RULE_IDS）を当てる。
    YAML のブロックは、写した判定が先頭の行しか伏せないので、判定の前に当てる。鍵の形は、判定の後の文に当てる。
    指紋は、写しの指紋と足しの規則の版を合わせたもの。
    """
    if not isinstance(text, str):
        raise TypeError("伏せる対象は文字列にしてください")
    base = _mask_base(_mask_yaml_blocks(text), known_secrets)
    return MaskedText(_mask_key_tokens(base.text), _extra_fingerprint(base.fingerprint))


@dataclass(frozen=True)
class MaskCounts:
    """伏せ字の前後の文を比べた件数（確認の画面に出す。中身は持たない）。"""

    values_masked: int  # 値を `<secret:N>` にした行
    lines_dropped: int  # 行ごと送らず、形の印に置き換えた行
    known_secrets: int  # 既知の秘密の語を `<既知の秘密>` にした行
    extra_rules: int  # 足しの規則（鍵の形・YAML のブロック）で伏せた行
    total_lines: int  # 伏せた行の数（上の4つの合計）

    @property
    def any(self) -> bool:
        return self.total_lines > 0


def count_masked(before: str, after: str) -> MaskCounts:
    """伏せ字の前の文と後の文（行の数は同じ）を行ごとに比べ、種類ごとに数える。"""
    old = before.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    new = after.split("\n")
    values = dropped = known = extra = 0
    for was, now in zip(old, new, strict=False):
        if was == now:
            continue
        if EXTRA_KEY_MARK in now or EXTRA_BLOCK_MARK in now:
            extra += 1
        elif KNOWN_SECRET_MARK in now and KNOWN_SECRET_MARK not in was:
            known += 1
        elif "<secret:" in now:
            values += 1
        else:
            dropped += 1
    return MaskCounts(values, dropped, known, extra, values + dropped + known + extra)
