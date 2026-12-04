'use strict';
// REQ-86（ADR-0042）：AI の欄をチャットの形にした画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 入力の所が欄のいちばん下・マイクと送信が入力欄の枠の中・答えは数行で［詳しいレポート］の窓に状況と全部が出る・状況の行は3つだけ・
// 承認モードを入力欄のそばで変える（下げる側は確認の窓。やめたら元に戻る。上げる側は確認なし）・設定の画面には承認モードの選択が無い・
// ［手動で操作］⇄［AI に戻す］・続けての質問で会話が上に積まれる・前の会話を開ける・手順が10を超えても番号が切れない。

const { installApi, called } = require('./common');

const STAGES = [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' }, { value: 'auto', label: '自動', description: '' }];
const USAGE_LINE = '呼び出し 0 回（今月 12,000 トークン／上限 100,000）';

const STEP = (number, command, extra = {}) => ({
  type: 'ai_progress', gen: 1, section: 'progress', number, phase: 'investigate', phase_text: '調査', command, category: 'read', category_label: '読み取り',
  marks: [], opaque: false, llm_judgment: '', sent: 'sent', sent_text: '送った', result: 'done', result_text: '想定どおり', reason: '理由の文',
  log_file: 'a.log', log_chars: number, withheld: false, standing: '', badge: { text: 'OK', tone: 'ok' }, ...extra
});

const HEADS = { conclusion: '結論', table: '確かめた項目', unknowns: '未解明の点', next: '推奨する次の対応', hops: '乗り込みの記録', detail: '詳しい根拠' };
const OUTCOME = (taskId, conclusion) => ({
  exit_code: 0, end_kind: 'completed', end_text: 'レポートを作成しました', end_badge: { text: '正常', tone: 'ok' }, stop_text: '', detail: '', task_id: taskId, notices: [], steps: [],
  report: {
    layout: {
      note: '', intro: '', heads: HEADS, is_change: false, commands: [], conclusion, columns: ['項目', '結果', '分かった値', '根拠'],
      rows: [{ id: 'C1', item: 'IP アドレスがわかっている', status: 'met', status_text: '達成', tone: 'ok', value: '192.0.2.11/24', steps: [1], steps_text: '手順1' }],
      unknowns: ['原因は不明'], next_steps: ['ログを見る'], hops: [],
      evidence: [{ fact_id: 'F1', command: 'ip -brief addr', statement: 'eth0 は 192.0.2.11', steps: [1], steps_text: '手順1' }],
      criteria: [{ id: 'C1', text: 'IP アドレスがわかっている', status: 'met', status_text: '達成', tone: 'ok' }],
    },
    conclusion, made_by: 'llm', stopped_by_limit: false, intro: '', task_id: taskId,
  },
});
const STATUS_DETAIL = [
  { label: '承認単位', text: '1手ごと' }, { label: '承認必須を無効にしている項目', text: '危険' },
  { label: '送信先', text: 'LLM プロファイル「偽の LLM」／接続先の機器：sw1（192.0.2.1:22）' }, { label: 'ラウンド', text: '3/15' }, { label: '推定料金', text: '約 0.00 円' },
];
const STARTED = (taskId, extra = {}) => ({ type: 'ai_started', gen: 1, device: 'sw1', ask: '依頼', profile: '偽の LLM', destination: 'sw1（192.0.2.1:22）', task_id: taskId,
  conversation_id: 'C20261130-100000-ab12', turn: 1, notices: [], warnings: [], ...extra });
const FINISHED = (taskId, lines, extra = {}) => ({
  type: 'ai_finished', gen: 1, attention: '', report_text: '【依頼】\n機器：sw1\n【レポート】\n結論：web01 の IP は 192.0.2.11',
  conversation_id: 'C20261130-100000-ab12', answer_lines: lines, status_detail: STATUS_DETAIL, outcome: OUTCOME(taskId, 'web01 の IP は 192.0.2.11'), ...extra,
});

module.exports = async h => {
  const a = h.assert;
  const out = {};
  let stage = 'semi_auto';
  let gen = 0;
  let resumeAnswer = { ok: false, code: 'screen_not_ready', message: '入力途中の文字を消してから押してください' };
  let openedTurns = [
    { task_id: 'T1', ask: '前の依頼その1', answer_lines: ['前の結論その1', '調べたこと：コマンド 2 個（sw1）・事実 2 件', '完了条件：1 件のうち 1 件を満たしました'], end_kind: 'completed', end_text: 'レポートを作成しました', has_report: true },
    { task_id: 'T2', ask: '前の依頼その2', answer_lines: ['前の結論その2'], end_kind: 'completed', end_text: 'レポートを作成しました', has_report: true },
  ];
  let openedUnfinished = { task_id: 'T2', unknown_count: 1 };
  const written = [];
  const calls = installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: `a${gen}.log`, events_log: `a${gen}.events.jsonl`, lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）',
      choices: [{ id: 'default', name: '偽の LLM', usage_line: USAGE_LINE }], default_id: 'default', usage: { calls: 0, month_text: '今月 12,000 トークン', line: USAGE_LINE } }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    ai_stop: async () => ({ ok: true }),
    ai_manual: async () => ({ ok: true }),
    ai_resume: async () => resumeAnswer,
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_conversations: async () => ({ ok: true, items: [{ conversation_id: 'C-old', title: '前の依頼その1', started_at: '2026-11-29 10:00', turns: 2, unfinished: true, unknown_count: 1 }] }),
    ai_open_conversation: async () => ({ ok: true, conversation_id: 'C-old', turns: openedTurns, unfinished: openedUnfinished }),
    ai_new_conversation: async () => ({ ok: true }),
    ai_conversation_report: async (gen, taskId) => ({ ok: true, report_text: `【依頼】\n前の会話の報告 ${taskId}`, outcome: { ...OUTCOME(taskId, `前の結論 ${taskId}`), status_detail: STATUS_DETAIL } }),
    ai_report_export: async () => ({ ok: true, saved: true, file: 'T1.txt' }),
    settings_view: async () => ({ ok: true, display: { font_family: '', font_stack: 'monospace', default_fonts: ['Menlo'], font_size: 14, color_scheme: 'dark', ctrl_v: 'paste', copy_on_select: true, right_click_paste: true, paste_confirm: false },
      comfort_extra: { default_legacy_ssh: false, default_encoding: 'utf-8', default_enter: 'CR', default_backspace: 'DEL', terminal_log_dir: '', terminal_log_timestamp: true, terminal_log_omit_pager: false, log_directory: '/data/logs',
        close_tab_on_disconnect: true, resize_notice_after_connect: true, devices_pane_width: 0, pane_width_min: 160, pane_width_max: 2000,
        choices: { encodings: ['utf-8'], enters: ['CR'], backspaces: ['DEL'] } },
      stages: STAGES, manual_edits: [], audit_problem: '', detection_error: '', font_choices: ['Menlo'],
      safety: [{ setting: 'safety.approval_stage', label: '承認の段階', value: stage, file: stage, saved: stage, pending: false },
        { setting: 'safety.host_key_auto_accept', label: 'ホスト鍵の自動許可', value: false, file: false, saved: false, pending: false }] }),
    protected_plan: async request => {
      const wanted = request.changes[0].value;
      const lowering = wanted === 'auto';
      if (!lowering) { stage = wanted; return { ok: true, applied: true, items: 1 }; }
      return { ok: true, applied: false, confirm: true, token: 'tok-stage', items: [{ label: '承認モード', before_text: '半自動', after_text: '自動', setting: 'safety.approval_stage' }],
        lowerings: [{ title: '安全性を下げる変更', examples: [], warning: '', notes: [], devices: '', device_count: 0, folders: '' }], moves: [] };
    },
    protected_apply: async () => { stage = 'auto'; return { ok: true }; },
  });
  h.navigator.clipboard.writeText = async text => { written.push(text); };
  const pane = h.el('ai-pane');
  const typeDraft = text => { h.el('ai-ask').value = text; h.fire('ai-ask', 'input'); };
  const withClass = (root, name) => root.querySelectorAll(`.${name}`);

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();

  // ---- 並び：入力の所が欄のいちばん最後。マイクと送信は、入力欄の枠の中
  a.equal(pane.children.at(-1).id, 'ai-request');
  const frame = h.el('ai-ask').parentNode;
  a.ok(frame.className.includes('pilot-chat-input'));
  a.ok(frame.contains(h.el('ai-voice')) && frame.contains(h.el('ai-start')));   // 2つとも入力欄の枠の中
  a.ok(h.el('ai-chat').children.some(child => child.id === 'ai-progress') && !pane.children.some(child => child.id === 'ai-progress'));   // 進み具合・答えは、上の会話の欄
  a.equal(h.el('ai-start').getAttribute('aria-label'), '送信');
  out.layout = true;

  // ---- 状況の行：3つだけ。作業の前は、選んだプロファイルの今月の使用量と呼び出し 0 回
  const statusVisible = () => h.el('ai-state-box').querySelectorAll('.cp-ai-status-item').filter(el => !el.hidden);
  a.equal(h.el('ai-state').hidden, false);
  a.equal(h.el('ai-status-calls').textContent, USAGE_LINE);
  a.equal(statusVisible().length, 3);   // 呼び出し・LLM プロファイル・承認モード
  const stateBefore = h.el('ai-state-box').textContent;
  for (const gone of ['承認単位', '承認必須', '送信先', '接続先', 'ラウンド', '推定料金']) a.ok(!stateBefore.includes(gone), gone);
  out.status = statusVisible().length;

  // ---- 承認モードの選択：入力欄のそば（状況の行）。今効いている値が出る
  a.deepEqual(h.el('ai-stage').options.map(o => o.value), ['manual', 'semi_auto', 'auto']);
  a.equal(h.el('ai-stage').value, 'semi_auto');
  a.ok(h.el('ai-state-box').contains(h.el('ai-stage')));
  // 下げる側（自動）：確認の窓が出る。まだ書かれない。やめたら選択が元に戻る
  h.el('ai-stage').value = 'auto';
  h.fire('ai-stage', 'change');
  await h.settle();
  a.equal(called(calls, 'protected_plan').length, 1);
  h.same(called(calls, 'protected_plan')[0][1], { mode: 'set', changes: [{ place: 'config.toml', setting: 'safety.approval_stage', value: 'auto' }] });
  a.equal(h.el('protect-dialog').open, true);
  a.equal(h.el('protect-title').textContent, '安全性を下げる変更の確認');
  a.equal(called(calls, 'protected_apply').length, 0);
  h.fire('protect-cancel', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_apply').length, 0);
  a.equal(h.el('ai-stage').value, 'semi_auto');   // やめたので、元の値に戻る
  out.cancelled = true;
  // もう一度下げて、「変更する」：札が protected_apply に渡り、選択が自動になる。枠とタイトルの印も直る
  h.el('ai-stage').value = 'auto';
  h.fire('ai-stage', 'change');
  await h.settle();
  h.fire('protect-apply', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_apply').length, 1);
  a.equal(called(calls, 'protected_apply')[0][1], 'tok-stage');
  a.equal(h.el('ai-stage').value, 'auto');
  a.equal(h.el('lowered-banner').hidden, false);
  a.ok(h.el('lowered-banner').textContent.includes('承認モード：自動'));
  out.lowered = true;
  // 上げる側（手動）：確認なしで、すぐ変わる
  const dialogsBefore = called(calls, 'protected_plan').length;
  h.el('ai-stage').value = 'manual';
  h.fire('ai-stage', 'change');
  await h.settle();
  a.equal(called(calls, 'protected_plan').length, dialogsBefore + 1);
  a.equal(h.el('protect-dialog').open, false);   // 確認の窓は出ない
  a.equal(h.el('ai-stage').value, 'manual');
  a.ok(!h.el('lowered-banner').textContent.includes('承認モード：自動'));
  out.raised = true;
  // Python の知らせ（ai_stage_changed）：全部のタブの印と選択が直る
  h.receive({ type: 'ai_stage_changed', stage: 'auto', label: '自動' });
  await h.settle();
  a.ok(h.el('lowered-banner').textContent.includes('承認モード：自動'));
  h.receive({ type: 'ai_stage_changed', stage: 'semi_auto', label: '半自動' });
  await h.settle();
  a.ok(!h.el('lowered-banner').textContent.includes('承認モード：自動'));
  out.stageEvent = true;

  // ---- 設定の画面の安全タブには、承認モードの選択が無い（移した旨の1行だけ）
  a.equal(h.all('#settings-stage').length, 0);
  a.ok(h.el('settings-stage-moved').textContent.includes('AI パネルの入力欄の横'));
  out.settingsMoved = true;

  // ---- 依頼：始まり・進み具合（12手順。番号が2桁でも切れない）・答え（数行）
  typeDraft('web01 の IP アドレスを調べて');
  h.fire('ai-start', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_start').length, 1);
  h.receive(STARTED('T1'));
  h.receive({ type: 'ai_progress', gen: 1, section: 'state', stage: 'semi_auto', stage_label: '半自動', unit: '1手ごと', must_off: ['危険'], profile: '偽の LLM', destination: 'sw1（192.0.2.1:22）',
    calls: 3, rounds: 3, max_rounds: 15, cost_yen: 0, unpriced_calls: 0, cost_text: '約 0.00 円', targets: [], targets_text: '', calls_line: '呼び出し 3 回（今月 12,000 トークン／上限 100,000）' });
  for (let number = 1; number <= 12; number += 1) h.receive(STEP(number, number === 10 ? 'show running-config | include interface GigabitEthernet0/0/0/1 description' : `cmd${number}`));
  await h.settle();
  a.equal(h.el('ai-user-bubble').hidden, false);
  a.equal(h.el('ai-user-bubble').textContent, '依頼');
  a.equal(h.el('ai-status-calls').textContent, '呼び出し 3 回（今月 12,000 トークン／上限 100,000）');
  a.equal(statusVisible().length, 3);
  const stateRunning = h.el('ai-state-box').textContent;
  for (const gone of ['承認単位', '承認必須', '送信先', '接続先', 'ラウンド', '推定料金', '1手ごと']) a.ok(!stateRunning.includes(gone), gone);
  const rows = h.all('#ai-steps li').filter(li => li.getAttribute('data-step') !== null);
  a.equal(rows.length, 12);
  const numbers = rows.map(li => withClass(li, 'cp-ai-step-no')[0].textContent);
  a.ok(numbers.includes('手順10') && numbers.includes('手順12'));   // 2桁でも、番号の欄に全部出る
  for (const li of rows) {
    a.equal(withClass(li, 'cp-ai-step-no').length, 1);
    const jump = withClass(li, 'cp-ai-step-jump')[0];
    a.equal(jump.tagName, 'BUTTON');
    a.equal(jump.textContent, '端末へ');   // 小さなリンク
    a.equal(withClass(li, 'cp-ai-step-command')[0].tagName, 'BUTTON');
  }
  const long = withClass(rows[9], 'cp-ai-step-command')[0];
  a.ok(long.textContent.endsWith('…') && long.textContent.length < 50);   // 長いコマンドは末尾を省く
  a.ok(long.getAttribute('title').includes('GigabitEthernet0/0/0/1 description'));   // 全文は指したときに出る
  long.click();
  await h.settle();
  a.ok(written[0].includes('show running-config | include interface GigabitEthernet0/0/0/1 description'));   // 押すとコピー
  out.steps = numbers.length;

  const finished = FINISHED('T1', ['web01 の IP は 192.0.2.11 です。', '調べたこと：コマンド 12 個（sw1）・事実 5 件', '完了条件：1 件のうち 1 件を満たしました']);
  h.receive(finished);
  await h.settle();
  a.equal(h.el('ai-answer').hidden, false);
  const lines = h.el('ai-answer-lines').querySelectorAll('p').map(el => el.textContent);
  a.deepEqual(lines, ['web01 の IP は 192.0.2.11 です。', '調べたこと：コマンド 12 個（sw1）・事実 5 件', '完了条件：1 件のうち 1 件を満たしました']);
  a.ok(lines.length <= 3);
  a.equal(h.el('ai-report-dialog').open, false);
  a.ok(!h.el('ai-answer').textContent.includes('eth0 は 192.0.2.11'));   // 根拠・表は答えには出ない（詳しいレポートにある）
  out.answerLines = lines.length;
  // 詳しいレポート：状況（状況の行から外したもの）・結論・表・根拠・完了条件が全部ある
  h.fire('ai-report-open', 'click');
  await h.settle();
  a.equal(h.el('ai-report-dialog').open, true);
  const statusText = h.el('ai-report-status').textContent;
  for (const word of ['承認単位：1手ごと', '承認必須を無効にしている項目：危険', '送信先：', 'ラウンド：3/15', '推定料金：約 0.00 円']) a.ok(statusText.includes(word), word);
  const reportText = h.el('ai-report-body').textContent;
  for (const word of ['正常', '結論', '確かめた項目', 'IP アドレスがわかっている', '192.0.2.11/24', '未解明の点', '原因は不明', '詳しい根拠', 'ip -brief addr', 'eth0 は 192.0.2.11']) a.ok(reportText.includes(word), word);
  a.equal(h.all('#ai-report-steps li').filter(li => li.getAttribute('data-step') !== null).length, 12);   // 進捗の全部の行
  a.ok(h.all('#ai-report-steps li')[0].textContent.includes('読み取り') && h.all('#ai-report-steps li')[0].textContent.includes('理由の文'));   // 分類・理由は窓の行に出る
  written.length = 0;
  h.fire('ai-report-copy', 'click');
  await h.settle();
  a.ok(written[0].startsWith('【依頼】'));
  h.fire('ai-report-export', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_report_export').length, 1);
  h.fire('ai-report-close', 'click');
  a.equal(h.el('ai-report-dialog').open, false);
  out.report = true;

  // ---- 続けての質問：前の依頼（吹き出し・進み具合・答え）が上に積まれ、今の依頼が下に出る。同じ会話の id
  typeDraft('続けて、eth1 も調べて');
  h.fire('ai-start', 'click');
  await h.settle();
  h.receive(STARTED('T2', { ask: '続けての質問', turn: 2 }));
  await h.settle();
  a.equal(h.el('ai-turns').children.length, 1);   // 前の依頼が上に積まれた
  const turn = h.el('ai-turns').children[0];
  a.ok(turn.textContent.includes('依頼') && turn.textContent.includes('web01 の IP は 192.0.2.11 です。'));
  a.equal(h.el('ai-user-bubble').textContent, '続けての質問');
  a.equal(h.el('ai-answer').hidden, true);   // 今の作業の答えはまだ
  a.equal(h.el('ai-steps').children.length, 0);   // 今の進み具合は空から
  out.stacked = true;
  // 積まれた答えの［詳しいレポート］も開ける
  withClass(turn, 'cp-ai-turn-report')[0].click();
  await h.settle();
  a.equal(h.el('ai-report-dialog').open, true);
  a.ok(h.el('ai-report-body').textContent.includes('eth0 は 192.0.2.11'));
  h.fire('ai-report-close', 'click');

  // ---- ［手動で操作］→人の番（［AI に戻す］に替わる。作業は終わらない）→戻せないときは理由→戻す
  a.equal(h.el('ai-manual').hidden, false);
  a.equal(h.el('ai-resume').hidden, true);
  h.fire('ai-manual', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_manual').length, 1);
  h.receive({ type: 'ai_human_turn', gen: 1, phase: 'start', text: '人の番です。端末を操作できます。［AI に戻す］で同じ作業を続けます' });
  await h.settle();
  a.equal(h.el('ai-manual').hidden, true);
  a.equal(h.el('ai-resume').hidden, false);
  a.equal(h.el('ai-stop').disabled, false);   // 作業は終わっていない（中止は押せる）
  a.ok(h.el('ai-notes').textContent.includes('人の番です'));
  h.fire('ai-resume', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_resume').length, 1);
  a.equal(called(calls, 'ai_resume')[0][1], 1);
  a.ok(h.el('ai-message').textContent.includes('入力途中の文字を消してから押してください'));
  a.equal(h.el('ai-resume').hidden, false);   // 戻せなかったので、人の番のまま
  resumeAnswer = { ok: true };
  h.fire('ai-resume', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_resume').length, 2);
  h.receive({ type: 'ai_human_turn', gen: 1, phase: 'end', text: '人が打ったコマンド 2 個を AI に渡しました', handed: 2, skipped: 0 });
  await h.settle();
  a.equal(h.el('ai-manual').hidden, false);
  a.equal(h.el('ai-resume').hidden, true);
  a.ok(h.el('ai-notes').textContent.includes('人が打ったコマンド 2 個を AI に渡しました'));
  h.receive({ type: 'ai_notice', gen: 1, level: 'info', text: '承認モードが「手動」から「半自動」に変わりました。次のコマンドから新しいモードで判定します' });
  await h.settle();
  a.ok(h.el('ai-notes').textContent.includes('次のコマンドから新しいモードで判定します'));
  out.humanTurn = true;
  h.receive(FINISHED('T2', ['続けての答え'], { outcome: OUTCOME('T2', '続けての答え') }));
  await h.settle();
  a.equal(h.el('ai-manual').disabled, true);

  // ---- ［新しい会話］：画面の会話を片付ける（記録は残っている）
  a.equal(h.el('ai-new-conversation').disabled, false);
  h.fire('ai-new-conversation', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_new_conversation').length, 1);
  a.equal(h.el('ai-turns').children.length, 0);
  a.equal(h.el('ai-user-bubble').hidden, true);
  a.equal(h.el('ai-answer').hidden, true);
  out.newConversation = true;

  // ---- 前の会話（再起動の後を含む）：会話が空のとき［前の会話を開く］。選ぶと並べ、続けて質問できる
  h.fire('new-tab', 'click');
  await h.settle();
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  a.equal(h.el('ai-previous').hidden, false);
  a.equal(called(calls, 'ai_conversations').length >= 1, true);
  a.equal(h.el('ai-previous-list').hidden, true);
  h.fire('ai-previous-open', 'click');
  a.equal(h.el('ai-previous-list').hidden, false);
  const pick = withClass(h.el('ai-previous-list'), 'cp-ai-previous-pick')[0];
  a.ok(pick.textContent.includes('前の依頼その1'));
  pick.click();
  await h.settle();
  a.equal(called(calls, 'ai_open_conversation').length, 1);
  a.equal(called(calls, 'ai_open_conversation')[0][2], 'C-old');
  a.equal(h.el('ai-turns').children.length, 2);
  a.ok(h.el('ai-turns').textContent.includes('前の依頼その1') && h.el('ai-turns').textContent.includes('前の結論その2'));
  a.equal(h.el('ai-previous').hidden, true);
  a.ok(h.el('ai-notes').textContent.includes('終わっていない作業があります') && h.el('ai-notes').textContent.includes('送れたか不明のコマンド 1 件'));
  a.ok(h.el('ai-notes').textContent.includes('続きからは動かしません'));
  out.previous = true;
  // 前の会話の答えの［詳しいレポート］：記録から作り直したものを Python に頼む
  withClass(h.el('ai-turns').children[1], 'cp-ai-turn-report')[0].click();
  await h.settle();
  a.equal(called(calls, 'ai_conversation_report').length, 1);
  a.equal(called(calls, 'ai_conversation_report')[0][2], 'T2');
  a.equal(h.el('ai-report-dialog').open, true);
  a.ok(h.el('ai-report-body').textContent.includes('前の結論 T2'));
  h.fire('ai-report-close', 'click');
  out.previousReport = true;
  return out;
};
