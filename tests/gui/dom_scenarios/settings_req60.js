'use strict';
// REQ-60：安全タブの「フォルダの設定を開く…」・機器の窓の安全の表示（引き継ぎの元と、その機器のフォルダを開くボタン）・窓の大きさの選ぶ欄の向き。値は架空。

const { installApi, called, DISPLAY, EXTRA, FOLDERS, closeSettings } = require('./common');

const settingsView = {
  ok: true, display: DISPLAY, comfort_extra: EXTRA,
  stages: [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' }, { value: 'auto', label: '自動', description: '' }],
  safety: [{ setting: 'safety.approval_stage', value: 'semi_auto', file: 'semi_auto', pending: false },
    { setting: 'safety.host_key_auto_accept', value: false, file: false, pending: false }],
  manual_edits: [], audit_problem: '', detection_error: '',
};

const folderView = path => ({
  ok: true, path, place: `folder:${path}`, parent: path.includes('/') ? path.split('/').slice(0, -1).join('/') : '',
  llm_profiles: { setting: 'folder.llm_profiles', own: 'inherit', saved_own: 'inherit', effective: [], file_effective: [], source: '', source_label: '全体の既定（許可しない）', pending: false },
  must_approve: ['unknown', 'outbound', 'disconnect_risk', 'dangerous'].map(item => ({ setting: `folder.must_approve.${item}`, item, label: item, own: 'inherit', saved_own: 'inherit',
    effective: true, file_effective: true, source: '', source_label: '組み込みの初期値（オン）', pending: false })),
  host_key_auto_accept: { setting: 'folder.host_key_auto_accept', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '全体の設定', pending: false },
  available_profiles: [], manual_edits: [],
  // REQ-63：AI 用のシェル（引き継ぐ設定2つと、常に承認の一覧）
  ai_shell_inherit_env: { setting: 'folder.ai_shell_inherit_env', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '組み込みの初期値（オフ）', pending: false },
  ai_shell_load_rc: { setting: 'folder.ai_shell_load_rc', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '組み込みの初期値（オフ）', pending: false },
  always_approve: { setting: 'folder.always_approve', own: [], inherited: [], waiting: [], effective: [], pending: false },
});

const safetyOf = (folder, sourceLabel) => ({
  llm_profiles: [], llm_text: '許可なし', llm_source: '', llm_source_label: '全体の既定（許可しない）',
  must_approve: [
    { item: 'unknown', label: '分類できないコマンド', on: true, source: '', source_label: '組み込みの初期値（オン）' },
    { item: 'outbound', label: '外へ通信するコマンド', on: false, source: '東京', source_label: '東京' },
    { item: 'disconnect_risk', label: '切断のおそれ', on: true, source: '', source_label: '組み込みの初期値（オン）' },
    { item: 'dangerous', label: '取り返しのつかないコマンド', on: true, source: '東京/本社', source_label: '東京/本社' }],
  host_key_auto_accept: false, host_key_source: '', host_key_source_label: sourceLabel, folder, pending: false,
});

const detail = (safety, noResize = '') => ({ ok: true, new: safety === null, original: safety === null ? '' : 'sw1',
  fields: { name: safety === null ? '' : 'sw1', host: '192.0.2.1', kind: 'ssh', port: 22, username: '', encoding: 'utf-8', hostname: '', folder: '東京/本社',
    key_file: '', jump_hosts: [], keepalive: 30, legacy_ssh: false, data_bits: 8, parity: 'none', stop_bits: 1, flow_control: 'none', dtr: true, rts: true,
    enter: 'CR', backspace: 'DEL', no_resize_notice: noResize, credential: '', login_username: '', login_password: '' },
  folders: ['東京', '東京/本社'], credentials: [], safety });

module.exports = async h => {
  const a = h.assert;
  let tree = FOLDERS;
  let safety = safetyOf('東京/本社', '全体の設定');
  let existing = true;   // 偽の device_detail が、直す窓（安全の表示つき）を返すか、足す窓（安全の表示なし）を返すか
  const calls = installApi(h, {
    settings_view: async () => settingsView,
    device_tree: async query => ({ ok: true, folders: query ? [] : tree }),
    folder_settings: async path => folderView(path),
    device_detail: async () => detail(existing ? safety : null),
    device_save: async () => ({ ok: true, applied: true, changed: true }),
  });
  await h.ready();

  // ---- 安全タブ：説明の文とボタン
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-safety', 'click');
  await h.settle();
  a.match(h.el('settings-safety-intro').textContent, /全体の安全設定です/);
  a.match(h.el('settings-safety-intro').textContent, /フォルダごとに［フォルダの設定を開く…］から変更します/);
  a.doesNotMatch(h.el('settings-safety-intro').textContent, /この画面からだけ/);
  a.equal(h.el('settings-open-folder-settings').textContent, 'フォルダの設定を開く…');

  // ボタンで、機器一覧のいちばん上のフォルダのフォルダの設定の窓が、設定の窓の上に開く（設定の窓は開いたまま）
  a.equal(h.el('folder-dialog').open, false);
  h.fire('settings-open-folder-settings', 'click');
  await h.settle();
  a.equal(called(calls, 'device_tree').pop()[1], '');   // 絞り込みなしで読む
  a.deepEqual(called(calls, 'folder_settings').map(call => call[1]), ['東京']);
  a.equal(h.el('folder-dialog').open, true);
  a.equal(h.el('settings-dialog').open, true);
  a.equal(h.el('folder-path').textContent.includes('東京'), true);
  h.fire('folder-close', 'click');
  a.equal(h.el('folder-dialog').open, false);
  a.equal(h.el('settings-dialog').open, true);

  // フォルダが1つも無いときは、理由を出して窓を開かない
  tree = [];
  h.fire('settings-open-folder-settings', 'click');
  await h.settle();
  a.equal(called(calls, 'folder_settings').length, 1);   // 増えていない
  a.equal(h.el('folder-dialog').open, false);
  a.match(h.el('settings-folder-message').textContent, /機器一覧にフォルダがありません/);
  tree = FOLDERS;
  closeSettings(h);

  // ---- 機器の窓：安全の表示に、引き継ぎの元が出る
  h.fire('device-add', 'click');   // 偽の口が、直す窓の値（安全の表示つき）を返す
  await h.settle();
  const lines = () => h.el('dev-safety').children.map(child => child.textContent);
  a.equal(h.el('dev-safety').hidden, false);
  a.match(lines()[0], /この機器に適用されている安全設定（フォルダの設定で決まります。ここでは変更できません）/);
  a.deepEqual(lines().slice(1), [
    '使用できる LLM プロファイル：許可なし（継承元：全体の既定（許可しない））',
    '承認必須：分類できないコマンド オン（継承元：組み込みの初期値（オン））',
    '承認必須：外へ通信するコマンド オフ（継承元：東京）',
    '承認必須：切断のおそれ オン（継承元：組み込みの初期値（オン））',
    '承認必須：取り返しのつかないコマンド オン（継承元：東京/本社）',
    'SSH ホストキーの自動受け入れ（登録済みのものと異なる場合のみ）：オフ（継承元：全体の設定）']);

  // 機器の窓のボタンで、その機器のフォルダの窓が、機器の窓の上に開く。機器の窓は閉じず、書きかけの入力は残る
  a.equal(h.el('dev-open-folder-settings').hidden, false);
  a.equal(h.el('dev-open-folder-settings').textContent, 'フォルダの設定を開く…');
  h.el('dev-host').value = '192.0.2.77';   // 書きかけ
  const detailCalls = called(calls, 'device_detail').length;
  h.fire('dev-open-folder-settings', 'click');
  await h.settle();
  a.deepEqual(called(calls, 'folder_settings').map(call => call[1]).pop(), '東京/本社');
  a.equal(h.el('folder-dialog').open, true);
  a.equal(h.el('device-dialog').open, true);
  a.equal(h.el('dev-host').value, '192.0.2.77');
  // フォルダの窓を閉じたら、安全の表示だけ読み直す（機器の欄は触らない）
  safety = safetyOf('東京/本社', '東京');
  h.fire('folder-close', 'click');
  await h.settle();
  a.equal(h.el('folder-dialog').open, false);
  a.equal(h.el('device-dialog').open, true);
  a.equal(called(calls, 'device_detail').length, detailCalls + 1);
  a.match(lines()[lines().length - 1], /継承元：東京）$/);
  a.equal(h.el('dev-host').value, '192.0.2.77');
  h.fire('dev-cancel', 'click');
  h.fire('dev-cancel', 'click');   // 書きかけを捨てて閉じる

  // 新しい機器：今の案内の文のまま。ボタンは隠れる
  existing = false;
  h.fire('device-add', 'click');
  await h.settle();
  a.equal(h.el('dev-open-folder-settings').hidden, true);
  a.match(h.el('dev-safety').textContent, /新しい機器です/);
  a.doesNotMatch(h.el('dev-safety').textContent, /引き継ぎ元/);
  h.fire('dev-cancel', 'click');
  existing = true;

  // ---- 窓の大きさの選ぶ欄：並びと、保存される値（知らせない＝true を取り違えない）
  const select = h.el('dev-no-resize-notice');
  a.deepEqual(select.options.map(o => [o.value, o.textContent]), [['', '全体の設定に従う'], ['false', '通知する'], ['true', '通知しない']]);
  a.match(select.parentNode.textContent, /機器に通知する/);
  safety = safetyOf('東京/本社', '全体の設定');
  let saves = 0;
  for (const [pick, saved] of [['通知する', 'false'], ['通知しない', 'true'], ['全体の設定に従う', '']]) {
    h.fire('device-add', 'click');
    await h.settle();
    select.value = select.options.find(o => o.textContent === pick).value;
    h.fire('dev-save', 'click');
    await h.settle();
    a.equal(called(calls, 'device_save')[saves][2].no_resize_notice, saved);
    saves += 1;
  }
  return { ok: true };
};
