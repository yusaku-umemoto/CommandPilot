"""REQ-34 の CLI のテストの共通の道具。値はすべて架空。keyring はメモリ（conftest の memory_keyring）。

人の入力は、偽の端末（isatty が真の StringIO）と偽の伏せ読み（main の差し込み口。CLI の引数ではない）で渡す。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

from commandpilot.cli.main import main
from commandpilot.settings.paths import ENV_DATA
from tests.protected_support import World
from tests.transfer_support import Home


class FakeTty(io.StringIO):
    """isatty が真の入出力（人が端末で打っているのと同じ扱い）。"""

    def isatty(self) -> bool:
        return True


class SecretScript:
    """伏せ読みの代わり。決めた答えを順に返し、聞かれた文を覚える。"""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.answers.pop(0)


def run(argv: list[str], home: Home, *, typed: str = "", tty: bool = True, secrets: SecretScript | None = None,
        environ: dict[str, str] | None = None):
    """CLI を1回動かす。（終了コード, 標準出力, 標準エラー）。``tty`` が偽なら、標準入力・標準出力とも端末ではない（パイプと同じ）。"""
    out, err = (FakeTty() if tty else io.StringIO()), io.StringIO()
    stdin = FakeTty(typed) if tty else io.StringIO(typed)
    code = main(argv, environ={ENV_DATA: str(home.root), **(environ or {})}, stdout=out, stderr=err, stdin=stdin,
                secret_prompt=secrets if secrets is not None else SecretScript())
    return code, out.getvalue(), err.getvalue()


def snapshot(home: Home) -> dict[str, bytes | None]:
    """設定のファイルと監査ログと保管庫の中身（変わっていないことを確かめる）。"""
    return home.snapshot()


def audit_entries(world: World) -> list[dict]:
    if not world.audit_file.exists():
        return []
    return [json.loads(line) for line in world.audit_file.read_text("utf-8").splitlines()]


def last_audit(world: World, kind: str) -> dict | None:
    found = [entry for entry in audit_entries(world) if entry["kind"] == kind]
    return found[-1] if found else None


def new_home(tmp_path: Path) -> Home:
    """機器3台・フォルダの設定・資格情報・登録コマンド・ホスト鍵2件が入った、CLI 用の置き場所（すべて確かめ済み）。"""
    return Home(tmp_path / "me", cli=True).fill()
