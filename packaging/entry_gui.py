"""配る形の画面の入口（PyInstaller が ``CommandPilot`` / ``CommandPilot.exe`` にする。REQ-68）。

開発では ``python -m commandpilot.gui`` と同じ（``commandpilot.gui.launch.main``）。

更新（ADR-0043 決定3 / REQ-90 §4）：引数がちょうど「--apply-update <plan.json>」のときだけ、``commandpilot.update.apply`` の main を呼んで終わる
（画面（pywebview）は読み込まない。準備のフォルダーから起動した新しい版が、今の版の中身を入れ替える側として動く）。
ほかの引数のときは今と同じ（「--update-started」「--update-failed」は ``launch.main`` が読む）。
``commandpilot.update.apply`` は関数の中で読む（PyInstaller は関数の中の import もたどる）。CLI（``entry_cli.py``）は入れ替えをしない。
"""

import multiprocessing
import sys

FLAG_APPLY = "--apply-update"


def apply_update(argv: list[str]) -> int | None:
    """引数がちょうど「--apply-update <plan.json>」のときだけ、入れ替える側として動き、終了コードを返す。ほかは None。"""
    if len(argv) == 2 and argv[0] == FLAG_APPLY:
        from commandpilot.update import apply

        return apply.main(argv[1])
    return None


if __name__ == "__main__":
    multiprocessing.freeze_support()  # 凍結した exe が、子のプロセスを作る部品（あれば）で自分をもう一度起動しないように
    code = apply_update(sys.argv[1:])
    if code is not None:
        sys.exit(code)
    from commandpilot.gui.launch import main

    sys.exit(main())
