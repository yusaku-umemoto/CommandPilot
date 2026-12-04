# CHANGELOG

版は SemVer。`Document`・`Section`・`Image`・`Source`・`ExtractOptions`・`Limits`・`AttachmentError` の項目と符号の意味を変えるときは版を上げる。

## 1.0.0 — 2026-11-27

最初の版（CommandPilot の REQ-71）。

- 公開の API：`extract`・`sanitize_image`・`ExtractOptions`・`Limits`・`Document`・`Section`・`Image`・`Source`・`Redactor`・`RedactionResult`・`RedactionHit`・`AttachmentError`・`SUPPORTED_EXTENSIONS`
- 20 拡張子（画像・PDF・docx・xlsx・pptx・vsdx・CSV・TSV・テキスト・設定・ログ・JSON・YAML・XML）の読み取りと、出典
- `Source` に、依頼書の項目に加えて `part`（資料の中の部分。Word の body・header1・footer1・footnotes・endnotes など）を足した
- 上限（`Limits`）、zip・XML・ファイル名・画像の守り、子プロセスでの読み取り（時間とメモリの上限。Mac は親の見張り）
- 依存：pypdfium2・Pillow（使う所の中で import。無ければ `dependency_missing`）
