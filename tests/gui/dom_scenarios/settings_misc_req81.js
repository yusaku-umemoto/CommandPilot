'use strict';
// REQ-81：件10（承認必須「外部への送信」の説明）・件13（端末ログの［AI アシスタント］）・件16（保存モードの説明の1行）・
// 件20（音声入力のタブ）・件24（フォルダの設定の「全体の既定に従う（今：○○）」）。値はすべて架空。

const { installApi, called, DISPLAY, EXTRA, closeSettings } = require('./common');

const PROFILES = [{ id: 'default', name: '既定の LLM' }, { id: 'b'.repeat(32), name: '外の送り先' }];
const ITEMS = ['unknown', 'outbound', 'disconnect_risk', 'dangerous', 'hop'];
const LABELS = { unknown: '分類不明', outbound: '外部への送信', disconnect_risk: '切断のおそれ', dangerous: '危険', hop: '別の機器への乗り込み' };

const mustRow = item => ({ setting: `must_approve.${item}`, item, label: LABELS[item], own: 'inherit', saved_own: 'inherit', effective: true, file_effective: true,
  source: '', source_label: '組み込みの初期値（オン）', pending: false });

const folderView = ({ top, llm = [], auto = false, must = true }) => ({
  ok: true, path: top ? '東京' : '東京/本社', place: top ? 'folder:東京' : 'folder:東京/本社', parent: top ? '' : '東京',
  is_top: top, global_default: { llm_profiles: llm, must_approve: Object.fromEntries(ITEMS.map(item => [item, must])), host_key_auto_accept: auto },
  llm_profiles: { setting: 'llm_profiles', own: 'inherit', saved_own: 'inherit', effective: llm, file_effective: llm, source: '', source_label: '全体の既定（許可しない）', pending: false },
  must_approve: ITEMS.map(mustRow),
  host_key_auto_accept: { setting: 'host_key_auto_accept', own: 'inherit', saved_own: 'inherit', effective: auto, file_effective: auto, source: '', source_label: '全体の設定', pending: false },
  available_profiles: PROFILES, manual_edits: [],
  ai_shell_inherit_env: { setting: 'ai_shell_inherit_env', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '', pending: false },
  ai_shell_load_rc: { setting: 'ai_shell_load_rc', own: 'inherit', saved_own: 'inherit', effective: false, file_effective: false, source: '', source_label: '', pending: false },
  always_approve: { setting: 'always_approve', own: [], inherited: [], waiting: [], effective: [], pending: false },
});

