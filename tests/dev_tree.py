"""開発のリポジトリでだけ流すテストの印（REQ-68）。

公開用のリポジトリ（``packaging/export_public.py`` が書き出す木）には、``lab/``・``prototype/``・``docs/notes/``・まだ公開していないソフトの元のソース（``third_party_src/`` の一部）など、公開版に無い物がある。
それらを見るテストには ``@dev_tree_only`` を付ける。**開発のリポジトリ（``AGENTS.md`` があるとき）では今までどおり流れ**、公開用の木でだけ外れる
（``AGENTS.md`` は公開用の木に入らない。packaging/public-tree.toml）。開発のリポジトリでは、何も弱くならない。

モジュールの先頭で、そのファイルのテストを丸ごと外すときは ``skip_module_unless_dev_tree()``。
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
IS_DEV_TREE = (ROOT / "AGENTS.md").is_file()
REASON = "公開用の木には無い物（lab/・prototype/・docs/notes/ など）を見るテスト。開発のリポジトリ（AGENTS.md があるとき）でだけ流す"

dev_tree_only = pytest.mark.skipif(not IS_DEV_TREE, reason=REASON)


def skip_module_unless_dev_tree() -> None:
    if not IS_DEV_TREE:
        pytest.skip(REASON, allow_module_level=True)
