'use strict';
// REQ-70：設定の窓「安全」の全体の既定の LLM プロファイル・フォルダの設定の選択肢「すべてのプロファイル」・「表示とキー」のフォント名のプルダウンと見本・
// ⌘ と Ctrl の書き分け。値はすべて架空。

const { installApi, called, DISPLAY, EXTRA, closeSettings } = require('./common');

const PROFILES = [{ id: 'default', name: '既定の LLM' }, { id: 'b'.repeat(32), name: '外の送り先' }];

const settingsView = (overrides = {}) => ({
  ok: true, display: { ...DISPLAY, default_fonts: ['Menlo', 'Monaco'], ...(overrides.display || {}) }, comfort_extra: EXTRA,
  font_choices: overrides.fonts || ['Menlo', 'Monaco', 'Osaka−等幅'], profile_choices: PROFILES,
  stages: [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' }, { value: 'auto', label: '自動', description: '' }],
  safety: [{ setting: 'safety.approval_stage', value: 'semi_auto', file: 'semi_auto', pending: false },
    { setting: 'safety.host_key_auto_accept', value: false, file: false, pending: false },
    { setting: 'safety.llm_profiles_default', value: 'none', file: 'none', saved: 'none', pending: false, ...(overrides.llm || {}) }],
  manual_edits: [], audit_problem: '', detection_error: '',
});

const folderView = own => ({
  ok: true, path: '東京', place: 'folder:東京', parent: '',
  llm_profiles: { setting: 'llm_profiles', own, saved_own: own, effective: own === 'all' ? 'all' : [], file_effective: own === 'all' ? 'all' : [], source: own === 'inherit' ? '' : '東京',
    source_label: own === 'inherit' ? '全体の既定（許可しない）' : '東京', pending: false },
  must_approve: [], host_key_auto_accept: { setting: 'host_key_auto_accept', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '全体の設定', pending: false },
  available_profiles: PROFILES, manual_edits: [],
  ai_shell_inherit_env: { setting: 'ai_shell_inherit_env', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '', pending: false },
  ai_shell_load_rc: { setting: 'ai_shell_load_rc', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '', pending: false },
  always_approve: { setting: 'always_approve', own: [], inherited: [], waiting: [], effective: [], pending: false },
});

module.exports = async h => {
  const a = h.assert;
  let platform = 'windows';
  let view = settingsView();
  let folder = folderView('inherit');
  let planAnswer = { ok: true, applied: true, items: 1 };
  const calls = installApi(h, {
    app_info: async () => ({ ok: true, display: DISPLAY, comfort_extra: EXTRA, can_connect: true, platform,
      manual_edit_count: 0, audit_problem: '', detection_error: '' }),
    settings_view: async () => view,
    folder_settings: async () => folder,
    protected_plan: async () => planAnswer,
    comfort_save: async values => ({ ok: true, display: { ...DISPLAY, default_fonts: ['Menlo', 'Monaco'], ...values } }),
  });
  await h.ready();
  const out = {};
  const keyTexts = () => h.all('.cp-mod-key').map(el => el.textContent);
  const macOnly = () => h.all('.cp-mac-only').map(el => el.hidden);

  // ---- ⌘ と Ctrl の書き分け：Windows は Ctrl、Mac は ⌘（「Mac の Cmd+C・Cmd+V は…」の文は Mac だけ）
  a.ok(keyTexts().length >= 1);
  a.deepEqual(keyTexts(), keyTexts().map(() => 'Ctrl'));
  a.deepEqual(macOnly(), macOnly().map(() => true));
  a.ok(h.all('.cp-devices-help')[0].textContent.includes('Ctrl'));   // 機器一覧の説明の文（簡易の DOM は文と子の順を保たないので、文字の有無だけ見る）
  platform = 'mac';
  await h.ready();
  a.deepEqual(keyTexts(), keyTexts().map(() => '⌘'));
  a.deepEqual(macOnly(), macOnly().map(() => false));
  a.ok(h.all('.cp-devices-help')[0].textContent.includes('⌘') && !h.all('.cp-devices-help')[0].textContent.includes('Ctrl'));
  platform = 'windows';
  await h.ready();
  a.deepEqual(keyTexts(), keyTexts().map(() => 'Ctrl'));
  a.deepEqual(macOnly(), macOnly().map(() => true));

  // ---- 全体の既定の LLM プロファイル（「安全」タブ）
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-safety', 'click');
  await h.settle();
  const row = () => h.el('settings-llm-default-row');
  a.equal(row().hidden, false);
  h.same(h.el('settings-llm-default').children.map(el => [el.value, el.textContent]), [
    ['none', '許可しない（既定）'], ['list', '選択したプロファイルのみ'], ['all', 'すべてのプロファイル（あとから追加したプロファイルも許可）']]);
  a.equal(h.el('settings-llm-default').value, 'none');
  a.equal(h.el('settings-llm-list').hidden, true);
  a.equal(h.el('settings-llm-warning').hidden, true);
  a.match(h.el('settings-note-llm').textContent, /現在の値：許可しない/);
  a.match(row().textContent, /全体の既定の LLM プロファイル/);
  a.doesNotMatch(row().textContent, /いちばん上のフォルダ/);
  a.match(row().textContent, /「全体の既定に従う」、または「親フォルダから継承」で全体まで行き着くフォルダ/);

  // 何も変えなければ保存の口を呼ばない
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_plan').length, 0);
  a.match(h.el('settings-save-result').textContent, /変更された設定はありません/);

  // 「すべて」：あとから追加した物も送られる注意が出る。保存は保護された設定の道（protected_plan）
  h.el('settings-llm-default').value = 'all';
  h.fire('settings-llm-default', 'change');
  a.equal(h.el('settings-llm-warning').hidden, false);
  a.match(h.el('settings-llm-warning').textContent, /あとから追加したプロファイル（外の送り先を含む）にも、全体の既定を継承しているフォルダの機器の出力が送られます/);
  a.equal(h.el('settings-llm-list').hidden, true);
  h.fire('settings-save-all', 'click');
  await h.settle();
  h.same(called(calls, 'protected_plan').map(call => call[1]), [{ mode: 'set', changes: [{ place: 'config.toml', setting: 'safety.llm_profiles_default', value: 'all' }] }]);

  // 「選択したプロファイルのみ」：プロファイルの一覧が出る。1つも選ばないと保存できない
  h.el('settings-llm-default').value = 'list';
  h.fire('settings-llm-default', 'change');
  a.equal(h.el('settings-llm-list').hidden, false);
  a.equal(h.el('settings-llm-warning').hidden, true);
  a.deepEqual(h.el('settings-llm-list').children.map(el => el.textContent.trim()), ['既定の LLM', '外の送り先']);
  const before = called(calls, 'protected_plan').length;
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_plan').length, before);
  a.match(h.el('settings-message').textContent, /1つ以上選択してください/);
  const second = h.el('settings-llm-list').children[1].children[0];
  second.checked = true;
  h.fire('settings-save-all', 'click');
  await h.settle();
  h.same(called(calls, 'protected_plan').pop()[1], { mode: 'set', changes: [{ place: 'config.toml', setting: 'safety.llm_profiles_default', value: ['b'.repeat(32)] }] });

  // 手で書き換えたファイルの値は、確かめるまで効かない：その旨が出る。「すべて」が今の値のときは、そのとおりに選ばれている
  view = settingsView({ llm: { value: 'none', file: 'all', pending: true } });
  closeSettings(h);
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-safety', 'click');
  a.match(h.el('settings-note-llm').textContent, /設定ファイルの値は「すべてのプロファイル」ですが、画面で確認するまで適用されません/);
  view = settingsView({ llm: { value: 'all', file: 'all', saved: 'all' } });
  closeSettings(h);
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-safety', 'click');
  a.equal(h.el('settings-llm-default').value, 'all');
  a.equal(h.el('settings-llm-warning').hidden, false);
  // この項目を返さない古い返事のときは、欄を出さない
  view = { ...settingsView(), safety: settingsView().safety.slice(0, 2) };
  closeSettings(h);
  h.fire('settings-open', 'click');
  await h.settle();
  a.equal(row().hidden, true);
  view = settingsView();
  closeSettings(h);

  // ---- フォルダの設定：選択肢「すべてのプロファイル」
  a.deepEqual(h.el('folder-llm-mode').children.map(el => el.value), ['inherit', 'none', 'list', 'all']);
  h.fire('folder-settings-open', 'click');
  out.folderButton = h.el('folder-settings-open').disabled;
  folder = folderView('inherit');
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-safety', 'click');
  h.fire('settings-open-folder-settings', 'click');
  await h.settle();
  a.equal(h.el('folder-dialog').open, true);
  a.equal(h.el('folder-llm-mode').value, 'inherit');
  a.equal(h.el('folder-llm-all-warning').hidden, true);
  a.match(h.el('folder-llm-note').textContent, /現在の値：許可しない（継承元：全体の既定（許可しない））/);
  h.el('folder-llm-mode').value = 'all';
  h.fire('folder-llm-mode', 'change');
  a.equal(h.el('folder-llm-all-warning').hidden, false);
  a.match(h.el('folder-llm-all-warning').textContent, /あとから追加したプロファイル（外の送り先を含む）にも、このフォルダの機器の出力が送られます/);
  a.equal(h.el('folder-llm-list').hidden, true);
  h.fire('folder-save', 'click');
  await h.settle();
  h.same(called(calls, 'protected_plan').pop()[1], { mode: 'set', changes: [{ place: 'folder:東京', setting: 'llm_profiles', value: 'all' }] });
  // すでに「すべて」のフォルダ：選択肢が「すべて」で、変えなければ送らない。現在の値は「すべてのプロファイル」
  folder = folderView('all');
  h.fire('folder-close', 'click');
  h.fire('settings-open-folder-settings', 'click');
  await h.settle();
  a.equal(h.el('folder-llm-mode').value, 'all');
  a.match(h.el('folder-llm-note').textContent, /現在の値：すべてのプロファイル（継承元：東京）/);
  const planCount = called(calls, 'protected_plan').length;
  h.fire('folder-save', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_plan').length, planCount);
  a.match(h.el('folder-message').textContent, /変更された設定はありません/);
  h.fire('folder-close', 'click');
  closeSettings(h);

  // ---- フォント名のプルダウン
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-display', 'click');
  const fontOptions = () => h.el('display-font-select').children.map(el => [el.value, el.textContent]);
  h.same(fontOptions(), [['', 'OS の既定（空欄）'], ['Menlo', 'Menlo'], ['Monaco', 'Monaco'], ['Osaka−等幅', 'Osaka−等幅'], ['__other__', 'その他（名前を入力）']]);
  a.equal(h.el('display-font-select').value, '');
  a.equal(h.el('display-font-other').hidden, true);
  a.match(h.el('display-font-sample').textContent, /ABCDEFG/);
  a.match(h.el('display-font-sample').textContent, /日本語/);
  a.match(h.el('display-font-sample').textContent, /┌/);
  a.equal(h.el('display-font-sample').style.fontFamily, '"Menlo", "Monaco", monospace');   // 空欄：OS の既定の字体
  // 選ぶと、見本がそのフォントになり、保存する値（打ち込みの欄）にも入る
  h.el('display-font-select').value = 'Osaka−等幅';
  h.fire('display-font-select', 'change');
  a.equal(h.el('display-font-family').value, 'Osaka−等幅');
  a.equal(h.el('display-font-sample').style.fontFamily, '"Osaka−等幅", monospace');
  a.equal(h.el('display-font-other').hidden, true);
  // 「その他」：打ち込みの欄が出る。打ち込んだ名前の見本が出て、その名前が保存される
  h.el('display-font-select').value = '__other__';
  h.fire('display-font-select', 'change');
  a.equal(h.el('display-font-other').hidden, false);
  h.el('display-font-family').value = 'Terminus';
  h.fire('display-font-family', 'input');
  a.equal(h.el('display-font-sample').style.fontFamily, '"Terminus", monospace');
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(called(calls, 'comfort_save').pop()[1].font_family, 'Terminus');
  // 「OS の既定（空欄）」を選ぶと、空欄が保存される
  h.el('display-font-select').value = '';
  h.fire('display-font-select', 'change');
  a.equal(h.el('display-font-family').value, '');
  a.equal(h.el('display-font-other').hidden, true);
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(called(calls, 'comfort_save').pop()[1].font_family, '');
  // 保存してある名前が一覧に無いときは、「その他」が選ばれて打ち込みの欄が出る。一覧にあるときは、その名前が選ばれる
  view = settingsView({ display: { font_family: 'Terminus' } });
  closeSettings(h);
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-display', 'click');
  a.equal(h.el('display-font-select').value, '__other__');
  a.equal(h.el('display-font-other').hidden, false);
  a.equal(h.el('display-font-family').value, 'Terminus');
  view = settingsView({ display: { font_family: 'Monaco' } });
  closeSettings(h);
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-display', 'click');
  a.equal(h.el('display-font-select').value, 'Monaco');
  a.equal(h.el('display-font-other').hidden, true);
  // 一覧を集められなかった（空）ときは、今の既定の候補だけ
  view = settingsView({ fonts: [] });
  closeSettings(h);
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-display', 'click');
  h.same(fontOptions().map(item => item[0]), ['', 'Menlo', 'Monaco', '__other__']);
  return out;
};
