'use strict';
// REQ-99：AI の欄から頼む設定の変更・画面を開く案内・使い方の質問の答えの、画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 確かめること：
//  - 設定を保存した知らせ（ai_app_settings）：接続の欄の初めの値がすぐ入れ替わる・変えた行と「戻せません」が会話に出る・［元に戻す］は出ない・文字は textContent（HTML にならない）。
//  - 使い方の質問の答え（ai_app_answer）：文字は textContent だけ（<img onerror>・<script> が要素にならない）・改行を残す・もとにした節の題が出る・
//    答えが「書いていない」ときの印の class。答えの中の文からは、何の操作も起きない（ai_app_do も API 呼び出しも起きない）。
//  - 画面を開く（ai_app_do の open_screen）：決まった設定のタブだけを開く・知らない名前は何もしない・none は何もしない・フォルダは folder_settings を読む・
//    ほかの窓が開いているときは重ねて開かない・承認モードの選択は開かない（案内だけ）。

const { installApi, called, closeSettings } = require('./common');

const EVIL = '<img src=x onerror="alert(1)"><script>alert(2)</script>';

module.exports = async h => {
  const a = h.assert;
  const result = {};
  const calls = installApi(h, {
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }], default_id: 'default' }),
    ai_app_options: async paneId => ({ ok: true, pane: paneId === 0 ? 70 : paneId, choices: [{ id: 'default', name: '偽の LLM', destination: 'api.example.test' }], default_id: 'default', destination: 'api.example.test' }),
    ai_app_start: async () => ({ ok: true, app: true, task_id: 'T1', profile: '偽の LLM' }),
    ai_app_forget: async () => ({ ok: true, forgot: true }),
    ai_app_undo: async () => ({ ok: true }),
    ai_answer: async () => ({ ok: true }),
    ai_stop: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_conversations: async () => ({ ok: true, items: [] }),
    folder_settings: async () => ({ ok: false, message: '偽の読み込みの失敗' }),
  });
  const PANE = 70;
  const cardsText = () => `${h.el('ai-app-lines').textContent}\n${h.all('#ai-turns').map(node => node.textContent).join('\n')}`;
  const inCards = selector => h.el('ai-app-lines').querySelectorAll(selector).length + h.all(`#ai-turns ${selector}`).length;
  const settingsOpen = () => h.el('settings-dialog').open;

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();
  h.el('ai-ask').value = '文字を 16 にして';
  h.fire('ai-ask', 'input');
  h.fire('ai-start', 'click');
  await h.settle();
  h.receive({ type: 'ai_app_started', gen: PANE, ask: '文字を 16 にして', profile: '偽の LLM', destination: 'api.example.test', task_id: 'T1' });
  await h.settle();

  // ---- 設定を保存した知らせ：接続の欄の初めの値がすぐ入れ替わる・変えた行と「戻せません」が出る・［元に戻す］は出ない・文字は HTML にならない
  a.equal(h.el('enter').value, 'CR');
  h.receive({
    type: 'ai_app_settings', gen: PANE, op: 'set_connect_defaults', text: '接続の既定値を変更しました',
    lines: ['改行（Enter）：改行（Enter） CR → CRLF', EVIL], undo_available: false, undo_note: 'この変更は［元に戻す］で戻せません。今の値は設定の画面で見られます。頼み直すこともできます',
    comfort_extra: { default_legacy_ssh: false, default_encoding: 'shift_jis', default_enter: 'CRLF', default_backspace: 'BS' }
  });
  await h.settle();
  a.equal(h.el('enter').value, 'CRLF');
  a.equal(h.el('encoding').value, 'shift_jis');
  a.equal(h.el('backspace').value, 'BS');
  const text = cardsText();
  a.ok(text.includes('接続の既定値を変更しました') && text.includes('改行（Enter） CR → CRLF') && text.includes('戻せません'));
  a.ok(text.includes(EVIL));   // 文字のまま
  a.equal(inCards('img') + inCards('script'), 0);
  a.equal(h.all('#ai-turns button').concat(h.el('ai-app-lines').querySelectorAll('button')).filter(button => button.textContent === '元に戻す').length, 0);   // 戻せない：［元に戻す］は出さない
  a.equal(called(calls, 'ai_app_undo').length, 0);
  result.settingsNotice = true;

  // 値が無い・型が違う知らせでも壊れない（欄はそのまま）
  h.receive({ type: 'ai_app_settings', gen: PANE, op: 'set_display', text: '表示を変更しました', lines: [], undo_available: false, undo_note: '', display: 'x', comfort_extra: null });
  await h.settle();
  a.equal(h.el('enter').value, 'CRLF');
  result.settingsNoticeTolerant = true;

  // ---- 使い方の質問の答え：文字だけ・改行を残す・節の題・「書いていない」の印・答えから操作は起きない
  const doBefore = called(calls, 'connect').length + called(calls, 'folder_settings').length;
  h.receive({ type: 'ai_app_answer', gen: PANE, kind: 'answer', text: `ログは「ログ」フォルダに保存されます。\n${EVIL}\n設定の［端末ログ］で変えられます。`, sources: ['端末ログ', EVIL] });
  await h.settle();
  const answerText = cardsText();
  a.ok(answerText.includes('ログは「ログ」フォルダに保存されます。') && answerText.includes('設定の［端末ログ］で変えられます。'));
  a.ok(answerText.includes(EVIL));   // 文字のまま
  a.ok(answerText.includes('もとにした説明：端末ログ'));
  a.equal(inCards('img') + inCards('script'), 0);   // 答えの中の文を HTML にしない
  a.equal(inCards('.cp-ai-answer-text'), 1);
  a.equal(inCards('.cp-ai-answer-text--not-written'), 0);
  a.equal(h.all('#ai-turns .cp-ai-answer-text').concat(h.el('ai-app-lines').querySelectorAll('.cp-ai-answer-text')).every(node => node.children.length === 0), true);   // 子の要素を持たない（文字だけ）
  h.receive({ type: 'ai_app_answer', gen: PANE, kind: 'not_written', text: 'この説明書には、その使い方は書かれていません。', sources: [] });
  await h.settle();
  a.equal(inCards('.cp-ai-answer-text--not-written'), 1);
  a.equal(inCards('.cp-ai-answer-sources') , 1);   // 節の題が空の答えには、もとにした説明の行を出さない
  a.equal(called(calls, 'connect').length + called(calls, 'folder_settings').length, doBefore);   // 答えから、何の操作も起きない
  a.equal(settingsOpen(), false);
  h.receive({ type: 'ai_app_answer', gen: PANE, kind: 'answer', text: 42, sources: 'x' });   // 型が違う答えでも壊れない
  await h.settle();
  result.answerAsText = true;

  // ---- 画面を開く：決まった設定のタブだけ
  const opens = async (target, extra = {}) => {
    h.receive({ type: 'ai_app_do', id: '', op: 'open_screen', target, origin: PANE, ...extra });
    await h.settle();
  };
  await opens('log');
  a.equal(settingsOpen(), true);
  a.equal(h.el('settings-panel-log').hidden, false);
  a.equal(h.el('settings-panel-display').hidden, true);
  // ほかの窓が開いているときは、重ねて開かない（別のタブを指す依頼が来ても、今の窓のまま）
  await opens('safety');
  a.equal(h.el('settings-panel-log').hidden, false);
  a.equal(h.el('settings-panel-safety').hidden, true);
  closeSettings(h);
  await h.settle();
  a.equal(settingsOpen(), false);
  await opens('commands');
  a.equal(h.el('settings-panel-commands').hidden, false);
  closeSettings(h);
  await h.settle();
  await opens('storage');
  a.equal(h.el('settings-panel-storage').hidden, false);
  closeSettings(h);
  await h.settle();
  result.screensOpen = true;

  // 知らない名前・none・承認モードの案内は、窓を開かない（値も変えない）
  for (const target of ['evil', '__proto__', '', 'none', 'ai_stage', 'folder', 42, null]) {
    await opens(target);
    a.equal(settingsOpen(), false, String(target));
  }
  a.equal(called(calls, 'folder_settings').length, 0);   // フォルダの名前が無いときは、読まない
  result.screensIgnored = true;

  // フォルダの設定：フォルダが決まったときだけ、そのフォルダの設定を読む
  await opens('folder', { folder: '東京/本社' });
  a.deepEqual(called(calls, 'folder_settings').map(call => call.slice(1)), [['東京/本社']]);
  await opens('folder', { folder: '' });
  await opens('folder', { folder: 7 });
  a.equal(called(calls, 'folder_settings').length, 1);
  result.folderScreen = true;

  h.receive({ type: 'ai_app_finished', gen: PANE, stopped: false, task_id: 'T1' });
  await h.settle();
  return result;
};
