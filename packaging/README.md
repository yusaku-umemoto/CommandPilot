# packaging/：配る形を作る道具と、公開用のリポジトリへ書き出す道具

CommandPilot を、Mac は `.app` を入れた dmg、Windows は exe の ZIP にして配る（ADR-0005・REQ-89）。公開用のリポジトリに入れる物を、手元のフォルダに書き出す道具もここにある。

`packaging/` は Python のパッケージにしない（`__init__.py` を置かない）。pytest や pip が使う同じ名前のライブラリ（`packaging`）と名前がぶつかるため。道具は `python packaging/<名前>.py` で動かす。

| ファイル | 役目 |
|---|---|
| `build.py` | 配布物を作って dmg（Mac）か ZIP（Windows）にし、中身を確かめ、版なしの写しと `SHA256SUMS.txt` を作る |
| `commandpilot.spec` | PyInstaller の設定（onedir。Mac は `.app`） |
| `entry_gui.py`・`entry_cli.py` | 画面と CLI の入口 |
| `requirements-build.txt` | 配布物を作る人だけが入れる PyInstaller |
| `constraints.txt` | 配布物を作るときの依存の版の固定（`pip install -c` で使う。`build.py` が作る前に照らす） |
| `third_party_licenses.py` | 依存のライセンスの一覧（`THIRD_PARTY_LICENSES.txt`）を作る |
| `check_dist.py` | dmg（つないで見る）と ZIP の中身を確かめる |
| `release_common.py` | 配る物の名前・SHA256SUMS の形・bundle identifier・版の読み方など、道具が共有する値 |
| `public-tree.toml` | 公開用のリポジトリに入れる物の一覧（許す側の一覧） |
| `export_public.py` | 一覧の物だけを、手元の環境の情報の確かめを通して、出力先に書き出す |

## 配布物を作る

**Mac は Mac で、Windows は Windows で**作る（PyInstaller は、動かした OS の物しか作れない）。名前に合わせて、**Mac は Apple シリコン（arm64）、Windows は 64 ビット x86 の機械**で作る（違う機械では PyInstaller の前に止まる）。公証はしない。Mac は、自分で作った証明書で署名できる（下の「自分で作った証明書で署名する」。名前を渡さなければ署名しない）。

```bash
# Python 3.14 の venv
python3.14 -m venv .venv
.venv/bin/pip install -e . -c packaging/constraints.txt
.venv/bin/pip install -r packaging/requirements-build.txt -c packaging/constraints.txt
.venv/bin/python packaging/build.py
```

**依存の版は固定する**（決定者 2026-12-09）。作るたびに中に入るライブラリの版が変わらないよう、作る venv には `packaging/constraints.txt` の版だけを入れる（上の `-c packaging/constraints.txt`）。

- `pyproject.toml` の依存は範囲のまま（ライブラリとしての入れ方を壊さない）。固定は `constraints.txt` で行う。実行時の依存とその先の依存、作る道具（PyInstaller とその依存）が入っている。開発だけの道具（pytest など）は入れない
- `build.py` は PyInstaller の前に、この OS に当たる行の版と入っている版を照らし、違えば入れ直し方を出して止まる
- Windows だけの依存（pythonnet・clr-loader・pywin32-ctypes・pefile）は、まだ固定していない。Windows で初めて作るときに、その venv の版を `; sys_platform == "win32"` 付きで足す
- 版を上げるとき：venv で上げ、`constraints.txt` を直し、`tests/test_bughunt2_update.py` を流す（開発のリポジトリでは、`.venv` と食い違うと落ちる）。作り直して確かめる
- ハッシュの固定（`--require-hashes`）はまだしていない

Windows では `.venv\Scripts\python` と `.venv\Scripts\pip` を使う。リポジトリの直下で動かす。

`build.py` がすること：

