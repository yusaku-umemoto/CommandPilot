"""公開用のリポジトリに入れる物を、手元のフォルダに書き出す（REQ-68）。

``python packaging/export_public.py <出力先>``

- 写す物は、**git が管理しているファイルのうち、``packaging/public-tree.toml`` の「入れる物」の一覧に当たる物だけ**（一覧に無い物は入れない）。
  中身は作業中のフォルダから読む。git の履歴は写さない
- 止まる場合：出力先が空でない・リポジトリの中にある、手元の語の一覧（``.public-export/scan-words.txt``）が無い、
  入れる物の中に手元の環境の情報が見つかった
- 手元の環境の情報の確かめ（写す前に全部。見つかったら、場所を出して**何も写さずに**止まる。ファイルの名前も確かめる）：
  私的な IPv4 のアドレス（10/8・172.16/12・192.168/16・100.64/10・リンクローカル 169.254/16。前に英数字が付いていても）・
  私的な IPv6 のアドレス（リンクローカルとユニークローカル）・メールアドレス（例のドメインは許す。許す語で塗りつぶす前の行に当てる）・
  利用者の名前の入ったホームのパス（``/Users/<名前>/``・``C:\\Users\\<名前>\\``）・
  本物の鍵の塊（BEGIN の行の後に、長い base64 の行が続く物）・よく知られた API キーの頭・手元の語の一覧の語
- **見ない物（限界）**：バイナリ（NUL を含む・UTF-8 でない。png・xlsx・zip など）は、中身を見ず、ファイルの名前だけを確かめる。
  画像の中の文字や、zip の中のファイルの中身は確かめられないので、バイナリを入れる物に足すときは、人が中身を確かめる
- 写した後に、出力先を全部確かめ直す。出力先のファイルの組が、一覧から作った組と同じかも確かめる
- GitHub のリポジトリを作る・push することはしない（決定者がする）

``--include-untracked`` は、まだ git に入れていないファイルも対象にする（手元での試しの確かめ用。公開の書き出しでは使わない）。
"""

from __future__ import annotations

import argparse
import fnmatch
import ipaddress
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Final

try:
    import release_common as rc
except ImportError:  # pragma: no cover
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import release_common as rc

TREE_FILE: Final = rc.PACKAGING_DIR / "public-tree.toml"

KIND_IPV4: Final = "private_ipv4"
KIND_IPV6: Final = "private_ipv6"
KIND_EMAIL: Final = "email"
KIND_KEY_BLOCK: Final = "key_block"
KIND_API_KEY: Final = "api_key"
KIND_WORD: Final = "word"
KIND_USER_PATH: Final = "user_path"
KIND_FILENAME: Final = "filename"
KINDS: Final = (KIND_IPV4, KIND_IPV6, KIND_EMAIL, KIND_KEY_BLOCK, KIND_API_KEY, KIND_WORD, KIND_USER_PATH)

# 前に付くのが数字と点のときだけ除く（文字が付いた ``ver`` + 私的なアドレスを見逃さない。点で長く続く版の番号は拾わない）
_IPV4: Final = re.compile(r"(?<![0-9.])([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})(?![0-9]|\.[0-9])")
_IPV6: Final = re.compile(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![0-9A-Fa-f:])")
_USER_PATHS: Final = (
    re.compile(r"(?<![A-Za-z0-9_])/" + "Users" + r"/([^/\\\s\"'<>`]+)/"),  # 道具の中に書いても自分に引っかからないよう、語を分けて書く
    re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:(?:\\{1,2}|/)Users(?:\\{1,2}|/)([^/\\\s\"'<>`]+)(?:\\|/)"),
)
_EMAIL: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+-]*@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})")
_KEY_BLOCK: Final = re.compile(r"-----BEGIN [A-Z0-9 ]+-----[ \t]*\r?\n(?:[A-Za-z0-9+/=]{40,}[ \t]*\r?\n)")
_API_KEYS: Final = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),
)
# 私的なアドレスの範囲（10/8・172.16/12・192.168/16・100.64/10）。この道具の中に書いても確かめに引っかからないよう、数を分けて書く
_PRIVATE_NETWORKS: Final = tuple(
    ipaddress.ip_network(f"{a}.{b}.0.0/{bits}")
    for a, b, bits in ((10, 0, 8), (172, 16, 12), (192, 168, 16), (100, 64, 10), (169, 254, 16)))
# 私的な IPv6（リンクローカルとユニークローカル。fd で始まる物を含む）。IPv4 と同じく、頭の数を分けて書く
_PRIVATE_NETWORKS_V6: Final = tuple(ipaddress.ip_network(f"{head:x}::/{bits}") for head, bits in ((0xFE80, 10), (0xFC00, 7)))


class ExportError(RuntimeError):
    """書き出せない。文は日本語で、直し方まで書く。"""


