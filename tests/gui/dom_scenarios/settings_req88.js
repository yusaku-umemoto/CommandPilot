'use strict';
// REQ-88 件37・39・41（dom_harness.js が動かす。窓は開かない。値はすべて架空）：
// 件37 ［最大化］（最大化中は［元に戻す］）はアイコンのボタン：文字は無く、SVG が2つ、名前は aria-label と title。押すと切り替わり、アイコンの上で押してもドラッグにならない・ダブルクリックを二重に受けない
// 件39 端末ログの［ログファイル名AI生成］
// 件41 保存モード：「現在のモード」の行が無い・プルダウンは今のモードを選んだ状態・今のモードのままでは［モードを変更］が押せず、押しても計画を頼まない・別のモードを選ぶと押せる

const { installApi, called, DISPLAY, EXTRA, closeSettings } = require('./common');

const MODE_DESCRIPTIONS = {
  persistent: /ローカルの設定フォルダに保存/,
  file: /起動時に前回のファイルを読み込み/,
  memory: /終了時に破棄します/,
};

module.exports = async h => {
  const a = h.assert;
  const out = {};
  const calls = installApi(h, {
    settings_view: async () => ({ ok: true, display: DISPLAY, comfort_extra: EXTRA, stages: [{ value: 'semi_auto', label: '半自動', description: '' }],
      safety: [{ setting: 'safety.approval_stage', value: 'semi_auto', file: 'semi_auto', saved: 'semi_auto', pending: false },
        { setting: 'safety.host_key_auto_accept', value: false, file: false, saved: false, pending: false }],
      manual_edits: [], audit_problem: '', detection_error: '' }),
    storage_mode_plan: async after => ({ ok: true, token: 'plan-88', plan: { before: 'persistent', after, needs_file: after === 'file', asks_removal: false, restores: false,
      inventory: null, inventory_lines: [], confirm: '', advice: '', password_advice: '' } }),
    config_import_cancel: async () => ({ ok: true }),
  });
  await h.ready();

  // ---- 件37：アイコンのボタン（設定の画面・詳しいレポートの画面）
  const specs = [
    { id: 'settings-maximize', dialog: 'settings-dialog', bar: 'settings-titlebar' },
    { id: 'ai-report-maximize', dialog: 'ai-report-dialog', bar: 'ai-report-titlebar' },
  ];
  for (const spec of specs) {
    const dialog = h.el(spec.dialog);
    const bar = h.el(spec.bar);
    const button = h.el(spec.id);
    a.equal(button.textContent.trim(), '');   // 文字は書かない
    const icons = button.querySelectorAll('svg');
    a.equal(icons.length, 2);   // 最大化（四角1つ）と元に戻す（重なった四角2つ）
    a.deepEqual(icons.map(icon => icon.getAttribute('aria-hidden')), ['true', 'true']);
    a.equal(button.getAttribute('aria-label'), '最大化');
    a.equal(button.getAttribute('title'), '最大化');
    a.equal(button.getAttribute('aria-pressed'), 'false');
    button.click();
    a.equal(dialog.classList.contains('cp-dialog-maximized'), true);
    a.equal(button.getAttribute('aria-label'), '元に戻す');
    a.equal(button.getAttribute('title'), '元に戻す');
    a.equal(button.getAttribute('aria-pressed'), 'true');
    a.equal(button.textContent.trim(), '');   // 切り替えても、文字は入らない
    button.click();
    a.equal(dialog.classList.contains('cp-dialog-maximized'), false);
    a.equal(button.getAttribute('aria-label'), '最大化');
    a.equal(button.getAttribute('title'), '最大化');
    a.equal(button.getAttribute('aria-pressed'), 'false');
    // アイコンの上で押しても、ドラッグにならない（ボタンの押下として扱う）。ダブルクリックも、帯の切り替えにしない
    icons[0].dispatch('pointerdown', { pointerId: 1, clientX: 10, clientY: 10, button: 0 });
    bar.dispatch('pointermove', { pointerId: 1, clientX: 300, clientY: 300 });
    a.equal(dialog.style.left, '');
    a.equal(dialog.classList.contains('cp-dialog-moved'), false);
    icons[1].dispatch('dblclick');
    a.equal(dialog.classList.contains('cp-dialog-maximized'), false);
    // 帯（見出し）のダブルクリックは、今までどおり切り替える
    bar.dispatch('dblclick');
    a.equal(dialog.classList.contains('cp-dialog-maximized'), true);
    a.equal(button.getAttribute('aria-label'), '元に戻す');
    bar.dispatch('dblclick');
    a.equal(button.getAttribute('aria-label'), '最大化');
  }
  out.icons = true;

  // ---- 件39：端末ログのボタンの名前
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-log', 'click');
  await h.settle();
  a.equal(h.el('log-name-assist').textContent, 'ログファイル名AI生成');
  a.equal(h.el('log-name-ask').hidden, true);
  h.fire('log-name-assist', 'click');   // 押した後の動きは今までどおり（聞く欄が開く）
  a.equal(h.el('log-name-ask').hidden, false);
  out.logButton = true;
  closeSettings(h);

  // ---- 件41：保存モード
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-storage', 'click');
  await h.settle();
  const target = h.el('storage-mode-target');
  const open = h.el('storage-mode-open');
  const desc = () => h.el('storage-mode-desc').textContent;
  a.equal(h.all('#storage-mode-now').length, 0);   // 「現在のモード」の行は無い
  a.equal(h.el('settings-panel-storage').textContent.includes('現在のモード'), false);
  a.ok(h.el('settings-panel-storage').textContent.includes('保存モード'));
  const state = mode => ({ mode, state: mode, needs_choice: false, needs_target: false, unsaved: false, error: '', warning: '', file: mode === 'file' ? '/f/last.cpconf' : '', last_file: '', in_memory: mode === 'memory' });
  h.receive({ type: 'storage_state', storage: state('persistent') });
  await h.settle();
  a.equal(target.value, 'persistent');   // 今のモードを選んだ状態で出る
  a.match(desc(), MODE_DESCRIPTIONS.persistent);   // 説明の1行は、選んでいる（今の）モードのもの
  a.equal(open.disabled, true);   // 今のモードのままでは押せない
  h.fire('storage-mode-open', 'click');
  await h.settle();
  a.equal(called(calls, 'storage_mode_plan').length, 0);   // 押しても、計画を頼まない
  a.equal(h.el('storage-switch-dialog').open, false);
  // 別のモードを選ぶと押せる。説明は選んだモードのもの
  target.value = 'file';
  h.fire('storage-mode-target', 'change');
  a.equal(open.disabled, false);
  a.match(desc(), MODE_DESCRIPTIONS.file);
  target.value = 'memory';
  h.fire('storage-mode-target', 'change');
  a.equal(open.disabled, false);
  a.match(desc(), MODE_DESCRIPTIONS.memory);
  // 今のモードに戻すと、また押せない
  target.value = 'persistent';
  h.fire('storage-mode-target', 'change');
  a.equal(open.disabled, true);
  a.match(desc(), MODE_DESCRIPTIONS.persistent);
  // 押すと、今のモードの確かめの画面（今 → 変更後）が出る
  target.value = 'file';
  h.fire('storage-mode-target', 'change');
  h.fire('storage-mode-open', 'click');
  await h.settle();
  a.deepEqual(called(calls, 'storage_mode_plan').map(call => call[1]), ['file']);
  a.equal(h.el('storage-switch-dialog').open, true);
  a.match(h.el('storage-switch-title').textContent, /ローカルに保存（通常） → 指定したファイルに保存/);
  // やめると、プルダウンは今のモードに戻り、ボタンは押せなくなる
  h.fire('storage-switch-cancel', 'click');
  await h.settle();
  a.equal(h.el('storage-switch-dialog').open, false);
  a.equal(target.value, 'persistent');
  a.equal(open.disabled, true);
  // Python から今のモードが変わったと知らされたとき：プルダウンが追いつき、そのモードでは押せない
  h.receive({ type: 'storage_state', storage: state('file') });
  await h.settle();
  a.equal(target.value, 'file');
  a.equal(open.disabled, true);
  a.match(desc(), MODE_DESCRIPTIONS.file);
  target.value = 'persistent';
  h.fire('storage-mode-target', 'change');
  a.equal(open.disabled, false);
  out.storageMode = true;
  closeSettings(h);
  return out;
};
