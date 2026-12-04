'use strict';
// REQ-88：自分で打った依頼の文の全角の空白（U+3000）を、会話の吹き出しにそのまま出す（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// Python 側（ai_view.shown_own）が全角の空白を残して渡した文を、画面の JavaScript が書き換えずに吹き出しへ出すこと：
// 今の依頼の吹き出し・積んだ前の依頼の吹き出し・前の会話を開いたときの吹き出し。
// 幅のない空白・向きを変える文字は Python 側で ``\uNNNN`` に直って届くので、画面はその文字（バックスラッシュから始まる6文字）をそのまま出す。

const { installApi } = require('./common');

const FULL = '\u3000';
const ASK_NOW = `Ubuntu へ${FULL}SSH して${FULL}${FULL}IP を調べて`;
const ASK_NEXT = `続けて${FULL}eth1 も`;
const ASK_OLD = `前の依頼${FULL}その1`;
const ESCAPED = 'a\\u200bb\\u202ec';   // Python 側で直った後の文（バックスラッシュ・u・4桁の16進）

const OUTCOME = taskId => ({
  exit_code: 0, end_kind: 'completed', end_text: 'レポートを作成しました', end_badge: { text: '正常', tone: 'ok' }, stop_text: '', detail: '', task_id: taskId, notices: [], steps: [],
  report: null,
});
const STARTED = (taskId, ask, extra = {}) => ({ type: 'ai_started', gen: 1, device: 'sw1', ask, profile: '偽の LLM', destination: 'sw1（192.0.2.1:22）', task_id: taskId,
  conversation_id: 'C20261201-100000-ab12', turn: 1, notices: [], warnings: [], ...extra });
const FINISHED = (taskId, lines) => ({
  type: 'ai_finished', gen: 1, attention: '', report_text: '【依頼】', conversation_id: 'C20261201-100000-ab12', answer_lines: lines, status_detail: [], outcome: OUTCOME(taskId),
});

