'use strict';
// 設定の窓（REQ-31）：「表示とキー」に貼り付けの確認、「接続」に切断でタブを閉じる・窓の大きさの知らせ。機器の窓に「窓の大きさを知らせない」。

const { installApi, called, DISPLAY, EXTRA, closeSettings } = require('./common');

module.exports = async h => {
  const a = h.assert;
  const settingsView = {
    ok: true, display: { ...DISPLAY, paste_confirm: true },
    comfort_extra: { ...EXTRA, close_tab_on_disconnect: false, resize_notice_after_connect: false },
    stages: [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' }, { value: 'auto', label: '自動', description: '' }],
    safety: [{ setting: 'safety.approval_stage', value: 'semi_auto', file: 'semi_auto', pending: false },
      { setting: 'safety.host_key_auto_accept', value: false, file: false, pending: false }],
    manual_edits: [], audit_problem: '', detection_error: '',
  };
  const detail = (value) => ({ ok: true, new: false, original: 'sw1', fields: { name: 'sw1', host: '192.0.2.1', kind: 'telnet', port: 23, username: '', encoding: 'utf-8',
    hostname: '', folder: '東京', key_file: '', jump_hosts: [], keepalive: 30, legacy_ssh: false, data_bits: 8, parity: 'none', stop_bits: 1,
    flow_control: 'none', dtr: true, rts: true, enter: 'CR', backspace: 'DEL', no_resize_notice: value, credential: '', login_username: '', login_password: '' },
  folders: ['東京'], credentials: [], safety: null });
  let deviceValue = 'true';
  const calls = installApi(h, {
    settings_view: async () => settingsView,
    comfort_save: async values => ({ ok: true, display: { ...DISPLAY, ...values, font_stack: 'monospace', default_fonts: ['Menlo'] } }),
    comfort_extra_save: async values => ({ ok: true, comfort_extra: { ...EXTRA, ...values } }),
    device_detail: async () => detail(deviceValue),
    device_save: async () => ({ ok: true, applied: true, changed: true }),
  });
  await h.ready();

  // 設定を開くと、保存された値が欄に入る
  h.fire('settings-open', 'click');
  await h.settle();
  a.equal(h.el('display-paste-confirm').checked, true);
  a.equal(h.el('connect-close-tab').checked, false);
  a.equal(h.el('connect-resize-notice').checked, false);

  // 置き場所：貼り付けの確認は「表示とキー」、あとの2つは「接続」のタブの中にある
  const panelOf = id => { for (let n = h.el(id); n; n = n.parentNode) if (n.dataset && n.dataset.settingsPanel) return n.dataset.settingsPanel; return null; };
  a.equal(panelOf('display-paste-confirm'), 'display');
  a.equal(panelOf('connect-close-tab'), 'connect');
  a.equal(panelOf('connect-resize-notice'), 'connect');
  a.match(h.el('settings-panel-connect').textContent, /terminal length 0/);  // Cisco の説明

  // 表示とキーの保存：貼り付けの確認の欄も送る（保存の口は表示とキーのもの）
  h.el('display-paste-confirm').checked = false;
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(called(calls, 'comfort_save')[0][1].paste_confirm, false);
  a.equal(h.el('display-paste-confirm').checked, false);
  h.el('display-paste-confirm').checked = true;
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(called(calls, 'comfort_save')[1][1].paste_confirm, true);

  // 接続の保存：2つの欄を送る
  h.el('connect-close-tab').checked = true;
  h.el('connect-resize-notice').checked = true;
  h.fire('settings-save-all', 'click');
  await h.settle();
  const extra = called(calls, 'comfort_extra_save')[0][1];
  a.equal(extra.close_tab_on_disconnect, true);
  a.equal(extra.resize_notice_after_connect, true);
  a.equal(h.el('connect-close-tab').checked, true);
  closeSettings(h);

  // 機器の窓：「窓の大きさを知らせない」は選ぶ欄（全体の設定に従う／知らせる／知らせない。REQ-60 で並びを全体と同じ向きにした）。機器の値が入り、保存で送られる
  const select = h.el('dev-no-resize-notice');
  a.equal(select.tagName, 'SELECT');
  a.deepEqual(select.options.map(o => [o.value, o.textContent]), [['', '全体の設定に従う'], ['false', '通知する'], ['true', '通知しない']]);
  h.fire('device-add', 'click');  // 足す窓でも開く（欄の値は機器の値）
  await h.settle();
  a.equal(select.value, 'true');
  h.fire('dev-save', 'click');
  await h.settle();
  a.equal(called(calls, 'device_save')[0][2].no_resize_notice, 'true');
  deviceValue = '';
  h.fire('device-add', 'click');
  await h.settle();
  a.equal(select.value, '');  // 空は「全体の設定に従う」
  select.value = 'false';
  h.fire('dev-save', 'click');
  await h.settle();
  a.equal(called(calls, 'device_save')[1][2].no_resize_notice, 'false');
  return { ok: true };
};