@dataclass(frozen=True)
class Exception_:
    """名指しの例外：そのファイルの、その形の見つかり方だけを通す。"""

    file: str
    kind: str
    reason: str
    match: str = ""
    match_prefix: str = ""
    line_contains: str = ""


@dataclass(frozen=True)
class Config:
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    never: tuple[str, ...]
    words_file: str
    allowed_words: tuple[str, ...]
    allowed_emails: tuple[str, ...]
    allowed_email_domains: tuple[str, ...]
    allowed_email_suffixes: tuple[str, ...]
    exceptions: tuple[Exception_, ...]


@dataclass(frozen=True)
class Finding:
    file: str
    line: int  # 0 は、ファイルの名前
    kind: str
    text: str  # 見つかった文字（鍵は頭の数文字だけ）

    def render(self) -> str:
        where = self.file if self.line == 0 else f"{self.file}:{self.line}"
        return f"{where}：{self.kind}：{self.text}"


@dataclass
class ScanResult:
    findings: list[Finding] = field(default_factory=list)
    used_exceptions: set[int] = field(default_factory=set)  # exceptions の番号


def load_config(path: Path = TREE_FILE) -> Config:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ExportError(f"入れる物の一覧を読めません：{path}（{exc}）") from None
    tree, scan = data.get("tree", {}), data.get("scan", {})
    exceptions: list[Exception_] = []
    for item in scan.get("exception", []):
        entry = Exception_(item.get("file", ""), item.get("kind", ""), item.get("reason", ""), item.get("match", ""),
                           item.get("match_prefix", ""), item.get("line_contains", ""))
        if not entry.file or entry.kind not in KINDS or not entry.reason or not (entry.match or entry.match_prefix or entry.line_contains):
            raise ExportError(f"名指しの例外の書き方が足りません（file・kind・reason と、match・match_prefix・line_contains のどれか1つ以上が要る）：{item}")
        exceptions.append(entry)
    include = tuple(tree.get("include", ()))
    if not include:
        raise ExportError("入れる物の一覧（[tree] include）が空です")
    return Config(
        include=include, exclude=tuple(tree.get("exclude", ())), never=tuple(tree.get("never", ())),
        words_file=scan.get("words_file", ""), allowed_words=tuple(scan.get("allowed_words", ())),
        allowed_emails=tuple(scan.get("allowed_emails", ())),
        allowed_email_domains=tuple(scan.get("allowed_email_domains", ())),
        allowed_email_suffixes=tuple(scan.get("allowed_email_suffixes", ())), exceptions=tuple(exceptions))


# ---- 一覧に当たるか ----
def matches(path: str, pattern: str, *, anywhere: bool = False) -> bool:
    """``path``（/ 区切りの相対パス）が ``pattern`` に当たるか。

    - 末尾が ``/``：フォルダ（その下すべて）。リポジトリの直下からのパスに当てる（``tests/`` は直下の tests だけ。``prototype/tests/`` には当たらない）。
      先頭が ``**/`` なら、どの場所のフォルダにも当たる（``**/__pycache__/``）
    - / を含まないファイルの書き方：``anywhere=True``（除く物）ならどの場所のファイル名にも当たる（``*.pyc``・``.DS_Store``）。
      ``anywhere=False``（入れる物）なら、直下のそのファイルだけ（``README.md`` は直下の README.md だけ。``prototype/README.md`` には当たらない）
    - ほかは、リポジトリの直下からのパスに当てる（``*`` と ``?`` が使える）
    """
    parts = PurePosixPath(path).parts
    if pattern.endswith("/"):
        folder = pattern[:-1]
        if folder.startswith("**/"):
            segments = tuple(PurePosixPath(folder[3:]).parts)
            folders = parts[:-1]
            return any(all(fnmatch.fnmatchcase(folders[i + j], seg) for j, seg in enumerate(segments))
                       for i in range(len(folders) - len(segments) + 1))
        prefix = tuple(PurePosixPath(folder).parts)
        return len(parts) > len(prefix) and all(fnmatch.fnmatchcase(part, seg) for part, seg in zip(parts, prefix, strict=False))
    if "/" not in pattern and anywhere:
        return fnmatch.fnmatchcase(parts[-1], pattern)
    return fnmatch.fnmatchcase(path, pattern)


def selected(paths: list[str], config: Config) -> list[str]:
    """``paths`` のうち、入れる物の一覧に当たり、除く物に当たらない物（並びは paths のまま）。"""
    return [p for p in paths
            if any(matches(p, pattern) for pattern in config.include) and not any(matches(p, pattern, anywhere=True) for pattern in config.exclude)]


# ---- 確かめ ----
def _shown(kind: str, text: str) -> str:
    if kind in (KIND_API_KEY, KIND_KEY_BLOCK):
        return text[:6] + "…（伏せています）"
    return text if len(text) <= 80 else text[:77] + "…"


