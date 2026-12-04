'use strict';
// REQ-83：変更の依頼の報告の［端末に入れる］と、変更の依頼の知らせの行（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 報告の「次にできること」のコードの囲みに、一覧にあるものだけ［端末に入れる］が出る・AI の操作中・承認や質問の待ちの間は押せない・押すと入れる口が
// 文字だけで呼ばれ、打鍵の口には何も送らない（Enter が送られない）・見出しは並びの値から出る・変更の依頼の知らせの行が出る。

const { installApi } = require('./common');

const COMMAND = 'sudo apt-get install squid';
const HEADS = { conclusion: '結論', table: '確かめた項目', unknowns: '未解明の点', next: '次にできること', hops: '乗り込みの記録', detail: '詳しい根拠' };

const LAYOUT = (more = {}) => ({
  note: '', intro: 'この AI は調べるだけで、機器は何も変えていません。確かめた結果と、次にできることを示します。', heads: HEADS, is_change: true, commands: [COMMAND],
  conclusion: 'squid は入っていません。入れられる見込みです。',
  columns: ['項目', '結果', '分かった値', '根拠'],
  rows: [{ id: 'C1', item: 'squid が入っているか', status: 'met', status_text: '達成', tone: 'ok', value: '入っていない', steps: [1], steps_text: '手順1' }],
  unknowns: [],
  next_steps: [`sudo の権限が要ります。次のコマンドで入ります。\n\`\`\`\n${COMMAND}\n\`\`\``, '設定の確認\n```\nls -l /etc/squid\n```', '設定は `/etc/squid/squid.conf` にあります。'],
  hops: [], evidence: [],
  criteria: [{ id: 'C1', text: 'squid が入っているか', status: 'met', status_text: '達成', tone: 'ok' }],
  ...more,
});

const FINISHED = layout => ({
  type: 'ai_finished', gen: 1, attention: '', report_text: '【レポート】\n終了状態：レポートを作成しました（終了コード 0）',
  outcome: {
    exit_code: 0, end_kind: 'completed', end_text: 'レポートを作成しました', end_badge: { text: '正常', tone: 'ok' }, stop_text: '', detail: '', task_id: 'T1', notices: [], steps: [],
    report: { layout, conclusion: 'squid は入っていません', made_by: 'llm', stopped_by_limit: false, intro: layout.intro, task_id: 'T1' },
  },
});

