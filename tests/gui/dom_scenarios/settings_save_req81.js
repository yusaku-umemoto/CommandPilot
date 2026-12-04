'use strict';
// REQ-81 件23：保存のボタンは、設定の画面の下の［保存］の1つだけ。変えたところをまとめて保存する。
// 変えたタブの名前の後ろに「●」の印・変えたものだけを決まった順に保存・途中で失敗したらそこで止まり印が残る・
// 安全性を下げる変更（ここでは SSH ホストキーの自動受け入れ。承認モードは REQ-86 で AI の欄の入力欄のそばへ移った）の確認はまとめた保存のときに1回だけ出る（取りやめたら安全は書かれない）・閉じるときに保存していない変更を知らせる。値は架空。

const { installApi, called, EXTRA, DISPLAY } = require('./common');

const STAGES = [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' }, { value: 'auto', label: '自動', description: '' }];
const SAFETY = [
  { setting: 'safety.approval_stage', label: '承認の段階', value: 'semi_auto', file: 'semi_auto', saved: 'semi_auto', pending: false },
  { setting: 'safety.host_key_auto_accept', label: 'ホスト鍵の自動許可', value: false, file: false, saved: false, pending: false },
];

module.exports = async h => {
  const a = h.assert;
  const out = {};
  let extra = { ...EXTRA };
  let display = { ...DISPLAY, scrollback_lines: 2000, cursor_style: 'block', character: false };
  let hostKey = false;
  let displayFails = false;
  const order = [];
  const calls = installApi(h, {
    settings_view: async () => ({ ok: true, display, comfort_extra: extra, stages: STAGES, manual_edits: [], audit_problem: '', detection_error: '', font_choices: ['Menlo'],
      safety: SAFETY.map(row => (row.setting === 'safety.host_key_auto_accept' ? { ...row, value: hostKey, file: hostKey, saved: hostKey } : row)) }),
    comfort_save: async values => {
      order.push('display');
      if (displayFails) return { ok: false, code: 'invalid_input', message: '字の大きさは 8〜48 の数にしてください' };
      display = { ...display, ...values, font_stack: 'monospace', default_fonts: ['Menlo'] };
      return { ok: true, display };
    },
    comfort_extra_save: async values => {
      order.push(Object.keys(values).some(key => key.startsWith('terminal_log')) ? 'log' : 'connect');
      extra = { ...extra, ...values };
      return { ok: true, comfort_extra: extra };
    },
    protected_plan: async request => {
      order.push('protected_plan');
      const lowering = request.changes.some(change => change.value === 'auto' || change.value === true);
      return lowering
        ? { ok: true, applied: false, confirm: true, token: 'tok-1', items: request.changes.map(change => ({ label: change.setting, before_text: '前', after_text: '後', setting: change.setting })),
          lowerings: [{ title: '安全性を下げる変更', examples: [], warning: '', notes: [], devices: '', device_count: 0, folders: '' }], moves: [] }
        : { ok: true, applied: true, items: request.changes.length };
    },
    protected_apply: async () => {
      order.push('protected_apply');
      hostKey = true;
      return { ok: true };
    },
  });
  await h.ready();
  const marked = () => h.all('#settings-tabs [data-settings-tab]').filter(t => t.querySelector('.cp-tab-dirty') !== null).map(t => t.dataset.settingsTab);
  const tabText = name => h.el(`settings-tab-${name}`).textContent;
  const typeIn = (id, value, event = 'input') => { h.el(id).value = value; h.fire(id, event); };
  const result = () => h.el('settings-save-result').textContent;
  const open = async () => {
    h.fire('settings-open', 'click');
    await h.settle();
  };

  // ---- 開いた直後は、どのタブにも印は無い。何も変えずに［保存］を押しても、何も保存しない
  await open();
  a.deepEqual(marked(), []);
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(result(), '変更された設定はありません');
  a.equal(called(calls, 'comfort_save').length + called(calls, 'comfort_extra_save').length + called(calls, 'protected_plan').length, 0);

  // ---- 変えたタブの名前の後ろに「●」の印（読み上げ用の名前つき）。戻すと消える
  typeIn('display-font-size', '18');
  a.deepEqual(marked(), ['display']);
  a.equal(tabText('display'), '表示とキー●');
  const mark = h.el('settings-tab-display').querySelector('.cp-tab-dirty');
  a.equal(mark.getAttribute('aria-label'), '保存していない変更があります');
  typeIn('display-font-size', '14');
  a.deepEqual(marked(), []);
  a.equal(tabText('display'), '表示とキー');
  out.mark = true;

  // ---- 変えたところをまとめて保存：表示とキー・接続・端末ログを変えて［保存］1回。変えたものだけを、決まった順（表示→接続→端末ログ）に保存する
  typeIn('display-font-size', '18');
  h.el('connect-close-tab').checked = !EXTRA.close_tab_on_disconnect;
  h.fire('connect-close-tab', 'change');
  typeIn('log-dir', '/var/cp-logs');
  a.deepEqual(marked(), ['display', 'connect', 'log']);
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.deepEqual(order, ['display', 'connect', 'log']);
  a.equal(called(calls, 'comfort_save')[0][1].font_size, 18);
  a.equal(called(calls, 'comfort_extra_save')[0][1].close_tab_on_disconnect, !EXTRA.close_tab_on_disconnect);
  a.equal(called(calls, 'comfort_extra_save')[1][1].terminal_log_dir, '/var/cp-logs');
  a.deepEqual(marked(), []);
  a.equal(result(), '保存しました（表示とキー・接続・端末ログ）');
  out.savedAll = [...order];

  // ---- 変えていないタブは保存しない（接続だけ変える）
  order.length = 0;
  h.el('connect-close-tab').checked = EXTRA.close_tab_on_disconnect;
  h.fire('connect-close-tab', 'change');
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.deepEqual(order, ['connect']);

  // ---- 途中で失敗したら、そこで止まる：保存できたタブの印は消え、止まったタブは印を残してそのタブを開き、理由を出す（あとのタブは保存しない）
  order.length = 0;
  displayFails = true;
  typeIn('display-font-size', '99');
  typeIn('log-dir', '/var/other');
  h.fire('settings-tab-log', 'click');
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.deepEqual(order, ['display']);   // 失敗したので、あとの端末ログは保存しない
  a.deepEqual(marked(), ['display', 'log']);
  a.equal(h.el('settings-panel-display').hidden, false);   // 止まったタブを開く
  a.match(result(), /表示とキーの設定を保存できませんでした：字の大きさは 8〜48 の数にしてください/);
  a.match(h.el('settings-save-result').className, /error/);
  out.stopped = true;
  displayFails = false;
  h.fire('settings-save-all', 'click');   // 直して押し直せる
  await h.settle();
  a.deepEqual(marked(), []);
  a.deepEqual(order, ['display', 'display', 'log']);

  // ---- 安全の設定：安全性を下げる変更の確認は、まとめた保存のときに1回だけ出る。取りやめたら安全は書かれない（ほかの変更は保存済み）
  order.length = 0;
  typeIn('display-font-size', '16');
  h.el('settings-auto-accept').checked = true;
  h.fire('settings-auto-accept', 'change');
  a.deepEqual(marked(), ['display', 'safety']);
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.deepEqual(order, ['display', 'protected_plan']);   // 表示は先に保存され、安全の設定は最後に、1つの計画で頼む
  a.equal(called(calls, 'protected_plan').length, 1);
  h.same(called(calls, 'protected_plan')[0][1], { mode: 'set', changes: [{ place: 'config.toml', setting: 'safety.host_key_auto_accept', value: true }] });   // 承認モードは、まとめた［保存］に入らない（REQ-86）
  a.equal(h.el('protect-dialog').open, true);   // 確認の画面（1回）
  a.equal(h.el('protect-title').textContent, '安全性を下げる変更の確認');
  h.fire('protect-cancel', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_apply').length, 0);   // 取りやめたので、安全は書かれない
  a.deepEqual(marked(), ['safety']);   // 表示は保存済み（印が消える）。安全は印が残る
  a.match(result(), /安全の保存を取りやめました/);
  a.equal(h.el('settings-panel-safety').hidden, false);
  out.cancelled = true;

  // ---- 取りやめた後、もう一度［保存］：確認が1回出て、「変更する」で書かれる（監査ログに残るのは Python の計画の1回）
  order.length = 0;
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(h.el('protect-dialog').open, true);
  h.fire('protect-apply', 'click');
  await h.settle();
  a.deepEqual(order, ['protected_plan', 'protected_apply']);
  a.equal(called(calls, 'protected_plan').length, 2);
  a.equal(called(calls, 'protected_apply').length, 1);
  a.deepEqual(marked(), []);
  a.equal(h.el('settings-auto-accept').checked, true);   // 書いたあとの値を読み直して、基準にする
  a.match(result(), /保存しました（安全）/);
  out.applied = true;

  // ---- 安全性を下げない変更（上げる）は、確認なしで書かれる。取りやめも失敗もないので、1回の保存で済む
  order.length = 0;
  h.el('settings-auto-accept').checked = false;
  h.fire('settings-auto-accept', 'change');
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(h.el('protect-dialog').open, false);
  a.deepEqual(order, ['protected_plan']);
  a.deepEqual(marked(), []);

  // ---- 閉じるとき：保存していない変更があれば、知らせる（Esc でも同じ）。何も変えていなければ、そのまま閉じる
  typeIn('display-font-size', '22');
  typeIn('log-dir', '/var/x');
  h.fire('settings-close', 'click');
  a.equal(h.el('settings-dialog').open, true);
  a.equal(h.el('settings-unsaved-dialog').open, true);
  a.equal(h.el('settings-unsaved-text').textContent, '保存していない変更があります：表示とキー・端末ログ');
  a.equal(h.el('settings-unsaved-cancel').focused, true);   // 初めのフォーカスは［キャンセル］
  a.deepEqual(h.all('#settings-unsaved-dialog button').map(b => b.textContent), ['保存して閉じる', '保存せずに閉じる', 'キャンセル']);
  h.fire('settings-unsaved-cancel', 'click');   // キャンセル：閉じない。変更も残る
  a.equal(h.el('settings-unsaved-dialog').open, false);
  a.equal(h.el('settings-dialog').open, true);
  a.deepEqual(marked(), ['display', 'log']);
  const escape = h.el('settings-dialog').dispatch('cancel');   // Esc でも、知らせる（そのまま閉じない）
  a.equal(escape.defaultPrevented2, true);
  a.equal(h.el('settings-dialog').open, true);
  a.equal(h.el('settings-unsaved-dialog').open, true);
  const escapeOnNotice = h.el('settings-unsaved-dialog').dispatch('cancel');   // 知らせの画面の Esc は、キャンセルと同じ
  a.equal(escapeOnNotice.defaultPrevented2, true);
  a.equal(h.el('settings-unsaved-dialog').open, false);
  a.equal(h.el('settings-dialog').open, true);
  out.noticeCancel = true;

  // 保存せずに閉じる：保存の口は呼ばない
  const saved = called(calls, 'comfort_save').length;
  h.fire('settings-close', 'click');
  h.fire('settings-unsaved-discard', 'click');
  a.equal(h.el('settings-dialog').open, false);
  a.equal(called(calls, 'comfort_save').length, saved);
  out.discard = true;

  // 開き直すと、保存していない変更は消えている（読み直す）。印も無い
  h.el('settings-dialog').dispatch('close');   // 偽の DOM は close() で close の知らせを出さないので、ここで出す
  await open();
  a.equal(h.el('display-font-size').value, '16');
  a.deepEqual(marked(), []);

  // 保存して閉じる：全部保存できたときだけ閉じる。失敗したら閉じずに、止まったタブを開いたまま残す
  typeIn('display-font-size', '23');
  displayFails = true;
  h.fire('settings-close', 'click');
  h.fire('settings-unsaved-save', 'click');
  await h.settle();
  a.equal(h.el('settings-dialog').open, true);
  a.deepEqual(marked(), ['display']);
  a.match(result(), /表示とキーの設定を保存できませんでした/);
  displayFails = false;
  h.fire('settings-close', 'click');
  h.fire('settings-unsaved-save', 'click');
  await h.settle();
  a.equal(h.el('settings-dialog').open, false);
  a.equal(display.font_size, 23);
  out.saveAndClose = true;

  // REQ-82 件33：プロンプトの色の2つの項目（オン・オフと色）も「表示とキー」の変更として数え、まとめた保存の値に入る
  h.el('settings-dialog').dispatch('close');
  await open();
  a.equal(h.el('display-prompt-color').checked, true);   // 既定はオン
  a.equal(h.el('display-prompt-color-name').value, 'cyan');
  a.deepEqual(marked(), []);
  h.el('display-prompt-color').checked = false;
  h.fire('display-prompt-color', 'change');
  typeIn('display-prompt-color-name', 'green', 'change');
  a.deepEqual(marked(), ['display']);
  h.fire('settings-save-all', 'click');
  await h.settle();
  const lastDisplay = called(calls, 'comfort_save').slice(-1)[0][1];
  a.equal(lastDisplay.prompt_color_enabled, false);
  a.equal(lastDisplay.prompt_color, 'green');
  a.deepEqual(marked(), []);
  out.promptColor = true;
  return out;
};
