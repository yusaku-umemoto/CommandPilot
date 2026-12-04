'use strict';
// REQ-93 件4・件12：接続が終わったときの片付け（dom_harness.js が動かす。値はすべて架空）。
// AI の実行中・承認待ち・質問待ち・人の番・始める途中 ×［切断］・［再接続］・機器からの切断・タブを閉じる。
// 古い番号の知らせは、新しい接続の欄に入らない。確認の画面は、そのタブの分だけ閉じる。

const { installApi, called, tabLabels } = require('./common');

const OUTCOME = { exit_code: 1, end_kind: 'cancelled', end_text: '中止しました', end_badge: { text: '中止', tone: 'warning' }, stop_text: '接続が閉じました', detail: '', task_id: 'T1', notices: [], steps: [], report: null };
const STARTED = gen => ({ type: 'ai_started', gen, device: 'sw1', ask: '遅い理由を調べて', profile: '偽の LLM', destination: 'sw1', task_id: `T${gen}`, conversation_id: `C${gen}`, turn: 1, notices: [], warnings: [] });
const FINISHED = gen => ({ type: 'ai_finished', gen, attention: '', report_text: `報告 ${gen}`, conversation_id: `C${gen}`, answer_lines: [`答え ${gen}`], status_detail: [], outcome: OUTCOME });
const APPROVAL = gen => ({
  type: 'ai_ask', gen, id: `a${gen}`, kind: 'approval', title: '承認が要ります', device: 'sw1', hostname: 'sw1.example', stage_label: '半自動', unit: '1手ごと', unit_note: '',
  commands: ['systemctl restart nginx'], send_texts: ['systemctl restart nginx; printf end'], reply_to: null, reply: null,
  lines: [{ label: '設定を変える', marks: ['再起動'], opaque: false, danger_words: [], llm_judgment: '', reasons: ['一覧に当たった'] }],
  heavy_read: false, need_reasons: ['設定を変えるため'], must_off: ['危険'], batch: false, binding_hash: 'h1',
  choices: [{ value: 'approve', label: '承認する（OK）' }, { value: 'decline', label: '断る' }],
});
const QUESTION = gen => ({ type: 'ai_ask', gen, id: `q${gen}`, kind: 'limit', title: '上限に来ました', limit: 'per_task', limit_text: '1作業あたりの回数', can_wait: false,
  max_wait_seconds: null, note: '', guidance: { file: 'llm-usage.toml', item: '[limits] per_task', text: '' }, choices: [{ value: 'stop', label: 'やめて報告する' }] });

const PHASES = {
  running: () => [],
  approval: gen => [APPROVAL(gen)],
  question: gen => [QUESTION(gen)],
  human: gen => [{ type: 'ai_human_turn', gen, phase: 'start', text: '人の番です' }],
};

