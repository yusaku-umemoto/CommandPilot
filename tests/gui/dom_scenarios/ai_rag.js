'use strict';
// REQ-75：AI の欄の「PartsPilot-RAG」・依頼の欄へのドラッグと貼り付け・進み具合の検索の行・フォルダの設定の「RAG で検索する案件」の画面の動き
// （dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 「PartsPilot-RAG」：案件が無いときは押せず「フォルダの設定で案件を選んでください」・あるときは既定でオンで案件の名前が出る・外して始めると ai_start に偽が渡る。
// ドラッグ・貼り付け：人が実際にしたとき（isTrusted）だけ添付される・名前と中身だけを渡す・文字だけの貼り付けは触らない・形式と大きさは画面でも断る・窓の外では画面が移らない。
// フォルダの設定：窓を開いたとき裏で案件の一覧を読む・読めない間は案件を足せない・保存は protected_plan へ。

const { installApi, called, DISPLAY, EXTRA } = require('./common');

const ROW = (id, name, kind) => ({
  id, name, kind, bytes: 2048, sections: 1, chars: 120, images: 0, warnings: [], sheets: [],
  options: { pdf_text_pages: '', pdf_image_pages: '', sheets: [], cell_range: '', line_range: '' }, thumbnails: []
});
const CASE_A = '架空案件A';
const CASE_B = '架空案件B';
const CASE_C = '架空案件C';

const folderView = (own, effective = []) => ({
  ok: true, path: '東京', place: 'folder:東京', parent: '',
  llm_profiles: { setting: 'llm_profiles', own: ['default'], saved_own: ['default'], effective: ['default'], file_effective: ['default'], source: '東京', source_label: '東京', pending: false },
  rag_cases: { setting: 'rag_cases', own, saved_own: own, effective, file_effective: effective, source: '', source_label: '全体の既定（なし）', pending: false },
  must_approve: [], host_key_auto_accept: { setting: 'host_key_auto_accept', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '全体の設定', pending: false },
  available_profiles: [{ id: 'default', name: '偽の LLM' }], manual_edits: [],
  ai_shell_inherit_env: { setting: 'ai_shell_inherit_env', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '', pending: false },
  ai_shell_load_rc: { setting: 'ai_shell_load_rc', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '', pending: false },
  always_approve: { setting: 'always_approve', own: [], inherited: [], waiting: [], effective: [], pending: false },
});

