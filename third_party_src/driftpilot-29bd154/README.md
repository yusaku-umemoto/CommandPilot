# DriftPilot のソースの写し・更新の確かめと署名の道具（変更しない）

- 写し元：driftpilot-dev のコミット `29bd154`（2026-11-30。DriftPilot ADR-0188・REQ-252 の仕組み）。Apache-2.0
- 目的：CommandPilot の REQ-89（新しい版を確かめる「更新」タブと、署名の道具）が、ここから写して直すための材料
- **このフォルダのファイルは直さない。** 製品のコード（src/commandpilot/）からは import しない。テストの対象にもしない（写し先との差を確かめるときだけ読む）
- 置いたもの（`git show 29bd154:<パス>` の中身をバイト単位で同じに置いた。README.md だけは CommandPilot が書いた）：
  - `LICENSE`・`NOTICE`
  - `src/driftpilot/update/__init__.py`・`check.py`・`errors.py`（check.py が新しい版を確かめる部品。errors.py は REQ-90 で使う誤りの型で、REQ-89 では写さない）
  - `tools/release/make_signing_key.py`・`sign_release.py`（署名の鍵を作る道具と、配る物に署名する道具）
  - `tests/test_req252_update_check.py`（写し元の試験。DriftPilot の画面などにも依存するので、そのままは動かさない。確かめの部分の契約だけを tests/vendor/test_update_check.py に CommandPilot の値で写す）
- 写した後の対応は `vendor.toml`（ADR-0003）に書く。写さなかった update/ の残り（apply・download・keys・prepare・verify）は REQ-90 で材料に足す
