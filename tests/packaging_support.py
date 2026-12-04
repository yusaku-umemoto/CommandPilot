"""packaging/ の道具をテストから読み込む部品（REQ-68）。

packaging/ は Python のパッケージにしない（pytest や pip が使う同じ名前のライブラリと名前がぶつかるため）。道具はファイルの場所を指定して読み込み、
同じフォルダの道具どうしの ``import`` が通るよう、packaging/ のフォルダを import の探し先の**最後**に足す（前に足すと、ほかの名前を隠すおそれがある）。
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"

if str(PACKAGING) not in sys.path:
    sys.path.append(str(PACKAGING))


def load(file_name: str, module_name: str | None = None) -> ModuleType:
    """``packaging/<file_name>`` を、ファイルの場所を指定して読み込む。"""
    name = module_name or f"cp_packaging_{Path(file_name).stem}"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, PACKAGING / file_name)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                   env={"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "HOME": str(root), "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"})


def make_repo(root: Path, files: dict[str, str | bytes], *, track: bool = True) -> None:
    """``root`` に偽のリポジトリを作る（git init と、ファイルを index に入れるところまで。commit はしない）。"""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q")
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body if isinstance(body, bytes) else body.encode("utf-8"))
    if track:
        git(root, "add", "-A")


def hdiutil_can_make_a_dmg(work: Path) -> bool:
    """この環境で ``hdiutil create`` が使えるか（枠の中など、使えない環境がある）。小さな dmg を ``work`` の中に作って試す。"""
    if sys.platform != "darwin":
        return False
    source = work / "probe-src"
    source.mkdir(parents=True, exist_ok=True)
    (source / "x.txt").write_text("x", encoding="utf-8")
    done = subprocess.run(["hdiutil", "create", "-volname", "probe", "-srcfolder", str(source), "-ov", "-format", "UDZO", str(work / "probe.dmg")],
                          capture_output=True, text=True, timeout=300)
    return done.returncode == 0
