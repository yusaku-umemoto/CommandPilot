'use strict';
// 右クリックの貼り付けは、Python の側のクリップボードの口（paste_clipboard）を呼ぶ。画面の側のクリップボードは読まない（REQ-31。
// WKWebView が、クリックの直後でない読み取りを断るため）。Ctrl+V も同じ道（REQ-70：Python の側で読む。画面の側では読まない）。
// 読めなかった知らせの帯は、×で閉じられる。

const { installApi, called, connectFromForm } = require('./common');

const paneOf = h => h.el('terminal').children.find(el => el.className === 'cp-term-pane');
const ctrlV = () => ({ type: 'keydown', key: 'v', ctrlKey: true, metaKey: false, altKey: false, shiftKey: false, isComposing: false, keyCode: 86, preventDefault() {} });

module.exports = async h => {
  const a = h.assert;
  let readCount = 0;
  let screenText = '';
  let screenFails = false;
  h.navigator.clipboard.readText = async () => {
    readCount += 1;
    if (screenFails) throw new Error('NotAllowedError');
    return screenText;
  };
  let pythonReply = { ok: true, confirm: false };
  const calls = installApi(h, {
    input_action: async (gen, key) => ({ ok: true, action: 'paste' }),
    paste_clipboard: async () => pythonReply,
    paste: async (gen, text) => ({ ok: true, confirm: false }),
  });
  await h.ready();
  await connectFromForm(h);
  const out = {};

  // 右クリック：Python の側の口を呼ぶ。画面の側のクリップボードは読まない
  paneOf(h).dispatch('contextmenu', { clientX: 5, clientY: 5 });
  await h.settle(8);
  h.same(called(calls, 'input_action').map(call => call.slice(1)), [[1, 'right_click', false]]);
  a.equal(called(calls, 'paste_clipboard').length, 1);
  h.same(called(calls, 'paste_clipboard')[0].slice(1), [1]);
  a.equal(readCount, 0);  // navigator.clipboard.readText() は呼ばれていない
  a.equal(called(calls, 'paste').length, 0);

  // Python が確認の札を返したら（確認の設定がオン）、確認の窓が開く
  pythonReply = { ok: true, confirm: true, token: 'tk-2', lines: 2, text: 'a\nb' };
  paneOf(h).dispatch('contextmenu', { clientX: 5, clientY: 5 });
  await h.settle(8);
  a.equal(h.el('paste-dialog').open, true);
  a.equal(h.el('paste-body').value, 'a\nb');
  h.fire('paste-cancel', 'click');
  await h.settle();

  // 読めなかったとき（空・文字でない）：Python の理由の文が帯に出る。何も送らない。×で閉じられる
  pythonReply = { ok: false, code: 'clipboard_unreadable', message: 'クリップボードを読めませんでした（空か、文字ではないものが入っています）' };
  paneOf(h).dispatch('contextmenu', { clientX: 5, clientY: 5 });
  await h.settle(8);
  a.equal(h.el('band').hidden, false);
  a.match(h.el('band-body').textContent, /クリップボードを読めませんでした/);
  a.equal(h.el('paste-dialog').open, false);
  h.fire('band-close', 'click');
  a.equal(h.el('band').hidden, true);  // 消せる
  a.equal(readCount, 0);

  // Ctrl+V（REQ-70）：右クリックと同じ道。Python の側でクリップボードを読む。画面の側のクリップボードは、読めるかどうかに関わらず読まない
  // （Windows の WebView2 が、押すたびに「クリップボードの参照」の許可の窓を出すため）
  const terminal = h.Terminal.all[0];
  const before = called(calls, 'paste_clipboard').length;
  pythonReply = { ok: true, confirm: false };
  screenText = 'show version\nshow clock';  // 画面の側に読める文字があっても、使わない
  terminal.keyHandler(ctrlV());
  await h.settle(8);
  a.equal(readCount, 0);
  a.equal(called(calls, 'paste_clipboard').length, before + 1);
  h.same(called(calls, 'paste_clipboard')[before].slice(1), [1]);
  a.equal(called(calls, 'paste').length, 0);  // 画面の側から貼り付けの口へ文字を渡さない（読むのは Python）

  // 画面の側の読み取りが断られる状態でも、同じ（Python の側の口を1回呼ぶ）
  screenFails = true;
  terminal.keyHandler(ctrlV());
  await h.settle(8);
  a.equal(called(calls, 'paste_clipboard').length, before + 2);
  a.equal(readCount, 0);

  // Python が読めなかったときは、右クリックと同じく帯に理由が出る
  screenFails = false;
  pythonReply = { ok: false, code: 'clipboard_unreadable', message: 'クリップボードを読めませんでした（空か、文字ではないものが入っています）' };
  terminal.keyHandler(ctrlV());
  await h.settle(8);
  a.equal(called(calls, 'paste_clipboard').length, before + 3);
  a.equal(h.el('band').hidden, false);
  a.match(h.el('band-body').textContent, /クリップボードを読めませんでした/);
  a.equal(called(calls, 'paste').length, 0);
  out.reads = readCount;
  return out;
};
