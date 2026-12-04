# アプリのアイコン

REQ-76・ADR-0040。配る物のアイコンは、いつもピクセル風（Business）です。キャラクター版（Character）は、設定「キャラクターを表示する」を
オンにしたときの、動いている間のアイコン（Mac の Dock・Windows の窓とタスクバー）だけに使います。

- 写し元：`<利用者のフォルダー>/…/Pilot-DesignSheet/DesignSheet/CommandPilot/App_Icons/`（読むだけ。バイトはそのまま写した）
- 素材は自前の物で、Apache-2.0 の範囲に入る（NOTICE は直さない）
- `.app` のファイルのアイコン（`.icns`）は、動いている間に書き換えない（署名が崩れるため）。キャラクター版の `.icns` は写していない
- 配る物のアイコンの SHA-256 の期待の値は `packaging/release_common.py` の `ICON_SHA256`（1か所）。`packaging/build.py` が PyInstaller の前に、
  `packaging/check_dist.py` が ZIP の中で、同じ値と照らす
- 使う所：`packaging/commandpilot.spec`（Mac は `.icns`、Windows は `.ico`）・`gui/app_icon.py`（動いている間のアイコン）・`gui/launch.py`

| ファイル | 使い道 | 大きさ | SHA-256 |
|---|---|---|---|
| `CommandPilot_Business.icns` | Mac の `.app` のアイコン（ピクセル風） | 複数 | `c6931712efd7426a0aedb7c9809b4af0382a95c86a63af6b4e9e75f0b9e10d55` |
| `CommandPilot_Business.ico` | Windows の exe のアイコン・動いている間の既定（ピクセル風） | 複数 | `4ff09b861ece6f3bc3345a16ab904c577c2934bf4813f08146aa43f731db9f59` |
| `CommandPilot_Business_1024.png` | Mac と Linux の動いている間の既定（ピクセル風） | 1024×1024 | `dfb8a727496f5b8becfa50ebdc726ec7fdfab43d59ab7f525e17e83069ef1362` |
| `CommandPilot_Character.ico` | Windows の動いている間のアイコン（キャラクターがオンのとき） | 複数 | `6b57ca92663b5af1d90a592bce9ed6033260913078c84840a0b8d94aec0e8024` |
| `CommandPilot_Character_1024.png` | Mac と Linux の動いている間のアイコン（キャラクターがオンのとき） | 1024×1024 | `fc9133da21e32f095cfb440d0227ea551993aeea3c76cc4e78a6952182776a14` |
