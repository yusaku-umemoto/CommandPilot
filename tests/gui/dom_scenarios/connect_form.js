'use strict';
// 接続の欄は、接続中もいつも出す（REQ-82 件28）。使っているタブで［接続］を押すと、新しいタブでつなぐ（今のタブは切らない）。
// タブのメニューの項目（切断・同じ機器をもう1つのタブで開く・つなぎ直し・ポートを変えて再接続…）。

const { installApi, called, tabLabels, connectFromForm } = require('./common');

module.exports = async h => {
  const a = h.assert;
  let n = 0;
  const generations = [1, 2, 3, 4, 5, 6, 7, 8];
  const calls = installApi(h, {
    connect: async params => {
      if (params.host === '192.0.2.99') return { ok: false, code: 'unreachable', message: 'つながりませんでした' };
      n += 1;
      return { ok: true, generation: generations[n - 1], label: `${params.host}:${params.port}`, raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${n}` };
    },
  });
  await h.ready();
  const form = h.el('connect-form');
  const advanced = h.el('connect-advanced');
  const out = {};

  // 初めは接続していないので、接続の欄が見える。切断のボタン（状態の行の右）は見えない。詳しい設定は閉じている
  a.equal(form.hidden, false);
  a.equal(h.el('disconnect').hidden, true);
  a.equal(advanced.open, false);
  out.initial = { form: form.hidden, disconnect: h.el('disconnect').hidden };

  // つながらなかったときも、欄は見える。空いているタブなので、新しいタブは開かない
  h.el('host').value = '192.0.2.99';
  h.fire('connect-form', 'submit');
  await h.settle();
  a.equal(form.hidden, false);
  a.equal(called(calls, 'connect').length, 1);
  a.equal(tabLabels(h).length, 1);

  // 詳しい設定を開き、接続する → 接続しても欄は見えたまま。詳しい設定の値も今までどおり接続に渡る
  advanced.open = true;
  h.el('legacy').checked = true;
  h.el('encoding').value = 'shift_jis';
  h.el('enter').value = 'CRLF';
  h.el('backspace').value = 'BS';
  await connectFromForm(h);
  const params = called(calls, 'connect')[1][1];
  h.same([params.legacy, params.encoding, params.enter, params.backspace], [true, 'shift_jis', 'CRLF', 'BS']);
  a.equal(form.hidden, false);
  a.equal(h.el('connect').disabled, false);   // 接続中も［接続］は押せる
  a.equal(h.el('host').disabled, false);
  a.equal(tabLabels(h).length, 1);
  a.equal(h.el('disconnect').hidden, false);
  a.equal(h.el('disconnect').disabled, false);
  a.equal(h.el('status-main').textContent.startsWith('接続中'), true);

  // 接続中のタブで、欄に別のホストを入れて［接続］：新しいタブが1つ増え、そこで欄の値でつながる。今のタブは切らない
  h.el('host').value = '192.0.2.50';
  h.el('port').value = '2424';
  h.fire('connect-form', 'submit');
  await h.settle();
  a.equal(tabLabels(h).length, 2);
  a.equal(called(calls, 'connect').length, 3);
  const second = called(calls, 'connect')[2][1];
  a.equal(second.host, '192.0.2.50');
  a.equal(second.port, '2424');
  a.equal(called(calls, 'disconnect').length, 0);   // 前のタブの切断の口は呼ばれない
  a.equal(form.hidden, false);
  a.equal(h.el('status-main').textContent.startsWith('接続中'), true);
  out.newTabOnConnect = tabLabels(h).length;

  // 元のタブへ戻っても、まだつながっている（切れていない）
  tabLabels(h)[0].click();
  await h.settle();
  a.equal(h.el('disconnect').hidden, false);
  a.equal(form.hidden, false);

  // 状態の行の「切断」で戻る：欄は見えたまま、切断のボタンは隠れる
  h.fire('disconnect', 'click');
  await h.settle();
  a.equal(called(calls, 'disconnect').length, 1);
  a.equal(form.hidden, false);
  a.equal(h.el('disconnect').hidden, true);

  // 切れた（空いた）タブで［接続］を押すと、そのタブで接続する：タブは増えない
  const tabsBefore = tabLabels(h).length;
  await connectFromForm(h);
  a.equal(tabLabels(h).length, tabsBefore);
  a.equal(form.hidden, false);

  // 新しいタブ → 元のタブへ戻る → 新しいタブへ行く：どこでも欄は見える
  h.fire('new-tab', 'click');
  await h.settle();
  a.equal(tabLabels(h).length, tabsBefore + 1);
  a.equal(form.hidden, false);
  tabLabels(h)[0].click();
  await h.settle();
  a.equal(form.hidden, false);
  tabLabels(h)[tabsBefore].click();
  await h.settle();
  a.equal(form.hidden, false);
  tabLabels(h)[0].click();
  await h.settle();
  a.equal(form.hidden, false);

  // Python から「切れた」知らせが届く（機器から切れた）と、そのタブは空く。欄は見える
  h.receive({ type: 'closed', gen: 3, reason: 'disconnected', message: '接続が切れました' });
  await h.settle();
  a.equal(form.hidden, false);
  out.afterClosed = form.hidden;

  // 設定ファイルを読めないときだけ、［接続］は押せない（このシナリオでは読めている）
  a.equal(h.el('connect').disabled, false);

  // タブの右クリック：メニューが開く（登録コマンド・切断・同じ機器をもう1つのタブで開く・つなぎ直し・ポートを変えて再接続…）。上の欄には切断などのボタンが無い
  const menu = h.el('tab-menu');
  a.equal(menu.hidden, true);
  tabLabels(h)[0].dispatch('contextmenu', { clientX: 40, clientY: 20 });
  await h.settle();
  a.equal(menu.hidden, false);
  a.equal(menu.querySelectorAll('.cp-menu-item').map(item => item.textContent).join('|'), '登録コマンド|切断|同じ機器をもう1つのタブで開く|再接続|ポートを変えて再接続…');
  a.equal(h.el('tab-menu-change-port').hidden, true);   // シリアルのタブではないので、この項目は隠れる
  a.equal(form.querySelectorAll('#disconnect, #new-same, #reconnect').length, 0);
  // 開いたタブは今のタブになり、接続していないので、切断は押せず、つなぎ直しなどは前の設定があれば押せる
  a.equal(h.el('tab-menu-disconnect').disabled, true);
  a.equal(h.el('new-same').disabled, false);
  a.equal(h.el('reconnect').disabled, false);

  // 「同じ機器をもう1つのタブで開く」：新しいタブで、同じ設定で接続する
  const before = called(calls, 'connect').length;
  const tabsBeforeSame = tabLabels(h).length;
  h.fire('new-same', 'click');
  await h.settle();
  a.equal(menu.hidden, true);  // 選ぶと閉じる
  a.equal(called(calls, 'connect').length, before + 1);
  a.equal(tabLabels(h).length, tabsBeforeSame + 1);
  const same = called(calls, 'connect')[before][1];
  a.equal(same.host, '127.0.0.1');   // 右クリックしたタブ（欄から接続し直したタブ）の設定
  a.equal(same.password, undefined);  // パスワードは付けない
  a.equal(form.hidden, false);

  // 接続中のタブの右クリックの「切断」と「つなぎ直し」
  const last = tabLabels(h).length - 1;
  tabLabels(h)[last].dispatch('contextmenu', { clientX: 10, clientY: 10 });
  a.equal(h.el('tab-menu-disconnect').disabled, false);
  const disconnectsBefore = called(calls, 'disconnect').length;
  h.fire('tab-menu-disconnect', 'click');
  await h.settle();
  a.equal(called(calls, 'disconnect').length, disconnectsBefore + 1);
  a.equal(form.hidden, false);
  tabLabels(h)[last].dispatch('contextmenu', { clientX: 10, clientY: 10 });
  const beforeReconnect = called(calls, 'connect').length;
  h.fire('reconnect', 'click');
  await h.settle();
  a.equal(called(calls, 'connect').length, beforeReconnect + 1);
  a.equal(tabLabels(h).length, last + 1);  // 同じタブで開き直す
  a.equal(form.hidden, false);

  // メニューは、外をクリック・Esc で閉じる
  tabLabels(h)[0].dispatch('contextmenu', { clientX: 5, clientY: 5 });
  a.equal(menu.hidden, false);
  h.document.dispatch('pointerdown', {});
  a.equal(menu.hidden, true);
  tabLabels(h)[0].dispatch('contextmenu', { clientX: 5, clientY: 5 });
  a.equal(menu.hidden, false);
  h.document.dispatch('keydown', { key: 'Escape' });
  a.equal(menu.hidden, true);
  // メニューの中のクリックでは、押す前に閉じない
  tabLabels(h)[0].dispatch('contextmenu', { clientX: 5, clientY: 5 });
  menu.dispatch('pointerdown', {});
  a.equal(menu.hidden, false);

  // 「登録コマンド」の項目は、そのタブの一覧を開く
  h.api.commands_available = async () => ({ ok: true, commands: [], hidden: [], has_device: false, device: '' });
  h.fire('tab-menu-commands', 'click');
  await h.settle();
  a.equal(h.el('commands-dialog').open, true);
  return out;
};
