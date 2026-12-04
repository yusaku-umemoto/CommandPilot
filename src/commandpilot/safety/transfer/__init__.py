"""設定の書き出し・取り込み（REQ-32。ADR-0028）。

- exporting.py：今の手元の設定を ``.cpconf`` に書き出す（画面と CLI が同じ処理を使う）
- importing.py：``.cpconf`` を読んで、何が変わるかを見せ（何も書かない）、確かめた後に取り込む。**保護された設定を書く口（safety/protected/change.py）を
  呼べるのは、画面（gui/bridge.py）とこの取り込みの中核だけ**（tests/test_protected_rules.py が見張る）。取り込みの中核を呼べるのは、画面と
  cli/config_cmd.py だけ（flows・parts・tools・pilot_call は呼べない）
- common.py：置き場所・誤り・手元の設定の読み方・ファイルの書き方
"""
