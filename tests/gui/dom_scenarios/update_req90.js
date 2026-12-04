'use strict';
// REQ-90（dom_harness.js が動かす。窓は開かない。値はすべて架空）：
// 設定の「更新」タブの［更新する］：新しい版があって配布版のときだけ出る（ソースからのときは出ない）・押すと準備の間は［更新を確認］と［更新する］が押せず［やめる］が出る・
//   進み具合の文は Python が送った文のまま・［やめる］は口を呼ぶだけ・準備が終わると確認の画面（版の文・つないでいるタブと AI の作業の数の行・［入れ替える］［やめる］）・
//   ［入れ替える］は update_answer(true) だけ（URL・パス・版は渡さない）・［やめる］と Esc は update_answer(false)・止まった理由は文のまま出して何も入れ替えない
// 起動のとき：結果（更新しました／更新できなかった）は1回だけ、新しい版の帯と同じ場所に出る（［更新…］は出ない）

const { installApi, called, EXTRA, DISPLAY } = require('./common');

module.exports = async h => {
  const a = h.assert;
  const out = {};
  let source = false;
  let startAnswer = { ok: true, started: true };
  let answer = { ok: true, closing: true };
  let notice = { ok: true, notice: null };
  const calls = installApi(h, {
    settings_view: async () => ({ ok: true, display: { ...DISPLAY, scrollback_lines: 2000, cursor_style: 'block', character: false }, comfort_extra: EXTRA,
      stages: [{ value: 'semi_auto', label: '半自動', description: '' }], manual_edits: [], audit_problem: '', detection_error: '', font_choices: ['Menlo'],
      safety: [{ setting: 'safety.approval_stage', value: 'semi_auto', file: 'semi_auto', saved: 'semi_auto', pending: false },
        { setting: 'safety.host_key_auto_accept', value: false, file: false, saved: false, pending: false }],
      update: { version: '0.1.0', source, auto_update_check: false } }),
    update_check: async () => ({ ok: true, state: 'newer', current: '0.1.0', latest: '9.8.7', published: '2026-12-01', notes: '架空の変更の内容', reason: null }),
    update_start: async () => startAnswer,
    update_cancel: async () => ({ ok: true }),
    update_answer: async () => answer,
    update_launch_notice: async () => notice,
    update_startup_check: async () => ({ ok: true, state: 'off' }),
  });
  const READY = { type: 'update_ready', version: '9.8.7', text: 'CommandPilot を閉じて 9.8.7 に入れ替えます',
    lines: ['接続中の端末のタブ（2）は切断されます', '実行中の AI の作業（1）は止まります', '入れ替えた後に新しい版が開きます', '閉じると今の設定は消えます'],
    tabs: 2, ai_runs: 1, yes: '入れ替える', no: 'やめる' };
  const openUpdateTab = async () => {
    h.fire('settings-open', 'click');
    await h.settle();
    h.fire('settings-tab-update', 'click');
    await h.settle();
  };
  const check = async () => {
    h.fire('update-check', 'click');
    await h.settle();
  };
  const press = async () => {
    h.fire('update-start', 'click');
    await h.settle();
  };

  // ---- 起動のときの結果：1回だけ。帯に出る（［更新…］は出ない）。出さない答えでは何も出ない
  const banner = () => h.el('update-banner');
  await h.ready();
  a.equal(banner().hidden, true);   // 引数が無い起動：何も出ない
  notice = { ok: true, notice: { kind: 'done', text: '0.2.0 に更新しました' } };
  await h.ready();
  a.equal(banner().hidden, false);
  a.equal(h.el('update-banner-text').textContent, '0.2.0 に更新しました');
  a.equal(h.el('update-banner-open').hidden, true);   // 新しい版の知らせではないので、［更新…］は出さない
  h.fire('update-banner-close', 'click');
  a.equal(banner().hidden, true);
  notice = { ok: true, notice: { kind: 'failed', text: '更新できなかったので、元の版に戻しました。記録：/x/_update/last-failed.log' } };
  await h.ready();
  a.equal(h.el('update-banner-text').textContent, '更新できなかったので、元の版に戻しました。記録：/x/_update/last-failed.log');
  h.fire('update-banner-close', 'click');
  for (const none of [{ ok: true, notice: null }, { ok: false }, { ok: true, notice: { kind: 'done', text: '' } }]) {
    notice = none;
    await h.ready();
    a.equal(banner().hidden, true, JSON.stringify(none));
  }
  a.ok(called(calls, 'update_launch_notice').length >= 5);
  out.notice = true;

  // ---- 配布版：確認の結果が「新しい版がある」のときだけ［更新する］が出る
  await openUpdateTab();
  a.equal(h.el('update-start').hidden, true);   // まだ確認していない
  a.equal(h.el('update-start').textContent.trim(), '更新する');
  a.equal(h.el('update-cancel').hidden, true);
  await check();
  a.equal(h.el('update-start').hidden, false);
  out.shown = true;

  // ---- 押す：準備の間は押せず［やめる］が出る。進み具合は送られた文のまま
  await press();
  a.equal(JSON.stringify(called(calls, 'update_start')), JSON.stringify([['update_start']]));   // 画面から何も渡さない
  a.equal(h.el('update-result').textContent, '更新の準備をしています…');
  a.equal(h.el('update-start').disabled, true);
  a.equal(h.el('update-check').disabled, true);
  a.equal(h.el('update-cancel').hidden, false);
  await press();   // 押せない間に押しても、2回目を頼まない
  a.equal(called(calls, 'update_start').length, 1);
  h.receive({ type: 'update_progress', stage: 'downloading', text: 'ダウンロードしています… 3.5 / 10.0 MB', done: 3, total: 10, cancellable: true });
  a.equal(h.el('update-result').textContent, 'ダウンロードしています… 3.5 / 10.0 MB');
  h.receive({ type: 'update_progress', stage: 'verifying', text: '署名と SHA-256 を確認しています…', done: 10, total: 10, cancellable: true });
  a.equal(h.el('update-result').textContent, '署名と SHA-256 を確認しています…');
  out.progress = true;

  // ---- やめる：口を呼ぶだけ。Python が「やめた」を送ったら元に戻る
  h.fire('update-cancel', 'click');
  await h.settle();
  a.equal(called(calls, 'update_cancel').length, 1);
  h.receive({ type: 'update_cancelled' });
  a.equal(h.el('update-result').textContent, '更新をやめました');
  a.equal(h.el('update-cancel').hidden, true);
  a.equal(h.el('update-start').disabled, false);
  a.equal(h.el('update-check').disabled, false);
  out.cancelled = true;

  // ---- 準備が終わった：確認の画面（文・数の行・ボタン）。［入れ替える］は update_answer(true) だけ
  await press();
  h.receive(READY);
  const dialog = h.el('update-confirm-dialog');
  a.equal(dialog.open, true);
  a.equal(h.el('update-confirm-text').textContent, 'CommandPilot を閉じて 9.8.7 に入れ替えます');
  const lines = h.el('update-confirm-lines').children.map(item => item.textContent);
  a.deepEqual(lines, READY.lines);   // 数は Python が決めた文のまま（タブ（2）・AI の作業（1））
  a.equal(h.el('update-confirm-yes').textContent, '入れ替える');
  a.equal(h.el('update-confirm-no').textContent, 'やめる');
  a.equal(h.el('update-confirm-no').focused, true);   // 初めのフォーカスは［やめる］
  a.equal(h.el('update-result').textContent, '入れ替えの準備ができました');
  h.fire('update-confirm-yes', 'click');
  await h.settle();
  a.equal(JSON.stringify(called(calls, 'update_answer')), JSON.stringify([['update_answer', true]]));
  a.equal(dialog.open, false);
  a.equal(h.el('update-result').textContent, 'CommandPilot を閉じて入れ替えます…');
  a.equal(h.el('update-start').disabled, true);   // 閉じるまで、もう押せない
  out.confirm = true;

  // ---- 文は文字として入る（HTML にしない）：行に <b> があっても太字にならない
  h.receive({ type: 'update_failed', message: '配布物の署名を確認できませんでした。入れ替えません' });   // 前の入れ替えの途中の状態を戻す
  a.equal(h.el('update-start').disabled, false);
  await press();
  h.receive({ ...READY, lines: ['<b>太字にしない</b>'], text: '<i>斜体にしない</i>' });
  a.equal(h.el('update-confirm-text').textContent, '<i>斜体にしない</i>');
  a.equal(h.el('update-confirm-lines').children[0].textContent, '<b>太字にしない</b>');
  a.equal(h.el('update-confirm-lines').querySelectorAll('b').length, 0);

  // ---- ［やめる］と Esc：update_answer(false)。何も入れ替えない
  h.fire('update-confirm-no', 'click');
  await h.settle();
  a.equal(JSON.stringify(called(calls, 'update_answer').at(-1)), JSON.stringify(['update_answer', false]));
  a.equal(dialog.open, false);
  a.equal(h.el('update-result').textContent, '更新をやめました');
  a.equal(h.el('update-start').disabled, false);
  await press();
  h.receive(READY);
  h.fire('update-confirm-dialog', 'cancel');   // Esc
  await h.settle();
  a.equal(JSON.stringify(called(calls, 'update_answer').at(-1)), JSON.stringify(['update_answer', false]));
  a.equal(dialog.open, false);
  a.equal(called(calls, 'update_answer').filter(call => call[1] === true).length, 1);   // true は［入れ替える］の1回だけ
  out.no = true;

  // ---- 入れ替えられなかった（書き戻せない・新しい版を起動できない）：理由をそのまま出し、押せる状態に戻る
  answer = { ok: false, code: 'update_save_failed', message: '書き込めませんでした。閉じると、書き戻していない変更は消えます' };
  await press();
  h.receive(READY);
  h.fire('update-confirm-yes', 'click');
  await h.settle();
  a.equal(h.el('update-result').textContent, '書き込めませんでした。閉じると、書き戻していない変更は消えます');
  a.equal(h.el('update-result').className.includes('error'), true);
  a.equal(h.el('update-start').disabled, false);
  a.equal(h.el('update-cancel').hidden, true);
  out.refused = true;

  // ---- 準備が止まった：理由を出して何も入れ替えない。始められない答えも同じ
  await press();
  h.receive({ type: 'update_failed', message: 'ダウンロードした物が壊れているか、違う物です。入れ替えません' });
  a.equal(h.el('update-result').textContent, 'ダウンロードした物が壊れているか、違う物です。入れ替えません');
  a.equal(h.el('update-result').className.includes('error'), true);
  a.equal(h.el('update-start').disabled, false);
  a.equal(h.el('update-confirm-dialog').open, false);
  startAnswer = { ok: false, code: 'not_checked', message: '新しい版が見つかっていません。先に［更新を確認］を押してください' };
  await press();
  a.equal(h.el('update-result').textContent, '新しい版が見つかっていません。先に［更新を確認］を押してください');
  a.equal(h.el('update-start').disabled, false);
  a.equal(h.el('update-cancel').hidden, true);
  out.failed = true;

  // ---- ソースから動かしているときは出さない（新しい版があっても）
  h.fire('settings-close', 'click');
  await h.settle();
  source = true;
  await openUpdateTab();
  a.equal(h.el('update-source-note').hidden, false);
  await check();
  a.equal(h.el('update-result').textContent, '新しい版 9.8.7 があります（2026-12-01 公開）');
  a.equal(h.el('update-open-releases').hidden, false);   // ページを開くボタンは今までどおり
  a.equal(h.el('update-start').hidden, true);   // ［更新する］は出ない
  const before = called(calls, 'update_start').length;
  h.fire('update-start', 'click');   // 隠れていても押されたときは、口を呼ばない
  await h.settle();
  a.equal(called(calls, 'update_start').length, before);
  out.source = true;

  return out;
};
