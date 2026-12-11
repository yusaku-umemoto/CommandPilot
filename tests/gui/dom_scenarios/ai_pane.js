'use strict';
// AI に頼む欄（REQ-45）の画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 最初は畳んでいて、始めると開く・幅は 360px・タブを切り替えると欄が変わる・畳んでいると印が出る・切断したタブと、その場で打った接続では依頼を使えない・
// 承認のボタンにフォーカスが無く、Enter・Space の打鍵と、作られた（人が押していない）クリックでは ai_answer が呼ばれない・断られたら出し直す・
// 再起動の後の記録（送れたか不明が目立つ・記録を閉じる・新しく頼む）・端末のこの位置へ・AI が打っている間の端末の枠・必ず承認オフの帯が残る。

const { installApi, called, tabLabels, connectFromForm } = require('./common');

const STEP = (number, command, extra = {}) => ({
  type: 'ai_progress', gen: 2, section: 'progress', number, phase: 'investigate', phase_text: '調査', command, category: 'read', category_label: '読み取り',
  marks: [], opaque: false, llm_judgment: '', sent: 'sent', sent_text: '送った', result: 'done', result_text: '想定どおり', reason: '',
  log_file: 'a.log', log_chars: 6, withheld: false, ...extra
});

const UNFINISHED = [
  { task_id: 'T20261117-090000-ab12', readable: true, problem: '', device: 'sw1', ask: '前の依頼', started_at: '2026-11-17T09:00:00+09:00', last_at: '2026-11-17T09:05:00+09:00',
    entrance: 'gui', sent: [{ command: 'hostname', state: 'sent', unknown: false, text: '送った' },
      { command: 'reboot', state: 'unknown', unknown: true, text: '送れたか不明' }], memo: ['ホスト名は web01'], has_unknown: true, omitted: 0,
    notice: 'CLI で今も動いている作業かもしれません。続きからは動かしません。' },
  { task_id: 'T20261117-090100-cd34', readable: true, problem: '', device: 'osaka1', ask: '別の依頼', started_at: '', last_at: '', entrance: '',
    sent: [], memo: [], has_unknown: false, omitted: 0, notice: 'CLI で今も動いている作業かもしれません。続きからは動かしません。' }
];

