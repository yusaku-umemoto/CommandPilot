'use strict';
// REQ-105：AI の一括登録で、貼り付けた一覧があるとき、吹き出しには入力欄に書いた文が全部そのまま出る（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 確かめること：
//  - 接続していないタブ：入力欄の文（複数行・タブ・全角の空白・U+202E を含む）を送り、行の数つきの「依頼が始まった」知らせが届くと、吹き出しの文が入力欄の文と同じになる
//    （改行・タブ・全角の空白は残る。U+202E だけは \u202e の文字に見える。CRLF は LF）。「貼り付けた一覧：N 行」は出ない。文字は textContent（HTML にならない）
//  - 次の依頼を始めると、前の依頼の吹き出し（会話の上に積んだもの）にも全文が残る
//  - 行の数が無い知らせ（元に戻すなど）や、送った文が残っていない知らせでは、本体が送る依頼の文が出る
//  - つないでいるタブ（ai_start）でも同じ。送れなかったときは、送った文を覚えたままにしない

const { installApi, called } = require('./common');

const EVIL = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
const ASK = 'この一覧の機器を登録して';
const LIST_TEXT = `${ASK}\r\nsw01\t192.0.2.21\nｓｗ０２　198.51.100.22\n${EVIL}\u202e 203.0.113.23\n\n最後の行`;
const SHOWN = `${ASK}\nsw01\t192.0.2.21\nｓｗ０２　198.51.100.22\n${EVIL}\\u202e 203.0.113.23\n\n最後の行`;

module.exports = async h => {
  const a = h.assert;
  const result = {};
  let pane = 70;
  let gen = 0;
  let startResult = { ok: true, app: true, task_id: 'T1', profile: '偽の LLM' };
  const calls = installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_app_options: async paneId => ({ ok: true, pane: paneId === 0 ? (pane += 1) : paneId, choices: [{ id: 'default', name: '偽の LLM', destination: 'api.example.test' }], default_id: 'default', destination: 'api.example.test' }),
    ai_app_start: async () => startResult,
    ai_app_forget: async () => ({ ok: true, forgot: true }),
    ai_attach_options: async () => ({ ok: true, message: '', attachments: [] }),
    ai_start: async () => startResult,
    ai_answer: async () => ({ ok: true }),
    ai_stop: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_conversations: async () => ({ ok: true, items: [] }),
  });
  const ask = h.el('ai-ask');
  const bubble = h.el('ai-user-bubble');
  const typeDraft = text => { ask.value = text; h.fire('ai-ask', 'input'); };
  const started = (target, extra = {}) => ({ type: 'ai_app_started', gen: target, ask: ASK, profile: '偽の LLM', destination: 'api.example.test', task_id: 'T1', ...extra });
  const lastPane = () => called(calls, 'ai_app_start').at(-1)[1];
  const bubbles = () => h.el('ai-turns').querySelectorAll('.pilot-bubble--me');

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();

  // ---- 接続していないタブ：入力欄の文が全部そのまま出る
  typeDraft(LIST_TEXT);
  h.fire('ai-start', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_app_start').length, 1);
  a.equal(called(calls, 'ai_app_start')[0][2], LIST_TEXT);   // 本体へ送るのは入力欄の文（吹き出しの文字の直しは、送るものには効かない）
  h.receive(started(lastPane(), { pasted_lines: 4 }));
  await h.settle();
  a.equal(bubble.hidden, false);
  a.equal(bubble.textContent, SHOWN);
  a.ok(!bubble.textContent.includes('貼り付けた一覧'));
  a.equal(bubble.querySelectorAll('img').length + bubble.querySelectorAll('script').length, 0);   // 文字のまま（HTML にならない）
  result.whole = true;
  result.keepsLayout = bubble.textContent.includes('\t') && bubble.textContent.includes('　') && !bubble.textContent.includes('\r') && !bubble.textContent.includes('\u202e');

  // ---- 次の依頼：前の依頼の吹き出しにも全文が残る
  h.receive({ type: 'ai_app_finished', gen: lastPane(), stopped: false, task_id: 'T1' });
  await h.settle();
  typeDraft('次の頼み');
  h.fire('ai-start', 'click');
  await h.settle();
  h.receive(started(lastPane(), { ask: '本体の次の文', task_id: 'T2' }));
  await h.settle();
  a.equal(bubbles().length, 1);
  a.equal(bubbles()[0].textContent, SHOWN);
  a.equal(bubble.textContent, '本体の次の文');   // 行の数が無い知らせ：送った文（次の頼み）が残っていても、本体が送る依頼の文
  result.stacked = true;

  // ---- 送った文が残っていない知らせ（行の数だけがある）は、本体の依頼の文
  h.receive(started(lastPane(), { ask: '本体の文', task_id: 'T3', pasted_lines: 3 }));   // 送った文は、前の知らせで使って空に戻っている
  await h.settle();
  a.equal(bubble.textContent, '本体の文');
  result.noSentText = true;

  // ---- 送れなかったときは、送った文を覚えたままにしない
  h.receive({ type: 'ai_app_finished', gen: lastPane(), stopped: false, task_id: 'T3' });
  await h.settle();
  startResult = { ok: false, code: 'error', message: '始められません' };
  typeDraft('送れない文');
  h.fire('ai-start', 'click');
  await h.settle();
  startResult = { ok: true, app: true, task_id: 'T4', profile: '偽の LLM' };
  h.receive(started(lastPane(), { ask: '本体の文2', task_id: 'T4', pasted_lines: 2 }));
  await h.settle();
  a.equal(bubble.textContent, '本体の文2');
  result.failedStart = true;
  h.receive({ type: 'ai_app_finished', gen: lastPane(), stopped: false, task_id: 'T4' });
  await h.settle();

  // ---- つないでいるタブ（ai_start）でも同じ
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  typeDraft(LIST_TEXT);
  h.fire('ai-start', 'click');
  await h.settle(10);
  a.equal(called(calls, 'ai_start').length, 1);
  a.equal(called(calls, 'ai_start')[0][2], LIST_TEXT);
  h.receive(started(called(calls, 'ai_start')[0][1], { task_id: 'T5', pasted_lines: 4 }));
  await h.settle();
  a.equal(bubble.textContent, SHOWN);
  a.ok(!bubble.textContent.includes('貼り付けた一覧'));
  result.connected = true;

  return result;
};
