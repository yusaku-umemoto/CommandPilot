"""部品を探して読み込み、1回動かす（ADR-0020 決定1）。

- 置き場所の下で、part.toml のあるフォルダを探す。部品の名前の決まりに合わない名前・見つからない名前は断る
  （パスの外へ出ないよう、先に名前を確かめる）
- part.py は、ファイルの場所を指定して読み込む（部品ごとに別の名前で読み込み、同じ名前の別の場所と混ざらない）
- 中身の決まりを確かめる：型の名前が実在し pydantic の型であること、呼ぶ関数 ``run`` があること、断片のファイルがあること
- 製品の部品のフォルダに、決まった4つ以外のもの（__pycache__ は除く）が無いことは ``unexpected_items`` で確かめる（テストが使う）
"""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from pydantic import BaseModel

from commandpilot.parts.runtime import (
    LlmPort,
    PartDone,
    PartHalted,
    PartResult,
    PartStopped,
    Sender,
)
from commandpilot.parts.spec import (
    CASES_DIR,
    PART_FILE,
    PartError,
    PartPlaces,
    PartSpec,
    is_part_name,
    part_folders,
    read_spec,
)

RUN_FUNCTION = "run"


@dataclass(frozen=True)
class LoadedPart:
    """読み込んだ部品。run は ``run(llm, 入力) -> 出力`` の形の関数。"""

    spec: PartSpec
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    run: Callable[[LlmPort, Any], BaseModel]

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def cases_dir(self) -> Path:
        return self.spec.folder / CASES_DIR


def _import_file(path: Path, part_name: str) -> ModuleType:
    key = f"commandpilot_part_{part_name}_{hashlib.sha1(str(path.resolve()).encode()).hexdigest()[:10]}"
    spec = importlib.util.spec_from_file_location(key, path)
    if spec is None or spec.loader is None:
        raise PartError("part.py を読み込めません")
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module  # pydantic が型の名前を引くために必要
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001 - 部品のコードの誤りは、どんな例外でも「読めない部品」として知らせる
        sys.modules.pop(key, None)
        raise PartError(f"part.py を読み込めません（{type(exc).__name__}）") from None
    return module


def _model(module: ModuleType, name: str, key: str) -> type[BaseModel]:
    found = getattr(module, name, None)
    if not (isinstance(found, type) and issubclass(found, BaseModel)):
        raise PartError(f"part.py に、part.toml の {key} に書いた pydantic の型 {name} がありません")
    return found


def load_part(folder: Path, fragments_dir: Path) -> LoadedPart:
    """部品のフォルダを読み込む。決まりに合わなければ ``PartError``。"""
    spec = read_spec(folder, fragments_dir)
    if not (folder / PART_FILE).is_file():
        raise PartError("part.py がありません")
    if not (folder / CASES_DIR).is_dir():
        raise PartError("cases/ がありません")
    module = _import_file(folder / PART_FILE, spec.name)
    input_model = _model(module, spec.input_name, "input")
    output_model = _model(module, spec.output_name, "output")
    run = getattr(module, RUN_FUNCTION, None)
    if not callable(run):
        raise PartError(f"part.py に LLM を呼ぶ関数 {RUN_FUNCTION} がありません")
    return LoadedPart(spec, input_model, output_model, run)


def find_part_folder(places: PartPlaces, name: str) -> Path:
    """部品の名前からフォルダを探す。名前の決まりに合わない・見つからないときは ``PartError``。"""
    if not is_part_name(name):
        raise PartError("部品の名前は、英小文字・数字・_ だけで書いてください")
    folder = places.parts_dir / name
    if not (folder.is_dir() and (folder / "part.toml").is_file()):
        raise PartError(f"部品 {name} が見つかりません")
    return folder


def load_part_by_name(places: PartPlaces, name: str) -> LoadedPart:
    return load_part(find_part_folder(places, name), places.fragments_dir)


@dataclass(frozen=True)
class PartEntry:
    """一覧の1件。読めた部品は part、読めなかった部品は error（と名前だけ）。"""

    name: str
    part: LoadedPart | None = None
    error: str | None = None


def discover_parts(places: PartPlaces) -> list[PartEntry]:
    """置き場所の下の部品を全部読む（名前順）。読めない部品は理由付きで返す。"""
    entries: list[PartEntry] = []
    for folder in part_folders(places.parts_dir):
        try:
            entries.append(PartEntry(folder.name, part=load_part(folder, places.fragments_dir)))
        except PartError as exc:
            entries.append(PartEntry(folder.name, error=str(exc)))
    return entries


def run_part(part: LoadedPart, input_value: BaseModel, send: Sender) -> PartResult:
    """部品を1回動かす。口の先（send）は呼ぶ側が差し込む。"""
    port = LlmPort(part.spec, send)
    try:
        output = part.run(port, input_value)
    except PartStopped as stopped:
        return PartHalted(stopped.reason, stopped.detail, stopped.result, stopped.preview, port.answered, port.known_secrets)
    if not isinstance(output, part.output_model):
        raise PartError(f"部品 {part.name} の run が、出力の型 {part.spec.output_name} の値を返しませんでした")
    if port.answered is None:
        raise PartError(f"部品 {part.name} の run が LLM を呼びませんでした（1部品は LLM を1回呼びます）")
    return PartDone(output, port.answered, port.known_secrets)
