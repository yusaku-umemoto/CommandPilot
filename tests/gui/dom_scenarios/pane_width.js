'use strict';
// 機器一覧の枠の幅：覚えた幅で開く・境目のドラッグ・矢印キー・窓より広いときは縮める（設定の値は直さない）・0 は既定。

const { EXTRA, installApi, called } = require('./common');

module.exports = async h => {
  const a = h.assert;
  let extra = { ...EXTRA, devices_pane_width: 300 };
  const calls = installApi(h, {
    app_info: async () => ({ ok: true, display: {}, comfort_extra: extra, can_connect: true, manual_edit_count: 0,
      audit_problem: '', detection_error: '' }),
    comfort_extra_save: async values => {
      if (values.devices_pane_width === 500) return { ok: false, code: 'write_error', message: '設定ファイルを書けませんでした' };
      extra = { ...extra, ...values };
      return { ok: true, comfort_extra: extra };
    },
  });
  const pane = h.el('devices-pane');
  const splitter = h.el('devices-splitter');
  // 覚えた幅（300）で開く。覚えていない（0）なら、既定の幅（スタイルを付けない＝ CSS の 16em）
  await h.ready();
  a.equal(pane.style.width, '300px');
  const out = { restored: pane.style.width };

  // 境目のドラッグ：動かしている間は幅が変わり、離したときに設定へ書く（1回）
  splitter.dispatch('pointerdown', { button: 0, clientX: 300 });
  h.document.dispatch('pointermove', { clientX: 420 });
  a.equal(pane.style.width, '420px');
  a.equal(called(calls, 'comfort_extra_save').length, 0);  // 離すまでは書かない
  h.document.dispatch('pointerup', {});
  await h.settle();
  a.equal(called(calls, 'comfort_extra_save').length, 1);
  h.same(called(calls, 'comfort_extra_save')[0][1], { devices_pane_width: 420 });
  h.document.dispatch('pointermove', { clientX: 700 });  // 離したあとに動かしても、幅は変わらない
  a.equal(pane.style.width, '420px');

  // 最小（160）と最大（窓の幅から端末の分を残した幅）に収まる
  splitter.dispatch('pointerdown', { button: 0, clientX: 420 });
  h.document.dispatch('pointermove', { clientX: 10 });
  a.equal(pane.style.width, '160px');
  h.document.dispatch('pointermove', { clientX: 5000 });
  a.equal(pane.style.width, '940px');  // ワークスペースの幅 1180 から端末の分 240 を残す
  h.document.dispatch('pointerup', {});
  await h.settle();
  h.same(called(calls, 'comfort_extra_save')[1][1], { devices_pane_width: 940 });

  // 動かさずに押して離しただけでは、書かない
  splitter.dispatch('pointerdown', { button: 0, clientX: 940 });
  h.document.dispatch('pointerup', {});
  await h.settle();
  a.equal(called(calls, 'comfort_extra_save').length, 2);

  // 右クリックなど左以外のボタンでは動かない
  splitter.dispatch('pointerdown', { button: 2, clientX: 940 });
  h.document.dispatch('pointermove', { clientX: 200 });
  a.equal(pane.style.width, '940px');

  // 矢印キー：16 ずつ。少し待ってから書く
  splitter.dispatch('keydown', { key: 'ArrowLeft' });
  a.equal(pane.style.width, '924px');
  splitter.dispatch('keydown', { key: 'ArrowLeft' });
  a.equal(pane.style.width, '908px');
  splitter.dispatch('keydown', { key: 'Tab' });  // ほかのキーは何もしない
  a.equal(pane.style.width, '908px');
  await new Promise(resolve => setTimeout(resolve, 500));
  await h.settle();
  a.equal(called(calls, 'comfort_extra_save').length, 3);
  h.same(called(calls, 'comfort_extra_save')[2][1], { devices_pane_width: 908 });  // 続けて押した分は、1回にまとめて書く

  // 書けなかったときは、機器一覧の下の知らせに理由を出す
  splitter.dispatch('pointerdown', { button: 0, clientX: 0 });
  h.document.dispatch('pointermove', { clientX: 500 });
  h.document.dispatch('pointerup', {});
  await h.settle();
  a.match(h.el('devices-edit-message').textContent, /書けませんでした/);

  // 機器一覧を隠したら、境目も隠れる（出したら戻る）
  h.fire('devices-toggle', 'click');
  a.equal(splitter.hidden, true);
  h.fire('devices-toggle', 'click');
  a.equal(splitter.hidden, false);

  // 窓が狭くなったら、覚えた幅より小さい幅で見せる。設定の値は直さない
  const saves = called(calls, 'comfort_extra_save').length;
  h.window.innerWidth = 700;
  h.el('workspace').constructor.prototype.__defineGetter__('clientWidth', () => 500);
  h.window.dispatch('resize');
  a.equal(pane.style.width, '260px');  // 500 - 240。最小の 160 を下回らない範囲
  a.equal(called(calls, 'comfort_extra_save').length, saves);
  out.shrunk = pane.style.width;

  // 幅を覚えていない（0）起動では、既定の幅（スタイルを付けない）
  extra = { ...extra, devices_pane_width: 0 };
  await h.ready();
  a.equal(pane.style.width, '');
  out.default = pane.style.width;
  return out;
};
