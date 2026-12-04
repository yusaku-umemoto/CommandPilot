# 画面の中のキャラクターの絵

REQ-76・ADR-0040。設定「キャラクターを表示する」（`config.toml` の `[gui] character`。既定はオフ）をオンにしたときだけ、画面に出す絵です。
オフのときは、どの絵も表示しません（場所も空けません）。絵は飾りで、`alt` は空です。

- 写し元：`<利用者のフォルダー>/…/Pilot-DesignSheet/DesignSheet/CommandPilot/`（読むだけ。バイトはそのまま写した）
- 素材は自前の物で、Apache-2.0 の範囲に入る（NOTICE は直さない）
- 動く絵と止まった絵は組にしてあり、OS の「視差効果を減らす」（prefers-reduced-motion）では止まった絵になる
- 使わない絵（`spinner*`・`help*`・`Flight_Loading` の絵）は写していない
- 場面の決め方は `static/terminal.js` の `aiScene`、大きさ・動かし方は `static/app.css`（`pilot.css` は直さない）

| ファイル | 場面 | 大きさ | SHA-256 |
|---|---|---|---|
| `splash.png` | 起動（1.2秒。押すと消える） | 1536×1024 | `47cf70559dd873a465122f9219f665f365bf33e78da88ff6694432ec5b9df0c3` |
| `welcome.png` | AI の欄が空（依頼の前） | 640×480 | `82da2b4728c8e70a46532475f1f01987cd4413b1c804a9c8592d92784ea7152a` |
| `progress_sheet.png` | 調査中（動く。6×4 コマのスプライト） | 2304×1024 | `545f248f8c2eed211871cdcbe87ad3ecb71f02c0b1dacea5edc7708bd04f409f` |
| `progress.png` | 調査中（止まった絵） | 640×480 | `2471ff9d8fdf48b99600c522ff951ac708109d4d0b08ce90a2f64f6c434ae9bf` |
| `success_motion.png` | レポートを作った（1回だけ動く APNG） | 384×256 | `e2777b62be40ba3c81f0101abbcf3d76fca0e462010cfe6b60c8b2bb9f974665` |
| `success.png` | レポートを作った（止まった絵） | 640×480 | `ff1e80d30d552716c707e7d31ea697204cf7631147dc95168689af58366072f6` |
| `warning.png` | 止まった・誤り・人の判断の待ち | 640×480 | `a81be8b3c00c999374a7b8d210a60abdb3312f252e63e72cfefef232cf107f6a` |
| `confirm.png` | 承認・AI の質問・ホストキーの確認を待つ | 640×480 | `b7d05ebd69e86e965c71263581bffd5f3d99b90b135e24126f812e310db13215` |
| `CommandPilot_05_icon.png` | AI の欄の見出しの前の顔（20px） | 169×161 | `b8579608f57480264010cdb76c202ac99e1dc6892fd308fcbe83c29daad9d46f` |
