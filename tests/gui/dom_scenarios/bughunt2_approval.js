'use strict';
// バグ調査（2026-12-09）の直しの画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 確かめること：
//  - 承認の窓を描いた後（requestAnimationFrame を2回待った後）に、その問いの ID を付けて ai_drawn を呼ぶ。呼ぶ前・返事が来る前は押せない。
//    1 秒は返事が来た時刻から数える。欄が隠れている間は合図を出さず、開いたときに出す。合図が届かなければ押せないまま（開き直すと出し直す）。
//    答えが not_drawn で断られたら、合図を出し直す。
//  - 機器の編集の確認の表（edit_table）：チェック・移す先の選び直しが断られたら、カードが出たときの選択に戻す。

const { installApi, called } = require('./common');

const approval = (gen, id) => ({
  type: 'ai_ask', gen, id, kind: 'approval', title: '承認が必要です', device: 'sw1', hostname: 'sw1.example', stage_label: '半自動', unit: 'ステップごと', unit_note: '',
  commands: ['systemctl restart nginx'], send_texts: ['systemctl restart nginx'], send_views: [], reply_to: null, reply: null,
  lines: [{ label: '変更', marks: [], opaque: false, danger_words: [], llm_judgment: '', reasons: ['変更のため'], decision: 'rule', decision_label: '規則', plain: '設定を変える（変更）',
    decision_text: '決まりで決めました', patterns: [] }],
  heavy_read: false, need_reasons: ['変更のため'], must_off: [], batch: false, binding_hash: `hash-${id}`,
  choices: [{ value: 'approve', label: '承認' }, { value: 'decline', label: '拒否' }]
});

const editRow = (index, title) => ({
  index, title, lines: [{ label: 'ホスト', before: '192.0.2.21', after: '192.0.2.77' }], details: [], note: '', error: '', mark: '', checked: true, selectable: true
});
const editAsk = (gen, id, extra = {}) => ({
  type: 'ai_ask', gen, id, kind: 'edit_table', op: 'edit_device', title: '機器の編集の確認', note: '', rows: [editRow(0, 'sw1'), editRow(1, 'sw2'), editRow(2, 'sw3')],
  exclusive: false, dests: [], dest_label: '', dest_chosen: null, problem: '', run_label: '3 台を変更', cancel_label: 'やめる', cancel_value: 'cancel',
  confirm_note: '', undo_note: '', whole_delete: false, notes: [], ...extra
});

const deferred = () => {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
};

