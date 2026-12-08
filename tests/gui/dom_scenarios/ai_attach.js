'use strict';
// AI の欄の資料の添付（REQ-72。REQ-75 で、添える入口を依頼の欄へのドラッグに変えた）の画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 添付の一覧（名前・形式・大きさ・区切り・警告・範囲・外す）・「調査を開始」で確認の窓が開く（ai_start は呼ばない）・確認の窓は出てから 1 秒は送れない・
// 送る・選択の切り替えは人が実際に押したとき（isTrusted）だけ・選択を変えるとプレビューと札を作り直して 1 秒を数え直す・
// 画像を送れない形式では選べず理由が出る・キャンセルと Esc は札を捨てて何も送らない・送れたら添付の一覧を空にする。

const { installApi, called } = require('./common');

const ROW = (id, name, kind, extra = {}) => ({
  id, name, kind, bytes: 2048, sections: 3, chars: 120, images: 0, warnings: [], sheets: [],
  options: { pdf_text_pages: '', pdf_image_pages: '', sheets: [], cell_range: '', line_range: '' }, thumbnails: [], ...extra
});
const THUMB = 'data:image/jpeg;base64,/9j/AAAA';
const PDF = ROW(1, '設計書.pdf', 'pdf', { warnings: ['文字を読む PDF のページを、上限で切り詰めました'] });
const TEXT = ROW(2, '構成.txt', 'text');
const IMAGE = ROW(3, '図.png', 'image', { images: 1, sections: 0, thumbnails: [THUMB] });
const XLSX = ROW(4, '台帳.xlsx', 'xlsx', { sheets: ['機器', '回線'] });

const preview = (token, extra = {}) => ({
  ok: true, token, min_wait_seconds: 1, expires_seconds: 600,
  destinations: [
    { part: 'intake', part_label: '依頼の整理', role: 'fast', profile_id: 'default', profile: '偽の LLM', model: 'm1', api_format: 'anthropic-messages', local: false, images_ok: true },
    { part: 'report', part_label: 'レポート作成', role: 'strong', profile_id: 'default', profile: '偽の LLM', model: 'm1', api_format: 'anthropic-messages', local: false, images_ok: true }],
  default_raw: false, raw: false, send_images: false, images_selectable: true, images_reason: '', image_count: 1, image_tokens: 120,
  prompt: '送る文の全部\n参考の資料：設計書.pdf', next_step_excerpt: '■ 設計書.pdf\n抜粋', thumbnails: [],
  counts: { values_masked: 1, lines_dropped: 0, known_secrets: 0, extra_rules: 1, total_lines: 2 }, attachments: [], truncated: [],
  raw_warning: '資料の中のパスワードや鍵も伏せずに送ります', image_warning: '画像には伏せ字が効きません', key_note: 'API キーは送るときに伏せます', ...extra
});