module.exports = async h => {
  const a = h.assert;
  const inserted = [];
  let insertAnswer = { ok: true };
  const calls = installApi(h, {
    connect: async () => ({ ok: true, generation: 1, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: 'T1', log_state: 'recording' }),
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    ai_stop: async () => ({ ok: true }),
    ai_manual: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_insert_command: async (gen, text) => { inserted.push([gen, text]); return insertAnswer; },
  });
  const body = h.el('ai-report-body');
  const result = {};
  const insertButtons = () => body.querySelectorAll('.cp-ai-code-insert');
  const typedKeys = () => calls.filter(call => call[0] === 'send_input').map(call => call[2]);

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  h.el('ai-ask').value = 'squid をインストールして';
  h.fire('ai-ask', 'input');
  h.fire('ai-start', 'click');
  await h.settle();
  h.receive({ type: 'ai_started', gen: 1, device: 'sw1', ask: '依頼', profile: '偽の LLM', destination: 'sw1（192.0.2.1:22）', task_id: 'T1', notices: [], warnings: [] });

  // ---- 変更の依頼の知らせの行：最初に出る（整理の前は空。整理のあとに文が入る）
  h.receive({ type: 'ai_progress', gen: 1, section: 'request', ask: '依頼', device: 'sw1', profile: '偽の LLM', purpose: '', conditions: [], kind: 'investigate', notice: '' });
  await h.settle();
  a.ok(!h.el('ai-notes').textContent.includes('調べるだけで、変更はしません'));
  h.receive({ type: 'ai_progress', gen: 1, section: 'request', ask: '依頼', device: 'sw1', profile: '偽の LLM', purpose: 'squid を入れられるかを確かめ、入れる手順を示す', conditions: ['手順を示せる'], kind: 'change',
    notice: 'この AI は調べるだけで、変更はしません。確かめた結果と手順を示します' });
  await h.settle();
  const notice = h.el('ai-notes').querySelectorAll('.cp-ai-request-notice');   // REQ-86：知らせは、状況の行ではなく会話の欄に出る
  a.equal(notice.length, 1);
  a.equal(notice[0].textContent, 'この AI は調べるだけで、変更はしません。確かめた結果と手順を示します');
  a.equal(h.el('ai-state').hidden, false);
  result.notice = notice[0].textContent;

  // ---- 報告：見出しは並びの値から出る。一覧にあるコードの囲みだけに［端末に入れる］。行内のコード・一覧に無い囲みには付かない
  h.receive(FINISHED(LAYOUT()));
  await h.settle();
  h.fire('ai-report-open', 'click');   // 報告は、詳しいレポートの窓で開く（REQ-86）。開いている間は、新しい報告で描き直される
  await h.settle();
  a.equal(h.el('ai-report-dialog').open, true);
  const heads = body.querySelectorAll('.cp-ai-report-head').map(el => el.textContent);
  a.deepEqual(heads, ['結論', '確かめた項目', '未解明の点', '次にできること']);
  a.equal(insertButtons().length, 1);
  a.equal(insertButtons()[0].textContent, '端末に入れる');
  a.ok(insertButtons()[0].parentNode.textContent.includes(COMMAND));
  a.equal(body.querySelectorAll('.cp-ai-code').length, 2);   // 囲みは2つ（一覧にある1つ・無い1つ）。ボタンは一覧にある方だけ
  a.equal(body.querySelectorAll('.cp-ai-code-copy').length, 2);   // ［コピー］は、どちらにもある
  a.equal(insertButtons()[0].disabled, false);
  result.heads = heads;

  // 見出しは、並びの値から出す（値を変えると変わる）
  h.receive(FINISHED(LAYOUT({ heads: { ...HEADS, next: '別の見出し' } })));
  await h.settle();
  a.deepEqual(body.querySelectorAll('.cp-ai-report-head').map(el => el.textContent), ['結論', '確かめた項目', '未解明の点', '別の見出し']);
  result.headFromLayout = true;

  // 調査の報告（変更でない）：ボタンは出ない（一覧が空）
  h.receive(FINISHED(LAYOUT({ is_change: false, commands: [], heads: { ...HEADS, next: '推奨する次の対応' } })));
  await h.settle();
  a.equal(insertButtons().length, 0);
  a.equal(body.querySelectorAll('.cp-ai-code-copy').length, 2);
  // 変更の依頼でも、一覧が空ならボタンは出ない
  h.receive(FINISHED(LAYOUT({ commands: [] })));
  await h.settle();
  a.equal(insertButtons().length, 0);
  h.receive(FINISHED(LAYOUT()));
  await h.settle();
  a.equal(insertButtons().length, 1);

  // ---- AI の操作中は押せない。終わったら押せる。押せない間に押しても、口は呼ばれない
  h.receive({ type: 'title', gen: 1, title: 'sw1 - SSH [AI 操作中]', ai_turn: true });
  await h.settle();
  a.equal(insertButtons()[0].disabled, true);
  insertButtons()[0].click();
  await h.settle();
  a.equal(inserted.length, 0);
  result.blockedInAiTurn = true;
  h.receive({ type: 'title', gen: 1, title: 'sw1 - SSH', ai_turn: false });
  await h.settle();
  a.equal(insertButtons()[0].disabled, false);

  // ---- 承認や質問を待っている間は押せない。答えたら押せる
  h.receive({ type: 'ai_ask', gen: 1, id: 'q3', kind: 'limit', title: '上限に来ました', limit: 'per_task', limit_text: '1作業あたりの回数：上限 30・今 30', can_wait: false,
    max_wait_seconds: null, note: '待っても空かない上限です', guidance: { file: 'llm-usage.toml', item: '[limits] per_task', text: '上限を上げるには…' },
    choices: [{ value: 'stop', label: 'やめて報告する' }] });
  await h.settle();
  a.equal(insertButtons()[0].disabled, true);
  h.receive({ type: 'ai_ask_close', gen: 1, id: 'q3' });
  await h.settle();
  a.equal(insertButtons()[0].disabled, false);
  result.blockedInAsk = true;

  // ---- 押すと、入れる口が「文字だけ」で呼ばれる。打鍵の口には何も送られない（Enter が送られない）
  const keysBefore = typedKeys().length;
  insertButtons()[0].click();
  await h.settle();
  a.deepEqual(inserted, [[1, COMMAND]]);
  a.equal(typedKeys().length, keysBefore);   // 打鍵の口（send_input）は呼ばれない
  a.ok(!typedKeys().some(text => typeof text === 'string' && (text.includes('\r') || text.includes('\n'))));
  a.ok(h.el('ai-message').textContent.includes('Enter を押してください'));
  a.equal(h.el('ai-message').className.includes('error'), false);
  result.inserted = inserted.length;

  // ---- 入れる口が断ったら、その理由を AI の欄に出す
  insertAnswer = { ok: false, code: 'waiting', message: 'AI の欄で承認や質問を待っているので、端末に入れません。先に答えてください' };
  insertButtons()[0].click();
  await h.settle();
  a.equal(inserted.length, 2);
  a.ok(h.el('ai-message').textContent.includes('端末に入れません') && h.el('ai-message').className.includes('error'));
  result.refused = true;

  // ---- 切断されたら押せない
  h.receive({ type: 'closed', gen: 1, reason: 'disconnected', message: '切断されました', close_tab: false });
  await h.settle();
  const after = insertButtons();
  a.ok(after.length === 0 || after[0].disabled === true);
  result.disconnected = true;
  return result;
};
