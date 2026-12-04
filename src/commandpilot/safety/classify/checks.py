"""データ（YAML）で書けない判定を、名前を付けて置く（ADR-0014 決定2。REQ-36）。

一覧の項目の ``check`` から、ここの名前で呼ぶ。どの判定も、コマンドの引数（コマンド名の後ろの語。引用符を外したもの）を受けて、
**項目の条件が成り立つか**を返す（読み取りの項目なら「読み取りにしてよいか」、危険・印の項目なら「当たるか」）。
読めない形・迷う形は、読み取りの項目では「成り立たない」（安全でない）側に倒す。
"""

from __future__ import annotations

import fnmatch
import posixpath
import re
from collections.abc import Callable
from dataclasses import dataclass

from commandpilot.safety.classify.secrets import normalize_path
from commandpilot.safety.classify.wrappers import is_dangerous_variable


@dataclass(frozen=True)
class CheckContext:
    """判定が使う一覧の値（書き先の危険な場所など）。"""

    danger_targets: tuple[str, ...] = ()


# ---- sed ----

_SED_FLAG_OPTIONS = set("nErszu")  # 引数を取らないオプション（e・l は引数を取るので下で別に扱う）


def sed_script_is_safe(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """sed が、ファイルを書く・読む・コマンドを動かす形を含まない。

    -i・-f・--in-place・--file があれば安全でない。スクリプトを読み、w・W・e・r・R の命令と、s 命令の w・e フラグを探す。読めない形は安全でない。
    """
    scripts: list[str] = []
    positionals: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg == "--":
            positionals.extend(args[index:])
            break
        if arg.startswith("--"):
            if arg.startswith(("--in-place", "--file")):
                return False
            if arg == "--expression":
                if index >= len(args):
                    return False
                scripts.append(args[index])
                index += 1
            elif arg.startswith("--expression="):
                scripts.append(arg[len("--expression=") :])
            elif arg.startswith(("--line-length", "--quiet", "--silent", "--regexp-extended", "--separate", "--unbuffered", "--null-data", "--debug", "--posix", "--sandbox", "--follow-symlinks", "--binary", "--zero-terminated")):
                if arg == "--line-length" and index < len(args):
                    index += 1
            else:
                return False
            continue
        if arg.startswith("-") and len(arg) > 1:
            position = 1
            while position < len(arg):
                char = arg[position]
                if char == "e":
                    rest = arg[position + 1 :]
                    if rest:
                        scripts.append(rest)
                    elif index < len(args):
                        scripts.append(args[index])
                        index += 1
                    else:
                        return False
                    break
                if char == "l":
                    if position + 1 >= len(arg):
                        index += 1
                    break
                if char in _SED_FLAG_OPTIONS:
                    position += 1
                    continue
                return False  # -i・-f・知らないオプション
            continue
        positionals.append(arg)
    if not scripts:
        if not positionals:
            return False
        scripts.append(positionals[0])
    return _sed_script_ok("\n".join(scripts))


def _skip_delimited(script: str, index: int, delimiter: str) -> int:
    """``index`` から、区切り文字で閉じるところの次の位置を返す（\\ のあとの1文字は飛ばす。[ ] の中は区切りではない）。無ければ -1。"""
    in_class = False
    while index < len(script):
        char = script[index]
        if char == "\\":
            index += 2
            continue
        if in_class:
            if char == "]":
                in_class = False
        elif char == "[":
            in_class = True
        elif char == delimiter:
            return index + 1
        index += 1
    return -1


def _sed_script_ok(script: str) -> bool:
    index = 0
    n = len(script)
    while index < n:
        # 命令の位置：空白と ; を飛ばす
        while index < n and script[index] in " \t\n;":
            index += 1
        if index >= n:
            break
        # アドレス
        while index < n:
            char = script[index]
            if char.isdigit() or char in "$,~+! \t":
                index += 1
            elif char == "/" or char == "\\":
                delimiter = "/"
                if char == "\\":
                    if index + 1 >= n:
                        return False
                    delimiter = script[index + 1]
                    index += 2
                else:
                    index += 1
                index = _skip_delimited(script, index, delimiter)
                if index < 0:
                    return False
                while index < n and script[index] in "IM":
                    index += 1
            else:
                break
        if index >= n:
            return False  # アドレスだけで命令が無い
        command = script[index]
        index += 1
        if command in "wWeRr":
            return False
        if command == "s":
            if index >= n:
                return False
            delimiter = script[index]
            if delimiter in "\\\n":
                return False
            index = _skip_delimited(script, index + 1, delimiter)
            if index < 0:
                return False
            index = _skip_delimited(script, index, delimiter)
            if index < 0:
                return False
            flags_start = index
            while index < n and script[index] not in ";\n}#":
                index += 1
            flags = script[flags_start:index].strip()
            if any(flag in flags for flag in "we"):
                return False
        elif command == "y":
            if index >= n:
                return False
            delimiter = script[index]
            index = _skip_delimited(script, index + 1, delimiter)
            if index < 0:
                return False
            index = _skip_delimited(script, index, delimiter)
            if index < 0:
                return False
        elif command in "aic":
            while index < n and script[index] != "\n":
                index += 1
        elif command == "#":
            while index < n and script[index] != "\n":
                index += 1
        elif command == ":":
            while index < n and script[index] not in ";\n":
                index += 1
        elif command in "btT":
            while index < n and script[index] not in ";\n}":
                index += 1
        elif command in "qQlL":
            while index < n and script[index].isdigit():
                index += 1
        elif command in "{}=dDgGhHnNpPxzF":
            pass
        else:
            return False
    return True


# ---- awk ----

_AWK_VALUE_SHORT = set("Fv")  # 値を取る短いオプション（-F 区切り・-v 変数=値）
_AWK_FLAG_SHORT = set("bnPSOrctNM")  # 値を取らず、ファイルも読み書きしない短いオプション
_AWK_LONG_VALUE = frozenset({"--field-separator", "--assign"})
_AWK_LONG_FLAGS = frozenset({"--posix", "--traditional", "--sandbox", "--characters-as-bytes", "--non-decimal-data", "--use-lc-numeric", "--re-interval"})


def awk_program_is_safe(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """awk が、コマンドを動かす・ファイルを書く・外のプログラムを読む形を含まない。

    -f・--load・--include・@load があれば安全でない。文字列と正規表現を飛ばしたうえで、system・getline・``|&``・``||`` でない ``|``、
    print・printf の後ろの括弧の外の ``>`` を探す。``$3 > 5`` は比べる記号なので安全。
    """
    programs: list[str] = []
    positionals: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg == "--":
            positionals.extend(args[index:])
            break
        if arg.startswith("--"):
            # 知らない長いオプションは断る（gawk は --so=…（--source）や --fi=…（--file）のように頭だけに縮めても受け付けるので、
            # 縮めた形は知らない形として断る）。使ってよいのは、下の決まった名前そのものだけ
            name, has_value, value = arg.partition("=")
            if name == "--source":
                if has_value:
                    programs.append(value)
                elif index < len(args):
                    programs.append(args[index])
                    index += 1
                else:
                    return False
            elif name in _AWK_LONG_VALUE:
                if not has_value:
                    if index >= len(args):
                        return False
                    index += 1
            elif name in _AWK_LONG_FLAGS and not has_value:
                pass
            else:
                return False
            continue
        if arg.startswith("-") and len(arg) > 1:
            position = 1
            while position < len(arg):
                char = arg[position]
                if char in _AWK_VALUE_SHORT:
                    if position + 1 >= len(arg):
                        if index >= len(args):
                            return False
                        index += 1
                    break
                if char == "e":
                    rest = arg[position + 1 :]
                    if rest:
                        programs.append(rest)
                    elif index < len(args):
                        programs.append(args[index])
                        index += 1
                    else:
                        return False
                    break
                if char not in _AWK_FLAG_SHORT:
                    # -f（プログラムのファイル）・-i（読み込み）・-l（拡張）・-W（mawk のファイルのプログラム・gawk の長いオプション）・
                    # -o・-p・-d・-D（ファイルへ書く）・知らないオプションは、安全でない側
                    return False
                position += 1
            continue
        positionals.append(arg)
    if not programs:
        if not positionals:
            return False
        programs.append(positionals[0])
    return all(_awk_program_ok(program) for program in programs)


_AWK_FORBIDDEN_WORDS = ("system", "getline", "close", "fflush", "|&", "@")


def _awk_program_ok(program: str) -> bool:
    """プログラムの文字を、何も除かずに丸ごと見て、字が含まれるかだけで厳しく判定する。

    文字列・正規表現・角括弧の読み分けには頼らない（awk 本体と違う所で区切ると、危ない形が隠れるため。決定者の方針）：
    - 最初の print か printf の文字より後ろのどこかに > か | があれば、安全でない
      （出力をファイルやコマンドへ送る形は、必ず print・printf の後ろに字として現れる）
    - system・getline・close・fflush・|&・@（@load・@include・@名前）の文字がどこかにあれば、安全でない（語の区切りは見ない）
    """
    if any(word in program for word in _AWK_FORBIDDEN_WORDS):
        return False
    first = program.find("print")
    return not (first >= 0 and any(char in program[first:] for char in ">|"))


# ---- kill ----


def kill_targets_init_or_all(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """kill の相手が PID 1（init）か、すべて（-1）。シグナルの指定を飛ばしたあとの相手を見る。"""
    index = 0
    if index < len(args):
        first = args[index]
        if first in ("-s", "-n", "--signal"):
            index += 2
        elif first == "--":
            pass
        elif first.startswith("--signal="):
            index += 1
        elif first.startswith("-") and len(first) > 1 and first != "-l":
            index += 1  # -9・-KILL・-SIGKILL
    if index < len(args) and args[index] == "--":
        index += 1
    return any(_is_init_or_all(target) for target in args[index:])


def _is_init_or_all(target: str) -> bool:
    """``1``・``01``・``+1``（PID 1）と ``-1``・``-01``（すべて）。"""
    try:
        return int(target) in (1, -1)
    except ValueError:
        return False


# ---- vmstat・iostat・mpstat・sar ----

_COUNT_SKIP_AFTER = {"-S", "-P", "-p", "-f", "-o", "-t"}


def missing_count(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """vmstat・iostat・mpstat・sar の、回数（間隔と回数の2つ目の数）が無い。"""
    numbers = 0
    skip = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg in _COUNT_SKIP_AFTER:
            skip = True
            continue
        if arg.isdigit():
            numbers += 1
    return numbers < 2


# ---- 書き先 ----


def path_matches_target(path: str, targets: tuple[str, ...]) -> str | None:
    """書き先が、危険な場所の形（/etc/* など）に当たるか。当たった形を返す。

    先頭の // や ..・. は整えてから照らす。/etc/* の形には、フォルダ /etc そのもの（cp x /etc/）も当てる。
    """
    candidate = normalize_path(path) if path.startswith("/") else path
    for target in targets:
        if fnmatch.fnmatchcase(candidate, target) or fnmatch.fnmatchcase(path, target):
            return target
        if target.endswith("/*") and candidate == target[:-2]:
            return target
    return None


def writes_to_danger_target(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """引数のどれかが、危険な書き先の形に当たる（tee・truncate の書き先）。"""
    return any(not arg.startswith("-") and path_matches_target(arg, ctx.danger_targets) for arg in args)


_DEST_VALUE_LONG = ("--suffix", "--mode", "--owner", "--group", "--context")
_DEST_VALUE_SHORT = set("Smog")  # 値を取る短いオプション（-t は別に扱う）


def destination_is_danger_target(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """cp・mv・install・ln の書き先（最後の位置引数か、-t・--target-directory の値）が、危険な書き先の形に当たる。

    読む側（元のファイル）は見ない（cp /etc/hosts /tmp/x は書き先が /tmp なので当てない）。
    """
    positionals: list[str] = []
    target_dir: str | None = None
    index = 0
    end_of_options = False
    while index < len(args):
        arg = args[index]
        index += 1
        if end_of_options or arg == "-" or not arg.startswith("-"):
            positionals.append(arg)
            continue
        if arg == "--":
            end_of_options = True
            continue
        if arg.startswith("--"):
            name, has_value, value = arg.partition("=")
            stem = len(name) >= 3
            if stem and "--target-directory".startswith(name):
                if has_value:
                    target_dir = value
                elif index < len(args):
                    target_dir = args[index]
                    index += 1
            elif not has_value and any(stem and option.startswith(name) for option in _DEST_VALUE_LONG):
                index += 1
            continue
        for position, char in enumerate(arg[1:], start=1):
            if char == "t" or char in _DEST_VALUE_SHORT:
                rest = arg[position + 1 :]
                if rest:
                    value = rest
                elif index < len(args):
                    value = args[index]
                    index += 1
                else:
                    value = None
                if char == "t":
                    target_dir = value
                break
    candidates = [target_dir] if target_dir else positionals[-1:]
    return any(path_matches_target(candidate, ctx.danger_targets) for candidate in candidates)


_SHELL_MACRO = re.compile(r"%\(|%\[?\{\??!?\s*(lua|expand|shrink|uncompress|url2path|load|S|P)\b", re.IGNORECASE)


def no_shell_macro(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """引数に、rpm のマクロでコマンドを動かす形が無い：%(…)（シェル）と %{lua:…}（Lua。os.execute でコマンドを動かせる）、
    %{expand:…}（中でもう一度マクロを展開する）。"""
    return not any(_SHELL_MACRO.search(arg) for arg in args)


# ---- kubectl get（secret の中身を出す形）----

_KUBECTL_VALUE_LONG = frozenset({
    "--output", "--template", "--raw", "--namespace", "--context", "--kubeconfig", "--server", "--cluster", "--user", "--token", "--as",
    "--as-group", "--as-uid", "--selector", "--field-selector", "--sort-by", "--chunk-size", "--filename", "--kustomize", "--request-timeout",
    "--certificate-authority", "--client-certificate", "--client-key", "--cache-dir", "--tls-server-name", "--username", "--password",
    "--label-columns", "--subresource", "--profile", "--profile-output", "--log-flush-frequency", "--v", "--vmodule", "--default-not-ready-toleration-seconds",
})
_KUBECTL_VALUE_SHORT = frozenset("onslLfkv")  # -o 出力 -n 名前空間 -s サーバー -l 絞り込み -L 列 -f ファイル -k kustomize -v 詳しさ
_KUBECTL_FILE_OPTIONS = frozenset({"--filename", "--kustomize", "-f", "-k"})
_KUBECTL_CONTENT_FORMATS = frozenset({"yaml", "json", "kyaml"})
_KUBECTL_CONTENT_PREFIXES = ("jsonpath", "go-template", "custom-columns", "template")
_UNDECIDABLE = "$`*?["  # 展開・ワイルドカードがあって、何を指すか決められない


def _undecidable(text: str) -> bool:
    return any(char in text for char in _UNDECIDABLE)


def _kubectl_shows_content(value: str) -> bool:
    lowered = value.strip().lower()
    return lowered in _KUBECTL_CONTENT_FORMATS or lowered.startswith(_KUBECTL_CONTENT_PREFIXES) or _undecidable(lowered)


def _kubectl_is_secret(word: str) -> bool:
    for part in word.lower().split(","):
        kind = part.split("/", 1)[0]
        if kind in ("secret", "secrets") or kind.startswith(("secret.", "secrets.")) or _undecidable(kind):
            return True
    return False


def kubectl_get_shows_secret_data(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """``kubectl get`` が secret の中身（data）を出す形か。印の項目（秘密ファイル）で使う。迷う形は「当たる」側に倒す。

    資源が secret（``secret/名前``・``secret,configmap`` の中も。版・グループ付き、``$``・ワイルドカード、``-f``・``-k`` で読む形を含む）で、
    出力の形が中身を出すもの（yaml・json・kyaml・jsonpath…・go-template…・custom-columns…・template…、``--template`` だけの形、
    ``$``・ワイルドカードで決められない形）のとき。``--raw`` の値に secret の字（大文字・小文字は区別しない）か ``$``・ワイルドカード・
    ``%``（URL の書き換え。``%73ecrets`` は secrets）があれば、出力の形を問わず当たる。オプションは ``get`` の前後のどこにあってもよい（値を取るオプションは次の語を値として読む）。
    """
    positionals: list[str] = []
    outputs: list[str] = []
    raws: list[str] = []
    has_template = False
    from_file = False
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg == "--":
            positionals.extend(args[index:])
            break
        if arg.startswith("--"):
            name, equals, value = arg.partition("=")
            if name not in _KUBECTL_VALUE_LONG:
                continue
            if not equals:
                value = args[index] if index < len(args) else ""
                index += 1
            if name == "--output":
                outputs.append(value)
            elif name == "--template":
                has_template = has_template or bool(value.strip())
            elif name == "--raw":
                raws.append(value)
            elif name in _KUBECTL_FILE_OPTIONS:
                from_file = True
            continue
        if arg.startswith("-") and len(arg) > 1:
            for position, char in enumerate(arg[1:], start=1):
                if char not in _KUBECTL_VALUE_SHORT:
                    continue
                value = arg[position + 1 :]
                if value:
                    value = value[1:] if value.startswith("=") else value
                else:
                    value = args[index] if index < len(args) else ""
                    index += 1
                if char == "o":
                    outputs.append(value)
                elif f"-{char}" in _KUBECTL_FILE_OPTIONS:
                    from_file = True
                break
            continue
        positionals.append(arg)
    if "get" not in positionals:
        return False
    # --raw の値は URL として読まれ、% の書き換え（%73ecrets は secrets）が元に戻されてから送られる。% があれば決められない形として印を付ける
    if any(("secret" in raw.lower()) or _undecidable(raw) or "%" in raw for raw in raws):
        return True
    shows_content = has_template or any(_kubectl_shows_content(value) for value in outputs)
    if not shows_content:
        return False
    candidates = positionals[positionals.index("get") + 1 :]
    return from_file or any(_kubectl_is_secret(word) for word in candidates)


# ---- find -exec（決定者の決定 2026-11-20。実験室 EXP-0030） ----

# -exec・-execdir の後ろに置いてよい、読むだけで**ファイルの中身を出さない**コマンド（後ろの引数も下で確かめる）。
# cat・head・tail・grep など中身を出すものは入れない：find が見つけたファイルは分類の時点で分からず、秘密ファイル（/etc/shadow など）の
# 印を付けられないため（中身が LLM へ渡るおそれ）。それらは今までどおり「わからない」
FIND_EXEC_READS = frozenset({
    "ls", "stat", "wc", "file", "md5sum", "sha1sum", "sha256sum", "sha512sum", "readlink", "realpath", "du", "lsattr", "namei",
})
_FIND_EXEC_STARTS = frozenset({"-exec", "-execdir"})
_FIND_EXEC_ENDS = frozenset({";", "\\;", "+"})
_FIND_NOT_READ = frozenset({"-ok", "-okdir", "-delete", "-fls"})


def _find_exec_segments(args: tuple[str, ...]) -> list[list[str]] | None:
    """-exec・-execdir ごとの、後ろのコマンドの語の並び。終わりの印（; か +）が無ければ None。"""
    segments: list[list[str]] = []
    index = 0
    while index < len(args):
        if args[index] in _FIND_EXEC_STARTS:
            end = next((i for i in range(index + 1, len(args)) if args[i] in _FIND_EXEC_ENDS), None)
            if end is None:
                return None
            segments.append(list(args[index + 1 : end]))
            index = end
        index += 1
    return segments


def find_exec_runs_reads(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """find の -exec・-execdir が、どれも中身を出さない読むだけのコマンド（``FIND_EXEC_READS``）を動かすだけか。

    -ok・-okdir・-delete・-fls・-fprint があれば成り立たない。後ろのコマンドに書き先・パイプ・置き換えの記号が入る形も成り立たない。"""
    if any(arg in _FIND_NOT_READ or arg.startswith("-fprint") for arg in args):
        return False
    segments = _find_exec_segments(args)
    if not segments:
        return False
    for segment in segments:
        if not segment or segment[0] not in FIND_EXEC_READS:
            return False
        if any(mark in word for word in segment for mark in (">", "<", "|", "`", "$(", ";", "&")):
            return False
    return True


def find_runs_other_commands(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """find が、読むだけのコマンド以外を動かす・消すか（``find_exec_runs_reads`` の逆。中身の見えない実行の項目で使う）。"""
    return not find_exec_runs_reads(args, ctx)


# ---- export・declare・typeset・readonly（環境を汚す変数。REQ-63）----

# 変数の組（PATH・ENV・BASH_ENV・IFS・LD_PRELOAD・LD_LIBRARY_PATH と、今の前置きの決まりと同じ危ない変数）は wrappers.py の ``is_dangerous_variable``
_VARIABLE_WORD = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?(?:=.*)?$", re.DOTALL)


def sets_dangerous_variable(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """export・declare・typeset・readonly の引数に、環境を汚す変数の名前がある（``PATH=…`` も、名前だけの ``export PATH`` も当てる）。

    オプション（``-x``・``-n``・``-p`` など。``--`` の後ろは位置引数）は読み飛ばす。名前の後ろの ``+=`` も当てる。
    名前だけの ``export``（一覧の表示）や、ほかの変数だけの形は当てない。
    """
    after_options = False
    for arg in args:
        if not after_options and arg == "--":
            after_options = True
            continue
        if not after_options and arg.startswith("-"):
            continue
        match = _VARIABLE_WORD.match(arg)
        if match is not None and is_dangerous_variable(match.group(1)):
            return True
    return False


_APT_NUMBER_LIKE = re.compile(r"\s*[+-]?(0[xXbB][0-9a-fA-F]*|[0-9]+)\s*")


def apt_simulate_without_value(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """apt・apt-get の「試しに流す」の項目（-s・--simulate・--just-print・--dry-run・--recon・--no-act）が、真偽の値を取る形で書かれていない（REQ-84）。

    apt は ``--simulate=no`` を「試しに流さない」と読む。また、直後の語を strtol（基数を自動で決める）で読み、数字として最後まで読めて 0 か 1 になれば
    真偽として受け取る（00・0x0・+0・" 0"・4294967296 なども偽）。そのため、``=値`` つきの形と、- で始まらない語が数字（先頭の空白・符号・0x・0b の形を含む）だけの形は、
    当てない（厳しい側。パッケージ名が数字だけになることは無い）。どちらも無ければ真（一覧の項目に当たってよい）。
    """
    if any(arg.startswith(("--simulate=", "--just-print=", "--dry-run=", "--recon=", "--no-act=")) for arg in args):
        return False
    return not any(not arg.startswith("-") and _APT_NUMBER_LIKE.fullmatch(arg) for arg in args)


CHECKS: dict[str, Callable[[tuple[str, ...], CheckContext], bool]] = {
    "sets_dangerous_variable": sets_dangerous_variable,
    "find_exec_runs_reads": find_exec_runs_reads,
    "find_runs_other_commands": find_runs_other_commands,
    "sed_script_is_safe": sed_script_is_safe,
    "awk_program_is_safe": awk_program_is_safe,
    "kill_targets_init_or_all": kill_targets_init_or_all,
    "missing_count": missing_count,
    "writes_to_danger_target": writes_to_danger_target,
    "destination_is_danger_target": destination_is_danger_target,
    "no_shell_macro": no_shell_macro,
    "kubectl_get_shows_secret_data": kubectl_get_shows_secret_data,
    "apt_simulate_without_value": apt_simulate_without_value,
}
