'use strict';
// REQ-76：キャラクターがオフ（既定。値が無いときもオフ）のときの画面（dom_harness.js が動かす。窓は開かない）。
// 絵の要素がどれも見えず、起動の絵も出ない。見出しは「AI アシスタント：sw1」。AI の欄のどの状態でも、場所を空けない（箱は hidden のまま）。
// 保存の結果（オン）でその場に出て、オフに戻すとその場で消える。

const { installApi, DISPLAY, EXTRA } = require('./common');

const STAGES = [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' }, { value: 'auto', label: '自動', description: '' }];
const SAFETY = [{ setting: 'safety.approval_stage', value: 'semi_auto', file: 'semi_auto', pending: false },
  { setting: 'safety.host_key_auto_accept', value: false, file: false, pending: false }];

module.exports = async h => {
  const a = h.assert;
  const out = {};
  let gen = 0;
  let displayNow = DISPLAY;   // character の値が無い（古い Python と同じ）。オフとして扱う
  const calls = installApi(h, {
    app_info: async () => ({ ok: true, display: displayNow, comfort_extra: EXTRA, can_connect: true,
      manual_edit_count: 0, audit_problem: '', detection_error: '' }),
    settings_view: async () => ({ ok: true, display: displayNow, comfort_extra: EXTRA, stages: STAGES, safety: SAFETY, manual_edits: [], audit_problem: '', detection_error: '' }),
    comfort_save: async values => { displayNow = { ...displayNow, ...values, font_stack: 'monospace', default_fonts: ['Menlo'] }; return { ok: true, display: displayNow }; },
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1', choices: [{ id: 'default', name: '偽の LLM' }], rag_cases: [] }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
  });
  const visible = el => { for (let n = el; n && n.tagName !== '#DOCUMENT'; n = n.parentNode) if (n.hidden) return false; return true; };
  const shownPictures = () => h.all('.pilot-character, #ai-title-face, #ai-character, #cp-splash').filter(visible);
  const started = () => h.receive({ type: 'ai_started', gen, device: 'sw1', ask: '依頼', profile: '偽の LLM', destination: 'sw1', task_id: 'T1', notices: [], warnings: [], targets: [], targets_text: '' });

  await h.ready();
  a.equal(h.el('cp-splash').hidden, true);   // 起動の絵は出ない
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(h.el('ai-title').textContent, 'AI アシスタント');
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  a.equal(h.el('ai-title').textContent, 'AI アシスタント：sw1');
  a.deepEqual(shownPictures().map(el => el.id), []);
  out.off = true;

  // ---- 状態が変わっても、絵は出ない（調査中・質問の待ち・終わった）
  started();
  await h.settle();
  a.deepEqual(shownPictures().map(el => el.id), []);
  h.receive({ type: 'ai_ask', gen, id: 'q1', kind: 'ai_question', title: 'AI からの質問', phase: 'before', number: 1,
    questions: [{ text: 'どちらを調べますか？', choices: ['A', 'B'], recommended: null }], other_label: 'その他', recommended_mark: '（おすすめ）' });
  await h.settle();
  a.deepEqual(shownPictures().map(el => el.id), []);
  h.receive({ type: 'ai_finished', gen, outcome: { exit_code: 0, end_kind: 'completed', end_text: '', stop_text: '', detail: '', task_id: 'T1', report: null, steps: [], notices: [] }, attention: '', report_text: '' });
  await h.settle();
  a.deepEqual(shownPictures().map(el => el.id), []);
  a.equal(h.el('ai-character').hidden, true);
  out.states = true;

  // ---- 設定のチェック：既定はオフ・札の文字の名前は無ければ名前なし
  h.fire('settings-open', 'click');
  await h.settle();
  a.equal(h.el('display-character').checked, false);
  a.equal(h.el('display-character-label').textContent, 'キャラクターを表示する');

  // ---- オンにして保存すると、その場に出る（開き直さない・起動の絵は出ない）
  displayNow = { ...displayNow, character_name: 'ルディ' };
  h.el('display-character').checked = true;
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(calls.filter(call => call[0] === 'comfort_save').slice(-1)[0][1].character, true);
  a.equal(h.el('ai-title').textContent, 'ルディで調査：sw1');
  a.equal(h.el('ai-title-face').hidden, false);
  a.equal(h.el('ai-character').hidden, false);
  a.equal(h.el('cp-splash').hidden, true);
  out.on = true;

  // ---- オフに戻すと、その場で消える
  h.el('display-character').checked = false;
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(h.el('ai-title').textContent, 'AI アシスタント：sw1');
  a.deepEqual(shownPictures().map(el => el.id), []);
  out.backOff = true;
  return out;
};
