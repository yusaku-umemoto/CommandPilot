'use strict';
// 設定の窓の「AI」タブ（REQ-57）の画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 左に一覧・右に選んだプロファイル／形式を変えると欄が変わる（CLI は接続先・送り方・キーの枠を隠し、CLI の場所などを出す）／http:// の警告／
// 確かめの窓（はい／いいえ・3択・送る／送らない）のボタンと最初のフォーカス・押した答えを Python へ返す・Esc は取りやめ／
// キーの入力欄は保存・削除・断ったあとに空になる／接続テストの結果の行／「役割の設定を保存」は AI タブだけで見える／役割ごとのプロファイルの欄。

const { DISPLAY, EXTRA, installApi, called, closeSettings } = require('./common');

const OTHER = '3'.repeat(32);
const SAFETY = [
  { setting: 'safety.approval_stage', label: '承認の段階', value: 'semi_auto', file: 'semi_auto', saved: 'semi_auto', pending: false },
  { setting: 'safety.host_key_auto_accept', label: 'ホスト鍵の自動許可', value: false, file: false, saved: false, pending: false },
];
const STAGES = [{ value: 'semi_auto', label: '半自動', description: '' }];
const FORMAT_FIELDS = {
  'chat-completions': ['base_url', 'auth_header', 'max_output_tokens', 'max_tokens_name', 'thinking', 'query', 'api_key'],
  'responses': ['base_url', 'auth_header', 'max_output_tokens', 'max_tokens_name', 'thinking', 'query', 'api_key'],
  'anthropic-messages': ['base_url', 'max_output_tokens', 'thinking', 'api_key'],
  'custom-http-json': ['custom_url', 'custom_auth', 'custom_headers', 'custom_body', 'answer_path', 'max_output_tokens', 'api_key'],
  'codex-cli': ['cli_path', 'timeout_seconds', 'cli_effort', 'codex_note', 'cli_login_note'],
  'claude-code-cli': ['cli_path', 'timeout_seconds', 'cli_effort', 'cli_login_note'],
};
const WIRE = { auth_header: 'bearer', max_output_tokens: '', max_tokens_name: '', thinking: 'off', thinking_name: '', thinking_on: '', thinking_off: '', query: '',
  custom_url: '', custom_auth: 'bearer', custom_headers: '', custom_body: '', answer_path: '', cli_path: '', timeout_seconds: '', cli_effort: '' };
const pair = (value, label) => ({ value, label });
const CHOICES = {
  format: [pair('chat-completions', 'OpenAI 互換'), pair('responses', 'OpenAI Responses'), pair('anthropic-messages', 'Claude（Anthropic Messages）'),
    pair('custom-http-json', 'カスタム HTTP JSON'), pair('codex-cli', 'Codex CLI'), pair('claude-code-cli', 'Claude Code CLI')],
  auth: [pair('bearer', 'Authorization: Bearer'), pair('api-key', 'api-key（Azure OpenAI）')],
  thinking: [pair('off', 'OFF'), pair('on', 'ON')],
  custom_auth: [pair('bearer', 'Authorization: Bearer'), pair('none', 'なし（キーを送らない）')],
  template: [pair('openai', 'OpenAI'), pair('custom', '独自 API')],
  cli_effort: { 'claude-code-cli': [pair('', '既定（指定を付けない）'), pair('low', 'low'), pair('max', 'max')], 'codex-cli': [pair('', '既定（指定を付けない）'), pair('low', 'low')] },
};
const HINTS = { 'chat-completions': '既定（https://api.openai.com/v1）', responses: '既定（https://api.openai.com/v1）', 'anthropic-messages': '既定（https://api.anthropic.com）',
  'custom-http-json': '', 'codex-cli': '', 'claude-code-cli': '' };

const ROLES = {
  error: '', note: '機器に結び付かない流れ（ログ名の規則など）では、役割の設定を当てず、AI の欄で選んだプロファイルを使います',
  main_option: 'AI の欄で選んだプロファイル（既定）', part_default_option: '役割の設定に従う（既定）', missing_label: '（見つかりません）', warnings: ['[llm] fast_profile の値がプロファイルの id の形ではないので、この行は使いません'],
  choices: [{ id: 'default', name: '既定' }, { id: OTHER, name: '速いほう' }],
  rows: [{ role: 'fast', label: 'fast（量の多い簡単な仕事：依頼の整理・出力の読み取り・読み取りの判定）', value: '', missing: false },
    { role: 'strong', label: 'strong（考える仕事：次の一手・報告）', value: 'default', missing: false }],
  parts: [{ name: 'intake', label: '依頼の整理', role: 'fast', value: '', missing: false }, { name: 'next_step', label: '次の一手', role: 'strong', value: OTHER, missing: false }],
};

// 「上限」の区切り（REQ-62）：トークン数が返らない接続（費用・トークンは選べない）の例
const limitProfile = (over = {}) => ({
  profile_id: 'default', profile_name: '既定', api_format: 'custom-http-json', model: 'gpt-x', local_llm: false,
  tokens: { reported: false, source: 'inferred', source_text: '形式から推した', text: 'トークン数：返らない（形式から推した）' },
  price: null, price_text: '単価：分からない',
  choices: [
    { kind: 'yen', label: '費用', available: false, reason: 'トークン数が返らないため' },
    { kind: 'tokens', label: 'トークン', available: false, reason: 'トークン数が返らないため' },
    { kind: 'calls', label: '回数', available: true, reason: null },
    { kind: 'none', label: '縛らない', available: true, reason: null },
  ],
  limit_kind: 'calls', limit_kind_label: '回数', limit_kind_written: false, limit_value: 3000,
  written: { yen: null, tokens: null, calls: null },
  context: { tokens: null, source: null, source_text: null, written: null, max_input_chars: 60000, head_chars: 4000, tail_chars: 8000,
    text: '読める量：分からない（1回の入力の上限は今までどおり 60,000文字）' },
  problem: null, yen_per_usd: 150,
  usage: { profile: { calls: 42, tokens: 0, cost_yen: 0 }, pc: { calls: 50, tokens: 0, cost_yen: 0 }, line: '今月 42回／3,000回', pc_line: 'PC 全体：今月 50回・0トークン・0円' },
  ...over,
});
const LIMITS = { editable: true, note: '', profile: limitProfile(), kind_names: {}, title: '上限（このプロファイルの縛り方と、1回の入力の上限）',
  fx_note: '為替は全部のプロファイルに効きます', fx_default: 150 };
