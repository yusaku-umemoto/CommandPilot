"""版の上げ忘れを見つける（ADR-0020 決定2）：``versions.lock`` の確かめと更新。

部品の版ごとに、組み立てた指示文の SHA-256 と、使う断片の版を ``versions.lock``（TOML）に持つ。断片は、できた版ごとに
ファイルの SHA-256 を持つ。形は次のとおり（値は例）::

    [parts.echo_summary."1"]
    prompt_sha256 = "…"
    fragments = { sample_rule = "v1" }

    [fragments.sample_rule]
    v1 = "…"
    v2 = "…"

確かめる処理（``check_lock``）は、合わないところを1件ずつ理由付きで返す（テストが落ちる）。

- 部品の今の版がロックに無い → lock を更新してください
- 版は同じなのに、組み立てた指示文（断片の版の選びを含む）が違う → 部品の版を上げてください
- ロックにある断片の版のファイルが書き換わった、または消えた → できた版の断片は書き換えず、新しい版のファイルを作ってください
- ロックに無い断片のファイルがある → lock を更新してください

更新の道具（開発用。commandpilot-cli のコマンドではない）::

    python -m commandpilot.parts.lock update   # 新しい部品の版と断片の版だけを足す。古い版の記録は消さない
    python -m commandpilot.parts.lock check    # 確かめるだけ

版が同じでハッシュが違うもの・書き換わった断片があれば、更新を断って版を上げるよう案内する（上げ忘れを黙って上書きしない）。
置き場所は ``--parts-dir``・``--fragments-dir``・``--lock-file`` で差し替えられる（見本のロックを更新するため）。
TOML の書き出しは標準ライブラリに無いので、決まった形を自前で書く。
"""

from __future__ import annotations

import argparse
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from commandpilot.parts.spec import (
    FRAGMENT_VERSION_PATTERN,
    NAME_PATTERN,
    PartError,
    PartPlaces,
    PartSpec,
    list_fragment_files,
    part_folders,
    read_spec,
    read_text_normalized,
    sha256_text,
)

KIND_PART_MISSING = "part_not_in_lock"
KIND_PROMPT_CHANGED = "prompt_changed"
KIND_FRAGMENT_CHANGED = "fragment_changed"
KIND_FRAGMENT_UNRECORDED = "fragment_not_in_lock"
KIND_PART_UNREADABLE = "part_unreadable"
KIND_LOCK_BROKEN = "lock_unreadable"

MSG_UPDATE = "lock を更新してください（python -m commandpilot.parts.lock update）"
MSG_RAISE_VERSION = "指示文か使う断片が変わりました。部品の版（part.toml の version）を上げてください"
MSG_NEW_FRAGMENT_VERSION = "できた版の断片は書き換えず、新しい版のファイルを作ってください"

LOCK_HEADER = (
    "# 部品の版ごとの指示文のハッシュ。python -m commandpilot.parts.lock update で更新する（手で書き換えない）。\n"
    "# 指示文か使う断片が変わったのに部品の版が同じなら、テストが落ちる。できた版の断片ファイルを書き換えても落ちる。\n"
)


@dataclass(frozen=True)
class LockProblem:
    kind: str
    subject: str  # 部品の名前（と版）、または断片の名前（と版）
    message: str

    def __str__(self) -> str:
        return f"{self.subject}: {self.message}"


@dataclass(frozen=True)
class LockData:
    """versions.lock の中身。parts は {部品の名前: {版: (指示文のハッシュ, {断片の名前: 版})}}、fragments は {断片の名前: {版: ハッシュ}}。"""

    parts: dict[str, dict[int, tuple[str, dict[str, str]]]]
    fragments: dict[str, dict[str, str]]


class LockFileError(Exception):
    """versions.lock が読めない・形が違う。"""


def empty_lock() -> LockData:
    return LockData({}, {})


def read_lock(path: Path) -> LockData:
    """versions.lock を読む。ファイルが無ければ空。形が違えば ``LockFileError``。"""
    if not path.is_file():
        return empty_lock()
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise LockFileError("versions.lock が TOML として読めません") from None
    return _parse(raw)


