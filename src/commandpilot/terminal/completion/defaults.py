"""コマンドの終わりの判定の既定値（1か所だけ。REQ-35）。

設定ファイル・機器の登録にはまだつながない（つなぐのは REQ-37）。値はすべてこのファイルに置き、部品の引数の既定値は
ここの名前を使う。ほかのファイルに同じ数を書かない（試験が見る）。
"""

from __future__ import annotations

from typing import Final

# 出力が止まったとみなすまでの秒数（ADR-0011 決定1）。シリアルは機器の反応が遅いので長い
STALL_SECONDS: Final = 1.0
STALL_SECONDS_SERIAL: Final = 3.0

# 「長く止まっている」の印を付ける秒数（決定者の回答 2026-11-16）。打ち切らない（ADR-0011 決定5）。印を付けるだけ
LONG_STALL_SECONDS: Final = 30.0

# ページャを読むページ数の上限（ADR-0012 決定6）。超えたら q を返して「途中で切った」にする
PAGER_PAGE_LIMIT: Final = 500

# ページャへの自動の答え（Space・q）のオン・オフ（ADR-0012 決定3）。AI はオン、人はオフ
AUTO_ANSWER_BY_ACTOR: Final = {"ai": True, "human": False}

# 目印を付ける機器のシェルの種類（ADR-0011 決定2）。機器の設定の値は小文字にそろえて比べる。既定は bash
DEFAULT_SHELL: Final = "bash"
MARKER_SHELLS: Final = frozenset({"bash", "zsh", "sh", "busybox"})

# 目印の番号：送るたびに作る8桁の16進（4バイト）。受け取る側は1〜16桁を目印として読む
MARKER_ID_BYTES: Final = 4
MARKER_ID_MAX_DIGITS: Final = 16

# 目印の合図が塊の境目で切れたとき、次の塊まで預かる最大の文字数
MARKER_CARRY_LIMIT: Final = 64

# シェルが変わるコマンドの既定の一覧（ADR-0011 決定3。zsh・python3 は同じ種類として足した）。足せるが消せない
SHELL_CHANGE_COMMANDS: Final = (
    "sudo -i",
    "sudo -s",
    "sudo su",
    "su",
    "ssh",
    "telnet",
    "exit",
    "bash",
    "sh",
    "zsh",
    "exec",
    "chroot",
    "docker exec -it",
    "kubectl exec -it",
    "screen",
    "tmux",
    "mysql",
    "psql",
    "python",
    "python3",
)

# 割り込みの syslog の行の形。ConvoyPilot 2e09088 の core/drivers/device-strings.yaml の interruptPattern と同じ（%LINK-3-UPDOWN: など）
INTERRUPT_PATTERN: Final = r"%[A-Z][A-Z0-9_]*(?:-[A-Z0-9_]+)*-[0-7]-[A-Z0-9_]+:"
