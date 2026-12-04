"""依存のライブラリのライセンスの一覧（THIRD_PARTY_LICENSES.txt）を作る（REQ-68。ADR-0002 決定4・ADR-0003）。

``python packaging/third_party_licenses.py [出力先]``。読むのは Python の標準の機能（importlib.metadata）だけで、依存は増やさない
（pip-licenses は使わない）。依存の名前と条件を読むのに packaging ライブラリも使うが、これは pytest がすでに入れているもの。

手順：
1. ``pyproject.toml`` の ``dependencies`` から、**この OS で入る**依存を、連れてくる依存も含めて順にたどる（条件 ``sys_platform == 'darwin'`` などを評価する）。
2. それぞれの名前・版・ライセンスの種類と、入っているライセンスのファイルの全文を書く。
3. Python 本体のライセンス・PyInstaller の起動部分の注記・xterm.js（パッケージのデータの LICENSE-xterm.txt）も書く。
4. **全文が見つからない依存があれば止める**（黙って抜かさない）。ただし、決まった表（``FALLBACKS``）にある依存だけは、次のように補う。
   ライセンスのファイルを配っていない依存について、同じ作者の同じ種類のライセンスの文（別の部品のファイル）か、宣言された種類の標準の文面に
   作者の名前（配布情報から読む）を添えたもの。補ったことは一覧の中にも書く。
"""

from __future__ import annotations

import importlib.metadata as metadata
import sys
import sysconfig
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from packaging.markers import default_environment
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

try:  # python packaging/<名前>.py で動かすとき・テストが読み込むとき、どちらも同じフォルダの release_common が読める
    import release_common
except ImportError:  # pragma: no cover
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import release_common

_LICENSE_NAME_PARTS: Final = ("LICEN", "COPYING", "NOTICE")
_MAX_FILE_BYTES: Final = 400_000

# ライセンスの文を配っていない依存の補い方。値は ("同じ作者の別の部品", 部品の名前) か ("標準の文面", ライセンスの種類)。
# 追加するときは、本当に配布物（wheel）にライセンスの文が無いことを確かめてから書く（あれば、それを使う）。
FALLBACKS: Final[dict[str, tuple[str, str]]] = {
    "pyobjc-core": ("同じ作者の別の部品", "pyobjc-framework-cocoa"),
    "pyobjc-framework-security": ("同じ作者の別の部品", "pyobjc-framework-cocoa"),
    "pyobjc-framework-uniformtypeidentifiers": ("同じ作者の別の部品", "pyobjc-framework-cocoa"),
    "pyserial": ("標準の文面", "BSD-3-Clause"),
    "proxy-tools": ("標準の文面", "MIT"),
}

_MIT_TEXT: Final = """Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE."""

_BSD3_TEXT: Final = """Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its contributors
   may be used to endorse or promote products derived from this software
   without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE."""

STANDARD_TEXTS: Final = {"MIT": _MIT_TEXT, "BSD-3-Clause": _BSD3_TEXT}

PYINSTALLER_NOTE: Final = """The executables in this distribution were built with PyInstaller
(https://pyinstaller.org). PyInstaller is licensed under the GNU General Public
License, version 2 or later, with a special exception: the exception allows the
bootloader and the runtime support code that PyInstaller places into a bundle
to be distributed as part of the bundled application, whatever the license of
that application is. The full text of PyInstaller's license is at
https://pyinstaller.org/en/stable/license.html"""


class LicenseError(RuntimeError):
    """ライセンスの全文が見つからないなど、一覧を作れない。"""


@dataclass(frozen=True)
class Entry:
    name: str
    version: str
    license_kind: str
    texts: tuple[tuple[str, str], ...]  # (ファイルの名前, 全文)
    note: str = ""


def _read_dependencies(pyproject: Path) -> list[str]:
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    return list(data["project"]["dependencies"])