module.exports = async h => {
  const a = h.assert;
  const out = {};
  let ragCases = [];
  let optionsAnswer = null;   // null なら、ふつうの答え（ragCases つき）
  let attachAnswer = { ok: true, results: [{ name: '設計.txt', ok: true, text: '' }], attachments: [ROW(1, '設計.txt', 'text')] };
  let folder = folderView('inherit');
  let casesAnswer = () => Promise.resolve({ ok: true, cases: [], skipped: 0, notice: '' });
  const calls = installApi(h, {
    connect: async () => ({ ok: true, generation: 1, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: 'T1', log_state: 'recording' }),
    ai_options: async () => optionsAnswer || ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }], rag_cases: ragCases }),
    ai_attach_file: async () => attachAnswer,
    ai_attach_remove: async () => ({ ok: true, message: '', attachments: [] }),
    ai_attach_preview: async () => ({ ok: false, code: 'bad_ask', message: '依頼内容を入力してください' }),
    ai_attach_cancel: async () => ({ ok: true }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    ai_stop: async () => ({ ok: true }),
    ai_manual: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    folder_settings: async () => folder,
    rag_cases: async () => casesAnswer(),
    rag_index: async () => ({ ok: true, review: false, notice: '' }),
    protected_plan: async () => ({ ok: true, applied: true, items: 1 }),
  });
  const typeDraft = text => { h.el('ai-ask').value = text; h.fire('ai-ask', 'input'); };
  const dropEvent = (files, init = {}) => ({ dataTransfer: { types: ['Files'], files, dropEffect: '' }, ...init });
  const drop = async (files, trusted = true) => {
    const event = h.fire('ai-ask', 'drop', dropEvent(files, trusted ? { trusted: true } : {}));
    await h.settle(10);
    return event;
  };
  const paste = async (files, text, trusted = true) => {
    const event = h.fire('ai-ask', 'paste', { clipboardData: { files, getData: () => text }, ...(trusted ? { trusted: true } : {}) });
    await h.settle(10);
    return event;
  };
  const attachCalls = () => called(calls, 'ai_attach_file');
  const message = () => h.el('ai-message').textContent;
  await h.ready();

  // ---- 機器につなぎ、AI の欄を開く。案件が無いとき：チェックは押せず、案内が出る
  h.fire('ai-toggle', 'click');
  await h.settle();
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  a.equal(h.el('ai-rag').hidden, false);
  a.equal(h.el('ai-rag-use').disabled, true);
  a.equal(h.el('ai-rag-use').checked, false);
  a.equal(h.el('ai-rag-note').textContent, 'フォルダの設定で案件を選んでください');
  a.throws(() => h.el('ai-attach'));   // 「資料を添付…」のボタンは無い
  a.throws(() => h.el('ai-project'));  // 「案件資料を検索…」のボタンも無い
  a.match(h.el('ai-attach-hint').textContent, /ドラッグ.*コピー＆ペースト/);

  // ---- 案件があるとき：既定でオン・案件の名前が出る（欄を開き直すと、ai_options から読み直す）
  ragCases = [CASE_A, CASE_B];
  h.fire('ai-toggle', 'click');
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(h.el('ai-rag-use').disabled, false);
  a.equal(h.el('ai-rag-use').checked, true);
  a.equal(h.el('ai-rag-note').textContent, `検索する案件：${CASE_A}、${CASE_B}`);
  out.ragOn = true;

  // 始めると、チェックの値が ai_start の最後の引数に入る（オン→真、外すと偽）。案件を足す口は無い
  typeDraft('設計書と IP が合っているか調べて');
  h.fire('ai-start', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_start').length, 1);
  a.deepEqual(called(calls, 'ai_start')[0].slice(1), [1, '設計書と IP が合っているか調べて', 'default', null, false, true, false]);
  h.receive({ type: 'ai_finished', gen: 1, outcome: { exit_code: 0, end_kind: 'done', end_text: '', stop_text: '', detail: '', task_id: 'T1', report: null, steps: [], notices: [] }, attention: '', report_text: '' });
  await h.settle();
  h.el('ai-rag-use').checked = false;
  h.fire('ai-rag-use', 'change');
  typeDraft('設計書と IP が合っているか調べて');
  h.fire('ai-start', 'click');
  await h.settle();
  a.deepEqual(called(calls, 'ai_start')[1].slice(1), [1, '設計書と IP が合っているか調べて', 'default', null, false, false, false]);
  out.ragOff = true;
  h.el('ai-rag-use').checked = true;
  h.fire('ai-rag-use', 'change');
  h.receive({ type: 'ai_finished', gen: 1, outcome: { exit_code: 0, end_kind: 'done', end_text: '', stop_text: '', detail: '', task_id: 'T1', report: null, steps: [], notices: [] }, attention: '', report_text: '' });
  await h.settle();

  // ---- 進み具合：検索の行は、手の番号なしの知らせとして文字で出る
  h.receive({ type: 'ai_started', gen: 1, device: 'sw1', ask: 'x', profile: '偽の LLM', destination: 'sw1', task_id: 'T2', notices: [], warnings: [], targets: [], targets_text: '' });
  h.receive({ type: 'ai_progress', gen: 1, section: 'progress', kind: 'rag', state: 'searched', count: 2, text: `資料を検索しました：設計書の IP（2 件・${CASE_A}／net.xlsx）` });
  h.receive({ type: 'ai_progress', gen: 1, section: 'progress', kind: 'rag', state: 'note', count: 0, text: `${CASE_B}：索引が古い可能性があります（結果は使います）` });
  await h.settle();
  const steps = h.el('ai-steps').children;
  a.equal(steps.length, 2);
  a.equal(steps[0].textContent, `資料を検索しました：設計書の IP（2 件・${CASE_A}／net.xlsx）`);
  a.match(steps[1].textContent, /索引が古い可能性があります/);
  a.equal(h.all('#ai-steps [data-step]').length, 0);   // 手（コマンド）の行ではない（手の行だけが data-step を持つ）
  out.progress = steps.length;

  // 動いている間は、ドロップしても添付しない（理由が出る）
  await drop([h.file('設計.txt', 'body')]);
  a.equal(attachCalls().length, 0);
  a.match(message(), /動いている間/);
  h.receive({ type: 'ai_finished', gen: 1, outcome: { exit_code: 0, end_kind: 'done', end_text: '', stop_text: '', detail: '', task_id: 'T2', report: null, steps: [], notices: [] }, attention: '', report_text: '' });
  await h.settle();

  // ---- ドラッグ：人が実際に落としたときだけ。名前と中身（base64）だけを渡す
  const syntheticDrop = await drop([h.file('設計.txt', 'body')], false);
  a.equal(attachCalls().length, 0);   // JavaScript から作ったドロップは添付しない
  a.equal(syntheticDrop.defaultPrevented2, true);   // 画面が移ることも、文字が入ることもない
  const real = await drop([h.file('設計.txt', 'body')]);
  a.equal(real.defaultPrevented2, true);
  a.equal(attachCalls().length, 1);
  a.deepEqual(attachCalls()[0], ['ai_attach_file', 1, '設計.txt', Buffer.from('body').toString('base64')]);
  a.equal(h.el('ai-attach-list').children.length, 1);
  a.equal(h.el('ai-attach-count').textContent, '1 件添付中');
  a.equal(message(), '');
  out.dropped = attachCalls().length;

  // ファイルでないドラッグ（文字のドラッグなど）は、何もしない
  const textDrag = h.fire('ai-ask', 'drop', { trusted: true, dataTransfer: { types: ['text/plain'], files: [] } });
  await h.settle();
  a.equal(textDrag.defaultPrevented2, false);
  a.equal(attachCalls().length, 1);

  // 落とせる印：ファイルのドラッグだけ
  const over = h.fire('ai-ask', 'dragover', dropEvent([]));
  a.equal(over.defaultPrevented2, true);
  a.equal(over.dataTransfer.dropEffect, 'copy');
  a.equal(h.fire('ai-ask', 'dragover', { dataTransfer: { types: ['text/plain'] } }).defaultPrevented2, false);

  // 形式・大きさ・名前は、画面でも断る（Python へ渡さない）。複数のファイルは1つずつ、良いものだけが渡る
  await drop([
    h.file('a.exe', 'MZ'), h.file('big.pdf', '', 'application/pdf', { size: 21 * 1024 * 1024 }), h.file('memo.md', '# memo'), h.file('\u202e\u0000', 'x'),
    h.file('C:\\Users\\x\\図.png', 'PNGDATA', 'image/png'), h.file('../../etc/passwd.txt', 'p')
  ]);
  const names = attachCalls().slice(1).map(call => call[2]);
  a.deepEqual(names, ['memo.md', '図.png', 'passwd.txt']);   // 名前は最後の部分だけ・制御文字を除く
  a.match(message(), /a\.exe：この形式の資料は読めません/);
  a.match(message(), /big\.pdf：資料が大きすぎます（1ファイル 20 MiB までです）/);
  a.match(message(), /\?：ファイルの名前が使えません/);
  a.equal(attachCalls().length, 4);

  // Python が断ったファイルの理由も出る。読めなかったファイルは理由が出て、ほかは続く
  attachAnswer = { ok: true, results: [{ name: 'x.txt', ok: false, text: '同じ資料はすでに添えてあります', code: 'duplicate' }], attachments: [ROW(1, '設計.txt', 'text')] };
  await drop([h.file('x.txt', 'x')]);
  a.match(message(), /x\.txt：同じ資料はすでに添えてあります/);
  const before = attachCalls().length;
  await drop([h.file('y.txt', 'y', '', { _unreadable: true }), h.file('z.txt', 'z')]);
  a.match(message(), /y\.txt：ファイルを読めませんでした/);
  a.equal(attachCalls().length, before + 1);   // z.txt は渡る
  attachAnswer = { ok: true, results: [{ name: '設計.txt', ok: true, text: '' }], attachments: [ROW(1, '設計.txt', 'text')] };

  // ---- 貼り付け：ファイル・画像だけ受ける。文字だけの貼り付けは触らない（文字として貼られる）
  const textOnly = await paste([], 'ただの文字');
  a.equal(textOnly.defaultPrevented2, false);
  a.equal((await paste([], '')).defaultPrevented2, false);   // 何も貼るものが無いときも、触らない
  const count = attachCalls().length;
  a.equal(count, before + 1);
  const synthetic = await paste([h.file('設計.txt', 'body')], '', false);
  a.equal(attachCalls().length, count);   // JavaScript から作った貼り付けは添付しない
  a.equal(synthetic.defaultPrevented2, true);
  const screenshot = await paste([h.file('', 'PNGDATA', 'image/png')], '');   // 名前の無い貼り付けの画像
  a.equal(screenshot.defaultPrevented2, true);
  a.deepEqual(attachCalls()[count].slice(2), ['pasted-image.png', Buffer.from('PNGDATA').toString('base64')]);
  await paste([h.file('', 'JPG', 'image/jpeg')], '');
  a.equal(attachCalls()[count + 1][2], 'pasted-image.jpg');
  await paste([h.file('', 'WEBP', 'image/webp')], '');
  a.equal(attachCalls()[count + 2][2], 'pasted-image.webp');
  await paste([h.file('', 'GIF', 'image/gif')], '');
  a.equal(attachCalls().length, count + 3);   // gif は名前を付けない（形式として読めない）
  a.match(message(), /ファイルの名前が使えません/);
  const fromFinder = await paste([h.file('構成.pdf', 'PDF', 'application/pdf')], '構成.pdf');   // ファイルのコピー（名前の文字も一緒に付く）
  a.equal(fromFinder.defaultPrevented2, true);
  a.equal(attachCalls()[count + 3][2], '構成.pdf');
  const table = await paste([h.file('image.png', 'PNGDATA', 'image/png')], 'A1\tB1');   // 表のコピー：文字と一緒に付く画像は、文字として貼る
  a.equal(table.defaultPrevented2, false);
  a.equal(attachCalls().length, count + 4);
  // items からも受ける（files が空で、items にファイルがあるとき）
  const viaItems = h.fire('ai-ask', 'paste', { trusted: true, clipboardData: { files: [], items: [{ kind: 'file', getAsFile: () => h.file('', 'ITEM', 'image/png') }, { kind: 'string', getAsFile: () => null }], getData: () => '' } });
  await h.settle(10);
  a.equal(viaItems.defaultPrevented2, true);
  a.equal(attachCalls()[count + 4][2], 'pasted-image.png');
  out.pasted = attachCalls().length - count;

  // ---- 依頼の欄の外：画面が移らない（窓全体で既定の動きを止める）。落とせない形にする
  const outside = h.window.dispatch('dragover', dropEvent([]));
  a.equal(outside.defaultPrevented2, true);
  a.equal(outside.dataTransfer.dropEffect, 'none');
  a.equal(h.window.dispatch('drop', dropEvent([], { trusted: true })).defaultPrevented2, true);
  a.equal(h.window.dispatch('drop', { dataTransfer: { types: ['text/plain'], files: [] } }).defaultPrevented2, false);
  a.equal(attachCalls().length, count + 5);   // 窓の外のドロップは、添付にならない
  out.outside = true;

  // ---- 「調査を開始」で、添付があれば送る前の確認へ（札なしでは始めない）
  typeDraft('設計書と IP が合っているか調べて');
  const starts = called(calls, 'ai_start').length;
  h.fire('ai-start', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_start').length, starts);
  a.equal(called(calls, 'ai_attach_preview').length > 0, true);

  // ---- フォルダの設定の窓の「RAG で検索する案件」：窓を開いたとき裏で案件の一覧を読む
  h.fire('ai-attach-cancel', 'click');
  await h.settle();
  optionsAnswer = { ok: false, code: 'folder_no_llm_permission', message: 'LLM の許可がありません', folder: '東京', open_safety: false };
  h.fire('ai-toggle', 'click');
  h.fire('ai-toggle', 'click');
  await h.settle();
  let release;
  casesAnswer = () => new Promise(resolve => { release = resolve; });
  const casesBefore = called(calls, 'rag_cases').length;
  h.fire('ai-open-folder-settings', 'click');
  await h.settle();
  a.equal(called(calls, 'rag_cases').length, casesBefore + 1);   // 開いたとき、裏で読む
  a.equal(h.el('folder-dialog').open, true);
  const modeSelect = h.el('folder-rag-mode');
  a.deepEqual(modeSelect.children.map(el => el.value), ['inherit', 'none', 'list']);
  a.equal(modeSelect.value, 'inherit');
  a.equal(h.el('folder-rag-list').hidden, true);
  a.match(h.el('folder-rag-note').textContent, /現在の値：なし（継承元：全体の既定（なし））/);
  modeSelect.value = 'list';
  h.fire('folder-rag-mode', 'change');
  a.equal(h.el('folder-rag-list').hidden, false);
  a.equal(h.el('folder-rag-warning').hidden, false);
  a.equal(h.el('folder-rag-status').hidden, false);
  a.equal(h.el('folder-rag-status').textContent, '案件の一覧を読み込み中…');   // 読んでいる間
  a.equal(h.el('folder-rag-list').children.length, 0);   // 読めない間は、案件を足せない
  release({ ok: true, cases: [
    { name: CASE_A, indexed: true, stale: false, unreadable: false },
    { name: CASE_B, indexed: false, stale: false, unreadable: false },
    { name: CASE_C, indexed: true, stale: true, unreadable: true }], skipped: 0, notice: '' });
  await h.settle();
  const items = () => h.el('folder-rag-list').children;
  a.equal(items().length, 3);
  const label = item => item.children[0].textContent.trim();
  const box = item => item.children[0].children[0];
  a.equal(label(items()[0]), CASE_A);
  a.equal(label(items()[1]), `${CASE_B}　［未索引］`);
  a.equal(label(items()[2]), `${CASE_C}　［索引が古い・読めない資料あり］`);
  a.equal(items()[0].children.length, 1);   // 最新の案件には［索引を更新］は出ない
  a.equal(items()[1].children[1].textContent, '索引を更新');
  a.equal(items()[2].children[1].textContent, '索引を更新');
  a.equal(h.el('folder-rag-status').hidden, true);

  // 1つも選ばないと保存できない
  const plans = () => called(calls, 'protected_plan').length;
  h.fire('folder-save', 'click');
  await h.settle();
  a.equal(plans(), 0);
  a.match(h.el('folder-message').textContent, /1つ以上選択してください/);
  // 選んで保存：値は案件の名前の並び（確認の窓は Python の計画の返事が決める）
  box(items()[0]).checked = true;
  box(items()[2]).checked = true;
  folder = folderView([CASE_A, CASE_C], [CASE_A, CASE_C]);   // 保存したあとの読み直しで返る値（本物は保存した値を返す）
  h.fire('folder-save', 'click');
  await h.settle();
  h.same(called(calls, 'protected_plan').pop()[1], { mode: 'set', changes: [{ place: 'folder:東京', setting: 'rag_cases', value: [CASE_A, CASE_C] }] });
  out.saved = true;

  // 索引を更新：案件の名前だけを渡し、そのあと一覧を読み直す
  casesAnswer = () => Promise.resolve({ ok: true, cases: [
    { name: CASE_A, indexed: true, stale: false, unreadable: false }, { name: CASE_B, indexed: true, stale: false, unreadable: false },
    { name: CASE_C, indexed: true, stale: true, unreadable: true }], skipped: 0, notice: '' });
  const readsBefore = called(calls, 'rag_cases').length;
  items()[1].children[1].click();
  await h.settle(10);
  a.deepEqual(called(calls, 'rag_index').map(call => call.slice(1)), [[CASE_B]]);
  a.equal(called(calls, 'rag_cases').length, readsBefore + 1);
  a.equal(items()[1].children.length, 1);   // 更新したので、印も［索引を更新］も消えた
  a.equal(label(items()[1]), CASE_B);
  a.equal(box(items()[0]).checked, true);   // 選んでいたものは残る
  a.equal(box(items()[2]).checked, true);

  // 「なし」と「継承」：案件の欄は隠れ、値は文字
  modeSelect.value = 'none';
  h.fire('folder-rag-mode', 'change');
  a.equal(h.el('folder-rag-list').hidden, true);
  h.fire('folder-save', 'click');
  await h.settle();
  h.same(called(calls, 'protected_plan').pop()[1], { mode: 'set', changes: [{ place: 'folder:東京', setting: 'rag_cases', value: 'none' }] });
  h.fire('folder-close', 'click');
  await h.settle();
  folder = folderView('inherit');
  h.fire('ai-open-folder-settings', 'click');
  await h.settle();
  const planCount = plans();
  h.fire('folder-save', 'click');
  await h.settle();
  a.equal(plans(), planCount);   // 保存済みの値のまま（継承）なら、何も送らない
  a.match(h.el('folder-message').textContent, /変更された設定はありません/);
  h.fire('folder-close', 'click');
  await h.settle();

  // 保存済みの案件が一覧に無いとき：「（見つかりません）」が付く（外せる）。読めないときは、保存済みの名前だけが出て、足せない
  folder = folderView([CASE_A, 'もう無い案件'], []);
  casesAnswer = () => Promise.resolve({ ok: true, cases: [{ name: CASE_A, indexed: true, stale: false, unreadable: false }, { name: CASE_B, indexed: true, stale: false, unreadable: false }], skipped: 1, notice: '名前が使えない案件 1 件は、一覧から除きました' });
  h.fire('ai-open-folder-settings', 'click');
  await h.settle();
  a.equal(modeSelect.value, 'list');
  a.equal(h.el('folder-rag-list').hidden, false);
  a.deepEqual([...items()].map(label), [CASE_A, CASE_B, 'もう無い案件　（見つかりません）']);
  a.equal(box(items()[0]).checked, true);
  a.equal(box(items()[1]).checked, false);
  a.equal(box(items()[2]).checked, true);
  a.equal(h.el('folder-rag-status').textContent, '名前が使えない案件 1 件は、一覧から除きました');
  box(items()[2]).checked = false;   // 見つからない案件を外す
  h.fire('folder-save', 'click');
  await h.settle();
  h.same(called(calls, 'protected_plan').pop()[1], { mode: 'set', changes: [{ place: 'folder:東京', setting: 'rag_cases', value: [CASE_A] }] });
  h.fire('folder-close', 'click');
  await h.settle();
  casesAnswer = () => Promise.resolve({ ok: false, code: 'not_found', rag_code: 'not_found', message: 'PartsPilot の CLI が見つかりません' });
  h.fire('ai-open-folder-settings', 'click');
  await h.settle();
  a.match(h.el('folder-rag-status').textContent, /案件の一覧を読めません：PartsPilot の CLI が見つかりません（案件を足すことはできません。外す・継承・なしは選べます）/);
  a.deepEqual([...items()].map(label), [CASE_A, 'もう無い案件']);   // 読めない間は、保存済みの名前だけ（足せない）
  h.fire('folder-close', 'click');
  await h.settle();

  // 閉じたあとに届いた答えは捨てる（開き直したら、また読む）
  folder = folderView('inherit');
  let late;
  casesAnswer = () => new Promise(resolve => { late = resolve; });
  h.fire('ai-open-folder-settings', 'click');
  await h.settle();
  h.fire('folder-close', 'click');
  late({ ok: true, cases: [{ name: CASE_A, indexed: true, stale: false, unreadable: false }], skipped: 0, notice: '' });
  await h.settle();
  a.equal(items().length, 0);
  out.late = true;

  // ---- 識別子（case_id）で結ぶ PartsPilot：保存する値は識別子。重なった識別子・識別子がまだ無い案件は選べず、理由が出る。保存済みの名前（古い PartsPilot で結んだ）は書き換えない
  const ID_A = 'a1'.repeat(16);
  const ID_B = 'b2'.repeat(16);
  const ID_C = 'c3'.repeat(16);
  const ID_GONE = 'd4'.repeat(16);
  const NO_ID_CASE = '架空案件ID無し';
  const DUPLICATE = '同じ識別子の案件が複数あるため結べません（PartsPilot でフォルダーを写した案件です。写した方の識別子を作り直してください）';
  const NO_ID = '識別子がまだ無いため結べません（PartsPilot で索引を作ってください）';
  const mark = { indexed: true, stale: false, unreadable: false };
  casesAnswer = () => Promise.resolve({ ok: true, by_id: true, skipped: 0, notice: '', cases: [
    { name: CASE_A, value: ID_A, case_id: ID_A, bindable: true, reason: '', ...mark },
    { name: CASE_B, value: ID_B, case_id: ID_B, bindable: true, reason: '', ...mark },
    { name: CASE_C, value: CASE_C, case_id: ID_C, bindable: false, reason: DUPLICATE, ...mark },
    { name: NO_ID_CASE, value: NO_ID_CASE, case_id: null, bindable: false, reason: NO_ID, indexed: false, stale: false, unreadable: false }] });
  folder = folderView([ID_A, CASE_B, ID_GONE], []);   // 識別子で結んだ案件・古い PartsPilot のときに名前で結んだ案件・もう無い識別子
  h.fire('ai-open-folder-settings', 'click');
  await h.settle();
  a.equal(modeSelect.value, 'list');
  a.deepEqual([...items()].map(label), [
    CASE_A,   // 保存済みの識別子は、案件の名前で見せる
    CASE_B,   // 名前で結んだ値は、名前のまま見せる（勝手に識別子へ書き換えない）
    CASE_C,
    `${NO_ID_CASE}　［未索引］`,
    `識別子 ${ID_GONE.slice(0, 8)}…　（見つかりません）`]);
  a.equal(box(items()[0]).checked, true);
  a.equal(box(items()[1]).checked, true);
  a.equal(box(items()[2]).disabled, true);   // 重なった識別子は選べない
  a.equal(box(items()[2]).checked, false);
  a.equal(items()[2].children[1].textContent, DUPLICATE);
  a.equal(box(items()[3]).disabled, true);   // 識別子がまだ無い案件は選べない
  a.equal(items()[3].children[1].textContent, NO_ID);
  a.equal(items()[3].children[2].textContent, '索引を更新');   // 索引を作れば識別子ができる
  a.equal(box(items()[4]).checked, true);
  a.match(h.el('folder-rag-note').textContent, /現在の値：なし/);
  box(items()[4]).checked = false;   // もう無い識別子を外す
  folder = folderView([ID_A, CASE_B], [ID_A, CASE_B]);
  h.fire('folder-save', 'click');
  await h.settle();
  h.same(called(calls, 'protected_plan').pop()[1], { mode: 'set', changes: [{ place: 'folder:東京', setting: 'rag_cases', value: [ID_A, CASE_B] }] });
  // 選び直した案件は識別子で保存される（名前のものは、選び直さない限り名前のまま）
  folder = folderView([ID_A, CASE_B], [ID_A, CASE_B]);
  h.fire('folder-close', 'click');
  await h.settle();
  h.fire('ai-open-folder-settings', 'click');
  await h.settle();
  box(items()[1]).checked = false;
  box(items()[1]).checked = true;
  folder = folderView([ID_A, CASE_B], [ID_A, CASE_B]);
  box(items()[0]).checked = false;
  h.fire('folder-save', 'click');
  await h.settle();
  h.same(called(calls, 'protected_plan').pop()[1], { mode: 'set', changes: [{ place: 'folder:東京', setting: 'rag_cases', value: [CASE_B] }] });
  h.fire('folder-close', 'click');
  await h.settle();

  // 古い PartsPilot（by_id が偽）：保存する値は名前
  casesAnswer = () => Promise.resolve({ ok: true, by_id: false, skipped: 0, notice: '', cases: [
    { name: CASE_A, value: CASE_A, case_id: null, bindable: true, reason: '', ...mark },
    { name: CASE_B, value: CASE_B, case_id: null, bindable: true, reason: '', ...mark }] });
  folder = folderView([CASE_A], [CASE_A]);
  h.fire('ai-open-folder-settings', 'click');
  await h.settle();
  a.deepEqual([...items()].map(label), [CASE_A, CASE_B]);
  a.equal(box(items()[1]).disabled, false);
  box(items()[1]).checked = true;
  folder = folderView([CASE_A, CASE_B], [CASE_A, CASE_B]);
  h.fire('folder-save', 'click');
  await h.settle();
  h.same(called(calls, 'protected_plan').pop()[1], { mode: 'set', changes: [{ place: 'folder:東京', setting: 'rag_cases', value: [CASE_A, CASE_B] }] });
  h.fire('folder-close', 'click');
  await h.settle();

  // ---- AI の欄の「検索する案件：…」：結んだ値が識別子なら、最後に読んだ一覧から名前に直す。名前を知らない識別子は、裏で一覧を1回読んで直す。読めなければ「案件 N 件」
  const ID_NEW = 'e5'.repeat(16);
  const aiReload = async () => { h.fire('ai-toggle', 'click'); h.fire('ai-toggle', 'click'); await h.settle(10); };
  optionsAnswer = null;
  ragCases = [ID_A, CASE_B];   // ID_A の名前は、さっき読んだ一覧で分かっている
  const readsBeforeAi = called(calls, 'rag_cases').length;
  await aiReload();
  a.equal(h.el('ai-rag-note').textContent, `検索する案件：${CASE_A}、${CASE_B}`);
  a.equal(called(calls, 'rag_cases').length, readsBeforeAi);   // 名前が分かっていれば、読まない
  ragCases = [ID_NEW, CASE_B];
  casesAnswer = () => Promise.reject(new Error('読めない'));
  await aiReload();
  a.equal(h.el('ai-rag-note').textContent, '検索する案件：案件 2 件');   // 失敗したら黙って件数だけ
  a.equal(called(calls, 'rag_cases').length, readsBeforeAi + 1);   // 裏で1回読もうとした
  casesAnswer = () => Promise.resolve({ ok: true, by_id: true, skipped: 0, notice: '', cases: [{ name: '新しい案件', value: ID_NEW, case_id: ID_NEW, bindable: true, reason: '', ...mark }] });
  await aiReload();
  a.equal(h.el('ai-rag-note').textContent, '検索する案件：新しい案件、' + CASE_B);   // 読めたら名前に直る
  out.ids = true;

  return out;
};
