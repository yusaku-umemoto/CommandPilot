# DriftPilot のソースの写し（変更しない）

- 写し元：driftpilot-dev のコミット `7921456`（2026-11-19）。Apache-2.0
- 目的：CommandPilot の依頼書（REQ-02・REQ-03）が、LLM への接続と伏せ字をここから写して直すための材料。CrewPilot の作業フォルダの外を読まなくて済むようにした
- **このフォルダのファイルは直さない。** 製品のコード（src/commandpilot/）からは import しない。テストの対象にもしない
- 写した後の対応は `vendor.toml`（ADR-0003）に書く。持ち主の新しい版を取り込むときは、このフォルダを丸ごと新しいコミットの写しに置き換える
- `llm_profiles.py` は形を合わせるための参考（CommandPilot では使わない。ADR-0003）