def runtime_distributions(pyproject: Path, environment: dict[str, str] | None = None) -> list[metadata.Distribution]:
    """依存を、連れてくる依存も含めて順にたどる（この OS の条件で）。入っていなければ ``LicenseError``。

    ``extra`` の付いた依存（テスト用など）は連れてこない。
    """
    env = dict(default_environment()) if environment is None else dict(environment)
    env["extra"] = ""
    found: dict[str, metadata.Distribution] = {}
    queue = list(_read_dependencies(pyproject))
    while queue:
        text = queue.pop(0)
        try:
            requirement = Requirement(text)
        except InvalidRequirement as exc:
            raise LicenseError(f"依存の書き方を読めません：{text}（{exc}）") from None
        if requirement.marker is not None and not requirement.marker.evaluate(env):
            continue
        key = canonicalize_name(requirement.name)
        if key in found:
            continue
        try:
            dist = metadata.distribution(requirement.name)
        except metadata.PackageNotFoundError:
            raise LicenseError(f"依存 {requirement.name} がこの Python に入っていません（pip install -e . をしてから作ってください）") from None
        found[key] = dist
        queue.extend(dist.requires or [])
    return sorted(found.values(), key=lambda d: canonicalize_name(d.metadata["Name"]))


def _license_files(dist: metadata.Distribution) -> list[tuple[str, str]]:
    """配布情報の中にあるライセンスの文のファイル（名前・全文）。大きすぎる物・読めない物は飛ばす。

    拾うのは、(1) 名前に LICEN・COPYING・NOTICE を含むファイルと、(2) 配布情報の License-File に書かれた、
    .dist-info/licenses/ の下のファイル（pypdfium2 は LICENSES/Apache-2.0.txt・BUILD_LICENSES/zlib.txt のように、
    名前に LICENSE を含まない形で入れているため、(1) だけでは見つからない）。同じファイルは 1 回だけ、同じ文は 1 つにまとめて名前を並べる。
    """
    declared = {name.replace("\\", "/") for name in dist.metadata.get_all("License-File") or []}
    found: list[tuple[str, str]] = []
    seen_files: set[str] = set()
    for item in dist.files or []:
        parts = item.parts
        if not any(part.endswith(".dist-info") for part in parts[:1]):
            continue
        by_name = any(key in item.name.upper() for key in _LICENSE_NAME_PARTS)
        by_declaration = len(parts) >= 3 and parts[1] == "licenses" and "/".join(parts[2:]) in declared
        if not (by_name or by_declaration) or str(item) in seen_files:
            continue
        if item.suffix.lower() in (".so", ".yml", ".dsym") or "DWARF" in str(item):
            continue
        path = Path(str(dist.locate_file(item)))
        try:
            if path.stat().st_size > _MAX_FILE_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if len(text) >= 100:
            seen_files.add(str(item))
            label = str(Path(*parts[1:]))
            for index, (names, earlier) in enumerate(found):
                if earlier == text:  # 同じ文（別の名前で入っている）は 1 つにまとめる
                    found[index] = (f"{names}, {label}", earlier)
                    break
            else:
                found.append((label, text))
    return found


def _author_of(dist: metadata.Distribution) -> str:
    return dist.metadata.get("Author") or dist.metadata.get("Maintainer") or ""


def _kind_of(dist: metadata.Distribution) -> str:
    md = dist.metadata
    expression = md.get("License-Expression")
    if expression:
        return expression
    classifiers = [c.split("::")[-1].strip() for c in md.get_all("Classifier") or [] if c.startswith("License ::")]
    declared = (md.get("License") or "").strip()
    if declared and len(declared) <= 60 and "\n" not in declared:
        return declared
    return " / ".join(classifiers) if classifiers else "（宣言なし）"