def _mask_allowed(text: str, allowed: tuple[str, ...]) -> str:
    out = text
    for word in allowed:
        out = re.sub(re.escape(word), lambda m: " " * len(m.group(0)), out, flags=re.IGNORECASE)
    return out


def _is_private(octets: tuple[str, ...]) -> bool:
    values = [int(o) for o in octets]
    if any(v > 255 for v in values):
        return False
    address = ipaddress.ip_address(".".join(str(v) for v in values))
    return any(address in network for network in _PRIVATE_NETWORKS)


def _is_private_v6(text: str) -> bool:
    try:
        address = ipaddress.IPv6Address(text)
    except ValueError:
        return False
    return any(address in network for network in _PRIVATE_NETWORKS_V6)


def _email_allowed(address: str, domain: str, config: Config) -> bool:
    lowered = domain.lower()
    return (address.lower() in config.allowed_emails or lowered in config.allowed_email_domains
            or any(lowered.endswith(s) for s in config.allowed_email_suffixes))


def scan_text(text: str, config: Config, words: tuple[str, ...]) -> list[tuple[int, str, str, str]]:
    """文を確かめる。見つかった (行番号, 形, 見つかった文字, その行) の並び。例外は当てていない。"""
    found: list[tuple[int, str, str, str]] = []
    masked = _mask_allowed(text, config.allowed_words)
    lines = text.splitlines()
    masked_lines = masked.splitlines()
    for number, (line, masked_line) in enumerate(zip(lines, masked_lines, strict=False), start=1):
        for m in _IPV4.finditer(masked_line):
            if _is_private(m.groups()):
                found.append((number, KIND_IPV4, m.group(0), line))
        for m in _IPV6.finditer(masked_line):
            if _is_private_v6(m.group(0)):
                found.append((number, KIND_IPV6, m.group(0), line))
        # メールは、許す語で塗りつぶす前の行に当てる（``<許す名前>@gmail.com`` が塗りつぶしで見えなくならないように）
        for m in _EMAIL.finditer(line):
            if not _email_allowed(m.group(0), m.group(1), config):
                found.append((number, KIND_EMAIL, m.group(0), line))
        for pattern in _USER_PATHS:
            for m in pattern.finditer(line):
                found.append((number, KIND_USER_PATH, m.group(0), line))
        for pattern in _API_KEYS:
            for m in pattern.finditer(masked_line):
                found.append((number, KIND_API_KEY, m.group(0), line))
        lowered = masked_line.lower()
        for word in words:
            if word.lower() in lowered:
                found.append((number, KIND_WORD, word, line))
    for m in _KEY_BLOCK.finditer(text):
        number = text.count("\n", 0, m.start()) + 1
        found.append((number, KIND_KEY_BLOCK, m.group(0).splitlines()[0], lines[number - 1] if number <= len(lines) else ""))
    return found


def _excepted(config: Config, file: str, kind: str, text: str, line: str) -> int | None:
    for index, entry in enumerate(config.exceptions):
        if entry.file != file or entry.kind != kind:
            continue
        if entry.match and entry.match != text:
            continue
        if entry.match_prefix and not text.startswith(entry.match_prefix):
            continue
        if entry.line_contains and entry.line_contains not in line:
            continue
        return index
    return None


def read_words(path: Path) -> tuple[str, ...]:
    """手元の語の一覧（1行に1語。空行と ``#`` で始まる行は飛ばす）。無ければ止まる（確かめずに出すことはしない）。"""
    if not path.is_file():
        raise ExportError(
            f"手元の語の一覧がありません：{path}\n"
            "確かめずに書き出すことはしません。人の名前の部分・メールの名前の部分・手元の機械や実験室の機器の名前を、"
            "1行に1語で書いたファイルを置いてください（git には入れません）")
    words = tuple(line.strip() for line in path.read_text(encoding="utf-8").splitlines()
                  if line.strip() and not line.lstrip().startswith("#"))
    if not words:
        raise ExportError(f"手元の語の一覧が空です：{path}")
    return words


def _read_text(path: Path) -> str | None:
    """テキストならその中身。バイナリ（NUL を含む・UTF-8 でない）は None（名前だけ確かめる）。"""
    data = path.read_bytes()
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def scan_files(root: Path, files: list[str], config: Config, words: tuple[str, ...]) -> ScanResult:
    """``root`` の下の ``files`` を確かめる（名前と中身）。例外に当たった物は、見つかりに入れない。"""
    result = ScanResult()
    for name in files:
        for _, kind, text, _line in scan_text(name, config, words):  # ファイルの名前
            result.findings.append(Finding(name, 0, KIND_FILENAME if kind == KIND_WORD else kind, _shown(kind, text)))
        body = _read_text(root / name)
        if body is None:
            continue
        for number, kind, text, line in scan_text(body, config, words):
            index = _excepted(config, name, kind, text, line)
            if index is not None:
                result.used_exceptions.add(index)
                continue
            result.findings.append(Finding(name, number, kind, _shown(kind, text)))
    return result