module.exports = async h => {
  const a = h.assert;
  const result = {};
  let hold = null;   // 合図の返事を止めておく（返事が来るまで押せないことを見る）
  let drawnResult = { ok: true };
  let answerResult = { ok: true };
  const calls = installApi(h, {
    connect: async () => ({ ok: true, generation: 1, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: 'T1', log_state: 'recording' }),
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    ai_drawn: async () => (hold !== null ? hold.promise : drawnResult),
    ai_answer: async () => answerResult,
    ai_stop: async () => ({ ok: true }),
    ai_manual: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
  });
  const box = h.el('ai-ask-box');
  const button = text => box.querySelectorAll('button').find(b => b.textContent.startsWith(text));
  const drawnCalls = () => called(calls, 'ai_drawn').map(call => call.slice(1));
  const answers = () => called(calls, 'ai_answer');

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  h.el('ai-ask').value = 'nginx を見て';
  h.fire('ai-ask', 'input');
  h.fire('ai-start', 'click');
  await h.settle();
  h.receive({ type: 'ai_started', gen: 1, device: 'sw1', ask: '依頼', profile: '偽の LLM', destination: 'sw1', task_id: 'T1', notices: [], warnings: [], targets: [], targets_text: '' });
  await h.settle();

  // ---- 描いた後に合図を出す。返事が来るまでは押せない。1 秒は返事から数える
  hold = deferred();
  h.receive(approval(1, 'q1'));
  a.equal(drawnCalls().length, 0);   // 描く前（requestAnimationFrame の前）は、まだ出さない
  a.equal(button('承認').disabled, true);
  await h.settle();
  a.deepEqual(JSON.parse(JSON.stringify(drawnCalls())), [[1, 'q1']]);
  result.drawnAfterFrames = true;
  h.advance(5000);   // 知らせから 5 秒たっても、返事が来るまでは押せない
  a.equal(button('承認').disabled, true);
  button('承認').humanClick();
  await h.settle();
  a.equal(answers().length, 0);
  result.disabledUntilReply = true;
  const pending = hold;
  hold = null;
  pending.resolve({ ok: true });
  await h.settle();
  a.equal(button('承認').disabled, true);   // 返事の時刻から数える
  h.advance(999);
  a.equal(button('承認').disabled, true);
  button('承認').humanClick();
  await h.settle();
  a.equal(answers().length, 0);
  h.advance(1);
  a.equal(button('承認').disabled, false);
  answerResult = { ok: true };
  button('承認').humanClick();
  await h.settle();
  a.equal(answers().length, 1);
  a.equal(drawnCalls().length, 1);   // 合図は1回だけ
  h.receive({ type: 'ai_ask_close', gen: 1, id: 'q1', reason: 'answered' });
  await h.settle();
  result.countFromReply = true;

  // ---- 欄が隠れている間は合図を出さない。開いたら出す
  h.fire('ai-toggle', 'click');   // 欄を畳む
  await h.settle();
  h.receive(approval(1, 'q2'));
  await h.settle();
  h.advance(5000);
  await h.settle();
  a.equal(drawnCalls().length, 1);
  h.fire('ai-toggle', 'click');   // 開く
  await h.settle();
  a.deepEqual(JSON.parse(JSON.stringify(drawnCalls().at(-1))), [1, 'q2']);
  a.equal(button('承認').disabled, true);
  h.advance(1000);
  a.equal(button('承認').disabled, false);
  // 開き直したときは、合図をもう一度送らずに、画面の中だけで数え直す
  h.fire('ai-toggle', 'click');
  await h.settle();
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(drawnCalls().length, 2);
  a.equal(button('承認').disabled, true);
  h.advance(1000);
  a.equal(button('承認').disabled, false);
  h.receive({ type: 'ai_ask_close', gen: 1, id: 'q2', reason: 'answered' });
  await h.settle();
  result.noSignalWhileHidden = true;

  // ---- 合図が届かない：押せないまま・理由を出す・描き直しのたびには出し直さない・開き直すと出し直す
  drawnResult = { ok: false, code: 'error' };
  h.receive(approval(1, 'q3'));
  await h.settle();
  const failedCount = drawnCalls().length;
  a.deepEqual(JSON.parse(JSON.stringify(drawnCalls().at(-1))), [1, 'q3']);
  h.advance(5000);
  await h.settle();
  a.equal(button('承認').disabled, true);
  button('承認').humanClick();
  await h.settle();
  a.equal(answers().length, 1);
  a.ok(h.el('ai-message').textContent.includes('開き直してください'));
  h.receive({ type: 'ai_wait', gen: 1, remaining: 3 });   // 描き直しが起きても、出し直さない
  await h.settle();
  a.equal(drawnCalls().length, failedCount);
  drawnResult = { ok: true };
  h.fire('ai-toggle', 'click');
  await h.settle();
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(drawnCalls().length, failedCount + 1);
  h.advance(1000);
  a.equal(button('承認').disabled, false);
  result.failedSignalStaysDisabled = true;

  // ---- 答えが not_drawn で断られた：合図を出し直し、そこから数え直す
  answerResult = { ok: false, code: 'not_drawn', message: '確認の表示が終わっていないため、受け付けませんでした。表示されてから、もう一度押してください' };
  button('承認').humanClick();
  await h.settle();
  a.equal(answers().length, 2);
  a.equal(drawnCalls().length, failedCount + 2);
  a.deepEqual(JSON.parse(JSON.stringify(drawnCalls().at(-1))), [1, 'q3']);
  a.equal(button('承認').disabled, true);
  h.advance(1000);
  a.equal(button('承認').disabled, false);
  answerResult = { ok: true };
  button('承認').humanClick();
  await h.settle();
  a.equal(answers().length, 3);
  h.receive({ type: 'ai_ask_close', gen: 1, id: 'q3', reason: 'answered' });
  await h.settle();
  result.notDrawnResends = true;

  // ---- 編集の確認の表：チェックの選び直しが断られたら、カードが出たときの選択に戻す
  const boxes = () => box.querySelectorAll('input');
  h.receive(editAsk(1, 'e1'));
  await h.settle();
  h.advance(1000);
  a.deepEqual(boxes().map(item => item.checked), [true, true, true]);
  answerResult = { ok: false, code: 'too_soon', message: 'まだ受け付けられません' };
  boxes()[1].checked = false;
  boxes()[1].dispatch('change', { trusted: true });
  await h.settle();
  a.equal(JSON.stringify(answers().at(-1).slice(1)), JSON.stringify([1, 'e1', { action: 'select', rows: [0, 2], dest: null }, null]));
  a.deepEqual(boxes().map(item => item.checked), [true, true, true]);   // 断られた：元に戻る
  answerResult = { ok: true };
  button('3 台を変更').humanClick();   // 戻した選択で実行の答えが出る（断られた選択は入らない）
  await h.settle();
  a.equal(JSON.stringify(answers().at(-1).slice(1)), JSON.stringify([1, 'e1', { action: 'run', rows: [0, 1, 2], dest: null }, null]));
  h.receive({ type: 'ai_ask_close', gen: 1, id: 'e1', reason: 'answered' });
  await h.settle();
  result.editRevertOnRefusedSelect = true;

  // ---- 移す先の選び直しが断られたら、カードが出たときの移す先に戻す
  h.receive(editAsk(1, 'e2', { op: 'move_device', dests: ['東京', '大阪'], dest_label: '移す先', dest_chosen: 0 }));
  await h.settle();
  h.advance(1000);
  const select = box.querySelector('select');
  a.equal(select.value, '0');
  answerResult = { ok: false, code: 'error', message: '内部エラー' };
  select.value = '1';
  select.dispatch('change', { trusted: true });
  await h.settle();
  a.equal(JSON.stringify(answers().at(-1).slice(1)), JSON.stringify([1, 'e2', { action: 'select', rows: [0, 1, 2], dest: 1 }, null]));
  a.equal(select.value, '0');   // 断られた：元に戻る
  answerResult = { ok: true };
  button('3 台を変更').humanClick();
  await h.settle();
  a.equal(JSON.stringify(answers().at(-1).slice(1)), JSON.stringify([1, 'e2', { action: 'run', rows: [0, 1, 2], dest: 0 }, null]));
  result.editRevertOnRefusedDest = true;

  return result;
};
