"""コマンドの終わりの判定の部品（ADR-0011 決定1〜5・7、ADR-0012 決定1〜3・6。REQ-35）。

端末にも送信の経路にもつながない、端末から切り離した部品。LLM は使わない（分類できないものは「わからない」と返す）。
時刻は引数で受け取る。機器へは何も送らず、ページャへの答えも「返すべき文字」を結果に入れるだけ。

- ``marker.py``：終わりの目印（付ける文字を作る・合図を見つける）
- ``shell_change.py``：シェルが変わるコマンドを見つける
- ``prompt_track.py``：覚えたプロンプトの追い方（写した ``prompt.py`` を使う）
- ``alt_screen.py``：代替画面に入っているかを数える
- ``classify.py``：入力待ちの分類
- ``pager.py``：ページャへの答え・ページの数・つないだ出力
- ``watch.py``：1つのコマンドを見張って判定する（上をまとめる）
- ``defaults.py``：既定値（1か所）
- ``prompt.py``・``types.py``・``rules_spec.py``・``words.py``：ConvoyPilot（2e09088）から写したもの（vendor.toml）
"""

from commandpilot.terminal.completion.classify import (
    CONFIRM,
    CONTINUATION,
    FULLSCREEN,
    PAGER,
    PASSWORD,
    PagerAdditionError,
    Waiting,
    check_pager_addition,
    check_pager_additions,
    classify_last_line,
)
from commandpilot.terminal.completion.marker import (
    MarkedCommand,
    MarkerScanner,
    ScanResult,
    new_marker_id,
    prepare,
    skip_reason,
)
from commandpilot.terminal.completion.pager import PagerCounter, PagerStats, build_output
from commandpilot.terminal.completion.shell_change import ShellChangeListError, is_shell_change
from commandpilot.terminal.completion.watch import (
    FINISHED,
    PROMPT_CHANGED,
    SHELL_CHANGED,
    UNKNOWN,
    WAITING,
    CommandWatch,
    ReceiveResult,
    Verdict,
    prepare_command,
)

__all__ = [
    "CONFIRM",
    "CONTINUATION",
    "FINISHED",
    "FULLSCREEN",
    "PAGER",
    "PASSWORD",
    "PROMPT_CHANGED",
    "SHELL_CHANGED",
    "UNKNOWN",
    "WAITING",
    "CommandWatch",
    "MarkedCommand",
    "MarkerScanner",
    "PagerAdditionError",
    "PagerCounter",
    "PagerStats",
    "ReceiveResult",
    "ScanResult",
    "ShellChangeListError",
    "Verdict",
    "Waiting",
    "build_output",
    "check_pager_addition",
    "check_pager_additions",
    "classify_last_line",
    "is_shell_change",
    "new_marker_id",
    "prepare",
    "prepare_command",
    "skip_reason",
]
