# pilot_attachments 1.0.0

シリーズ（CommandPilot・GraphPilot など）で使う、**資料の読み取り**の共通部品。PDF・Word・Excel・PowerPoint・Visio・CSV・テキスト・JSON・YAML・XML・画像の 20 拡張子を、安全に読んで文と画像にする。

- 持ち主は **CommandPilot**（`src/pilot_attachments/`）。ほかの Pilot は版を決めて写す（下の「ほかの Pilot の写し方」）。
- 受け持つのは「読み取り」まで。伏せ字・送信・確認の画面は持たない（製品ごとの仕組みを使う。差し込み口の型 `Redactor` だけある）。
- `commandpilot` など製品のコードを import しない。外のライブラリは **pypdfium2**（PDF）と **Pillow**（画像）だけで、使う所の中で import する。無ければ `AttachmentError("dependency_missing")`。
- 戻り値の形は版で守る。項目を足す・変えるときは版を上げ、`CHANGELOG.md` に書く。

## 公開する API

```python
from pilot_attachments import (
    extract, sanitize_image, ExtractOptions, Limits, Document, Section, Image, Source,
    Redactor, RedactionResult, RedactionHit, AttachmentError, SUPPORTED_EXTENSIONS, __version__,
)
```

| 名前 | 役割 |
|---|---|
| `extract(name, data, options=ExtractOptions()) -> Document` | 資料を読む。**いつも子プロセスの中で読む**（時間とメモリの上限つき）。大きさの上限を超えたもの・空のもの・名前が悪いものは、子を起こす前に断る |
| `sanitize_image(data, limits=Limits()) -> Image` | メタデータ（EXIF・XMP・ICC・コメント）を持たない新しい画像に作り直し、長い辺を上限まで縮める。同じプロセスで動く |
| `ExtractOptions` | 読み方の指定（下） |
| `Limits` | 上限（下）。製品は値を下げられる。`check_file_count(n)` で、1 回に添えるファイルの数を確かめる |
| `Document{name, kind, sha256, sections, images, warnings}` | 読んだ結果。`sections`・`images`・`warnings` はタプル |
| `Section{id, source, text}` | 文の区切り。`id` は `s1`, `s2`… |
| `Image{id, source, mime, data, width, height}` | 作り直した画像（`image/jpeg` か `image/png`）。`id` は `i1`… |
| `Source{file, part, page, sheet, cell_range, line_start, line_end, slide, shape_id, json_pointer}` | 出典。使わない項目は `None` |
| `Redactor`（Protocol） | `redact(text, source) -> RedactionResult{text, hits:(RedactionHit{rule_id, span},…)}`。型だけで、中身は持たない |
| `AttachmentError(code, params)` | 断った理由。**文言は持たない**（製品の側で符号から文を出す）。`params` は文字と数だけの辞書。`str()` は符号だけ |
| `SUPPORTED_EXTENSIONS` | 20 拡張子（`.png .jpg .jpeg .webp .pdf .docx .xlsx .pptx .vsdx .csv .tsv .txt .md .log .cfg .conf .json .yaml .yml .xml`） |

`kind` は `image`・`pdf`・`docx`・`xlsx`・`pptx`・`vsdx`・`csv`・`tsv`・`text`（`.txt .md .log .cfg .conf`）・`json`・`yaml`（`.yaml .yml`）・`xml`。`sha256` は受け取った中身の 16 進。

**1.0.0 で、依頼書の `Source` に項目 `part`（資料の中の部分）を 1 つ足した。** Word では `body`（本文）・`header1` など（ヘッダー）・`footer1` など（フッター）・`footnotes`（脚注）・`endnotes`（文末脚注）を入れる。Visio ではページの名前を入れる。ほかの形式では `None`。

### ExtractOptions

| 項目 | 意味 |
|---|---|
| `pdf_text_pages` | 文字を読む PDF のページ（1 から数える）。`None` なら先頭から上限まで |
| `pdf_image_pages` | 画像にする PDF のページ（1 から数える）。既定は無し |
| `sheets` | 読むシートの名前。`None` なら全部 |
| `cell_range` | `"A1:F200"` の形。xlsx の全シートに当てる |
| `line_range` | `(始め, 終わり)`。1 から数える行（両端を含む）。テキスト・CSV・TSV・YAML・XML に当てる。**JSON には当てない（無視する）** |
| `limits` | `Limits` |

使わない項目は、その形式では無視する。形が悪い指定は `invalid_options`。

## 出典の当て方（形式ごと）

