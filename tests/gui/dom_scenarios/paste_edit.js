'use strict';
// 貼り付けの確認の窓の中身を直せる（REQ-31）：直した中身が答えの口へ渡る。行数の表示は直した中身に合わせて変わる。空にしたら「送る」を押せない。

const { installApi, called, connectFromForm } = require('./common');

const pasteEvent = text => ({ clipboardData: { getData: () => text } });
const paneOf = h => h.el('terminal').children.find(el => el.className === 'cp-term-pane');

module.exports = async h => {
  const a = h.assert;
  const calls = installApi(h, {
    paste: async (gen, text) => ({ ok: true, confirm: true, token: 'tk-1', lines: text.split('\n').length, text }),
    paste_answer: async () => ({ ok: true }),
  });
  await h.ready();
  await connectFromForm(h);
  const dialog = h.el('paste-dialog');
  const body = h.el('paste-body');
  const summary = h.el('paste-summary');
  const send = h.el('paste-send');
  const input = value => {
    body.value = value;
    body.dispatch('input');
  };
  const out = {};

  // 貼り付けの事件 → 確認の窓。中身は直せる欄（value）に入り、行数の文が出る。入力の位置はいつもどおり「やめる」
  paneOf(h).dispatch('paste', pasteEvent('show version\nshow clock\nshow ip route'));
  await h.settle();
  a.equal(dialog.open, true);
  a.equal(body.value, 'show version\nshow clock\nshow ip route');
  a.equal(body.tagName, 'TEXTAREA');
  a.match(summary.textContent, /3 行を貼り付けます/);
  a.equal(send.disabled, false);
  a.equal(h.el('paste-cancel').focused, true);

  // 直すと、行数が直した中身に合わせて変わる（末尾の改行の後の空の行は数えない）
  input('a\nb');
  a.match(summary.textContent, /2 行を貼り付けます/);
  input('a\nb\n');
  a.match(summary.textContent, /2 行を貼り付けます/);
  input('a\r\nb\rc\n\nd');
  a.match(summary.textContent, /5 行を貼り付けます/);  // CRLF・CR・LF のどれでも1つの改行。空の行は数える

  // 空にしたら「送る」を押せない。押しても、答えの口は呼ばない（窓は開いたまま）
  input('');
  a.equal(send.disabled, true);
  a.match(summary.textContent, /空/);
  h.fire('paste-send', 'click');
  await h.settle();
  a.equal(called(calls, 'paste_answer').length, 0);
  a.equal(dialog.open, true);

  // 直した中身を入れて「送る」→ 直した中身が答えの口へ渡る（元の中身ではない）
  input('show interfaces\nshow clock');
  a.equal(send.disabled, false);
  h.fire('paste-send', 'click');
  await h.settle();
  h.same(called(calls, 'paste_answer').map(call => call.slice(1)), [[1, 'tk-1', true, 'show interfaces\nshow clock']]);
  a.equal(dialog.open, false);
  a.equal(body.value, '');  // 窓を閉じたら、中身を残さない

  // 直さずに送る：見せた中身のまま答えの口へ渡る
  paneOf(h).dispatch('paste', pasteEvent('x\ny'));
  await h.settle();
  h.fire('paste-send', 'click');
  await h.settle();
  h.same(called(calls, 'paste_answer')[1].slice(1), [1, 'tk-1', true, 'x\ny']);

  // 「やめる」：直した中身を渡さず、送らない答えだけを返す
  paneOf(h).dispatch('paste', pasteEvent('p\nq'));
  await h.settle();
  input('edited but cancelled');
  h.fire('paste-cancel', 'click');
  await h.settle();
  h.same(called(calls, 'paste_answer')[2].slice(1), [1, 'tk-1', false]);
  a.equal(dialog.open, false);

  // 確認の窓の中身は、HTML として入れない（値として入れる。文字は textContent・value だけ）
  paneOf(h).dispatch('paste', pasteEvent('<b>x</b>\n<script>1</script>'));
  await h.settle();
  a.equal(body.value, '<b>x</b>\n<script>1</script>');
  a.equal(body.children.length, 0);
  h.fire('paste-cancel', 'click');
  out.lastSummary = summary.textContent;
  return out;
};
