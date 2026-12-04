'use strict';
// 設定の窓のタブ：ふだんは「表示とキー」で開く・保存のボタンは下の［保存］の1つだけ（REQ-81 件23）・「接続」「端末ログ」の保存・安全のタブで開く場合。

const { EXTRA, DISPLAY, installApi, called, connectFromForm } = require('./common');

const SAFETY = [
  { setting: 'safety.approval_stage', label: '承認の段階', value: 'semi_auto', file: 'semi_auto', saved: 'semi_auto', pending: false },
  { setting: 'safety.host_key_auto_accept', label: 'ホスト鍵の自動許可', value: false, file: false, saved: false, pending: false },
];
const STAGES = [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' },
  { value: 'auto', label: '自動', description: '' }];

const view = (extra, edits = []) => async () => ({ ok: true, safety: SAFETY, stages: STAGES, config_file: '/s/config.toml',
  manual_edits: edits, audit_problem: '', detection_error: '', display: DISPLAY, comfort_extra: extra });

const state = h => ({
  panels: h.all('[data-settings-panel]').filter(p => !p.hidden).map(p => p.dataset.settingsPanel),
  tabs: h.all('#settings-tabs [data-settings-tab]').filter(t => t.getAttribute('aria-selected') === 'true').map(t => t.dataset.settingsTab),
});