| 形式 | 区切り | 出典 |
|---|---|---|
| 画像 | なし（`images` に 1 枚） | `Image.source = Source(file)` |
| PDF | ページごと（長いページは 8,000 字ずつ） | `page`。画像も `page` |
| docx | 本文・表・コンテンツ コントロール・ヘッダー・フッター・脚注・文末脚注。40 段落ずつ | `part` と、段落の番号（`line_start`・`line_end`。表の行はセルの段落をまとめた範囲）。テキストボックスは別の区切りで、`shape_id`（`wp:docPr` の id）と、置かれている段落の番号 |
| xlsx | シートごとに 40 行ずつ | `sheet` と、その区切りに実際に入っているセルの範囲（`cell_range`） |
| pptx | 図形・表・接続線ごと | `slide`（1 から数える）と `shape_id` |
| vsdx | 図形ごと、ページの接続（接続線の始まりと終わり）ごと | `page`（1 から数える）・`part`（ページの名前）・`shape_id` |
| CSV・TSV | 40 行ずつ（2 つ目以降は見出しの行を頭に付ける） | `line_start`・`line_end`（ファイルの行の番号） |
| テキスト・設定・ログ・YAML | 40 行ずつ | `line_start`・`line_end`（整えた後の行の番号） |
| JSON | 頭の階層の要素ごと（配列は要素ごと） | `json_pointer`（RFC 6901。`~`→`~0`、`/`→`~1`） |
| XML | 頭の階層の子の要素ごと | `line_start`・`line_end`（パーサーの行の番号） |

形式ごとの扱い：

- **docx**：`mc:AlternateContent` は `mc:Choice` だけを読み、`mc:Fallback` は飛ばす（テキストボックスの二重を防ぐ）。
- **xlsx**：保存された値だけを読む（数式は計算しない）。共有文字列のふりがな（`rPh`）は除く。日付の書式（組み込みの番号と独自の書式、1904 年起点）を解いて ISO の形（`2023-03-15`・`2023-03-15T12:00:00`）にする。各行は `行番号| 値 | 値 …`（値は区切りの左端の列から）。隠したシートは区切りの 1 行目を `[hidden sheet]` にし、隠した行は行の頭に `[hidden]` を付ける（警告 `hidden_sheet`・`hidden_rows`）。保存された値の無い数式のセルは空で、警告 `formula_without_value`。
- **テキスト・設定・ログ・YAML**：ANSI の並び・BS（1 つ前の字を消す）・そのほかの制御文字・文の中の書字方向の制御文字を取り除いて整えてから読む（**拒まない**）。CRLF は LF に、1 つだけの CR は改行にする。YAML は構文を解釈せず、テキストとして読む。
- **CSV・TSV**：厳しく読む（引用符の誤りは `broken_file`）。
- **JSON**：`NaN`・`Infinity` は `broken_file`。中身は indent 付きの JSON の文字。
- **XML**：タグ・属性・文を字下げの形にする。名前空間の接頭辞は付けない。
- **文字コード**（CSV・TSV・テキスト・JSON・YAML）：BOM 付き UTF-8・UTF-16 → UTF-8 → cp932 の順。どれでもなければ `decode_failed`。
- すべての文は NFC にそろえ、LF 以外の制御文字と書字方向の制御文字を取り除く（取り除いたら警告 `control_chars_removed`）。

## 上限の既定値（`Limits`。既定値がそのまま天井で、下げるだけ。上げる・0 以下は `ValueError`）

