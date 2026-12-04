'use strict';
// 知らせの帯の×（REQ-31）：ふつうの帯は消える。答えを求める帯（知らない鍵の確認・違う鍵の受け入れ直し・登録コマンドを送っている間）は、
// ×で閉じたら「やめる」と同じ動きにする（黙って先へ進めない）。下げた安全の設定の表示（lowered-banner）には×が無い。

const { installApi, called, tabLabels, connectFromForm } = require('./common');

module.exports = async h => {
  const a = h.assert;
  let mode = 'ok';
  let n = 0;
  const calls = installApi(h, {
    connect: async params => {
      if (mode === 'unknown') return { ok: false, code: 'host_key_unknown', message: '初めて', host: '192.0.2.1', port: 22, key_type: 'ssh-ed25519', fingerprint: 'SHA256:AAAA', passcode: 'pc-1', stage: { count: 1 } };
      if (mode === 'changed') return { ok: false, code: 'host_key_changed', message: '違う', host: '192.0.2.1', port: 22, expected_fingerprint: 'SHA256:OLD', actual_fingerprint: 'SHA256:NEW', known_hosts: '/k', stage: { count: 1 }, replace_available: true, replace_passcode: 'rp-1', old_fingerprint: 'SHA256:OLD', new_fingerprint: 'SHA256:NEW', old_key_type: 'ssh-ed25519', new_key_type: 'ssh-ed25519', type_name: 'sw1' };
      n += 1;
      return { ok: true, generation: n, label: `${params.host}:${params.port}`, raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: mode === 'lowered' ? '承認：自動' : '', title: `T${n}` };
    },
    command_stop: async () => ({ ok: true }),
  });
  await h.ready();
  const band = h.el('band');
  const close = h.el('band-close');
  const out = {};

  // 帯が出ていないときは、×も見えない
  a.equal(band.hidden, true);
  a.equal(close.hidden, true);
  a.equal(close.textContent, '×');

  // ふつうの帯（注意）：×を押すと、そのタブの帯が消える（「クリップボードを読めませんでした」のような帯）
  await connectFromForm(h);
  h.receive({ type: 'notice', gen: 1, code: 'clipboard_unreadable', level: 'warning', message: 'クリップボードを読めませんでした' });
  a.equal(band.hidden, false);
  a.equal(close.hidden, false);
  a.match(h.el('band-body').textContent, /クリップボードを読めませんでした/);
  h.fire('band-close', 'click');
  a.equal(band.hidden, true);
  a.equal(close.hidden, true);
  a.equal(called(calls, 'cancel_host_key').length, 0);  // ふつうの帯を閉じても、Python は呼ばない

  // 帯はタブごと：別のタブの帯は、閉じても残る
  h.fire('new-tab', 'click');
  await connectFromForm(h);
  h.receive({ type: 'notice', gen: 2, code: 'x', level: 'error', message: '二つ目のタブの誤り' });
  tabLabels(h)[0].click();
  h.receive({ type: 'notice', gen: 1, code: 'y', level: 'error', message: '一つ目のタブの誤り' });
  h.fire('band-close', 'click');  // 今のタブ（一つ目）の帯だけが消える
  a.equal(band.hidden, true);
  tabLabels(h)[1].click();
  a.equal(band.hidden, false);
  a.match(h.el('band-body').textContent, /二つ目のタブの誤り/);
  h.fire('band-close', 'click');
  a.equal(band.hidden, true);

  // 知らない鍵の確認（受け入れて接続／やめる）：×は「やめる」と同じ（受け入れず、確認を取り消す）
  h.fire('new-tab', 'click');
  mode = 'unknown';
  h.el('host').value = '192.0.2.1';
  h.fire('connect-form', 'submit');
  await h.settle();
  a.equal(h.el('band-accept').hidden, false);
  a.equal(h.el('band-cancel').hidden, false);
  a.equal(close.hidden, false);
  h.fire('band-close', 'click');
  await h.settle();
  h.same(called(calls, 'cancel_host_key').map(call => call[1]), ['pc-1']);  // 「やめる」と同じ：確認を取り消す
  a.equal(band.hidden, true);
  a.equal(called(calls, 'accept_and_connect').length, 0);  // 黙って先へ進まない（受け入れていない）
  a.equal(h.el('connect').disabled, false);  // 確認の待ちが解けて、また接続できる

  // 違う鍵の受け入れ直し：×は、受け入れ直しの確認を取り消す（記録は変えない）
  mode = 'changed';
  h.fire('connect-form', 'submit');
  await h.settle();
  a.equal(h.el('band-replace').hidden, false);
  h.fire('band-close', 'click');
  await h.settle();
  h.same(called(calls, 'cancel_host_key').map(call => call[1]), ['pc-1', 'rp-1']);
  a.equal(band.hidden, true);
  a.equal(called(calls, 'replace_and_connect').length, 0);

  // 登録コマンドを送っている間の帯：×は「次を送らない」と同じ（Ctrl+C は送らない）。送り続けたまま帯だけを消すことはしない
  mode = 'ok';
  h.fire('connect-form', 'submit');
  await h.settle();
  const gen = n;
  h.receive({ type: 'registered', gen, reason: 'start', message: '登録コマンドを送っています', running: true, level: 'info' });
  a.equal(h.el('band-stop').hidden, false);
  // 送っている間に出たほかの知らせ（クリップボード）の×は、その帯を消すだけ。登録コマンドは止めない（command_stop を呼ばない）
  h.receive({ type: 'notice', gen, code: 'clipboard_unreadable', level: 'warning', message: 'クリップボードを読めませんでした' });
  a.match(h.el('band-body').textContent, /クリップボードを読めませんでした/);
  h.fire('band-close', 'click');
  await h.settle();
  a.equal(called(calls, 'command_stop').length, 0);
  a.equal(band.hidden, false);  // 登録コマンドの帯と中止のボタンに戻る
  a.match(h.el('band-body').textContent, /登録コマンドを送っています/);
  a.equal(h.el('band-stop').hidden, false);
  a.equal(h.el('band-stop-ctrlc').hidden, false);
  h.fire('band-close', 'click');
  await h.settle();
  h.same(called(calls, 'command_stop').map(call => call.slice(1)), [[gen, false]]);  // 「次を送らない」（Ctrl+C なし）
  a.equal(band.hidden, false);  // 送りが止まった知らせ（Python の知らせ）が来るまで、帯は残る
  h.receive({ type: 'registered', gen, reason: 'stopped', message: '送りを止めました', running: false, level: 'warning' });
  a.match(h.el('band-body').textContent, /送りを止めました/);
  h.fire('band-close', 'click');
  a.equal(band.hidden, true);  // 送りが終わった後の帯は、ふつうの帯と同じく消える

  // 下げた安全の設定の表示は別の要素で、×を持たない（ADR-0005 決定4：常に表示）
  mode = 'lowered';
  h.fire('new-tab', 'click');
  await connectFromForm(h);
  const lowered = h.el('lowered-banner');
  a.equal(lowered.hidden, false);
  a.equal(lowered.textContent, '承認：自動');
  a.equal(lowered.querySelectorAll('button').length, 0);
  h.fire('band-close', 'click');  // 帯の×を押しても、下げた設定の表示は消えない
  a.equal(lowered.hidden, false);
  out.loweredHasNoClose = lowered.querySelectorAll('button').length === 0 && !band.contains(lowered);
  return out;
};
