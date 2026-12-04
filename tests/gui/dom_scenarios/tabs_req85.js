'use strict';
// 端末・タブ・ログの画面の直し（REQ-85）：タブを16個開いても並びにあるのはタブと「＋」だけ・「登録コマンド ▾」は機器一覧の「選んだ機器に接続」の下・
// ログの所はタブの並びの外・操作の説明は「?」のツールチップ・ログのメニューの「ログを表示」・右上の「ログ記録中」「ログ停止中」・
// 「ログフォルダを開く」は上の帯の［設定］の左・一番下の行と秘密の注意の文は無い。

const { installApi, called, connectFromForm } = require('./common');

const view = (state, raw = 'a.log', events = 'a.events.jsonl') => ({ state, directory: '/data/logs', raw_log: raw, events_log: events });
const visibleItems = h => h.all('#log-menu .cp-menu-item').filter(el => !el.hidden).map(el => el.textContent);

module.exports = async h => {
  const a = h.assert;
  let viewResult = { ok: true };
  const calls = installApi(h, {
    connect: async params => ({ ok: true, generation: 1, label: `${params.host}:${params.port}`, raw_log: 'a.log', events_log: 'a.events.jsonl',
      lowered: '', title: 'T1', log_state: 'recording' }),
    log_pause: async () => ({ ok: true, log: view('paused') }),
    log_resume: async () => ({ ok: true, log: view('recording') }),
    open_log_folder: async () => ({ ok: true }),
    open_log_file: async () => viewResult,
  });
  await h.ready();

  // ---- 件21・19：タブを16個開いても、タブの並びにあるのはタブと「＋」だけ。登録コマンドは機器一覧の中。ログの所は並びの外
  for (let i = 0; i < 15; i += 1) h.fire('new-tab', 'click');
  await h.settle();
  const tabs = h.el('tabs');
  const items = tabs.children.filter(child => child.classList.contains('cp-tab-item'));
  a.equal(items.length, 16);
  a.equal(tabs.children.length, 17);
  a.equal(tabs.children.every(child => child.classList.contains('cp-tab-item') || child.id === 'new-tab'), true);
  a.equal(tabs.children[tabs.children.length - 1].id, 'new-tab');
  a.equal(h.el('commands-open').closest('#tabs'), null);
  a.equal(h.el('commands-open').closest('#devices-pane') !== null, true);
  const pane = h.el('device-connect').parentNode;
  a.equal(h.el('commands-open').parentNode, pane);
  const order = id => pane.children.indexOf(h.el(id));
  a.equal(order('commands-open') > order('device-connect'), true);   // 「選んだ機器に接続」より下
  a.equal(order('commands-open') > order('device-connect-hint'), true);
  a.equal(h.el('log-state').closest('#tabs'), null);
  a.equal(h.el('log-chip-input').closest('#tabs'), null);
  a.equal(h.el('log-state').closest('.cp-tabrow') !== null, true);
  // タブの右クリックのメニューの「登録コマンド」は残る
  a.equal(h.el('tab-menu-commands').textContent, '登録コマンド');

  // ---- 件13：操作の説明は小さな「?」のツールチップ。説明の段落はもう無い
  const helpButton = h.el('devices-help-button');
  const tip = h.el('devices-help');
  a.equal(helpButton.textContent, '?');
  a.equal(helpButton.getAttribute('aria-label'), '機器一覧の操作の説明');
  a.equal(helpButton.getAttribute('aria-describedby'), 'devices-help');
  a.equal(tip.getAttribute('role'), 'tooltip');
  a.match(tip.textContent, /右クリック（Shift\+F10）で追加・編集・削除/);
  a.match(tip.textContent, /操作キー：↑↓・Space・Enter・F2・Delete/);
  a.equal(h.all('p.cp-devices-help').length, 0);
  const helpBox = tip.parentNode;
  a.equal(helpBox.classList.contains('cp-help'), true);
  h.document.dispatch('keydown', { key: 'Escape' });   // Esc で消える（CSS が cp-help--dismissed で隠す）
  a.equal(helpBox.classList.contains('cp-help--dismissed'), true);
  helpBox.dispatch('mouseenter');                      // マウスがまた載ると、出せる状態に戻る
  a.equal(helpBox.classList.contains('cp-help--dismissed'), false);

  // ---- 件23・22：「ログフォルダを開く」は上の帯の［設定］の左。一番下の行・秘密の注意の文は無い
  const topButtons = h.el('open-log-folder').parentNode;
  a.equal(topButtons.classList.contains('cp-top-buttons'), true);
  a.equal(topButtons.children.indexOf(h.el('open-log-folder')) < topButtons.children.indexOf(h.el('settings-open')), true);
  a.equal(h.all('.cp-log-row').length, 0);
  a.equal(h.document.getElementById('secret-notice'), null);
  a.equal(h.document.getElementById('log-switch-notice'), null);
  h.fire('open-log-folder', 'click');
  await h.settle();
  a.equal(called(calls, 'open_log_folder').length, 1);

  // ---- 件24：右上の印。未接続は出さない
  const badge = h.el('log-badge');
  a.equal(badge.hidden, true);
  // 1つ目のタブに戻ってつなぐ
  h.all('#tabs .pilot-tab')[0].click();
  await connectFromForm(h);
  a.equal(badge.hidden, false);
  a.equal(badge.textContent, 'ログ記録中');
  a.equal(badge.classList.contains('cp-log-badge--recording'), true);
  a.equal(badge.classList.contains('cp-log-badge--paused'), false);

  // ---- 件18：ログのメニューに「ログを表示」。押すと open_log_file(gen) を呼ぶ。失敗したら知らせの帯
  h.fire('log-state', 'click');
  a.equal(visibleItems(h).includes('ログを表示'), true);
  h.fire('log-menu-view', 'click');
  await h.settle();
  h.same(called(calls, 'open_log_file').map(call => call.slice(1)), [[1]]);
  viewResult = { ok: false, code: 'open_file_failed', message: 'ログファイルを開けませんでした：/data/logs/a.log（権限がありません）' };
  h.fire('log-state', 'click');
  h.fire('log-menu-view', 'click');
  await h.settle();
  a.equal(called(calls, 'open_log_file').length, 2);
  a.equal(h.el('band').hidden, false);
  a.match(h.el('band-body').textContent, /ログファイルを開けませんでした/);

  // 一時停止中は「ログ停止中」。「ログを表示」は一時停止中も出る
  h.fire('log-state', 'click');
  h.fire('log-menu-pause', 'click');
  await h.settle();
  a.equal(badge.hidden, false);
  a.equal(badge.textContent, 'ログ停止中');
  a.equal(badge.classList.contains('cp-log-badge--paused'), true);
  h.fire('log-state', 'click');
  a.equal(visibleItems(h).includes('ログを表示'), true);
  h.fire('log-menu-resume', 'click');
  await h.settle();
  a.equal(badge.textContent, 'ログ記録中');

  // 書けないときは出さない。切断の後も出さない
  h.receive({ type: 'log_state', gen: 1, ...view('failed'), message: '書けない' });
  a.equal(badge.hidden, true);
  h.receive({ type: 'log_state', gen: 1, ...view('recording') });
  a.equal(badge.hidden, false);
  h.fire('disconnect', 'click');
  await h.settle();
  a.equal(badge.hidden, true);
  return { tabs: items.length };
};