let limitsNow = LIMITS;   // 画面が読む「上限」の中身（場面ごとに差し替える）
// 「PC 内の LLM」の印（REQ-72）。保護された設定：付けるときは protected_plan の確認の札、外すときは確認なし
const LOCAL = { editable: true, profile_id: 'default', effective: false, pending: false, note: '', title: '送り先の種類（資料の送信）',
  label: 'このプロファイルは、この PC の中の LLM（PC 内）', help: '付けると、資料の確認の画面の既定が原文になります', warning: '警告：…',
  pending_text: '設定ファイルでは PC 内ですが、確認するまで適用されません', place: 'llm-profile:default', setting: 'local_llm' };
let localNow = LOCAL;

const viewOf = (selected, saved = { name: '既定', model: 'gpt-x', format: 'chat-completions', baseUrl: '' }) => ({
  error: null, profiles_saved: true, active_id: 'default', selected_id: selected, storage_note: '',
  profiles: [
    { id: 'default', name: '既定', format_label: 'OpenAI 互換', in_use: true, has_key: true, selected: selected === 'default', line: '', title: '▶ 既定', detail: 'OpenAI 互換 · 既定' },
    { id: OTHER, name: '速いほう', format_label: 'Claude', in_use: false, has_key: false, selected: selected === OTHER, line: '', title: '   速いほう', detail: 'Claude · キー未設定' },
  ],
  editor: selected === 'default'
    ? { id: 'default', name: saved.name, api_format: saved.format, model: saved.model, base_url: saved.baseUrl, base_url_hint: HINTS[saved.format], saved: true, in_use: true, wire: { ...WIRE } }
    : { id: OTHER, name: '速いほう', api_format: 'anthropic-messages', model: 'claude-x', base_url: '', base_url_hint: HINTS['anthropic-messages'], saved: true, in_use: false, wire: { ...WIRE } },
  key: { status: 'saved', text: '保存済み …WXYZ', saved: true }, key_shown: true, key_note: '保存先：Mac キーチェーン・名前 CommandPilot/LLM/default/APIKey。保存・削除のあと、入力欄は空になります',
  store_name: 'Mac キーチェーン', format_fields: FORMAT_FIELDS, base_url_hints: HINTS, choices: CHOICES, default_template: 'custom',
  cli_login_note: 'この形式は CLI のログインを使います。キーは使いません', codex_note: '利用者の config.toml は読みません。', http_warning: 'http:// の接続先です。通信は暗号化されません。',
  http_remote_note: '今の版は localhost 以外の http:// へは送りません', roles: ROLES, limits: limitsNow, local: localNow,
});

const confirmOf = (kind, body, extra = {}) => {
  const three = ['overwrite', 'add', 'duplicate'].includes(kind);
  const choices = three ? [pair('new', '新しいプロファイルとして保存'), pair('overwrite', '書き換える'), pair('cancel', 'キャンセル')]
    : kind === 'check' ? [pair('send', '送る'), pair('dont_send', '送らない')] : [pair('yes', 'はい'), pair('no', 'いいえ')];
  return { kind, token: `tok-${kind}`, title: kind === 'check' ? 'AI 接続テスト' : 'LLM のプロファイル', body, choices, focus: three ? 'new' : kind === 'check' ? 'dont_send' : 'no', ...extra };
};

