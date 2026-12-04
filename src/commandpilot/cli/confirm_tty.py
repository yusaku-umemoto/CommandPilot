"""CLI の「人が確かめた」を作る、1か所（REQ-34。ADR-0006 決定4 の注記・ADR-0015）。

安全に関わる操作（保護された設定の変更・機器やフォルダを移す・自動ログインの聞く形・ホスト鍵の受け入れ・受け入れ直し・記録を消す）は、
**人が端末で打っているとき（TTY）だけ**できる。TTY とは、標準入力と標準出力の両方が端末であること。

- ``Terminal``：人が打つ入力の口（ふつうの行と、伏せる行）。入力が読めない（終わり・空）ときは「行わない」にする
- ``confirm_yes``・``confirm_name``：**端末で打った答えを比べる関数**。合ったときだけ「人が確かめた印」（safety/protected/confirmed.py の ``Confirmed``）を返し、
  合わなければ（打ち間違い・空・入力の終わり）None を返す。**CLI で印を作るのは、この2つの関数の戻り値だけ**（``human_confirmed`` を呼ぶのは、このファイルだけ。
  tests/test_protected_rules.py が見張る）。確かめる文字・指紋・機器の名前を、引数・環境変数・ファイル・標準入力のパイプから受ける口は無い
  （TTY でなければ、呼ぶ前に断る。``--yes`` のような確認を飛ばす引数も作らない）
- ``refuse_without_tty``：TTY でないときの断り（何も変えずに、終了コード 2）
- ``show_confirmation``：確認の中身（前後で何が変わるか・承認なしで送られるようになる例・警告）を、画面の確認の窓と同じ組み立てで端末に出す

出力・誤りの文に、秘密・合言葉・パスワードは入れない。ファイルや機器から来た文字は、制御文字を ``\\xNN`` にして出す。
"""

from __future__ import annotations

import getpass
from collections.abc import Callable
from typing import Any, TextIO

from commandpilot.cli import render_config
from commandpilot.cli.exit_codes import ExitCode
from commandpilot.safety.protected.confirmed import HOW_TTY, Confirmed, human_confirmed

SecretPrompt = Callable[[str], str]
MAX_NAME_ATTEMPTS = 3  # 機器の名前を打ち間違えてよい回数（画面の受け入れ直しと同じ）
YES = "yes"

NEED_TTY_SUFFIX = "（標準入力と標準出力の両方が端末のときだけ。引数・環境変数・ファイル・パイプでは確かめられません）"


def default_secret_prompt(prompt: str) -> str:
    """伏せて1行読む（getpass）。テストは main の差し込み口で差し替える。"""
    return getpass.getpass(prompt)


def is_tty(stream: object) -> bool:
    isatty = getattr(stream, "isatty", None)
    try:
        return bool(isatty()) if callable(isatty) else False
    except (OSError, ValueError):
        return False


class Terminal:
    """人が打つ入力の口。``tty`` が偽のとき、呼ぶ側は何も変えずに断る（この口で読まない）。"""

    def __init__(self, stdin: TextIO, out: TextIO, err: TextIO, secret_prompt: SecretPrompt | None = None) -> None:
        self._stdin = stdin
        self._err = err
        self._secret = secret_prompt if secret_prompt is not None else default_secret_prompt
        self.tty = is_tty(stdin) and is_tty(out)

    def line(self, prompt: str) -> str:
        """1行読む。入力が終わっていれば ``EOFError``。"""
        self._err.write(prompt)
        self._err.flush()
        text = self._stdin.readline()
        if text == "":
            raise EOFError
        return text.rstrip("\r\n")

    def secret(self, prompt: str) -> str:
        """伏せて1行読む（打った文字を画面に出さない。既定は getpass）。"""
        return self._secret(prompt)


def refuse_without_tty(what: str, err: TextIO) -> int:
    """TTY でないときの断り。何も変えない。``what`` は「何は人が端末で打つときだけか」の文。"""
    print(f"{what}は、人が端末で打つときだけできます{NEED_TTY_SUFFIX}。何も変えていません", file=err)
    return int(ExitCode.REJECTED)


def show_confirmation(confirm: dict[str, Any], err: TextIO) -> None:
    """確認の中身を端末に出す（画面の確認の窓と同じ組み立て）。"""
    text = render_config.render_confirm_view(confirm)
    if text:
        print(text, file=err)


def confirm_yes(term: Terminal, prompt: str) -> Confirmed | None:
    """端末で ``yes`` と打ったときだけ、人が確かめた印を返す。打ち間違い・空・入力の終わりは None（行わない）。"""
    try:
        answer = term.line(prompt)
    except EOFError:
        return None
    if answer.strip() != YES:
        return None
    return human_confirmed(HOW_TTY)


def confirm_name(term: Terminal, name: str, prompt: str, err: TextIO) -> Confirmed | None:
    """端末で機器の名前を打ったときだけ、人が確かめた印を返す（前後の空白と大文字・小文字は見ない。画面と同じ）。
    3回まで打ち直せる。3回間違える・空・入力の終わりは None（行わない）。"""
    wanted = name.strip().casefold()
    for attempt in range(1, MAX_NAME_ATTEMPTS + 1):
        try:
            answer = term.line(prompt)
        except EOFError:
            return None
        typed = answer.strip().casefold()
        if typed and typed == wanted:
            return human_confirmed(HOW_TTY)
        if attempt < MAX_NAME_ATTEMPTS:
            print(f"名前が合いません（あと {MAX_NAME_ATTEMPTS - attempt} 回打てます）。何も変えていません", file=err)
    return None
