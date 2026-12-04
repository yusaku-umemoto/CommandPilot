'use strict';
// REQ-90（dom_harness.js が動かす。窓は開かない。値はすべて架空）：
// 起動時の帯：更新の結果の知らせ（更新しました／更新できなかった）と、起動時の確認の「新しい版がある」が両方あるとき、結果の知らせが残る
//   （後から返った確認の答えで上書きしない。［更新…］も出さない）。結果の知らせが無いときは、今までどおり「新しい版 X があります」と［更新…］が出る

const { installApi, called } = require('./common');

module.exports = async h => {
  const a = h.assert;
  const out = {};
  let notice = { ok: true, notice: null };
  let releaseStartup = null;
  const calls = installApi(h, {
    update_launch_notice: async () => notice,
    // 確認の答えは、ネットワークから後で返る形（結果の知らせより遅い）
    update_startup_check: async () => {
      await new Promise(resolve => { releaseStartup = resolve; });
      return { ok: true, state: 'newer', latest: '9.8.7' };
    },
  });
  const banner = () => h.el('update-banner');
  const text = () => h.el('update-banner-text').textContent;

  // ---- 結果の知らせが無い：確認の答えが返ると、新しい版の知らせと［更新…］が出る
  await h.ready();
  a.ok(releaseStartup !== null);
  a.equal(banner().hidden, true);   // 答えが返るまでは何も出ない
  releaseStartup();
  await h.settle();
  a.equal(banner().hidden, false);
  a.equal(text(), '新しい版 9.8.7 があります');
  a.equal(h.el('update-banner-open').hidden, false);
  h.fire('update-banner-close', 'click');
  out.plain = true;

  // ---- 失敗の知らせ＋新しい版がある：失敗の知らせが残る
  const failed = '更新できなかったので、元の版に戻しました。記録：/x/_update/last-failed.log';
  notice = { ok: true, notice: { kind: 'failed', text: failed } };
  releaseStartup = null;
  await h.ready();
  a.equal(text(), failed);
  a.equal(h.el('update-banner-open').hidden, true);
  a.ok(releaseStartup !== null);
  releaseStartup();   // 確認の答えが返る
  await h.settle();
  a.equal(called(calls, 'update_startup_check').length, 2);
  a.equal(banner().hidden, false);
  a.equal(text(), failed);   // 上書きされない
  a.equal(h.el('update-banner-open').hidden, true);   // ［更新…］も出ない
  out.failedKept = true;

  return out;
};
