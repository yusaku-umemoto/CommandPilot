'use strict';
// REQ-79：AI の欄の「ほかの機器へは、今の機器から乗り込む」のチェックの画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 既定はオフ・タブごとに持つ（ほかのタブへ移っても混ざらない）・タブの間だけ覚える（そのタブへ戻ると前の値）・動いている間は押せない・
// 始めると ai_start の最後の引数に、チェックの値（オンなら真、オフなら偽）が入る。

const { installApi, called, tabLabels } = require('./common');

const FINISHED = gen => ({
  type: 'ai_finished', gen, outcome: { exit_code: 0, end_kind: 'done', end_text: '', stop_text: '', detail: '', task_id: 'T1', report: null, steps: [], notices: [] },
  attention: '', report_text: ''
});

module.exports = async h => {
  const a = h.assert;
  const out = {};
  let gen = 0;
  const calls = installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }], rag_cases: [] }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    ai_stop: async () => ({ ok: true }),
    ai_manual: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
  });
  const typeDraft = text => { h.el('ai-ask').value = text; h.fire('ai-ask', 'input'); };
  const connectDevice = async () => {
    h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
    await h.settle();
  };
  const startArgs = () => called(calls, 'ai_start').map(call => call.slice(1));
  await h.ready();

  // ---- 機器につなぎ、AI の欄を開く。チェックは見えていて、既定はオフ
  h.fire('ai-toggle', 'click');
  await h.settle();
  await connectDevice();   // タブ1（gen 1）
  a.equal(h.el('ai-hop-route').hidden, false);
  a.equal(h.el('ai-hop-route-use').checked, false);
  a.equal(h.el('ai-hop-route-use').disabled, false);
  a.match(h.el('ai-hop-route').textContent, /ほかの機器へは、今の機器から乗り込む/);
  out.default = h.el('ai-hop-route-use').checked === false;

  // ---- タブ1で入れる。タブ2（新しいタブ）は、まだオフのまま（タブごとに持つ）
  h.el('ai-hop-route-use').checked = true;
  h.fire('ai-hop-route-use', 'change');
  h.fire('new-tab', 'click');
  await connectDevice();   // タブ2（gen 2）
  a.equal(h.el('ai-hop-route-use').checked, false);
  typeDraft('Ubuntu へ SSH して調べて');
  h.fire('ai-start', 'click');
  await h.settle();
  a.deepEqual(startArgs()[0], [2, 'Ubuntu へ SSH して調べて', 'default', null, false, true, false]);   // タブ2：偽
  h.receive({ type: 'ai_started', gen: 2, device: 'sw1', ask: 'x', profile: '偽の LLM', destination: 'sw1', task_id: 'T1', notices: [], warnings: [], targets: [], targets_text: '' });
  await h.settle();
  a.equal(h.el('ai-hop-route-use').disabled, true);   // 動いている間は押せない
  h.receive(FINISHED(2));
  await h.settle();
  a.equal(h.el('ai-hop-route-use').disabled, false);
  out.perTab = true;

  // ---- タブ1へ戻ると、前の値が残っている（タブの間だけ覚える）。始めると、真が ai_start に渡る
  tabLabels(h)[0].click();
  await h.settle();
  a.equal(h.el('ai-hop-route-use').checked, true);
  typeDraft('Ubuntu へ SSH して調べて');
  h.fire('ai-start', 'click');
  await h.settle();
  a.deepEqual(startArgs()[1], [1, 'Ubuntu へ SSH して調べて', 'default', null, false, true, true]);   // タブ1：真
  out.passed = true;
  h.receive({ type: 'ai_started', gen: 1, device: 'sw1', ask: 'x', profile: '偽の LLM', destination: 'sw1', task_id: 'T2', notices: [], warnings: [], targets: [], targets_text: '' });
  await h.settle();
  a.equal(h.el('ai-hop-route-use').disabled, true);
  out.locked = true;
  h.receive(FINISHED(1));
  await h.settle();

  // ---- 外すと偽に戻る
  h.el('ai-hop-route-use').checked = false;
  h.fire('ai-hop-route-use', 'change');
  typeDraft('Ubuntu へ SSH して調べて');
  h.fire('ai-start', 'click');
  await h.settle();
  a.deepEqual(startArgs()[2].slice(-1), [false]);
  out.off = true;
  return out;
};
