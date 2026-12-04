# DriftPilot の設定画面（AI プロファイル）の写し（変更しない・参考だけ）

- 写し元：driftpilot-dev のコミット `3eaf224`（2026-11-20。DriftPilot 0.2.10）。Apache-2.0
- 目的：REQ-57（設定の「AI」タブで LLM のプロファイルを登録する）で、画面の形・文言・確かめの決まりを DriftPilot に合わせるための参考。CrewPilot の作業フォルダの外を読まなくて済むようにした
- **このフォルダのファイルは直さない。** 製品のコード（src/commandpilot/）からは import しない。テストの対象にもしない
- コードは写さず、形と文言を合わせて CommandPilot の構成（ADR-0004。処理は core、画面は要求を作って結果を描くだけ）で書く。どうしても写す部分が出たら、`vendor.toml` に写し元・版・変えた点を書く（ADR-0003）
- 写したもの：
  - `src/driftpilot/gui_web/settings_api.py`：設定の窓の口（state・select_profile・save_profile・add_profile・duplicate_profile・delete_profile・use_profile・save_key・delete_key・check_connection・answer）
  - `src/driftpilot/gui_web/static/settings.html`・`static/js/settings.js`：画面（「AI プロファイル」タブは settings.html の 57〜246 行あたり）
  - `src/driftpilot/screen_model/settings_model.py`：形式ごとに出す欄（FORMAT_FIELDS）・ひな形（種類）・接続テストの確認の文
  - `src/driftpilot/messages.py`：画面の文言（日本語）
  - `src/driftpilot/key_store.py`：キーの保管庫（keyring）の読み書き・キーの確かめ・末尾4文字の見せ方
  - `src/driftpilot/llm_profiles.py`：llm-profiles.json の書き方（7921456 と同じ中身）
  - `docs/adr/`：0033（キーを OS の保管庫に）・0034（接続テスト）・0035（プロファイル）・0073（形式）・0077（プロファイルごとの環境変数。CommandPilot では使わない）・0154（設定のタブ）・0157（Thinking）