module.exports = async h => {
  const a = h.assert;
  let nextSave = { ok: true, message: '保存しました', message_ok: true, view: viewOf('default') };
  let nextSelect = { ok: true, view: viewOf(OTHER) };
  let nextKey = { ok: true, message: 'Mac キーチェーンに保存しました', message_ok: true, clear_key: true, view: viewOf('default'), keep_edits: true };
  let nextAnswer = { ok: true };
  let nextCheck = { ok: true, confirm: confirmOf('check', '確認の文') };
  let nextCheckAnswer = { ok: true, check_line: '送っています…', check_ok: null, sending: true };
  let cliCheckAnswer = () => ({ ok: true, cli_ok: true, cli_line: '使えます：/opt/lab/claude（版：2.0.1）' });
  const calls = installApi(h, {
    settings_view: async () => ({ ok: true, safety: SAFETY, stages: STAGES, config_file: '/s/config.toml', manual_edits: [], audit_problem: '', detection_error: '',
      display: DISPLAY, comfort_extra: EXTRA }),
    llm_profiles_view: async () => ({ ok: true, view: viewOf('default') }),
    llm_profile_select: async () => nextSelect,
    llm_profile_save: async () => nextSave,
    llm_profile_add: async () => ({ ok: true, message: '追加しました', message_ok: true, view: viewOf('default'), focus: 'name' }),
    llm_profile_duplicate: async () => ({ ok: true, message: '複製しました', message_ok: true, view: viewOf('default') }),
    llm_profile_delete: async () => ({ ok: true, message: '既定のプロファイルは削除できません', message_ok: false }),
    llm_profile_use: async () => ({ ok: true, message: '既定です', message_ok: true, view: viewOf('default') }),
    llm_profile_answer: async () => nextAnswer,
    llm_key_save: async () => nextKey,
    llm_key_delete: async () => ({ ok: true, confirm: confirmOf('key_delete', 'キーを削除しますか？'), clear_key: true }),
    llm_check: async () => nextCheck,
    llm_choose_cli: async () => ({ ok: true, path: '/opt/lab/claude' }),
    llm_cli_check: async (format, path) => cliCheckAnswer(format, path),
    comfort_save: async values => ({ ok: true, display: { ...DISPLAY, ...values, font_stack: 'monospace', default_fonts: ['Menlo'] } }),
    llm_roles_save: async () => ({ ok: true, message: '役割の設定を保存しました', view: viewOf('default') }),
    llm_limits_save: async () => ({ ok: true, message: '上限を保存しました（次の依頼から効きます）', message_ok: true, view: viewOf('default'), keep_edits: true }),
    protected_plan: async request => (request.changes.some(change => change.value === true || change.value === 'auto')
      ? { ok: true, applied: false, confirm: true, token: 'tok-local', items: [], lowerings: [{ title: '外部の LLM を PC 内として扱う', examples: [], warning: '警告：…', notes: ['資料の既定が原文になります'], devices: '', device_count: 0, folders: '' }], moves: [] }
      : { ok: true, applied: true, items: 1 }),
    protected_apply: async () => ({ ok: true }),
  });
  await h.ready();
  const result = {};
  const flags = name => h.all('[data-llm-field]').filter(el => el.dataset.llmField === name).map(el => !el.hidden);
  const shown = name => flags(name).length > 0 && flags(name).every(Boolean);
  const hidden = name => flags(name).length > 0 && flags(name).every(flag => !flag);
  const dialogButtons = () => h.el('llm-confirm-buttons').children;
  const setFormat = value => { h.el('llm-api-format').value = value; h.fire('llm-api-format', 'change'); };

  // ---- 開く：読むだけ（api は llm_profiles_view だけ）。左に一覧・右に選んだプロファイル。保存のボタンは、下の［保存］の1つだけ（REQ-81 件23）
  h.fire('settings-open', 'click');
  await h.settle();
  a.equal(h.all('[data-settings-save]').length, 0);
  h.fire('settings-tab-ai', 'click');
  await h.settle();
  a.equal(h.el('settings-save-all').hidden, false);
  h.fire('settings-tab-safety', 'click');
  h.fire('settings-tab-ai', 'click');
  a.equal(called(calls, 'llm_profiles_view').length, 1);   // 開いたときに1回だけ読む（タブを行き来しても、打ちかけを消さない）
  a.deepEqual(calls.filter(call => call[0].startsWith('llm_') && call[0] !== 'llm_profiles_view'), []);   // 読んだだけ。書く口は呼んでいない
  const rows = h.all('#llm-profile-rows tr');
  a.equal(rows.length, 2);
  a.ok(rows[0].textContent.includes('▶ 既定') && rows[0].textContent.includes('OpenAI 互換 · 既定') && rows[1].textContent.includes('Claude · キー未設定'));
  a.equal(rows[0].getAttribute('aria-selected'), 'true');
  a.equal(h.el('llm-name').value, '既定');
  a.equal(h.el('llm-model').value, 'gpt-x');
  a.equal(h.el('llm-api-format').value, 'chat-completions');
  a.equal(h.el('llm-base-url').placeholder, '既定（https://api.openai.com/v1）');   // 接続先が空なら薄い文字
  a.equal(h.el('llm-key-state').textContent, '保存済み …WXYZ');
  a.equal(h.el('llm-use').textContent, '既定です');
  a.equal(h.el('llm-use').disabled, true);
  a.equal(h.el('llm-storage-note').hidden, true);
  a.equal(h.el('llm-key-input').type, 'password');
  result.opened = { rows: rows.length, name: h.el('llm-name').value };

  // ---- 形式を変えると欄が変わる（形式ごとの表のとおり）
  a.ok(shown('base_url') && shown('auth_header') && shown('api_key') && hidden('cli_path') && hidden('custom_url') && hidden('cli_login_note'));
  a.equal(h.el('llm-wire-pane').hidden, false);
  setFormat('claude-code-cli');
  a.ok(hidden('base_url') && hidden('api_key') && shown('cli_path') && shown('timeout_seconds') && shown('cli_effort') && shown('cli_login_note') && hidden('codex_note'));
  a.equal(h.el('llm-wire-pane').hidden, true);   // CLI の形式には送り方の細かい設定が無い
  a.equal(h.el('llm-key-box').hidden, true);   // キーの欄は隠す（かわりに CLI のログインの注記）
  a.deepEqual(h.el('llm-cli-effort').options.map(o => o.value), ['', 'low', 'max']);
  setFormat('codex-cli');
  a.ok(shown('codex_note') && shown('cli_path'));
  a.deepEqual(h.el('llm-cli-effort').options.map(o => o.value), ['', 'low']);
  setFormat('custom-http-json');
  a.ok(shown('custom_url') && shown('custom_auth') && shown('custom_headers') && shown('custom_body') && shown('answer_path') && hidden('base_url') && shown('api_key') && hidden('cli_path'));
  a.equal(h.el('llm-wire-pane').hidden, false);
  setFormat('anthropic-messages');
  a.ok(shown('base_url') && hidden('auth_header') && shown('thinking') && hidden('query') && hidden('max_tokens_name'));
  a.equal(h.el('llm-base-url').placeholder, '既定（https://api.anthropic.com）');
  setFormat('chat-completions');
  a.ok(shown('auth_header') && shown('query') && shown('max_tokens_name'));
  result.formats = { cliKeyBoxHidden: true };

  // ---- http:// の警告
  const warning = h.el('llm-http-warning');
  const typeUrl = value => { h.el('llm-base-url').value = value; h.fire('llm-base-url', 'input'); };
  typeUrl('https://example.invalid/v1');
  a.equal(warning.hidden, true);
  typeUrl('http://localhost:11434/v1');
  a.equal(warning.hidden, false);
  a.ok(warning.textContent.includes('http:// の接続先です') && !warning.textContent.includes('今の版は'));
  typeUrl('HTTP://llm-gw01.example.invalid:8000');
  a.ok(warning.textContent.includes('今の版は localhost 以外の http:// へは送りません'));
  typeUrl('http://[::1]:9000/x');
  a.ok(!warning.textContent.includes('今の版は'));
  setFormat('custom-http-json');
  h.el('llm-custom-url').value = 'http://127.0.0.1:9000/ask';
  h.fire('llm-custom-url', 'input');
  a.equal(warning.hidden, false);   // custom は送り先の URL を見る
  h.el('llm-custom-url').value = 'https://example.invalid/ask';
  h.fire('llm-custom-url', 'input');
  a.equal(warning.hidden, true);
  setFormat('claude-code-cli');
  typeUrl('http://x.invalid');
  a.equal(warning.hidden, true);   // CLI の形式は接続先を使わない
  setFormat('chat-completions');
  typeUrl('');
  result.http = true;

  // ---- 別のプロファイルを選ぶ：保存していない変更があるとき Python が確かめを返す。いいえ → そのまま。はい → 選ぶ
  nextSelect = { ok: true, confirm: confirmOf('discard', '保存していない変更があります。変更を捨てて、別のプロファイルを選びますか？') };
  h.el('llm-model').value = '打ちかけ';
  rows[1].click();
  await h.settle();
  a.equal(h.el('llm-confirm-dialog').open, true);
  a.equal(h.el('llm-confirm-body').textContent, '保存していない変更があります。変更を捨てて、別のプロファイルを選びますか？');
  a.deepEqual(dialogButtons().map(b => b.textContent), ['はい', 'いいえ']);
  a.equal(dialogButtons()[1].focused, true);   // 安全なほう（いいえ）が最初のフォーカス
  dialogButtons()[1].click();
  await h.settle();
  a.equal(h.el('llm-confirm-dialog').open, false);
  a.deepEqual(called(calls, 'llm_profile_answer').at(-1).slice(1, 3), ['tok-discard', 'no']);
  a.equal(h.el('llm-model').value, '打ちかけ');   // 入れた値はそのまま
  nextAnswer = { ok: true, view: viewOf(OTHER) };
  rows[1].click();
  await h.settle();
  dialogButtons()[0].click();
  await h.settle();
  a.deepEqual(called(calls, 'llm_profile_answer').at(-1).slice(1, 3), ['tok-discard', 'yes']);
  a.equal(h.el('llm-name').value, '速いほう');
  a.equal(h.el('llm-api-format').value, 'anthropic-messages');
  a.equal(h.el('llm-use').textContent, '既定にする');
  a.equal(h.el('llm-use').disabled, false);
  nextAnswer = { ok: true };
  nextSelect = { ok: true, view: viewOf('default') };
  h.all('#llm-profile-rows tr')[0].click();
  await h.settle();
  a.equal(h.el('llm-name').value, '既定');
  const selectCall = called(calls, 'llm_profile_select').at(-1);
  a.equal(selectCall[1], OTHER);   // 今選んでいる id と、入れた値と、選びたい id を渡す
  a.equal(selectCall[3], 'default');
  a.equal(selectCall[2].name, '速いほう');

  // ---- 保存の3択：最初のフォーカスは「新しいプロファイルとして保存」。押した答えと入れた値を Python へ返す。Esc はキャンセル
  nextSave = { ok: true, confirm: confirmOf('overwrite', '「既定」を書き換えますか？') };
  h.el('llm-name').value = '別の名前';
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.deepEqual(dialogButtons().map(b => b.textContent), ['新しいプロファイルとして保存', '書き換える', 'キャンセル']);
  a.equal(dialogButtons()[0].focused, true);
  a.ok(dialogButtons()[0].className.includes('primary'));
  a.equal(h.el('llm-confirm-body').textContent, '「既定」を書き換えますか？');
  nextAnswer = { ok: true, message: '保存しました', message_ok: true, view: viewOf('default', { name: '別の名前', model: 'gpt-x', format: 'chat-completions', baseUrl: '' }) };
  dialogButtons()[1].click();
  await h.settle();
  const answer = called(calls, 'llm_profile_answer').at(-1);
  a.deepEqual(answer.slice(1, 3), ['tok-overwrite', 'overwrite']);
  a.equal(answer[3].name, '別の名前');   // 入れた値を、答えと一緒に返す
  a.equal(h.el('llm-name').value, '別の名前');
  a.match(h.el('llm-message').textContent, /保存しました/);
  nextSave = { ok: true, confirm: confirmOf('overwrite', '「既定」を書き換えますか？') };
  h.el('llm-name').value = 'もう一度変えた名前';   // 保存は、変えた欄があるときだけ動く
  h.fire('settings-save-all', 'click');
  await h.settle();
  const escape = h.el('llm-confirm-dialog').dispatch('cancel');   // Esc：取りやめの答え
  await h.settle();
  a.equal(escape.defaultPrevented2, true);
  a.equal(called(calls, 'llm_profile_answer').at(-1)[2], 'cancel');
  a.equal(h.el('llm-confirm-dialog').open, false);
  nextAnswer = { ok: true };

  // ---- 保存が断られたとき：入れた値は残り、理由が出る
  nextSave = { ok: true, message: '名前を入れてください。保存していません', message_ok: false };
  h.el('llm-name').value = '';
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(h.el('llm-name').value, '');
  a.match(h.el('llm-message').textContent, /保存していません/);
  a.match(h.el('llm-message').className, /error/);
  h.el('llm-name').value = '別の名前';

  // ---- キーの入力欄は、保存・削除・断ったあとに空になる
  h.el('llm-key-input').value = 'sk-TEST-KEY-0123456789';
  h.fire('llm-key-save', 'click');
  await h.settle();
  a.deepEqual(called(calls, 'llm_key_save').at(-1).slice(1), ['default', 'sk-TEST-KEY-0123456789']);
  a.equal(h.el('llm-key-input').value, '');   // 保存のあとは空
  a.equal(h.el('llm-name').value, '別の名前');   // 保存していない名前は残す（キーの操作は、プロファイルの欄を書き換えない）
  nextKey = { ok: true, confirm: confirmOf('key_replace', '「既定」のキー（末尾 WXYZ）を置き換えますか？') };
  h.el('llm-key-input').value = 'sk-TEST-KEY-NEW-9876543210';
  h.fire('llm-key-save', 'click');
  await h.settle();
  a.equal(h.el('llm-confirm-body').textContent, '「既定」のキー（末尾 WXYZ）を置き換えますか？');
  a.equal(h.el('llm-key-input').value, 'sk-TEST-KEY-NEW-9876543210');   // 確かめている間は、置き換える側のキーを欄に持つ
  nextKey = { ok: true, message: '保存しました', message_ok: true, clear_key: true, view: viewOf('default'), keep_edits: true };
  dialogButtons()[0].click();   // はい → 札つきでもう一度 llm_key_save
  await h.settle();
  const second = called(calls, 'llm_key_save').at(-1);
  a.deepEqual(second.slice(1), ['default', 'sk-TEST-KEY-NEW-9876543210', 'tok-key_replace']);
  a.equal(h.el('llm-key-input').value, '');
  nextKey = { ok: true, confirm: confirmOf('key_replace', '「既定」のキーを置き換えますか？') };
  h.el('llm-key-input').value = 'sk-TEST-KEY-OTHER-0000000000';
  h.fire('llm-key-save', 'click');
  await h.settle();
  const before = called(calls, 'llm_key_save').length;
  dialogButtons()[1].click();   // いいえ → キーは送らず、欄を空にし、Python へ「いいえ」を返す
  await h.settle();
  a.equal(called(calls, 'llm_key_save').length, before);
  a.equal(h.el('llm-key-input').value, '');
  a.deepEqual(called(calls, 'llm_profile_answer').at(-1).slice(1, 3), ['tok-key_replace', 'no']);
  h.el('llm-key-input').value = 'sk-TEST-KEY-LEFT-1111111111';
  h.fire('llm-key-delete', 'click');   // 削除…：欄はすぐ空になる（確かめの前から）
  await h.settle();
  a.equal(h.el('llm-key-input').value, '');
  a.equal(h.el('llm-confirm-body').textContent, 'キーを削除しますか？');
  nextAnswer = { ok: true, message: '削除しました', message_ok: true, clear_key: true, view: viewOf('default'), keep_edits: true };
  dialogButtons()[0].click();
  await h.settle();
  a.deepEqual(called(calls, 'llm_profile_answer').at(-1).slice(1, 3), ['tok-key_delete', 'yes']);
  a.equal(h.el('llm-key-input').value, '');
  nextAnswer = { ok: true };
  result.keyCleared = true;

  // ---- 接続テスト：確認の窓（送る／送らない）→ 送っています… → 結果の行（Python の知らせ）
  h.fire('llm-check', 'click');
  await h.settle();
  a.equal(h.el('llm-confirm-title').textContent, 'AI 接続テスト');
  a.deepEqual(dialogButtons().map(b => b.textContent), ['送る', '送らない']);
  a.equal(dialogButtons()[1].focused, true);
  a.equal(h.el('llm-confirm-body').textContent, '確認の文');
  dialogButtons()[1].click();   // 送らない
  nextAnswer = { ok: true, check_line: '送りませんでした', check_ok: false };
  await h.settle();
  a.deepEqual(called(calls, 'llm_profile_answer').at(-1).slice(1, 3), ['tok-check', 'dont_send']);
  nextAnswer = nextCheckAnswer;
  h.fire('llm-check', 'click');
  await h.settle();
  dialogButtons()[0].click();   // 送る
  await h.settle();
  a.deepEqual(called(calls, 'llm_profile_answer').at(-1).slice(1, 3), ['tok-check', 'send']);
  a.equal(h.el('llm-check-result').textContent, '送っています…');
  a.equal(h.el('llm-check').disabled, true);   // 送っている間は押せない
  h.receive({ type: 'llm_check_done', profile_id: 'default', line: 'つながりました（09:05）', ok: true });
  a.equal(h.el('llm-check-result').textContent, 'つながりました（09:05）');
  a.equal(h.el('llm-check').disabled, false);
  nextAnswer = { ok: true, confirm: confirmOf('check', '新しい確認の文'), changed: true };   // 確認の後に中身が変わった：聞き直す
  h.fire('llm-check', 'click');
  await h.settle();
  nextAnswer = { ok: true, check_line: 'つながりました（09:06）', check_ok: null, sending: false };
  dialogButtons()[0].click();
  await h.settle();
  a.equal(h.el('llm-confirm-note').hidden, true);
  nextCheck = { ok: true, message: '保存していない変更があります。先に「保存」を押してください', message_ok: false, refused: true };
  h.fire('llm-check', 'click');
  await h.settle();
  a.match(h.el('llm-message').textContent, /先に「保存」を押してください/);
  result.check = true;

  // ---- CLI の場所を選ぶ（Python が OS のファイルの窓を開く。選んだ場所を欄に入れるだけ）
  setFormat('claude-code-cli');
  h.fire('llm-choose-cli', 'click');
  await h.settle();
  a.equal(h.el('llm-cli-path').value, '/opt/lab/claude');

  // ---- CLI のパスの［確認］（REQ-81 件14）：形式と、欄の文字を渡す。空欄でも押せる（PATH とよくある入れ場所から探すのは Python）。結果の行は人の言葉
  a.equal(h.el('llm-cli-check').textContent, '確認');
  const saveCallsBeforeCliCheck = called(calls, 'llm_profile_save').length;
  h.fire('llm-cli-check', 'click');
  await h.settle();
  h.same(called(calls, 'llm_cli_check').at(-1).slice(1), ['claude-code-cli', '/opt/lab/claude']);
  a.equal(h.el('llm-cli-check-result').textContent, '使えます：/opt/lab/claude（版：2.0.1）');
  a.doesNotMatch(h.el('llm-cli-check-result').className, /error/);
  a.equal(h.el('llm-cli-check').disabled, false);
  h.el('llm-cli-path').value = '';
  cliCheckAnswer = () => ({ ok: true, cli_ok: false, cli_line: 'Claude Code CLI が見つかりません（PATH・~/.local/bin を探しました）。CLI の場所を入れるか、［参照…］で選んでください' });
  h.fire('llm-cli-check', 'click');
  await h.settle();
  h.same(called(calls, 'llm_cli_check').at(-1).slice(1), ['claude-code-cli', '']);
  a.match(h.el('llm-cli-check-result').textContent, /見つかりません/);
  a.doesNotMatch(h.el('llm-cli-check-result').textContent, /client_unavailable/);
  a.match(h.el('llm-cli-check-result').className, /error/);
  cliCheckAnswer = () => ({ ok: false, code: 'not_cli', message: 'CLI の形式のプロファイルだけ確認できます' });
  h.fire('llm-cli-check', 'click');
  await h.settle();
  a.equal(h.el('llm-cli-check-result').textContent, 'CLI の形式のプロファイルだけ確認できます');
  a.equal(called(calls, 'llm_profile_save').length, saveCallsBeforeCliCheck);   // 確認では、何も保存しない
  a.equal(called(calls, 'llm_cli_check').length, 3);
  result.cliCheck = true;
  setFormat('chat-completions');

  // ---- ［新規作成］（REQ-81 件19）：一覧の下の「種類」の欄は無い。押すと、種類を選ぶ小さな画面が出る。［作成］で、選んだ種類のまま新規作成する
  a.throws(() => h.el('llm-template'));
  const addCalls = () => called(calls, 'llm_profile_add').length;
  const addBefore = addCalls();
  h.fire('llm-add', 'click');
  await h.settle();
  a.equal(h.el('llm-new-dialog').open, true);
  a.equal(addCalls(), addBefore);   // 押しただけでは作らない
  a.deepEqual(h.el('llm-new-template').options.map(o => o.value), ['openai', 'custom']);
  a.equal(h.el('llm-new-template').value, 'custom');   // Python が決めた既定のひな形が初めから選ばれている
  h.el('llm-new-template').value = 'openai';
  h.fire('llm-new-create', 'click');
  await h.settle();
  a.equal(h.el('llm-new-dialog').open, false);
  a.equal(addCalls(), addBefore + 1);
  a.equal(called(calls, 'llm_profile_add').at(-1)[3], 'openai');   // 選んだ種類で口を呼ぶ
  a.equal(h.el('llm-name').focused, true);   // 作れたら名前の欄に移る
  h.fire('llm-add', 'click');
  await h.settle();
  const escapeNew = h.el('llm-new-dialog').dispatch('cancel');   // Esc：作らずに閉じる
  a.equal(escapeNew.defaultPrevented2, true);
  a.equal(h.el('llm-new-dialog').open, false);
  h.fire('llm-add', 'click');
  await h.settle();
  h.fire('llm-new-cancel', 'click');
  a.equal(h.el('llm-new-dialog').open, false);
  a.equal(addCalls(), addBefore + 1);   // キャンセルでは作らない
  result.newDialog = true;

  // ---- 役割ごとのプロファイル：役割の2行と、畳んだ部品ごとの欄。「役割の設定を保存」で選んだ値を渡す
  const [fast, strong] = h.all('#llm-role-rows select');
  const [intake, nextStep] = h.all('#llm-part-rows select');
  a.deepEqual(fast.options.map(o => o.textContent), ['AI の欄で選んだプロファイル（既定）', '既定', '速いほう']);
  a.deepEqual(intake.options.map(o => o.textContent), ['役割の設定に従う（既定）', '既定', '速いほう']);
  a.equal(nextStep.value, OTHER);
  a.equal(strong.value, 'default');
  a.ok(h.el('llm-role-rows').textContent.includes('fast（量の多い簡単な仕事：依頼の整理・出力の読み取り・読み取りの判定）') && h.el('llm-role-rows').textContent.includes('strong（考える仕事：次の一手・報告）'));
  a.ok(h.el('llm-part-rows').textContent.includes('依頼の整理（fast）') && h.el('llm-part-rows').textContent.includes('次の一手（strong）'));
  a.equal(h.el('llm-roles-note').textContent.includes('機器に結び付かない流れ（ログ名の規則など）'), true);
  a.equal(h.el('llm-roles-warnings').hidden, false);
  a.ok(h.el('llm-roles-warnings').textContent.includes('fast_profile の値がプロファイルの id の形ではない'));
  a.equal(h.all('#llm-part-rows select').length, 2);   // 部品ごと（ログ名の規則は出さない。表は Python が part.toml から作る）
  fast.value = OTHER;
  nextSave = { ok: true, message: '保存しました', message_ok: true, view: viewOf('default') };   // 打ちかけのプロファイルの欄も、同じ［保存］で先に保存される
  h.fire('settings-save-all', 'click');
  await h.settle();
  const saved = called(calls, 'llm_roles_save').at(-1);
  a.deepEqual(JSON.parse(JSON.stringify(saved[1])), { fast: OTHER, strong: 'default', parts: { next_step: OTHER } });   // 空（従う）の部品は渡さない
  a.equal(h.el('llm-roles-message').textContent, '役割の設定を保存しました');

  // ---- 上限の区切り（REQ-62）：選べない縛り方は押せなくして理由を出す。保存は1つの口（llm_limits_save）に、選んだ縛り方と値を渡す
  a.equal(h.el('llm-limits-body').hidden, false);
  a.equal(h.el('llm-limits-tokens').textContent, 'トークン数：返らない（形式から推した）');
  a.equal(h.el('llm-limits-price-text').textContent, '単価：分からない');
  const radios = h.all('#llm-limits-kinds input');
  a.deepEqual(radios.map(r => [r.value, r.disabled]), [['', false], ['yen', true], ['tokens', true], ['calls', false], ['none', false]]);   // 費用・トークンは押せない
  a.ok(h.el('llm-limits-kinds').textContent.includes('費用（選べません：トークン数が返らないため）'));
  a.ok(h.el('llm-limits-kinds').textContent.includes('トークン（選べません：トークン数が返らないため）'));
  a.equal(h.el('llm-limits-usage').textContent, 'このプロファイルの今月：今月 42回／3,000回');
  a.equal(h.el('llm-limits-context-state').textContent.includes('60,000文字'), true);
  a.equal(h.el('llm-limits-fx-note').textContent.includes('為替は全部のプロファイルに効きます'), true);
  const callsRadio = radios.find(r => r.value === 'calls');
  callsRadio.checked = true;
  callsRadio.dispatch('change');
  h.el('llm-limits-value').value = '500';
  h.el('llm-limits-context').value = '200000';
  h.fire('settings-save-all', 'click');
  await h.settle();
  const limitsSaved = called(calls, 'llm_limits_save').at(-1);
  a.equal(limitsSaved[1], 'default');
  a.deepEqual(JSON.parse(JSON.stringify(limitsSaved[2])),
    { limit_kind: 'calls', limit_value: '500', context_tokens: '200000', price_input: '', price_output: '', yen_per_usd: '' });
  a.equal(h.el('llm-message').textContent, '上限を保存しました（次の依頼から効きます）');
  result.limits = true;

  // ---- 「機密情報を送付可能な LLM」の印（REQ-72）：欄を変えるだけでは書かない（REQ-81：下の［保存］のときに、安全の設定と一緒に頼む）。
  // 付けるのは下げる向きなので確認の窓を通る。外すのは確認なし。画面は要求を作って描くだけ
  a.equal(h.el('llm-local').checked, false);
  a.equal(h.el('llm-local').disabled, false);
  a.equal(h.el('llm-local-label').textContent, LOCAL.label);
  a.equal(h.el('llm-local-pending').hidden, true);
  const plansBefore = called(calls, 'protected_plan').length;
  h.el('llm-local').checked = true;
  h.fire('llm-local', 'change');
  await h.settle();
  a.equal(called(calls, 'protected_plan').length, plansBefore);   // 欄を変えただけでは、頼まない
  a.match(h.el('settings-tab-ai').textContent, /●/);   // 変えたタブの印
  h.el('settings-auto-accept').checked = true;   // 「安全」タブのホストキーの自動受け入れも変える（承認モードは REQ-86 で入力欄のそばへ移った）：同じ［保存］の、同じ1つの計画に入る（確認は1回）
  h.fire('settings-auto-accept', 'change');
  a.match(h.el('settings-tab-safety').textContent, /●/);
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_plan').length, plansBefore + 1);
  const localPlan = JSON.parse(JSON.stringify(called(calls, 'protected_plan').at(-1)[1]));
  a.deepEqual(localPlan, { mode: 'set', changes: [{ place: 'config.toml', setting: 'safety.host_key_auto_accept', value: true },
    { place: 'llm-profile:default', setting: 'local_llm', value: true }] });
  a.equal(h.el('llm-local').checked, true);   // 確認で「変更する」を押すまで、書かれない（打ちかけの値のまま。印も残る）
  a.equal(h.el('protect-dialog').open, true);
  a.equal(called(calls, 'protected_apply').length, 0);
  h.fire('protect-cancel', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_apply').length, 0);
  a.equal(h.el('protect-dialog').open, false);
  a.match(h.el('settings-tab-ai').textContent, /●/);   // 取りやめたので、印は残る（安全のタブも）
  a.match(h.el('settings-tab-safety').textContent, /●/);
  a.match(h.el('settings-save-result').textContent, /取りやめ/);
  localNow = { ...LOCAL, effective: true };   // 付けたあとの読み直し
  h.fire('settings-save-all', 'click');
  await h.settle();
  h.fire('protect-apply', 'click');   // 今度は「変更する」
  await h.settle();
  a.equal(called(calls, 'protected_apply').length, 1);   // 確認は1回で、2つとも書かれる
  a.equal(h.el('llm-local').checked, true);   // 書いたあとは、読み直した今効いている値
  a.equal(h.el('settings-tab-ai').textContent.includes('●'), false);
  h.el('llm-local').checked = false;
  h.fire('llm-local', 'change');
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_plan').at(-1)[1].changes[0].value, false);
  a.equal(h.el('protect-dialog').open, false);   // 外すのは、確認の窓を出さずに書く
  localNow = { ...LOCAL, pending: true };
  nextSave = { ok: true, message: '保存しました', message_ok: true, view: viewOf('default') };   // 新しい中身で読み直させる
  h.el('llm-name').value = '読み直しのための変更';   // 保存は、変えた欄があるときだけ動く
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(h.el('llm-local-pending').hidden, false);   // 手で書き換えた値は、確認するまで効かないと出す
  localNow = LOCAL;
  nextSave = { ok: true, message: '保存しました', message_ok: true, view: viewOf('default') };
  result.local = true;

  // ---- 保存の途中のレビューの指摘（REQ-81 件23）：プロファイルの欄といっしょに上限・印・安全の設定を変えて［保存］
  // (a) 安全の確認を取りやめても、プロファイルの保存で欄が読み直された上限・印の打ちかけは、欄に戻り、「●」も残る
  h.el('llm-name').value = '名前を変えたプロファイル';
  h.el('llm-limits-value').value = '777';
  h.el('llm-local').checked = true;
  h.el('settings-auto-accept').checked = true;
  h.fire('settings-auto-accept', 'change');
  nextSave = { ok: true, message: '保存しました', message_ok: true, view: viewOf('default') };
  const planCountA = called(calls, 'protected_plan').length;
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_plan').length, planCountA + 1);
  a.equal(h.el('protect-dialog').open, true);
  h.fire('protect-cancel', 'click');
  await h.settle();
  a.equal(h.el('llm-limits-value').value, '777');   // 取りやめたので、打ちかけの上限は残っている
  a.equal(h.el('llm-local').checked, true);
  a.match(h.el('settings-tab-ai').textContent, /●/);
  a.match(h.el('settings-tab-safety').textContent, /●/);
  a.match(h.el('settings-save-result').textContent, /取りやめ/);
  // (b) 上限の保存が失敗しても、同じように打ちかけが残る
  // （(a) で、上限は保存できている。印が残るのは、安全の設定と「機密情報を送付可能な LLM」のほう）
  h.el('llm-limits-value').value = '888';
  h.api.llm_limits_save = async () => ({ ok: true, message: '上限を保存できません', message_ok: false });
  h.el('llm-name').value = '名前をもう一度変えた';
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(h.el('protect-dialog').open, false);   // 上限のほうが先に止まるので、安全の確認までは進まない
  a.equal(h.el('llm-limits-value').value, '888');   // 保存できなかった上限は、欄に残る
  a.match(h.el('settings-tab-ai').textContent, /●/);
  a.match(h.el('settings-save-result').textContent, /上限/);
  h.api.llm_limits_save = async (...args) => { calls.push(['llm_limits_save', ...args]); return { ok: true, message: '上限を保存しました（次の依頼から効きます）', message_ok: true, view: viewOf('default'), keep_edits: true }; };
  // 打ちかけを元に戻す（あとの確かめのため）
  h.el('llm-limits-value').value = '777';
  h.el('llm-local').checked = false;
  h.el('settings-auto-accept').checked = false;
  h.fire('settings-auto-accept', 'change');
  a.deepEqual(h.all('#settings-tabs [data-settings-tab]').filter(t => t.querySelector('.cp-tab-dirty') !== null).map(t => t.dataset.settingsTab), ['ai']);   // 名前だけが残る

  // (c) 3択で「新しいプロファイルとして保存」を選ぶと、見ているプロファイルが替わる。そのとき、元のプロファイルの上限・「機密情報を送付可能な LLM」の印・安全の設定は
  //     保存せずに止める（印を新しいプロファイルでなく元のプロファイルに付ける計画を頼まない）
  nextSave = { ok: true, confirm: confirmOf('overwrite', '「既定」を書き換えますか？') };
  h.el('llm-name').value = '別の名前で保存したい';
  h.el('llm-local').checked = true;
  const planCountC = called(calls, 'protected_plan').length;
  const limitsCountC = called(calls, 'llm_limits_save').length;
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(h.el('llm-confirm-dialog').open, true);
  nextAnswer = { ok: true, message: '新しいプロファイルとして保存しました', message_ok: true, view: viewOf(OTHER) };
  dialogButtons()[0].click();   // 新しいプロファイルとして保存
  await h.settle();
  a.equal(h.el('llm-name').value, '速いほう');   // 見ているプロファイルが替わった
  a.equal(called(calls, 'protected_plan').length, planCountC);   // 印を付ける計画は頼まない
  a.equal(called(calls, 'llm_limits_save').length, limitsCountC);
  a.match(h.el('settings-save-result').textContent, /新しいプロファイルとして保存しました。見ているプロファイルが替わったため、残りの設定（上限・「機密情報を送付可能な LLM」のチェック）は保存していません/);
  a.equal(h.el('protect-dialog').open, false);
  // 見ているプロファイルを元に戻して、あとの確かめを続ける
  nextSelect = { ok: true, view: viewOf('default') };
  nextAnswer = { ok: true };
  nextSave = { ok: true, message: '保存しました', message_ok: true, view: viewOf('default') };
  h.all('#llm-profile-rows tr')[0].click();
  await h.settle();
  a.equal(h.el('llm-local').checked, false);

  // (d) 先に保存し終えた表示とキーは「残り」に数えない：表示とプロファイルの名前を変えて［保存］→「新しいプロファイルとして保存」。残りが無いので、止めずに保存済みと出す
  nextSave = { ok: true, confirm: confirmOf('overwrite', '「既定」を書き換えますか？') };
  h.el('llm-name').value = 'もうひとつの別の名前';
  h.el('display-font-size').value = '21';
  const displayCallsD = called(calls, 'comfort_save').length;
  h.fire('settings-save-all', 'click');
  await h.settle();
  nextAnswer = { ok: true, message: '新しいプロファイルとして保存しました', message_ok: true, view: viewOf(OTHER) };
  dialogButtons()[0].click();
  await h.settle();
  a.equal(called(calls, 'comfort_save').length, displayCallsD + 1);   // 表示とキーは保存された
  a.equal(h.el('llm-name').value, '速いほう');
  a.match(h.el('settings-save-result').textContent, /^保存しました（表示とキー・AI）/);   // 「残りは保存していません」とは出さない
  a.doesNotMatch(h.el('settings-save-result').className, /error/);
  a.equal(h.all('#settings-tabs [data-settings-tab]').filter(t => t.querySelector('.cp-tab-dirty') !== null).length, 0);
  nextSelect = { ok: true, view: viewOf('default') };
  nextAnswer = { ok: true };
  nextSave = { ok: true, message: '保存しました', message_ok: true, view: viewOf('default') };
  h.all('#llm-profile-rows tr')[0].click();
  await h.settle();

  // ---- 件18：［新規作成］で作ったプロファイルの初めての［保存］では、置き換えるかを聞く画面が出ない（Python が3択を返さない）
  h.fire('llm-add', 'click');
  await h.settle();
  h.fire('llm-new-create', 'click');
  await h.settle();
  h.el('llm-name').value = '作ったばかりのプロファイル';
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(h.el('llm-confirm-dialog').open, false);
  a.match(h.el('llm-message').textContent, /保存しました/);
  result.reviewFixes = true;

  // ---- 縛り方を替えると、月の上限の欄はその縛り方の値（無ければ空）に替わり、保存の要求の limit_value も替わる（前の縛り方の数を持ち越さない）
  const allKinds = [
    { kind: 'yen', label: '費用', available: true, reason: null }, { kind: 'tokens', label: 'トークン', available: true, reason: null },
    { kind: 'calls', label: '回数', available: true, reason: null }, { kind: 'none', label: '縛らない', available: true, reason: null },
  ];
  limitsNow = { ...LIMITS, profile: limitProfile({ choices: allKinds, limit_kind: 'tokens', limit_kind_written: true, limit_value: 20000000,
    written: { yen: 3000, tokens: 20000000, calls: null } }) };
  nextSave = { ok: true, message: '保存しました', message_ok: true, view: viewOf('default') };   // 新しい「上限」の中身で読み直させる
  h.el('llm-name').value = '読み直しのための変更2';   // 保存は、変えた欄があるときだけ動く
  h.fire('settings-save-all', 'click');
  await h.settle();
  const pick = kind => {
    const radio = h.all('#llm-limits-kinds input').find(r => r.value === kind);
    radio.checked = true;
    radio.dispatch('change');
  };
  const valueBox = h.el('llm-limits-value');
  a.equal(valueBox.value, '20000000');   // 書いてあるのはトークン
  pick('yen');
  a.equal(valueBox.value, '3000');   // 費用の書いた値になる（トークンの 2,000万 を円として持ち越さない）
  h.fire('settings-save-all', 'click');
  await h.settle();
  let sentLimits = JSON.parse(JSON.stringify(called(calls, 'llm_limits_save').at(-1)[2]));
  a.equal(sentLimits.limit_kind, 'yen');
  a.equal(sentLimits.limit_value, '3000');
  pick('calls');
  a.equal(valueBox.value, '');   // 回数には書いた値が無い → 空（既定）
  h.fire('settings-save-all', 'click');
  await h.settle();
  sentLimits = JSON.parse(JSON.stringify(called(calls, 'llm_limits_save').at(-1)[2]));
  a.equal(sentLimits.limit_kind, 'calls');
  a.equal(sentLimits.limit_value, '');
  pick('tokens');
  a.equal(valueBox.value, '20000000');
  pick('none');
  a.equal(valueBox.value, '');
  a.equal(valueBox.disabled, true);
  pick('');
  a.equal(valueBox.value, '');
  limitsNow = LIMITS;
  result.limitsSwitch = true;

  // ---- 閉じたら、打ちかけのキーを捨て、次に開いたときに読み直す
  h.el('llm-key-input').value = 'sk-TEST-KEY-LEFT-2222222222';
  closeSettings(h);
  h.el('settings-dialog').dispatch('close');   // 偽の DOM は、close() で close の知らせを出さないので、ここで出す
  a.equal(h.el('llm-key-input').value, '');
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-ai', 'click');
  await h.settle();
  a.equal(called(calls, 'llm_profiles_view').length, 5);   // 開いた1回・接続テストが終わったあとの読み直し（上限の欄。REQ-62）・「機密情報を送付可能な LLM」の印を付けた／外したあとの読み直し2回（REQ-72。REQ-81 で［保存］のあとに読む）・開き直した1回
  return result;
};

// REQ-91 のシナリオ（llm_bundle_req91.js）が、同じ形の一覧の中身を使うために出す
module.exports.viewOf = viewOf;
module.exports.OTHER = OTHER;
