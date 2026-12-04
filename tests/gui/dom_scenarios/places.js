'use strict';
// 設定の窓の「設定の覚え方」タブのいちばん上の置き場所の欄（REQ-58）：タブを開くとパスが出る・「開く」は場所の種類だけを Python へ渡す・
// 「コピー」はそのパスの文字だけをクリップボードへ入れる・覚え方が変わった知らせで②③の1行が出て①で隠れる・失敗の理由が出る。値はすべて架空。

const { installApi, called, DISPLAY, EXTRA } = require('./common');

const VIEW = { ok: true, display: DISPLAY, comfort_extra: EXTRA,
  stages: [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' }, { value: 'auto', label: '自動', description: '' }],
  safety: [{ setting: 'safety.approval_stage', label: '承認の段階', value: 'semi_auto', file: 'semi_auto', saved: 'semi_auto', pending: false },
    { setting: 'safety.host_key_auto_accept', label: 'ホスト鍵の自動許可', value: false, file: false, saved: false, pending: false }],
  manual_edits: [], audit_problem: '', detection_error: '', config_file: '/s/config.toml' };

const NOTE = 'LLM のプロファイルは、覚え方のモードにかかわらず設定のフォルダの llm-profiles.json に保存します（API キーは OS の保管庫）';
const FILE_LINE = '設定は、メモリの上と次のファイルにあります：/f/mine.cpconf（手元の設定のフォルダには書きません）';
const MEMORY_LINE = '設定はメモリの上だけにあります。閉じると消えます';

const state = (over = {}) => ({ mode: 'persistent', state: 'persistent', needs_choice: false, needs_target: false, unsaved: false, error: '', warning: '',
  file: '', last_file: '', audit_problem: '', in_memory: false, hint: '', password_advice: '', ...over });

module.exports = async h => {
  const a = h.assert;
  let view = { ok: true, settings_dir: '/ex/settings', data_dir: '/ex/data', logs_dir: '/ex/data/logs', mode_line: '', profile_note: NOTE };
  let openReply = { ok: true, kind: 'settings', opened: '/ex/settings', requested: '/ex/settings', missing: false };
  const calls = installApi(h, {
    settings_view: async () => VIEW,
    storage_view: async () => ({ ok: true, ...state() }),
    locations_view: async () => view,
    locations_open: async () => openReply,
  });
  await h.ready();
  const written = [];
  h.navigator.clipboard.writeText = async text => { written.push(text); };
  const path = kind => h.all(`[data-place-path="${kind}"]`)[0].textContent;
  const click = (attr, kind) => h.all(`[${attr}="${kind}"]`)[0].dispatch('click');

  // 置き場所の欄は「設定の覚え方」タブのいちばん上。タブを開くまでは読まない
  const panel = h.el('settings-panel-storage');
  a.equal(panel.children[0].id, 'places-title');
  a.equal(called(calls, 'locations_view').length, 0);

  // タブを開くとパスが出る。①では1行は隠れ、LLM のプロファイルの注記は出る
  h.el('settings-open').dispatch('click');
  await h.settle();
  h.el('settings-tab-storage').dispatch('click');
  await h.settle();
  a.equal(called(calls, 'locations_view').length, 1);
  a.deepEqual(['settings', 'data', 'logs'].map(path), ['/ex/settings', '/ex/data', '/ex/data/logs']);
  a.equal(h.el('places-mode-line').hidden, true);
  a.throws(() => h.el('places-profile-note'));   // REQ-81 件16：llm-profiles.json の注意はやめた
  a.equal(h.el('places-guide').textContent.includes('設定フォルダ'), true);

  // 「開く」は、場所の種類の文字だけを渡す（パスの文字は渡さない）
  for (const kind of ['settings', 'data', 'logs']) {
    click('data-place-open', kind);
    await h.settle();
  }
  a.deepEqual(called(calls, 'locations_open'), [['locations_open', 'settings'], ['locations_open', 'data'], ['locations_open', 'logs']]);
  a.equal(h.el('places-message').textContent, '開きました');

  // 元のフォルダが無く近いフォルダを開いたときは、そう知らせる
  openReply = { ok: true, kind: 'logs', opened: '/ex/data', requested: '/ex/data/logs', missing: true };
  click('data-place-open', 'logs');
  await h.settle();
  a.equal(h.el('places-message').textContent, 'まだフォルダがありません。最も近い既存のフォルダ（/ex/data）を開きました');

  // 開けなかったときは、理由が出る（エラーの色）
  openReply = { ok: false, code: 'open_folder_failed', message: 'フォルダを開けませんでした：/ex/data（失敗）' };
  click('data-place-open', 'data');
  await h.settle();
  a.equal(h.el('places-message').textContent, 'フォルダを開けませんでした：/ex/data（失敗）');
  a.equal(h.el('places-message').className.includes('cp-cred-message-error'), true);

  // 「コピー」は、そのパスの文字だけをクリップボードへ入れる
  for (const kind of ['settings', 'data', 'logs']) {
    click('data-place-copy', kind);
    await h.settle();
  }
  a.deepEqual(written, ['/ex/settings', '/ex/data', '/ex/data/logs']);
  a.equal(h.el('places-message').textContent, 'コピーしました');
  // クリップボードが使えないときは、理由を出す
  h.navigator.clipboard.writeText = async () => { throw new Error('denied'); };
  click('data-place-copy', 'settings');
  await h.settle();
  a.equal(h.el('places-message').className.includes('cp-cred-message-error'), true);

  // 覚え方が変わった知らせ：②（ファイルあり）・③で1行が出て、①へ戻ると隠れる。端末ログの置き場所が変わると欄も変わる
  view = { ...view, mode_line: FILE_LINE, logs_dir: '/ex/other-logs' };
  h.receive({ type: 'storage_state', storage: state({ mode: 'file', state: 'ready', file: '/f/mine.cpconf', last_file: '/f/mine.cpconf', in_memory: true }) });
  await h.settle();
  a.equal(h.el('places-mode-line').hidden, false);
  a.equal(h.el('places-mode-line').textContent, FILE_LINE);
  a.equal(path('logs'), '/ex/other-logs');
  view = { ...view, mode_line: MEMORY_LINE };
  h.receive({ type: 'storage_state', storage: state({ mode: 'memory', state: 'memory', in_memory: true }) });
  await h.settle();
  a.equal(h.el('places-mode-line').textContent, MEMORY_LINE);
  view = { ...view, mode_line: '' };
  h.receive({ type: 'storage_state', storage: state() });
  await h.settle();
  a.equal(h.el('places-mode-line').hidden, true);

  // 読めなかったときは、理由を出す
  view = { ok: false, code: 'no_locations', message: '設定・データの置き場所が決まっていません' };
  h.el('settings-tab-display').dispatch('click');
  h.el('settings-tab-storage').dispatch('click');
  await h.settle();
  a.equal(h.el('places-message').textContent, '設定・データの置き場所が決まっていません');
  return null;
};