def entry_of(dist: metadata.Distribution) -> Entry:
    name = dist.metadata["Name"]
    key = canonicalize_name(name)
    kind = _kind_of(dist)
    texts = _license_files(dist)
    if texts:
        return Entry(name, dist.version, kind, tuple(texts))
    fallback = FALLBACKS.get(key)
    if fallback is None:
        raise LicenseError(
            f"{name} {dist.version} のライセンスの全文が見つかりません。配布物に入れる前に、全文を確かめて "
            f"packaging/third_party_licenses.py の FALLBACKS に足すか、依存を見直してください")
    how, target = fallback
    if how == "同じ作者の別の部品":
        other = metadata.distribution(target)
        borrowed = _license_files(other)
        if not borrowed:
            raise LicenseError(f"{name} の補いに使う {target} にも、ライセンスの全文がありません")
        note = f"{name} の配布物にはライセンスの文のファイルが入っていないため、同じ作者・同じライセンスの {target} のファイルを載せています。"
        return Entry(name, dist.version, kind, tuple(borrowed), note)
    standard = STANDARD_TEXTS.get(target)
    if standard is None:
        raise LicenseError(f"{name} の補いの標準の文面（{target}）がありません")
    author = _author_of(dist)
    head = f"Copyright (c) {author}\n\n" if author else ""
    note = (f"{name} の配布物にはライセンスの文のファイルが入っていないため、宣言されたライセンスの種類（{target}）の標準の文面に、"
            f"作者の名前（配布情報の Author）を添えて載せています。")
    return Entry(name, dist.version, kind, ((f"（{target} の標準の文面）", head + standard),), note)


def python_license_text() -> str:
    """Python 本体のライセンス（標準ライブラリのフォルダの LICENSE.txt）。無ければ ``LicenseError``。"""
    stdlib = Path(sysconfig.get_path("stdlib"))
    for candidate in (stdlib / "LICENSE.txt", stdlib.parent / "LICENSE.txt"):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8", errors="replace").strip()
    raise LicenseError("Python 本体の LICENSE.txt が見つかりません")


def xterm_license_text(root: Path = release_common.REPO_ROOT) -> str:
    path = root / "src" / "commandpilot" / "gui" / "static" / "vendor" / "LICENSE-xterm.txt"
    if not path.is_file():
        raise LicenseError(f"xterm.js のライセンスの全文がありません：{path}")
    return path.read_text(encoding="utf-8").strip()


_RULE = "=" * 78


def _section(title: str, body: str) -> str:
    return f"{_RULE}\n{title}\n{_RULE}\n\n{body.strip()}\n"


def build_text(pyproject: Path = release_common.REPO_ROOT / "pyproject.toml", root: Path = release_common.REPO_ROOT) -> str:
    """一覧の全文。見つからない物があれば ``LicenseError``（何も作らない）。"""
    entries = [entry_of(dist) for dist in runtime_distributions(pyproject)]
    parts = [
        "CommandPilot: third-party licenses\n\n"
        "This file lists the third-party software that this distribution of CommandPilot contains or depends on,\n"
        "with the license text distributed with each one. CommandPilot itself is licensed under the Apache License,\n"
        "Version 2.0 (see LICENSE). Parts copied from other projects of the same series are listed in NOTICE.\n\n"
        "pyte (LGPL-3.0) and paramiko (LGPL-2.1) are not modified and are included as separate .py files (not merged\n"
        "into the compressed archive of the executables), so that you can replace them with another build of the library.\n"
    ]
    for entry in entries:
        body = [f"Version: {entry.version}\nLicense: {entry.license_kind}"]
        if entry.note:
            body.append(f"Note: {entry.note}")
        for file_name, text in entry.texts:
            body.append(f"--- {file_name} ---\n{text}")
        parts.append(_section(f"{entry.name}", "\n\n".join(body)))
    parts.append(_section("xterm.js 6.0.0 and @xterm/addon-fit 0.11.0 (the terminal display; MIT License)", xterm_license_text(root)))
    parts.append(_section(f"Python {sys.version_info.major}.{sys.version_info.minor} (the interpreter bundled in the executables)", python_license_text()))
    parts.append(_section("PyInstaller (the tool that built the executables)", PYINSTALLER_NOTE))
    return "\n".join(parts)


def write(path: Path, pyproject: Path = release_common.REPO_ROOT / "pyproject.toml", root: Path = release_common.REPO_ROOT) -> Path:
    text = build_text(pyproject, root)  # 先に全部作る。止まったときに、半端なファイルを残さない
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    out = Path(args[0]) if args else release_common.LICENSES_TEXT_PATH
    try:
        write(out)
    except LicenseError as exc:
        print(f"ライセンスの一覧を作れません：{exc}", file=sys.stderr)
        return 1
    print(f"書きました：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
