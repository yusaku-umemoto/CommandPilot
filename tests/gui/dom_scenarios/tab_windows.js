'use strict';
// レビューの指摘（REQ-31）：タブが閉じたとき、そのタブの窓（ログの切り替え・登録コマンドの確認・貼り付けの確認）が残らない。
// つないだ2つのタブで、端末ログの状態が別々に出る。つなぎ直しとタブの×は、閉じる印（close_tab）を見ない。ログのメニューの最初の入力の位置は隠れた項目に入らない。

const { installApi, called, tabLabels, connectFromForm } = require('./common');

const view = (state, raw = 'a.log') => ({ state, directory: '/data/logs', raw_log: raw, events_log: 'a.events.jsonl' });
const titles = h => tabLabels(h).map(el => el.textContent);
const panes = h => h.el('terminal').children.filter(el => el.className.includes('cp-term-pane'));
const pasteEvent = text => ({ clipboardData: { getData: () => text } });

module.exports = async h => {
  const a = h.assert;
  let n = 0;
  let releasePaste = null;
  const calls = installApi(h, {
    connect: async params => {
      n += 1;
      return { ok: true, generation: n, label: `${params.host}:${params.port}`, raw_log: `l${n}.log`, events_log: `l${n}.events.jsonl`, lowered: '', title: `T${n}`, log_state: 'recording' };
    },
    disconnect: async () => ({ ok: true, close_tab: true }),   // 閉じる印は、いつも真で返る
    log_pause: async gen => ({ ok: true, log: view('paused', `l${gen}.log`) }),
    log_switch_defaults: async () => ({ ok: true, name: 'n', directory: '/data/logs' }),
    commands_available: async () => ({ ok: true, has_device: false, device: '', hidden: [],
      commands: [{ origin: '全体', name: '版', mode: 'continuous', line_interval_ms: 0, lines: 1, hidden_by: '', mode_label: '続けて送る', description: '' }] }),
    command_prepare: async (gen) => ({ ok: true, token: 'ck', target: 'x', tab: `T${gen}`, name: '版', origin: '全体', mode: 'continuous',
      line_interval_ms: 0, lines: 1, warning: '', text: 'show version' }),
    paste: async (gen, text) => new Promise(resolve => { releasePaste = () => resolve({ ok: true, confirm: true, token: 'pt', lines: 2, text }); }),
  });
  await h.ready();
  const mark = h.el('log-state');
  const badge = h.el('log-badge');
  const menu = h.el('log-menu');

  await connectFromForm(h);              // T1（gen 1）
  h.fire('new-tab', 'click');
  await connectFromForm(h);              // T2（gen 2）
  h.same(titles(h), ['T1', 'T2']);

  // ---- つないだ2つのタブで、状態が別々に出る（片方だけ一時停止）
  h.fire('log-state', 'click');
  h.fire('log-menu-pause', 'click');     // T2 を止める
  await h.settle();
  a.equal(mark.textContent, 'ログ一時停止中');
  a.equal(badge.hidden, false);
  tabLabels(h)[0].click();               // T1 は記録中のまま
  a.equal(mark.textContent, '● ログ記録中');
  a.equal(badge.hidden, false);   // 記録中も右上に出る（REQ-85 件24）
  tabLabels(h)[1].click();
  a.equal(mark.textContent, 'ログ一時停止中');
  a.equal(badge.hidden, false);
  // Python の知らせは、その番号のタブにだけ効く
  h.receive({ type: 'log_state', gen: 1, ...view('failed', 'l1.log') });
  a.equal(mark.textContent, 'ログ一時停止中');   // 今の T2 は変わらない
  tabLabels(h)[0].click();
  a.equal(mark.textContent, 'ログ書き込みエラー');

  // ---- ログのメニューの最初の入力の位置は、隠れた項目に入らない
  tabLabels(h)[1].click();               // T2（一時停止中）
  menu.querySelectorAll('.cp-menu-item').forEach(item => { item.focused = false; });
  h.fire('log-state', 'click');
  const focused = menu.querySelectorAll('.cp-menu-item').filter(item => item.focused === true).map(item => item.textContent);
  h.same(focused, ['再開']);             // 隠れた「一時停止」ではなく、いちばん上に見える「再開」
  h.fire('log-menu-resume', 'click');    // メニューを閉じる

  // ---- ほかのタブの窓は、閉じるタブに巻き込まれない。閉じるタブの窓は残らない
  tabLabels(h)[0].click();               // T1 に切り替えて、ログの切り替えの窓を開く
  h.fire('log-state', 'click');
  h.fire('log-menu-pause', 'click');
  await h.settle();
  h.fire('log-state', 'click');
  h.fire('log-menu-switch', 'click');
  await h.settle();
  a.equal(h.el('log-switch-dialog').open, true);
  h.receive({ type: 'closed', gen: 2, reason: 'disconnected', message: '切れた', close_tab: true });   // T2 が閉じる
  h.same(titles(h), ['T1']);
  a.equal(h.el('log-switch-dialog').open, true);   // T1 の窓は残る

  // T1 の登録コマンドの確認の窓も開く
  h.fire('tab-menu-commands', 'click');
  await h.settle();
  const row = h.all('.cp-cmd-row')[0];
  row.click();
  h.fire('commands-prepare', 'click');
  await h.settle();
  a.equal(h.el('command-confirm-dialog').open, true);
  h.receive({ type: 'closed', gen: 1, reason: 'disconnected', message: '切れた', close_tab: true });   // T1 が閉じる
  await h.settle();
  a.equal(h.el('log-switch-dialog').open, false);       // ログの切り替えの窓が残らない
  a.equal(h.el('command-confirm-dialog').open, false);  // 登録コマンドの確認の窓も残らない
  a.equal(h.el('commands-dialog').open, false);
  h.same(titles(h), ['新しいタブ']);

  // ---- 貼り付けの確認：答えが届く前にタブが閉じたら、別のタブの上に窓を開かない
  await connectFromForm(h);              // gen 3
  panes(h)[0].dispatch('paste', pasteEvent('a\nb'));
  await h.settle();
  a.equal(typeof releasePaste, 'function');
  h.receive({ type: 'closed', gen: 3, reason: 'disconnected', message: '切れた', close_tab: true });
  h.same(titles(h), ['新しいタブ']);
  releasePaste();
  await h.settle(8);
  a.equal(h.el('paste-dialog').open, false);

  // ---- つなぎ直しは、閉じる印を見ない：印が真でも、タブは残って、つなぎ直される
  await connectFromForm(h);              // gen 4
  const before = called(calls, 'connect').length;
  h.fire('reconnect', 'click');
  await h.settle(8);
  a.equal(called(calls, 'disconnect').length >= 1, true);
  a.equal(called(calls, 'connect').length, before + 1);
  h.same(titles(h).length, 1);
  a.equal(h.el('status-main').textContent.startsWith('接続中'), true);

  // ---- タブの×は、閉じる印を見ない：その1つのタブだけが閉じる（disconnect は1回だけ）
  h.fire('new-tab', 'click');
  await connectFromForm(h);
  a.equal(titles(h).length, 2);
  const disconnects = called(calls, 'disconnect').length;
  h.all('#tabs .cp-tab-close')[1].click();
  await h.settle();
  a.equal(titles(h).length, 1);
  a.equal(called(calls, 'disconnect').length, disconnects + 1);
  return { titles: titles(h) };
};
