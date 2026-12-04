'use strict';
// REQ-76：キャラクターがオンのときの画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 起動の絵が出て、押すと消える・キーでも消えるがキーは止めない・AI の欄の顔と見出し「<名前>で調査：sw1」・
// 場面：依頼の前は welcome、始めると progress、承認の待ちで confirm、レポートを作ると success（入るたびに動く絵を作り直す）、
// 失敗で warning・人の判断の待ちで warning・使えない理由があるとき warning・
// 保存の結果でその場に効き、オフに戻すとその場で全部消える。絵は全部飾り（alt が空・aria-hidden の箱の中・フォーカスを受けない）。

const { installApi, DISPLAY, EXTRA } = require('./common');

const STAGES = [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' }, { value: 'auto', label: '自動', description: '' }];
const SAFETY = [{ setting: 'safety.approval_stage', value: 'semi_auto', file: 'semi_auto', pending: false },
  { setting: 'safety.host_key_auto_accept', value: false, file: false, pending: false }];

const NAME = 'ルディ';
const ON = { ...DISPLAY, character: true, character_name: NAME };

const OUTCOME = kind => ({ exit_code: kind === 'completed' ? 0 : 1, end_kind: kind, end_text: kind, stop_text: '', detail: '', task_id: 'T1', report: null, steps: [], notices: [] });

module.exports = async h => {
  const a = h.assert;
  const out = {};
  let gen = 0;
  let displayNow = ON;
  const calls = installApi(h, {
    app_info: async () => ({ ok: true, display: displayNow, comfort_extra: EXTRA, can_connect: true,
      manual_edit_count: 0, audit_problem: '', detection_error: '' }),
    settings_view: async () => ({ ok: true, display: displayNow, comfort_extra: EXTRA, stages: STAGES, safety: SAFETY, manual_edits: [], audit_problem: '', detection_error: '' }),
    comfort_save: async values => { displayNow = { ...displayNow, ...values, font_stack: 'monospace', default_fonts: ['Menlo'] }; return { ok: true, display: displayNow }; },
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }], rag_cases: [] }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    ai_stop: async () => ({ ok: true }),
    ai_manual: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_answer: async () => ({ ok: true }),
  });
  // 見えている（自分も祖先も hidden でない）絵の要素
  const visible = el => { for (let n = el; n && n.tagName !== '#DOCUMENT'; n = n.parentNode) if (n.hidden) return false; return true; };
  const shownPictures = () => h.all('.pilot-character, #ai-title-face').filter(visible);
  const sceneNow = () => h.el('ai-character').children.filter(child => !child.hidden).map(child => child.dataset.scene);
  const started = (id = 'T1') => h.receive({ type: 'ai_started', gen, device: 'sw1', ask: '依頼', profile: '偽の LLM', destination: 'sw1', task_id: id, notices: [], warnings: [], targets: [], targets_text: '' });
  const question = id => ({ type: 'ai_ask', gen, id, kind: 'ai_question', title: 'AI からの質問', phase: 'before', number: 1,
    questions: [{ text: 'どちらを調べますか？', choices: ['A', 'B'], recommended: null }], other_label: 'その他', recommended_mark: '（おすすめ）' });

  // ---- 起動：最初の app_info がオンなら、起動の絵が出る。絵は飾り
  await h.ready();
  const splash = h.el('cp-splash');
  a.equal(splash.hidden, false);
  a.equal(h.el('cp-splash-img').getAttribute('alt'), '');
  a.equal(h.el('cp-splash-img').getAttribute('tabindex'), null);
  out.splashShown = true;

  // ---- 押すと消える
  splash.click();
  a.equal(splash.hidden, true);
  out.splashClick = true;

  // ---- 見出し・顔：AI の欄を開き、機器につなぐ。顔が出て、見出しは「<名前>で調査：sw1」
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(h.el('ai-title').textContent, `${NAME}で調査`);   // 機器が無いときは機器名なし
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  a.equal(h.el('ai-title').textContent, `${NAME}で調査：sw1`);
  a.equal(h.el('ai-title-face').hidden, false);
  a.equal(h.el('ai-title-face').getAttribute('alt'), '');
  out.title = true;

  // ---- 場面：依頼の前は welcome（1つだけ）
  a.equal(h.el('ai-character').hidden, false);
  a.equal(h.el('ai-character').getAttribute('aria-hidden'), 'true');
  a.deepEqual(sceneNow(), ['welcome']);
  out.welcome = true;

  // ---- 始めると progress（動く絵と止まった絵の組が箱の中にある）
  started();
  await h.settle();
  a.deepEqual(sceneNow(), ['progress']);
  const progress = h.el('ai-character').children.find(child => child.dataset.scene === 'progress');
  a.deepEqual(progress.children.map(child => child.className.includes('pilot-character--motion') ? 'motion' : 'still'), ['motion', 'still']);
  out.progress = true;

  // ---- 承認・質問の待ちで confirm。答えたら progress へ戻る
  h.receive(question('q1'));
  await h.settle();
  a.deepEqual(sceneNow(), ['confirm']);
  out.confirm = true;
  h.receive({ type: 'ai_ask_close', gen, id: 'q1' });
  await h.settle();
  a.deepEqual(sceneNow(), ['progress']);

  // ---- 人の判断の待ち（引き継ぎ）で warning
  h.receive({ type: 'ai_handover', gen, title: '人に操作を渡します', device: 'sw1', text: 'パスワードの入力を求められています', handover: 'password', command: '', detail: '', notes: [] });
  await h.settle();
  a.deepEqual(sceneNow(), ['warning']);
  out.handover = true;

  // ---- レポートを作ると success。入るたびに動く絵の要素を作り直す（最初から動かす）
  const successScene = () => h.el('ai-character').children.find(child => child.dataset.scene === 'success');
  const motionBefore = successScene().children[0];
  h.receive({ type: 'ai_finished', gen, outcome: OUTCOME('completed'), attention: '', report_text: '' });
  await h.settle();
  a.deepEqual(sceneNow(), ['success']);
  const motionFirst = successScene().children[0];
  a.notEqual(motionFirst, motionBefore);   // 場面に入ったので作り直した
  a.equal(motionFirst.id, 'ai-char-success-motion');
  a.equal(motionFirst.getAttribute('src'), 'character/success_motion.png');
  a.equal(motionFirst.getAttribute('alt'), '');
  a.equal(successScene().children.length, 2);   // 動く絵と止まった絵の組は崩れない
  a.equal(successScene().children[1].id, 'ai-char-success-still');
  h.receive({ type: 'ai_finished', gen, outcome: OUTCOME('completed'), attention: '', report_text: '' });   // 同じ場面のまま描き直しても、作り直さない
  await h.settle();
  a.equal(successScene().children[0], motionFirst);
  out.success = true;

  // ---- 始め直すと progress、ほかの終わり方（中止・上限・失敗など）は warning。もう一度 completed になると、また作り直す
  started('T2');
  await h.settle();
  a.deepEqual(sceneNow(), ['progress']);
  h.receive({ type: 'ai_finished', gen, outcome: OUTCOME('failed'), attention: '', report_text: '' });
  await h.settle();
  a.deepEqual(sceneNow(), ['warning']);
  out.failed = true;
  started('T3');
  h.receive({ type: 'ai_finished', gen, outcome: OUTCOME('completed'), attention: '', report_text: '' });
  await h.settle();
  a.deepEqual(sceneNow(), ['success']);
  a.notEqual(successScene().children[0], motionFirst);
  out.successAgain = true;

  // ---- 見える絵は、場面の1つ（と顔）だけ。絵は全部 alt が空・tabindex なし
  a.ok(shownPictures().length >= 2 && shownPictures().length <= 4);
  a.ok(h.all('.pilot-character, #ai-title-face').every(el => el.tagName !== 'IMG' || el.getAttribute('alt') === ''));
  a.ok(h.all('.pilot-character, #ai-title-face, #ai-character, #cp-splash').every(el => el.getAttribute('tabindex') === null));
  out.decorative = true;

  // ---- 保存の結果でその場に効く：名前が変われば見出しも変わる（名前は Python から届く値）
  h.fire('settings-open', 'click');
  await h.settle();
  a.equal(h.el('display-character').checked, true);
  a.equal(h.el('display-character-label').textContent, `キャラクター（${NAME}）を表示する`);
  displayNow = { ...displayNow, character_name: 'ミラ' };
  h.el('display-font-size').value = '16';   // 保存は、変えた欄があるときだけ動く（REQ-81 件23）。字の大きさを変えて、保存する
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(h.el('ai-title').textContent, 'ミラで調査：sw1');

  // ---- オフに戻して保存すると、その場で全部消える（見出しは「AI アシスタント：sw1」）
  h.el('display-character').checked = false;
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(calls.filter(call => call[0] === 'comfort_save').slice(-1)[0][1].character, false);
  a.equal(h.el('ai-title').textContent, 'AI アシスタント：sw1');
  a.equal(h.el('ai-title-face').hidden, true);
  a.equal(h.el('ai-character').hidden, true);
  a.deepEqual(sceneNow(), []);
  a.deepEqual(shownPictures().map(el => el.id), []);
  out.off = true;
  return out;
};
