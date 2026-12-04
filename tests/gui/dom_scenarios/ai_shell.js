'use strict';
// REQ-63：AI 用のシェル（まっさらな sh）と「常に承認」の画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 承認の画面：申し出があるとき語が並び、押した語が境目になる・ボタンは「一度だけ承認」「常に承認」「断る」・フォーカスなし・境目の番号だけ Python へ渡す・
// 確認の画面でやめたら承認の画面に戻る・保存できたときだけ答えを送る・申し出が無い承認は今のまま。
// 状態の帯：確かめが通らなかった理由・抜けられない文。フォルダの設定の窓：注意の文・説明の1行・2欄・覚えた一覧と「外す」。

const { installApi, called, FOLDERS, DISPLAY, EXTRA, closeSettings } = require('./common');

const WARNING = 'オンにするとユーザーのエイリアス・関数・スクリプトが有効になり、AI のコマンドで意図しないスクリプトが実行される可能性があります。';
const LLM_NOTE = 'この設定は環境変数の値を LLM に送信するものではありません。LLM に送信されるのは従来どおりコマンドの出力だけです（マスキングは適用されます）。';

const settingsView = {
  ok: true, display: DISPLAY, comfort_extra: EXTRA,
  stages: [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' }, { value: 'auto', label: '自動', description: '' }],
  safety: [{ setting: 'safety.approval_stage', value: 'semi_auto', file: 'semi_auto', pending: false },
    { setting: 'safety.host_key_auto_accept', value: false, file: false, pending: false }],
  manual_edits: [], audit_problem: '', detection_error: '',
};

const entry = (text, extra = {}) => ({ words: text.split(' '), rest: true, options: [], text, json: '{}', ...extra });

const folderView = path => ({
  ok: true, path, place: `folder:${path}`, parent: '',
  llm_profiles: { setting: 'folder.llm_profiles', own: 'inherit', saved_own: 'inherit', effective: [], file_effective: [], source: '', source_label: '全体の既定（許可しない）', pending: false },
  must_approve: ['unknown', 'outbound', 'disconnect_risk', 'dangerous'].map(item => ({ setting: `folder.must_approve.${item}`, item, label: item, own: 'inherit', saved_own: 'inherit',
    effective: true, file_effective: true, source: '', source_label: '組み込みの初期値（オン）', pending: false })),
  host_key_auto_accept: { setting: 'folder.host_key_auto_accept', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '全体の設定', pending: false },
  ai_shell_inherit_env: { setting: 'folder.ai_shell_inherit_env', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '組み込みの初期値（オフ）', pending: false },
  ai_shell_load_rc: { setting: 'folder.ai_shell_load_rc', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '組み込みの初期値（オフ）', pending: false },
  always_approve: {
    setting: 'folder.always_approve',
    own: [entry('systemctl status …', { index: 0 }), entry('journalctl -u nginx', { index: 1, rest: false })],
    inherited: [entry('uptime …', { source: '東京' })],
    waiting: [entry('lsblk …')],
    effective: [], pending: true,
  },
  ai_shell_warning: WARNING, ai_shell_llm_note: LLM_NOTE,
  available_profiles: [], manual_edits: [],
});

const LOWERING = { title: '次から承認なしで送られるようになるコマンド', examples: ['systemctl status nginx'], warning: '', notes: [], devices: 'sw1', device_count: 1, folders: '東京' };

module.exports = async h => {
  const a = h.assert;
  const result = {};
  let gen = 0;
  const alwaysPlan = { ok: true, applied: false, confirm: true, token: 'tk1', items: [{ label: '常に承認', before_text: '（なし）', after_text: 'systemctl status …' }],
    lowerings: [LOWERING], moves: [], folder: '東京', entry: 'systemctl status …' };
  let planResult = alwaysPlan;
  let applyResult = { ok: true, applied: true, items: 1, standing_saved: true };
  let answerResult = { ok: true };
  const offerAsk = (id, extra = {}) => ({
    type: 'ai_ask', gen, id, kind: 'approval', title: '承認が要ります', device: 'sw1', hostname: 'sw1.example', stage_label: '半自動', unit: '1手ごと', unit_note: '',
    commands: ['systemctl status nginx'], send_texts: ['systemctl status nginx ; printf end'], reply_to: null, reply: null,
    lines: [{ label: 'わからない', marks: [], opaque: false, danger_words: [], llm_judgment: '', reasons: ['どの一覧にも当たりません'] }],
    heavy_read: false, need_reasons: ['半自動の段階で、分類が「わからない」ので OK が要ります'], must_off: ['わからない'], batch: false, binding_hash: 'h1',
    standing_offer: { folder: '東京', words: ['systemctl', 'status', 'nginx'] }, ai_shell_note: '',
    choices: [{ value: 'approve', label: '一度だけ承認' }, { value: 'approve_always', label: '常に承認' }, { value: 'decline', label: '断る' }], ...extra,
  });
  const plainAsk = id => offerAsk(id, { standing_offer: null, choices: [{ value: 'approve', label: '承認する（OK）' }, { value: 'decline', label: '断る' }] });
  const removed = [];
  let own = folderView('東京').always_approve.own;
  const calls = installApi(h, {
    settings_view: async () => settingsView,
    device_tree: async query => ({ ok: true, folders: query ? [] : FOLDERS }),
    folder_settings: async path => {
      const view = folderView(path);
      view.always_approve.own = own;
      return view;
    },
    folder_always_remove: async (path, indexes) => { removed.push([path, indexes]); own = own.filter(item => !indexes.includes(item.index)); return { ok: true, applied: true, items: 1 }; },
    protected_plan: async () => ({ ok: true, applied: true, items: 1 }),
    protected_apply: async () => applyResult,
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    ai_answer: async () => answerResult,
    ai_always_plan: async () => planResult,
    ai_unfinished: async () => ({ ok: true, items: [] }),
  });
  await h.ready();

  // ---- フォルダの設定の窓：注意の文・説明の1行・2欄・覚えた一覧
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-safety', 'click');
  await h.settle();
  h.fire('settings-open-folder-settings', 'click');
  await h.settle();
  a.equal(h.el('folder-dialog').open, true);
  a.equal(h.el('folder-ai-env-warning').textContent, WARNING);   // 依頼書の注意の文をそのまま（オンにする欄の横）
  a.equal(h.el('folder-ai-rc-warning').textContent, WARNING);
  a.equal(h.el('folder-ai-llm-note').textContent, LLM_NOTE);
  a.equal(h.el('folder-ai-env').value, 'inherit');
  a.equal(h.el('folder-ai-rc').value, 'inherit');
  a.match(h.el('folder-ai-env-note').textContent, /現在の値：継承しない（オフ）（継承元：組み込みの初期値（オフ））/);
  const items = () => h.el('folder-always').children.map(child => child.textContent);
  a.equal(items().length, 4);
  a.match(items()[0], /systemctl status …（このフォルダ）/);
  a.match(items()[2], /uptime …（継承元：東京/);   // 引き継ぎ元が出る。外すボタンは無い
  a.match(items()[3], /lsblk …（手動で追加されたパターン。確認するまで適用されません）/);
  const removeButtons = h.el('folder-always').querySelectorAll('button');
  a.equal(removeButtons.length, 2);   // 書いてあるフォルダの件だけ「外す」がある
  a.equal(removeButtons[0].textContent, '削除');
  removeButtons[0].click();   // 外すのは確認なし：確認の窓は開かず、すぐ外す
  await h.settle();
  a.deepEqual(JSON.parse(JSON.stringify(removed)), [['東京', [0]]]);
  a.equal(h.el('protect-dialog').open, false);
  a.equal(h.el('folder-always').querySelectorAll('button').length, 1);
  a.equal(called(calls, 'protected_plan').length, 0);
  result.always = { items: items() };

  // 2欄：変えたものだけ protected_plan へ（オンにするのは Python が確認の札を返す）
  planResult = { ok: true, applied: false, confirm: true, token: 'tk-env', items: [], lowerings: [{ ...LOWERING, title: 'AI のシェルに環境変数を引き継ぐ', warning: WARNING }], moves: [] };
  h.el('folder-ai-env').value = 'true';
  h.el('folder-ai-rc').value = 'false';
  const plan = called(calls, 'protected_plan').length;
  h.fire('folder-save', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_plan').length, plan + 1);
  const sent = JSON.parse(JSON.stringify(called(calls, 'protected_plan')[plan][1]));
  a.deepEqual(sent.changes.map(item => [item.setting, item.value]), [['folder.ai_shell_inherit_env', true], ['folder.ai_shell_load_rc', false]]);
  h.fire('folder-close', 'click');
  await h.settle();

  // ---- 承認の画面：申し出があるとき
  planResult = alwaysPlan;
  closeSettings(h);
  h.fire('ai-toggle', 'click');
  await h.settle();
  h.fire('new-tab', 'click');
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  h.receive({ type: 'ai_started', gen, device: 'sw1', ask: '依頼', profile: '偽の LLM', destination: 'sw1', task_id: 'T1', notices: [], warnings: [], targets: [], targets_text: '' });
  h.receive(offerAsk('q1'));
  await h.settle();
  const askBox = h.el('ai-ask-box');
  const buttons = () => askBox.querySelectorAll('button');
  const answerButtons = () => buttons().filter(button => !button.className.includes('cp-ai-standing-word'));
  const chips = () => buttons().filter(button => button.className.includes('cp-ai-standing-word'));
  a.deepEqual(answerButtons().map(button => button.textContent), ['一度だけ承認', '常に承認', '断る']);
  a.deepEqual(chips().map(button => button.textContent), ['systemctl', 'status', 'nginx']);   // 語を1つずつ並べる
  a.ok(buttons().every(button => button.focused !== true));   // 既定のフォーカスは置かない
  a.match(askBox.textContent, /登録先フォルダ：東京/);
  a.match(askBox.textContent, /現在の範囲：このコマンドのみ/);   // 既定は行の全部
  h.advance(1000);
  chips()[1].humanClick();   // 「status」まで
  await h.settle();
  a.match(askBox.textContent, /現在の範囲：「systemctl status」まで一致すれば、以降は/);
  a.deepEqual(chips().map(button => button.className.includes('cp-ai-standing-word--same')), [true, true, false]);
  a.equal(called(calls, 'ai_answer').length, 0);   // 語を押しただけでは答えにならない
  // 作られたクリック（人が押していない）は、何も始めない
  answerButtons()[1].click();
  await h.settle();
  a.equal(called(calls, 'ai_always_plan').length, 0);

  // 「常に承認」：境目の番号（2）だけを渡す。確認の画面が開く。やめたら承認の画面に戻る
  h.advance(1000);
  answerButtons()[1].humanClick();
  await h.settle();
  const first = called(calls, 'ai_always_plan');
  a.equal(first.length, 1);
  a.deepEqual(JSON.parse(JSON.stringify(first[0].slice(1))), [gen, 'q1', 2]);   // 語の文字は渡さない（タブ・問いの ID・境目の番号だけ）
  a.equal(h.el('protect-dialog').open, true);
  a.match(h.el('protect-lowerings').textContent, /次から承認なしで送られるようになるコマンド/);
  a.match(h.el('protect-lowerings').textContent, /systemctl status nginx/);
  a.equal(called(calls, 'ai_answer').length, 0);   // まだ答えていない
  h.fire('protect-cancel', 'click');
  await h.settle();
  a.equal(h.el('protect-dialog').open, false);
  a.equal(called(calls, 'ai_answer').length, 0);
  a.deepEqual(answerButtons().map(button => button.textContent), ['一度だけ承認', '常に承認', '断る']);   // 承認の画面に戻っている
  a.ok(answerButtons().every(button => button.disabled === false));
  a.equal(called(calls, 'protected_apply').length, 0);

  // もう一度：確認で「変更する」→ 保存できたときだけ、答え approve_always を（照合値つきで）送る
  answerButtons()[1].humanClick();
  await h.settle();
  a.equal(h.el('protect-dialog').open, true);
  h.fire('protect-apply', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_apply').length, 1);
  const answers = called(calls, 'ai_answer');
  a.equal(answers.length, 1);
  a.deepEqual(JSON.parse(JSON.stringify(answers[0].slice(1))), [gen, 'q1', 'approve_always', 'h1']);
  result.alwaysSent = true;

  // 保存できなかったら（書き込みの失敗）、答えを送らない
  h.receive({ type: 'ai_ask_close', gen, id: 'q1', reason: 'answered' });
  h.receive(offerAsk('q2'));
  await h.settle();
  h.advance(1000);
  applyResult = { ok: false, code: 'write_failed', message: '書けませんでした' };
  answerButtons()[1].humanClick();
  await h.settle();
  h.fire('protect-apply', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, 1);   // 増えていない
  a.equal(answerButtons().length, 3);   // 問いは残っている

  // すでに覚えている形（確認なしで保存済み）なら、確認の画面を出さずに答える
  h.receive({ type: 'ai_ask_close', gen, id: 'q2', reason: 'answered' });
  h.receive(offerAsk('q3'));
  await h.settle();
  h.advance(1000);
  planResult = { ok: true, applied: true, saved: true, items: 0 };
  answerButtons()[1].humanClick();
  await h.settle();
  a.equal(h.el('protect-dialog').open, false);
  a.deepEqual(JSON.parse(JSON.stringify(called(calls, 'ai_answer')[1].slice(1))), [gen, 'q3', 'approve_always', 'h1']);

  // 一度だけ承認：今までの承認の答え
  h.receive({ type: 'ai_ask_close', gen, id: 'q3', reason: 'answered' });
  h.receive(offerAsk('q4'));
  await h.settle();
  h.advance(1000);
  answerButtons()[0].humanClick();
  await h.settle();
  a.deepEqual(JSON.parse(JSON.stringify(called(calls, 'ai_answer')[2].slice(1))), [gen, 'q4', 'approve', 'h1']);

  // 申し出が無い承認：語を並べず、ボタンも今のまま
  h.receive({ type: 'ai_ask_close', gen, id: 'q4', reason: 'answered' });
  h.receive(plainAsk('q5'));
  await h.settle();
  a.equal(chips().length, 0);
  a.deepEqual(answerButtons().map(button => button.textContent), ['承認する（OK）', '断る']);
  a.doesNotMatch(askBox.textContent, /常に承認/);

  // AI 用のシェルが使えない理由は、承認の画面にも出る
  h.receive({ type: 'ai_ask_close', gen, id: 'q5', reason: 'answered' });
  h.receive(offerAsk('q6', { standing_offer: null, ai_shell_note: 'AI 用のシェルに別名があります' }));
  await h.settle();
  a.match(askBox.textContent, /AI 用シェル：AI 用のシェルに別名があります/);
  h.receive({ type: 'ai_ask_close', gen, id: 'q6', reason: 'answered' });

  // ---- 状態の帯：確かめが通らなかった・抜けられない・引き継ぐ設定がオン・常に承認の印（進み具合）
  const shell = (extra = {}) => ({ type: 'ai_progress', gen, section: 'ai_shell', kind: 'ai_shell', phase: 'start', form: 'clean', started: false, problem: '', stuck: false, banner: '',
    nonce: '', inherit_env: false, load_rc: false, standing_count: 0, lines: [], ...extra });
  h.receive(shell({ problem: 'AI 用のシェルに別名があります', lines: ['AI 用のシェルを使えません：AI 用のシェルに別名があります（全部人の承認にしました）'] }));
  await h.settle();
  a.match(h.el('ai-notes').textContent, /全部人の承認にしました/);
  h.receive(shell({ phase: 'end', started: true, stuck: true, banner: 'AI 用のシェルの中です。exit で戻ります', nonce: '0a1b2c3d',
    problem: 'AI 用のシェルに別名があります',
    lines: ['AI 用のシェルを使えません：AI 用のシェルに別名があります（全部人の承認にしました）', 'AI 用のシェルの中です。exit で戻ります',
      'AI のシェルに利用者の環境変数を引き継いでいます（安全を下げた設定です）'], inherit_env: true }));
  await h.settle();
  a.match(h.el('ai-notes').textContent, /AI 用のシェルの中です。exit で戻ります/);
  a.equal(h.el('ai-state').hidden, false);
  h.receive({ type: 'ai_progress', gen, section: 'progress', number: 1, phase: 'investigate', phase_text: '調査', command: 'systemctl status nginx', category: 'read', category_label: '読み取り',
    marks: [], opaque: false, llm_judgment: '', standing: '常に承認（フォルダ「東京」）の「systemctl status …」', sent: 'sent', sent_text: '送った', result: 'done', result_text: '想定どおり', reason: '',
    log_file: 'a.log', log_chars: 6, withheld: false });
  await h.settle();
  a.match(h.all('#ai-steps li')[0].getAttribute('title'), /常に承認（フォルダ「東京」）の「systemctl status …」/);
  result.band = h.el('ai-notes').textContent;
  return result;
};
