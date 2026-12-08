'use strict';
// REQ-84：承認の画面の見え方（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 送る文字がコマンドと同じなら1つだけ出す／違うときだけ「送信する文字列」に印を付ける／終了マーカーは「詳細」に畳む／各コマンドに「判定・決めたもの」のラベルが付く／
// 「パターン」を人が押すと、分類ルールの窓がその行を開く（押していないクリックは受けない）／窓から弱める変更を頼むと、確認の窓が出る。

const { installApi, called } = require('./common');

const MARKER = " ; printf '\\033]7701;commandpilot-end;0000abcd;%d\\007' $?";
const IDENT = '0123456789abcdef';
const ROW = {
  os: 'linux', ident: IDENT, file: 'linux.yaml', section: 'change', section_label: '変更', item: 'apt・apt-get install|remove|purge', note: 'パッケージの操作',
  conditions: 'コマンド：apt・apt-get\nサブコマンド：install|remove|purge', category: 'change', category_label: '変更', original: 'change', original_label: '変更',
  example: 'apt install'
};

const sendView = (command, sentCommand, differs, segments, withMarker) => ({
  command, sent_command: sentCommand, differs, segments,
  added: withMarker ? MARKER : '', added_note: withMarker ? '終了マーカー（コマンドが終わったことと終了コードを知るための printf）' : '',
  full: sentCommand + (withMarker ? MARKER : '')
});

const approval = (gen, id, views, decision = 'pattern') => ({
  type: 'ai_ask', gen, id, kind: 'approval', title: '承認が必要です', device: 'sw1', hostname: 'sw1.example', stage_label: '半自動', unit: 'ステップごと', unit_note: '',
  commands: views.map(view => view.command), send_texts: views.map(view => view.full), send_views: views, reply_to: null, reply: null,
  lines: views.map(() => ({
    label: '変更', marks: [], opaque: false, danger_words: [], llm_judgment: '', reasons: ['変更の一覧（linux.yaml）の「apt・apt-get」に当たりました'],
    decision, decision_label: decision === 'pattern' ? 'パターン' : '規則', plain: '設定を変える（変更）',
    decision_text: decision === 'pattern' ? '分類ルールの型に当たりました' : 'リダイレクト・パイプなどの決まりで決めました',
    patterns: decision === 'pattern' ? [{ os: 'linux', ident: IDENT, name: ROW.item }] : []
  })),
  heavy_read: false, need_reasons: ['変更のため'], must_off: [], batch: views.length > 1, binding_hash: `hash-${id}`,
  choices: [{ value: 'approve', label: '承認' }, { value: 'decline', label: '拒否' }]
});

