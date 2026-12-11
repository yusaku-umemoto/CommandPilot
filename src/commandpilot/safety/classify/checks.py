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
    stdin_terminal: bool = False  # この段の標準入力が端末のまま（パイプの左の段で、< などのリダイレクトが無い）。終わらないの印で使う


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


# 正規表現の中の [ ] の読み方（2026-12-09 のバグ調査の直し）。sed によって違うので、どの読み方でも安全なときだけ読み取りにする：
# - gnu：GNU sed は [ ] を見ず、\ の付かない最初の区切り文字で閉じる（s/[/]/x/ の [ の後ろの / で閉じる）
# - class_escape：[ ] の中は区切りではなく、[ ] の中でも \ が次の1文字を飛ばす
# - posix：[ ] の中は区切りではなく、[ ] の中の \ はただの文字（POSIX の決まり。[]abc]・[^]abc] の最初の ] は文字。[:alpha:] などを飛ばす）
_SED_READINGS = ("gnu", "class_escape", "posix")


def _skip_delimited(script: str, index: int, delimiter: str, reading: str = "class_escape") -> int:
    """``index`` から、区切り文字で閉じるところの次の位置を返す（``reading`` は上の読み方）。無ければ -1。"""
    if reading == "gnu":
        return _skip_literal(script, index, delimiter)
    n = len(script)
    while index < n:
        char = script[index]
        if char == "\\":
            index += 2
            continue
        if char == "[":
            index = _skip_class(script, index + 1, escape=reading == "class_escape")
            if index < 0:
                return -1
            continue
        if char == delimiter:
            return index + 1
        index += 1
    return -1


def _skip_class(script: str, index: int, *, escape: bool) -> int:
    """``[`` の次（``index``）から、文字クラスを閉じる ``]`` の次の位置を返す。無ければ -1。"""
    n = len(script)
    if index < n and script[index] == "^":
        index += 1
    if index < n and script[index] == "]":
        index += 1  # 最初の ] は文字
    while index < n:
        char = script[index]
        if escape and char == "\\":
            index += 2
            continue
        if char == "[" and index + 1 < n and script[index + 1] in ":.=":
            end = script.find(script[index + 1] + "]", index + 2)
            if end < 0:
                return -1
            index = end + 2
            continue
        if char == "]":
            return index + 1
        index += 1
    return -1


def _skip_literal(script: str, index: int, delimiter: str) -> int:
    """``index`` から、区切り文字で閉じるところの次の位置を返す（\\ のあとの1文字だけ飛ばす。[ ] は見ない）。無ければ -1。

    ``s`` の置き換えの部分と ``y`` の両側に使う（そこでは ``[`` は文字クラスではなく、ただの文字。UnisonPilot の REQ-242 の直し。2026-12-09）。
    """
    while index < len(script):
        char = script[index]
        if char == "\\":
            index += 2
            continue
        if char == delimiter:
            return index + 1
        index += 1
    return -1


def _sed_script_ok(script: str) -> bool:
    """どの読み方（``_SED_READINGS``）でも、書く・読む・動かす命令が無い。"""
    return all(_sed_script_ok_reading(script, reading) for reading in _SED_READINGS)


def _sed_script_ok_reading(script: str, reading: str) -> bool:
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
                index = _skip_delimited(script, index, delimiter, reading)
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
            index = _skip_delimited(script, index + 1, delimiter, reading)
            if index < 0:
                return False
            index = _skip_literal(script, index, delimiter)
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
            index = _skip_literal(script, index + 1, delimiter)
            if index < 0:
                return False
            index = _skip_literal(script, index, delimiter)
            if index < 0:
                return False
        elif command in "aic":
            while index < n and script[index] != "\n":
                index += 1
        elif command == "#":
            while index < n and script[index] != "\n":
                index += 1
        elif command in ":btT":
            # ラベルの終わりは sed によって違う（GNU sed は空白か ; で終わり、後ろを次の命令として読む）。厳しい側として、
            # 空白・;・改行・} のどれかで終わるとみて、後ろを命令として読み続ける（:a w /tmp/x の w も見つける）
            while index < n and script[index] in " \t":
                index += 1
            while index < n and script[index] not in " \t;\n}":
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


