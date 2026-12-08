'use strict';
// REQ-106：一括登録の確かめの表（register_table）の、入れるフォルダを選ぶ欄（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 確かめること：
//  - needs_folder の行にだけ、行ごとのフォルダの欄［選ばない／今あるフォルダ／新しいフォルダの名前を書く］を出す。選んだフォルダは表示に残る
//  - bulk_folder があるときだけ、「登録しない行」の節の一番上に、まとめての欄を出す
//  - 今あるフォルダを選ぶと { action: folder, row, folder }・まとめては { action: folder_all, folder } を送る。「選ばない」は、選んでいない行・まとめてでは何も送らない
//  - 新しいフォルダ：名前の欄と［入れる］が出て、書いた名前を送る。空なら送らない
//  - 人が実際に動かしたときだけ受ける・出てから 1 秒は動かせない。受け付けられなかったら表示を戻す。文字は textContent

const { installApi, called } = require('./common');

const EVIL = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
const PANE = 62;

module.exports = async h => {
  const a = h.assert;
  const result = {};
  let answerResult = { ok: true };
  const calls = installApi(h, {
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_app_options: async paneId => ({ ok: true, pane: paneId === 0 ? PANE : paneId, choices: [{ id: 'default', name: '偽の LLM', destination: 'api.example.test' }], default_id: 'default', destination: 'api.example.test' }),
    ai_app_forget: async () => ({ ok: true, forgot: true }),
    ai_attach_options: async () => ({ ok: true, message: '', attachments: [] }),
    ai_conversations: async () => ({ ok: true, items: [] }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_answer: async () => answerResult,
    ai_stop: async () => ({ ok: true }),
  });
  const askBox = h.el('ai-ask-box');
  const folderSelects = () => askBox.querySelectorAll('.cp-ai-register-folder-select');
  const newInputs = () => askBox.querySelectorAll('.cp-ai-register-folder-new');
  const okButtons = () => askBox.querySelectorAll('.cp-ai-register-folder-ok');
  const answers = () => called(calls, 'ai_answer');
  const lastAnswer = () => JSON.stringify(answers().at(-1).slice(1));
  const blank = (row, name, extra = {}) => ({ row, name, reason: '入れるフォルダが決まっていません。フォルダを選べば登録できます', pickable: false, chosen: '', needs_folder: true, chosen_folder: '', ...extra });
  const tableAsk = (id, extra = {}) => ({
    type: 'ai_ask', gen: PANE, id, kind: 'register_table', title: '登録する機器を確認してください', note: '読みました',
    rows: [], new_folders: [], not_imported: [blank(2, 'sw-f1'), blank(3, 'sw-f2'), { row: 4, name: 'sw-x', reason: '名前が空です', pickable: false, chosen: '' }],
    existing: [], missing_credentials: [], secret_columns: [], omitted_rows: 0, revisions_left: 3,
    register_label: '{n} 台を登録', revise_label: '直してもらう', revise_placeholder: '例', cancel_label: 'やめる', undo_note: '', image: null, image_note: '',
    folder_choices: ['大阪', '東京/本社'], new_folder_label: '（新しいフォルダの名前を書く）', new_folder_placeholder: '例：東京/本社',
    bulk_folder: { count: 2, label: 'フォルダが決まらない行（2 行）に、まとめて入れる：' }, ...extra
  });
  const pick = async (select, value, trusted = true) => {
    select.value = value;
    select.dispatch('change', trusted ? { trusted: true } : undefined);
    await h.settle();
  };

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();

  // ---- 欄が出る：まとめて（一番上）+ needs_folder の行 2 つ。決まらない理由が別の行には出ない
  h.receive(tableAsk('t1'));
  await h.settle();
  a.equal(folderSelects().length, 3);
  a.ok(folderSelects()[0].getAttribute('aria-label').includes('まとめて'));
  a.deepEqual(folderSelects()[1].options.map(option => option.textContent), ['選ばない', '大阪', '東京/本社', '（新しいフォルダの名前を書く）']);
  a.ok(askBox.textContent.indexOf('フォルダが決まらない行（2 行）に、まとめて入れる：') < askBox.textContent.indexOf('行 2：sw-f1'));
  a.ok(newInputs().every(input => input.hidden === true) && okButtons().every(button => button.hidden === true));
  a.equal(askBox.textContent.includes('秒で操作できます'), false);   // 数字の待ち時間は出さない
  a.ok(askBox.textContent.includes('選ぶと登録できる行（2 行）・登録しない行（1 行）'));   // 選べば登録できる行は「登録しない行」と数えない
  a.deepEqual(askBox.querySelectorAll('.cp-ai-register-pick-name').map(node => node.textContent), ['フォルダ', 'フォルダ']);   // 行の選ぶ欄には名前を付ける
  a.ok(askBox.textContent.includes('登録できる機器は、まだありません'));   // 行が無い：空の表は出さず、文で知らせる
  a.equal(askBox.querySelectorAll('.cp-ai-register-table').length, 0);
  await pick(folderSelects()[1], '大阪');
  a.equal(answers().length, 0);   // 出てから 1 秒は受けない
  a.equal(folderSelects()[1].value, '');
  h.advance(1000);
  result.shown = true;

  // ---- 答えの形：作られたイベントは受けない・「選ばない」は送らない・行ごと・まとめて
  await pick(folderSelects()[1], '大阪', false);
  a.equal(answers().length, 0);
  await pick(folderSelects()[1], '');
  a.equal(answers().length, 0);   // 選んでいない行の「選ばない」は送らない
  await pick(folderSelects()[0], '');
  a.equal(answers().length, 0);
  answerResult = { ok: false, code: 'bad_answer', message: '受け付けられませんでした' };
  await pick(folderSelects()[1], '東京/本社');
  a.equal(lastAnswer(), JSON.stringify([PANE, 't1', { action: 'folder', row: 2, folder: '東京/本社' }, null]));
  a.equal(folderSelects()[1].value, '');   // 受け付けられなかった：表示を戻す
  answerResult = { ok: true };
  await pick(folderSelects()[0], '大阪');
  a.equal(lastAnswer(), JSON.stringify([PANE, 't1', { action: 'folder_all', folder: '大阪' }, null]));
  result.answer = JSON.parse(lastAnswer());
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 't1', reason: 'answered' });

  // ---- 新しいフォルダ：名前の欄と［入れる］。空は送らない。作られたクリックは受けない
  h.receive(tableAsk('t2'));
  await h.settle();
  h.advance(1000);
  await pick(folderSelects()[2], '\u0000new');
  a.equal(newInputs()[2].hidden, false);
  a.equal(okButtons()[2].hidden, false);
  a.equal(answers().length, 2);
  newInputs()[2].value = '   ';
  okButtons()[2].dispatch('click', { trusted: true });
  await h.settle();
  a.equal(answers().length, 2);
  newInputs()[2].value = ' 名古屋/新館 ';
  okButtons()[2].dispatch('click');
  await h.settle();
  a.equal(answers().length, 2);
  okButtons()[2].dispatch('click', { trusted: true });
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 't2', { action: 'folder', row: 3, folder: '名古屋/新館' }, null]));
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 't2', reason: 'answered' });
  result.newFolder = true;

  // ---- 選んだ行：選んだフォルダが表示に残り、「選ばない」で取り消しを送る。まとめての欄は無い
  h.receive(tableAsk('t3', { not_imported: [blank(2, 'sw-f1', { chosen_folder: '大阪', picked: true })], bulk_folder: undefined }));
  await h.settle();
  a.ok(askBox.textContent.includes('選んで表に入れた行（1 行）'));   // 選んで表に入った行は「登録しない行」と数えない
  a.equal(askBox.textContent.includes('登録しない行'), false);
  h.advance(1000);
  a.equal(folderSelects().length, 1);
  a.equal(folderSelects()[0].value, '大阪');
  await pick(folderSelects()[0], '');
  a.equal(lastAnswer(), JSON.stringify([PANE, 't3', { action: 'folder', row: 2, folder: '' }, null]));
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 't3', reason: 'answered' });
  result.chosen = true;

  // ---- 選んだ行と、登録しない行が混ざる：見出しに両方の数
  h.receive(tableAsk('t5', { not_imported: [blank(2, 'sw-f1', { chosen_folder: '大阪', picked: true }), { row: 4, name: 'sw-x', reason: '名前が空です', pickable: false, chosen: '' }], bulk_folder: undefined }));
  await h.settle();
  a.ok(askBox.textContent.includes('選んで表に入れた行（1 行）・登録しない行（1 行）'));
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 't5', reason: 'answered' });
  result.heading = true;

  // ---- 文字は HTML にならない
  h.receive(tableAsk('t4', { folder_choices: [EVIL], not_imported: [blank(2, EVIL)], bulk_folder: { count: 1, label: EVIL } }));
  await h.settle();
  a.ok(askBox.textContent.includes(EVIL));
  a.equal(askBox.querySelectorAll('img').length + askBox.querySelectorAll('script').length, 0);
  result.text = true;

  return result;
};
