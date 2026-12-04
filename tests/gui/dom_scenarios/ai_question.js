'use strict';
// AI の質問のカード（REQ-73。ADR-0038）の画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 問い・選択肢に HTML を入れても文字として出る・おすすめの印があり既定では何も選ばれていない・全部に答えるまで［答える］が押せない・
// 出てから 1 秒は押せない・人が実際に押した／打ったときだけ受ける・フォーカスを置かない・畳んだ欄とタブに印が出る・描き直しても選んだものと文字が残る・
// 進み具合に「AI が質問しました」「答え：…」が残る・答えは ID と、問いごとの選んだもの（番号か文字）の並びで返る（照合値は付けない）。

const { installApi, called, tabLabels } = require('./common');

const HTML_TEXT = '<img src=x onerror="alert(1)"> どちらを調べますか？';
const HTML_CHOICE = '<b>Gi1/0/3</b><script>alert(2)</script>';

module.exports = async h => {
  const a = h.assert;
  let gen = 0;
  let answerResult = { ok: true };
  const aiQuestion = (id, extra = {}) => ({
    type: 'ai_ask', gen, id, kind: 'ai_question', title: 'AI からの質問', phase: 'before', number: 1,
    questions: [
      { text: HTML_TEXT, choices: [HTML_CHOICE, 'Gi1/0/12'], recommended: 2 },
      { text: '範囲は？', choices: ['この機器だけ', '全部'], recommended: null },
    ],
    other_label: 'その他（自由に書く）', recommended_mark: '（おすすめ）', ...extra
  });
  const calls = installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    ai_answer: async () => answerResult,
    ai_stop: async () => ({ ok: true }),
    ai_manual: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_record_close: async () => ({ ok: true }),
    ai_report_export: async () => ({ ok: true, saved: true, file: 'T1.txt' }),
  });
  const pane = h.el('ai-pane');
  const askBox = h.el('ai-ask-box');
  const buttons = () => askBox.querySelectorAll('button');
  const inputs = () => askBox.querySelectorAll('input');
  const submit = () => buttons().find(button => button.textContent === '答える');
  const choice = label => buttons().find(button => button.textContent.startsWith(label));
  const result = {};

  await h.ready();
  h.fire('new-tab', 'click');
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  h.fire('ai-toggle', 'click');
  await h.settle();
  h.receive({ type: 'ai_started', gen, device: 'sw1', ask: '依頼', profile: '偽の LLM', destination: 'sw1（192.0.2.1:22）', task_id: 'T1', notices: [], warnings: [] });

  // ---- 問いのカード：HTML を入れても文字として出る（要素ができない）
  h.receive(aiQuestion('a1'));
  await h.settle();
  const card = askBox.children[0];
  a.equal(askBox.children.length, 1);
  a.equal(askBox.querySelectorAll('img').length, 0);
  a.equal(askBox.querySelectorAll('b').length, 0);
  a.equal(askBox.querySelectorAll('script').length, 0);
  a.ok(askBox.textContent.includes(HTML_TEXT));   // 文字のまま
  a.ok(askBox.textContent.includes(HTML_CHOICE));
  a.ok(askBox.textContent.includes('AI からの質問') && askBox.textContent.includes('調べる前の質問です（1回目）'));
  result.htmlAsText = true;

  // ---- おすすめの印・「その他」のボタン・既定では何も選ばれていない
  a.ok(choice('Gi1/0/12') !== undefined && choice('Gi1/0/12').textContent === 'Gi1/0/12（おすすめ）');
  a.equal(buttons().filter(button => button.textContent === 'その他（自由に書く）').length, 2);   // 問いごとに1つ
  a.ok(buttons().every(button => button.getAttribute('aria-pressed') !== 'true'));   // おすすめも、選ばれていない
  a.ok(inputs().every(input => input.hidden === true));   // 「その他」を選ぶまで、書く欄は出ない
  a.equal(called(calls, 'ai_answer').length, 0);
  result.recommended = true;

  // ---- 出てから 1 秒は、全部のボタンが押せない形・押しても受けない。フォーカスは置かない
  a.ok(buttons().every(button => button.disabled === true));
  a.ok(buttons().every(button => button.focused !== true && button.getAttribute('autofocus') === null));
  choice('Gi1/0/12').humanClick();   // 人が押しても、1 秒たつまでは選ばれない（見た目だけに頼らない）
  await h.settle();
  a.ok(buttons().every(button => button.getAttribute('aria-pressed') !== 'true'));
  h.advance(999);
  a.ok(buttons().every(button => button.disabled === true));
  h.advance(1);
  a.ok(choice('Gi1/0/12').disabled === false && choice('この機器だけ').disabled === false);
  a.equal(submit().disabled, true);   // 全部に答えるまで［答える］は押せない
  a.ok(buttons().every(button => button.focused !== true));
  result.delay = true;

  // ---- 作られたクリックでは選ばれない。人が押したときだけ選ばれる
  choice('Gi1/0/12').click();
  await h.settle();
  a.ok(buttons().every(button => button.getAttribute('aria-pressed') !== 'true'));
  choice('Gi1/0/12').humanClick();
  a.equal(choice('Gi1/0/12').getAttribute('aria-pressed'), 'true');
  a.equal(submit().disabled, true);   // 2つ目の問いが未回答
  const other = buttons().filter(button => button.textContent === 'その他（自由に書く）')[1];
  other.click();   // 作られたクリック：効かない
  a.equal(other.getAttribute('aria-pressed'), 'false');
  other.humanClick();
  a.equal(other.getAttribute('aria-pressed'), 'true');
  const field = inputs()[1];
  a.equal(field.hidden, false);   // 「その他」を選ぶと、書く欄が出る
  a.equal(submit().disabled, true);   // 文が空のうちは答えにならない
  a.equal(inputs()[0].hidden, true);
  field.value = '昨日の分だけ';
  field.dispatch('input');   // 作られたイベント：受けない（元に戻る）
  a.equal(field.value, '');
  a.equal(submit().disabled, true);
  field.value = '   ';
  field.dispatch('input', { trusted: true });   // 空白だけは答えにならない
  a.equal(submit().disabled, true);
  field.value = '昨日の分だけ';
  field.dispatch('input', { trusted: true });
  a.equal(submit().disabled, false);
  a.ok(buttons().every(button => button.focused !== true) && field.focused !== true);   // 自分では入力の位置を動かさない
  result.gated = true;

  // ---- 描き直しても、選んだものと書いた文字が消えない（カードの部品は問いに持たせて使い回す）
  h.receive({ type: 'ai_progress', gen, section: 'progress', kind: 'ai_question', state: 'asked', phase: 'before', number: 1,
    questions: [HTML_TEXT], answers: [], text: `AI が質問しました：${HTML_TEXT}` });
  h.receive({ type: 'ai_progress', gen, section: 'state', stage: 'semi_auto', stage_label: '半自動', unit: '1手ごと', must_off: [], profile: '偽の LLM',
    destination: 'sw1', calls: 1, rounds: 0, max_rounds: 15, cost_yen: 0, unpriced_calls: 0, cost_text: '約 0.00 円', usage_text: '' });
  await h.settle();
  a.ok(askBox.children[0] === card);   // 同じ部品のまま
  a.equal(choice('Gi1/0/12').getAttribute('aria-pressed'), 'true');
  a.equal(inputs()[1].value, '昨日の分だけ');
  a.equal(submit().disabled, false);
  const steps = h.all('#ai-steps li').map(li => li.textContent);
  a.ok(steps.some(text => text.includes('AI が質問しました：')));   // 進み具合に残る
  result.keeps = true;

  // ---- 畳んでいても、欄の端とタブに印が出る。開き直すと 1 秒は押せない・選んだものは残る
  h.fire('ai-close', 'click');
  a.equal(h.el('ai-toggle-mark').hidden, false);
  a.equal(h.el('ai-edge-mark').hidden, false);
  a.ok(h.el('ai-edge').className.includes('cp-ai-edge--attention'));
  a.ok(h.el('tabs').children.some(item => item.className.includes('cp-tab--ai-attention')));
  h.advance(5000);
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(h.el('ai-toggle-mark').hidden, true);
  a.ok(buttons().every(button => button.disabled === true));   // 見えたところから数え直す
  a.equal(choice('Gi1/0/12').getAttribute('aria-pressed'), 'true');   // 選んだものは残る
  a.equal(inputs()[1].value, '昨日の分だけ');
  submit().humanClick();   // 1 秒たつ前は、答えにならない
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, 0);
  h.advance(1000);
  a.equal(submit().disabled, false);
  result.attention = true;

  // ---- ［答える］：作られたクリックでは送らない。人が押したときだけ、ID と選んだものの並びを返す（照合値は付けない）
  submit().click();
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, 0);
  answerResult = { ok: false, code: 'too_soon', message: 'ダイアログ表示から1秒間は操作できません。もう一度押してください' };
  submit().humanClick();
  await h.settle();
  const first = called(calls, 'ai_answer');
  a.equal(first.length, 1);
  a.deepEqual(JSON.parse(JSON.stringify(first[0].slice(1))), [gen, 'a1', [{ choice: 2 }, { other: '昨日の分だけ' }], null]);
  a.ok(h.el('ai-message').textContent.includes('1秒間は操作できません'));
  a.equal(askBox.children.length, 1);   // 問いは残り、選んだものも消えない
  a.equal(choice('Gi1/0/12').getAttribute('aria-pressed'), 'true');
  answerResult = { ok: true };
  submit().humanClick();
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, 2);
  a.equal(askBox.children.length, 0);   // 答えたら問いは消える
  result.answered = true;

  // ---- 答えの後の進み具合：答え・答えられる人がいない
  h.receive({ type: 'ai_progress', gen, section: 'progress', kind: 'ai_question', state: 'answered', phase: 'before', number: 1, questions: ['q'], answers: ['Gi1/0/12', '（その他）昨日の分だけ'], text: '答え：Gi1/0/12 / （その他）昨日の分だけ' });
  await h.settle();
  a.ok(h.all('#ai-steps li').map(li => li.textContent).some(text => text.includes('答え：Gi1/0/12 / （その他）昨日の分だけ')));
  result.progress = true;

  // ---- 中止・取り消しで問いは消える。次の質問は新しいカード（前の選択は持ち越さない）
  h.receive(aiQuestion('a2', { questions: [{ text: '次の問い', choices: ['A', 'B'], recommended: 1 }] }));
  await h.settle();
  a.ok(askBox.children[0] !== card && buttons().every(button => button.getAttribute('aria-pressed') !== 'true'));
  a.equal(choice('A').textContent, 'A（おすすめ）');
  h.receive({ type: 'ai_ask_close', gen, id: 'a2', reason: 'cancelled' });
  await h.settle();
  a.equal(askBox.children.length, 0);
  result.closed = true;

  return result;
};
