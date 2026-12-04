'use strict';
// REQ-89（dom_harness.js が動かす。窓は開かない。値はすべて架空）：
// 設定の「更新」タブ：タブは最後・［更新を確認］を押すと「確認しています…」の間はボタンが押せず、結果（最新／新しい版がある／確認できない）が出る・
//   変更の内容は文字として入る（HTML にしない）・［Releases のページを開く］は新しい版があるときだけ・ソースから動かしているときの案内・
//   起動時のチェックはまとめた［保存］と「●」に乗る（comfort_save に auto_update_check だけを渡す）
// 起動時の帯：新しい版があるときだけ出る・［更新…］で設定の「更新」タブが開く・［閉じる］で隠れる・ほかのときは出ない・口が無い／例外でも何も出ない

const { installApi, called, EXTRA, DISPLAY } = require('./common');

const NOTES = '架空の変更の内容\n<b>太字にしない</b>\n' + '長い行 '.repeat(200);

module.exports = async h => {
  const a = h.assert;
  const out = {};
  let source = false;
  let auto = false;
  let checkAnswer = { ok: true, state: 'newer', current: '0.1.0', latest: '9.8.7', published: '2026-12-01', notes: NOTES, reason: null };
  let release = null;
  let startup = { ok: true, state: 'off' };
  const calls = installApi(h, {
    settings_view: async () => ({ ok: true, display: { ...DISPLAY, scrollback_lines: 2000, cursor_style: 'block', character: false }, comfort_extra: EXTRA,
      stages: [{ value: 'semi_auto', label: '半自動', description: '' }], manual_edits: [], audit_problem: '', detection_error: '', font_choices: ['Menlo'],
      safety: [{ setting: 'safety.approval_stage', value: 'semi_auto', file: 'semi_auto', saved: 'semi_auto', pending: false },
        { setting: 'safety.host_key_auto_accept', value: false, file: false, saved: false, pending: false }],
      update: { version: '0.1.0', source, auto_update_check: auto } }),
    update_check: async () => { if (release !== null) await new Promise(resolve => { release = resolve; }); return checkAnswer; },
    update_open_releases: async () => ({ ok: true }),
    update_startup_check: async () => { if (startup === 'throw') throw new Error('no door'); return startup; },
    comfort_save: async values => { auto = values.auto_update_check === true; return { ok: true, display: { ...DISPLAY, scrollback_lines: 2000, cursor_style: 'block', character: false } }; },
  });

  // ---- 起動時の帯（オフ・済み・最新・確認できなかった・口の例外：出ない。新しい版：出る）
  const banner = () => h.el('update-banner');
  await h.ready();
  a.equal(banner().hidden, true);   // 設定がオフ：何も出ない
  const hidden = [{ ok: true, state: 'done' }, { ok: true, state: 'none' }, { ok: false, message: 'x' }, { ok: true, state: 'newer' }, 'throw'];
  for (const answer of hidden) {
    startup = answer;
    await h.ready();
    a.equal(banner().hidden, true, JSON.stringify(answer));
  }
  startup = { ok: true, state: 'newer', latest: '9.8.7' };
  await h.ready();
  a.equal(banner().hidden, false);
  a.equal(h.el('update-banner-text').textContent, '新しい版 9.8.7 があります');
  a.equal(banner().getAttribute('role'), 'status');
  a.equal(banner().classList.contains('pilot-band--info'), true);
  a.ok(called(calls, 'update_startup_check').length >= 6);
  a.equal(h.el('settings-dialog').open, false);
  h.fire('update-banner-open', 'click');   // ［更新…］：設定の「更新」タブが開く
  await h.settle();
  a.equal(h.el('settings-dialog').open, true);
  a.equal(h.all('#settings-tabs [data-settings-tab]').filter(t => t.getAttribute('aria-selected') === 'true').map(t => t.dataset.settingsTab).join(), 'update');
  a.equal(h.el('settings-panel-update').hidden, false);
  h.fire('settings-close', 'click');
  await h.settle();
  h.fire('update-banner-close', 'click');   // ［閉じる］：隠れる
  a.equal(banner().hidden, true);
  out.banner = true;

  // ---- 「更新」タブ：最後のタブ・初めの中身
  const tabs = h.all('#settings-tabs [data-settings-tab]').map(t => t.dataset.settingsTab);
  a.equal(tabs[tabs.length - 1], 'update');
  a.equal(h.el('settings-tab-update').textContent.trim(), '更新');
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-update', 'click');
  a.equal(h.el('settings-panel-update').hidden, false);
  a.equal(h.el('update-current').textContent, '0.1.0');
  a.equal(h.el('update-auto').checked, false);
  a.equal(h.el('update-source-note').hidden, true);   // 配布版では案内を出さない
  a.equal(h.el('update-open-releases').hidden, true);
  a.equal(h.el('update-notes').hidden, true);
  a.equal(h.el('update-check').textContent.trim(), '更新を確認');
  out.tab = true;

  // ---- 新しい版がある：確認の間はボタンが押せず「確認しています…」。結果・変更の内容（文字のまま）・［Releases のページを開く］
  release = () => {};
  h.fire('update-check', 'click');
  await h.settle();
  a.equal(h.el('update-result').textContent, '確認しています…');
  a.equal(h.el('update-check').disabled, true);
  h.fire('update-check', 'click');   // 押せない間に押しても、2回目を頼まない
  await h.settle();
  a.equal(called(calls, 'update_check').length, 1);
  const finish = release;
  release = null;
  finish();
  await h.settle();
  a.equal(h.el('update-check').disabled, false);
  a.equal(h.el('update-result').textContent, '新しい版 9.8.7 があります（2026-12-01 公開）');
  a.equal(h.el('update-notes').hidden, false);
  a.equal(h.el('update-notes').textContent, NOTES);   // 文字として入る（<b> は太字にならない）
  a.equal(h.el('update-notes').querySelectorAll('b').length, 0);
  a.equal(h.el('update-open-releases').hidden, false);
  h.fire('update-open-releases', 'click');
  await h.settle();
  a.equal(JSON.stringify(called(calls, 'update_open_releases')), JSON.stringify([['update_open_releases']]));   // 画面から URL は渡さない
  out.newer = true;

  // ---- 最新・確認できない：ページのボタンと変更の内容は隠れ、文を出す
  checkAnswer = { ok: true, state: 'latest', current: '0.1.0', latest: '0.1.0', published: '2026-11-30', notes: 'x', reason: null };
  h.fire('update-check', 'click');
  await h.settle();
  a.equal(h.el('update-result').textContent, '最新の版です');
  a.equal(h.el('update-open-releases').hidden, true);
  a.equal(h.el('update-notes').hidden, true);
  checkAnswer = { ok: true, state: 'unavailable', current: '0.1.0', latest: null, published: null, notes: '', reason: 'GitHub が混み合っています' };
  h.fire('update-check', 'click');
  await h.settle();
  a.equal(h.el('update-result').textContent, 'GitHub が混み合っています');
  a.equal(h.el('update-open-releases').hidden, true);
  checkAnswer = { ok: false, message: '内部エラー' };
  h.fire('update-check', 'click');
  await h.settle();
  a.equal(h.el('update-result').textContent, '内部エラー');
  a.equal(h.el('update-check').disabled, false);
  out.results = true;

  // ---- 起動時のチェックは、まとめた［保存］と「●」に乗る
  const marked = () => h.all('#settings-tabs [data-settings-tab]').filter(t => t.querySelector('.cp-tab-dirty') !== null).map(t => t.dataset.settingsTab);
  a.deepEqual(marked(), []);
  h.el('update-auto').checked = true;
  h.fire('update-auto', 'change');
  a.deepEqual(marked(), ['update']);
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(JSON.stringify(called(calls, 'comfort_save').at(-1)), JSON.stringify(['comfort_save', { auto_update_check: true }]));
  a.deepEqual(marked(), []);
  a.match(h.el('settings-save-result').textContent, /保存しました（更新）/);
  out.save = true;

  // ---- ソースから動かしているときの案内
  h.fire('settings-close', 'click');
  await h.settle();
  source = true;
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-update', 'click');
  a.equal(h.el('update-source-note').hidden, false);
  a.match(h.el('update-source-note').textContent, /ソースから動かしています/);
  a.match(h.el('update-source-note').textContent, /git pull/);
  a.equal(h.el('update-auto').checked, true);   // 保存した値が読み込まれる
  out.source = true;

  return out;
};
