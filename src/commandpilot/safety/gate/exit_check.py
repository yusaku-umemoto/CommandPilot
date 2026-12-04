"""結果の検査：終了コード（ADR-0013 決定2 の6。REQ-37）。

Linux の終了コードは0以外を「想定外」とする。例外は、終了コード1を想定どおりとする一覧（``safety/rules/linux.yaml`` の ``exit_code_one_ok``：
``grep``・``diff``・``test``・``[``・``cmp``）。行が1本のパイプだけで、最後のコマンドが一覧に当たるときだけ（``ps aux | grep x`` は想定どおり、
``grep x f && ls`` は想定外）。2以上の値は、どのコマンドでも想定外。終了コードが無い（目印が使えず、プロンプトで終わりを決めた）ときは「判定なし」。

機器（機種 cisco-ios。REQ-48）は終了コードを見ない。出力を照合用の写し（エスケープ列と上書きを直したもの）にして、行ごとに先頭の空白を外し、
一覧（``cisco-ios.yaml`` の ``error_patterns``：``% Invalid input detected``・``%Error`` など。``%`` の直後に空白が無い形も含む）の
どれかで始まる行があれば想定外にする（大文字小文字は区別する）。ログの行（行の頭が ``%``、続いて英大文字・数字・``_``・``-`` が1文字以上、
そのあと ``:``。``%SYS-5-CONFIG_I:``）は、一覧に照らす前に外す。小文字を含む ``%Error`` などはこの形に当たらない（REQ-49）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from commandpilot.safety.classify import Rules, exit_one_is_expected
from commandpilot.terminal.normalize import matching_copy

EXPECTED: Final = "expected"
UNEXPECTED: Final = "unexpected"
NO_VERDICT: Final = "no_verdict"  # 終了コードが無い（プロンプトで判定した）
_LOG_LINE: Final = re.compile(r"%[A-Z0-9_-]+:")  # ログの行（%SYS-5-CONFIG_I: …）。大文字小文字は区別する


@dataclass(frozen=True)
class ExitVerdict:
    status: str
    exit_code: int | None
    text: str

    @property
    def expected(self) -> bool:
        return self.status == EXPECTED


def check_exit_code(command: str, exit_code: int | None, *, rules: Rules) -> ExitVerdict:
    """送ったコマンド（素の文字）と終了コードから、想定どおりかを決める。"""
    if exit_code is None:
        return ExitVerdict(NO_VERDICT, None, "終了コードが無いので、結果の判定はしません（プロンプトに戻ったことで終わりと決めています）")
    if exit_code == 0:
        return ExitVerdict(EXPECTED, 0, "終了コード0（想定どおり）")
    if exit_code == 1 and exit_one_is_expected(command, rules=rules):
        return ExitVerdict(EXPECTED, 1, "終了コード1ですが、このコマンドは「見つからない・違いがある・偽」を1で通知するため、想定どおりです")
    return ExitVerdict(UNEXPECTED, exit_code, f"終了コード{exit_code}（想定外）")


def uses_device_errors(rules: Rules) -> bool:
    """機器のエラーの形で結果を検査する一覧か（機種 cisco-ios。終了コードは見ない）。"""
    return rules.network is not None and bool(rules.network.error_patterns)


def find_device_error(output: str, *, rules: Rules) -> str | None:
    """出力に、機器のエラーの形で始まる行があれば、その形（一覧の文字）を返す。無ければ None。出力の行そのものは返さない。"""
    if rules.network is None or not rules.network.error_patterns:
        return None
    for line in matching_copy(output).replace("\r", "\n").split("\n"):
        text = line.lstrip()
        if _LOG_LINE.match(text):
            continue  # ログの行（%SYS-5-CONFIG_I: …）はエラーの形ではない
        for pattern in rules.network.error_patterns:
            if text.startswith(pattern):
                return pattern
    return None


def device_error_verdict(found: str | None, *, last: bool) -> ExitVerdict:
    """1手の出力全体を1回だけ照らした結果から、送った1行の結果を作る。``last`` は、最後に送った行か。"""
    if found is None:
        return ExitVerdict(EXPECTED, None, "機器のエラーの形の行はありません。終了コードは見ません")
    if last:
        return ExitVerdict(
            UNEXPECTED, None,
            f"出力に機器のエラーの形（{found}）の行があります。続けて送ったときは、どの行のエラーかは決めません",
        )
    return ExitVerdict(NO_VERDICT, None, f"出力に機器のエラーの形（{found}）の行があります。続けて送ったので、この行のエラーかは決めません")