def _parse(raw: dict[str, Any]) -> LockData:
    if set(raw) - {"parts", "fragments"}:
        raise LockFileError("versions.lock に知らない項目があります")
    raw_parts = raw.get("parts", {})
    raw_fragments = raw.get("fragments", {})
    if not isinstance(raw_parts, dict):
        raise LockFileError("versions.lock の parts は表で書く必要があります")
    if not isinstance(raw_fragments, dict):
        raise LockFileError("versions.lock の fragments は表で書く必要があります")
    parts: dict[str, dict[int, tuple[str, dict[str, str]]]] = {}
    for name, versions in raw_parts.items():
        if not isinstance(versions, dict) or NAME_PATTERN.fullmatch(name) is None:
            raise LockFileError("versions.lock の parts の形が違います")
        for version_text, entry in versions.items():
            if not version_text.isdigit() or int(version_text) < 1 or not isinstance(entry, dict):
                raise LockFileError("versions.lock の部品の版の形が違います")
            digest = entry.get("prompt_sha256")
            fragments = entry.get("fragments")
            if set(entry) != {"prompt_sha256", "fragments"} or not isinstance(digest, str) or not isinstance(fragments, dict):
                raise LockFileError("versions.lock の部品の版の項目が違います")
            if not all(
                NAME_PATTERN.fullmatch(k) and isinstance(v, str) and FRAGMENT_VERSION_PATTERN.fullmatch(v)
                for k, v in fragments.items()
            ):
                raise LockFileError("versions.lock の断片の版の形が違います")
            parts.setdefault(name, {})[int(version_text)] = (digest, dict(fragments))
    fragments_out: dict[str, dict[str, str]] = {}
    for name, versions in raw_fragments.items():
        if (
            not isinstance(versions, dict)
            or NAME_PATTERN.fullmatch(name) is None
            or not all(FRAGMENT_VERSION_PATTERN.fullmatch(k) and isinstance(v, str) for k, v in versions.items())
        ):
            raise LockFileError("versions.lock の fragments の形が違います")
        fragments_out[name] = dict(versions)
    return LockData(parts, fragments_out)


def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render_lock(lock: LockData) -> str:
    """決まった形の TOML の文字にする（部品の名前順・版の数の順・断片の名前順・版の数の順）。"""
    lines = [LOCK_HEADER]
    for name in sorted(lock.parts):
        for version in sorted(lock.parts[name]):
            digest, fragments = lock.parts[name][version]
            inline = ", ".join(f"{k} = {_quote(v)}" for k, v in sorted(fragments.items()))
            lines.append(f'[parts.{name}."{version}"]')
            lines.append(f"prompt_sha256 = {_quote(digest)}")
            lines.append("fragments = {" + (f" {inline} " if inline else "") + "}")
            lines.append("")
    for name in sorted(lock.fragments):
        lines.append(f"[fragments.{name}]")
        for version in sorted(lock.fragments[name], key=lambda v: int(v[1:])):
            lines.append(f"{version} = {_quote(lock.fragments[name][version])}")
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


# --- 今の状態を集める ---


def _specs(places: PartPlaces) -> tuple[list[PartSpec], list[LockProblem]]:
    specs: list[PartSpec] = []
    problems: list[LockProblem] = []
    for folder in part_folders(places.parts_dir):
        try:
            specs.append(read_spec(folder, places.fragments_dir))
        except PartError as exc:
            problems.append(LockProblem(KIND_PART_UNREADABLE, folder.name, str(exc)))
    return specs, problems


def _fragment_hashes(places: PartPlaces) -> dict[str, dict[str, str]]:
    hashes: dict[str, dict[str, str]] = {}
    for name, versions in list_fragment_files(places.fragments_dir).items():
        for version, path in versions.items():
            hashes.setdefault(name, {})[version] = sha256_text(read_text_normalized(path))
    return hashes


def check_lock(places: PartPlaces) -> list[LockProblem]:
    """今の部品・断片が versions.lock と合うかを確かめる。合わないところを1件ずつ返す（空なら合っている）。"""
    try:
        lock = read_lock(places.lock_file)
    except LockFileError as exc:
        return [LockProblem(KIND_LOCK_BROKEN, "versions.lock", str(exc))]
    specs, problems = _specs(places)
    current = _fragment_hashes(places)

    for spec in specs:
        recorded = lock.parts.get(spec.name, {}).get(spec.version)
        subject = f"部品 {spec.name} 版 {spec.version}"
        if recorded is None:
            problems.append(LockProblem(KIND_PART_MISSING, subject, MSG_UPDATE))
        elif recorded[0] != spec.prompt_sha256 or recorded[1] != spec.fragment_map:
            problems.append(LockProblem(KIND_PROMPT_CHANGED, subject, MSG_RAISE_VERSION))

    for name, versions in sorted(lock.fragments.items()):
        for version, digest in sorted(versions.items()):
            now = current.get(name, {}).get(version)
            if now != digest:
                state = "書き換わりました" if now is not None else "消えました"
                problems.append(
                    LockProblem(KIND_FRAGMENT_CHANGED, f"断片 {name} {version}", f"{state}。{MSG_NEW_FRAGMENT_VERSION}")
                )
    for name, versions in sorted(current.items()):
        for version in sorted(versions):
            if version not in lock.fragments.get(name, {}):
                problems.append(LockProblem(KIND_FRAGMENT_UNRECORDED, f"断片 {name} {version}", MSG_UPDATE))
    return problems


