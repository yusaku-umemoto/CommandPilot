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

表と判定のコードは写したまま直さない。この口が足すのは上の2・3と、行ごとの出力の組み立てと、下の上乗せ。

CommandPilot の上乗せ(2026-12-09 のバグ調査。写した判定が見落とす形を、伏せすぎの側に倒して足す。足しの規則の版 attach-v2):
- 形の印は、秘密語・畳んだ印・記号・表の ID・引数の名前・行頭のコマンドの語・日本語の語だけを残し、ほかの語は `…` にする
- 写した判定が「そのまま送る」「pass」「伏せる」とした行に、秘密の名前の `名前: 値`・`名前=値`(`_`・キャメルケース・JSON・YAML・LDIF・
  URL のクエリ)、名前の次の語(`requirepass 値` など・Cisco の略した書き方)、コマンドの秘密の引数、URL の利用者とパスワード、
  /etc/shadow の欄 2・`{SHA}…` のハッシュを当て、値を `<secret:N>` にする。値の終わりがはっきりしない形(閉じない引用符)は行ごと送らない
- 見出しに秘密の列がある表(`|`・CSV・タブ・空白をそろえた表)は、続く行のその列を伏せる(列の位置が合わない行は送らない)
- PuTTY の秘密鍵の本体・Ansible Vault の本体・長い base64 だけの行は `<秘密のブロック>`、幅の狭い折り返しで割れた秘密語の 2 行は送らない
- 既知の秘密は、端末の折り返しで 2 行に割れた形・URL エンコード・シェルのエスケープ・JSON の書き方も探す
- 英小文字のとても長い連なりのある行とハッシュの頭がたくさん並ぶ行は、写した判定(時間が2乗で増える)に渡さず送らない
- 行の数の食い違いは、-O でも消えない検査で例外(MaskingConsistencyError)にする(送らない側)
"""

import hashlib
import json
import re
import urllib.parse
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from commandpilot.safety.masking.fold import fold_word
from commandpilot.safety.masking.mask_patterns import (
    CRYPT_HASH_SCHEMES,
    SECRET_HEADER_NAMES,
    SECRET_WORDS,
    XML_SECRET_NAMES,
    MaskingFingerprint,
    masking_fingerprint,
)
from commandpilot.safety.masking.masking import (
    PEM_BEGIN,
    UNSEEN_SHAPE,
    WRAPPED_SHAPE,
    Masker,
    ancestors_by_indent,
    block_index,
    first_secret_word,
    normalize_words,
    pem_blocks,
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


# --- CommandPilot の上乗せ（2026-12-09 のバグ調査。写した表と判定のコードは直さず、この口で足す）---
# 写した判定が見落とす形を、伏せすぎの側に倒して足す。行の数は変えない。値を伏せるときは、写した判定と同じ記号表（`<secret:N>`）を使う。


class MaskingConsistencyError(RuntimeError):
    """伏せ字の途中で行の数が食い違った（送らない側に倒すため、呼び出し側へ例外で返す。値は文に含めない）。"""


# 値が既に伏せてある印（伏せ直さない。資料の取り込みが付ける［伏せた：秘密の印］・［秘密の可能性］も含む）
_ALREADY_MASKED = re.compile(r"<secret:\d+>|<既知の秘密>|<秘密の鍵>|<秘密のブロック>|［伏せた：[^］]*］|［秘密の可能性］")
# 値として伏せなくてよい語（空・印・真偽・ブロックの記号・YAML のタグ付きのブロック）
_NOT_A_VALUE = re.compile(
    r"(?:\*+|null|none|nil|true|false|~|[|>][+\-]?\d?[+\-]?|!\S+(?:[ \t]+[|>][+\-]?\d?[+\-]?)?)", re.IGNORECASE
)

# 名前（キー）の部分の分け方：`_`・`-`・`.`・空白と、キャメルケースの切れ目（`apiKey`・`olcRootPW`・`PresharedKey`）
_NAME_SPLIT = re.compile(r"[_.\-\s]+|(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
# 最後の部分がこれなら秘密の名前（`DB_PASSWORD`・`ansible_ssh_pass`・`bind_pw`・`GITHUB_PAT`・`wpa_passphrase`）
_NAME_LAST_PARTS = frozenset(
    {
        "password", "passwd", "pass", "pwd", "pw", "passphrase", "passcode", "secret", "token", "credential",
        "credentials", "apikey", "psk", "pat", "community", "sessionid",
    }
)  # fmt: skip
# 最後の部分が key のときは、前の部分がこれなら秘密ではない（公開鍵・データベースの鍵など）
_PUBLIC_KEY_PARTS = frozenset({"public", "pub", "primary", "foreign", "sort", "partition", "hash", "range", "unique", "group", "host"})
# 区切りを除いた名前の終わりがこれなら秘密の名前（`userPassword`・`PGPASSWORD`・`olcRootPW`・`requirepass`・`JSESSIONID`）
_NAME_ENDINGS = (
    "password", "passwd", "passphrase", "secret", "token", "apikey", "sessionid", "privatekey", "presharedkey",
    "secretkey", "accesskey", "authkey", "rootpw", "bindpw", "requirepass", "masterauth", "community",
    "credentials", "credential", "passcode",
)  # fmt: skip
# 日本語の名前（全角の英字は見ない。DriftPilot ADR-0143 決定4 のまま）
_JA_SECRET_NAMES = ("パスワード", "パスフレーズ", "暗証番号", "秘密鍵", "共有鍵", "事前共有鍵")


def _name_parts(name: str) -> list[str]:
    return [part.lower() for part in _NAME_SPLIT.split(name.strip("\"'")) if part]


def _secret_name(name: str) -> bool:
    """キーの名前が秘密を示すか（`名前: 値`・`名前=値`・`-名前 値` の名前）。大文字・小文字を問わない。"""
    if name in _JA_SECRET_NAMES:
        return True
    parts = _name_parts(name)
    if not parts:
        return False
    joined = "".join(parts)
    if parts[-1] in _NAME_LAST_PARTS or "secret" in parts or joined.endswith(_NAME_ENDINGS):
        return True
    return parts[-1] == "key" and len(parts) >= 2 and parts[-2] not in _PUBLIC_KEY_PARTS


# `名前: 値`・`名前:: 値`（LDIF）・`名前=値`・`名前 = 値`・`"名前": "値"`・`名前": "値"`（前の引用符が欠けた形）・URL のクエリの `?名前=値&`
_KV_EXTRA = re.compile(
    r"""(?<![^\s{,(\[;?&"'])(?P<q1>["']?)(?P<name>[A-Za-z_][A-Za-z0-9_.\-]*|"""
    + "|".join(_JA_SECRET_NAMES)
    + r""")(?P<q2>["']?)(?P<sep>[ \t]*(?:::?|=|：)[ \t]*)"""
)


def _quoted_end(text: str, start: int, quote: str) -> int | None:
    """start（引用符の次）から、`\\` で逃がしていない同じ引用符の位置。閉じなければ None。"""
    pos = start
    while pos < len(text):
        if text[pos] == "\\":
            pos += 2
            continue
        if text[pos] == quote:
            return pos
        pos += 1
    return None


def _kv_spans(text: str) -> tuple[list[tuple[int, int]], bool]:
    """秘密の名前の `名前: 値`・`名前=値` の値の範囲と、値の終わりがはっきりしない形（閉じない引用符）があったか。"""
    spans: list[tuple[int, int]] = []
    pos = 0
    while True:
        m = _KV_EXTRA.search(text, pos)
        if m is None:
            return spans, False
        pos = m.end()
        name, sep = m.group("name"), m.group("sep")
        if not _secret_name(name) or pos >= len(text):
            continue
        if text[pos] == "=" or text[pos] == ":":  # `==` の比較・`:::` など
            continue
        start = pos
        if text[start] in "\"'":
            close = _quoted_end(text, start + 1, text[start])
            if close is None:
                return spans, True
            start, end = start + 1, close
            pos = close + 1
        elif sep.strip() == "=" and sep == "=":
            query = m.start() > 0 and text[m.start() - 1] in "?&"
            end = start
            while end < len(text) and not text[end].isspace() and not (query and text[end] in "&#"):
                end += 1
            pos = end
        elif "=" in sep or (
            not (m.group("q1") or m.group("q2") or "{" in text[: m.start()])
            and (sep != sep.rstrip() or not text[: m.start()].strip())
        ):
            end = len(text.rstrip())  # `名前 = 値`（INI・WireGuard）と YAML の `名前: 値`（行の頭か `:` の後ろに空白）は行の終わりまで
            pos = end
        else:
            end = start  # JSON などの引用符の無い値は `,`・`}`・`]`・空白の前まで
            while end < len(text) and text[end] not in ",}]" and not text[end].isspace():
                end += 1
            pos = end
        value = text[start:end]
        if end > start and not _NOT_A_VALUE.fullmatch(value.strip()):
            spans.append((start, end))


# 空白で区切った語の、次の語を伏せる秘密の語（写した秘密語に無いもの。区切りの無い1語）
_DIRECTIVE_WORDS = frozenset(
    {
        "token", "pw", "pwd", "apikey", "credentials", "requirepass", "masterauth", "rootpw", "bindpw",
        "rocommunity", "rwcommunity", "rocommunity6", "rwcommunity6", "trapcommunity", "authtoken",
    }
)  # fmt: skip
# 区切りのある名前でも、次の語を伏せない最後の部分（`send-community` は BGP の普通の設定。`GITHUB_PAT` は `名前=値` だけで見る）
_DIRECTIVE_SKIP_LAST = frozenset({"community", "pat"})
_INITIAL_FOLDED = frozenset(word.lower() for word in SECRET_WORDS)
_PLAIN_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-]*")
_TOKEN = re.compile(r"\S+")
_TYPE_DIGIT = re.compile(r"\d")
# ファイルのパスの値（`ca-key /Common/dtca.key`）。鍵の値ではなく置き場所なので伏せない
_PATH_VALUE = re.compile(r"(?:/|~/|\./)[\w.\-]+(?:/[\w.\-]+)*(?:/|\.[A-Za-z0-9]{1,5})")


def _token_value(tokens: list[re.Match[str]], index: int) -> tuple[int, int] | None:
    """語の並びの index の語（と、それが種類の数字 1 桁なら次の語まで）の範囲。引用符で囲まれていれば中だけ。"""
    if index >= len(tokens):
        return None
    first = tokens[index]
    # 種類の数字 1 桁と、写した秘密語の種類の語（`ENC`・`md5` など）は飛ばして、その次の語を値とみなす
    while (_TYPE_DIGIT.fullmatch(first.group()) or first.group().lower() in _INITIAL_FOLDED) and index + 1 < len(tokens):
        index += 1
        first = tokens[index]
    start, end = first.start(), first.end()
    word = first.group()
    if len(word) >= 2 and word[0] in "\"'" and word[-1] == word[0]:
        start, end = start + 1, end - 1
    if end <= start or _NOT_A_VALUE.fullmatch(word) or _PATH_VALUE.fullmatch(word):
        return None
    return start, end


def _directive_spans(text: str) -> list[tuple[int, int]]:
    """`requirepass 値`・`wpa-passphrase 値`・`ipsec auth-key 値`・`Token 値` の値の範囲（次の語）。"""
    spans: list[tuple[int, int]] = []
    tokens = list(_TOKEN.finditer(text))
    for index, token in enumerate(tokens):
        word = token.group()
        if not _PLAIN_NAME.fullmatch(word):
            continue
        lowered = word.lower()
        if lowered in _INITIAL_FOLDED:  # 写した秘密語の行は写した判定が受け持つ（pass の判定を変えない）
            continue
        compound = bool(re.search(r"[_\-]|[a-z][A-Z]", word))
        parts = _name_parts(word)
        if not parts:  # `_` だけの語など
            continue
        skipped = parts[-1] in _DIRECTIVE_SKIP_LAST or parts[-1].endswith("community")  # `import-extcommunity` も普通の設定
        if not (lowered in _DIRECTIVE_WORDS or (compound and _secret_name(word) and not skipped)):
            continue
        if index + 1 < len(tokens) and re.fullmatch(r"[=:：]+", tokens[index + 1].group()):
            continue  # `名前 = 値` は名前と値の形(_kv_spans)が受け持つ
        value = _token_value(tokens, index + 1)
        if value is not None and lowered == "token" and not re.search(r"[0-9A-Z]", text[value[0] : value[1]]):
            continue  # `token bucket` のような普通の語。トークンの値は数字か英大文字を含むものだけ見る
        if value is not None and not (lowered in ("pw", "pwd") and text[value[0]] == "-"):
            spans.append(value)
    return spans


# Cisco の略した書き方（`ena sec 値`・`usern admin pass 値`・`snmp-server comm 値 ro`）。プロンプト（`R1(config)#`）は外して見る
_CISCO_PROMPT = re.compile(r"^\s*[\w.\-]+(?:\([\w\-]+\))?[#>]\s*")


def _is_prefix(word: str, full: str, minimum: int) -> bool:
    return minimum <= len(word) <= len(full) and full.startswith(word.lower())


def _cisco_spans(text: str) -> list[tuple[int, int]]:
    prompt = _CISCO_PROMPT.match(text)
    offset = prompt.end() if prompt else 0
    tokens = list(_TOKEN.finditer(text, offset))
    words = [t.group() for t in tokens]
    if len(words) < 3:
        return []
    rest_after = None
    if _is_prefix(words[0], "enable", 2) and (_is_prefix(words[1], "secret", 1) or _is_prefix(words[1], "password", 1)):
        rest_after = 1
    elif _is_prefix(words[0], "username", 4):
        rest_after = next(
            (i for i in range(2, len(words)) if _is_prefix(words[i], "password", 3) or _is_prefix(words[i], "secret", 3)),
            None,
        )
    elif _is_prefix(words[0], "snmp-server", 6) and _is_prefix(words[1], "community", 3):
        return [(tokens[2].start(), tokens[2].end())]
    if rest_after is None or rest_after + 1 >= len(tokens):
        return []
    return [(tokens[rest_after + 1].start(), len(text.rstrip()))]  # 値の後ろ（種類の数字・レベル）もまとめて伏せる


# コマンドの秘密の引数（写した COMMAND_SECRET_OPTIONS に無いもの）。(コマンドの語, 引数, 伏せ方, 続け書きを認めるか)
# 伏せ方: all = 値の全部 / after-percent = 値の最初の `%` より後ろ（smbclient の `-U 利用者%値`）
_SNMP_COMMANDS = (
    "snmpwalk", "snmpget", "snmpset", "snmpbulkwalk", "snmpbulkget", "snmpgetnext", "snmptrap", "snmpinform",
    "snmptable", "snmpdf", "snmpstatus", "snmpnetstat", "snmpdelta", "snmptest", "snmpusm", "snmpvacm",
)  # fmt: skip
_MYSQL_COMMANDS = ("mysql", "mysqldump", "mysqladmin", "mariadb", "mariadb-dump", "mysqlimport", "mysqlshow", "mysqlcheck")
_LOGIN_COMMANDS = ("docker", "podman", "nerdctl", "buildah", "skopeo", "helm", "oc", "az", "cf")
_LDAP_COMMANDS = ("ldapsearch", "ldapadd", "ldapmodify", "ldapdelete", "ldappasswd", "ldapwhoami", "ldapcompare", "ldapmodrdn", "ldapexop")
_EXTRA_COMMAND_OPTIONS: tuple[tuple[tuple[str, ...], str, str, bool], ...] = (
    (_MYSQL_COMMANDS, "-p", "all", True),
    (_LOGIN_COMMANDS, "-p", "all", False),  # `login` の語があるときだけ(`docker run -p 8080:80` はポート)
    (("useradd", "usermod", "adduser"), "-p", "all", False),
    (_SNMP_COMMANDS, "-c", "all", True),
    (_SNMP_COMMANDS, "-A", "all", True),
    (_SNMP_COMMANDS, "-X", "all", True),
    (("smbclient", "rpcclient", "smbmap", "smbcacls", "smbget", "nmblookup", "net"), "-U", "after-percent", True),
    (("smbclient", "rpcclient", "smbmap", "smbcacls", "smbget"), "--user", "after-percent", False),
    (("openssl",), "-passin", "all", False),
    (("openssl",), "-passout", "all", False),
    (("openssl",), "-pass", "all", False),
    (("openssl",), "-k", "all", False),
    (_LDAP_COMMANDS, "-w", "all", True),
    (("ldappasswd",), "-s", "all", False),
    (("ipmitool",), "-P", "all", True),
    (("sqlcmd", "bcp", "isql", "osql"), "-P", "all", True),
    (("mongo", "mongosh", "mongodump", "mongorestore", "mongoexport", "mongoimport"), "-p", "all", False),
    (("zip", "unzip", "zipcloak"), "-P", "all", True),
    (("7z", "7za", "7zr", "rar", "unrar"), "-p", "all", True),
    (("rdesktop",), "-p", "all", True),
    (("xfreerdp", "wlfreerdp", "sdl-freerdp"), "/p:", "all", True),
)
# どのコマンドでも、値を取る秘密の名前の引数（`-password 値`・`-pw 値`・`--apikey 値`・`-pass:値`・`/password:値`）
_OPTION_WORD = re.compile(r"(?P<dash>--?|/)(?P<name>[A-Za-z][A-Za-z0-9_\-]*)(?P<sep>[=:]?)")
_COMMAND_LEAD_EXTRA = re.compile(r"""^.*[|;&(`"'=]""")
# 標準入力からパスワードを読むコマンド（`echo 値 | sudo -S …`・`echo 値 | passwd --stdin`・`… <<< 値`）
_STDIN_SECRET_COMMANDS = frozenset({"chpasswd", "smbpasswd", "kinit", "cryptsetup", "passwd"})
_SEGMENT_END = frozenset({"|", "||", ";", "&&", "&", ">", ">>", "2>", "2>&1", "<", "<<<"})


def _command_name(word: str) -> str:
    return _COMMAND_LEAD_EXTRA.sub("", word).rsplit("/", 1)[-1].rsplit("\\", 1)[-1].lower()


def _option_value(text: str, start: int) -> tuple[int, int] | None | bool:
    """引数の値の範囲。値が無いなら None、閉じない引用符なら True（はっきりしない形）。引用符は中だけ。"""
    if start >= len(text) or text[start].isspace():
        return None
    if text[start] in "\"'":
        close = _quoted_end(text, start + 1, text[start])
        if close is None:
            return True
        return (start + 1, close) if close > start + 1 else None
    end = start
    while end < len(text) and not text[end].isspace():
        end += 1
    return start, end


def _command_spans(text: str) -> tuple[list[tuple[int, int]], bool]:
    """コマンドの秘密の引数・標準入力のパスワード・決まった位置のパスワードの範囲と、はっきりしない形があったか。"""
    spans: list[tuple[int, int]] = []
    tokens = list(_TOKEN.finditer(text))
    names = [_command_name(t.group()) for t in tokens]
    seen: dict[str, int] = {}
    for index, name in enumerate(names):
        seen.setdefault(name, index)

    def take(start: int, mode: str) -> bool:
        value = _option_value(text, start)
        if value is True:
            return True
        if value is None or value is False:
            return False
        begin, end = value
        if mode == "after-percent":
            percent = text.find("%", begin, end)
            if percent < 0:
                return False
            begin = percent + 1
        if begin < end and text[begin] != "-":
            spans.append((begin, end))
        return False

    for index, token in enumerate(tokens):
        word = token.group()
        following = tokens[index + 1] if index + 1 < len(tokens) else None
        for commands, option, mode, attached in _EXTRA_COMMAND_OPTIONS:
            if not any(seen.get(c, index) < index for c in commands):
                continue
            if commands is _LOGIN_COMMANDS and seen.get("login", index) >= index:
                continue
            if word == option:
                if following is not None and take(following.start(), mode):
                    return [], True
            elif attached and word.startswith(option) and len(word) > len(option) and not word.startswith("--"):
                if take(token.start() + len(option), mode):
                    return [], True
        option_word = _OPTION_WORD.fullmatch(word) or _OPTION_WORD.match(word)
        if option_word is not None and index > 0:
            name = option_word.group("name")
            is_secret = name.lower() in ("p", "pass", "password", "pwd", "pw", "passwd") if option_word.group("dash") == "/" else (
                len(name) >= 2 and _secret_name(name) and _name_parts(name) != ["key"]
            )
            if is_secret:
                end_of_name = token.start() + option_word.end()
                if option_word.group("sep") and end_of_name < token.end():
                    if take(end_of_name, "all"):
                        return [], True
                elif option_word.end() == len(word) and following is not None and option_word.group("dash") != "/":
                    if take(following.start(), "all"):
                        return [], True
    # `echo 値 | sudo -S …`・`printf 値 | passwd --stdin`・`echo 値 | docker login --password-stdin`
    for index, name in enumerate(names):
        if name not in ("echo", "printf"):
            continue
        pipe = next((j for j in range(index + 1, len(tokens)) if tokens[j].group() == "|"), None)
        if pipe is None or pipe + 1 >= len(tokens):
            continue
        reader = names[pipe + 1]
        rest = [t.group() for t in tokens[pipe + 1 :]]
        stdin_flags = any(w in ("--stdin", "--password-stdin") or re.fullmatch(r"-[A-Za-z]*S[A-Za-z]*", w) for w in rest[1:])
        if reader in _STDIN_SECRET_COMMANDS or (reader in ("sudo", "docker", "podman", "helm", "nerdctl", "vault") and stdin_flags):
            values = [t for t in tokens[index + 1 : pipe] if t.group() not in ("-e", "-n", "-ne", "-en")]
            if values:
                spans.append((values[0].start(), values[-1].end()))
    for index, token in enumerate(tokens):  # `chpasswd <<< 'a:値'`・`sudo -S ls <<< 値`
        if token.group() == "<<<" and index + 1 < len(tokens) and any(
            n in _STDIN_SECRET_COMMANDS or n == "sudo" for n in names[:index]
        ):
            spans.append((tokens[index + 1].start(), tokens[index + 1].end()))
    if "chpasswd" in names:  # `利用者:値` の形の語の、`:` より後ろ
        for token in tokens:
            m = re.fullmatch(r"""["']?[^\s:"']+:(?P<pw>[^\s"']+)["']?""", token.group())
            if m is not None:
                spans.append((token.start() + m.start("pw"), token.start() + m.end("pw")))
    spans.extend(_positional_spans(tokens, names))
    return spans, False


def _positional_spans(tokens: list[re.Match[str]], names: list[str]) -> list[tuple[int, int]]:
    """決まった位置にパスワードを書くコマンド（htpasswd -b・net use・net user・com2sec・createUser・wpa_passphrase など）。"""
    spans: list[tuple[int, int]] = []
    words = [t.group() for t in tokens]

    def positional(after: int) -> list[int]:
        out: list[int] = []
        for j in range(after + 1, len(words)):
            if words[j] in _SEGMENT_END:
                break
            if not words[j].startswith("-"):
                out.append(j)
        return out

    def add(j: int) -> None:
        span = _token_value(list(tokens), j)
        if span is not None and not words[j].startswith(("/", "*")):
            spans.append(span)

    for index, name in enumerate(names):
        if name == "htpasswd":
            flags = "".join(w[1:] for w in words[index + 1 :] if w.startswith("-") and not w.startswith("--"))
            args = positional(index)
            if "b" in flags:
                want = 1 if "n" in flags else 2
                if len(args) > want:
                    add(args[want])
        elif name == "net" and index + 1 < len(words):
            sub = words[index + 1].lower()
            args = positional(index + 1)
            if sub == "use":
                unc = next((k for k, j in enumerate(args) if words[j].startswith("\\\\")), None)
                if unc is not None and unc + 1 < len(args):
                    add(args[unc + 1])
            elif sub == "user" and len(args) >= 2:
                add(args[1])
        elif name in ("com2sec", "com2sec6") and index == 0:
            args = positional(index)
            if len(args) >= 3:
                add(args[-1])
        elif name in ("trapsink", "trap2sink", "informsink") and index == 0:
            args = positional(index)
            if len(args) >= 2:
                add(args[1])
        elif name == "createuser" and index == 0:
            for j in range(index + 1, len(words) - 1):
                if re.fullmatch(r"(?i)MD5|SHA(?:-?\d+)?|DES|AES(?:-?\d+)?", words[j]):
                    add(j + 1)
        elif name == "wpa_passphrase" and index == 0:
            args = positional(index)
            if len(args) >= 2:
                add(args[-1])
    return spans


# URL の利用者とパスワード（大文字のスキーム・空の利用者名を含む）と、スキームの無い `利用者:値@ホスト`
_URL_CREDENTIAL = re.compile(r"(?i)\b[a-z][a-z0-9+.\-]*://(?P<user>[^/\s:@]*):(?P<pw>[^/\s@]+)@")
_BARE_CREDENTIAL = re.compile(
    r"(?<![\w/.:@%\-])(?P<user>[A-Za-z0-9][A-Za-z0-9._\-]*):(?P<pw>[^\s/@:\"']+)@(?P<host>[A-Za-z0-9][A-Za-z0-9.\-]*)"
)
_BARE_USER_SKIP = frozenset({"mailto", "from", "to", "cc", "bcc", "email", "mail", "e-mail", "reply-to", "sender"})
# /etc/shadow の行（方式の印が無くても欄 2 を伏せる）。鍵のかかった・無効の印だけの欄は伏せない
_SHADOW_LINE = re.compile(r"^\s*[A-Za-z_][\w.\-]*\$?:(?P<hash>[^:\s]+):\d*:\d*:\d*:\d*:\d*:\d*:[^:]*$")
_SHADOW_NO_HASH = frozenset({"*", "!", "!!", "x", "!*", "*LK*", "NP", "LK"})
# htpasswd・LDAP の `{SHA}…` の形のハッシュ（行のどこにあっても）
_BRACE_HASH = re.compile(
    r"(?i)(?<![\w])\{(?:SSHA|SHA|SHA256|SSHA256|SHA384|SSHA384|SHA512|SSHA512|MD5|SMD5|CRYPT|PBKDF2[\w\-]*|ARGON2)\}[^\s:,'\"]+"
)


def _misc_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for m in _URL_CREDENTIAL.finditer(text):
        spans.append(m.span("pw"))
    for m in _BARE_CREDENTIAL.finditer(text):
        if m.group("user").lower() not in _BARE_USER_SKIP and "://" not in text[max(0, m.start() - 3) : m.start()]:
            spans.append(m.span("pw"))
    shadow = _SHADOW_LINE.match(text)
    if shadow is not None and shadow.group("hash") not in _SHADOW_NO_HASH:
        spans.append(shadow.span("hash"))
    spans.extend(m.span() for m in _BRACE_HASH.finditer(text))
    return spans


def _extra_line_spans(text: str) -> list[tuple[int, int]] | None:
    """1行の、足しの規則で伏せる値の範囲（重なりはまとめる）。値の終わりがはっきりしない形があれば None（行ごと送らない）。"""
    kv, vague_kv = _kv_spans(text)
    commands, vague_command = _command_spans(text)
    if vague_kv or vague_command:
        return None
    spans = sorted([*kv, *commands, *_directive_spans(text), *_cisco_spans(text), *_misc_spans(text)])
    merged: list[list[int]] = []
    for start, end in spans:
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def _apply_spans(text: str, spans: Sequence[tuple[int, int]], masker: Masker) -> str:
    """範囲の値を記号にする（同じ値は同じ記号）。範囲の中が既に印だけなら、そのまま残す。"""
    out: list[str] = []
    last = 0
    for start, end in spans:
        value = text[start:end]
        if not value.strip() or _ALREADY_MASKED.fullmatch(value.strip()):
            continue
        if _ALREADY_MASKED.search(value):  # 印をまたぐ範囲は、印の外の部分だけを伏せる(空白と種類の数字 1 桁は残す)
            pieces = _ALREADY_MASKED.split(value)
            marks = _ALREADY_MASKED.findall(value)
            parts: list[str] = []
            for i, piece in enumerate(pieces):
                core = piece.strip()
                if core and not _TYPE_DIGIT.fullmatch(core):
                    lead = piece[: len(piece) - len(piece.lstrip())]
                    piece = lead + masker.symbols.symbol(core) + piece[len(lead) + len(core) :]
                parts.append(piece + (marks[i] if i < len(marks) else ""))
            value_out = "".join(parts)
        else:
            value_out = masker.symbols.symbol(value)
        out.append(text[last:start])
        out.append(value_out)
        last = end
    out.append(text[last:])
    return "".join(out)


# --- 送らない行の形の印（値を残さない）---
# 写した判定の形の印は、秘密語より前の語（最大 8 語）を fold_word で畳んだだけで残すので、値が出ることがある。
# この口では、秘密になりえない語（秘密語そのもの・畳んだ印・記号・表の ID・引数の名前・行頭のコマンドの語）だけを残し、ほかは `…` にする
_FOLD_MARKS = frozenset({"<num>", "<ipv4>", "<mac>", "<range>", "<hash>", "<長い語>", "…", UNSEEN_SHAPE, WRAPPED_SHAPE, KNOWN_SECRET_MARK})
_SAFE_SHAPE_TOKEN = re.compile(
    r"(?:UNS|GH|MSK|LP)-\d+"  # 表・形の ID
    r"|--[a-z][a-z\-]*|-[A-Za-z]"  # 引数の名前（値の続け書きは残さない）
    r"|\$[\w\-]+\$…"  # ハッシュの記録の語
    r"|[A-Za-z_][\w.\-]*=…"  # `名前=…`
    r"|[|&;<>#$=:!*()\-]+"  # 記号だけ
)
_SHAPE_COMMAND = re.compile(r"[a-z][a-z0-9\-]{0,31}")
# ASCII でない文字を含み、英数字の連なりが 3 文字以下だけの語（日本語の説明の語。`4回目の検索`・`（3回）を超えました。AI`）。
# パスワードは英数字で作るのがふつうなので残す（全角の英字の値は見ない。ADR-0143 決定4 と同じ限界）
_LONG_ASCII_RUN = re.compile(r"[A-Za-z0-9]{4,}")
_HEADER_NAME_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9\-]*:")
_HEADER_NAMES_LOWER = frozenset(name.lower() for name in SECRET_HEADER_NAMES)


def _safe_label_word(word: str) -> bool:
    """場所のラベルの語（祖先の行の先頭の語）を残してよいか。値に見える語（畳むとハッシュになる語・英大小文字と数字の混じった長い語）は残さない。"""
    if not word:
        return True
    if fold_word(word) == "<hash>" or any(c in word for c in "\"'=`"):
        return False
    return not (len(word) >= 8 and any(c.isdigit() for c in word) and any(c.isupper() for c in word) and any(c.islower() for c in word))


def _shape_words(words: Sequence[str], secret_words: frozenset[str], *, first_is_command: bool) -> list[str]:
    folded = {w.lower() for w in secret_words}
    out: list[str] = []
    for position, word in enumerate(words):
        tag = re.fullmatch(r"<([A-Za-z][\w\-]*)>", word)
        safe = (
            word in _FOLD_MARKS
            or word in secret_words
            or (tag is not None and (tag.group(1) in secret_words or tag.group(1) in XML_SECRET_NAMES or tag.group(1).lower() in folded))
            or _SAFE_SHAPE_TOKEN.fullmatch(word) is not None
            or (
                any(ord(c) > 127 for c in word)
                and _LONG_ASCII_RUN.search(word) is None
                and not any(c in word for c in "\"'`")
            )
            or (
                _HEADER_NAME_TOKEN.fullmatch(word) is not None
                and (word[:-1].lower() in _HEADER_NAMES_LOWER or _secret_name(word[:-1]) or word[:-1].rsplit("-", 1)[-1].lower() in _NAME_LAST_PARTS)
            )
            or (first_is_command and position == 0 and _SHAPE_COMMAND.fullmatch(word) is not None)
        )
        token = word if safe else "…"
        if token == "…" and out and out[-1] == "…":
            continue
        out.append(token)
    return out


def _sanitize_shape(shape: str, label: str, secret_words: frozenset[str]) -> str:
    """写した判定の形の印 `[場所] 語 …` から、値になりうる語を `…` にする（場所のラベルも見る）。"""
    prefix = f"[{label}] "
    body = shape[len(prefix) :] if shape.startswith(prefix) else shape
    safe_label = " ".join(w if _safe_label_word(w) else "…" for w in label.split(" "))
    words = _shape_words(body.split(), secret_words, first_is_command=True)
    return f"[{safe_label}] " + (" ".join(words) if words else "…")


def _pem_shape(line: str, label: str, secret_words: frozenset[str]) -> str:
    """PEM の開始行の形。`-----BEGIN` より前の語は形の印と同じ決まりで残し、ラベルは英大文字・数字・空白のときだけ残す。"""
    body = line.strip()
    head, _, rest = body.partition(PEM_BEGIN)
    kind = rest.split("-----", 1)[0]
    if not re.fullmatch(r"[A-Z0-9 ]{0,40}", kind):
        kind = "…"
    words = _shape_words([fold_word(w) for w in head.split()], secret_words, first_is_command=True)
    safe_label = " ".join(w if _safe_label_word(w) else "…" for w in label.split(" "))
    return " ".join([f"[{safe_label}]", *words, f"{PEM_BEGIN}{kind}-----", "…"])


# --- 複数の行にまたがる形 ---
# パスワードのハッシュの頭（写した CRYPT_HASH と同じ方式の一覧）。写した正規表現は、1行にこの頭がたくさん並ぶと
# 時間が2乗で増える（`$6$` を 32000 回並べた 96KB の行で数十秒）。頭の数がこれを超える行は、写した判定に渡さず送らない
_HASH_HEAD = re.compile(r"(?<![A-Za-z0-9_])\$(?:" + "|".join(CRYPT_HASH_SCHEMES) + r")\$")
_MAX_HASH_HEADS = 32
# 写した形の一覧の UNS-09（`.*[a-z]+://…`）も、英小文字の長い連なりで時間が2乗で増える（96KB の1行で十数秒）。
# 英小文字がこれ以上続く行も写した判定に渡さず送らない（空白のある普通の長い文や日本語の長い文は渡す）
_LONG_LOWER_RUN = re.compile(r"[a-z]{16384,}")
# PuTTY の秘密鍵（`Private-Lines: N` の後ろの N 行）・Ansible Vault の本体・PEM の印の無い長い base64 だけの行
_PUTTY_PRIVATE = re.compile(r"^\s*Private-Lines:\s*(\d{1,4})\s*$")
_VAULT_HEAD = re.compile(r"\$ANSIBLE_VAULT;")
_HEX_LINE = re.compile(r"\s*[0-9A-Fa-f]+\s*")
_BASE64_LINE = re.compile(r"\s*[A-Za-z0-9+/]{40,}={0,2}\s*")
# 表の見出しとして見ない列の名前（値が方式の名前などで、伏せると普通の show が読めなくなる）
_COLUMN_SKIP = frozenset({"cipher", "authtype", "snmp", "md5", "sha256", "sha512", "plain", "plaintext", "ciphertext", "blob"})
_COLUMN_PIECES = re.compile(r"[_\-\s]+")
_HEADER_CELL = re.compile(r"[A-Za-z][\w .\-/()#%]{0,29}")
# 表の続きとして見ないプロンプトの行（`R1#show …`・`user@host:~$ ls`）
_PROMPT_LINE = re.compile(r"^\s*[\w.\-@():~/\[\]]{1,64}[#>$%]\s?\S")


def _hazard_lines(lines: Sequence[str]) -> set[int]:
    """写した判定で時間がかかりすぎる行（英小文字のとても長い連なりのある行・ハッシュの頭がたくさん並ぶ行）。"""
    return {
        i
        for i, line in enumerate(lines)
        if _LONG_LOWER_RUN.search(line) is not None
        or (line.count("$") > _MAX_HASH_HEADS * 2 and len(_HASH_HEAD.findall(line)) > _MAX_HASH_HEADS)
    }


def _block_lines(lines: Sequence[str]) -> set[int]:
    """足しの規則で中身ごと `<秘密のブロック>` にする行（PuTTY の秘密鍵の本体・Ansible Vault の本体・長い base64 だけの行）。"""
    found: set[int] = set()
    index = 0
    while index < len(lines):
        line = lines[index]
        putty = _PUTTY_PRIVATE.match(line)
        if putty is not None:
            count = int(putty.group(1))
            found.update(range(index + 1, min(len(lines), index + 1 + count)))
            index += count + 1
            continue
        if _VAULT_HEAD.search(line):
            index += 1
            while index < len(lines) and _HEX_LINE.fullmatch(lines[index]):
                found.add(index)
                index += 1
            continue
        if _BASE64_LINE.fullmatch(line):
            body = line.strip()
            if any(c.isdigit() for c in body) and any(c.isupper() for c in body) and any(c.islower() for c in body):
                found.add(index)
        index += 1
    return found


def _secret_column(name: str, masker: Masker) -> bool:
    name = name.strip().strip("\"'")
    if not name:
        return False
    pieces = [p.lower() for p in _COLUMN_PIECES.split(name) if p]
    folded = {w.lower() for w in masker.secret_words} - _COLUMN_SKIP
    return any(p in folded for p in pieces) or (_secret_name(name) and _name_parts(name)[-1] not in _COLUMN_SKIP)


def _split_cells(line: str, sep: str) -> list[tuple[int, int]]:
    """区切りの文字で分けた欄の範囲（前後の空白を除く）。"""
    cells: list[tuple[int, int]] = []
    start = 0
    for pos in [*(i for i, c in enumerate(line) if c == sep), len(line)]:
        raw = line[start:pos]
        lead = len(raw) - len(raw.lstrip())
        cells.append((start + lead, start + len(raw.rstrip())))
        start = pos + 1
    return cells


def _table_spans(lines: Sequence[str], masker: Masker) -> dict[int, list[tuple[int, int]] | None]:
    """見出しに秘密の列がある表の、続く行のその列の範囲。行 → 範囲の並び（None は形が合わないので行ごと送らない）。

    表の形は `|` で区切る表・CSV・タブ区切り・空白をそろえた表（見出しの語の間に 2 つ以上の空白）。表は空行かプロンプトの行で終わる。
    """
    found: dict[int, list[tuple[int, int]] | None] = {}
    index = 0
    while index < len(lines):
        header = lines[index].rstrip()
        kind, secret = _table_header(header, masker)
        following = lines[index + 1].rstrip() if index + 1 < len(lines) else ""
        if kind in ("|", ",", "\t") and following.count(kind) != header.count(kind):
            kind = None  # 区切りの表は、次の行の区切りの数が見出しと同じときだけ表とみなす
        if kind is None:
            index += 1
            continue
        row = index + 1
        while row < len(lines) and lines[row].strip() and not _PROMPT_LINE.match(lines[row]) and row - index <= 5000:
            found[row] = _row_spans(lines[row].rstrip(), kind, secret)
            row += 1
        index = row
    return found


def _table_header(header: str, masker: Masker) -> tuple[str | None, list]:
    if any(c in header for c in "{}[]"):  # JSON などの行は表の見出しにしない
        return None, []
    if "|" in header:
        cells = [(a, b) for a, b in _split_cells(header, "|") if b > a]
        names = [header[a:b] for a, b in cells]
        if len(names) >= 2 and all(_HEADER_CELL.fullmatch(n) for n in names):
            raw = _split_cells(header, "|")
            secret = [i for i, (a, b) in enumerate(raw) if b > a and _secret_column(header[a:b], masker)]
            if secret:
                return "|", secret
        return None, []
    for sep in (",", "\t"):
        if sep in header:
            raw = _split_cells(header, sep)
            names = [header[a:b].strip("\"'") for a, b in raw]
            # CSV・タブ区切りの見出しは、字下げが無く、欄が全部埋まっているときだけ（折り返した説明の文 `  authority, key` を表にしない）
            if len(names) >= 2 and header == header.lstrip() and all(n and _HEADER_CELL.fullmatch(n) for n in names):
                secret = [i for i, n in enumerate(names) if _secret_column(n, masker)]
                if secret:
                    return sep, secret
            return None, []
    if not re.search(r"\S {2,}\S", header) and not (header.isupper() and len(header.split()) >= 2):
        return None, []
    columns = [(m.start(), m.group()) for m in re.finditer(r"\S+(?: \S+)*" if re.search(r"\S {2,}\S", header) else r"\S+", header)]
    if len(columns) < 2 or not all(_HEADER_CELL.fullmatch(name) for _, name in columns):
        return None, []
    ranges = []
    for i, (start, name) in enumerate(columns):
        if _secret_column(name, masker):
            end = columns[i + 1][0] if i + 1 < len(columns) else 10**9
            ranges.append((start, end))
    return ("space", ranges) if ranges else (None, [])


def _row_spans(row: str, kind: str, secret: list) -> list[tuple[int, int]] | None:
    if re.fullmatch(r"[\s|:+\-=]*", row):  # 区切りの行
        return []
    if kind == "space":
        spans = []
        for start, end in secret:
            spans.extend(m.span() for m in _TOKEN.finditer(row) if m.start() < end and m.end() > start)
        return spans
    if kind == "|" and "|" not in row:
        return None
    if kind in (",", "\t") and '"' in row:
        return None  # 引用符の中の区切りは数えられないので、行ごと送らない
    cells = _split_cells(row, kind)
    spans = []
    for i in secret:
        if i >= len(cells):
            return None
        spans.append(cells[i])
    return spans


def _split_secret_pairs(lines: Sequence[str], masker: Masker) -> set[int]:
    """端末の幅で語の途中で折り返し、2行をつなぐと秘密語になる行の組（`snmp-server commu` + `nity 値`）。両方の行を送らない。"""
    words = frozenset(masker.secret_words)
    found: set[int] = set()
    for i in range(len(lines) - 1):
        a, b = lines[i].rstrip(), lines[i + 1]
        if not a.strip() or not b.strip() or b[0].isspace():
            continue
        tail, head = a.split()[-1], b.split()[0]
        if first_secret_word(tail + head, words, skip_paths=True) is None:
            continue
        if first_secret_word(tail, words, skip_paths=True) is None and first_secret_word(head, words, skip_paths=True) is None:
            found.update((i, i + 1))
    return found


def _secret_variants(secrets: Sequence[str]) -> list[str]:
    """既知の秘密の、URL エンコード・シェルのエスケープ・JSON の書き方の形（元と違い、4文字以上のもの）。"""
    out: list[str] = []
    for value in secrets:
        if "\n" in value:
            continue
        for variant in (
            urllib.parse.quote(value, safe=""),
            urllib.parse.quote_plus(value, safe=""),
            re.sub(r"""([\\$`"' !&|;<>(){}*?#~\[\]])""", r"\\\1", value),
            json.dumps(value, ensure_ascii=False)[1:-1],
        ):
            if variant != value and len(variant) >= MIN_PARTIAL_LENGTH and variant not in secrets and variant not in out:
                out.append(variant)
    return out


def _join_split_secrets(lines: list[str], secrets: Sequence[str]) -> list[str]:
    """端末の幅で 2 行に割れた既知の秘密（1行目の終わり + 2行目の頭）を、両方とも `<既知の秘密>` にする（行の数は変えない）。"""
    out = list(lines)
    for value in secrets:
        if len(value) < MIN_PARTIAL_LENGTH or "\n" in value:
            continue
        lowered = value.lower()
        for i in range(len(out) - 1):
            a, b = out[i].lower(), out[i + 1].lower()
            for k in range(1, len(value)):
                if max(k, len(value) - k) < MIN_PARTIAL_LENGTH:
                    continue
                if a.endswith(lowered[:k]) and b.startswith(lowered[k:]):
                    out[i] = out[i][: len(out[i]) - k] + KNOWN_SECRET_MARK
                    out[i + 1] = KNOWN_SECRET_MARK + out[i + 1][len(value) - k :]
                    break
    return out


def _mask_base(text: str, known_secrets: Iterable[str] = ()) -> MaskedText:
    """写した判定と既知の秘密の語で伏せ、CommandPilot の上乗せ（上の足しの規則）を当てる（鍵の形・YAML のブロックは mask_text が当てる）。"""
    if not isinstance(text, str):
        raise TypeError("伏せる対象は文字列にしてください")
    secrets = _clean_secrets(known_secrets)
    secrets += _secret_variants(secrets)
    # 写し元の秘密語は空白を含む語を受け付けない。空白・改行を含む値は、判定が「そのまま送る」とした行の置き換えと最後の置き換えの2回で守る(判定は元の行に当てる)
    single_words = [s for s in secrets if len(s.split()) == 1 and s == s.strip()]
    masker = Masker(secret_words=normalize_words(single_words))
    words = frozenset(masker.secret_words)

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    trailing_newline = normalized.endswith("\n")

    def split_lines(value: str) -> list[str]:
        if value == "":
            return []
        return value[:-1].split("\n") if trailing_newline else value.split("\n")

    lines = _join_split_secrets(split_lines(normalized), secrets)
    # 写した判定で時間がかかりすぎる行は、判定に渡さず送らない(中身の代わりに字下げと `…` を渡す)
    hazards = _hazard_lines(lines)
    for index in hazards:
        lines[index] = lines[index][: len(lines[index]) - len(lines[index].lstrip())] + "…"
    # 判定(秘密の行・PEM のブロック・割れた行のかたまり)は、置き換える前の元の行に当てる。既知の秘密に「enable secret」や
    # 「-----BEGIN 」のような判定に必要な語を渡されても、従来の伏せ字が外れないようにするため。
    # 写し元の判定は行ごとに形の印へ畳むため、空白・改行を含む値は、元の文字列の上でも置き換えておく。判定が「そのまま送る」とした
    # 行は、その置き換えた行を出す(判定のあとでは行が畳まれて、値の途中が残ることがある)。伏せる・捨てる行は判定の出力を使い、
    # 最後の置き換えで守る。空白を含まない1語の値は秘密語として判定に渡す(その語を含む行を捨てる動きを保つ)。
    # 置き換えても改行は消さないので、行の数は変わらない
    pre_lines = _replace_partial("\n".join(lines), [s for s in secrets if s not in single_words]).split("\n") if lines else []
    if len(pre_lines) != len(lines):  # -O でも消えない検査。食い違えば送らない側(例外)に倒す
        raise MaskingConsistencyError("伏せ字の途中で行の数が変わりました。送りません")

    ancestors = ancestors_by_indent(lines, masker)
    blocks = block_index(lines, masker)
    pem_starts = {start for start, _ in pem_blocks(lines)}
    extra_blocks = _block_lines(lines)
    tables = _table_spans(lines, masker)
    split_pairs = _split_secret_pairs(lines, masker)

    out: list[str] = []
    for index, line in enumerate(lines):
        label = scope_label(ancestors[index])
        if index in hazards or index in split_pairs:
            out.append(_sanitize_shape(f"[{label}] …", label, words))
            continue
        if index in extra_blocks and index not in blocks:  # PEM のブロックと割れた行のかたまりは、写した判定の形を優先する
            out.append(line[: len(line) - len(line.lstrip())] + EXTRA_BLOCK_MARK)
            continue
        if index in blocks:
            start = blocks[index]
            if index != start:
                out.append(_mark_words(_sanitize_shape(f"[{label}] {_BLOCK_REST}", label, words), secrets))
            elif index in pem_starts:
                out.append(_mark_words(_pem_shape(line, label, words), secrets))
            else:
                out.append(_mark_words(_sanitize_shape(f"[{label}] {WRAPPED_SHAPE}", label, words), secrets))
            continue
        judged = masker.judge(line, ancestors[index])
        if judged.decision == "unsent":
            out.append(_mark_words(_sanitize_shape(judged.shape or "", label, words), secrets))
            continue
        if judged.decision in ("plain", "pass") and pre_lines[index] != line:
            sent = pre_lines[index]
        else:
            sent = judged.text or ""
        if index in tables:
            cells = tables[index]
            if cells is None or (cells and sent != line):  # 列の位置が合わない行は送らない
                out.append(_sanitize_shape(f"[{label}] …", label, words))
                continue
            sent = _apply_spans(sent, cells, masker)
        spans = _extra_line_spans(sent)
        if spans is None:  # 値の終わりがはっきりしない形
            out.append(_sanitize_shape(f"[{label}] …", label, words))
            continue
        out.append(_apply_spans(sent, spans, masker))

    result = "\n".join(out)
    if trailing_newline:
        result += "\n"
    return MaskedText(_replace_partial(result, secrets), masking_fingerprint())


# --- 資料に添える文書のための足しの規則（REQ-72 §4、ADR-0037 決定6）---
# 写した表は直さない（持ち主は DriftPilot）。写した判定が見落とす形を、CommandPilot が書いたこの口で足す。
# 足しの規則の版：規則を変えたら上げる（伏せる表の指紋に入る）
EXTRA_RULES_VERSION = "attach-v2"
# attach-v2（2026-12-09 のバグ調査）：トークンの形（JWT・GitHub・GitLab・Slack・Vault ほか）と、上の CommandPilot の上乗せ
# （秘密の名前の値・コマンドの秘密の引数・URL の利用者とパスワード・shadow と {SHA} のハッシュ・表の秘密の列・PuTTY・Vault・base64 の行・
# 折り返しで割れた秘密語・形の印から値を外す）を足した
EXTRA_RULE_IDS = (
    "aws-access-key",
    "secret-key-prefix-sk",
    "yaml-secret-block",
    "token-prefixes",
    "secret-name-values",
    "command-secret-arguments",
    "url-credentials",
    "password-hash-fields",
    "secret-table-columns",
    "secret-blocks",
    "split-secret-words",
    "shape-without-values",
)
EXTRA_KEY_MARK = "<秘密の鍵>"
EXTRA_BLOCK_MARK = "<秘密のブロック>"

# AKIA・ASIA に続く 16 文字の英大文字・数字（行の頭でなくても、前後が英数字でなければ当たる）
_AWS_KEY = re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])")
# sk-（sk-ant-・sk-proj- を含む）に続く 20 文字以上。ask-me のような語の一部には当たらない
_SK_KEY = re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_\-]{20,}")
# よく知られたトークンの頭の形（attach-v2）：JWT（`eyJ…`.`eyJ…`.署名）・GitHub（ghp_ など・github_pat_）・GitLab（glpat-）・
# Slack（xoxb- など）・HashiCorp Vault（hvs.・hvb.・hvr.）・Stripe（sk_live_ など）・npm（npm_）・Google の API キー（AIza）
_TOKEN_KEYS = re.compile(
    r"(?<![A-Za-z0-9_\-])(?:"
    r"eyJ[A-Za-z0-9_\-]{4,}\.eyJ[A-Za-z0-9_\-]{4,}\.[A-Za-z0-9_\-]*"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|glpat-[A-Za-z0-9_\-]{16,}"
    r"|xox[abposr]-[A-Za-z0-9\-]{10,}"
    r"|hv[sbr]\.[A-Za-z0-9_\-]{20,}"
    r"|[sr]k_(?:live|test)_[A-Za-z0-9]{16,}"
    r"|npm_[A-Za-z0-9]{30,}"
    r"|AIza[0-9A-Za-z_\-]{35}"
    r")"
)
# 秘密の語のキーに続く YAML のブロック（| と >、後ろの - と + と字下げの数字を含む）。`!vault |` のようなタグ付きも当てる
_YAML_BLOCK_KEY = re.compile(
    r"^(?P<indent>[ \t]*)(?:-[ \t]+)?[\"']?[\w.\-]*"
    r"(?:password|passwd|passphrase|secret|token|api[_\-]?key|apikey|psk|private[_\-]?key|credential|auth)"
    r"[\w.\-]*[\"']?[ \t]*:[ \t]*(?:![\w!]+[ \t]+)?[|>][+\-]?\d?[+\-]?[ \t]*(?:#.*)?$",
    re.IGNORECASE,
)
# 名前を問わず、Ansible Vault の値のブロック（`名前: !vault |`）
_VAULT_BLOCK_KEY = re.compile(r"^(?P<indent>[ \t]*)(?:-[ \t]+)?\S+[ \t]*:[ \t]*!vault[ \t]+[|>][+\-]?\d?[+\-]?[ \t]*(?:#.*)?$")


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _mask_yaml_blocks(text: str) -> str:
    """秘密の語のキーに続く YAML のブロックの、より深く字下げした行を全部 `<秘密のブロック>` にする（行の数は変えない）。"""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = list(lines)
    index = 0
    while index < len(lines):
        found = _YAML_BLOCK_KEY.match(lines[index]) or _VAULT_BLOCK_KEY.match(lines[index])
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
    return _TOKEN_KEYS.sub(EXTRA_KEY_MARK, _SK_KEY.sub(EXTRA_KEY_MARK, _AWS_KEY.sub(EXTRA_KEY_MARK, text)))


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
