'use strict';
// REQ-67：AI が新しいタブを開く（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 後ろでタブを作る（元のタブの表示は奪わない）・題・「AI が使用中」の帯・届かなければ空のタブを閉じる・知らない鍵の確認を断ると取り消しを送る・
// 閉じる知らせでタブが閉じる。

const { installApi, called, tabLabels } = require('./common');

const titles = h => tabLabels(h).map(el => el.textContent);
const selected = h => tabLabels(h).map(el => el.attrs['aria-selected']);

module.exports = async h => {
  const a = h.assert;
  const result = {};
  let n = 0;
  let behavior = 'ok';
  const calls = installApi(h, {
    connect: async params => {
      if (behavior === 'unreachable') return { ok: false, code: 'unreachable', message: '接続できません', ai_close: true };
      if (behavior === 'unknown_key') {
        return { ok: false, code: 'host_key_unknown', message: '初めて接続するホストです', host: '192.0.2.22', port: 22, target: '192.0.2.22:22',
          key_type: 'ssh-ed25519', fingerprint: 'SHA256:abc', stage: { index: 1, count: 1, label: '1/1段目', device: 'core2', target: '192.0.2.22:22' },
          passcode: 'pc1', ai_request: params.ai_request };
      }
      n += 1;
      return { ok: true, generation: 10 + n, label: '192.0.2.22:22', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: 'core2 - SSH [AI が開いた]', log_state: 'recording' };
    },
    ai_tab_cancel: async () => ({ ok: true, cancelled: true }),
  });
  await h.ready();
  const first = tabLabels(h).length;
  a.equal(first, 1);

  // ---- 開けたとき：後ろでタブができ、元のタブのまま。接続の呼び出しに頼みの番号が付く。題に「AI が開いた」
  h.receive({ type: 'ai_open_tab', id: 'r1', device_name: 'core2', origin_gen: 1, origin_device: 'core1' });
  await h.settle();
  a.equal(tabLabels(h).length, 2);
  a.deepEqual(selected(h), ['true', 'false']);   // 元のタブの表示を奪わない
  const connects = called(calls, 'connect');
  a.equal(connects.length, 1);
  a.equal(connects[0][1].device_name, 'core2');
  a.equal(connects[0][1].ai_request, 'r1');
  a.equal(titles(h)[1], 'core2 - SSH [AI が開いた]');
  result.opened = { titles: titles(h), selected: selected(h) };

  // ---- 「AI が使用中」の帯：新しいタブを見ているときだけ出る。返したら消える。タブは残る
  h.receive({ type: 'ai_borrowed', gen: 11, active: true, origin_gen: 1, origin_device: 'core1' });
  a.equal(h.el('ai-borrowed-band').hidden, true);   // 見ているのは元のタブ
  tabLabels(h)[1].click();
  await h.settle();
  a.equal(h.el('ai-borrowed-band').hidden, false);
  a.equal(h.el('ai-borrowed-band').textContent, 'AI が使用中（元のタブ core1）');
  tabLabels(h)[0].click();
  await h.settle();
  a.equal(h.el('ai-borrowed-band').hidden, true);
  tabLabels(h)[1].click();
  await h.settle();
  h.receive({ type: 'ai_borrowed', gen: 11, active: false, origin_gen: 1, origin_device: '' });
  a.equal(h.el('ai-borrowed-band').hidden, true);
  a.equal(tabLabels(h).length, 2);   // 返した後もタブは残る
  a.equal(titles(h)[1], 'core2 - SSH [AI が開いた]');   // 題の印も残る
  result.borrowed = { after_return: titles(h) };

  // ---- 失敗の理由の帯（新しいタブに出る）
  h.receive({ type: 'ai_tab_notice', gen: 11, level: 'warning', text: '最初のプロンプトが出ません。AI は止まりました' });
  a.equal(h.el('band').hidden, false);
  a.match(h.el('band-body').textContent, /最初のプロンプトが出ません/);

  // ---- 届かなかったとき：一度もつながらなかった空のタブは閉じる
  behavior = 'unreachable';
  tabLabels(h)[0].click();
  await h.settle();
  h.receive({ type: 'ai_open_tab', id: 'r2', device_name: 'core3', origin_gen: 1, origin_device: 'core1' });
  await h.settle();
  a.equal(tabLabels(h).length, 2);   // できたタブはすぐ閉じた（残っているのは元のタブと r1 のタブ）
  a.deepEqual(selected(h), ['true', 'false']);
  a.equal(called(calls, 'connect')[1][1].ai_request, 'r2');
  a.equal(called(calls, 'ai_tab_cancel').length, 0);   // 答えは Python が済ませている

  // ---- 知らないホストキー：確認の帯が新しいタブに出る。断ると取り消しを送る（AI の作業は止まる）
  behavior = 'unknown_key';
  h.receive({ type: 'ai_open_tab', id: 'r3', device_name: 'core2', origin_gen: 1, origin_device: 'core1' });
  await h.settle();
  a.equal(tabLabels(h).length, 3);
  a.deepEqual(selected(h), ['true', 'false', 'false']);   // ここでも元のタブの表示のまま
  a.match(tabLabels(h)[2].textContent, /質問/);   // 確認待ちのタブに注意の印
  tabLabels(h)[2].click();
  await h.settle();
  a.equal(h.el('band').hidden, false);
  a.equal(h.el('band-accept').hidden, false);
  a.equal(h.el('band-cancel').hidden, false);
  h.fire('band-cancel', 'click');
  await h.settle();
  const cancels = called(calls, 'ai_tab_cancel');
  a.equal(cancels.length, 1);
  a.equal(cancels[0][1], 'r3');
  a.equal(called(calls, 'cancel_host_key').length, 1);
  result.hostkey = { cancelled: cancels[0][1] };

  // ---- 閉じる知らせ（名前が合わなかったとき）：新しく開いたタブが閉じる
  const before = tabLabels(h).length;
  h.receive({ type: 'ai_tab_closed', gen: 11 });
  await h.settle();
  a.equal(tabLabels(h).length, before - 1);
  result.closed = { count: tabLabels(h).length };
  return result;
};
