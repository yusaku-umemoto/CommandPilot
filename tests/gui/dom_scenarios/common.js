'use strict';
// 画面の JavaScript の動きを確かめるシナリオ（dom_harness.js が動かす）の共通の道具。値はすべて架空。

const DISPLAY = { font_family: '', font_stack: 'monospace', default_fonts: ['Menlo'], font_size: 14, color_scheme: 'dark',
  ctrl_v: 'paste', copy_on_select: true, right_click_paste: true, paste_confirm: false };

const EXTRA = { default_legacy_ssh: false, default_encoding: 'utf-8', default_enter: 'CR', default_backspace: 'DEL',
  terminal_log_dir: '', terminal_log_timestamp: true, terminal_log_omit_pager: false, log_directory: '/data/logs',
  close_tab_on_disconnect: true, resize_notice_after_connect: true,
  devices_pane_width: 0, pane_width_min: 160, pane_width_max: 2000,
  choices: { encodings: ['utf-8', 'shift_jis', 'euc-jp'], enters: ['CR', 'LF', 'CRLF'], backspaces: ['DEL', 'BS'] } };

const FOLDERS = [
  { name: '東京', path: '東京', command_count: 0,
    devices: [{ name: 'sw1', kind: 'ssh', host: '192.0.2.1' }],
    children: [{ name: '本社', path: '東京/本社', command_count: 0, devices: [{ name: 'core1', kind: 'ssh', host: '192.0.2.2' }], children: [] }] },
  { name: '大阪', path: '大阪', command_count: 0, devices: [{ name: 'osaka1', kind: 'ssh', host: '198.51.100.5' }], children: [] },
];

/** 偽の api を入れる。calls に、呼ばれた口の名前と引数を順に残す。overrides で口ごとに返す値を変える。 */
function installApi(h, overrides = {}) {
  const calls = [];
  const defaults = {
    app_info: async () => ({ ok: true, display: DISPLAY, comfort_extra: EXTRA, can_connect: true,
      manual_edit_count: 0, audit_problem: '', detection_error: '' }),
    device_tree: async () => ({ ok: true, folders: FOLDERS }),
    set_window_title: async () => ({ ok: true }),
    connect: async () => ({ ok: true, generation: 1, label: '127.0.0.1:2323', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: 'T1' }),
    disconnect: async () => ({ ok: true }),
    resize: async () => ({ ok: true }),
    display_done: async () => ({ ok: true }),
    ai_drawn: async () => ({ ok: true }),   // 2026-12-09：承認などの窓を描き終えた合図（受けたと返す）
    send_input: async () => ({ ok: true }),
    cancel_host_key: async () => ({ ok: true }),
    locations_view: async () => ({ ok: true, settings_dir: '/s', data_dir: '/s/data', logs_dir: '/s/data/logs', mode_line: '', profile_note: '' }),
    locations_open: async kind => ({ ok: true, kind, opened: `/s/${kind}`, requested: `/s/${kind}`, missing: false }),
    // 音声入力（REQ-59）：既定は「使えない」（PartsPilot が無い環境。ボタンを出さない）。使う場面のシナリオ（voice.js）が差し替える
    voice_open: async () => ({ ok: true, seq: 1, state: 'unavailable', available: false, ready: false, gen: null, reason: 'not_found', message: '', button_mode: 'toggle', llm_correct: false }),
    voice_view: async () => ({ ok: true, seq: 1, state: 'unavailable', available: false, ready: false, gen: null, reason: 'not_found', message: '', button_mode: 'toggle', llm_correct: false,
      settings: { voice_enabled: true, voice_llm_correct: false, voice_button_mode: 'toggle', voice_partspilot_cli: '' }, found: null, usable: false, checked: true, status: '', engine_note: 'エンジンとマイクは PartsPilot の窓で選びます' }),
  };
  for (const [name, fn] of Object.entries({ ...defaults, ...overrides })) {
    h.api[name] = async (...args) => { calls.push([name, ...args]); return fn(...args); };
  }
  return calls;
}

const called = (calls, name) => calls.filter(call => call[0] === name);

function tabLabels(h) { return h.all('#tabs .pilot-tab'); }

/** 接続の欄から接続する（偽の api の connect を呼ぶ）。 */
async function connectFromForm(h) {
  h.el('host').value = '127.0.0.1';
  h.el('port').value = '2323';
  h.el('kind').value = 'telnet';
  h.fire('connect-form', 'submit');
  await h.settle();
}

/** 設定の画面を閉じる。保存していない変更があって知らせの画面が出たら、「保存せずに閉じる」を押す（REQ-81 件23）。 */
function closeSettings(h) {
  h.fire('settings-close', 'click');
   if (h.el('settings-unsaved-dialog').open) h.fire('settings-unsaved-discard', 'click');
}

module.exports = { DISPLAY, EXTRA, FOLDERS, installApi, called, tabLabels, connectFromForm, closeSettings };
