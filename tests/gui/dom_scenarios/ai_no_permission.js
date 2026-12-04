'use strict';
// REQ-70：AI パネルで LLM の許可が無いフォルダの機器のとき、案内の文（フォルダの名前とメニューの名前入り）の下に［フォルダの設定を開く…］を置き、
// 押すとそのフォルダの設定の窓を開く。全体の既定を継承しているときは、設定の窓の「安全」タブを開くボタンも出す。値はすべて架空。

const { installApi, called, DISPLAY, EXTRA, closeSettings } = require('./common');

const MESSAGE = 'フォルダ『東京』は LLM の使用を許可していません。機器一覧でフォルダを右クリック →『フォルダの設定（AI・承認）』で、使う LLM プロファイルを選んでください。何も送っていません';
const GLOBAL_MESSAGE = `${MESSAGE}。このフォルダは全体の既定（設定の『安全』タブ）を継承しています`;

const folderView = path => ({
  ok: true, path, place: `folder:${path}`, parent: '',
  llm_profiles: { setting: 'llm_profiles', own: 'inherit', saved_own: 'inherit', effective: [], file_effective: [], source: '', source_label: '全体の既定（許可しない）', pending: false },
  must_approve: [], host_key_auto_accept: { setting: 'host_key_auto_accept', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '全体の設定', pending: false },
  available_profiles: [{ id: 'default', name: '偽の LLM' }], manual_edits: [],
  ai_shell_inherit_env: { setting: 'ai_shell_inherit_env', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '', pending: false },
  ai_shell_load_rc: { setting: 'ai_shell_load_rc', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '', pending: false },
  always_approve: { setting: 'always_approve', own: [], inherited: [], waiting: [], effective: [], pending: false },
});

const settingsView = {
  ok: true, display: DISPLAY, comfort_extra: EXTRA, font_choices: ['Menlo'], profile_choices: [{ id: 'default', name: '偽の LLM' }],
  stages: [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' }, { value: 'auto', label: '自動', description: '' }],
  safety: [{ setting: 'safety.approval_stage', value: 'semi_auto', file: 'semi_auto', pending: false },
    { setting: 'safety.host_key_auto_accept', value: false, file: false, pending: false },
    { setting: 'safety.llm_profiles_default', value: 'none', file: 'none', saved: 'none', pending: false }],
  manual_edits: [], audit_problem: '', detection_error: '',
};

module.exports = async h => {
  const a = h.assert;
  let answer = { ok: false, code: 'folder_no_llm_permission', message: MESSAGE, folder: '東京', open_safety: false };
  let startAnswer = null;
  const calls = installApi(h, {
    connect: async () => ({ ok: true, generation: 1, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: 'T1', log_state: 'recording' }),
    ai_options: async () => answer,
    ai_start: async () => startAnswer,
    ai_unfinished: async () => ({ ok: true, items: [] }),
    folder_settings: async path => folderView(path),
    settings_view: async () => settingsView,
  });
  await h.ready();
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  h.fire('ai-toggle', 'click');
  await h.settle();

  // 案内の文にフォルダの名前とメニューの名前が入り、［フォルダの設定を開く…］が出る（全体の既定のときだけの［安全］タブのボタンは出ない）
  a.equal(called(calls, 'ai_options').length > 0, true);
  a.equal(h.el('ai-unavailable').hidden, false);
  a.equal(h.el('ai-unavailable').textContent, MESSAGE);
  a.match(h.el('ai-unavailable').textContent, /フォルダ『東京』/);
  a.match(h.el('ai-unavailable').textContent, /『フォルダの設定（AI・承認）』/);
  a.equal(h.el('ai-nopermission').hidden, false);
  a.equal(h.el('ai-open-folder-settings').textContent, 'フォルダの設定を開く…');
  a.equal(h.el('ai-open-safety').hidden, true);
  a.equal(h.el('ai-start').disabled, true);

  // 押すと、そのフォルダの設定の窓が開く。閉じたら、許可を読み直す
  const optionCalls = called(calls, 'ai_options').length;
  h.fire('ai-open-folder-settings', 'click');
  await h.settle();
  h.same(called(calls, 'folder_settings').map(call => call.slice(1)), [['東京']]);
  a.equal(h.el('folder-dialog').open, true);
  a.match(h.el('folder-path').textContent, /東京/);
  answer = { ok: true, running: false, device: 'sw1', destination: 'sw1', choices: [{ id: 'default', name: '偽の LLM' }] };   // 許可を足した
  h.fire('folder-close', 'click');
  h.el('folder-dialog').dispatch('close');   // 本物のダイアログは、閉じると close を知らせる
  await h.settle();
  a.equal(h.el('folder-dialog').open, false);
  a.equal(called(calls, 'ai_options').length > optionCalls, true);
  a.equal(h.el('ai-nopermission').hidden, true);
  a.equal(h.el('ai-unavailable').hidden, true);

  // 全体の既定を継承しているとき：設定の窓の「安全」タブを開くボタンも出る
  answer = { ok: false, code: 'folder_no_llm_permission', message: GLOBAL_MESSAGE, folder: '東京', open_safety: true };
  h.fire('ai-toggle', 'click');   // 閉じて
  h.fire('ai-toggle', 'click');   // 開き直すと、許可を読み直す
  await h.settle();
  a.equal(h.el('ai-unavailable').textContent, GLOBAL_MESSAGE);
  a.match(h.el('ai-unavailable').textContent, /全体の既定（設定の『安全』タブ）を継承しています/);
  a.equal(h.el('ai-nopermission').hidden, false);
  a.equal(h.el('ai-open-folder-settings').hidden, false);
  a.equal(h.el('ai-open-safety').hidden, false);
  // 右上の［設定］から開いて閉じたときも、許可を読み直す（AI の欄のボタンから開いたときだけにしない）
  const beforeSettings = called(calls, 'ai_options').length;
  h.fire('settings-open', 'click');
  await h.settle();
  closeSettings(h);
  h.el('settings-dialog').dispatch('close');
  await h.settle();
  a.equal(called(calls, 'ai_options').length > beforeSettings, true);
  h.fire('ai-open-safety', 'click');
  await h.settle();
  a.equal(h.el('settings-dialog').open, true);
  a.equal(h.el('settings-panel-safety').hidden, false);   // 「安全」タブが開く
  a.equal(h.el('settings-panel-display').hidden, true);
  a.equal(h.el('settings-llm-default-row').hidden, false);   // 全体の既定の欄がある
  closeSettings(h);
  await h.settle();

  // 依頼を始めたときに断られた答えでも、同じボタンが出る（フォルダの許可を、あとから外した場合など）
  answer = { ok: true, running: false, device: 'sw1', destination: 'sw1', choices: [{ id: 'default', name: '偽の LLM' }] };
  h.fire('ai-toggle', 'click');
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(h.el('ai-nopermission').hidden, true);
  h.el('ai-ask').value = '調べてください';
  h.fire('ai-ask', 'input');
  startAnswer = { ok: false, code: 'folder_no_llm_permission', message: MESSAGE, folder: '東京', open_safety: false };
  h.fire('ai-start', 'click');
  await h.settle();
  a.equal(h.el('ai-message').textContent, MESSAGE);
  a.equal(h.el('ai-nopermission').hidden, false);
  a.equal(h.el('ai-open-safety').hidden, true);
  // ほかの理由の失敗では、ボタンは出ない
  startAnswer = { ok: false, code: 'bad_ask', message: '依頼内容を入力してください' };
  h.fire('ai-start', 'click');
  await h.settle();
  a.equal(h.el('ai-nopermission').hidden, true);
  return { ok: true };
};