# ---- 出力先・git ----
def tracked_files(root: Path, *, include_untracked: bool = False) -> list[str]:
    """git が管理しているファイル（``--include-untracked`` なら、まだ入れていない物も）。作業中のフォルダに無い物は外す。"""
    argv = ["git", "ls-files", "-z", "--cached"]
    if include_untracked:
        argv += ["--others", "--exclude-standard"]
    try:
        out = subprocess.run(argv, cwd=root, check=True, capture_output=True).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ExportError(f"git のファイルの一覧を取れません：{exc}") from None
    names = sorted({n for n in out.decode("utf-8").split("\0") if n})
    return [n for n in names if (root / n).exists() or (root / n).is_symlink()]


def check_output_dir(out: Path, root: Path) -> None:
    resolved, repo = out.resolve(), root.resolve()
    if resolved == repo or repo in resolved.parents or resolved in repo.parents:
        raise ExportError(f"出力先がリポジトリの中（または外側）です：{out}。リポジトリの外の、別のフォルダを指定してください")
    if out.exists():
        if not out.is_dir():
            raise ExportError(f"出力先がフォルダではありません：{out}")
        if any(out.iterdir()):
            raise ExportError(f"出力先が空ではありません：{out}（何も消さず、何も写さずに止めます。空のフォルダを指定してください）")


def listed_in(out: Path) -> list[str]:
    return sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file() or p.is_symlink())


@dataclass(frozen=True)
class Exported:
    files: tuple[str, ...]
    unused_exceptions: tuple[Exception_, ...]


def export(out: Path, *, root: Path = rc.REPO_ROOT, config_file: Path = TREE_FILE, words_file: Path | None = None,
           include_untracked: bool = False) -> Exported:
    """入れる物を ``out`` に書き出す。止まるときは ``ExportError``（見つかった物は文の中に全部書く。何も写さない）。"""
    config = load_config(config_file)
    check_output_dir(out, root)
    words = read_words(words_file if words_file is not None else root / config.words_file)
    files = selected(tracked_files(root, include_untracked=include_untracked), config)
    if not files:
        raise ExportError("入れる物が1つもありません（git に入れてありますか）")
    links = [n for n in files if (root / n).is_symlink()]
    if links:
        raise ExportError("シンボリックリンクは書き出せません：" + "、".join(links))
    result = scan_files(root, files, config, words)
    if result.findings:
        raise ExportError(_findings_text(result.findings, "手元の環境の情報らしい物が見つかりました。何も写さずに止めます"))
    out.mkdir(parents=True, exist_ok=True)
    for name in files:
        target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / name, target)
    again = listed_in(out)
    if again != sorted(files):
        extra = sorted(set(again) - set(files))
        missing = sorted(set(files) - set(again))
        raise ExportError(f"出力先のファイルの組が、一覧から作った組と違います（多い：{extra}、足りない：{missing}）")
    recheck = scan_files(out, again, config, words)
    if recheck.findings:
        raise ExportError(_findings_text(recheck.findings, "書き出した後の確かめで、手元の環境の情報らしい物が見つかりました"))
    unused = tuple(entry for index, entry in enumerate(config.exceptions) if index not in result.used_exceptions)
    return Exported(tuple(files), unused)


def _findings_text(findings: list[Finding], head: str) -> str:
    lines = [f"{head}（{len(findings)} 件）："]
    lines += [f"  - {f.render()}" for f in findings[:100]]
    if len(findings) > 100:
        lines.append(f"  …ほか {len(findings) - 100} 件")
    lines.append("直すか、直せない物は packaging/public-tree.toml に、ファイルと文字を名指しした例外を、理由を添えて足してください")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="export_public.py", description="公開用のリポジトリに入れる物を、手元のフォルダに書き出す")
    parser.add_argument("output", type=Path, help="出力先（空のフォルダ。リポジトリの外）")
    parser.add_argument("--include-untracked", action="store_true", help="git に入れていないファイルも対象にする（手元での試しの確かめ用）")
    parser.add_argument("--words-file", type=Path, default=None, help="手元の語の一覧（既定は public-tree.toml の words_file）")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        done = export(args.output, words_file=args.words_file, include_untracked=args.include_untracked)
    except ExportError as exc:
        print(f"書き出せませんでした：{exc}", file=sys.stderr)
        return 1
    for entry in done.unused_exceptions:
        print(f"注意：使われなかった名指しの例外があります（要らなければ消してください）：{entry.file}（{entry.kind}）", file=sys.stderr)
    print(f"{len(done.files)} 個のファイルを書き出しました：{args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
