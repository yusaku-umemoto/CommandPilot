'use strict';
// 状態の行の端末ログの印とメニュー（REQ-31）：記録中・一時停止中・書けない。印を押すとメニュー。記録中は切り替えを出さない。
// 一時停止中は端末の枠に「ログ停止中」を出す。ログのファイルの切り替えの小さな窓。

const { installApi, called, tabLabels, connectFromForm } = require('./common');

const view = (state, raw = 'a.log', events = 'a.events.jsonl') => ({ state, directory: '/data/logs', raw_log: raw, events_log: events });
const visibleItems = h => h.all('#log-menu .cp-menu-item').filter(el => !el.hidden).map(el => el.textContent);

module.exports = async h => {
  const a = h.assert;
  const calls = installApi(h, {
    connect: async params => ({ ok: true, generation: 1, label: `${params.host}:${params.port}`, raw_log: 'a.log', events_log: 'a.events.jsonl',
      lowered: '', title: 'T1', log_state: 'recording' }),
    log_pause: async () => ({ ok: true, log: view('paused') }),
    log_resume: async () => ({ ok: true, log: view('recording') }),
    log_switch_defaults: async () => ({ ok: true, name: '20261116-100000_127.0.0.1_telnet', directory: '/data/logs' }),
    log_switch: async (gen, name, directory) => (name === 'taken-badly'
      ? { ok: false, code: 'log_switch_failed', message: '新しいログのファイルを作れませんでした' }
      : { ok: true, log: view('recording', `${name}.log`, `${name}.events.jsonl`) }),
    log_choose_folder: async () => ({ ok: true, directory: '/chosen/place' }),
    open_log_folder: async () => ({ ok: true }),
    open_log_file: async () => ({ ok: true }),
  });
  await h.ready();
  const mark = h.el('log-state');
  const menu = h.el('log-menu');
  const badge = h.el('log-badge');
  const terminalHost = h.el('terminal');
  const out = {};

  // 接続していないタブでは、印を隠す
  a.equal(mark.hidden, true);
  a.equal(badge.hidden, true);

  // 接続すると「記録中」（目立つ色の丸）が出る。枠には何も出ない
  await connectFromForm(h);
  a.equal(mark.hidden, false);
  a.equal(mark.textContent, '● ログ記録中');
  a.equal(mark.classList.contains('cp-log-state--recording'), true);
  a.equal(badge.hidden, false);   // REQ-85 件24：記録中も右上に「ログ記録中」を出す
  a.equal(badge.textContent, 'ログ記録中');
  a.equal(badge.classList.contains('cp-log-badge--recording'), true);
  a.equal(terminalHost.classList.contains('cp-terminal--log-paused'), false);

  // 印を押すとメニュー。記録中は「一時停止」だけ（切り替えは出さない）
  a.equal(menu.hidden, true);
  h.fire('log-state', 'click');
  a.equal(menu.hidden, false);
  h.same(visibleItems(h), ['一時停止', 'ファイル名を変更して記録を続ける', 'ログを表示', 'ログフォルダを開く']);  // 2026-11-20：記録中も名前を変えて続けられ、フォルダも開ける
  h.fire('log-menu-pause', 'click');
  await h.settle();
  h.same(called(calls, 'log_pause').map(call => call.slice(1)), [[1]]);
  a.equal(menu.hidden, true);  // 項目を選んだらメニューは閉じる

  // 一時停止中：印が変わり、枠に「ログ停止中」が出る。メニューは「再開」「ログのファイルを切り替える」「ログのフォルダを開く」
  a.equal(mark.textContent, 'ログ一時停止中');
  a.equal(mark.classList.contains('cp-log-state--paused'), true);
  a.equal(badge.hidden, false);
  a.equal(badge.textContent, 'ログ停止中');
  a.equal(terminalHost.classList.contains('cp-terminal--log-paused'), true);
  h.fire('log-state', 'click');
  h.same(visibleItems(h), ['再開', 'ログファイルを切り替え', 'ログを表示', 'ログフォルダを開く']);
  h.fire('log-menu-folder', 'click');
  await h.settle();
  h.same(called(calls, 'open_log_folder').map(call => call.slice(1)), [[1]]);  // そのタブのログのフォルダ

  // 切り替えの窓：新しい名前の既定（日時_機器名_方式）と置き場所が入る。「選ぶ…」でフォルダを選べる
  h.fire('log-state', 'click');
  h.fire('log-menu-switch', 'click');
  await h.settle();
  a.equal(h.el('log-switch-dialog').open, true);
  a.equal(h.el('log-switch-name').value, '20261116-100000_127.0.0.1_telnet');
  a.equal(h.el('log-switch-dir').value, '/data/logs');
  a.equal(h.document.getElementById('log-switch-notice'), null);   // REQ-85 件22：秘密の注意の文は出さない
  h.fire('log-switch-choose', 'click');
  await h.settle();
  a.equal(h.el('log-switch-dir').value, '/chosen/place');

  // 切り替えられなかったとき：窓は開いたまま、理由を出す。止めたまま（印は一時停止中のまま）
  h.el('log-switch-name').value = 'taken-badly';
  h.fire('log-switch-ok', 'click');
  await h.settle();
  a.equal(h.el('log-switch-dialog').open, true);
  a.match(h.el('log-switch-message').textContent, /作れませんでした/);
  a.equal(mark.textContent, 'ログ一時停止中');

  // 切り替えられたとき：窓が閉じ、新しいファイルの名前が状態の行に出て、記録中に戻る（枠の「ログ停止中」も消える）
  h.el('log-switch-name').value = 'after-switch';
  h.fire('log-switch-ok', 'click');
  await h.settle();
  h.same(called(calls, 'log_switch').map(call => call.slice(1)), [[1, 'taken-badly', '/chosen/place'], [1, 'after-switch', '/chosen/place']]);
  a.equal(h.el('log-switch-dialog').open, false);
  a.equal(mark.textContent, '● ログ記録中');
  a.match(h.el('status-log').textContent, /after-switch\.log/);
  a.equal(badge.hidden, false);
  a.equal(badge.textContent, 'ログ記録中');
  a.equal(terminalHost.classList.contains('cp-terminal--log-paused'), false);

  // 「やめる」：何も呼ばずに閉じる
  h.fire('log-state', 'click');
  h.fire('log-menu-pause', 'click');
  await h.settle();
  h.fire('log-state', 'click');
  h.fire('log-menu-switch', 'click');
  await h.settle();
  h.fire('log-switch-cancel', 'click');
  a.equal(h.el('log-switch-dialog').open, false);
  a.equal(called(calls, 'log_switch').length, 2);

  // 再開：記録中に戻る
  h.fire('log-state', 'click');
  h.fire('log-menu-resume', 'click');
  await h.settle();
  h.same(called(calls, 'log_resume').map(call => call.slice(1)), [[1]]);
  a.equal(mark.textContent, '● ログ記録中');

  // Python の知らせ（書けなくなった）：「書けない」。メニューは「一時停止」を出す（止めてから別の置き場所へ切り替えられる）
  h.receive({ type: 'log_state', gen: 1, ...view('failed'), message: '書けない' });
  a.equal(mark.textContent, 'ログ書き込みエラー');
  a.equal(mark.classList.contains('cp-log-state--failed'), true);
  a.equal(badge.hidden, true);
  h.fire('log-state', 'click');
  h.same(visibleItems(h), ['一時停止', 'ファイル名を変更して記録を続ける', 'ログを表示', 'ログフォルダを開く']);  // 2026-11-20：記録中も名前を変えて続けられ、フォルダも開ける
  // 書けるようになった知らせ
  h.receive({ type: 'log_state', gen: 1, ...view('recording', 'b.log', 'b.events.jsonl') });
  a.equal(mark.textContent, '● ログ記録中');
  a.match(h.el('status-log').textContent, /b\.log/);

  // 人が止めた知らせ（別の経路）でも、印と枠が変わる
  h.receive({ type: 'log_state', gen: 1, ...view('paused') });
  a.equal(mark.textContent, 'ログ一時停止中');
  a.equal(badge.hidden, false);

  // 切り替えるタブごとの状態：別のタブ（未接続）では印と枠が消え、元のタブへ戻ると復元される
  h.fire('new-tab', 'click');
  a.equal(mark.hidden, true);
  a.equal(badge.hidden, true);
  tabLabels(h)[0].click();
  a.equal(mark.hidden, false);
  a.equal(mark.textContent, 'ログ一時停止中');
  a.equal(badge.hidden, false);

  // 切断すると、印と枠が消える
  h.fire('disconnect', 'click');
  await h.settle();
  a.equal(mark.hidden, true);
  a.equal(badge.hidden, true);
  out.final = mark.hidden;
  return out;
};
