"""人が確かめた印（REQ-34。ADR-0006 決定4 の注記・ADR-0015）。

安全に関わる操作（保護された設定の変更・機器やフォルダを移す・自動ログインの聞く形・ホスト鍵の受け入れ・受け入れ直し・記録を消す）を書く中核の口
（safety/protected/operations.py・safety/hostkeys/operations.py）は、この印を受け取る。**印が要るのに無ければ、何も書かずに断る**。

印を作る口は ``human_confirmed`` だけ。呼んでよいのは、画面の確認の窓を押した後の処理（gui/bridge.py）と、CLI の「端末で打った答えを比べる関数」
（cli/confirm_tty.py）の2か所だけ。引数・環境変数・ファイル・標準入力のパイプから作る口は無い（tests/test_protected_rules.py が見張る）。
印には封印の値があり、同じ形の値を別の所で組み立てても、封印が合わなければ ``is_confirmed`` は偽になる。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

HOW_SCREEN: Final = "screen"  # 確認の窓の「変更する」「受け入れて接続」などを押した
HOW_TTY: Final = "tty"  # 端末で、人が確かめる文字（yes・機器の名前）を打った
_SEAL: Final = object()


@dataclass(frozen=True)
class Confirmed:
    """人が確かめた印。``human_confirmed`` でだけ作る。"""

    how: str
    _seal: object = field(default=None, repr=False, compare=False)


def human_confirmed(how: str) -> Confirmed:
    """人が確かめた印を作る（呼んでよい場所は、上の説明のとおり）。"""
    if how not in (HOW_SCREEN, HOW_TTY):
        raise ValueError("確認方法は screen か tty")
    return Confirmed(how, _SEAL)


def is_confirmed(mark: object) -> bool:
    """印が、``human_confirmed`` で作ったものか。"""
    return isinstance(mark, Confirmed) and mark._seal is _SEAL
