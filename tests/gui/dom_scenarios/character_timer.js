'use strict';
// REQ-76：起動の絵（キャラクターがオンのとき）は、何もしなくても 1.2 秒で消える（dom_harness.js が動かす。窓は開かない）。
// 1秒たっても、まだ消えていない（短くても1秒以上は出る）。消えたあとは、キーを捕まえる口が残らない。

const { installApi, DISPLAY, EXTRA } = require('./common');

const ON = { ...DISPLAY, character: true, character_name: 'ルディ' };
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

module.exports = async h => {
  const a = h.assert;
  installApi(h, {
    app_info: async () => ({ ok: true, display: ON, comfort_extra: EXTRA, can_connect: true,
      manual_edit_count: 0, audit_problem: '', detection_error: '' }),
  });
  const captures = () => h.document.listeners.filter(l => l.type === 'keydown' && l.capture).length;
  const base = captures();
  await h.ready();
  a.equal(h.el('cp-splash').hidden, false);
  await sleep(800);
  a.equal(h.el('cp-splash').hidden, false);   // 短すぎない
  await sleep(700);   // 合わせて約 1.5 秒
  a.equal(h.el('cp-splash').hidden, true);
  a.equal(captures(), base);
  return { timer: true };
};