module.exports = async h => {
  const a = h.assert;
  let gen = 0;
  let disconnectAnswer = { ok: true };
  let items = [];
  let startAnswer = async () => ({ ok: true, task_id: 'T', device: 'sw1', profile: '偽の LLM' });
  const calls = installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, kind: 'ssh', label: 'sw1', raw_log: `a${gen}.log`, events_log: `a${gen}.events.jsonl`, lowered: '', title: `T${gen}`, log_state: 'paused' }; },
    disconnect: async () => disconnectAnswer,
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1', choices: [{ id: 'default', name: '偽の LLM', usage_line: '' }], default_id: 'default' }),
    ai_start: async (...args) => startAnswer(...args),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_conversations: async () => ({ ok: true, items }),
    ai_attach_cancel: async () => ({ ok: true }),
    paste: async (g, text) => ({ ok: true, confirm: true, token: 'tk', lines: 2, text }),
    paste_answer: async () => ({ ok: true }),
    log_switch_defaults: async () => ({ ok: true, name: 'x', directory: '/d' }),
    commands_available: async () => ({ ok: true, has_device: false, device: '', hidden: [],
      commands: [{ name: 'c1', origin: '全体', mode: 'wait', mode_label: '1行ずつ', wait_seconds: 1, lines: 1, description: '', hidden_by: '' }] }),
    command_prepare: async () => ({ ok: true, token: 'ct', target: 'sw1', tab: 'T', name: 'c1', origin: '全体', mode: 'wait', wait_seconds: 1, lines: 1, warning: '', text: 'show' }),
    privileged_answer: async () => ({ ok: true }),
    prompt_answer: async () => ({ ok: true }),
    settings_view: async () => ({ ok: false, message: '' }),
  });
  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();
  const open = async () => {
    h.fire('new-tab', 'click');
    h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
    await h.settle();
    return gen;
  };
  const asking = () => h.el('ai-asks').hidden === false;
  const begin = (g, phase) => {
    h.receive(STARTED(g));
    h.receive({ type: 'title', gen: g, title: `T${g} [AI 操作中]`, ai_turn: true });
    for (const event of PHASES[phase](g)) h.receive(event);
  };

  for (const phase of Object.keys(PHASES)) {
    // ---- ［切断］：実行中の表示が解け、後から届く終わりの知らせと報告は残る。タブは、閉じる印があっても閉じない（報告を見せるため）
    let g = await open();
    begin(g, phase);
    a.equal(h.el('ai-typing-badge').hidden, false);
    if (phase === 'approval' || phase === 'question') a.equal(asking(), true);
    disconnectAnswer = { ok: true, close_tab: true, title: `T${g}` };
    const count = tabLabels(h).length;
    h.fire('disconnect', 'click');
    await h.settle();
    a.equal(tabLabels(h).length, count, phase);
    a.equal(h.el('ai-typing-badge').hidden, true, phase);
    a.equal(tabLabels(h).at(-1).textContent.includes('AI 操作中'), false);
    a.equal(asking(), false);
    a.equal(h.el('ai-stop').disabled, true);
    a.equal(h.el('ai-resume').hidden, true);
    a.match(h.el('ai-message').textContent, /調査を終わらせています/);
    h.receive(APPROVAL(g));   // 切った後に届いた問いは出さない
    a.equal(asking(), false);
    h.receive(FINISHED(g));
    a.equal(h.el('ai-message').textContent, '');
    a.match(h.el('ai-answer').textContent, new RegExp(`答え ${g}`));
    disconnectAnswer = { ok: true };

    // ---- 同じタブで［再接続］：新しい接続で、また AI を使える
    h.fire('reconnect', 'click');
    await h.settle();
    h.el('ai-ask').value = '次の調査';
    h.fire('ai-ask', 'input');
    a.equal(h.el('ai-start').disabled, false, phase);

    // ---- 実行中に［再接続］：古い知らせは新しい接続の欄に入らない。終わったことと、報告の開き方が出る
    g = gen;
    begin(g, phase);
    items = [];
    h.fire('reconnect', 'click');
    await h.settle();
    a.equal(gen, g + 1);
    a.equal(h.el('ai-typing-badge').hidden, true);
    a.equal(asking(), false);
    a.equal(h.el('ai-start').disabled, false);
    a.equal(h.el('ai-user-bubble').hidden, true);
    h.receive({ type: 'ai_progress', gen: g, section: 'progress', kind: 'ai_question', number: 1, text: '古い知らせ' });
    h.receive(APPROVAL(g));
    h.receive({ type: 'title', gen: g, title: '古い題', ai_turn: true });
    h.receive({ type: 'closed', gen: g, reason: 'disconnected', message: '古い切断', close_tab: true });
    a.equal(h.el('ai-progress').hidden, true);
    a.equal(asking(), false);
    a.equal(h.el('ai-typing-badge').hidden, true);
    a.equal(h.el('status-main').textContent.startsWith('接続中'), true);
    items = [{ conversation_id: `C${g}`, title: '遅い理由を調べて', started_at: '', turns: 1, unfinished: false, unknown_count: 0 }];
    h.receive(FINISHED(g));
    await h.settle();
    a.equal(h.el('ai-user-bubble').hidden, true);
    a.equal(h.el('ai-answer').textContent.includes(`答え ${g}`), false);
    a.match(h.el('ai-message').textContent, /切断前の調査が終わりました/);
    a.equal(h.el('ai-previous').hidden, false);
    const said = h.el('ai-message').textContent;
    h.receive({ ...FINISHED(g), answer_lines: ['2回目'] });   // 終わりの知らせは1回だけ受ける
    a.equal(h.el('ai-message').textContent, said);

    // ---- 機器からの切断：同じ片付け。終わりの知らせは今までどおり届く
    g = gen;
    begin(g, phase);
    h.receive({ type: 'closed', gen: g, reason: 'disconnected', message: '切れた', close_tab: true });
    a.equal(h.el('ai-typing-badge').hidden, true);
    a.equal(asking(), false);
    h.receive(FINISHED(g));
    a.match(h.el('ai-answer').textContent, new RegExp(`答え ${g}`));

    // ---- 機器から切られたタブで、終わる前につなぎ直す：前の番号は外れる
    h.fire('reconnect', 'click');
    await h.settle();
    g = gen;
    begin(g, phase);
    h.receive({ type: 'closed', gen: g, reason: 'disconnected', message: '切れた' });
    h.fire('reconnect', 'click');
    await h.settle();
    h.receive(FINISHED(g));
    await h.settle();
    a.equal(h.el('ai-user-bubble').hidden, true);

    // ---- タブを閉じる：残った知らせが届いても、何も起きない
    g = gen;
    begin(g, phase);
    const before = tabLabels(h).length;
    h.all('#tabs .cp-tab-close').at(-1).click();
    await h.settle();
    a.equal(tabLabels(h).length, before - 1);
    h.receive(FINISHED(g));
    h.receive({ type: 'title', gen: g, title: '古い題', ai_turn: true });
    a.equal(tabLabels(h).some(el => el.textContent.includes('古い題')), false);
  }

  // ---- 始める途中（ai_start の答えを待つ間）に再接続：断りの文は、新しい接続の欄に出ない。新しい接続で始められる
  await open();
  let resolveStart;
  startAnswer = () => new Promise(resolve => { resolveStart = resolve; });
  h.el('ai-ask').value = '調べて';
  h.fire('ai-ask', 'input');
  h.fire('ai-start', 'click');
  await h.settle();
  a.equal(h.el('ai-start').disabled, true);
  h.fire('reconnect', 'click');
  await h.settle();
  a.equal(h.el('ai-start').disabled, false);
  resolveStart({ ok: false, code: 'not_connected', message: '古い接続の断り' });
  await h.settle();
  a.equal(h.el('ai-message').textContent, '');   // 断りの文も「終わらせています」も残らない
  startAnswer = async () => ({ ok: true });

  // ---- 切断の答えを待つ間に［再接続］（と、［再接続］の2度押し）：新しい接続の番号を捨てない
  for (const first of ['disconnect', 'reconnect']) {
    await open();
    const real = h.api.disconnect;
    let finish;
    h.api.disconnect = () => new Promise(resolve => { finish = resolve; });
    h.fire(first, 'click');
    await h.settle();
    h.fire('reconnect', 'click');
    await h.settle();
    finish({ ok: true, close_tab: true });
    await h.settle();
    h.api.disconnect = real;
    a.equal(h.el('status-main').textContent.startsWith('接続中'), true, first);
    h.receive({ type: 'title', gen, title: '新しい題', ai_turn: false });
    a.ok(tabLabels(h).at(-1).textContent.includes('新しい題'), first);
  }

  // ---- 確認の画面：そのタブの分だけ閉じる（4つの道）
  const panes = () => h.el('terminal').children.filter(el => el.className.includes('cp-term-pane'));
  const openers = {
    'paste-dialog': async () => { panes().at(-1).dispatch('paste', { clipboardData: { getData: () => 'a\nb' } }); await h.settle(); },
    'log-switch-dialog': async () => { h.fire('log-menu-switch', 'click'); await h.settle(); },
    'commands-dialog': async () => { h.fire('commands-open', 'click'); await h.settle(); },
    'command-confirm-dialog': async () => {
      h.fire('commands-open', 'click');
      await h.settle();
      h.el('commands-rows').children[0].click();
      h.fire('commands-prepare', 'click');
      await h.settle();
    },
    'privileged-dialog': async () => { h.receive({ type: 'privileged', gen, id: `p${gen}` }); await h.settle(); },
  };
  const endings = {
    disconnect: async () => { h.fire('disconnect', 'click'); await h.settle(); },
    reconnect: async () => { h.fire('reconnect', 'click'); await h.settle(); },
    peer: async g => { h.receive({ type: 'closed', gen: g, reason: 'disconnected', message: '切れた' }); await h.settle(); },
    close: async () => { h.all('#tabs .cp-tab-close').at(-1).click(); await h.settle(); },
  };
  let closedCount = 0;
  for (const [dialog, openIt] of Object.entries(openers)) {
    for (const [name, end] of Object.entries(endings)) {
      const g = await open();
      await openIt();
      a.equal(h.el(dialog).open, true, `${dialog} が開く`);
      await end(g);
      a.equal(h.el(dialog).open, false, `${dialog}：${name} で閉じる`);
      closedCount += 1;
      // 別のタブの切断では閉じない
      if (name === 'peer') {
        const other = await open();
        const mine = await open();
        await openIt();
        h.receive({ type: 'closed', gen: other, reason: 'disconnected', message: '切れた' });
        await h.settle();
        a.equal(h.el(dialog).open, true, `${dialog}：別のタブの切断では閉じない`);
        h.receive({ type: 'closed', gen: mine, reason: 'disconnected', message: '切れた' });
        await h.settle();
      }
    }
  }

  // ---- 答えを待つ間に切れた：切れた接続の確認の画面を、後から開かない
  await open();
  let resolvePaste;
  h.api.paste = () => new Promise(resolve => { resolvePaste = resolve; });
  panes().at(-1).dispatch('paste', { clipboardData: { getData: () => 'a\nb' } });
  await h.settle();
  h.receive({ type: 'closed', gen, reason: 'disconnected', message: '切れた' });
  resolvePaste({ ok: true, confirm: true, token: 'tk', lines: 2, text: 'a\nb' });
  await h.settle();
  a.equal(h.el('paste-dialog').open, false);

  // ---- 詳しいレポート：再接続では閉じず、見ている中身も変わらない。タブを閉じたら閉じる
  const g = await open();
  h.receive(STARTED(g));
  h.receive(FINISHED(g));
  h.fire('ai-report-open', 'click');
  await h.settle();
  a.equal(h.el('ai-report-dialog').open, true);
  h.fire('reconnect', 'click');
  await h.settle();
  a.equal(h.el('ai-report-dialog').open, true);
  a.equal(h.el('ai-report-copy').disabled, false);
  h.all('#tabs .cp-tab-close').at(-1).click();
  await h.settle();
  a.equal(h.el('ai-report-dialog').open, false);
  return { phases: Object.keys(PHASES).length, closed: closedCount };
};