| 項目 | 既定値 | 超えたとき |
|---|---|---|
| `max_file_bytes` 1 ファイルの大きさ | 20 MiB | **読まない**（`file_too_large`） |
| `max_files` ファイルの数 | 10 | `limits.check_file_count(n)` が `too_many_files` |
| `max_chars` 1 ファイルから取り出す文字数 | 200,000 字 | 切り詰め（`chars_truncated`） |
| `max_sections` 区切りの数 | 2,000 | 切り詰め（`sections_truncated`） |
| `section_lines` 1 つの区切りの行数 | 40 行 | 分ける |
| `section_chars` 1 つの区切りの文字数 | 8,000 字 | 分ける（長い 1 行も） |
| `max_pdf_text_pages` 文字を読む PDF のページ | 50 | 切り詰め（`pdf_pages_truncated`） |
| `max_pdf_pages` 開く PDF の総ページ数 | 10,000 | 断る（`too_many_pages`） |
| `max_images` 1 つの資料の画像の枚数 | 8 | 切り詰め（`images_truncated`） |
| `image_max_edge` 作り直した後の長い辺 | 2,048 px | 縮める（`image_downscaled`） |
| `image_max_bytes` 作り直した後の 1 枚 | 4 MiB | 画質と大きさを下げて作り直す。収まらなければ `image_too_large` |
| `image_source_edge` 元の画像の 1 辺 | 10,000 px | 断る（`image_too_large`） |
| `image_source_pixels` 元の画像の画素数 | 40,000,000 | 断る（`image_too_large`。Pillow の `MAX_IMAGE_PIXELS` も同じ値） |
| `zip_max_entries` zip の項目の数 | 1,000 | 断る（`zip_too_many_entries`） |
| `zip_max_entry_bytes` 1 項目の展開後 | 32 MiB | 断る（`zip_too_large`。宣言と実際の両方） |
| `zip_max_total_bytes` 展開後の合計 | 128 MiB | 断る（`zip_too_large`。宣言と実際の両方） |
| `max_depth` XML・JSON の入れ子 | 64 段 | 深い所は `[depth limit]` に置き換える（`depth_truncated`）。パーサーが再帰で止まったら `too_deep` |
| `xml_max_elements` XML の要素の数 | 500,000 | 切り詰め（`elements_truncated`） |
| `timeout_seconds` 子プロセスの時間 | 30 秒 | 子を止めて `timeout` |
| `memory_bytes` 子プロセスのメモリ | 1 GiB | `memory_limit` |

上限を超えても、大きさの上限（`file_too_large`）以外は、全体を失敗にせず切り詰めて `warnings` に符号を入れる。

## 守り

