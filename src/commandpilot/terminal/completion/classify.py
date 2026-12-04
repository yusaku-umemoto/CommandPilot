"""入力待ちの分類（ADR-0011 決定1 の②・ADR-0012 決定2。REQ-35）。

終わりが来ないまま出力が止まったとき、最後の行を次の順で当て、先に当たったものを返す（どれでもなければ ``None``）：

1. パスワード  2. 確認の質問  3. ページャ  4. 続きの入力  5. 全画面のアプリ（代替画面に入っていて、ページャでない）

パスワードと確認の質問の両方に見える行は、順に当てるのでパスワードになる。形は ``terminal/prompts.py`` の1か所にある。
このファイルは分けるだけで、答えは送らない（答えを返すかどうかは ``pager.py`` と、承認を持つ呼ぶ側が決める）。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final

from commandpilot.terminal.prompts import (
    is_confirm_prompt,
    is_continuation_prompt,
    is_password_prompt,
    pager_answer,
)

PASSWORD: Final = "password"
CONFIRM: Final = "confirm"
PAGER: Final = "pager"
CONTINUATION: Final = "continuation"
FULLSCREEN: Final = "fullscreen"
WAITING_KINDS: Final = (PASSWORD, CONFIRM, PAGER, CONTINUATION, FULLSCREEN)


@dataclass(frozen=True)
class Waiting:
    """入力待ちの種類。``answer`` は、ページャのときだけ入る「返すべき文字」（Space か q）。"""

    kind: str
    answer: str | None = None


def classify_last_line(
    line: str,
    *,
    in_alt_screen: bool = False,
    extra_passwords: Iterable[str] = (),
    extra_pagers: Iterable[str] = (),
) -> Waiting | None:
    """最後の行（エスケープ列を除いたもの）を、入力待ちの分類の順に当てる。"""
    if is_password_prompt(line, extra_passwords):
        return Waiting(PASSWORD)
    if is_confirm_prompt(line):
        return Waiting(CONFIRM)
    answer = pager_answer(line, in_alt_screen=in_alt_screen, extra=extra_pagers)
    if answer is not None:
        return Waiting(PAGER, answer)
    if is_continuation_prompt(line):
        return Waiting(CONTINUATION)
    if in_alt_screen:
        return Waiting(FULLSCREEN)
    return None


class PagerAdditionError(ValueError):
    """利用者が足そうとしたページャの表示が、パスワードか確認の質問の形に当たるため断る（ADR-0012 決定2）。"""

    def __init__(self, text: str, reason: str) -> None:
        self.text = text
        self.reason = reason
        super().__init__(f"ページャの表示として足せません（{reason}）: {text!r}")


# 足すときに、含んでいたら断る語（大文字・小文字は区別しない）
_FORBIDDEN_WORDS: Final = ("password", "passphrase", "[confirm]", "[y/n]", "(yes/no)")
# 決まったパスワードと確認の質問の見本の行。足す表示がこの行の一部分になっていたら断る
# （``?``・``]?``・``:`` のような短い表示は、確認の質問やパスワードの行にも当たってしまうため）
_SAMPLE_LINES: Final = (
    "Password:",
    "[sudo] password for admin:",
    "Enter passphrase for key '/home/admin/.ssh/id_ed25519':",
    "Proceed with reload? [confirm]",
    "Continue? [y/N]",
    "Do you want to continue? [Y/n]",
    "Are you sure you want to continue connecting (yes/no/[fingerprint])?",
    "Destination filename [startup-config]?",
)


def check_pager_addition(text: str) -> str:
    """足すページャの表示を検査する。通れば前後の空白を除いた文字を返し、通らなければ ``PagerAdditionError``。

    断る場合（断った理由には、その表示の文字だけを入れる）：空・空白だけ、表示そのものがパスワードか確認の質問と
    判定される、決まった語を含む、決まった見本の行の一部分になっている。
    """
    if not isinstance(text, str) or not text.strip():
        raise PagerAdditionError(str(text), "空です")
    shown = text.strip()
    if is_password_prompt(shown) or is_confirm_prompt(shown):
        raise PagerAdditionError(text, "パスワードか確認の質問の形に当たります")
    lowered = shown.casefold()
    if any(word in lowered for word in _FORBIDDEN_WORDS):
        raise PagerAdditionError(text, "パスワードか確認の質問に使う語を含みます")
    if any(lowered in sample.casefold() for sample in _SAMPLE_LINES):
        raise PagerAdditionError(text, "パスワードか確認の質問の行の一部分になります")
    return shown


def check_pager_additions(items: Iterable[str]) -> tuple[str, ...]:
    """足すページャの表示をすべて検査する。1つでも通らなければ ``PagerAdditionError``（何も足さない）。"""
    return tuple(check_pager_addition(item) for item in items)