_PROC_ROOT = re.compile(r"^/proc/[^/]+/root(?:/(.*))?$")


def path_matches_target(path: str, targets: tuple[str, ...]) -> str | None:
    """書き先が、危険な場所の形（/etc/* など）に当たるか。当たった形を返す。

    先頭の // や ..・. は整えてから照らす。/etc/* の形には、フォルダ /etc そのもの（cp x /etc/）も当てる。
    """
    candidate = normalize_path(path) if path.startswith("/") else path
    # /proc/<番号か self>/root/… は、そのプロセスから見た / の下と同じもの（/proc/self/root/etc/passwd は /etc/passwd）
    while True:
        match = _PROC_ROOT.match(candidate)
        if match is None:
            break
        candidate = normalize_path("/" + (match.group(1) or ""))
    for target in targets:
        if fnmatch.fnmatchcase(candidate, target) or fnmatch.fnmatchcase(path, target):
            return target
        if target.endswith("/*") and candidate == target[:-2]:
            return target
    return None


def writes_to_danger_target(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """引数のどれかが、危険な書き先の形に当たる（tee・truncate の書き先）。"""
    return any(not arg.startswith("-") and path_matches_target(arg, ctx.danger_targets) for arg in args)


def moves_danger_directory(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """mv の元の側（書き先を除く位置引数）が、危険な場所そのもの（/etc・/dev/sda など）か。/etc の下のファイルを外へ動かす形（mv /etc/x /tmp/y）は当てない。"""
    positionals = [arg for arg in args if not arg.startswith("-")]
    for source in positionals[:-1] if len(positionals) > 1 else positionals:
        hit = path_matches_target(source, ctx.danger_targets)
        if hit is None:
            continue
        candidate = normalize_path(source) if source.startswith("/") else source
        if not hit.endswith("/*") or candidate == hit[:-2]:
            return True
    return False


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
        if any(_find_exec_writes(segment[0], word) for word in segment[1:]):
            return False
    return True


# -exec の後ろのコマンドの、書き込むオプション（file -C は -m の魔法ファイルを .mgc に書き出す）。縮めた長いオプションも当てる
_FIND_EXEC_WRITE_OPTIONS = {"file": ("C", ("--compile",))}


def _find_exec_writes(command: str, word: str) -> bool:
    if command not in _FIND_EXEC_WRITE_OPTIONS or not word.startswith("-") or word == "-":
        return False
    shorts, longs = _FIND_EXEC_WRITE_OPTIONS[command]
    if word.startswith("--"):
        stem = word.split("=", 1)[0]
        return len(stem) >= 3 and any(option.startswith(stem) for option in longs)
    return any(char in word[1:] for char in shorts)


def find_runs_other_commands(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """find が、読むだけのコマンド以外を動かす・消すか（``find_exec_runs_reads`` の逆。中身の見えない実行の項目で使う）。"""
    return not find_exec_runs_reads(args, ctx)


# ---- export・declare・typeset・readonly（環境を汚す変数。REQ-63）----

# 変数の組（PATH・ENV・BASH_ENV・IFS・LD_PRELOAD・LD_LIBRARY_PATH・ページャの変数など、前置きの決まりと同じ危ない変数）は
# wrappers.py の ``is_dangerous_variable``（名前と値で決める。UnisonPilot の REQ-242 の直し。2026-12-09）
_VARIABLE_WORD = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(\+)?(?:(=)(.*))?$", re.DOTALL)


def sets_dangerous_variable(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """export・declare・typeset・readonly の引数に、環境を汚す変数がある（``PATH=…`` も、名前だけの ``export PATH`` も当てる）。

    オプション（``-x``・``-n``・``-p`` など。``--`` の後ろは位置引数）は読み飛ばす。名前の後ろの ``+=`` も当てる。
    ページャの変数（``PAGER`` など）は、値が空か ``cat`` の ``=`` だけを許す。値の無い形と ``+=`` は元の値が分からないので当てる。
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
        if match is None:
            continue
        name, plus, equals, value = match.groups()
        # 値の無い形（``export PAGER``）と ``+=`` は、元の値が分からないので値なし（None）として渡す
        if is_dangerous_variable(name, value if equals and not plus else None):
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


# ---- パーティションの道具（2026-12-09 のバグ調査の直し）----


def _only_listed_options(args: tuple[str, ...], *, short_flags: str, short_values: str, long_flags: frozenset[str], long_values: frozenset[str],
                         required: frozenset[str], max_positionals: int | None = None) -> bool:
    """オプションが全部、決まったもの（値を取らない・取る）だけで、``required`` のどれかがあるか。縮めた長いオプション・知らないオプションは偽。"""
    found = False
    positionals = 0
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg == "--":
            positionals += len(args) - index
            break
        if arg == "-" or not arg.startswith("-"):
            positionals += 1
            continue
        if arg.startswith("--"):
            name, equals, _ = arg.partition("=")
            if name in long_values:
                if not equals:
                    index += 1
            elif name not in long_flags or equals:
                return False
            found = found or name in required
            continue
        for offset, char in enumerate(arg[1:], start=1):
            if char in short_values:
                found = found or f"-{char}" in required
                if offset == len(arg) - 1:
                    index += 1
                break
            if char not in short_flags:
                return False
            found = found or f"-{char}" in required
    if max_positionals is not None and positionals > max_positionals:
        return False
    return found


_SFDISK_LISTS = frozenset({"-l", "--list", "-F", "--list-free", "-s", "--show-size", "-g", "--show-geometry", "-V", "--verify", "-d", "--dump", "-J", "--json"})


def sfdisk_lists_only(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """sfdisk が一覧・情報を出すだけ（-l・-F・-s・-g・-V・-d・-J と、-q・--bytes・-o <列> だけ。--delete・-N などが1つでもあれば偽）。"""
    return _only_listed_options(
        args, short_flags="lFsgVdJq", short_values="o",
        long_flags=frozenset({"--list", "--list-free", "--show-size", "--show-geometry", "--verify", "--dump", "--json", "--quiet", "--bytes"}),
        long_values=frozenset({"--output"}), required=_SFDISK_LISTS,
    )


def sfdisk_changes(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """sfdisk が、一覧・情報を出すだけの形ではない（危険の項目で使う）。"""
    return not sfdisk_lists_only(args, ctx)


_SGDISK_PRINTS = frozenset({"-p", "--print", "-v", "--verify", "-i", "--info", "-O", "--print-mbr", "-L", "--list-types"})


def sgdisk_prints_only(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """sgdisk が一覧・情報を出すだけ（-p・-v・-i <番号>・-O・-L だけで、デバイスは1つまで）。sgdisk の -l は --load-backup（控えを読み込んで書く）なので偽。"""
    return _only_listed_options(
        args, short_flags="pvOL", short_values="i",
        long_flags=frozenset({"--print", "--verify", "--print-mbr", "--list-types"}), long_values=frozenset({"--info"}),
        required=_SGDISK_PRINTS, max_positionals=1,
    )


def sgdisk_changes(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """sgdisk が、一覧・情報を出すだけの形ではない（危険の項目で使う）。"""
    return not sgdisk_prints_only(args, ctx)


# ---- service ----


def service_name_is_plain(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """service の名前（最初のオプションでない語）に / が無く、. か .. でもない（service ../../tmp/x status は /etc/init.d の外のスクリプトを動かす）。"""
    name = next((arg for arg in args if not arg.startswith("-")), None)
    return name is not None and "/" not in name and name not in (".", "..")


# ---- nft（; で区切った命令の中のファイアウォールの全消し）----


def nft_script_flushes_ruleset(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """nft の引数（nft は引数を空白でつないで1つの命令の並びとして読み、; で区切る）の、どれかの命令が ``flush ruleset``（頭だけに縮めた形も）か。

    命令の頭は、引数の最初（前のオプションと、その値かもしれない語を飛ばした位置）と、``;`` の後ろ。迷う形は当たる側に倒す。
    """
    tokens = " ".join(args).replace(";", " ; ").split()
    starts = {0}
    for index, token in enumerate(tokens):
        if index in starts and token.startswith("-"):
            starts.update((index + 1, index + 2))  # オプションの後ろ（値を取らないとき・取るとき）
        if token == ";":
            starts.add(index + 1)
    for index in starts:
        if index + 1 < len(tokens) and "flush".startswith(tokens[index]) and tokens[index] and "ruleset".startswith(tokens[index + 1]):
            return True
    return False


# ---- pkill・killall（すべてのプロセスに送る形）----

_KILL_VALUE_SHORT = set("uUgGPstFnoyO")  # 値を取る短いオプション（pkill・killall）
_KILL_VALUE_LONG = frozenset({
    "--euid", "--uid", "--user", "--group", "--pgroup", "--parent", "--session", "--terminal", "--pidfile", "--ns", "--nslist", "--signal",
    "--older-than", "--younger-than", "--older", "--newer", "--runstates", "--cgroup", "--env",
})
_KILL_USER_OPTIONS = frozenset({"-u", "-U", "--euid", "--uid", "--user"})
_MATCH_ALL = frozenset({"", ".", ".*", ".+", "^", "$", "^.*", ".*$", "^.*$", "^.", "^.+"})


def kills_everything(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """pkill・killall が、root（UID 0）のすべてのプロセス、またはすべてに当たる名前の形（``.``・``.*`` など）に送るか。

    root の指定（``-u root``・``-u 0``・``--euid=root``。``,`` で並べたものの中も）があって名前の形が無い、または名前の形が何にでも当たる形のとき。
    """
    root = False
    patterns: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg == "--":
            patterns.extend(args[index:])
            break
        if arg == "-" or not arg.startswith("-"):
            patterns.append(arg)
            continue
        option, value = arg, None
        if arg.startswith("--"):
            name, equals, rest = arg.partition("=")
            option = name
            if name in _KILL_VALUE_LONG:
                if equals:
                    value = rest
                elif index < len(args):
                    value = args[index]
                    index += 1
        elif len(arg) >= 2 and arg[1] in _KILL_VALUE_SHORT:
            option = arg[:2]
            if len(arg) > 2:
                value = arg[2:]
            elif index < len(args):
                value = args[index]
                index += 1
        if option in _KILL_USER_OPTIONS and value is not None and any(part.strip() in ("root", "0") for part in value.split(",")):
            root = True
    return (root and not patterns) or any(pattern in _MATCH_ALL for pattern in patterns)


# ---- 標準入力を待つ形（終わらないの印）----


def stdin_is_terminal(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """この段の標準入力が端末のまま（パイプの左の段で、``<`` などのリダイレクトが無い）。ファイルを渡さない ``cat`` は入力を待ち続ける。"""
    return ctx.stdin_terminal


# ---- 生のディスク・メモリを読む形（秘密ファイル・重い読み取りの印）----

_RAW_DEVICES = (
    "/dev/sd*", "/dev/nvme*", "/dev/vd*", "/dev/xvd*", "/dev/hd*", "/dev/mmcblk*", "/dev/mapper/*", "/dev/md*", "/dev/dm-*", "/dev/loop*",
    "/dev/nbd*", "/dev/disk/*", "/dev/mem", "/dev/kmem", "/dev/port", "/proc/kcore",
)


def names_raw_device(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """引数（``if=…`` のような ``=`` の右側も）が、ディスクの生のデバイスかメモリ（``/dev/sda``・``/dev/mem``・``/proc/kcore`` など）を指すか。"""
    for arg in args:
        for candidate in (arg, arg.split("=", 1)[1] if "=" in arg else ""):
            if candidate.startswith("/") and path_matches_target(candidate, _RAW_DEVICES):
                return True
    return False


# ---- ps（環境変数を出す形）----

_PS_VALUE_SHORT = set("oOpqtuUgGCN")  # 値を取る短いオプション（-o 列・-p 番号 など）
_PS_BSD_VALUE = set("oOpUtkN")  # 値を取る BSD 形式の文字（ps axo pid,comm の o）


def ps_shows_environment(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """ps が、プロセスの環境変数を出すか（BSD 形式の ``e``：``ps e``・``ps auxe``・``ps eww``。環境変数にトークンや鍵が入っていることがある）。"""
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg.startswith("--"):
            if "=" not in arg and arg in ("--format", "--pid", "--ppid", "--user", "--User", "--group", "--Group", "--sort", "--tty", "--cols", "--columns",
                                          "--rows", "--lines", "--width", "--sid", "--quick-pid"):
                index += 1
            continue
        if arg.startswith("-"):
            if len(arg) == 2 and arg[1] in _PS_VALUE_SHORT:
                index += 1
            continue
        if not arg.isalpha():
            continue
        if "e" in arg:
            return True
        if any(char in _PS_BSD_VALUE for char in arg):
            index += 1
    return False


# ---- ping（とても長い・重い形）----

PING_MAX_COUNT = 1000  # これより多い回数を、時間の上限（-w）なしで送る ping は終わらない形とみる（1秒ごとで17分ほど）
PING_MAX_SIZE = 1472  # これより大きいパケット（イーサネットの1フレームに入らず、分けて送る）は重い形とみる


def _ping_values(args: tuple[str, ...]) -> dict[str, str]:
    values: dict[str, str] = {}
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg.startswith("-") and not arg.startswith("--") and len(arg) >= 2 and arg[1] in "cwsi":
            if len(arg) > 2:
                values[arg[1]] = arg[2:]
            elif index < len(args):
                values[arg[1]] = args[index]
                index += 1
    return values


def _number(text: str | None) -> float | None:
    try:
        return float(text) if text is not None else None
    except ValueError:
        return None


def ping_runs_long(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """ping の回数（-c）が ``PING_MAX_COUNT`` より多く、時間の上限（-w）が無いか、それより長い。"""
    values = _ping_values(args)
    count = _number(values.get("c"))
    deadline = _number(values.get("w"))
    return count is not None and count > PING_MAX_COUNT and (deadline is None or deadline > PING_MAX_COUNT)


def ping_is_heavy(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """ping のパケットの大きさ（-s）が ``PING_MAX_SIZE`` より大きいか、送る間隔（-i）が 0.2 秒より短い。"""
    values = _ping_values(args)
    size = _number(values.get("s"))
    interval = _number(values.get("i"))
    return (size is not None and size > PING_MAX_SIZE) or (interval is not None and interval < 0.2)


# ---- ~/.ssh の中のファイル（秘密鍵の名前は自由に付けられる）----

_SSH_PUBLIC_NAMES = frozenset({"known_hosts", "known_hosts.old", "authorized_keys", "authorized_keys2", "config", "rc", "environment"})


def names_private_ssh_file(args: tuple[str, ...], ctx: CheckContext) -> bool:
    """引数（``=`` の右側も）が、``.ssh`` フォルダの中の、公開しても困らない名前（known_hosts・authorized_keys・config・*.pub など）以外のファイルを指すか。"""
    for arg in args:
        for candidate in (arg, arg.split("=", 1)[1] if "=" in arg else ""):
            path = posixpath.normpath(candidate) if candidate else ""
            parent, name = posixpath.split(path)
            if posixpath.basename(parent) == ".ssh" and name and not name.endswith(".pub") and name not in _SSH_PUBLIC_NAMES:
                return True
    return False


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
    "sfdisk_lists_only": sfdisk_lists_only,
    "sfdisk_changes": sfdisk_changes,
    "sgdisk_prints_only": sgdisk_prints_only,
    "sgdisk_changes": sgdisk_changes,
    "service_name_is_plain": service_name_is_plain,
    "nft_script_flushes_ruleset": nft_script_flushes_ruleset,
    "kills_everything": kills_everything,
    "stdin_is_terminal": stdin_is_terminal,
    "names_raw_device": names_raw_device,
    "ps_shows_environment": ps_shows_environment,
    "ping_runs_long": ping_runs_long,
    "ping_is_heavy": ping_is_heavy,
    "names_private_ssh_file": names_private_ssh_file,
    "moves_danger_directory": moves_danger_directory,
}
