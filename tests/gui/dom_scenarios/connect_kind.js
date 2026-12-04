'use strict';
// 接続方式の表示（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 左上の接続欄が Telnet のままでも、機器一覧から開く接続は機器の名前だけを渡し、接続中の表示と失敗の帯には、実際に使った方式が出る。

const { installApi, called } = require('./common');

module.exports = async h => {
  const a = h.assert;
  let fail = true;
  const calls = installApi(h, {
    connect: async params => (fail
      ? { ok: false, code: 'login_failed', message: '認証に失敗した', tried_kind: 'ssh', tried_label: 'sw1（192.0.2.10:22）' }
      : { ok: true, kind: 'ssh', generation: 1, label: 'sw1（192.0.2.10:22）', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: 'T' }),
  });
  await h.ready();
  h.el('kind').value = 'telnet';
  h.fire('kind', 'change');
  const find = el => {
    if (el.dataset && el.dataset.name === 'sw1') return el;
    for (const child of el.children || []) {
      const hit = find(child);
      if (hit) return hit;
    }
    return null;
  };
  const open = async () => {
    find(h.el('device-tree')).dispatch('dblclick', {});
    await h.settle();
  };
  await open();
  const params = called(calls, 'connect')[0][1];
  a.equal(params.device_name, 'sw1');
  a.equal('kind' in params, false);
  a.equal(h.el('band-body').children.map(line => line.textContent).join('|'), '接続先：SSH sw1（192.0.2.10:22）|認証に失敗した');
  fail = false;
  await open();
  a.equal(h.el('status-main').textContent.includes('接続中：SSH sw1（192.0.2.10:22）'), true);
  return { failed: true, connected: true };
};
