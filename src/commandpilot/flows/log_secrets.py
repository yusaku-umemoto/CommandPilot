"""ログの調査（``commandpilot-cli logs investigate``）で、秘密のファイルを読むコマンドの出力を LLM に渡さないための判定（REQ-92。ADR-0017 決定2・決定6、ADR-0014）。

ログは「どの機種の機器のログか」が分からない。そこで、**持っている機種の一覧（Linux・Cisco IOS）を全部当て、1つでも秘密のファイルの印が付けば渡さない**。
送信ゲートと同じ分類（``safety/classify``）を使うので、一覧の ``secret_file``（paths・commands の全部）と、利用者が足したルール（``user-rules/``）が効く。

- 今の仮の判定（``tools/secret_files.py`` の ``reads_secret_file``）も残して、両方を当てる。仮の判定で止まっているものは、必ず止まったまま
- 分類が例外で終わったコマンドは渡さない
- 改行・制御文字（タブを除く）・行の区切りの文字が入ったコマンドは、分類に当てずに渡さない（1行の分類が当てにならない。分類の側でも断る）
- 組み込みの一覧が読めないときは、送信ゲートと同じく受け付ける前に断る（``JudgeError``。呼ぶ側が終了コード 2 にする）
- 利用者のルールの誤りは、送信ゲートと同じ：そのファイルだけを使わず、組み込みの一覧は効かせたまま、警告にして続ける
- 分類の上書き（REQ-84）は、分類だけを変えて秘密の印には効かないので使わない
- 端末・送信ゲートは import しない（ADR-0004）
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from commandpilot.safety.classify import Mark, RuleFormatError, Rules, classify_batch, load_rules
from commandpilot.safety.classify.loader import SUPPORTED_OS
from commandpilot.tools.secret_files import reads_secret_file


_CONTROL = re.compile("[\\x00-\\x08\\x0a-\\x1f\\x7f-\\x9f\\u2028\\u2029]")  # タブを除く制御文字（改行を含む）と行の区切りの文字


class JudgeError(Exception):
    """組み込みの分類の一覧が読めない（呼ぶ側が、何も送らずに受け付けない）。"""


@dataclass(frozen=True)
class LogSecretJudge:
    """区切りのコマンドが、秘密のファイルを読むものか（読むなら、その出力は LLM に渡さない）。"""

    rules: tuple[Rules, ...]
    warnings: tuple[str, ...] = ()  # 利用者のルールの誤り（読めなかったファイルは使っていない）

    def withholds(self, command: str) -> bool:
        """真なら、このコマンドの出力は LLM に渡さない。"""
        if _CONTROL.search(command) or reads_secret_file(command):
            return True
        for rules in self.rules:
            try:
                lines = classify_batch([command], rules=rules)
            except Exception:  # noqa: BLE001 - 分類できないコマンドは渡さない
                return True
            if any(line.has(Mark.SECRET_FILE) for line in lines):
                return True
        return False


def load_judge(user_rules_dir: Path | None) -> LogSecretJudge:
    """持っている機種の一覧を全部読む。組み込みの一覧が読めなければ ``JudgeError`` を投げる。"""
    try:
        loaded = tuple(load_rules(os_kind, user_rules_dir=user_rules_dir) for os_kind in SUPPORTED_OS)
    except (RuleFormatError, ModuleNotFoundError) as exc:
        raise JudgeError(str(exc)) from exc
    warnings: list[str] = []
    for rules in loaded:
        for error in rules.user_errors:
            text = error.text()
            if text not in warnings:  # common.yaml の誤りは機種ごとに出るので、重ねない
                warnings.append(text)
    return LogSecretJudge(loaded, tuple(warnings))


__all__ = ["JudgeError", "LogSecretJudge", "load_judge"]