module.exports = async h => {
  const a = h.assert;
  let gen = 0;
  let previewN = 0;
  let addResult = { ok: true, results: [{ name: '設計書.pdf', ok: true, text: '' }], attachments: [PDF, TEXT, IMAGE] };
  let startResult = { ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM', attachments_cleared: true };
  let previewMaker = (raw, images) => preview(`tok-${previewN}`, {
    raw: raw === true, send_images: images === true, thumbnails: images === true ? [{ name: '図.png#i1', url: THUMB }] : []
  });
  const calls = installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_attach_file: async () => addResult,
    ai_attach_remove: async (g, id) => ({ ok: true, message: '', attachments: [PDF, TEXT, IMAGE].filter(item => item.id !== id) }),
    ai_attach_options: async (g, id, request) => ({ ok: true, message: '', attachments: [{ ...PDF, options: { ...PDF.options, ...request } }, TEXT, IMAGE] }),
    ai_attach_preview: async (g, ask, profile, raw, images) => { previewN += 1; return previewMaker(raw, images); },
    ai_attach_cancel: async () => ({ ok: true }),
    ai_start: async () => startResult,
    ai_stop: async () => ({ ok: true }),
    ai_manual: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
  });
  // 依頼の欄へ、人が実際にファイルを落とす（isTrusted が真のドロップ）。画面の JavaScript が読んで ai_attach_file へ渡す
  const drop = async files => {
    h.fire('ai-ask', 'drop', { trusted: true, dataTransfer: { types: ['Files'], files } });
    await h.settle(10);
  };
  const typeDraft = text => { h.el('ai-ask').value = text; h.fire('ai-ask', 'input'); };
  const dialog = h.el('ai-attach-dialog');
  const rows = () => h.el('ai-attach-list').children;
  const text = id => h.el(id).textContent;
  await h.ready();
  const result = {};

  // ---- 機器一覧の機器につなぎ、AI の欄を開く
  h.fire('ai-toggle', 'click');
  await h.settle();
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  a.equal(h.el('ai-attach-list').hidden, true);
  a.throws(() => h.el('ai-attach'));   // 「資料を添付…」のボタンは無い

  // ---- 依頼の欄へのドロップ：画面が読んだ名前と中身（base64）だけを渡す（パスは無い）。複数の資料が一覧に並ぶ
  await drop([h.file('設計書.pdf', 'PDF-BODY')]);
  a.equal(called(calls, 'ai_attach_file').length, 1);
  a.deepEqual(called(calls, 'ai_attach_file')[0], ['ai_attach_file', 1, '設計書.pdf', Buffer.from('PDF-BODY').toString('base64')]);   // タブの番号・名前・中身だけ
  a.equal(h.el('ai-attach-list').hidden, false);
  a.equal(rows().length, 3);
  a.equal(text('ai-attach-count'), '3 件添付中');
  const first = rows()[0];
  a.ok(first.textContent.includes('設計書.pdf') && first.textContent.includes('PDF') && first.textContent.includes('2 KiB') && first.textContent.includes('3 区切り'));
  a.ok(first.textContent.includes('注意：文字を読む PDF のページを、上限で切り詰めました'));   // 警告（切り詰めた等）
  a.ok(rows()[2].textContent.includes('画像 1 枚'));
  const thumbs = h.all('.cp-ai-attach-thumb');
  a.equal(thumbs.length, 1);   // 縮小画像（data: の URL）
  a.ok(thumbs[0].src.startsWith('data:image/'));
  result.listed = rows().length;

  // ---- 失敗した資料は、理由が出る（ほかは足される）
  addResult = { ok: true, results: [{ name: 'b.txt', ok: false, text: '読めませんでした' }], attachments: [PDF, TEXT, IMAGE] };
  await drop([h.file('a.exe', 'MZ'), h.file('b.txt', 'x')]);   // a.exe は画面が断る（Python へ渡さない）。b.txt は Python が断る
  a.equal(called(calls, 'ai_attach_file').length, 2);
  a.ok(text('ai-message').includes('a.exe：この形式の資料は読めません'));
  a.ok(text('ai-message').includes('b.txt：読めませんでした'));
  a.equal(rows().length, 3);

  // ---- 範囲：PDF は文字を読むページと画像のページ。適用すると ai_attach_options へ（番号と指定だけ）
  const rangeButton = () => [...rows()[0].querySelectorAll('button')].find(button => button.textContent === '範囲…');
  rangeButton().click();
  await h.settle();
  const inputs = rows()[0].querySelectorAll('input');
  a.equal(inputs.length, 2);
  inputs[0].value = '1-3,5';
  inputs[1].value = '2';
  [...rows()[0].querySelectorAll('button')].find(button => button.textContent === '範囲を適用').click();
  await h.settle();
  const opt = called(calls, 'ai_attach_options')[0];
  a.equal(opt[1], 1);
  a.equal(opt[2], 1);
  h.same(opt[3], { pdf_text_pages: '1-3,5', pdf_image_pages: '2' });
  // 外す
  [...rows()[1].querySelectorAll('button')].find(button => button.textContent === '外す').click();
  await h.settle();
  a.deepEqual(called(calls, 'ai_attach_remove')[0], ['ai_attach_remove', 1, 2]);
  a.equal(rows().length, 2);
  addResult = { ok: true, results: [], attachments: [PDF, TEXT, IMAGE] };
  await drop([h.file('設計書.pdf', 'PDF-BODY')]);
  a.equal(rows().length, 3);

  // ---- 「調査を開始」：確認の窓が開く。ai_start は呼ばない。プレビューは Python に作らせる（選択の既定も Python が決める）
  typeDraft('web01 の nginx を調べて');
  h.fire('ai-start', 'click');
  await h.settle();
  a.equal(dialog.open, true);
  a.equal(called(calls, 'ai_start').length, 0);
  const firstPreview = called(calls, 'ai_attach_preview')[0];
  a.equal(firstPreview[2], 'web01 の nginx を調べて');
  a.equal(firstPreview[4], null);   // 伏せる／原文の選択：まだ人が選んでいない（Python が既定を決める）
  a.equal(firstPreview[5], false);   // 画像は、既定で送らない
  a.equal(firstPreview[6], false);   // 前の資料は無い（REQ-74）
  a.ok(text('ai-attach-dests').includes('依頼の整理（fast）→ 偽の LLM・m1・外部'));
  a.equal(h.el('ai-attach-mode-masked').checked, true);
  a.equal(h.el('ai-attach-mode-raw').checked, false);
  a.equal(h.el('ai-attach-raw-warning').hidden, true);
  a.ok(text('ai-attach-prompt').includes('参考の資料：設計書.pdf'));
  a.ok(text('ai-attach-excerpt').includes('抜粋'));
  a.ok(text('ai-attach-counts').includes('伏せた行：2 行'));
  a.equal(h.el('ai-attach-images').checked, false);
  a.equal(h.el('ai-attach-image-warning').hidden, true);

  // ---- 出てから 1 秒は送れない：押せない形にした見た目だけに頼らず、押しても何も起きない
  a.equal(h.el('ai-attach-send').disabled, true);
  h.el('ai-attach-send').humanClick();
  await h.settle();
  a.equal(called(calls, 'ai_start').length, 0);
  h.advance(1000);
  a.equal(h.el('ai-attach-send').disabled, false);
  // 作られたクリック（人が押していない）では、送らない
  h.el('ai-attach-send').click();
  await h.settle();
  a.equal(called(calls, 'ai_start').length, 0);
  result.waited = true;

  // ---- 選択の切り替え：人が実際に切り替えたときだけ。切り替えると、プレビューと札を作り直し、1 秒を数え直す
  h.el('ai-attach-mode-raw').checked = true;
  h.el('ai-attach-mode-masked').checked = false;
  h.fire('ai-attach-mode-raw', 'change');   // 作られたイベント：切り替えない
  await h.settle();
  a.equal(called(calls, 'ai_attach_preview').length, 1);
  h.fire('ai-attach-mode-raw', 'change', { trusted: true });
  await h.settle();
  a.equal(called(calls, 'ai_attach_preview').length, 2);
  a.equal(called(calls, 'ai_attach_preview')[1][4], true);   // 原文を選んだ
  a.equal(h.el('ai-attach-raw-warning').hidden, false);
  a.equal(text('ai-attach-raw-warning'), '資料の中のパスワードや鍵も伏せずに送ります');
  a.ok(text('ai-attach-counts').includes('機密候補は伏せません'));
  a.equal(h.el('ai-attach-send').disabled, true);   // 作り直したので、また 1 秒は送れない
  h.advance(500);
  a.equal(h.el('ai-attach-send').disabled, true);
  a.ok(!text('ai-attach-wait').includes('秒で操作できます'));   // REQ-106：残りの秒は出さない
  h.el('ai-attach-send').humanClick();
  await h.settle();
  a.equal(called(calls, 'ai_start').length, 0);
  h.advance(600);
  a.equal(h.el('ai-attach-send').disabled, false);
  result.rebuilt = true;

  // ---- 画像：選ぶと縮小画像と注意が出る。選び直すたびに作り直す
  h.el('ai-attach-images').checked = true;
  h.fire('ai-attach-images', 'change', { trusted: true });
  await h.settle();
  a.equal(called(calls, 'ai_attach_preview')[2][5], true);
  a.equal(h.el('ai-attach-image-warning').hidden, false);
  a.ok(text('ai-attach-image-warning').includes('画像には伏せ字が効きません'));
  a.equal(h.all('#ai-attach-thumbs img').length, 1);
  h.advance(1000);

  // ---- 送る：札を ai_start に渡す（画面が作った文字ではなく、Python が出した札）
  h.el('ai-attach-send').humanClick();
  await h.settle();
  const started = called(calls, 'ai_start');
  a.equal(started.length, 1);
  a.equal(started[0][1], 1);
  a.equal(started[0][2], 'web01 の nginx を調べて');
  a.equal(started[0][4], 'tok-3');   // 最後に作り直した札
  a.equal(started[0][5], false);   // 前の資料は使わない（REQ-74）
  a.equal(dialog.open, false);
  a.equal(rows().length, 0);   // 送った資料は持ち越さない（添付の一覧は空）
  a.equal(h.el('ai-attach-list').hidden, true);
  result.sent = true;

  // ---- 画像を送れない形式：選べず、理由が出る
  addResult = { ok: true, results: [], attachments: [PDF, IMAGE] };
  await drop([h.file('設計書.pdf', 'PDF-BODY')]);
  a.equal(h.el('ai-ask').value, '');   // 送った文も残らない
  typeDraft('web01 の nginx を調べて');
  previewMaker = (raw, images) => preview(`tok-${previewN}`, { images_selectable: false, images_reason: '「偽の LLM」は画像を送れない形式なので、画像は送れません', send_images: false });
  h.fire('ai-start', 'click');
  await h.settle();
  a.equal(h.el('ai-attach-images').disabled, true);
  a.ok(text('ai-attach-images-note').includes('画像を送れない形式'));
  result.imagesBlocked = true;

  // ---- キャンセル：札を捨てる（ai_attach_cancel）。何も送らない
  const startsBefore = called(calls, 'ai_start').length;
  h.fire('ai-attach-cancel', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_attach_cancel').length, 1);
  a.equal(dialog.open, false);
  a.equal(called(calls, 'ai_start').length, startsBefore);
  a.equal(rows().length, 2);   // 資料は残る（もう一度始められる）

  // ---- Esc も、キャンセルと同じ
  h.fire('ai-start', 'click');
  await h.settle();
  a.equal(dialog.open, true);
  dialog.dispatch('cancel');
  await h.settle();
  a.equal(dialog.open, false);
  a.equal(called(calls, 'ai_attach_cancel').length, 2);
  a.equal(called(calls, 'ai_start').length, startsBefore);

  // ---- 断られた（札が使えない・内容が変わった）：理由を出し、作り直して、もう一度確かめてもらう
  previewMaker = (raw, images) => preview(`tok-${previewN}`, { raw: raw === true });
  h.fire('ai-start', 'click');
  await h.settle();
  h.advance(1000);
  const previewsBefore = called(calls, 'ai_attach_preview').length;
  startResult = { ok: false, code: 'changed', message: '資料・選択・依頼の文・送り先のどれかが、確認したときから変わりました。もう一度、確認の画面を開いてください', confirm_again: true };
  h.el('ai-attach-send').humanClick();
  await h.settle();
  a.equal(dialog.open, true);
  a.ok(text('ai-attach-message').includes('確認したときから変わりました'));
  a.equal(called(calls, 'ai_attach_preview').length, previewsBefore + 1);   // 作り直した
  a.equal(h.el('ai-attach-send').disabled, true);   // 1 秒を数え直す
  h.fire('ai-attach-cancel', 'click');
  await h.settle();
  result.refused = true;

  // ---- 依頼の文が空なら、確認の窓は開かない
  typeDraft('  ');
  h.fire('ai-start', 'click');
  await h.settle();
  a.equal(dialog.open, false);

  // ---- 資料を足していないとき：今までどおり、ai_start に札なしで始める
  addResult = { ok: true, results: [], attachments: [] };
  await drop([h.file('設計書.pdf', 'PDF-BODY')]);
  rows();
  const rowRemove = () => [...h.el('ai-attach-list').querySelectorAll('button')].find(button => button.textContent === '外す');
  while (rowRemove() !== undefined) {
    rowRemove().click();
    await h.settle();
  }
  a.equal(h.el('ai-attach-list').hidden, true);
  typeDraft('資料なしで調べて');
  startResult = { ok: true, task_id: 'T9', device: 'sw1', profile: '偽の LLM' };
  h.fire('ai-start', 'click');
  await h.settle();
  const last = called(calls, 'ai_start').at(-1);
  a.equal(last[2], '資料なしで調べて');
  a.equal(last[4], null);   // 札は付かない
  a.equal(dialog.open, false);
  return result;
};
