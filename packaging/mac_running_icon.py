"""Mac で動いている間（Dock）のキャラクター版アイコンを作る道具（REQ-95 件42。作り方の記録。配る物には入れない）。

Mac の Dock は、アイコンの画像に余白と角丸をつけない（``.app`` の ``.icns`` は、余白と角丸が画像の中に入っている）。
キャラクター版の元の画像（``CommandPilot_Character_1024.png``。四角いまま）を Dock に出すと、角が四角く見えるので、
``.icns`` と同じ余白と角丸の画像を作って、リポジトリに入れる（``CommandPilot_Character_Mac_1024.png``）。

作り方（決まった手順。同じ入力から、いつも同じ透明度の画像ができる）：
1. 元の画像を 824×824 に縮める（1024 のうち 100〜924 に絵を置くため）
2. 1024×1024 の透明の台の (100, 100) に置く
3. ``CommandPilot_Business.icns`` の 1024 の絵の透明度を型にして、外を透明にする（``.icns`` と同じ余白と角丸になる）
4. 画像の付帯情報は入れない

元の画像と Windows の ``.ico`` は変えない。使い方：``python packaging/mac_running_icon.py``（作った画像を ``src/commandpilot/gui/icons/`` に書く）。
Pillow が要る（アプリの依存に入っている）。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Final

from PIL import Image

import release_common as rc

SIZE: Final = 1024
MARGIN: Final = 100  # .icns の余白（1024 のうち 100〜924 に絵がある）
INNER: Final = SIZE - 2 * MARGIN  # 824
SOURCE_NAME: Final = "CommandPilot_Character_1024.png"
SHAPE_NAME: Final = rc.APP_ICON_MAC  # 型にする .icns（ピクセル風。配る物の .app のアイコンと同じ）
OUTPUT_NAME: Final = rc.RUNNING_ICON_CHARACTER_MAC


def shape_alpha(icns_path: Path) -> Image.Image:
    """``.icns`` の 1024 の絵の透明度（余白と角丸の型）。"""
    with Image.open(icns_path) as icns:
        icns.load()  # 開いたときは、いちばん大きい絵（512 の 2 倍＝ 1024）
        if icns.size != (SIZE, SIZE):
            raise ValueError(f"{icns_path.name} に 1024×1024 の絵がありません（{icns.size}）")
        return icns.convert("RGBA").getchannel("A")


def build(source_path: Path, icns_path: Path) -> Image.Image:
    """Mac 用のキャラクター版の画像（1024×1024・RGBA）を作る。"""
    with Image.open(source_path) as source:
        if source.size != (SIZE, SIZE):
            raise ValueError(f"{source_path.name} が 1024×1024 ではありません（{source.size}）")
        inner = source.convert("RGB").resize((INNER, INNER), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    canvas.paste(inner.convert("RGBA"), (MARGIN, MARGIN))
    canvas.putalpha(shape_alpha(icns_path))
    return canvas


def write(image: Image.Image, output: Path) -> None:
    """付帯情報なしで書く（ICC・テキスト・EXIF は入れない）。"""
    image.save(output, format="PNG", optimize=True)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    folder = Path(args[0]) if args else rc.ICON_DIR
    image = build(folder / SOURCE_NAME, folder / SHAPE_NAME)
    write(image, folder / OUTPUT_NAME)
    print(f"書きました：{folder / OUTPUT_NAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
