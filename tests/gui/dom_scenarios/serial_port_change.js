'use strict';
// REQ-82 件31：シリアルのポートの選び方と［ポートを変えて再接続…］（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// USB シリアルが既定で選ばれる（シリアルではない口が先に来ても）・シリアルではない口しか無いときは空の項目・直接つないだシリアルのポート変更・
// 機器一覧から開いたタブの「この接続だけ」と「機器一覧の登録も変える」・保存が失敗したらつながない・開けなかったときの帯のボタン。

const { installApi, called, tabLabels } = require('./common');

const BT = { value: 'port:/dev/cu.Bluetooth-Incoming-Port', device: '/dev/cu.Bluetooth-Incoming-Port', group: 'not_serial', label: '/dev/cu.Bluetooth-Incoming-Port' };
const USB_A = { value: 'usb:0403:6001:EXAMPLE01', device: '/dev/cu.usbserial-1', group: 'usb', label: '/dev/cu.usbserial-1: USB Serial' };
const USB_B = { value: 'port:/dev/cu.usbmodem-2', device: '/dev/cu.usbmodem-2', group: 'usb', label: '/dev/cu.usbmodem-2: USB Modem' };

const optionTexts = select => select.children.map(option => option.textContent);

module.exports = async h => {
  const a = h.assert;
  let ports = [BT, USB_A, USB_B];   // 画面は並びを信用しすぎない：シリアルではない口が先に来ても、USB シリアルを選ぶ
  let gen = 0;
  let saveResult = { ok: true, applied: true, changed: true, items: [] };
  const registered = { host: USB_A.value, port: '9600' };
  const calls = installApi(h, {
    connect: async params => {
      if (params.device === '/dev/cu.fail') {
        return { ok: false, code: 'unreachable', message: 'シリアルポートを開けない（SerialException）。ほかの候補のポート：/dev/cu.usbserial-1: USB Serial。タブの右クリックの［ポートを変えて再接続…］で選び直せます', serial_retry: true };
      }
      if (params.host === '192.0.2.99') return { ok: false, code: 'unreachable', message: 'つながりませんでした' };
      gen += 1;
      const base = { ok: true, generation: gen, label: 'x', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}` };
      if (params.kind === 'telnet') return { ...base, kind: 'telnet' };
      if (params.kind === 'serial') return { ...base, kind: 'serial', serial: { device: params.device, port: params.device, baudrate: Number(params.baudrate) } };
      const override = params.serial_override;
      return { ...base, kind: 'serial', serial: override ? { device: override.device, port: '/dev/cu.usbmodem-2', baudrate: override.baudrate } : { device: registered.host, port: '/dev/cu.usbserial-1', baudrate: Number(registered.port) } };
    },
    device_detail: async name => (name === ''
      ? { ok: true, new: true, fields: {}, serial_ports: ports }
      : { ok: true, new: false, original: name, fields: { name, kind: 'serial', host: registered.host, port: registered.port, folder: '東京', login_username: '' }, serial_ports: ports }),
    device_save: async () => saveResult,
  });
  await h.ready();
  const select = h.el('device-select');

  // ---- 既定の選び方：シリアルではない口（Bluetooth）が先に来ても、USB シリアルが既定で選ばれる。シリアルではない口には注意書きが付く
  h.el('kind').value = 'serial';
  h.fire('kind', 'change');
  await h.settle();
  a.equal(select.value, USB_A.device);
  a.equal(h.el('device').value, USB_A.device);
  a.equal(optionTexts(select).some(text => text.includes('シリアル機器ではない可能性があります')), true);
  a.equal(optionTexts(select).filter(text => text.includes('Bluetooth')).every(text => text.includes('シリアル機器ではない可能性があります')), true);
  // シリアルではない口しか無いときは、先頭に空の項目を置いてそれを選ぶ（Bluetooth を選ばない）
  ports = [BT];
  h.el('device').value = '';
  h.fire('device-select', 'focus');
  await h.settle();
  a.equal(select.value, '');
  a.equal(optionTexts(select)[0], 'USB シリアルが見つかりません（一覧から選択するか、手動で入力）');
  a.equal(h.el('device').value, '');
  ports = [BT, USB_A, USB_B];

  // ---- 直接つないだシリアル：［ポートを変えて再接続…］
  h.fire('device-select', 'focus');
  await h.settle();
  h.el('baudrate').value = '9600';
  h.fire('connect-form', 'submit');
  await h.settle();
  a.equal(called(calls, 'connect')[0][1].device, USB_A.device);
  a.equal(called(calls, 'connect')[0][1].kind, 'serial');
  a.equal(tabLabels(h).length, 1);
  const menu = h.el('tab-menu');
  const openMenu = async index => {
    tabLabels(h)[index].dispatch('contextmenu', { clientX: 10, clientY: 10 });
    await h.settle();
  };
  await openMenu(0);
  a.equal(h.el('tab-menu-change-port').hidden, false);   // シリアルのタブには出る
  a.equal(h.el('tab-menu-change-port').disabled, false);
  h.fire('tab-menu-change-port', 'click');
  await h.settle();
  const dialog = h.el('port-change-dialog');
  a.equal(dialog.open, true);
  a.equal(h.el('port-change-current').textContent.includes(USB_A.device), true);
  a.equal(h.el('port-change-current').textContent.includes('9600'), true);
  a.equal(h.el('port-change-port').value, USB_A.device);   // 今のポートが選ばれている
  a.equal(h.el('port-change-baud').value, '9600');
  a.equal(h.el('port-change-scope').hidden, true);   // 機器一覧から開いたタブではないので、範囲は聞かない
  // 選び直して［再接続］：前の接続が切れ、選んだポートと速さで、同じタブにつながる
  h.el('port-change-port').value = USB_B.device;
  h.fire('port-change-port', 'change');
  h.el('port-change-baud').value = '115200';
  h.fire('port-change-ok', 'click');
  await h.settle();
  a.equal(dialog.open, false);
  a.equal(called(calls, 'disconnect').length, 1);
  a.equal(called(calls, 'disconnect')[0][1], 1);
  const reconnected = called(calls, 'connect')[1][1];
  a.equal(reconnected.kind, 'serial');
  a.equal(reconnected.device, USB_B.device);
  a.equal(reconnected.baudrate, '115200');
  a.equal(tabLabels(h).length, 1);   // 同じタブ
  // 手動で入力：入力欄が出る。速さの誤りは、つながずに理由を出す
  await openMenu(0);
  h.fire('tab-menu-change-port', 'click');
  await h.settle();
  a.equal(h.el('port-change-port').value, USB_B.device);
  a.equal(h.el('port-change-baud').value, '115200');
  h.el('port-change-port').value = '__manual__';
  h.fire('port-change-port', 'change');
  a.equal(h.el('port-change-manual-field').hidden, false);
  h.el('port-change-manual').value = 'COM9';
  h.el('port-change-baud').value = 'abc';
  h.fire('port-change-ok', 'click');
  await h.settle();
  a.equal(dialog.open, true);
  a.equal(h.el('port-change-message').textContent.includes('ボーレート'), true);
  a.equal(called(calls, 'connect').length, 2);   // つないでいない
  h.el('port-change-manual').value = '';
  h.fire('port-change-ok', 'click');
  await h.settle();
  a.equal(h.el('port-change-message').textContent.includes('ポート'), true);   // ポートが空
  h.el('port-change-manual').value = 'COM9';
  h.el('port-change-baud').value = '38400';
  h.fire('port-change-ok', 'click');
  await h.settle();
  a.equal(called(calls, 'connect')[2][1].device, 'COM9');
  a.equal(called(calls, 'connect')[2][1].baudrate, '38400');
  // キャンセル：何も呼ばない
  await openMenu(0);
  h.fire('tab-menu-change-port', 'click');
  await h.settle();
  a.equal(dialog.open, true);
  const before = called(calls, 'connect').length;
  h.fire('port-change-cancel', 'click');
  await h.settle();
  a.equal(dialog.open, false);
  a.equal(called(calls, 'connect').length, before);

  // ---- Telnet のタブには、この項目は出ない（隠れる）
  h.fire('new-tab', 'click');
  await h.settle();
  h.el('kind').value = 'telnet';
  h.fire('kind', 'change');
  h.el('host').value = '127.0.0.1';
  h.el('port').value = '2323';
  h.fire('connect-form', 'submit');
  await h.settle();
  await openMenu(1);
  a.equal(h.el('tab-menu-change-port').hidden, true);

  // ---- 機器一覧から開いたシリアルのタブ
  h.fire('new-tab', 'click');
  await h.settle();
  const tabsNow = tabLabels(h).length;
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  a.equal(tabLabels(h).length, tabsNow);   // 空いているタブで開く
  const deviceTab = tabsNow - 1;
  await openMenu(deviceTab);
  a.equal(h.el('tab-menu-change-port').hidden, false);
  h.fire('tab-menu-change-port', 'click');
  await h.settle();
  a.equal(dialog.open, true);
  a.equal(h.el('port-change-scope').hidden, false);   // 機器の登録も変えるかを聞く
  a.equal(h.el('port-change-scope-tab').checked, true);   // 既定は「この接続だけ」
  a.equal(h.el('port-change-scope-device').checked, false);
  a.equal(h.el('port-change-current').textContent.includes('/dev/cu.usbserial-1'), true);
  a.equal(h.el('port-change-port').value, USB_A.value);   // 機器一覧の指定（usb:…）で選ばれている
  a.equal(h.el('port-change-baud').value, '9600');

  // 「この接続だけ」：要求に serial_override が付く。機器一覧は保存しない
  h.el('port-change-port').value = USB_B.value;
  h.fire('port-change-port', 'change');
  h.el('port-change-baud').value = '115200';
  h.fire('port-change-ok', 'click');
  await h.settle();
  const onlyThis = called(calls, 'connect').slice(-1)[0][1];
  h.same(onlyThis.device_name, 'sw1');
  h.same(onlyThis.serial_override, { device: USB_B.value, baudrate: 115200 });
  a.equal(called(calls, 'device_save').length, 0);
  a.equal(called(calls, 'disconnect').length >= 2, true);   // 前の接続は切れた
  a.equal(tabLabels(h).length, tabsNow);   // 同じタブ
  // 後の［再接続］も、同じポートを使う（要求にも残っている）
  await openMenu(deviceTab);
  const connectsBefore = called(calls, 'connect').length;
  h.fire('reconnect', 'click');
  await h.settle();
  h.same(called(calls, 'connect')[connectsBefore][1].serial_override, { device: USB_B.value, baudrate: 115200 });

  // 「機器一覧の登録も変える」：保存の口にホストと速さが渡ってから、機器の名前だけでつながる（差し替えは付かない）
  await openMenu(deviceTab);
  h.fire('tab-menu-change-port', 'click');
  await h.settle();
  a.equal(h.el('port-change-current').textContent.includes(USB_B.value), true);   // 今は差し替えたポート
  h.el('port-change-port').value = USB_A.value;
  h.fire('port-change-port', 'change');
  h.el('port-change-baud').value = '38400';
  h.el('port-change-scope-device').checked = true;
  h.el('port-change-scope-tab').checked = false;
  const connectsBeforeSave = called(calls, 'connect').length;
  h.fire('port-change-ok', 'click');
  await h.settle();
  const saved = called(calls, 'device_save');
  a.equal(saved.length, 1);
  a.equal(saved[0][1], 'sw1');
  a.equal(saved[0][2].host, USB_A.value);
  a.equal(saved[0][2].port, '38400');
  a.equal(saved[0][2].name, 'sw1');   // 読んだ機器の欄を、そのまま使って2つだけ書き換える
  a.equal(called(calls, 'connect').length, connectsBeforeSave + 1);
  const afterSave = called(calls, 'connect').slice(-1)[0][1];
  a.equal(afterSave.device_name, 'sw1');
  a.equal(afterSave.serial_override, undefined);
  a.equal(dialog.open, false);

  // 保存が失敗したら、つながない（画面の中に理由を出し、閉じない）
  saveResult = { ok: false, code: 'invalid_input', message: '入力内容を確認してください', errors: { host: 'ホストの指定が正しくありません' } };
  await openMenu(deviceTab);
  h.fire('tab-menu-change-port', 'click');
  await h.settle();
  h.el('port-change-scope-device').checked = true;
  h.el('port-change-scope-tab').checked = false;
  const disconnectsBeforeFail = called(calls, 'disconnect').length;
  const connectsBeforeFail = called(calls, 'connect').length;
  h.fire('port-change-ok', 'click');
  await h.settle();
  a.equal(dialog.open, true);
  a.equal(h.el('port-change-message').textContent.includes('ホストの指定が正しくありません'), true);
  a.equal(called(calls, 'connect').length, connectsBeforeFail);
  a.equal(called(calls, 'disconnect').length, disconnectsBeforeFail);   // 切ってもいない
  // 確認が要る答え（保存されていない）も、つながない
  saveResult = { ok: true, applied: false, confirm: true, token: 'x' };
  h.fire('port-change-ok', 'click');
  await h.settle();
  a.equal(dialog.open, true);
  a.equal(h.el('port-change-message').textContent.includes('機器の編集画面'), true);
  a.equal(called(calls, 'connect').length, connectsBeforeFail);
  h.fire('port-change-cancel', 'click');
  await h.settle();

  // ---- 開けなかったとき：帯に［ポートを変えて再接続…］が出る。押すと同じ画面が開き、選び直してつなぎ直せる
  h.fire('new-tab', 'click');
  await h.settle();
  h.el('kind').value = 'serial';
  h.fire('kind', 'change');
  await h.settle();
  h.el('device').value = '/dev/cu.fail';
  h.el('baudrate').value = '9600';
  h.fire('connect-form', 'submit');
  await h.settle();
  const failedTab = tabLabels(h).length - 1;
  a.equal(h.el('band').hidden, false);
  a.equal(h.el('band-body').textContent.includes('ほかの候補のポート'), true);
  a.equal(h.el('band-change-port').hidden, false);
  a.equal(h.el('tab-menu-change-port').hidden, false);   // メニューの項目も、描き直しで出ている
  await openMenu(failedTab);
  a.equal(h.el('tab-menu-change-port').hidden, false);   // つながらなかったシリアルのタブにも出る
  h.fire('tab-menu-change-port', 'click');
  await h.settle();
  a.equal(dialog.open, true);
  a.equal(h.el('port-change-scope').hidden, true);
  h.fire('port-change-cancel', 'click');
  await h.settle();
  h.fire('band-change-port', 'click');
  await h.settle();
  a.equal(dialog.open, true);
  h.el('port-change-port').value = USB_A.device;
  h.fire('port-change-port', 'change');
  h.el('port-change-baud').value = '9600';
  h.fire('port-change-ok', 'click');
  await h.settle();
  a.equal(called(calls, 'connect').slice(-1)[0][1].device, USB_A.device);
  a.equal(h.el('band-change-port').hidden, true);   // つながったので、帯は消えた
  // シリアルではない接続の失敗には、このボタンは出ない
  h.fire('new-tab', 'click');
  await h.settle();
  h.el('kind').value = 'telnet';
  h.fire('kind', 'change');
  h.el('device').value = '';
  h.el('host').value = '192.0.2.99';
  h.fire('connect-form', 'submit');
  await h.settle();
  a.equal(h.el('band').hidden, false);
  a.equal(h.el('band-change-port').hidden, true);
  return { ok: true };
};