module.exports = async h => {
  const a = h.assert;
  const out = {};
  let gen = 0;
  installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: `a${gen}.log`, events_log: `a${gen}.events.jsonl`, lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）',
      choices: [{ id: 'default', name: '偽の LLM', usage_line: '呼び出し 0 回' }], default_id: 'default', usage: { calls: 0, month_text: '今月 0 トークン', line: '呼び出し 0 回' } }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    ai_stop: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_conversations: async () => ({ ok: true, items: [{ conversation_id: 'C-old', title: '前の依頼', started_at: '2026-11-30 10:00', turns: 1, unfinished: false, unknown_count: 0 }] }),
    ai_open_conversation: async () => ({ ok: true, conversation_id: 'C-old', turns: [
      { task_id: 'T0', ask: ASK_OLD, answer_lines: ['前の結論'], end_kind: 'completed', end_text: 'レポートを作成しました', has_report: true },
    ], unfinished: null }),
    ai_new_conversation: async () => ({ ok: true }),
  });
  const typeDraft = text => { h.el('ai-ask').value = text; h.fire('ai-ask', 'input'); };

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();

  // ---- 今の依頼の吹き出し：全角の空白がそのまま（書き換えない・つぶさない）
  typeDraft(ASK_NOW);
  h.fire('ai-start', 'click');
  await h.settle();
  h.receive(STARTED('T1', ASK_NOW));
  await h.settle();
  a.equal(h.el('ai-user-bubble').hidden, false);
  a.equal(h.el('ai-user-bubble').textContent, ASK_NOW);
  a.ok(h.el('ai-user-bubble').textContent.includes(FULL) && !h.el('ai-user-bubble').textContent.includes('\\u3000'));
  out.bubble = true;

  // ---- 積んだ前の依頼の吹き出し：続けての質問で上に積まれても、全角の空白のまま
  h.receive(FINISHED('T1', ['結論の行']));
  await h.settle();
  typeDraft(ASK_NEXT);
  h.fire('ai-start', 'click');
  await h.settle();
  h.receive(STARTED('T2', ASK_NEXT, { turn: 2 }));
  await h.settle();
  a.equal(h.el('ai-turns').children.length, 1);
  const stacked = h.el('ai-turns').children[0];
  a.ok(stacked.textContent.includes(ASK_NOW));
  a.equal(stacked.querySelectorAll('.cp-ai-bubble')[0].textContent, ASK_NOW);
  a.equal(h.el('ai-user-bubble').textContent, ASK_NEXT);
  out.stacked = true;

  // ---- Python 側で直って届いた文字（幅のない空白・向きを変える文字）は、その6文字のまま出る（画面はもう一度解釈しない）
  h.receive(FINISHED('T2', ['結論の行']));
  await h.settle();
  typeDraft('別の依頼');
  h.fire('ai-start', 'click');
  await h.settle();
  h.receive(STARTED('T3', `${ESCAPED}${FULL}d`, { turn: 3 }));
  await h.settle();
  a.equal(h.el('ai-user-bubble').textContent, `${ESCAPED}${FULL}d`);
  a.ok(!h.el('ai-user-bubble').textContent.includes('\u200b') && !h.el('ai-user-bubble').textContent.includes('\u202e'));
  out.escaped = true;

  // ---- 承認の画面：名前を登録のアドレスに置き換えたときの行と、AI の案の見出し（置き換えなければ、今までの見出し）
  const hopApproval = (id, hop) => ({
    type: 'ai_ask', gen: 1, id, kind: 'approval', title: '承認が必要です', device: 'sw1', hostname: 'sw1.example', stage_label: '半自動', unit: 'ステップごと', unit_note: '',
    commands: ['ssh -l ubuntu 192.0.2.20'], send_texts: ['ssh -l ubuntu 192.0.2.20'], reply_to: null, reply: null,
    send_views: [{ command: 'ssh -l ubuntu 192.0.2.20', sent_command: 'ssh -l ubuntu 192.0.2.20', differs: false, segments: [{ kind: 'same', text: 'ssh -l ubuntu 192.0.2.20' }], added: '', added_note: '', full: 'ssh -l ubuntu 192.0.2.20' }],
    lines: [{ label: '変更', marks: [], opaque: false, danger_words: [], llm_judgment: '', reasons: ['乗り込みのため'], decision: 'rule', decision_label: '規則', patterns: [] }],
    heavy_read: false, need_reasons: ['乗り込みのため'], must_off: [], batch: false, binding_hash: 'hash-' + id,
    choices: [{ value: 'approve', label: '承認' }, { value: 'decline', label: '拒否' }],
    hop: { source: 'sw1', dest: 'Ubuntu', dest_folder: '本番', ai_proposal: 'ssh Ubuntu', route_order: '', route_a: '', hostkey_note: '', added: ['ユーザー'], skipped: [], ...hop },
  });
  const box = h.el('ai-ask-box');
  h.receive(hopApproval('q1', { user_added: true, host_replaced: 'Ubuntu → 192.0.2.20' }));
  await h.settle();
  const replacedText = box.textContent;
  a.ok(replacedText.includes('行き先の名前を、機器一覧に登録したアドレスに置き換えました：Ubuntu → 192.0.2.20'));
  a.ok(replacedText.includes('AI の案（アドレスに置き換える前）：') && !replacedText.includes('AI の案（ユーザーを足す前）：'));
  a.ok(replacedText.includes('ssh Ubuntu') && replacedText.includes('ssh -l ubuntu 192.0.2.20'));   // AI の案と、実際に送る文の両方
  h.receive({ type: 'ai_ask_close', gen: 1, id: 'q1' });
  await h.settle();
  h.receive(hopApproval('q2', { user_added: true, host_replaced: '' }));
  await h.settle();
  const plainText = box.textContent;
  a.ok(!plainText.includes('置き換えました') && plainText.includes('AI の案（ユーザーを足す前）：'));
  out.hopReplaced = true;

  // ---- 前の会話を開いたときの吹き出し
  h.fire('ai-new-conversation', 'click');
  await h.settle();
  h.fire('new-tab', 'click');
  await h.settle();
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  h.fire('ai-previous-open', 'click');
  h.el('ai-previous-list').querySelectorAll('.cp-ai-previous-pick')[0].click();
  await h.settle();
  a.equal(h.el('ai-turns').children.length, 1);
  a.equal(h.el('ai-turns').children[0].querySelectorAll('.cp-ai-bubble')[0].textContent, ASK_OLD);
  out.previous = true;
  return out;
};
