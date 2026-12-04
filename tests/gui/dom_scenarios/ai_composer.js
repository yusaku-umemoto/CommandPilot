'use strict';
// 送信した依頼文を入力欄に残さない（dom_harness.js が動かす。窓は開かない。値はすべて架空）

const { installApi } = require('./common');

module.exports = async h => {
  const a = h.assert;
  let gen = 0;
  let answer = { ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' };
  let hold = null;
  installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: `d${gen}`, raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1', choices: [{ id: 'default', name: '偽の LLM' }], default_id: 'default' }),
    ai_start: async () => { if (hold !== null) await hold; return answer; },
    ai_unfinished: async () => ({ ok: true, items: [] }),
  });
  const ask = h.el('ai-ask');
  const send = h.el('ai-start');
  const type = text => { ask.value = text; h.fire('ai-ask', 'input'); };
  const device = name => h.all('.cp-device').find(el => el.dataset.name === name);

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();

  device('sw1').dispatch('dblclick');
  await h.settle();
  h.fire('new-tab', 'click');
  device('osaka1').dispatch('dblclick');
  await h.settle();
  const tabs = () => h.all('#tabs .pilot-tab');
  tabs()[0].click();
  await h.settle();

  // ---- 入力欄：空・空白だけでは送れない
  type('   ');
  a.equal(send.disabled, true);

  // ---- 断られた：文は残る
  type('時刻を調べて');
  a.equal(send.disabled, false);
  answer = { ok: false, code: 'x', message: '開始できません' };
  send.click();
  await h.settle();
  a.equal(ask.value, '時刻を調べて');
  a.equal(send.disabled, false);

  // ---- 別のタブの下書き
  tabs()[1].click();
  await h.settle();
  type('別タブの下書き');
  tabs()[0].click();
  await h.settle();
  a.equal(ask.value, '時刻を調べて');

  // ---- 受理を待つ間は残り、書き足した分は受理の後も残る
  answer = { ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' };
  let release;
  hold = new Promise(resolve => { release = resolve; });
  send.click();
  await h.settle();
  a.equal(ask.value, '時刻を調べて');
  type('時刻を調べて次の依頼');
  release();
  hold = null;
  await h.settle();
  a.equal(ask.value, '次の依頼');

  // ---- 受理された：空になり、押せない。別のタブの下書きはそのまま
  send.click();
  await h.settle();
  a.equal(ask.value, '');
  a.equal(send.disabled, true);
  tabs()[1].click();
  await h.settle();
  a.equal(ask.value, '別タブの下書き');
  tabs()[0].click();
  await h.settle();
  a.equal(ask.value, '');
  return { ok: true };
};