const settingsView = {
  ok: true, display: DISPLAY, comfort_extra: { ...EXTRA, terminal_log_name_format: '%Y%m%d', log_name_example: '20261129' }, font_choices: ['Menlo'], profile_choices: PROFILES,
  stages: [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' }, { value: 'auto', label: '自動', description: '' }],
  safety: [{ setting: 'safety.approval_stage', value: 'semi_auto', file: 'semi_auto', saved: 'semi_auto', pending: false },
    { setting: 'safety.host_key_auto_accept', value: false, file: false, saved: false, pending: false },
    { setting: 'safety.llm_profiles_default', value: 'none', file: 'none', saved: 'none', pending: false }],
  manual_edits: [], audit_problem: '', detection_error: '',
};

const voiceView = (enabled = true) => ({ ok: true, seq: 1, state: 'unavailable', available: false, ready: false, gen: null, reason: 'not_found', message: '', button_mode: 'toggle', llm_correct: false,
  settings: { voice_enabled: enabled, voice_llm_correct: false, voice_button_mode: 'toggle', voice_partspilot_cli: '' }, found: null, usable: false, checked: true, status: '', engine_note: 'エンジンとマイクは PartsPilot の窓で選びます' });

module.exports = async h => {
  const a = h.assert;
  const out = {};
  let folder = folderView({ top: true });
  let storage = { mode: 'persistent', state: 'persistent', needs_choice: false, needs_target: false, unsaved: false, error: '', warning: '', file: '', last_file: '' };
  let suggested = { ok: true, rule: '%Y年%m月%d日_{device}', example: '2026年11月29日_sw1', explanation: '年月日と機器名です', profile: '既定の LLM' };
  const calls = installApi(h, {
    settings_view: async () => settingsView,
    folder_settings: async () => folder,
    log_name_suggest: async () => suggested,
    voice_view: async () => voiceView(),
    storage_state: async () => ({ ok: true, state: storage }),
  });
  await h.ready();

  // ---- 件9：フォント名のプルダウンは、Python が NFKC でそろえて並べた順のまま出る（「ＭＳ ゴシック」は M の位置。表示の名前は全角のまま）
  h.api.settings_view = async () => ({ ...settingsView, font_choices: ['Consolas', 'MS Gothic', 'ＭＳ ゴシック', 'ＭＳ 明朝', 'Ubuntu Mono'] });
  h.fire('settings-open', 'click');
  await h.settle();
  a.deepEqual(h.el('display-font-select').options.map(o => o.textContent),
    ['OS の既定（空欄）', 'Consolas', 'MS Gothic', 'ＭＳ ゴシック', 'ＭＳ 明朝', 'Ubuntu Mono', 'その他（名前を入力）']);
  out.fontOrder = true;
  closeSettings(h);
  h.api.settings_view = async () => settingsView;

  // ---- 件13：端末ログの［AI アシスタント］：畳みの中ではなく、いつも見える。押すと「どんなファイル名にしたいか」を聞く欄が開く
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-log', 'click');
  a.equal(h.el('log-name-assist').hidden, false);
  a.equal(h.el('log-name-assist').closest('details'), null);
  a.equal(h.el('log-name-ask').hidden, true);
  a.equal(h.el('log-name-assist-note').textContent, '既定の LLM プロファイルに、入力した文だけを送ります。');
  h.fire('log-name-assist', 'click');
  a.equal(h.el('log-name-ask').hidden, false);
  a.equal(h.el('log-name-wish').focused, true);
  a.match(h.el('log-name-ask').textContent, /どんなファイル名にしたいですか？/);
  h.fire('log-name-suggest', 'click');   // 何も入れずに［作成］：送らずに、入れるよう知らせる
  await h.settle();
  a.equal(called(calls, 'log_name_suggest').length, 0);
  a.match(h.el('log-name-suggest-message').textContent, /入力してください/);
  h.el('log-name-wish').value = '年月日と機器名';
  h.fire('log-name-suggest', 'click');
  await h.settle();
  h.same(called(calls, 'log_name_suggest').map(call => call.slice(1)), [['年月日と機器名']]);   // 送るのは入力した文だけ
  a.equal(h.el('log-name-format').value, '%Y年%m月%d日_{device}');   // 欄に入れるだけ。保存は［保存］
  a.match(h.el('log-name-suggest-message').textContent, /年月日と機器名です（既定の LLM の提案。使う場合は［保存］を押してください）/);
  a.match(h.el('settings-tab-log').textContent, /●/);   // 欄が変わったので、変えたタブの印
  a.equal(called(calls, 'comfort_extra_save').length, 0);   // ここでは保存しない
  h.fire('log-name-cancel', 'click');
  a.equal(h.el('log-name-ask').hidden, true);
  a.equal(h.el('log-name-wish').value, '');
  out.logAssistant = true;
  closeSettings(h);

  // ---- 件16：保存モード：選んだモードの説明を1行だけ出す（番号の段落は無い）
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-storage', 'click');
  await h.settle();
  h.receive({ type: 'storage_state', state: storage });
  const desc = () => h.el('storage-mode-desc').textContent;
  h.el('storage-mode-target').value = 'file';
  h.fire('storage-mode-target', 'change');
  a.match(desc(), /起動時に前回のファイルを読み込み/);
  h.el('storage-mode-target').value = 'memory';
  h.fire('storage-mode-target', 'change');
  a.match(desc(), /終了時に破棄します/);
  h.el('storage-mode-target').value = 'persistent';
  h.fire('storage-mode-target', 'change');
  a.equal(desc(), '設定をローカルの設定フォルダに保存します。');
  a.deepEqual(h.el('storage-mode-target').options.map(o => o.textContent), ['ローカルに保存（通常）', '指定したファイルに保存', '保存しない（終了時に破棄）']);
  a.equal(h.el('settings-panel-storage').textContent.includes('①'), false);
  out.storageDesc = true;
  closeSettings(h);

  // ---- 件20：音声入力は、AI タブではなく「音声入力」のタブにある。開くまで読まない。AI タブを開いても読まない
  const voiceReads = () => called(calls, 'voice_view').length;
  h.fire('settings-open', 'click');
  await h.settle();
  const before = voiceReads();
  h.fire('settings-tab-ai', 'click');
  await h.settle();
  a.equal(voiceReads(), before);   // AI タブには、もう音声入力が無いので、読まない
  a.equal(h.el('voice-enabled').closest('[data-settings-panel]').dataset.settingsPanel, 'voice');
  h.fire('settings-tab-voice', 'click');
  await h.settle();
  a.equal(voiceReads(), before + 1);
  a.equal(h.el('voice-enabled').checked, true);
  a.equal(h.el('settings-panel-voice').hidden, false);
  a.equal(h.all('#settings-tabs [data-settings-tab]').map(t => t.dataset.settingsTab).indexOf('voice'), h.all('#settings-tabs [data-settings-tab]').map(t => t.dataset.settingsTab).indexOf('ai') + 1);
  out.voiceTab = true;
  closeSettings(h);

  // ---- 件24：機器一覧の見える最上位のフォルダでは、「全体の既定に従う（今：○○）」。下のフォルダは「親フォルダから継承」。保存の値（inherit）は変えない
  const inheritTexts = () => ({
    llm: h.el('folder-llm-mode').options.find(o => o.value === 'inherit').textContent,
    auto: h.el('folder-auto').options.find(o => o.value === 'inherit').textContent,
    must: h.all('#folder-must select').map(select => select.options.find(o => o.value === 'inherit').textContent),
  });
  const openFolder = async view => {
    folder = view;
    h.fire('settings-open', 'click');
    await h.settle();
    h.fire('settings-tab-safety', 'click');
    h.fire('settings-open-folder-settings', 'click');
    await h.settle();
  };
  await openFolder(folderView({ top: true }));
  a.equal(h.el('folder-dialog').open, true);
  let texts = inheritTexts();
  a.equal(texts.llm, '全体の既定に従う（今：許可しない）');
  a.equal(texts.auto, '全体の既定に従う（今：許可しない（オフ））');
  a.deepEqual(texts.must, ITEMS.map(() => '全体の既定に従う（今：承認必須にする（オン））'));
  a.equal(h.el('folder-llm-mode').value, 'inherit');   // 保存の値は inherit のまま
  a.equal(h.el('folder-auto').value, 'inherit');
  out.topFolder = texts;
  h.fire('folder-close', 'click');
  // 全体の既定が変わっていれば、「今：○○」も変わる
  folder = folderView({ top: true, llm: ['default'], auto: true, must: false });
  h.fire('settings-open-folder-settings', 'click');
  await h.settle();
  texts = inheritTexts();
  a.equal(texts.llm, '全体の既定に従う（今：既定の LLM）');
  a.equal(texts.auto, '全体の既定に従う（今：許可する（オン））');
  a.deepEqual(texts.must, ITEMS.map(() => '全体の既定に従う（今：承認必須にしない（オフ））'));
  h.fire('folder-close', 'click');
  // 下のフォルダは今までどおり
  folder = folderView({ top: false });
  h.fire('settings-open-folder-settings', 'click');
  await h.settle();
  texts = inheritTexts();
  a.equal(texts.llm, '親フォルダから継承');
  a.equal(texts.auto, '親フォルダから継承');
  a.deepEqual(texts.must, ITEMS.map(() => '親フォルダから継承'));
  out.lowerFolder = texts;

  // ---- 件10：承認必須「外部への送信」の説明は、ping を例に挙げず、宛先つきの ping・traceroute は参照系と書く
  const hints = h.all('#folder-must .cp-setting-note').map(el => el.textContent).filter(Boolean);
  const outbound = hints.find(text => text.includes('外部へ通信するコマンド'));
  a.equal(outbound, '外部へ通信するコマンド（curl・wget・scp など）。宛先を指定した ping・traceroute は参照系として扱います（承認なし）');
  a.doesNotMatch(outbound, /（ping・curl/);
  a.doesNotMatch(outbound, /読み取り/);
  out.outboundHint = true;
  h.fire('folder-close', 'click');
  closeSettings(h);
  return out;
};
