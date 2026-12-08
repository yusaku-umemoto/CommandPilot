"""REQ-68：版は1か所（今は 0.1.1）。CLI の ``--version``・``pilot-call capabilities`` の ``version``・画面の起動情報の ``version`` が、同じ1か所の値を使う。

1か所は ``src/commandpilot/__init__.py`` の ``__version__``。``pyproject.toml`` の値とは ``tests/test_project.py`` でも合わせている。
配る形を作る道具（packaging/）も同じ値を、文として読む。値はすべて架空。
"""

from __future__ import annotations

import io
import json
import re
import tomllib
from pathlib import Path

import commandpilot
from commandpilot.cli.main import main
from commandpilot.settings.paths import ENV_DATA
from tests.gui.helpers import Rig

ROOT = Path(__file__).resolve().parent.parent
VERSION = "0.1.1"


def run(argv: list[str], data: Path):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, environ={ENV_DATA: str(data)}, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def test_the_version_is_0_1_0_in_the_code_and_pyproject_reads_it_from_there():
    # REQ-89：pyproject.toml に版は書かず、dynamic で commandpilot.__version__ を読む
    assert commandpilot.__version__ == VERSION
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "version" not in project["project"] and "version" in project["project"]["dynamic"]
    assert project["tool"]["setuptools"]["dynamic"]["version"]["attr"] == "commandpilot.__version__"


def test_the_cli_the_capabilities_and_the_screen_show_the_same_version(tmp_path: Path):
    code, out, _ = run(["--version"], tmp_path)
    assert code == 0 and out == f"CommandPilot {VERSION}\n"
    code, out, _ = run(["--version", "--json"], tmp_path)
    assert code == 0 and json.loads(out) == {"product": "CommandPilot", "version": VERSION}
    code, out, err = run(["pilot-call", "capabilities"], tmp_path)
    assert code == 0 and err == "" and json.loads(out)["version"] == VERSION
    rig = Rig(tmp_path / "rig")
    try:
        assert rig.api.app_info()["version"] == VERSION
    finally:
        rig.close()


def test_the_version_is_written_in_one_place_in_the_product_code():
    """製品のコードに「版の値そのもの」を書くのは ``__init__.py`` の1か所だけ（ほかは ``__version__`` を読む）。"""
    pattern = re.compile(r"^\s*__version__\s*=", re.MULTILINE)
    writers = [path for path in (ROOT / "src" / "commandpilot").rglob("*.py") if pattern.search(path.read_text(encoding="utf-8"))]
    assert writers == [ROOT / "src" / "commandpilot" / "__init__.py"]


def test_the_title_of_the_window_does_not_carry_a_version():
    """画面に新しく版を出す所は作らない（依頼書：出しているなら同じ値を使う。今はウィンドウの題も設定の窓も版を出していない）。"""
    from commandpilot.gui import title

    assert title.APP_TITLE == "CommandPilot"
    html = (ROOT / "src" / "commandpilot" / "gui" / "static" / "index.html").read_text(encoding="utf-8")
    assert "0.0.1" not in html and VERSION not in html
