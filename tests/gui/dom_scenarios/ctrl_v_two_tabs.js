'use strict';
// REQ-70（レビューの指摘）：タブAの貼り付けの確認の窓が開いたあとに、タブBの確認が届いて窓が置き換わっても、Aの「貼り付け中」の印が残らない。
// 残ると、Aの Ctrl+V・右クリックの貼り付けが、切断まで何も言わずに捨てられる。

const { installApi, called } = require('./common');

const ctrlV = () => ({ type: 'keydown', key: 'v', ctrlKey: true, metaKey: false, altKey: false, shiftKey: false, isComposing: false, keyCode: 86, preventDefault() {} });

module.exports = async h => {
  const a = h.assert;
  let gen = 0;
  const waiting = {};   // gen → 答えを遅らせている paste_clipboard の、答える関数
  const calls = installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: `127.0.0.1:${gen}`, raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}` }; },
    input_action: async () => ({ ok: true, action: 'paste' }),
    paste_clipboard: tabGen => new Promise(resolve => { waiting[tabGen] = resolve; }),
    paste_answer: async () => ({ ok: true }),
  });
  await h.ready();
  const connect = async () => {
    h.el('host').value = '127.0.0.1';
    h.el('port').value = '2323';
    h.el('kind').value = 'telnet';
    h.fire('connect-form', 'submit');
    await h.settle();
  };
  await connect();
  h.fire('new-tab', 'click');
  await h.settle();
  await connect();
  const [termA, termB] = h.Terminal.all;
  const readsOf = tabGen => called(calls, 'paste_clipboard').filter(call => call[1] === tabGen).length;

  // A と B が、ほぼ同時に貼り付ける（どちらも Python の答え待ち）
  termA.keyHandler(ctrlV());
  termB.keyHandler(ctrlV());
  await h.settle(8);
  a.equal(readsOf(1), 1);
  a.equal(readsOf(2), 1);
  // A の確認が先に開き、そのあとに B の確認が届いて、窓が B に置き換わる
  waiting[1]({ ok: true, confirm: true, token: 'tk-a', lines: 2, text: 'a1\na2' });
  await h.settle(8);
  a.equal(h.el('paste-dialog').open, true);
  a.equal(h.el('paste-body').value, 'a1\na2');
  waiting[2]({ ok: true, confirm: true, token: 'tk-b', lines: 2, text: 'b1\nb2' });
  await h.settle(8);
  a.equal(h.el('paste-body').value, 'b1\nb2');
  // A の印は下りている：A でもう一度押すと、Python の側の口へ届く（捨てられない）
  termA.keyHandler(ctrlV());
  await h.settle(8);
  a.equal(readsOf(1), 2);
  // B は、確認の窓の答えが済むまで、重ねて押した分を捨てる（今までどおり）
  termB.keyHandler(ctrlV());
  await h.settle(8);
  a.equal(readsOf(2), 1);
  h.fire('paste-cancel', 'click');
  await h.settle(8);
  h.same(called(calls, 'paste_answer').map(call => call.slice(1)), [[2, 'tk-b', false]]);
  termB.keyHandler(ctrlV());
  await h.settle(8);
  a.equal(readsOf(2), 2);
  return { a: readsOf(1), b: readsOf(2) };
};
