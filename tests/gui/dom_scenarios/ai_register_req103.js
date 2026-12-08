'use strict';
// REQ-103：一括登録の確かめの表（register_table）の、「機種が空の行に、まとめて同じ機種を入れる」欄（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 確かめること：
//  - カードに bulk_platform（行の数と見出し）があるときだけ、「登録しない行」の節の一番上に、見出しと［選ばない／Linux／Cisco IOS］の欄を出す。無いとき・数が 0 のときは出さない
//  - 選ぶと、答え { action: platform_all, platform } を送る（行の番号は付けない・照合値は付けない）。「選ばない」は何も送らない
//  - 人が実際に動かしたときだけ受ける・出てから 1 秒は動かせない。受け付けられなかったときは、表示を選ばない状態に戻す
//  - 行ごとの選択（action: platform）は、今のまま残る。文字は textContent（HTML にならない）

const { installApi, called } = require('./common');

const EVIL = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
const PANE = 61;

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
  const selects = () => askBox.querySelectorAll('select');
  const bulkSelects = () => askBox.querySelectorAll('.cp-ai-register-platform-all');
  const answers = () => called(calls, 'ai_answer');
  const lastAnswer = () => JSON.stringify(answers().at(-1).slice(1));
  const blank = (row, name, extra = {}) => ({ row, name, reason: '機種が書かれていません。機種を選べば登録できます', pickable: true, chosen: '', ...extra });
  const tableAsk = (id, extra = {}) => ({
    type: 'ai_ask', gen: PANE, id, kind: 'register_table', title: '登録する機器を確認してください', note: '読みました',
    rows: [{ index: 1, name: 'sw-i1', host: '198.51.100.81', kind: 'ssh', port: '', platform: 'linux', platform_label: 'Linux', folder: '東京', credential: '', flagged: false, flag_text: '', checked: true }],
    new_folders: [], not_imported: [blank(2, 'sw-m2'), blank(3, 'sw-m3')], existing: [], missing_credentials: [], secret_columns: [], omitted_rows: 0, revisions_left: 3,
    register_label: '{n} 台を登録', revise_label: '直してもらう', revise_placeholder: '例', cancel_label: 'やめる', undo_note: '', image: null, image_note: '',
    bulk_platform: { count: 2, label: '機種が空の行（2 行）に、まとめて入れる：' }, ...extra
  });

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();

  // ---- 欄が出る：「登録しない行」の節の一番上・見出し・選択肢
  h.receive(tableAsk('t1'));
  await h.settle();
  a.equal(bulkSelects().length, 1);
  a.equal(selects().length, 3);   // まとめての欄 + 行ごとの欄 2 つ
  a.ok(selects()[0] === bulkSelects()[0]);   // まとめての欄が、行の一覧より上（節の一番上）
  a.deepEqual(bulkSelects()[0].options.map(option => option.textContent), ['選ばない', 'Linux', 'Cisco IOS']);
  a.deepEqual(bulkSelects()[0].options.map(option => option.value), ['', 'linux', 'cisco-ios']);
  a.equal(bulkSelects()[0].value, '');
  a.ok(askBox.textContent.includes('機種が空の行（2 行）に、まとめて入れる：'));
  a.ok(askBox.textContent.indexOf('機種が空の行（2 行）に、まとめて入れる：') < askBox.textContent.indexOf('行 2：sw-m2'));   // 行の一覧の上
  a.ok(askBox.textContent.includes('選ぶと登録できる行（2 行）'));   // 機種を選べば登録できる行は「登録しない行」と数えない
  a.equal(askBox.textContent.includes('登録しない行'), false);
  a.deepEqual(askBox.querySelectorAll('.cp-ai-register-pick-name').map(node => node.textContent), ['機種', '機種']);
  a.ok(selects().every(select => select.disabled === true));   // 出てから 1 秒は動かせない
  bulkSelects()[0].value = 'cisco-ios';
  bulkSelects()[0].dispatch('change', { trusted: true });
  await h.settle();
  a.equal(bulkSelects()[0].value, '');   // 1 秒たつまでは、人が動かしても受けない（元に戻る）
  a.equal(answers().length, 0);
  h.advance(1000);
  a.ok(selects().every(select => select.disabled === false));
  result.shown = true;

  // ---- 答えの形：作られたイベントは受けない・「選ばない」は送らない・選ぶと platform_all（行の番号なし・照合値なし）
  bulkSelects()[0].value = 'cisco-ios';
  bulkSelects()[0].dispatch('change');   // 作られたイベント：受けない
  await h.settle();
  a.equal(answers().length, 0);
  a.equal(bulkSelects()[0].value, '');
  bulkSelects()[0].value = '';
  bulkSelects()[0].dispatch('change', { trusted: true });   // 「選ばない」：何も送らない
  await h.settle();
  a.equal(answers().length, 0);
  answerResult = { ok: false, code: 'bad_answer', message: '受け付けられませんでした' };
  bulkSelects()[0].value = 'linux';
  bulkSelects()[0].dispatch('change', { trusted: true });
  await h.settle();
  a.equal(answers().length, 1);
  a.equal(lastAnswer(), JSON.stringify([PANE, 't1', { action: 'platform_all', platform: 'linux' }, null]));
  a.equal(bulkSelects()[0].value, '');   // 受け付けられなかった：問いは残っているので、表示を選ばない状態に戻す
  answerResult = { ok: true };
  bulkSelects()[0].value = 'cisco-ios';
  bulkSelects()[0].dispatch('change', { trusted: true });
  await h.settle();
  a.equal(answers().length, 2);
  a.equal(lastAnswer(), JSON.stringify([PANE, 't1', { action: 'platform_all', platform: 'cisco-ios' }, null]));
  result.answer = JSON.parse(lastAnswer());
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 't1', reason: 'answered' });

  // ---- 行ごとの選択は、今のまま残る（答えは action: platform と行の番号）
  h.receive(tableAsk('t2'));
  await h.settle();
  h.advance(1000);
  selects()[1].value = 'linux';
  selects()[1].dispatch('change', { trusted: true });
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 't2', { action: 'platform', row: 2, platform: 'linux' }, null]));
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 't2', reason: 'answered' });
  result.perRow = true;

  // ---- 欄が出ない：bulk_platform が無い・数が 0・登録しない行が無い
  h.receive(tableAsk('t3', { bulk_platform: undefined }));
  await h.settle();
  a.equal(bulkSelects().length, 0);
  a.equal(selects().length, 2);   // 行ごとの欄だけ
  a.equal(askBox.textContent.includes('まとめて入れる'), false);
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 't3', reason: 'answered' });
  h.receive(tableAsk('t4', { bulk_platform: { count: 0, label: '機種が空の行（0 行）に、まとめて入れる：' } }));
  await h.settle();
  a.equal(bulkSelects().length, 0);
  a.equal(askBox.textContent.includes('まとめて入れる'), false);
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 't4', reason: 'answered' });
  h.receive(tableAsk('t5', { not_imported: [] }));
  await h.settle();
  a.equal(bulkSelects().length, 0);   // 「登録しない行」の節が無いカードには出ない
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 't5', reason: 'answered' });
  result.hidden = true;

  // ---- 文字は HTML にならない
  h.receive(tableAsk('t6', { bulk_platform: { count: 2, label: EVIL }, not_imported: [blank(2, EVIL), blank(3, 'sw-m3')] }));
  await h.settle();
  a.ok(askBox.textContent.includes(EVIL));
  a.equal(askBox.querySelectorAll('img').length + askBox.querySelectorAll('script').length, 0);
  result.text = true;

  return result;
};
