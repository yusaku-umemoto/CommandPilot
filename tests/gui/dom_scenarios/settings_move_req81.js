'use strict';
// REQ-81 件15：設定の画面（ダイアログ）を、メインウィンドウの中でドラッグで動かせる・最大化／元に戻すができる。
// 簡易の DOM（dom_harness.js）には本物の配置が無いので、画面の大きさ（window.innerWidth/innerHeight）と、設定の画面の大きさ（getBoundingClientRect）を
// シナリオが決めて、はみ出さないことを見る。本物の窓での動きは test_window_ui_req81.py（ui の印）が見る。値は架空。

const { installApi, EXTRA, DISPLAY, closeSettings } = require('./common');

module.exports = async h => {
  const a = h.assert;
  installApi(h, {
    settings_view: async () => ({ ok: true, display: DISPLAY, comfort_extra: EXTRA, stages: [{ value: 'semi_auto', label: '半自動', description: '' }],
      safety: [{ setting: 'safety.approval_stage', value: 'semi_auto', file: 'semi_auto', saved: 'semi_auto', pending: false },
        { setting: 'safety.host_key_auto_accept', value: false, file: false, saved: false, pending: false }],
      manual_edits: [], audit_problem: '', detection_error: '' }),
  });
  await h.ready();
  const out = {};
  const dialog = h.el('settings-dialog');
  const bar = h.el('settings-titlebar');
  const button = h.el('settings-maximize');
  // 設定の画面の大きさ：幅 800・高さ 600。今の位置は style の left/top（動かす前は、画面の真ん中）
  dialog.getBoundingClientRect = () => {
    const left = dialog.style.left ? parseFloat(dialog.style.left) : 190;
    const top = dialog.style.top ? parseFloat(dialog.style.top) : 90;
    return { left, top, width: 800, height: 600, right: left + 800, bottom: top + 600 };
  };
  const at = () => [parseFloat(dialog.style.left), parseFloat(dialog.style.top)];
  const pointer = (type, x, y, extra = {}) => bar.dispatch(type, { pointerId: 1, clientX: x, clientY: y, button: 0, ...extra });

  h.fire('settings-open', 'click');
  await h.settle();
  a.equal(dialog.open, true);
  a.equal(button.getAttribute('aria-label'), '最大化');   // アイコンのボタン：名前は aria-label（REQ-88 件37）
  a.equal(dialog.classList.contains('cp-dialog-moved'), false);   // 動かすまでは、真ん中のまま

  // 見出しの帯をドラッグすると動く
  pointer('pointerdown', 300, 100);
  pointer('pointermove', 340, 130);
  a.deepEqual(at(), [230, 120]);   // 190+40・90+30
  a.equal(dialog.classList.contains('cp-dialog-moved'), true);
  pointer('pointerup', 340, 130);
  pointer('pointermove', 500, 400);   // 離したあとは動かない
  a.deepEqual(at(), [230, 120]);
  out.moved = at();

  // メインウィンドウ（1180×780）からはみ出さない：右下へ大きく動かしても、画面の端で止まる。左上へ動かしても 0 で止まる
  pointer('pointerdown', 300, 100);
  pointer('pointermove', 2000, 2000);
  a.deepEqual(at(), [1180 - 800, 780 - 600]);
  pointer('pointermove', -2000, -2000);
  a.deepEqual(at(), [0, 0]);
  pointer('pointerup', 0, 0);
  out.clamped = true;

  // ウィンドウの大きさが変わったときも、はみ出した分を押し戻す
  pointer('pointerdown', 300, 100);
  pointer('pointermove', 2000, 2000);
  pointer('pointerup', 2000, 2000);
  a.deepEqual(at(), [380, 180]);
  h.window.innerWidth = 900;
  h.window.innerHeight = 700;
  h.window.dispatch('resize');
  a.deepEqual(at(), [100, 100]);
  h.window.innerWidth = 1180;
  h.window.innerHeight = 780;
  out.resized = at();

  // ボタンの上から始めたドラッグは、動かさない
  const before = at();
  button.dispatch('pointerdown', { pointerId: 1, clientX: 10, clientY: 10, button: 0 });
  bar.dispatch('pointermove', { pointerId: 1, clientX: 400, clientY: 400 });
  a.deepEqual(at(), before);

  // 最大化：ボタンで切り替わり、名前（aria-label）は［元に戻す］になる。最大化している間は動かせない
  button.click();
  a.equal(dialog.classList.contains('cp-dialog-maximized'), true);
  a.equal(button.getAttribute('aria-label'), '元に戻す');
  a.equal(button.getAttribute('aria-pressed'), 'true');
  a.equal(dialog.style.left, '');
  pointer('pointerdown', 300, 100);
  pointer('pointermove', 600, 300);
  a.equal(dialog.style.left, '');
  pointer('pointerup', 600, 300);
  button.click();   // 元に戻すと、動かした位置に戻る
  a.equal(dialog.classList.contains('cp-dialog-maximized'), false);
  a.equal(button.getAttribute('aria-label'), '最大化');
  a.deepEqual(at(), before);
  out.maximizeToggle = true;

  // 見出しのダブルクリックでも切り替わる（ボタンのダブルクリックでは二重に切り替えない）
  bar.dispatch('dblclick');
  a.equal(dialog.classList.contains('cp-dialog-maximized'), true);
  bar.dispatch('dblclick');
  a.equal(dialog.classList.contains('cp-dialog-maximized'), false);
  bar.dispatch('dblclick', {});
  button.dispatch('dblclick');
  a.equal(dialog.classList.contains('cp-dialog-maximized'), true);   // 上の bar の dblclick で最大化。button の dblclick は、帯への知らせで target がボタンなので何もしない
  button.click();
  a.equal(dialog.classList.contains('cp-dialog-maximized'), false);
  out.dblclick = true;

  // 閉じて開き直しても、位置と最大化の状態は覚えている（アプリを開いている間）
  closeSettings(h);
  a.equal(dialog.open, false);
  h.fire('settings-open', 'click');
  await h.settle();
  a.deepEqual(at(), before);
  button.click();
  closeSettings(h);
  h.fire('settings-open', 'click');
  await h.settle();
  a.equal(dialog.classList.contains('cp-dialog-maximized'), true);
  a.equal(button.getAttribute('aria-label'), '元に戻す');
  out.remembered = true;
  return out;
};