- **zip**（docx・xlsx・pptx・vsdx）：項目の数・1 項目と合計の展開後の大きさ（宣言と、読みながら数えた実際の両方）・暗号化（zip の印と、パスワード付き Office の OLE の箱）・マクロ（`vbaProject`・内容の種類のマクロ付きの印）を断る。項目の名前が絶対パス・`..`・`\`・ドライブ名なら `zip_bad_path`。関係の表（rels）の Target は、zip の中に収まる物だけを辿る（外を指す物と `TargetMode=External` は辿らず、`external_links_ignored`）。
- **XML**：DOCTYPE・ENTITY・外部実体は、expat のハンドラ（パーサーの段）で断る（`xml_forbidden`）。UTF-16 でも同じ。入れ子と要素の数に上限がある。
- **ファイル名**：書字方向の制御文字・制御文字・`/`・`\`・長すぎる名前は `invalid_name`。拡張子が 20 個に無ければ `unsupported_type`。中身の頭の印が拡張子と合わなければ `type_mismatch`。
- **子プロセス**：`multiprocessing` の spawn で起こし、時間とメモリの上限を付ける。メモリの上限は OS ごとに効かせる：
  - **Linux**：子が自分に `RLIMIT_AS` を付ける。
  - **Windows**：子がジョブオブジェクト（`JOB_OBJECT_LIMIT_PROCESS_MEMORY`。ctypes）を作って自分を入れる。
  - **Mac**：`setrlimit` は効かないので、親が `proc_pid_rusage`（ctypes）で子の使用メモリ（`phys_footprint`）を **0.1 秒**ごとに見て、上限を超えたら**子だけ**を止めて `memory_limit` にする（親＝アプリは止めない）。
  - 子の中の `MemoryError` も `memory_limit`。そのほかで子が落ちたら `worker_failed`。止めた子は必ず join して片付ける。
  - PyInstaller で凍結する exe では、入口で `multiprocessing.freeze_support()` を呼ぶこと。
- **PDF**：PDFium は同時に 1 つの呼び出ししか受けないので、PDFium を呼ぶ所は部品の中の 1 つのロックで囲む（外へは出さない）。パスワード付きは `encrypted`。
- **画像**：Pillow で、画素を読む前に大きさを確かめる。EXIF の向きを当ててから、メタデータを持たない新しい画像に写して作り直す。透けがあれば PNG、無ければ RGB の JPEG。

## 符号の一覧

製品は、`AttachmentError.code` と `Document.warnings` の符号から、自分の文言を出す。

### 断ったとき（`AttachmentError.code`）

| 符号 | 意味 |
|---|---|
| `invalid_name` | ファイル名が悪い（空・長すぎる・制御文字・書字方向の制御文字・パスの区切り）。`params.reason` に理由 |
| `unsupported_type` | 拡張子が 20 個に無い |
| `empty_file` | 空のファイル |
| `file_too_large` | ファイルの大きさが上限を超えた（読まない） |
| `too_many_files` | 1 回に添えるファイルの数が上限を超えた（`Limits.check_file_count`） |
| `invalid_options` | 読み方の指定の形が悪い。`params.field` に項目 |
| `type_mismatch` | 中身が拡張子と合わない |
| `broken_file` | 壊れていて読めない。`params.reason` に理由（zip・xml_syntax・json_syntax・csv・pdf・image_data など） |
| `encrypted` | パスワード付き・暗号化されている（PDF・Office の zip・OLE の箱） |
| `macro` | マクロ付きの Office |
| `zip_too_many_entries` | zip の項目が多すぎる |
| `zip_too_large` | zip の展開後が大きすぎる（宣言か実際） |
| `zip_bad_path` | zip の項目の名前が危ない（絶対パス・`..`・`\`・ドライブ名） |
| `xml_forbidden` | XML に DOCTYPE・ENTITY がある |
| `too_deep` | 入れ子が深すぎて、読み取りの再帰が止まった |
| `too_many_pages` | PDF の総ページ数が天井を超えた |
| `decode_failed` | 文字コードを判定できない |
| `image_too_large` | 画像の大きさ・画素数が上限を超えた、または上限の大きさに収められない |
| `dependency_missing` | pypdfium2 か Pillow が入っていない。`params.module` に名前 |
| `timeout` | 子プロセスが時間の上限を過ぎた |
| `memory_limit` | 子プロセスがメモリの上限を超えた |
| `worker_failed` | 子プロセスが想定外で落ちた。`params` に例外の名前か終了コード |

### 切り詰めや印（`Document.warnings`）

| 符号 | 意味 |
|---|---|
| `chars_truncated` | 文字数の上限で、後ろを切り詰めた |
| `sections_truncated` | 区切りの数の上限で、後ろを捨てた |
| `pdf_pages_truncated` | PDF の文字を読むページを、上限で切り詰めた |
| `images_truncated` | 画像の枚数の上限で、後ろを捨てた |
| `image_downscaled` | 画像を縮めた |
| `depth_truncated` | 入れ子の上限より深い所を、印に置き換えた |
| `elements_truncated` | XML の要素の数の上限で、後ろを捨てた |
| `control_chars_removed` | 制御文字・書字方向の制御文字・ANSI の並びなどを取り除いた |
| `hidden_sheet` | 隠したシートを読んだ（文に `[hidden sheet]` の印） |
| `hidden_rows` | 隠した行を読んだ（行の頭に `[hidden]` の印） |
| `formula_without_value` | 保存された値の無い数式があった（値は空） |
| `external_links_ignored` | 外を指す関係・リンクを辿らなかった |
| `page_out_of_range` | 指定した PDF のページが範囲外だった |
| `image_page_failed` | 指定した PDF のページを画像にできなかった |
| `sheet_not_found` | 指定したシートが無かった |

## 依存の版

`pypdfium2>=5.15,<6`・`Pillow>=13,<14`（確かめた版：pypdfium2 5.15.2・Pillow 13.0.0）。信用できない資料を読む部品なので、既知の弱点がある版（pypdfium2 5.14 以前、Pillow 12.x）を下限で外している。

## ほかの Pilot の写し方

1. 版のタグかコミットを決める（この文書の題の版を、`CHANGELOG.md` と照らす）。
2. `src/pilot_attachments/` を**丸ごと**自分のリポジトリの `src/` に写す（中のファイルは直さない。直したいときは持ち主の CommandPilot に頼む）。
3. 受け取る側の `vendor.toml` に、`owner = "CommandPilot"`・版・写し元のコミットを書く。
4. 受け取る側の `pyproject.toml` の依存に `pypdfium2`・`Pillow` を足す。
5. 凍結する exe の入口（`if __name__ == "__main__":` の中）で `multiprocessing.freeze_support()` を呼ぶ。PyInstaller の設定には `collect_submodules("pilot_attachments")` を足し、ライセンスの一覧に pypdfium2・Pillow を入れる。
6. 受け取る側に、この部品の契約の試験（`tests/pilot_attachments/`）を写してもよい。

## 試験（CommandPilot の側）

`tests/pilot_attachments/`：20 拡張子の読み取りと出典（`test_formats.py`）、悪いファイルの資料集（`test_bad_files.py`）、上限（`test_limits.py`）、画像のメタデータ（`test_image_metadata.py`）、子プロセス（`test_sandbox.py`。メモリの上限の試験は OS ごとに分かれ、Mac の分は Mac で通る。**Linux の `RLIMIT_AS` の分は Linux の機械で、Windows のジョブオブジェクトの分（印 `windows`）は Windows の機械で、後から確かめる**。ほかの OS では skip される）、依存が無いとき（`test_dependency_missing.py`）、公開の形（`test_contract.py`）、`commandpilot` を import していないこと（`test_static.py`）。
