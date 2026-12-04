'use strict';
// REQ-76：起動の絵（キャラクターがオンのとき）の消え方（dom_harness.js が動かす。窓は開かない）。
// （時間で消えるほうは character_timer.js）
// もう一つ：キーを押すと消えるが、そのキーは止めない（下の画面へそのまま通る）。

const { installApi, DISPLAY, EXTRA } = require('./common');

const ON = { ...DISPLAY, character: true, character_name: 'ルディ' };
const keydownCaptures = h => h.document.listeners.filter(l => l.type === 'keydown' && l.capture).length;

module.exports = async h => {
  const a = h.assert;
  const out = {};
  installApi(h, {
    app_info: async () => ({ ok: true, display: ON, comfort_extra: EXTRA, can_connect: true,
      manual_edit_count: 0, audit_problem: '', detection_error: '' }),
  });
  const base = keydownCaptures(h);
  await h.ready();
  a.equal(h.el('cp-splash').hidden, false);
  a.equal(keydownCaptures(h), base + 1);   // 出ている間だけ、キーを捕まえる

  // ---- キーを押すと消える。そのキーは止めない（preventDefault も stopPropagation も呼ばない）
  const event = h.document.dispatch('keydown', { key: 'a' });
  a.equal(h.el('cp-splash').hidden, true);
  a.equal(event.defaultPrevented2, false);
  a.equal(event.stopped, false);
  a.equal(keydownCaptures(h), base);
  out.key = true;
  return out;
};
