# アプリのアイコン

REQ-76・ADR-0040。配る物のアイコンは、いつもピクセル風（Business）です。キャラクター版（Character）は、設定「キャラクターを表示する」を
オンにしたときの、動いている間のアイコン（Mac の Dock・Windows の窓とタスクバー）だけに使います。

- 写し元：`<利用者のフォルダー>/…/Pilot-DesignSheet/DesignSheet/CommandPilot/App_Icons/`（読むだけ。バイトはそのまま写した）
- 素材は自前の物で、Apache-2.0 の範囲に入る（NOTICE は直さない）
- `.app` のファイルのアイコン（`.icns`）は、動いている間に書き換えない（署名が崩れるため）。読むだけ。キャラクター版の `.icns` は写していない
- Mac の Dock は、渡した画像に余白と角丸をつけない。そこで Mac で動いている間は、ピクセル風は `.icns`（余白と角丸が入っている）をそのまま使い、
  キャラクター版は `.icns` と同じ余白（1024 のうち 100〜924）と角丸の `CommandPilot_Character_Mac_1024.png` を使う（REQ-95）。
  この png は元の `CommandPilot_Character_1024.png` から `packaging/mac_running_icon.py` で作った（824×824 に縮めて (100,100) に置き、
  `.icns` の 1024 の絵の透明度を型にして外を透明にした。付帯情報なし）。元の画像と Windows の `.ico` は変えていない
- 配る物のアイコンの SHA-256 の期待の値は `packaging/release_common.py` の `ICON_SHA256`（1か所）。`packaging/build.py` が PyInstaller の前に、
  `packaging/check_dist.py` が ZIP の中で、同じ値と照らす。動いている間に使うアイコン全部の期待の値は、別の表 `RUNNING_ICON_SHA256`
  （同じく `build.py` と `check_dist.py` が照らす）
- 使う所：`packaging/commandpilot.spec`（Mac は `.icns`、Windows は `.ico`）・`gui/app_icon.py`（動いている間のアイコン）・`gui/launch.py`

| ファイル | 使い道 | 大きさ | SHA-256 |
|---|---|---|---|
| `CommandPilot_Business.icns` | Mac の `.app` のアイコン（ピクセル風）・Mac で動いている間のアイコン（ピクセル風。読むだけ） | 複数 | `c6931712efd7426a0aedb7c9809b4af0382a95c86a63af6b4e9e75f0b9e10d55` |
| `CommandPilot_Business.ico` | Windows の exe のアイコン・動いている間の既定（ピクセル風） | 複数 | `4ff09b861ece6f3bc3345a16ab904c577c2934bf4813f08146aa43f731db9f59` |
| `CommandPilot_Business_1024.png` | Linux など Mac・Windows 以外の動いている間の既定（ピクセル風） | 1024×1024 | `dfb8a727496f5b8becfa50ebdc726ec7fdfab43d59ab7f525e17e83069ef1362` |
| `CommandPilot_Character.ico` | Windows の動いている間のアイコン（キャラクターがオンのとき） | 複数 | `6b57ca92663b5af1d90a592bce9ed6033260913078c84840a0b8d94aec0e8024` |
| `CommandPilot_Character_1024.png` | Linux など Mac・Windows 以外の動いている間のアイコン（キャラクターがオンのとき）。Mac 用の元の絵 | 1024×1024 | `fc9133da21e32f095cfb440d0227ea551993aeea3c76cc4e78a6952182776a14` |
| `CommandPilot_Character_Mac_1024.png` | Mac の動いている間のアイコン（キャラクターがオンのとき。余白と角丸入り。REQ-95） | 1024×1024 | `b75d983531e253b57c3fecb5bff00352667f90eac1a4da4c202e87e9bc03fd4e` |