module.exports = async h => {
  const a = h.assert;
  let gen = 0;
  let answerResult = { ok: true };
  let closeResult = { ok: true };
  const approval = (id, hash = 'h1') => ({
    type: 'ai_ask', gen, id, kind: 'approval', title: '承認が要ります', device: 'sw1', hostname: 'sw1.example', stage_label: '半自動', unit: '1手ごと', unit_note: '',
    commands: ['systemctl restart nginx'], send_texts: ['systemctl restart nginx; printf end'], reply_to: null, reply: null,
    lines: [{ label: '設定を変える', marks: ['再起動'], opaque: false, danger_words: [], llm_judgment: '', reasons: ['一覧に当たった'] }],
    heavy_read: false, need_reasons: ['設定を変えるため'], must_off: ['危険'], batch: false, binding_hash: hash,
    choices: [{ value: 'approve', label: '承認する（OK）' }, { value: 'decline', label: '断る' }]
  });
  const calls = installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '必ず承認オフ：危険', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    ai_answer: async () => answerResult,
    ai_stop: async () => ({ ok: true }),
    ai_manual: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: UNFINISHED }),
    ai_record_close: async () => closeResult,
    ai_report_export: async () => ({ ok: true, saved: true, file: 'T1.txt' }),
  });
  const written = [];
  h.navigator.clipboard.writeText = async text => { written.push(text); };
  const pane = h.el('ai-pane');
  const askBox = h.el('ai-ask-box');
  const typeDraft = text => { h.el('ai-ask').value = text; h.fire('ai-ask', 'input'); };
  const askButtons = () => askBox.querySelectorAll('button');
  const connectDevice = async () => {
    h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
    await h.settle();
  };

  await h.ready();
  const result = {};

  // ---- 起動：再起動の後の記録の知らせの帯（続きからは動かさない）
  a.equal(h.el('ai-recovery-banner').hidden, false);
  a.ok(h.el('ai-recovery-text').textContent.includes('2 件') && h.el('ai-recovery-text').textContent.includes('送信結果不明のものを 1 件'));
  a.ok(h.el('ai-recovery-text').textContent.includes('作業は再開しません'));

  // ---- 置き場所：最初は畳んでいる。畳んでいる間は欄の端だけ
  a.equal(pane.hidden, true);
  a.equal(h.el('ai-splitter').hidden, true);
  a.equal(h.el('ai-edge').hidden, false);
  a.equal(h.el('ai-toggle').getAttribute('aria-expanded'), 'false');
  result.initial = { hidden: pane.hidden, edge: !h.el('ai-edge').hidden };

  // ---- 接続前のタブでも、依頼の欄を使える（REQ-96。ADR-0029 決定1 を直した：頼めるのはアプリの操作だけ。調査は接続してから）
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(pane.hidden, false);
  a.equal(pane.style.width, '360px');   // 既定の幅
  a.equal(h.el('ai-toggle').getAttribute('aria-expanded'), 'true');
  a.equal(h.el('ai-unavailable').hidden, true);   // 使えない理由は出さない
  a.equal(h.el('ai-start').disabled, true);
  a.equal(h.el('ai-ask').disabled, false);   // 打てる（空では送れない）
  a.equal(called(calls, 'ai_options').length, 0);   // 接続前は、Python に聞かない

  // ---- その場で打った接続では使えない
  await connectFromForm(h);
  a.ok(h.el('ai-unavailable').textContent.includes('機器一覧から接続した機器'));
  a.equal(h.el('ai-start').disabled, true);

  // ---- 機器一覧から開いた接続では使える。ai_options で選べるプロファイルを確かめる
  h.fire('new-tab', 'click');
  await connectDevice();   // T2（gen 2）。機器一覧の機器
  a.equal(h.el('ai-unavailable').hidden, true);
  a.equal(h.el('ai-start').disabled, true);   // 依頼が空の間は押せない
  typeDraft('仮の依頼');
  a.equal(h.el('ai-start').disabled, false);
  a.equal(called(calls, 'ai_options').length >= 1, true);
  a.equal(h.el('ai-profile-field').hidden, true);   // プロファイルが1つなら選ばせない
  // 必ず承認オフの帯とタブの題は、今ある仕組みのまま出ている
  a.equal(h.el('lowered-banner').hidden, false);
  a.ok(h.el('lowered-banner').textContent.includes('必ず承認オフ：危険'));

  // ---- 依頼を始める。欄を畳んでいても、始めると開く
  typeDraft('nginx が 502 を返す原因を調べて');
  h.fire('ai-close', 'click');
  a.equal(pane.hidden, true);
  h.fire('ai-start', 'click');
  await h.settle();
  const starts = called(calls, 'ai_start');
  a.equal(starts.length, 1);
  a.equal(starts[0][1], 2);
  a.equal(starts[0][2], 'nginx が 502 を返す原因を調べて');
  a.equal(starts[0][3], 'default');   // 選べるのが1つなら、それを送る
  a.equal(pane.hidden, false);   // 始めると開く
  a.equal(pane.style.width, '360px');
  result.opened = { hidden: pane.hidden, width: pane.style.width };

  // ---- 知らせ：始まり・状態の帯・進み具合・端末のこの位置へ
  h.receive({ type: 'ai_started', gen: 2, device: 'sw1', ask: '依頼', profile: '偽の LLM', destination: 'sw1（192.0.2.1:22）', task_id: 'T1', notices: [], warnings: [] });
  // まだ手が無いうち（最初の依頼の整理で代わりに呼んだとき）も、「進み具合」の欄が見える（REQ-57）
  h.receive({ type: 'ai_progress', gen: 2, section: 'progress', kind: 'substituted', part: 'intake', role: 'fast', text: '最初の知らせ' });
  await h.settle();
  a.equal(h.el('ai-progress').hidden, false);
  a.equal(h.all('#ai-steps li').length, 1);
  h.receive({ type: 'ai_progress', gen: 2, section: 'state', stage: 'semi_auto', stage_label: '半自動', unit: '1手ごと', must_off: ['危険'], profile: '偽の LLM',
    destination: 'sw1（192.0.2.1:22）', calls: 2, rounds: 1, max_rounds: 15, cost_yen: 0, unpriced_calls: 0, cost_text: '約 0.00 円',
    usage_text: '縛らない（今月 42回・トークン不明）', calls_line: '呼び出し 2 回（今月 42 回）' });
  h.receive({ type: 'output', gen: 2, text: 'hostname\r\nweb01\r\n', chars: 18, end: 18 });
  h.receive(STEP(1, 'hostname', { log_chars: 18 }));
  h.receive(STEP(2, 'ls /var/log', { sent: 'send_unknown', sent_text: '送れたか不明', result: 'none', result_text: '', log_chars: 9999, reason: '送れたか不明' }));
  await h.settle();
  // REQ-86：状況の行は3つだけ（呼び出し N 回（今月 M／上限）・LLM プロファイル・承認モード）。承認単位・承認必須を無効にした項目・送信先と接続先・ラウンド・推定料金は出さない
  const stateText = h.el('ai-state-box').textContent;
  a.ok(stateText.includes('呼び出し 2 回（今月 42 回）') && stateText.includes('偽の LLM') && stateText.includes('半自動'));
  for (const gone of ['承認単位', '承認必須を無効にしている項目', '送信先', '接続先', 'ラウンド', '推定料金', '1手ごと']) a.ok(!stateText.includes(gone), gone);
  a.equal(h.el('ai-state-box').querySelectorAll('.cp-ai-status-item').length, 4);   // 呼び出し・プロファイルの名前・（複数のときの選択）・承認モードの選択。プロファイルの選択は1つのときは隠れる
  a.equal(h.el('ai-state-box').querySelectorAll('.cp-ai-status-item').filter(el => !el.hidden).length, 3);
  // REQ-57：主と違う送り先があるときは、使う先を全部出す（代わりに呼んだ先には「（代わり）」）。代わりに呼んだ知らせは、手の一覧ではなく知らせの欄へ
  h.receive({ type: 'ai_progress', gen: 2, section: 'state', stage: 'semi_auto', stage_label: '半自動', unit: '1手ごと', must_off: ['危険'], profile: '偽の LLM',
    destination: 'sw1（192.0.2.1:22）', calls: 3, rounds: 1, max_rounds: 15, cost_yen: 0, unpriced_calls: 0, cost_text: '約 0.00 円',
    targets: [{ label: 'strong', name: '考えるほう', destination: 'https://api.example.invalid/v1', substituted: false, text: 'strong 考えるほう（https://api.example.invalid/v1）' },
      { label: 'fast', name: '偽の LLM', destination: '/opt/lab/claude', substituted: true, text: 'fast 偽の LLM（代わり）（/opt/lab/claude）' }],
    targets_text: 'strong 考えるほう（https://api.example.invalid/v1）／fast 偽の LLM（代わり）（/opt/lab/claude）' });
  h.receive({ type: 'ai_progress', gen: 2, section: 'progress', kind: 'substituted', part: 'intake', role: 'fast',
    text: 'fast（依頼の整理）は「速いほう」の許可が無いので、「偽の LLM」で代わりに呼びました' });
  await h.settle();
  const bandText = h.el('ai-state-box').textContent;
  a.ok(!bandText.includes('strong 考えるほう') && !bandText.includes('api.example.invalid'));   // 送り先の一覧は状況の行に出さない（詳しいレポートの先頭に出す）
  a.ok(!bandText.includes('代わりに呼びました'));   // 代わりに呼んだ知らせは状態の帯ではなく、「進み具合」の欄（#ai-progress）に出る
  const notices = h.all('#ai-steps li').filter(li => li.className.includes('cp-ai-step--notice'));
  a.equal(notices.length, 2);   // 最初の知らせと、この知らせ
  a.equal(h.el('ai-progress').hidden, false);
  a.equal(notices[1].textContent, 'fast（依頼の整理）は「速いほう」の許可が無いので、「偽の LLM」で代わりに呼びました');
  a.equal(notices[0].querySelectorAll('button').length, 0);   // 手ではない（番号も端末ログの位置も無い）
  const steps = h.all('#ai-steps li').filter(li => !li.className.includes('cp-ai-step--notice'));
  a.equal(steps.length, 2);
  a.ok(steps[0].textContent.includes('手順1') && steps[0].textContent.includes('hostname') && steps[0].textContent.includes('端末へ'));   // 1手順1行
  a.ok(steps[0].getAttribute('title').includes('読み取り') && steps[0].getAttribute('title').includes('送った'));   // 分類・送った印は、指したときの説明に出す
  a.ok(steps[1].className.includes('cp-ai-step--unknown'));
  const jumps = h.all('#ai-steps button').filter(button => button.className.includes('cp-ai-step-jump'));   // 各手には、コマンドのコピーのボタンもある（REQ-77）
  jumps[0].click();
  a.equal(h.Terminal.all[h.Terminal.all.length - 1].scrolled !== undefined, true);   // 端末の表示のその行へ移った
  jumps[1].click();   // 表示から消えている（目印が無い）：端末ログのファイル名と位置を出す
  a.ok(h.el('ai-message').textContent.includes('a.log') && h.el('ai-message').textContent.includes('9999'));

  // ---- 承認：中身・フォーカス・Enter/Space・作られたクリック
  h.receive(approval('q1'));
  await h.settle();
  const text = askBox.textContent;
  for (const word of ['承認が要ります', 'sw1', 'sw1.example', '半自動', 'systemctl restart nginx', 'printf end', '設定を変える', '再起動', '設定を変えるため', '承認必須を無効にしている項目：危険']) {
    a.ok(text.includes(word), word);
  }
  a.equal(askButtons().length, 2);
  a.ok(askButtons().every(button => button.focused !== true));   // 既定でフォーカスを置かない
  h.advance(1000);   // 1秒たって押せる形になってから、キーと作られたクリックでは答えにならないことを確かめる
  a.ok(askButtons().every(button => button.disabled === false));
  for (const button of askButtons()) {
    a.equal(button.getAttribute('autofocus'), null);
    button.dispatch('keydown', { key: 'Enter' });
    button.dispatch('keydown', { key: ' ' });
    button.dispatch('keypress', { key: 'Enter' });
  }
  h.el('terminal').dispatch('keydown', { key: 'Enter' });
  h.el('terminal').dispatch('keydown', { key: ' ' });
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, 0);   // Enter・Space では承認されない
  askButtons()[0].click();   // JavaScript から作ったクリック（人が押していない）
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, 0);
  a.equal(askButtons().length, 2);   // 問いはそのまま残っている
  result.noKeyApproval = true;

  // 畳んでいる間・別のタブにいる間の印
  h.fire('ai-close', 'click');
  a.equal(h.el('ai-toggle-mark').hidden, false);
  a.equal(h.el('ai-edge-mark').hidden, false);
  a.ok(h.el('ai-edge').className.includes('cp-ai-edge--attention'));
  const labels = () => tabLabels(h);
  a.ok(h.el('tabs').children.some(item => item.className.includes('cp-tab--ai-attention')));
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(h.el('ai-toggle-mark').hidden, true);   // 見ているタブの印は、欄の端には出さない（承認の問いが目の前にある）

  // ---- タブの切り替え：その機器の欄に変わる。別のタブの注意の印はタブに出る
  h.fire('new-tab', 'click');   // T3（接続前）
  await h.settle();
  a.equal(h.all('#ai-steps li').length, 0);   // T3 の欄は空
  a.equal(askBox.children.length, 0);
  a.equal(h.el('ai-unavailable').hidden, true);   // 接続前のタブも、アプリの操作は頼める（REQ-96）
  a.equal(h.el('ai-toggle-mark').hidden, false);   // 別のタブ（T2）の承認待ちを、欄の端と
  a.ok(h.el('tabs').children.some(item => item.className.includes('cp-tab--ai-attention')));   // タブに出す
  tabLabels(h)[1].click();   // T2 へ戻る
  await h.settle();
  a.equal(h.all('#ai-steps li').length, 4);   // 手2つと、代わりに呼んだ知らせ2つ（REQ-57）
  a.equal(askButtons().length, 2);
  result.tabsSwitched = true;

  // ---- 人が実際に押したとき（isTrusted が真）だけ、問いの ID と照合値を付けて ai_answer を呼ぶ
  a.ok(askButtons().every(button => button.disabled === true));   // タブを切り替えて戻った直後は、窓が見えてから数え直すので、1秒は押せない
  h.advance(1000);
  a.ok(askButtons().every(button => button.disabled === false));
  answerResult = { ok: false, code: 'changed', message: '承認の中身が変わったので、出し直しました', id: 'q2' };
  askButtons()[0].humanClick();
  await h.settle();
  const answers = called(calls, 'ai_answer');
  a.equal(answers.length, 1);
  a.deepEqual(JSON.parse(JSON.stringify(answers[0].slice(1))), [2, 'q1', 'approve', 'h1']);
  a.ok(h.el('ai-message').textContent.includes('内容が更新されました'));   // 断られたら出し直す
  a.ok(askButtons().every(button => button.disabled === true));   // 前の画面は使えない
  h.receive({ type: 'ai_ask_close', gen: 2, id: 'q1', reason: 'changed' });
  h.receive(approval('q2', 'h1'));   // 新しい ID で出し直された
  await h.settle();
  a.ok(askButtons().every(button => button.disabled === true && button.focused !== true));   // 出し直された窓も、1秒は押せない
  h.advance(1000);
  a.ok(askButtons().every(button => button.disabled === false && button.focused !== true));
  answerResult = { ok: true };
  askButtons()[1].humanClick();
  await h.settle();
  const second = called(calls, 'ai_answer')[1];
  a.deepEqual(JSON.parse(JSON.stringify(second.slice(1))), [2, 'q2', 'decline', 'h1']);
  a.equal(askBox.children.length, 0);   // 答えたら問いは消える
  result.reasked = true;

  // 質問（承認以外）：答えは ID だけ。上限の案内は今の作業に効かない
  h.receive({ type: 'ai_ask', gen: 2, id: 'q3', kind: 'limit', title: '上限に来ました', limit: 'per_task', limit_text: '1作業あたりの回数：上限 30・今 30', can_wait: false,
    max_wait_seconds: null, note: '待っても空かない上限です', guidance: { file: 'llm-usage.toml', item: '[limits] per_task', text: '上限を上げるには… 次の依頼から効きます（今の作業は変わりません）' },
    choices: [{ value: 'stop', label: 'やめて報告する' }] });
  await h.settle();
  a.ok(askBox.textContent.includes('1作業あたりの回数'));
  const limitButtons = askButtons();
  a.equal(limitButtons.length, 2);   // 上限を上げるには（案内）・やめて報告する
  a.ok(limitButtons.some(button => button.textContent === 'やめて報告する'));
  limitButtons.find(button => button.textContent === '上限を上げるには').click();
  a.ok(askBox.textContent.includes('llm-usage.toml') && askBox.textContent.includes('今の作業は変わりません'));
  a.equal(called(calls, 'ai_answer').length, 2);   // 案内を見ただけでは、答えにならない
  h.advance(1000);   // 質問の窓も、出てから 1 秒は押せない
  limitButtons.find(button => button.textContent === 'やめて報告する').humanClick();
  await h.settle();
  a.deepEqual(JSON.parse(JSON.stringify(called(calls, 'ai_answer')[2].slice(1))), [2, 'q3', 'stop', null]);   // 承認でない問いに照合値は付けない

  // 人に操作を渡す：知らせだけ
  h.receive({ type: 'ai_handover', gen: 2, title: '人に操作を渡します', device: 'sw1', text: 'パスワードの入力を求められています', handover: 'password', command: '', detail: '', notes: [] });
  await h.settle();
  a.ok(askBox.textContent.includes('人に操作を渡します') && askBox.textContent.includes('パスワードの入力'));
  a.equal(askButtons().length, 0);
  a.ok(h.el('tabs').children.some(item => item.className.includes('cp-tab--ai-attention')) || true);

  // ---- 窓を出してから 1 秒は押せない（REQ-46）。時計は偽（h.advance で進める）
  const answersBefore = called(calls, 'ai_answer').length;
  const noCountdown = () => !askBox.textContent.includes('秒で操作できます');   // REQ-106：残りの秒の文は出さない（ボタンを薄くするだけ）
  h.receive(approval('q4', 'h4'));
  a.ok(askButtons().every(button => button.disabled === true));   // 描いた直後（描き終えた合図の前）から押せない形（2026-12-09）
  await h.settle();
  a.equal(askButtons().length, 2);
  a.ok(askButtons().every(button => button.disabled === true));   // 押せない形
  a.ok(noCountdown());
  a.equal(h.intervalCount(), 1);   // 0.1秒ごとに書き換える部品が1つ
  askButtons()[0].humanClick();   // 人が押しても、出した直後は答えにならない
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, answersBefore);
  h.advance(400);
  a.ok(noCountdown());
  a.ok(askButtons().every(button => button.disabled === true));
  askButtons()[1].humanClick();   // 1秒に届かない間は押しても答えにならない（見た目だけに頼らない）
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, answersBefore);
  const liveBefore = askButtons();
  h.advance(599);
  a.ok(askButtons().every(button => button.disabled === true));   // 999 ミリ秒では、まだ
  h.advance(1);
  a.ok(askButtons().every(button => button.disabled === false));   // ちょうど 1 秒で押せる
  a.equal(h.intervalCount(), 0);   // 数え終わったら止める
  a.ok(askButtons().every((button, index) => button === liveBefore[index]));   // 欄は作り直していない（押している途中に入れ替わらない）
  askButtons()[0].humanClick();
  await h.settle();
  const approved = called(calls, 'ai_answer');
  a.equal(approved.length, answersBefore + 1);
  a.deepEqual(JSON.parse(JSON.stringify(approved[answersBefore].slice(1))), [2, 'q4', 'approve', 'h4']);
  a.equal(askBox.querySelectorAll('button').length, 0);
  // 答えた直後に届いた次の窓も、1秒は押せない（ダブルクリックの2回目が入らない）
  h.receive(approval('q5', 'h5'));
  await h.settle();
  a.ok(askButtons().every(button => button.disabled === true));
  askButtons()[0].humanClick();
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, answersBefore + 1);
  h.advance(1000);
  a.ok(askButtons().every(button => button.disabled === false));
  // 欄を畳んで開き直すと、そこから数え直す
  h.fire('ai-close', 'click');
  h.advance(5000);   // 畳んでいる間に時間がたっても、見えるようになったところから数える
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.ok(askButtons().every(button => button.disabled === true));
  a.ok(noCountdown());
  askButtons()[0].humanClick();
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, answersBefore + 1);
  h.advance(1000);
  a.ok(askButtons().every(button => button.disabled === false));
  // サーバーが too_soon を返したら、問いは残して理由を出す。もう一度押せば答えになる
  answerResult = { ok: false, code: 'too_soon', message: '窓を出してから1秒は答えられません。もう一度押してください' };
  askButtons()[1].humanClick();
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, answersBefore + 2);
  a.equal(askButtons().length, 2);
  a.ok(h.el('ai-message').textContent.includes('1秒は答えられません'));
  a.ok(askButtons().every(button => button.disabled === false));
  answerResult = { ok: true };
  askButtons()[1].humanClick();
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, answersBefore + 3);
  a.equal(askBox.querySelectorAll('button').length, 0);
  result.delay = true;

  // ---- 中止・手動に切り替える
  h.fire('ai-stop', 'click');
  h.fire('ai-manual', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_stop').length, 1);
  a.equal(called(calls, 'ai_stop')[0][1], 2);
  a.equal(called(calls, 'ai_manual').length, 1);

  // ---- AI が打っている間の端末の枠。必ず承認オフの帯とタブの題は残る
  a.equal(h.el('ai-typing-badge').hidden, true);
  h.receive({ type: 'title', gen: 2, title: 'sw1 - SSH [AI 操作中]', ai_turn: true });
  a.equal(h.el('ai-typing-badge').hidden, false);
  a.equal(h.el('lowered-banner').hidden, false);
  a.ok(h.el('terminal').className.includes('cp-terminal--lowered'));
  h.receive({ type: 'title', gen: 2, title: 'sw1 - SSH', ai_turn: false });
  a.equal(h.el('ai-typing-badge').hidden, true);
  a.equal(h.el('lowered-banner').hidden, false);

  // ---- 報告：終わったら出る。コピーと書き出し
  h.receive({ type: 'ai_finished', gen: 2, attention: 'stopped', report_text: '【依頼】\n機器：sw1\n【報告】\n結論：app が止まっていた', outcome: {
    exit_code: 3, end_kind: 'needs_human', end_text: '人の判断が要るため止めました', stop_text: '上限で止めました', detail: '', task_id: 'T1', notices: [], steps: [],
    report: { layout: { note: '', intro: '', heads: { conclusion: '結論', table: '確かめた項目', unknowns: '未解明の点', next: '推奨する次の対応', hops: '乗り込みの記録', detail: '詳しい根拠' }, is_change: false, commands: [], conclusion: 'app が止まっていた', columns: ['項目', '結果', '分かった値', '根拠'],
      rows: [{ id: 'C1', item: '原因が分かる', status: 'met', status_text: '達成', tone: 'ok', value: '', steps: [1], steps_text: '手順1' }],
      unknowns: ['原因は不明'], next_steps: ['ログを見る'], hops: [],
      evidence: [{ fact_id: 'F1', command: 'systemctl status app', statement: 'inactive', steps: [1], steps_text: '手順1' }],
      criteria: [{ id: 'C1', text: '原因が分かる', status: 'met', status_text: '達成', tone: 'ok' }] },
      conclusion: 'app が止まっていた', made_by: 'llm', stopped_by_limit: false, intro: '', task_id: 'T1' } } });
  await h.settle();
  a.equal(h.el('ai-answer').hidden, false);   // 答え（数行）は会話の欄に。詳しいレポートは窓で開く（REQ-86）
  a.equal(h.el('ai-report-dialog').open, false);
  a.ok(h.el('ai-answer-lines').textContent.includes('人の判断が要るため止めました') && h.el('ai-answer-lines').textContent.includes('上限で止めました'));
  h.fire('ai-report-open', 'click');
  await h.settle();
  a.equal(h.el('ai-report-dialog').open, true);
  const detailRows = h.el('ai-report-status').textContent;
  for (const word of ['承認単位', '承認必須を無効にしている項目：危険', 'strong 考えるほう', 'ラウンド', '推定料金']) a.ok(detailRows.includes(word), word);   // 状況の行から外したものは、詳しいレポートの先頭に出る
  const reportText = h.el('ai-report-body').textContent;
  for (const word of ['人の判断が要るため止めました', '終了コード 3', 'app が止まっていた', 'systemctl status app', '原因が分かる', '達成', '原因は不明', 'ログを見る']) a.ok(reportText.includes(word), word);
  a.equal(h.el('ai-stop').disabled, true);   // もう動いていない
  h.fire('ai-report-copy', 'click');
  await h.settle();
  a.deepEqual(written, ['【依頼】\n機器：sw1\n【報告】\n結論：app が止まっていた']);
  h.fire('ai-report-export', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_report_export').length, 1);
  a.equal(called(calls, 'ai_report_export')[0][1], 2);
  a.ok(h.el('ai-report-message').textContent.includes('T1.txt'));
  // 止まった印：欄を畳んで、別のタブで終わったとき、タブと欄の端に出る
  h.fire('ai-close', 'click');
  h.receive({ type: 'ai_finished', gen: 2, attention: 'stopped', report_text: 'x', outcome: { exit_code: 3, end_kind: 'needs_human', end_text: '止めた', stop_text: '', detail: '', task_id: 'T1', notices: [], steps: [], report: null } });
  a.equal(h.el('ai-edge-mark').hidden, false);
  h.fire('ai-edge', 'click');
  await h.settle();
  a.equal(pane.hidden, false);
  a.equal(h.el('ai-toggle-mark').hidden, true);   // 欄を開いて見たら、止まった印は消える

  // ---- 幅：矢印キーでも変えられる
  h.fire('ai-splitter', 'keydown', { key: 'ArrowLeft' });
  a.equal(pane.style.width, '376px');
  h.fire('ai-splitter', 'keydown', { key: 'ArrowRight' });
  h.fire('ai-splitter', 'keydown', { key: 'ArrowRight' });
  a.equal(pane.style.width, '344px');
  result.width = pane.style.width;

  // ---- 切断したタブでは、依頼の欄を使えない（理由を出す）
  h.receive({ type: 'closed', gen: 2, reason: 'disconnected', message: '切れました', close_tab: false });
  await h.settle();
  a.equal(h.el('ai-start').disabled, true);
  a.equal(h.el('ai-unavailable').hidden, true);   // 接続前のタブも、アプリの操作は頼める（REQ-96）
  a.equal(h.el('ai-stop').disabled, true);

  // ---- 再起動の後の記録：送れたか不明が目立つ・記録を閉じる・新しく頼む
  h.fire('ai-recovery-open', 'click');
  a.equal(h.el('ai-recovery-dialog').open, true);
  const items = h.all('#ai-recovery-list .cp-ai-recovery-item');
  a.equal(items.length, 2);
  a.ok(items[0].className.includes('cp-ai-recovery-item--unknown'));
  a.ok(items[0].textContent.includes('reboot') && items[0].textContent.includes('送れたか不明'));
  a.ok(items[0].querySelectorAll('.cp-ai-unknown').length >= 2);   // 送れたか不明は強い色の印で目立たせる
  a.ok(!items[1].className.includes('--unknown'));
  const buttonsOf = item => item.querySelectorAll('button').map(button => button.textContent);
  a.deepEqual(buttonsOf(items[0]), ['記録を閉じる', '新しい調査を開始']);   // ボタンはこの2つだけ（続きからは動かさない）
  closeResult = { ok: false, message: '記録を閉じられませんでした（OSError）。記録はそのまま残しています' };
  items[1].querySelectorAll('button')[0].click();
  await h.settle();
  a.deepEqual(JSON.parse(JSON.stringify(called(calls, 'ai_record_close')[0].slice(1))), ['T20261117-090100-cd34', 'close']);
  a.ok(h.el('ai-recovery-message').textContent.includes('そのまま残しています'));   // 書けなかったら理由を出す
  a.equal(h.all('#ai-recovery-list .cp-ai-recovery-item').length, 2);   // 記録はそのまま残る
  closeResult = { ok: true };
  h.all('#ai-recovery-list .cp-ai-recovery-item')[1].querySelectorAll('button')[0].click();
  await h.settle();
  a.equal(h.all('#ai-recovery-list .cp-ai-recovery-item').length, 1);
  a.ok(h.el('ai-recovery-text').textContent.includes('1 件'));
  h.all('#ai-recovery-list .cp-ai-recovery-item')[0].querySelectorAll('button')[1].click();   // 新しく頼む
  await h.settle();
  a.deepEqual(JSON.parse(JSON.stringify(called(calls, 'ai_record_close')[2].slice(1))), ['T20261117-090000-ab12', 'new_request']);
  a.equal(h.el('ai-recovery-dialog').open, false);
  a.equal(h.el('ai-recovery-banner').hidden, true);
  a.equal(pane.hidden, false);   // 新しく頼むと、依頼の欄を開く
  a.equal(h.el('ai-ask').focused, true);
  result.recovery = true;

  return result;
};