module.exports = async h => {
  const a = h.assert;
  let gen = 0;
  let overridden = false;
  const calls = installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    ai_answer: async () => ({ ok: true }),
    ai_stop: async () => ({ ok: true }),
    ai_manual: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    rules_row: async (os, ident) => (ident === IDENT
      ? { ok: true, row: overridden ? { ...ROW, category: 'read', category_label: '参照系' } : ROW, oses: ['linux', 'cisco-ios'] }
      : { ok: false, code: 'not_found', message: 'その項目は、今の一覧にありません' }),
    rules_overrides: async () => ({ ok: true, oses: ['linux', 'cisco-ios'], os: 'linux', overrides: [], pending: [], errors: [], count: 0, weakening_count: 0 }),
    rules_search: async () => ({ ok: true, os: 'linux', command: '', rows: [], truncated: false }),
    rules_override_plan: async (os, ident, value) => ({
      ok: true, applied: false, confirm: true, token: 'tok-1', items: [{ place: 'rules:linux', setting: 'overrides', label: 'コマンドの分類（linux）：コマンドの分類の上書き', before_text: '（上書きなし）', after_text: 'x' }],
      lowerings: [{ title: 'コマンドの分類を軽くする（上書き）', examples: ['apt install'], warning: '警告：承認なしで送られることがあります', notes: ['linux：足す：…　変更 → 参照系'], devices: '', device_count: 0, folders: '' }],
      moves: []
    }),
    protected_apply: async () => { overridden = true; return { ok: true, applied: true, items: 1 }; },
  });
  const typeDraft = text => { h.el('ai-ask').value = text; h.fire('ai-ask', 'input'); };
  const box = h.el('ai-ask-box');
  const out = {};

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  typeDraft('apt の状態を調べて');
  h.fire('ai-start', 'click');
  await h.settle();
  h.receive({ type: 'ai_started', gen: 1, device: 'sw1', ask: '依頼', profile: '偽の LLM', destination: 'sw1', task_id: 'T1', notices: [], warnings: [], targets: [], targets_text: '' });
  await h.settle();

  // ---- 1. 同じなら1つだけ。終了マーカーは「詳細」に畳まれる。ラベルが付く
  h.receive(approval(1, 'q1', [sendView('apt-get install squid', 'apt-get install squid', false, [{ kind: 'same', text: 'apt-get install squid' }], true)]));
  await h.settle();
  const commandBlocks = box.querySelectorAll('.cp-ai-cmd-text');
  a.equal(commandBlocks.length, 1);
  a.equal(commandBlocks[0].textContent, 'apt-get install squid');
  a.equal(box.querySelectorAll('.cp-ai-send-diff').length, 0);   // 違わないので、「送信する文字列」の段は出さない
  a.ok(!box.textContent.includes('エスケープ前') && !box.textContent.includes('終了マーカー付き'));
  const detailsList = box.querySelectorAll('details');
  a.equal(detailsList.length, 1);
  a.ok(detailsList[0].open !== true);   // 畳んである
  a.ok(detailsList[0].textContent.includes('printf') && detailsList[0].textContent.includes('0000abcd'));
  const summary = detailsList[0].querySelector('summary');
  a.ok(summary !== null);   // 「詳細」の見出し
  a.equal(summary.textContent, '詳細');   // 見出しは「詳細」だけ（決定者 2026-12-09）
  a.ok(detailsList[0].textContent.includes('判定のしかた：分類ルールの型に当たりました'));
  const row = box.querySelector('.cp-ai-cmd-row');
  a.ok(!row.textContent.includes('printf'));   // コマンドの行には、マーカーは出ない
  a.ok(row.textContent.includes('設定を変える（変更）') && !row.textContent.includes('パターン'));   // やさしい言葉。「パターン」は出さない
  const patternButtons = box.querySelectorAll('.cp-ai-pattern');
  a.equal(patternButtons.length, 1);
  a.equal(patternButtons[0].textContent, '根拠を見る');
  a.ok(detailsList[0].textContent.includes('変更の一覧（linux.yaml）の「apt・apt-get」に当たりました'));   // 理由の長い文は「詳細」の中
  a.ok(!row.textContent.includes('に当たりました'));
  out.same = { commands: commandBlocks.length, diff: 0, folded: true, label: true };

  // ---- 2. 「パターン」：押していないクリックは受けない。人が押すと、窓がその行を開く
  patternButtons[0].click();
  await h.settle();
  a.equal(called(calls, 'rules_row').length, 0);
  a.ok(h.el('rules-dialog').open !== true);
  patternButtons[0].humanClick();
  await h.settle();
  a.deepEqual(called(calls, 'rules_row').map(call => call.slice(1)), [['linux', IDENT]]);   // 渡すのは機種と識別子だけ
  a.equal(h.el('rules-dialog').open, true);
  a.equal(h.el('rules-row').hidden, false);
  a.equal(h.el('rules-row-title').textContent, ROW.item);
  a.ok(h.el('rules-row-body').textContent.includes('linux.yaml') && h.el('rules-row-body').textContent.includes('apt・apt-get'));
  a.equal(h.el('rules-new').value, 'change');   // 今の分類が選ばれている
  a.ok(box.textContent.includes('承認が必要です'));   // 待っている承認は、そのまま残る
  out.opened = true;

  // ---- 3. 窓で弱める変更：人が押したときだけ頼む。確認の窓が出て、「変更する」で書く
  h.el('rules-new').value = 'read';
  h.el('rules-apply').click();
  await h.settle();
  a.equal(called(calls, 'rules_override_plan').length, 0);
  h.el('rules-apply').humanClick();
  await h.settle();
  a.deepEqual(called(calls, 'rules_override_plan').map(call => call.slice(1)), [['linux', IDENT, 'read']]);
  a.equal(h.el('protect-dialog').open, true);
  a.ok(h.el('protect-lowerings').textContent.includes('コマンドの分類を軽くする（上書き）'));
  a.ok(h.el('protect-lowerings').textContent.includes('承認なしで送られることがあります'));
  a.equal(called(calls, 'protected_apply').length, 0);   // 確認を押すまで書かない
  h.el('protect-apply').click();
  await h.settle();
  a.deepEqual(called(calls, 'protected_apply').map(call => call.slice(1)), [['tok-1']]);
  a.ok(called(calls, 'rules_row').length >= 2);   // 書いたあとに、行を引き直す
  a.ok(h.el('rules-row-body').textContent.includes('参照系'));
  out.confirmed = true;
  h.el('rules-close').click();
  a.equal(h.el('rules-dialog').open, false);

  // ---- 4. 違うときだけ印が付く。「規則」で決まった行には、パターンのボタンは出ない
  h.receive(approval(1, 'q2', [sendView('echo a;b', 'echo a b', true,
    [{ kind: 'same', text: 'echo a' }, { kind: 'removed', text: ';' }, { kind: 'changed', text: ' ' }, { kind: 'same', text: 'b' }], true)], 'rule'));
  await h.settle();
  const diff = box.querySelectorAll('.cp-ai-send-diff');
  a.equal(diff.length, 1);
  a.equal(box.querySelectorAll('.cp-ai-seg--changed').length, 1);
  a.equal(box.querySelectorAll('.cp-ai-seg--removed').length, 1);
  a.equal(box.querySelectorAll('.cp-ai-seg--changed')[0].textContent, ' ');
  a.equal(box.querySelectorAll('.cp-ai-seg--removed')[0].textContent, ';');
  a.equal(diff[0].textContent, 'echo a; b');
  a.ok(box.textContent.includes('送信する文字列'));
  a.equal(box.querySelectorAll('.cp-ai-pattern').length, 0);
  a.ok(!box.querySelector('.cp-ai-cmd-row').textContent.includes('規則'));   // 決めたものは行に出さず、説明（title）と「詳細」に出す
  a.equal(box.querySelector('.cp-ai-cmd-row .cp-ai-label').title, 'リダイレクト・パイプなどの決まりで決めました');
  out.diff = true;

  // ---- 5. 見つからない行は、窓を開かず、呼んだ側（承認の画面）に知らせる
  h.receive({ ...approval(1, 'q3', [sendView('apt-get install squid', 'apt-get install squid', false, [{ kind: 'same', text: 'apt-get install squid' }], true)]),
    lines: [{ label: '変更', marks: [], opaque: false, danger_words: [], llm_judgment: '', reasons: [], decision: 'pattern', decision_label: 'パターン',
      patterns: [{ os: 'linux', ident: 'ffffffffffffffff', name: '古い行' }] }] });
  await h.settle();
  box.querySelector('.cp-ai-pattern').humanClick();
  await h.settle();
  a.equal(h.el('rules-dialog').open, false);
  a.ok(h.el('ai-message').textContent.includes('今の一覧にありません'));
  out.missing = true;

  // ---- 6. 決定者 2026-12-09：理由が一番上・機器とホスト名は1行（未登録でも出す）・承認が要る行に印
  h.receive({ type: 'ai_ask_close', gen: 1, id: 'q3', reason: 'answered' });
  const two = [sendView('ls', 'ls', false, [{ kind: 'same', text: 'ls' }], true), sendView('testparm -sv', 'testparm -sv', false, [{ kind: 'same', text: 'testparm -sv' }], true)];
  h.receive({ ...approval(1, 'q4', two), hostname: '', need_reasons: ['2行目：分類不明のため'], need_lines: [2] });
  await h.settle();
  const text = box.textContent;
  a.ok(text.indexOf('承認が必要な理由：') < text.indexOf('機器：') && text.indexOf('機器：') < text.indexOf('ls'));
  a.ok(text.includes('機器：sw1（ホスト名：未登録）') && text.includes('承認モード：半自動（ステップごと）'));
  const rows = box.querySelectorAll('.cp-ai-cmd-row');
  a.equal(rows.length, 2);
  a.ok(!rows[0].textContent.includes('承認が要る') && rows[1].textContent.includes('← 承認が要るのはこの行'));
  a.ok(rows[1].className.includes('cp-ai-cmd-row--need'));
  out.layout = true;
  return out;
};