@dataclass(frozen=True)
class UpdateResult:
    """更新の結果。refused があれば、何も書いていない。added は足した記録の説明。"""

    refused: tuple[LockProblem, ...]
    added: tuple[str, ...]
    written: bool


def update_lock(places: PartPlaces) -> UpdateResult:
    """新しい部品の版と新しい断片の版だけを足す。版が同じでハッシュが違うもの・書き換わった断片があれば、断って何も書かない。"""
    try:
        lock = read_lock(places.lock_file)
    except LockFileError as exc:
        return UpdateResult((LockProblem(KIND_LOCK_BROKEN, "versions.lock", str(exc)),), (), False)
    specs, problems = _specs(places)
    current = _fragment_hashes(places)
    added: list[str] = []

    parts = {name: dict(versions) for name, versions in lock.parts.items()}
    fragments = {name: dict(versions) for name, versions in lock.fragments.items()}

    for name, versions in sorted(fragments.items()):
        for version, digest in sorted(versions.items()):
            if current.get(name, {}).get(version) != digest:
                problems.append(LockProblem(KIND_FRAGMENT_CHANGED, f"断片 {name} {version}", MSG_NEW_FRAGMENT_VERSION))
    for spec in specs:
        recorded = parts.get(spec.name, {}).get(spec.version)
        if recorded is not None and (recorded[0] != spec.prompt_sha256 or recorded[1] != spec.fragment_map):
            problems.append(
                LockProblem(KIND_PROMPT_CHANGED, f"部品 {spec.name} 版 {spec.version}", MSG_RAISE_VERSION)
            )
    if problems:
        return UpdateResult(tuple(problems), (), False)

    for name, versions in sorted(current.items()):
        for version, digest in sorted(versions.items()):
            if version not in fragments.get(name, {}):
                fragments.setdefault(name, {})[version] = digest
                added.append(f"断片 {name} {version}")
    for spec in specs:
        if spec.version not in parts.get(spec.name, {}):
            parts.setdefault(spec.name, {})[spec.version] = (spec.prompt_sha256, spec.fragment_map)
            added.append(f"部品 {spec.name} 版 {spec.version}")

    if not added:
        return UpdateResult((), (), False)
    places.lock_file.write_text(render_lock(LockData(parts, fragments)), encoding="utf-8")
    return UpdateResult((), tuple(added), True)


# --- 開発用のコマンド（python -m commandpilot.parts.lock） ---


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m commandpilot.parts.lock", description="部品の版の記録（versions.lock）")
    parser.add_argument("action", choices=("update", "check"))
    parser.add_argument("--parts-dir", type=Path, default=None)
    parser.add_argument("--fragments-dir", type=Path, default=None)
    parser.add_argument("--lock-file", type=Path, default=None)
    args = parser.parse_args(argv)
    default = PartPlaces()
    places = PartPlaces(
        parts_dir=args.parts_dir or default.parts_dir,
        fragments_dir=args.fragments_dir or default.fragments_dir,
        lock_file=args.lock_file or default.lock_file,
    )
    if args.action == "check":
        problems = check_lock(places)
        for problem in problems:
            print(problem, file=sys.stderr)
        print("versions.lock と合っています" if not problems else f"{len(problems)} 件、合いません")
        return 1 if problems else 0
    result = update_lock(places)
    for problem in result.refused:
        print(problem, file=sys.stderr)
    if result.refused:
        print("更新しませんでした。上の理由を直してください", file=sys.stderr)
        return 1
    for line in result.added:
        print(f"足しました: {line}")
    print("更新しました" if result.written else "更新するものはありません")
    return 0


if __name__ == "__main__":
    sys.exit(main())
