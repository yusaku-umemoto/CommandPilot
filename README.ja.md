# CommandPilot

[![最新の版](https://img.shields.io/github/v/release/yusaku-umemoto/CommandPilot?label=release)](https://github.com/yusaku-umemoto/CommandPilot/releases/latest)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
![Windows | macOS](https://img.shields.io/badge/platform-Windows%20%7C%20macOS-lightgrey)
![Python 3.14](https://img.shields.io/badge/python-3.14-blue)

**いつもの端末の横で、AI が読み取りのコマンドを打って機器を調べる、SSH・Telnet・シリアルの端末ソフトです。**

[English](README.md) · [ダウンロード](#ダウンロード) · [設定と保存モード](guide/ja/settings.md) · [コマンドライン](guide/ja/cli.md)

![AI の調査の画面。左に機器一覧、中央に端末、右に AI の欄。AI が web01 で du・find・ls などを打ち、/var/log を使っているのは debug.log だと答えている](guide/images/investigation.webp)

<sub>画面の例は、練習用のコンテナと例の IP アドレスで、Claude Haiku に実際に調べさせたものです。</sub>

ネットワーク機器やサーバーにつないで、そのまま打てます。調べたいことを AI の欄に書くと、AI がつないだ機器で読み取りのコマンドを考えて打ち、結果と根拠をまとめて報告します。**機器の設定を変える機能はありません**（今の版は調べるだけです）。

## なぜ CommandPilot か

- **障害の調べものは手間がかかる：** どのコマンドを打つか考え、出力を読み、まとめるところを AI が手伝います。打ったコマンドと出力は、すべて端末に見えます
- **AI に機器を触らせるのは不安：** 既定では、読み取り以外のコマンドは、送る前に止まって人の承認を待ちます
- **出力をチャットに貼ると秘密が漏れる：** パスワード・鍵・SNMP のコミュニティ名・トークンを伏せ字にしてから送り、送った文は画面で見られます
- **AI なしでも使える：** 初期状態では、AI には何も送りません。端末ソフトとしてだけ使えます

## できること

- **端末：** SSH（踏み台は最大5段）・Telnet・シリアル。複数行の貼り付けの確認、行頭に時刻を付けた端末ログ
- **機器一覧：** フォルダで整理し、CSV・TSV・Excel から取り込めます。認証情報を登録すると自動でログインします。よく使うコマンドも登録できます
- **AI の調査：** Linux と Cisco IOS・IOS-XE の機器を調べます。結論・完了条件ごとの達成状況・根拠のコマンドをまとめたレポートが出ます
- **資料の添付：** PDF・Word・Excel・PowerPoint・Visio・テキスト・画像を、依頼に添えられます。送る前に、実際に送る中身を確認します
- **別の機器へ進む：** 機器一覧にある別の機器へ、1段だけ進んで調べられます（承認が要ります）
- **保存したログの調査：** 機器につながずに、端末ログを AI に調べさせられます
- **記録：** 端末ログ・AI の作業記録・監査ログを残します
- **音声入力（任意）：** PartsPilot があれば、依頼を声で入れられます

![詳しいレポート。結論、確かめた項目と根拠の手順、未解明の点、推奨する次の対応が並んでいる](guide/images/report.webp)

## ダウンロード

[Releases](https://github.com/yusaku-umemoto/CommandPilot/releases/latest) から、使う OS の分を取ります。Python は要りません。

| OS | 配る物 | 開き方 |
|---|---|---|
| Windows（64 ビット） | `CommandPilot-0.1.0-windows-x64.zip` | 展開して `CommandPilot\CommandPilot.exe` を開きます |
| Mac（Apple シリコン） | `CommandPilot-0.1.0-macos-arm64.dmg` | 開いて `CommandPilot.app` を「アプリケーション」へ移します |

どちらも、OS が開発元を確かめられる署名・公証をしていないので、初めて開くときに OS の警告が出ます。`LICENSE`・`NOTICE`・`THIRD_PARTY_LICENSES.txt`（使っているライブラリのライセンスの一覧）が入っています。SHA-256 は、同じ Release の `SHA256SUMS.txt` にあります。

### Windows

1. **展開する前に**、ZIP を右クリック →「プロパティ」→「**許可する**」に✔を入れて［OK］を押します（欄が無ければ、そのまま展開できます）
   - 飛ばして展開すると、Windows が部品の読み込みを止めるので、**起動しません**。そのときは、展開したフォルダを消し、ZIP を許可してから展開し直します。すでに使っていたときは、消す前に `settings` と `data` のフォルダを別の場所へ移し、展開し直した `CommandPilot.exe` の隣に戻します
2. 展開して `CommandPilot.exe` を開きます。SmartScreen の警告（「Windows によって PC が保護されました」）が出たら、「**詳細情報**」→「**実行**」を選びます
3. 画面の部品に **WebView2 ランタイム**が要ります（Windows 11 には入っています。無ければ Microsoft から入れてください）

### Mac

1. dmg を開き、`CommandPilot.app` を **`/Applications`（または `~/Applications`）へ移して**から開きます。dmg の中のまま開くと、macOS の App Translocation で、ほかの Pilot シリーズのソフトが見つからないことがあります
2. 初めて開くとき、「“CommandPilot” は開いていません」と警告が出ます（Apple の公証を受けていないためです）。［**完了**］を押し（［ゴミ箱に入れる］は押しません）、「システム設定」→「**プライバシーとセキュリティ**」の下の方にある CommandPilot の「**このまま開く**」を押します
   - macOS 14 以前では、右クリック →「開く」でも開けます。macOS 15 からは、この方法では開けません
3. キーチェーンの確認が出たら、「**常に許可**」を押すと次から出ません（機器のパスワードと API キーを置いているためです）。音声入力を使うときだけ、マイクの許可を聞かれます

bundle identifier は `io.github.yusaku-umemoto.commandpilot` です。

### 設定とデータの場所

| | 設定 | データ（ログ・記録） |
|---|---|---|
| Windows | `CommandPilot.exe` の隣の `settings\` | 隣の `data\` |
| Mac | `~/Library/Application Support/CommandPilot/` | その中の `data/` |

機器のパスワードと AI の API キーは、Windows の資格情報マネージャーか、Mac のキーチェーンに保存します。パソコンに設定を残さない使い方もできます（[保存モード](guide/ja/settings.md#3つの保存モード)）。

## AI を使うまで

### LLM のプロファイルを登録する

1. 右上の［設定］→「AI」タブで、プロファイル（API の形式・モデル・接続先・API キー）を登録します。形式は、OpenAI 互換（Chat Completions・Responses）・Anthropic Messages・独自の HTTP（JSON）・Claude Code と Codex の CLI です。手元の OpenAI 互換サーバーも使えます
2. 機器一覧のフォルダを右クリック →［フォルダの設定（AI・承認）］で、そのフォルダの機器で**使ってよいプロファイル**を選びます。初期状態では、どのフォルダも AI を使いません
3. 機器につなぎ、右上の［AI］で欄を開いて、調べたいことを書きます

プロファイルは、ファイルに書き出して別のパソコンで取り込めます（DriftPilot と同じ形です）。API キーは入りません。取り込むときは、**接続先に心当たりがあるか**を必ず確認してください。入れた API キーと機器の出力が、その接続先に送られます。

## 何が承認なしで送られるか

**機器へ送るコマンド**は、承認モードで決まります。AI の欄で切り替えられます。

| 承認モード | 承認なしで機器へ送るもの |
|---|---|
| 手動 | なし（読み取りも承認が要ります） |
| 半自動（既定） | 読み取りのコマンド（`show running-config`・`df -h` など） |
| 自動 | 読み取りに加えて、変更と分類されたコマンドも |

- **「自動」では、変更のコマンドも承認なしで送られます。** AI には読み取りだけを提案するよう指示していますが、変更のコマンドを止める仕組みではありません。ふだんは「半自動」のままをおすすめします
- **調査の始めに、機器を見分けるコマンドを自動で送ります。** 依頼で打つコマンドを限定しても送ります（手動では承認が要ります）
  - Linux：`hostname`・`uname -a`・`cat /etc/os-release`
  - Cisco：`terminal length 0`・`show version`。`terminal length 0` は機器の設定には残りませんが、AI が終わった後も、その接続の間は `--More--` で止まらなくなります。戻すには、`terminal length 24` などを打つか、つなぎ直します
- 分類不明・外部への送信・接続が切れるおそれ・危険・ほかの機器へ進むコマンドは、どのモードでも承認が要ります（フォルダの設定でオフにしたものを除く）
- 承認できるのは人だけです。AI・CLI の引数・ファイルから承認を通す口はありません
- 安全の設定を下げるときは、前後の違いと警告を見せて、人が確認したときだけ変わります

![承認の画面。AI が外部へ通信する curl を出したので、送る前に止まり、コマンドと承認が必要な理由を見せて、承認か拒否を待っている](guide/images/approval.webp)

**LLM へ送るもの**

- 機器のフォルダに許可したプロファイルにだけ送ります
- 送る前に、パスワード・鍵・SNMP のコミュニティ名・トークンなどに**伏せ字**をかけます。**IP アドレス・ホスト名・パスは伏せません**
- 秘密のファイル（`/etc/shadow`・秘密鍵・`.env` など）を読むコマンドの出力と、パスワードを入力している画面は、LLM に渡しません
- 伏せ字はルールの表による置き換えで、すべての秘密を見つけられるとは限りません。外へ出せない情報を扱うときは、手元の LLM を使うか、AI を使わないでください

**通信する先**は、つないだ機器と、登録した LLM の接続先だけです。更新の確認を使ったときだけ GitHub にも接続し、送るのは版の番号だけです。

## 更新

設定の「更新」タブの［更新を確認］で、新しい版があるかを調べます。［更新する］を押すと、配布物を取ってきて署名を確かめ、その場で入れ替えます。署名が合わなければ止まり、失敗したら元の版に戻します。起動時の確認は、既定ではオフです。

## 対応と、確かめていないこと

| 項目 | 内容 |
|---|---|
| 画面の言語 | 日本語だけ |
| AI が調べられる機種 | Linux、Cisco IOS・IOS-XE（ほかの機器は端末としてだけ使えます） |
| Windows | Windows 11 で確認。実物の COM ポートでのシリアル接続は未確認 |
| Mac | Apple シリコンで確認。Intel Mac 向けの配布はありません |

版は `0.x.y` です。互換が壊れる変更では x を上げます。画面や保存の形は、まだ変わることがあります。不具合は [Issues](https://github.com/yusaku-umemoto/CommandPilot/issues) へお願いします。**本物のアドレス・ホスト名・パスワードは、例の値に置き換えてから**書いてください。

## 開発者向け

Python 3.14 が要ります。

```bash
git clone https://github.com/yusaku-umemoto/CommandPilot.git
cd CommandPilot
python3.14 -m venv .venv
.venv/bin/pip install -e ".[test]"
.venv/bin/python -m commandpilot.gui      # 画面
.venv/bin/commandpilot-cli --help         # CLI
.venv/bin/python -m pytest                # テスト
```

Windows では `.venv\Scripts\python` を使います。画面の JavaScript のテストは Node.js で動かします（無ければスキップします）。本物のウィンドウを使うテストは `pytest -m ui` です。配布物の作り方は [packaging/README.md](packaging/README.md) にあります。

| 場所 | 中身 |
|---|---|
| `src/commandpilot/terminal/` | 接続と対話のセッション。画面と AI を知りません |
| `src/commandpilot/gui/` | 画面（pywebview）。HTTP のサーバーは使いません |
| `src/commandpilot/safety/` | 送信ゲート・承認・コマンドの分類・伏せ字・監査ログ |
| `src/commandpilot/llm/` | LLM への接続と、送る前の関所 |
| `tests/` | 偽の SSH・Telnet サーバーで、本当に開いて確かめます |

## ライセンス

[Apache License 2.0](LICENSE) です。Pilot シリーズの他のソフトから写した部品と、使っているライブラリ（pyte は LGPL-3.0、paramiko は LGPL-2.1 など）の表記は [NOTICE](NOTICE) と、配布物の `THIRD_PARTY_LICENSES.txt` にあります。