module.exports = async h => {
  const a = h.assert;
  let extra = { ...EXTRA };
  const calls = installApi(h, {
    settings_view: async () => view(extra)(),
    protected_plan: async () => ({ ok: true, applied: true, items: 1 }),
    comfort_extra_save: async values => {
      extra = { ...extra, ...values };
      return { ok: true, comfort_extra: extra };
    },
  });
  await h.ready();
  const out = {};

  // 「設定」を押すと、ふだんは「表示とキー」のタブで開く。保存のボタンは、下の［保存］の1つだけ（タブごとの保存のボタンは無い）
  h.fire('settings-open', 'click');
  await h.settle();
  a.equal(h.el('settings-dialog').open, true);
  a.deepEqual(state(h), { panels: ['display'], tabs: ['display'] });
  a.equal(h.el('settings-save-all').hidden, false);
  for (const id of ['display-save', 'connect-save', 'log-save', 'settings-save', 'llm-roles-save', 'llm-save', 'llm-limits-save', 'voice-save']) a.throws(() => h.el(id), undefined, id);
  a.equal(h.el('display-font-size').value, '14');

  // タブを切り替える。どのタブでも［保存］と［閉じる］は共通（下の行は、タブの外）
  for (const tab of ['connect', 'credentials', 'commands', 'log', 'safety', 'ai', 'voice', 'storage', 'update', 'display']) {
    h.fire(`settings-tab-${tab}`, 'click');
    a.deepEqual(state(h), { panels: [tab], tabs: [tab] }, tab);
    a.equal(h.el('settings-save-all').closest('[data-settings-panel]'), null, tab);
  }
  a.equal(h.all('#settings-tabs [data-settings-tab]').length, 10);   // REQ-89：「更新」のタブを最後に足した。2026-11-20：資格情報・登録コマンドのタブを足した。REQ-81：音声入力のタブを足した
  a.match(h.el("settings-panel-ai").textContent, /役割ごとのプロファイル/);   // REQ-57：登録の欄ができた（以前は「これから足します」）
  a.equal(h.el('settings-close').hidden, false);

  // 設定ファイルの値が、各タブの欄に入っている
  a.deepEqual([h.el('connect-default-encoding').value, h.el('connect-default-enter').value, h.el('connect-default-backspace').value,
    h.el('connect-default-legacy').checked], ['utf-8', 'CR', 'DEL', false]);
  a.deepEqual([h.el('log-dir').value, h.el('log-timestamp').checked, h.el('log-omit-pager').checked], ['', true, false]);
  a.match(h.el('log-current').textContent, /\/data\/logs/);
  a.equal(h.all('#settings-stage').length, 0);   // 承認モードの選択は設定の画面から外した（REQ-86。AI の欄の入力欄のそばにある）

  // 「接続」のタブの保存：接続の既定値4つだけを渡す。上の接続の欄の詳しい設定の初めの値になる
  h.el('connect-default-legacy').checked = true;
  h.el('connect-default-encoding').value = 'shift_jis';
  h.el('connect-default-enter').value = 'LF';
  h.el('connect-default-backspace').value = 'BS';
  h.fire('settings-save-all', 'click');
  await h.settle();
  const saveCall = called(calls, 'comfort_extra_save')[0];
  h.same(saveCall[1], { default_legacy_ssh: true, default_encoding: 'shift_jis', default_enter: 'LF', default_backspace: 'BS',
    close_tab_on_disconnect: true, resize_notice_after_connect: true, paste_line_delay_ms: 10, paste_char_delay_ms: 0 });   // REQ-31：切断でタブを閉じる・窓の大きさの知らせの2つも、この保存で送る（EXTRA の値のまま）
  a.deepEqual([h.el('legacy').checked, h.el('encoding').value, h.el('enter').value, h.el('backspace').value], [true, 'shift_jis', 'LF', 'BS']);
  a.match(h.el('connect-message').textContent, /保存しました/);

  // 機器一覧から接続するときは、接続の欄の値ではなく機器の欄の値を使う（device_name だけを渡す）
  // 接続の欄から接続するときは、この既定値が渡る
  await connectFromForm(h);
  const params = called(calls, 'connect')[0][1];
  h.same([params.legacy, params.encoding, params.enter, params.backspace], [true, 'shift_jis', 'LF', 'BS']);

  // 「端末ログ」のタブの保存：置き場所・時刻・ページャの3つだけ。次の接続から効くことを書く
  h.fire('settings-tab-log', 'click');
  h.el('log-dir').value = '  /var/cp-logs  ';
  h.el('log-timestamp').checked = false;
  h.el('log-omit-pager').checked = true;
  h.fire('settings-save-all', 'click');
  await h.settle();
  h.same(called(calls, 'comfort_extra_save')[1][1], { terminal_log_dir: '/var/cp-logs', terminal_log_timestamp: false, terminal_log_omit_pager: true, terminal_log_plain: true, terminal_log_name_format: '%Y%m%d-%H%M%S_{device}_{kind}' });
  a.match(h.el('log-message').textContent, /次回の接続から適用されます/);

  // 安全のタブの保存は、今までの確認の流れ（protected_plan）だけを通る

  h.fire('settings-tab-safety', 'click');
  h.el('settings-auto-accept').checked = true;
  h.fire('settings-auto-accept', 'change');
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_plan').length, 1);
  a.equal(called(calls, 'comfort_extra_save').length, 2);  // 安全の保存では、使い勝手の口を呼ばない
  h.fire('settings-close', 'click');
  a.equal(h.el('settings-dialog').open, false);

  // 保存が断られたとき（誤りの文を出し、欄はそのまま）
  h.api.comfort_extra_save = async () => ({ ok: false, code: 'invalid_input', message: '[comfort.default_enter] 知らない値です' });
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-connect', 'click');
  h.el('connect-default-enter').value = 'CRLF';
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.match(h.el('connect-message').textContent, /知らない値です/);
  a.match(h.el('settings-save-result').textContent, /接続/);   // 止まったタブの名前を、下の結果の行にも出す
  h.fire('settings-close', 'click');   // 保存できなかった変更が残っているので、閉じる前に知らせる
  a.equal(h.el('settings-dialog').open, true);
  a.equal(h.el('settings-unsaved-dialog').open, true);
  h.fire('settings-unsaved-discard', 'click');
  a.equal(h.el('settings-dialog').open, false);

  // 開き直すと、また「表示とキー」から
  h.fire('settings-open', 'click');
  await h.settle();
  a.deepEqual(state(h).panels, ['display']);
  h.fire('settings-close', 'click');

  // 帯の「設定を開く」から開くときは「安全」のタブ。確かめ待ちの設定があるときも「安全」のタブ
  h.api.settings_view = view(extra);
  h.fire('band-settings', 'click');
  await h.settle();
  a.deepEqual(state(h), { panels: ['safety'], tabs: ['safety'] });
  h.fire('settings-close', 'click');
  const edit = { place: 'config.toml', setting: 'safety.approval_stage', label: '全体の設定：承認の段階', saved_text: '半自動', found_text: '自動', lowered: true };
  h.api.settings_view = view(extra, [edit]);
  h.fire('settings-open', 'click');
  await h.settle();
  a.deepEqual(state(h).panels, ['safety']);
  out.openedOn = state(h).panels[0];
  h.fire('settings-close', 'click');

  // 設定を読めなかったとき：理由は、どのタブで開いても見える（タブの外の行）。どの保存も押せない
  h.api.settings_view = async () => ({ ok: false, code: 'config_error', message: '設定ファイルを読めません：壊れています' });
  h.fire('settings-open', 'click');
  await h.settle();
  const problem = h.el('settings-problem');
  for (const tab of ['display', 'connect', 'log', 'safety', 'ai']) {
    h.fire(`settings-tab-${tab}`, 'click');
    a.equal(problem.hidden, false, tab);
    a.match(problem.textContent, /壊れています/, tab);
    a.equal(problem.closest('[data-settings-panel]'), null, tab);  // どのタブの中でもない
  }
  // 読めないときも［保存］は押せる（AI・音声入力は別のファイル）。ただ、読めなかった設定（表示とキーなど）は、保存しない
  a.equal(h.el('settings-save-all').disabled, false);
  const savesBefore = called(calls, 'comfort_save').length + called(calls, 'comfort_extra_save').length + called(calls, 'protected_plan').length;
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(called(calls, 'comfort_save').length + called(calls, 'comfort_extra_save').length + called(calls, 'protected_plan').length, savesBefore);
  h.fire('settings-close', 'click');

  // 監査ログの問題・検出の誤りは、「安全」でないタブで開いても見える。直ったら隠れる
  h.api.settings_view = async () => ({ ...(await view(extra)()), audit_problem: '監査ログに書けません', detection_error: '' });
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-display', 'click');
  a.equal(problem.hidden, false);
  a.match(problem.textContent, /監査ログに書けません/);
  h.fire('settings-close', 'click');
  h.api.settings_view = view(extra);
  h.fire('settings-open', 'click');
  await h.settle();
  a.equal(problem.hidden, true);
  a.equal(h.el('settings-save-all').disabled, false);
  return out;
};
