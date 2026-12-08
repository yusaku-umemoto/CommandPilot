'use strict';
// 2026-12-08（決定者に頼まれて画面で試して見つけた）：AI が機器一覧を変えたら機器一覧を描き直す／接続していないタブの AI の欄の番号を断られたら、新しい番号を振ってもらう
// （dom_harness.js が動かす。窓は開かない。値はすべて架空）。

const { installApi, called } = require('./common');

module.exports = async h => {
  const a = h.assert;
  const result = {};
  let nextPane = 49;
  let rejectPane = null;
  const calls = installApi(h, {
    ai_app_options: async paneId => (paneId !== 0 && paneId === rejectPane
      ? { ok: false, code: 'no_tab', message: 'このタブは開いていません' }
      : { ok: true, pane: paneId === 0 ? (nextPane += 1) : paneId, choices: [{ id: 'default', name: '偽の LLM', destination: 'api.example.test' }], default_id: 'default', destination: 'api.example.test' }),
    ai_app_forget: async () => ({ ok: true, forgot: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_conversations: async () => ({ ok: true, items: [] }),
  });
  const trees = () => called(calls, 'device_tree').length;

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_app_options')[0][1], 0);

  // ---- 欄の番号を断られたら（古い番号）、使えないと出さずに、新しい番号を振ってもらう
  h.fire('ai-toggle', 'click');
  await h.settle();
  const pane = nextPane;
  rejectPane = pane;
  h.fire('ai-toggle', 'click');
  await h.settle();
  await h.settle();
  const asked = called(calls, 'ai_app_options').map(call => call[1]);
  a.ok(asked.includes(pane));
  a.equal(asked.at(-1), 0);   // 断られた後は 0 で頼み直す
  a.equal(h.el('ai-unavailable').textContent.includes('このタブは開いていません'), false);
  a.equal(h.el('ai-ask').disabled, false);
  result.repane = true;
  // ---- AI が機器一覧を変えた知らせ・登録した知らせ・依頼の終わりで、機器一覧を読み直す
  for (const type of ['ai_app_changed', 'ai_app_registered', 'ai_app_finished']) {
    const before = trees();
    h.receive({ type, gen: nextPane, text: '変えました', lines: [], count: 1, folders: [], undo_available: false });
    await h.settle();
    a.ok(trees() > before, type);
  }
  result.reload = true;

  return result;
};