1. PyInstaller が入っているかを確かめる（無ければ入れ方を出して止まる）。入っている依存の版が `constraints.txt` と同じかを照らす（違えば止まる）
2. 依存のライセンスの一覧 `build/pyinstaller/THIRD_PARTY_LICENSES.txt` を作る（全文が見つからない依存があれば止まる）
3. 配る物のアイコンを確かめる。いつもピクセル風（DesignSheet の Business 版）で、Mac の `.app` は `src/commandpilot/gui/icons/CommandPilot_Business.icns`、Windows の exe は `CommandPilot_Business.ico` を、spec が直接指す（作り直さない）。ファイルがあり、SHA-256 が `release_common.py` の `ICON_SHA256` と同じでなければ、PyInstaller の前に止まる。キャラクター版（`CommandPilot_Character_*`）は、設定でオンにしたときの動いている間のアイコンだけに使う（`.app` の中のアイコンのファイルは書き換えない）。動いている間に使うアイコン（Mac のピクセル風は `.app` と同じ `.icns`、Mac のキャラクター版は新しい `CommandPilot_Character_Mac_1024.png`、Windows の `.ico`、ほかの OS の 1024 の png）も、`release_common.py` の `RUNNING_ICON_SHA256`（`ICON_SHA256` とは別の表）と同じかを、PyInstaller の前（`build.py`）と配る物の中（`check_dist.py`）で照らす。Mac 用のキャラクター版は、元の `CommandPilot_Character_1024.png` から `python packaging/mac_running_icon.py` で作った（`.icns` と同じ余白〈1024 のうち 100〜924〉と角丸。元の画像と `.ico` は変えない）
4. PyInstaller を動かす（作業の場所 `build/pyinstaller/`、出力 `dist/`。どちらも `.gitignore` 済み）
   - Mac は、証明書の名前を渡したときだけ、この後に `.app` を署名して確かめる（`codesign`。下の節。署名した `.app` が dmg に入る）
5. 配る物にする
   - Mac：作業の場所 `build/pyinstaller/dmg/` に `.app`（`ditto` で写す。リンクと実行の権限を保つ）と3つの文書を置き、`hdiutil create -volname "CommandPilot <版>" -srcfolder … -ov -format UDZO` で dmg にする（shell は使わず、引数の一覧で呼ぶ。Applications へのリンクは入れない）
   - Windows：Python の `zipfile` で ZIP にする
6. 配る物の中身を確かめる（`check_dist.py`。dmg は `hdiutil attach -readonly -nobrowse` でつないで見て、必ず外す）。Windows の ZIP は、更新の入れ替えが触らない名前（`settings`・`data`・`_update`）が `CommandPilot/` の直下に入っていたら止まる（REQ-90）
7. 版なしの写しと `SHA256SUMS.txt` を `dist/` に作る（手元のビルドでは、**作った版つきの1つだけ**を `SHA256SUMS.txt` に書く）

できる物（版は `src/commandpilot/__init__.py` の `__version__`。今は 0.1.2）：

