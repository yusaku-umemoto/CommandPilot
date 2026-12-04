'use strict';
// REQ-70：Ctrl+V は、画面の側でクリップボードを読まない（Windows の WebView2 が押すたびに許可の窓を出すため）。Python の側の口（paste_clipboard）だけを使い、
// 貼り付けは1回に1つだけ受け付ける（前の貼り付けが終わる前＝答えが返る前・確認の窓が開いている間に重ねて押した分は捨てる）。
// 「Ctrl+V を機器へ送信する」の設定のときの Ctrl+V は、捨てない。複数行の確認（設定でオン）は今までどおり当たる。

const { installApi, called, connectFromForm } = require('./common');

const ctrlV = () => ({ type: 'keydown', key: 'v', ctrlKey: true, metaKey: false, altKey: false, shiftKey: false, isComposing: false, keyCode: 86, preventDefault() {} });

module.exports = async h => {
  const a = h.assert;
  let screenReads = 0;
  h.navigator.clipboard.readText = async () => {
    screenReads += 1;
    return 'screen text';
  };
  const waiting = [];   // 答えを遅らせている paste_clipboard の、答える関数
  let action = 'paste';
  const calls = installApi(h, {
    input_action: async () => ({ ok: true, action }),
    paste_clipboard: () => new Promise(resolve => { waiting.push(resolve); }),
    paste: async () => ({ ok: true, confirm: false }),
    paste_answer: async () => ({ ok: true }),
  });
  await h.ready();
  await connectFromForm(h);
  const terminal = h.Terminal.all[0];
  const press = async () => {
    terminal.keyHandler(ctrlV());
    await h.settle(4);
  };

  // 0. 続けて3回押しても（Python の答えを待たずに押しても）、貼り付けは1回だけ。答えが返ったあとに、まとめて貼られない
  terminal.keyHandler(ctrlV());
  terminal.keyHandler(ctrlV());
  terminal.keyHandler(ctrlV());
  await h.settle(8);
  a.equal(called(calls, 'paste_clipboard').length, 1);
  waiting.shift()({ ok: true, confirm: false });
  await h.settle(8);
  a.equal(called(calls, 'paste_clipboard').length, 1);
  a.equal(waiting.length, 0);
  a.equal(screenReads, 0);

  // 1. 答えを待っている間に3回押しても、Python の側の口は1回だけ。画面の側のクリップボードは読まない
  await press();
  await press();
  await press();
  a.equal(called(calls, 'paste_clipboard').length, 2);
  a.equal(screenReads, 0);
  // 2. 答えを待っている間に、さらに押した分も捨てる（答えが返ったあとに、まとめて貼られない）
  await press();
  await press();
  waiting.shift()({ ok: true, confirm: false });
  await h.settle(8);
  a.equal(called(calls, 'paste_clipboard').length, 2);
  a.equal(called(calls, 'paste').length, 0);   // 画面の側から文字を渡さない
  // 3. 答えが返ったあとは、また貼り付けられる
  await press();
  a.equal(called(calls, 'paste_clipboard').length, 3);
  waiting.shift()({ ok: false, code: 'clipboard_unreadable', message: 'クリップボードを読めませんでした' });   // 読めなかったときも、印は下りる
  await h.settle(8);
  a.equal(h.el('band').hidden, false);
  await press();
  a.equal(called(calls, 'paste_clipboard').length, 4);

  // 4. 複数行の確認（設定でオン）：確認の窓が開いている間に押しても増えない。答えた（やめる）あとは、また貼り付けられる
  waiting.shift()({ ok: true, confirm: true, token: 'tk-1', lines: 2, text: 'show version\nshow clock' });
  await h.settle(8);
  a.equal(h.el('paste-dialog').open, true);
  a.equal(h.el('paste-body').value, 'show version\nshow clock');
  await press();
  await press();
  a.equal(called(calls, 'paste_clipboard').length, 4);
  h.fire('paste-cancel', 'click');
  await h.settle(8);
  a.equal(h.el('paste-dialog').open, false);
  h.same(called(calls, 'paste_answer').map(call => call.slice(1)), [[1, 'tk-1', false]]);
  await press();
  a.equal(called(calls, 'paste_clipboard').length, 5);
  // 確認の窓で「送る」を押したあとも、また貼り付けられる
  waiting.shift()({ ok: true, confirm: true, token: 'tk-2', lines: 2, text: 'a\nb' });
  await h.settle(8);
  h.fire('paste-send', 'click');
  await h.settle(8);
  h.same(called(calls, 'paste_answer').map(call => call.slice(1)).pop(), [1, 'tk-2', true, 'a\nb']);
  await press();
  a.equal(called(calls, 'paste_clipboard').length, 6);
  // Esc も「やめる」と同じで、印が下りる
  waiting.shift()({ ok: true, confirm: true, token: 'tk-3', lines: 2, text: 'c\nd' });
  await h.settle(8);
  h.el('paste-dialog').dispatch('cancel');
  await h.settle(8);
  await press();
  a.equal(called(calls, 'paste_clipboard').length, 7);
  waiting.shift()({ ok: true, confirm: false });
  await h.settle(8);

  // 5. 「Ctrl+V を機器へ送信する」の設定のとき（Python の答えが「機器へ送った」）は、貼り付けの途中に押しても捨てない（Python の口へ聞く）
  await press();   // 貼り付けを1つ途中にしておく
  a.equal(called(calls, 'paste_clipboard').length, 8);
  const before = called(calls, 'input_action').length;
  action = 'sent';
  await press();
  await press();
  waiting.shift()({ ok: true, confirm: false });   // 順番の列は、途中の貼り付けが済んでから進む
  await h.settle(8);
  a.equal(called(calls, 'input_action').length, before + 2);   // 押した分は、Python に渡った（機器へ ^V を送る）。捨てない
  a.equal(called(calls, 'paste_clipboard').length, 8);
  // 送信の設定のときは、貼り付けの道を通らない
  await press();
  a.equal(called(calls, 'paste_clipboard').length, 8);
  a.equal(screenReads, 0);
  return { calls: called(calls, 'paste_clipboard').length };
};
