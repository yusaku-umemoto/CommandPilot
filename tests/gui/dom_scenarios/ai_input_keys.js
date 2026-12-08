'use strict';
// AI の入力欄の操作（決定者 2026-12-08。dom_harness.js が動かす。窓は開かない。値はすべて架空）：
// Enter で送信・Shift+Enter と日本語の変換中の Enter は送らない・AI が動いている間は送信ボタンが中止ボタン（押すと ai_stop）・
// AI の質問の選択肢をダブルクリックすると答える（問いが1つのとき。人が実際に押した・出てから 1 秒の守りは［答える］と同じ）。

const { installApi, called } = require('./common');

module.exports = async h => {
  const a = h.assert;
  let gen = 0;
  const calls = installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    ai_answer: async () => ({ ok: true }),
    ai_stop: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
  });
  const ask = h.el('ai-ask');
  const send = h.el('ai-start');
  const askBox = h.el('ai-ask-box');
  const type = text => { ask.value = text; h.fire('ai-ask', 'input'); };
  const key = init => { const before = called(calls, 'ai_start').length; ask.dispatch('keydown', { key: 'Enter', ...init }); return before; };
  const result = {};

  await h.ready();
  h.fire('new-tab', 'click');
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  h.fire('ai-toggle', 'click');
  await h.settle();

  // ---- Shift+Enter・変換中の Enter は送らない。空では Enter でも送らない
  key({});
  await h.settle();
  a.equal(called(calls, 'ai_start').length, 0);
  type('時刻を調べて');
  key({ shiftKey: true });
  key({ isComposing: true });
  key({ keyCode: 229 });
  await h.settle();
  a.equal(called(calls, 'ai_start').length, 0);
  // ---- Enter で送る
  key({});
  await h.settle();
  a.equal(called(calls, 'ai_start').length, 1);
  result.enter = true;

  // ---- 動いている間：送信ボタンが中止ボタン。押すと ai_stop。Enter では何もしない
  h.receive({ type: 'ai_started', gen, device: 'sw1', ask: '時刻を調べて', profile: '偽の LLM', destination: 'sw1（192.0.2.1:22）', task_id: 'T1', notices: [], warnings: [] });
  await h.settle();
  a.equal(send.getAttribute('aria-label'), '中止');
  a.equal(send.disabled, false);
  a.equal(h.el('ai-start-stop-icon').hidden, false);
  a.equal(h.el('ai-start-send-icon').hidden, true);
  type('次の依頼');
  key({});
  await h.settle();
  a.equal(called(calls, 'ai_start').length, 1);
  a.equal(called(calls, 'ai_stop').length, 0);
  send.click();
  await h.settle();
  a.equal(called(calls, 'ai_stop').length, 1);
  a.equal(called(calls, 'ai_start').length, 1);
  result.stop = true;

  // ---- 質問の選択肢のダブルクリック：作ったイベント・1 秒の間は受けない。人が押すと、選んで答える
  h.receive({ type: 'ai_ask', gen, id: 'q1', kind: 'ai_question', title: 'AI からの質問', phase: 'before', number: 1,
    questions: [{ text: 'どちらを調べますか？', choices: ['Gi1/0/3', 'Gi1/0/12'], recommended: 2 }], other_label: 'その他（自由に書く）', recommended_mark: '（おすすめ）' });
  await h.settle();
  const choice = label => askBox.querySelectorAll('button').find(button => button.textContent.startsWith(label));
  choice('Gi1/0/12').dispatch('dblclick', { trusted: true });
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, 0);   // 出てから 1 秒は受けない
  h.advance(1000);
  await h.settle();
  choice('Gi1/0/12').dispatch('dblclick');
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, 0);   // 作ったイベントは受けない
  choice('Gi1/0/12').dispatch('dblclick', { trusted: true });
  await h.settle();
  const answers = called(calls, 'ai_answer');
  a.equal(answers.length, 1);
  a.deepEqual(JSON.parse(JSON.stringify(answers[0].slice(1))), [gen, 'q1', [{ choice: 2 }], null]);
  result.doubleClick = true;

  // ---- 問いが2つ：ダブルクリックは選ぶだけ（ほかの問いが残っている間は答えない）
  h.receive({ type: 'ai_ask', gen, id: 'q2', kind: 'ai_question', title: 'AI からの質問', phase: 'before', number: 2,
    questions: [{ text: '問いA', choices: ['A1', 'A2'], recommended: null }, { text: '問いB', choices: ['B1', 'B2'], recommended: null }],
    other_label: 'その他（自由に書く）', recommended_mark: '（おすすめ）' });
  await h.settle();
  h.advance(1000);
  await h.settle();
  choice('A2').dispatch('dblclick', { trusted: true });
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, 1);
  a.equal(choice('A2').getAttribute('aria-pressed'), 'true');
  result.twoQuestions = true;
  return result;
};
