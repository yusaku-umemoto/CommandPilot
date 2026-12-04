"""部品の決まり（ADR-0020 決定1・2）：part.toml の読み込みと、指示文の組み立て。

部品は1つのフォルダ。フォルダの名前が部品の名前（英小文字・数字・``_``）。中身は次の4つだけ。

- ``part.toml``：名前・版・入出力の型の名前・使うモデルの種類・使う断片と版（どれも必須。知らない項目は誤り）
- ``prompt.md``：この部品だけの指示文（型の JSON は書かない）
- ``part.py``：入出力の型と、LLM を1回呼ぶ関数 ``run``
- ``cases/``：入力・偽の LLM の答え・決め手

::

    name = "echo_summary"
    version = 1
    input = "EchoInput"
    output = "EchoOutput"
    model = "fast"                       # fast か strong（役割）。使うプロファイルとの結び付けは config.toml の [llm]（REQ-57）
    fragments = { sample_rule = "v1" }   # 使う断片と版。断片を使わない部品は {}

共通の断片は ``fragments/<名前>/v<N>.md``。部品の ``part.toml`` で版を固定する（自動で最新を追わない）。

組み立てた指示文＝断片（part.toml に書いた順）＋ prompt.md。ファイルは UTF-8 の文字として読み、改行は ``\\n`` にそろえる
（Windows で CRLF になっていても同じ文になり、ハッシュも同じになる）。それぞれの末尾の改行を落とし、空行1つでつなぎ、
最後に改行を1つ付ける。

この部品の枠は、端末・作業記録・伏せ字の処理を知らない（依存の向き。ADR-0004）。
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

NAME_PATTERN = re.compile(r"[a-z0-9_]+")
FRAGMENT_VERSION_PATTERN = re.compile(r"v[1-9][0-9]*")
FRAGMENT_FILE_PATTERN = re.compile(r"(v[1-9][0-9]*)\.md")
MODEL_KINDS = ("fast", "strong")
PART_TOML = "part.toml"
PROMPT_FILE = "prompt.md"
PART_FILE = "part.py"
CASES_DIR = "cases"
PART_ITEMS = (PART_TOML, PROMPT_FILE, PART_FILE, CASES_DIR)  # 部品のフォルダに置いてよいもの（__pycache__ は除く）
_TOML_KEYS = ("name", "version", "input", "output", "model", "fragments")

_PACKAGE_DIR = Path(__file__).resolve().parent.parent
PRODUCT_PARTS_DIR = _PACKAGE_DIR / "parts"
PRODUCT_FRAGMENTS_DIR = _PACKAGE_DIR / "fragments"
PRODUCT_LOCK_FILE = PRODUCT_PARTS_DIR / "versions.lock"


class PartError(Exception):
    """部品の決まりに合わない（part.toml・断片・part.py の誤り）。文は場所と理由だけで、利用者の入力は入れない。"""


@dataclass(frozen=True)
class PartPlaces:
    """部品のフォルダ・断片のフォルダ・versions.lock の置き場所。既定は製品の場所。

    枠の関数の引数として差し替えられる（テストが見本の置き場所を渡す）。CLI の公開の引数にはしない
    （利用者やデバッグ中の LLM が、任意のフォルダの part.py を動かせないように）。
    """

    parts_dir: Path = PRODUCT_PARTS_DIR
    fragments_dir: Path = PRODUCT_FRAGMENTS_DIR
    lock_file: Path = PRODUCT_LOCK_FILE


@dataclass(frozen=True)
class PartSpec:
    """part.toml と、組み立てた指示文。"""

    name: str
    version: int
    input_name: str
    output_name: str
    model: str
    fragments: tuple[tuple[str, str], ...]  # (断片の名前, 版)。part.toml に書いた順
    folder: Path
    instruction: str  # 組み立てた指示文（断片＋prompt.md）

    @property
    def prompt_sha256(self) -> str:
        return sha256_text(self.instruction)

    @property
    def fragment_label(self) -> str:
        """関所の依頼と作業記録に書く断片の版。「名前=版」を名前の順に , でつなぐ（例 ``sample_rule=v1``。断片が無ければ空）。"""
        return ",".join(f"{name}={version}" for name, version in sorted(self.fragments))

    @property
    def fragment_map(self) -> dict[str, str]:
        return dict(sorted(self.fragments))


def is_part_name(value: object) -> bool:
    return isinstance(value, str) and NAME_PATTERN.fullmatch(value) is not None


def read_text_normalized(path: Path) -> str:
    """UTF-8 の文字として読み、改行を ``\\n`` にそろえる。"""
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        raise PartError(f"{path.name} がありません") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise PartError(f"{path.name} を読めません（{type(exc).__name__}）") from None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def fragment_file(fragments_dir: Path, name: str, version: str) -> Path:
    return fragments_dir / name / f"{version}.md"


def assemble_instruction(parts: list[str]) -> str:
    """文章（断片…、prompt.md の順）の末尾の改行を落とし、空行1つでつなぎ、最後に改行を1つ付ける。"""
    return "\n\n".join(text.rstrip("\n") for text in parts) + "\n"


def list_fragment_files(fragments_dir: Path) -> dict[str, dict[str, Path]]:
    """断片のフォルダの中の ``<名前>/v<N>.md`` を全部。{断片の名前: {版: ファイル}}。"""
    found: dict[str, dict[str, Path]] = {}
    if not fragments_dir.is_dir():
        return found
    for folder in sorted(fragments_dir.iterdir()):
        if not folder.is_dir() or NAME_PATTERN.fullmatch(folder.name) is None:
            continue
        for path in sorted(folder.iterdir()):
            match = FRAGMENT_FILE_PATTERN.fullmatch(path.name)
            if match is not None and path.is_file():
                found.setdefault(folder.name, {})[match.group(1)] = path
    return found


def part_folders(parts_dir: Path) -> list[Path]:
    """part.toml のあるフォルダ（名前順）。"""
    if not parts_dir.is_dir():
        return []
    return [p for p in sorted(parts_dir.iterdir()) if p.is_dir() and (p / PART_TOML).is_file()]


def unexpected_items(folder: Path) -> list[str]:
    """部品のフォルダにある、決まった4つ以外のもの（__pycache__ は除く）。"""
    return sorted(p.name for p in folder.iterdir() if p.name not in PART_ITEMS and p.name != "__pycache__")


def _identifier(value: Any, key: str) -> str:
    if not isinstance(value, str) or not value.isidentifier():
        raise PartError(f"part.toml の {key} は、part.py の中の型の名前（英数字と _）で書いてください")
    return value


def read_spec(folder: Path, fragments_dir: Path) -> PartSpec:
    """part.toml・prompt.md・断片を読んで、部品の決まりを確かめ、指示文を組み立てる（part.py は読み込まない）。"""
    try:
        raw = tomllib.loads(read_text_normalized(folder / PART_TOML))
    except tomllib.TOMLDecodeError:
        raise PartError("part.toml が TOML として読めません") from None
    for key in raw:
        if key not in _TOML_KEYS:
            raise PartError(f"part.toml に知らない項目があります: {key}")
    for key in _TOML_KEYS:
        if key not in raw:
            raise PartError(f"part.toml に {key} がありません")

    name = raw["name"]
    if not is_part_name(name):
        raise PartError("part.toml の name は、英小文字・数字・_ だけで書いてください")
    if name != folder.name:
        raise PartError("part.toml の name がフォルダの名前と違います")
    version = raw["version"]
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise PartError("part.toml の version は1以上の整数で書いてください")
    input_name = _identifier(raw["input"], "input")
    output_name = _identifier(raw["output"], "output")
    model = raw["model"]
    if model not in MODEL_KINDS:
        raise PartError(f"part.toml の model は {' か '.join(MODEL_KINDS)} で書いてください")
    fragments_raw = raw["fragments"]
    if not isinstance(fragments_raw, dict):
        raise PartError("part.toml の fragments は表（{ 名前 = \"v1\" }）で書いてください")

    fragments: list[tuple[str, str]] = []
    texts: list[str] = []
    for fragment_name, fragment_version in fragments_raw.items():
        if NAME_PATTERN.fullmatch(fragment_name) is None:
            raise PartError(f"断片の名前は、英小文字・数字・_ だけで書いてください: {fragment_name}")
        if not isinstance(fragment_version, str) or FRAGMENT_VERSION_PATTERN.fullmatch(fragment_version) is None:
            raise PartError(f"断片 {fragment_name} の版は v1・v2 の形で書いてください")
        path = fragment_file(fragments_dir, fragment_name, fragment_version)
        if not path.is_file():
            raise PartError(f"断片のファイルがありません: {fragment_name}/{fragment_version}.md")
        fragments.append((fragment_name, fragment_version))
        texts.append(read_text_normalized(path))
    texts.append(read_text_normalized(folder / PROMPT_FILE))

    return PartSpec(
        name=name,
        version=version,
        input_name=input_name,
        output_name=output_name,
        model=model,
        fragments=tuple(fragments),
        folder=folder,
        instruction=assemble_instruction(texts),
    )