| OS | 出力 | 中身 |
|---|---|---|
| Mac | `dist/CommandPilot-0.1.2-macos-arm64.dmg` | `CommandPilot.app`（`Contents/MacOS/CommandPilot` と `commandpilot-cli`）・`LICENSE`・`NOTICE`・`THIRD_PARTY_LICENSES.txt` |
| Windows | `dist/CommandPilot-0.1.2-windows-x64.zip` | `CommandPilot\`（`CommandPilot.exe`・`commandpilot-cli.exe`・`_internal\`・上の3つの文書） |
| どちらも | `dist/CommandPilot-macos-arm64.dmg`・`dist/CommandPilot-windows-x64.zip` | 版なしの写し（中身は同じ） |
| どちらも | `dist/SHA256SUMS.txt` | 「64 桁の小文字の 16 進 + 空白 2 つ + 名前」の行（改行は LF）。名前は版つきの物だけ |

版つきの2つをそろえた `SHA256SUMS.txt` と署名（`SHA256SUMS.txt.sig`）は、決定者が `tools/release/sign_release.py` で作る（`docs/notes/release-process.md`）。この道具は配る物にも公開の書き出しにも入らない。

- bundle identifier は `io.github.yusaku-umemoto.commandpilot`。Mac の `Info.plist` に、マイクの文（`NSMicrophoneUsageDescription`「AI に頼む欄の音声入力に使います」）と版を入れる
- 配布物に、実験室（`lab/`）・試験・開発用の文書は入らない（`check_dist.py` が確かめる）
- 使い方の説明（`guide/ja/*.md`）は、アプリの中の `commandpilot/guide/ja/` に入る（`commandpilot.spec` が入れ、`check_dist.py` が入っていることを確かめる。AI の欄の「使い方の質問」が読む。ファイルの名前は `release_common.py` の `GUIDE_FILES`）
- 配る物だけ確かめるとき：`python packaging/check_dist.py dist/CommandPilot-0.1.2-macos-arm64.dmg`（`.zip` は Windows 用）
- 依存のライセンスの一覧だけ作るとき：`python packaging/third_party_licenses.py <出力先のファイル>`

### LGPL のライブラリ（pyte・paramiko）の差し替え

pyte（LGPL-3.0）と paramiko（LGPL-2.1）は、改造せず、**まとめの圧縮に入れず `.py` のファイルのまま**入れる（ADR-0002 決定4）。差し替えるときは、配布物の中の `pyte/`・`paramiko/` のフォルダ（Mac は `CommandPilot.app/Contents/Resources/` の下。`Contents/Frameworks/` からも同じ物へのリンクが張られている。Windows は `CommandPilot\_internal\` の下）を、互換のある版の同じフォルダに置き換える。ライセンスの全文は `THIRD_PARTY_LICENSES.txt` にある。

### 自分で作った証明書で署名する（Mac）

Mac のキーチェーンは、**鍵を作ったアプリ以外が読むたびに確認を出す**。署名の無い `.app` は、作り直すたびに macOS から見て別のアプリになるので、新しい版に入れ替えるたびに、鍵（LLM の API キー・機器のパスワード）ごとに確認が出る。自分で作った証明書で署名すると、作り直しても同じアプリとして扱われ、確認が出なくなる。

- 公証はしない（Apple Developer ID も使わない）。署名しても、**初めて開くときの許可（「システム設定」→「プライバシーとセキュリティ」→「このまま開く」）は今までどおり**要る
- 署名は強化ランタイムなし（`--options runtime` も権限ファイルも使わない。公証をしないので要らない）

#### 証明書の作り方（1回だけ）

1. 「キーチェーンアクセス」を開く → メニューの「キーチェーンアクセス」→「証明書アシスタント」→「証明書を作成…」
2. 名前：好きな名前（例：`CommandPilot Local Signing`）。これが証明書の名前になる
3. 固有名の種類：**自己署名ルート**。証明書のタイプ：**コード署名**。保存先は「ログイン」のキーチェーン（「デフォルトを無効にする」を押して選ぶ）
4. 作成する。**秘密鍵はキーチェーンに置いたまま**にする。書き出さない・リポジトリやファイルに入れない
5. 名前を確かめる：`security find-identity -p codesigning`（作った名前が出る。「信頼されていない」の注意が出ても、自分の Mac で署名に使うだけなら構わない）

#### 名前の渡し方

次の順に探す。どちらも無ければ署名せず（今までどおり）、「署名していないので、版を入れ替えるたびにキーチェーンの確認が出ます」と知らせる。

1. 環境変数 `COMMANDPILOT_CODESIGN_IDENTITY`：`COMMANDPILOT_CODESIGN_IDENTITY="CommandPilot Local Signing" .venv/bin/python packaging/build.py`
2. `packaging/signing.local.toml`（手元だけ。`.gitignore` 済みで、公開の書き出しにも入らない）：`identity = "CommandPilot Local Signing"` の1行

名前があると、`build.py` は PyInstaller の後・dmg の前に、次を順に動かす（dmg に入る `.app` が署名された物になる）。失敗したら、キーチェーンに同じ名前の「コード署名」の証明書があるかを確かめるよう知らせて止まる。

```bash
codesign --force --deep --sign "<名前>" dist/CommandPilot.app
codesign --verify --deep --strict dist/CommandPilot.app
codesign -d -r- dist/CommandPilot.app      # designated requirement を出す
```

初めて `codesign` が秘密鍵を使うとき、キーチェーンの確認の窓が出る。**「常に許可」**を押す（毎回出なくなる）。

#### 作り直しても身元が同じことを確かめる

署名した `.app` の designated requirement（macOS が「同じアプリか」を決める印）が、作り直しの前後で同じであること。

```bash
codesign -d -r- dist/CommandPilot.app 2>&1 | grep designated     # 1回目を控える
.venv/bin/python packaging/build.py                               # 作り直す（同じ名前で署名）
codesign -d -r- dist/CommandPilot.app 2>&1 | grep designated     # 2回目：1回目と同じ
```

識別子（`identifier "io.github.…"`）と証明書のハッシュ（`certificate leaf = H"…"`）が同じなら、同じアプリとして扱われる。ad-hoc 署名（署名なし）の `.app` は、`cdhash` が出て、作り直すたびに変わる。

#### 開発中に保存した鍵の扱い

- 開発中（`.venv` の Python）に保存した LLM の API キーは、`.app` から読むと確認が出る（鍵を作ったアプリが違うため）。`.app` で確かめるときは、**`.app` の中の設定の窓で鍵を入れ直す**か、確認の窓で**「常に許可」**を押す
- 機器の認証情報は、開発中は service が `CommandPilot-dev`、`.app` は `CommandPilot` なので、`.app` からは開発中の物が見えない（`.app` で作り直す）
- `.app` の中の画面（`CommandPilot`）と `commandpilot-cli` は、別のアプリとして扱われるので、それぞれ1回ずつ確認が出ることがある（「常に許可」で止まる）
- 署名する前の版で保存した鍵は、署名した版から初めて読むときに1回だけ確認が出る（「常に許可」で止まる）
- 画面は、鍵を**表示のためだけには読まない**（保存・置き換え・削除のときに書く秘密でない控え `secret-index.json` を使う）。この版より前に保存した鍵は「保存済みか不明（使用時に確認します）」と出る。「確認」を押す（CLI は `commandpilot-cli credentials check <名前>`・`commandpilot-cli llm key check`）と、その1つだけ読んで控えができる

### Mac で作った後の確かめ

1. dmg を開き、`CommandPilot.app` を `/Applications` へ移し、開く。初めて開くときだけ macOS に止められるので、［完了］を押し、**「システム設定」→「プライバシーとセキュリティ」→「このまま開く」**で許可する（署名しても、公証していないので同じ。右クリック →「開く」で開けるのは macOS 14 以前だけ）
2. 画面が開くこと。設定の窓の「安全」の欄に「接続先確認モード」が無いこと
3. `CommandPilot.app/Contents/MacOS/commandpilot-cli --version` が `CommandPilot 0.1.2` を出すこと。`pilot-call capabilities` の `version` も `0.1.2` であること
4. AI に頼む欄の音声入力のボタンを押すと、マイクの許可の文（「AI に頼む欄の音声入力に使います」）が出ること（**署名した後も出ること**。強化ランタイムを付けていないので出る）
5. 署名した版：設定の窓の「AI」タブ・「認証情報」タブを何度開いて選んでも、キーチェーンの確認が出ないこと。「確認」を押したときだけ、その1つについて出ることがある（「常に許可」で止まる）

### Windows で作る（Windows での確かめは、作った後に別で行う）

1. Windows に Python 3.14 を入れ、リポジトリを置く。**SSH の鍵が無い機械では、SSH での clone が止まる**。その場合は、`gh auth login` で GitHub にログインして、**HTTPS で clone する**（`gh repo clone <所有者>/<リポジトリ名>`、または `git clone https://github.com/<所有者>/<リポジトリ名>.git`）
2. `python -m venv .venv` で venv を作り、`.venv\Scripts\pip install -e . -c packaging\constraints.txt`、`.venv\Scripts\pip install -r packaging\requirements-build.txt -c packaging\constraints.txt`、`.venv\Scripts\python packaging\build.py` の順に動かす（リポジトリの直下で）
   - **Windows PowerShell 5.1** では、pip が出す「新しい版の pip があります」の知らせが、**赤い文字（エラーのような見た目）**で出ることがある。知らせだけで**害は無い**（インストールは成功している。成否は終了コードで見る）。気になるときは `python -m pip install --upgrade pip` で上げる
3. できた `dist\CommandPilot-0.1.2-windows-x64.zip` を展開し、`CommandPilot\CommandPilot.exe` を動かす。画面の部品に **WebView2 ランタイム**が要る（Windows 11 には入っている）
4. **署名していない**ので、初めて起動すると SmartScreen の警告（「Windows によって PC が保護されました」）が出ることがある。「詳細情報」→「実行」で開く。署名は公開の後に決める
5. `CommandPilot\commandpilot-cli.exe --version` が `CommandPilot 0.1.2` を出すこと

## 公開用のリポジトリへ書き出す

公開用の GitHub のリポジトリは決定者が新しく作る。ここで作るのは、入れる物の一覧と、その中身を手元のフォルダへ書き出す道具まで（GitHub への公開・push はしない）。

```bash
python packaging/export_public.py <出力先>     # 空のフォルダ。リポジトリの外
```

- 写す物：**git が管理しているファイルのうち、`public-tree.toml` の「入れる物」の一覧に当たる物だけ**。一覧に無い物は入れない。git の履歴は写さない。中身は作業中のフォルダから読む（まだ commit していない変更も写る。`git add` していない新しいファイルは写らない）
- 入れる物と入れない物の正本は `public-tree.toml`。今の中身は次のとおり
- 入れる物：`src/`・`tests/`（`tests/lab_frame/` を除く）・`packaging/`・`pyproject.toml`・`LICENSE`・`NOTICE`・`README.md`・`README.ja.md`・`guide/`（使う人向けの説明と画像）・`vendor.toml`・`third_party_src/`（写したソフトのライセンスの写しを含むため。写し元の設計の文書 `docs/` と署名の道具は除く。ConvoyPilot・UnisonPilot は、まだ公開していないので `LICENSE` と `NOTICE` だけ）
- 入れない物：`tools/`（署名の道具）・`CHANGELOG.md`・`lab/`・`old_CommandPilot/`・`prototype/`・`build/`・`docs/`（丸ごと。決定者 2026-11-23「設計の文書は公開しない」）・`CLAUDE.md`・`AGENTS.md`・`crewpilot.toml`
- 止まる場合（何も写さない）：出力先が空でない・リポジトリの中にある、**手元の語の一覧が無い**、入れる物の中に手元の環境の情報が見つかった
- 手元の環境の情報の確かめ：私的な IPv4 のアドレス（10/8・172.16/12・192.168/16・100.64/10）・メールアドレス（例のドメイン〈example.com など〉は許す）・本物の鍵の塊・よく知られた API キーの頭（`sk-`・`ghp_`・`github_pat_`・`AKIA`・`xoxb-` など）・**手元の語の一覧**の語。ファイルの名前も確かめる。見つかったら、場所（ファイル・行・種類）を出して止まる
- **手元の語の一覧**は `.public-export/scan-words.txt`（1行に1語。人の名前の部分・メールの名前の部分・手元の機械や実験室の機器の名前）。個人の語を公開する一覧に書くと、その一覧から漏れるので、この一覧は git に入れない（`.gitignore` 済み）。無ければ書き出しは止まる
- 全体で許す語（`yusaku-umemoto`・`Yusaku Umemoto`）と、ファイルと文字を名指しした例外は `public-tree.toml` にある。例外を足すときは、理由を添える
- 写した後に、出力先を全部確かめ直し、出力先のファイルの組が一覧から作った組と同じかも確かめる
- 試しに、まだ commit していないファイルも含めて書き出すとき：`--include-untracked`（公開の書き出しには使わない）

公開用の木の中だけでテストが通ること（実験室・試作を見るテストは、開発のリポジトリでだけ流す印 `tests/dev_tree.py` で外れる）：

```bash
python packaging/export_public.py /tmp/commandpilot-public
cd /tmp/commandpilot-public && python -m pytest
```

## 確かめた版

- PyInstaller 6.22.3（pyinstaller-hooks-contrib 2026.10）：Mac（Apple シリコン）・Python 3.14.10 で、`.app` と ZIP が作れ、展開した `.app` の `commandpilot-cli` が動くことを確かめた（2026-11-23）。画面の起動は、窓を開けない環境（実行した作業の場所）では確かめられていない。人が Mac で開いて確かめる（上の「Mac で作った後の確かめ」）
