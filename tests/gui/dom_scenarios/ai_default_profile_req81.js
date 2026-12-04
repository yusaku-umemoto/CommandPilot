'use strict';
// REQ-81 件32：AI の欄の「使用する LLM プロファイル」は、最初から選ばれている（空のままにしない）。
// 既定のプロファイルがその機器のフォルダで使えればそれ（Python が default_id で返す）、使えなければ使えるものの先頭。
// 人がタブで選び直したら、そのタブの間はそれを使う（読み直しても替えない）。値はすべて架空。

const { installApi, called } = require('./common');

module.exports = async h => {
  const a = h.assert;
  const NAMES = { p1: '速いほう', p2: '既定のもの', p3: '3つ目' };
  const choices = ids => ids.map(id => ({ id, name: NAMES[id] }));
  let options = { choices: choices(['p1', 'p2']), default_id: 'p2' };
  const calls = installApi(h, {
    connect: async () => ({ ok: true, generation: 1, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: 'T1', log_state: 'recording' }),
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', ...options }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '既定のもの' }),
  });
  await h.ready();
  const out = {};
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  const reopen = async () => {   // 欄を畳んで開き直すと、使える LLM プロファイルを読み直す
    h.fire('ai-toggle', 'click');
    await h.settle();
    h.fire('ai-toggle', 'click');
    await h.settle();
  };

  // 2つ以上使えて、既定のプロファイルがそのフォルダで使える：先頭（p1）ではなく、既定（p2）が最初から選ばれている
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(h.el('ai-profile-field').hidden, false);
  a.equal(h.el('ai-profile').value, 'p2');
  a.deepEqual(h.el('ai-profile').options.map(o => o.value), ['p1', 'p2']);
  out.defaultChosen = h.el('ai-profile').value;

  // 人が選び直したら、そのタブの間はそれを使う（読み直しても替えない）
  h.el('ai-profile').value = 'p1';
  h.fire('ai-profile', 'change');
  await reopen();
  a.equal(h.el('ai-profile').value, 'p1');
  out.userChoiceKept = true;

  // 選んでいたものが使えなくなったら、既定（default_id）を選ぶ
  options = { choices: choices(['p2', 'p3']), default_id: 'p3' };
  await reopen();
  a.equal(h.el('ai-profile').value, 'p3');
  out.fellBackToDefault = true;

  // 既定のプロファイルがそのフォルダで使えないとき（default_id が使えるものの先頭）：先頭が選ばれる。空のままにしない
  h.el('ai-profile').value = 'p2';
  h.fire('ai-profile', 'change');
  options = { choices: choices(['p3', 'p1']), default_id: 'p3' };   // Python は、使えるものの先頭を default_id にして返す
  await reopen();
  a.equal(h.el('ai-profile').value, 'p3');
  options = { choices: choices(['p1', 'p3']) };   // default_id が無い古い返事でも、先頭を選ぶ（空にしない）
  h.el('ai-profile').value = 'p1';
  h.fire('ai-profile', 'change');
  options = { choices: choices(['p3', 'p2']) };
  await reopen();
  a.equal(h.el('ai-profile').value, 'p3');
  out.firstWhenNoDefault = true;

  // 1つだけのとき：その1つが選ばれ、選ぶ欄は出さない
  options = { choices: choices(['p2']), default_id: 'p2' };
  await reopen();
  a.equal(h.el('ai-profile-field').hidden, true);
  a.equal(h.el('ai-profile').value, 'p2');
  a.ok(called(calls, 'ai_options').length >= 5);
  out.single = true;
  return out;
};
