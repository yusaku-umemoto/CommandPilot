"""CLI の LLM（Claude Code・Codex）の場所の探し方と、動くかの確かめ（REQ-81 件14・27）。CommandPilot が書いた（写しではない）。

- 探し方：欄に場所が入っていれば、その場所だけを見る。空欄なら PATH を探し、無ければ「よくある入れ場所」を探す。
  Mac の .app は Dock や Finder から開くと PATH が最小（/usr/bin など）になり、~/.local/bin や /opt/homebrew/bin の CLI が見つからないため。
- 確かめ：`<場所> --version` を1回だけ動かし、版の1行を取る。標準入力は空・時間切れは 10 秒（まとまりごと止める）。
  環境変数はキーの変数を除いたものを渡す（cli_env）。出力は最初の1行だけ・制御文字を除いて 200 字まで。
- 設定もキーも読まない。何も書かない。
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

CODEX_CLI = "codex-cli"
CLAUDE_CODE_CLI = "claude-code-cli"
PROGRAM_NAMES = {CODEX_CLI: "codex", CLAUDE_CODE_CLI: "claude"}
DISPLAY_NAMES = {CODEX_CLI: "Codex CLI", CLAUDE_CODE_CLI: "Claude Code CLI"}

SOURCE_FIELD = "field"  # 欄に入っていた場所
SOURCE_PATH = "path"  # PATH から
SOURCE_COMMON = "common"  # よくある入れ場所から
VERSION_TIMEOUT_SECONDS = 10
VERSION_MAX_CHARS = 200

_IS_WINDOWS = sys.platform.startswith("win")


def common_dirs(environ: Mapping[str, str] | None = None, platform: str | None = None) -> list[Path]:
    """CLI のよくある入れ場所（この順に探す）。テストでは空にする（本物の CLI を動かさないため）。"""
    env = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    if platform.startswith("win"):
        appdata = env.get("APPDATA")
        profile = env.get("USERPROFILE")
        found = []
        if appdata:
            found.append(Path(appdata) / "npm")
        if profile:
            found.append(Path(profile) / ".local" / "bin")
        return found
    home = Path(env.get("HOME") or Path.home())
    return [
        home / ".local" / "bin",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
        home / ".npm-global" / "bin",
        home / ".claude" / "local",
    ]


@dataclass(frozen=True)
class CliLocation:
    """探した結果。path が None なら見つからなかった。source は SOURCE_*（見つからなければ None）。searched は探した場所の名前の並び。"""

    path: str | None
    source: str | None
    searched: tuple[str, ...]

    @property
    def common_dir(self) -> str | None:
        """よくある入れ場所で見つけたときの、そのフォルダ（子の PATH に足す）。それ以外は None。"""
        return str(Path(self.path).parent) if self.path is not None and self.source == SOURCE_COMMON else None


def _env_path(env: Mapping[str, str]) -> str | None:
    return next((value for name, value in env.items() if name.upper() == "PATH"), None)


def _search_text(dirs: Sequence[Path]) -> tuple[str, ...]:
    return tuple(str(item) for item in dirs)


def locate_cli(
    kind: str, cli_path: str | None, env: Mapping[str, str], *, common: Sequence[Path] | None = None
) -> CliLocation:
    """CLI の場所を探す。欄（cli_path）に入っていればその場所だけ。空欄なら env の PATH、次によくある入れ場所。"""
    program = PROGRAM_NAMES.get(kind, kind)
    if cli_path:
        found = shutil.which(cli_path, path=_env_path(env))
        return CliLocation(None if found is None else os.path.abspath(found), None if found is None else SOURCE_FIELD, (cli_path,))
    found = shutil.which(program, path=_env_path(env))
    if found is not None:
        return CliLocation(os.path.abspath(found), SOURCE_PATH, ("PATH",))
    dirs = list(common_dirs(env) if common is None else common)
    for folder in dirs:
        found = shutil.which(program, path=str(folder))
        if found is not None:
            return CliLocation(os.path.abspath(found), SOURCE_COMMON, ("PATH", *_search_text(dirs)))
    return CliLocation(None, None, ("PATH", *_search_text(dirs)))


def with_common_dir(env: Mapping[str, str], location: CliLocation) -> dict[str, str]:
    """よくある入れ場所で見つけたときだけ、子の PATH の先頭にそのフォルダを足す（node で動く CLI が node を見つけるため）。"""
    result = dict(env)
    folder = location.common_dir
    if folder is None:
        return result
    key = next((name for name in result if name.upper() == "PATH"), "PATH")
    current = result.get(key)
    result[key] = folder if not current else folder + os.pathsep + current
    return result


@dataclass(frozen=True)
class VersionResult:
    """版の確かめの結果。version は取れた版の1行（取れなければ None）。problem は取れなかった理由の言葉（取れたら None）。"""

    version: str | None
    problem: str | None


def _clean_line(raw: bytes | None) -> str | None:
    if not raw:
        return None
    text = raw.decode("utf-8", errors="replace")
    for line in text.splitlines():
        cleaned = "".join(ch for ch in line if unicodedata.category(ch) not in ("Cc", "Cf")).strip()
        if cleaned:
            return cleaned[:VERSION_MAX_CHARS]
    return None


def _stop(process: subprocess.Popen) -> None:
    """時間切れのとき、子のプロセスもまとめて止める。"""
    try:
        if _IS_WINDOWS:
            root = os.environ.get("SYSTEMROOT", r"C:\Windows")
            subprocess.run(
                [str(Path(root) / "System32" / "taskkill.exe"), "/F", "/T", "/PID", str(process.pid)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                creationflags=0x08000000,
            )
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass
    try:
        process.kill()
    except OSError:
        pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    for pipe in (process.stdin, process.stdout, process.stderr):
        if pipe is not None:
            try:
                pipe.close()
            except OSError:
                pass


def cli_version(path: str, env: Mapping[str, str], *, timeout: float = VERSION_TIMEOUT_SECONDS) -> VersionResult:
    """`<path> --version` を1回だけ動かして、版の1行を返す。取れなければ、その理由を言葉で返す。"""
    options: dict[str, object] = (
        {"creationflags": 0x08000000 | 0x00000200} if _IS_WINDOWS else {"start_new_session": True}
    )
    try:
        process = subprocess.Popen(
            [path, "--version"], env=dict(env), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            shell=False, **options,
        )
    except OSError:
        return VersionResult(None, "起動できませんでした（実行する権限か、ファイルの形式を確認してください）")
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _stop(process)
        return VersionResult(None, f"{int(timeout)} 秒以内に応答しませんでした")
    except BaseException:
        _stop(process)
        raise
    line = _clean_line(stdout)
    if process.returncode != 0:
        return VersionResult(None, f"終了コード {process.returncode} で終わりました")
    if line is None:
        line = _clean_line(stderr)
    if line is None:
        return VersionResult(None, "版の表示が空でした")
    return VersionResult(line, None)


__all__ = [
    "CLAUDE_CODE_CLI", "CODEX_CLI", "DISPLAY_NAMES", "PROGRAM_NAMES", "SOURCE_COMMON", "SOURCE_FIELD", "SOURCE_PATH",
    "CliLocation", "VersionResult", "cli_version", "common_dirs", "locate_cli", "with_common_dir",
]
