'use strict';
// 切断したらタブを閉じる（REQ-31）。閉じるかは Python が決め（知らせ・答えの「閉じる」の印）、画面は印に従うだけ。
// 印が無ければタブは残る（つながらなかったとき・AI の作業の途中で切れたとき・設定がオフのときは、印が付かない）。

const { installApi, called, tabLabels, connectFromForm } = require('./common');

const titles = h => tabLabels(h).map(el => el.textContent);
const pasteEvent = text => ({ clipboardData: { getData: () => text } });
const paneOf = (h, index) => h.el('terminal').children.filter(el => el.className === 'cp-term-pane' || el.className.startsWith('cp-term-pane'))[index];

module.exports = async h => {
  const a = h.assert;
  let n = 0;
  let closeMark = true;   // disconnect の答えの印
  const calls = installApi(h, {
    connect: async params => {
      if (params.host === '192.0.2.99') return { ok: false, code: 'login_failed', message: '認証に失敗しました' };
      n += 1;
      return { ok: true, generation: n, label: `${params.host}:${params.port}`, raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${n}`, log_state: 'recording' };
    },
    disconnect: async () => ({ ok: true, close_tab: closeMark }),
    paste: async (gen, text) => ({ ok: true, confirm: true, token: 'tk', lines: 2, text }),
  });
  await h.ready();
  await connectFromForm(h);              // T1
  h.fire('new-tab', 'click');
  await connectFromForm(h);              // T2
  h.same(titles(h), ['T1', 'T2']);

  // 機器の側から切られた（close_tab の印あり）→ そのタブが閉じる。ほかのタブは残る
  h.receive({ type: 'closed', gen: 2, reason: 'disconnected', message: '接続が切れた', close_tab: true });
  h.same(titles(h), ['T1']);
  a.equal(called(calls, 'disconnect').length, 0);  // 機器から切れたあとの片付けは Python がしている（画面はもう一度閉じる口を呼ばない）

  // 印が無い切断は、タブを残す：「[切断]」と理由の帯が出る（読めるように残す）
  h.receive({ type: 'closed', gen: 1, reason: 'disconnected', message: '最初から断られた', close_tab: false });
  h.same(titles(h), ['T1']);
  a.equal(h.el('band').hidden, false);
  a.match(h.el('band-body').textContent, /最初から断られた/);
  a.equal(h.el('status-main').textContent, '未接続');
  a.equal(h.el('log-state').hidden, true);  // 接続していないので、ログの状態の印は消える

  // 印の欄が無い古い知らせでも、タブは残る
  h.fire('new-tab', 'click');
  await connectFromForm(h);              // T3（gen 3）
  h.receive({ type: 'closed', gen: 3, reason: 'disconnected', message: '切れた' });
  h.same(titles(h), ['T1', 'T3']);

  // つながらなかったとき（認証の失敗など）：タブを残して、理由を帯に出す
  h.fire('new-tab', 'click');
  h.el('host').value = '192.0.2.99';
  h.fire('connect-form', 'submit');
  await h.settle();
  h.same(titles(h), ['T1', 'T3', '新しいタブ']);
  a.match(h.el('band-body').textContent, /認証に失敗しました/);

  // 人が「切断」を押した：disconnect の答えに close_tab があればタブが閉じる
  tabLabels(h)[1].click();  // T3（未接続）：切断は押せない。T4 を作って接続する
  h.fire('new-tab', 'click');
  await connectFromForm(h);              // T4（gen 4）
  const before = titles(h);
  h.fire('disconnect', 'click');
  await h.settle();
  a.equal(called(calls, 'disconnect').length, 1);
  a.equal(titles(h).length, before.length - 1);  // 閉じた
  a.equal(titles(h).includes('T4'), false);

  // 答えに印が無い（設定がオフ・AI の番の途中）：タブは残り、「未接続」になる（接続の欄が出る）
  closeMark = false;
  h.fire('new-tab', 'click');
  await connectFromForm(h);              // T5（gen 5）
  const kept = titles(h);
  h.fire('tab-menu-disconnect', 'click');  // タブのメニューの「切断」も同じ処理
  await h.settle();
  h.same(titles(h), kept);
  a.equal(h.el('status-main').textContent, '未接続');
  a.equal(h.el('connect-form').hidden, false);

  // 開いている貼り付けの確認の窓は、そのタブが閉じるとき一緒に閉じる
  closeMark = true;
  h.fire('new-tab', 'click');
  await connectFromForm(h);              // T6（gen 6）
  const panes = h.el('terminal').children.filter(el => el.className.includes('cp-term-pane'));
  panes[panes.length - 1].dispatch('paste', pasteEvent('a\nb'));
  await h.settle();
  a.equal(h.el('paste-dialog').open, true);
  h.receive({ type: 'closed', gen: 6, reason: 'disconnected', message: '切れた', close_tab: true });
  await h.settle();
  a.equal(h.el('paste-dialog').open, false);
  a.equal(h.el('paste-body').value, '');
  a.equal(titles(h).includes('T6'), false);

  // 最後の1つのタブが閉じたら、新しい空のタブが開く（接続の欄が見える）
  h.fire('new-tab', 'click');   // いちばん後ろの新しいタブだけを残す
  while (tabLabels(h).length > 1) {
    h.all('#tabs .cp-tab-close')[0].click();
    await h.settle();
  }
  await connectFromForm(h);
  a.equal(titles(h).length, 1);
  h.receive({ type: 'closed', gen: n, reason: 'disconnected', message: '切れた', close_tab: true });
  h.same(titles(h), ['新しいタブ']);
  a.equal(h.el('connect-form').hidden, false);
  return { titles: titles(h) };
};
