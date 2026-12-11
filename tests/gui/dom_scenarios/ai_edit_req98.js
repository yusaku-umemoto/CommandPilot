'use strict';
// REQ-98：AI の欄から頼む機器・フォルダの編集の画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 確かめること：
//  - 確かめの表（edit_table）：出てから 1 秒は押せない・人が実際に押した（動かした）ときだけ受ける・文字は textContent（機器名に <img onerror> を入れても要素にならない）・
//    チェックを外すと select が送られる（行の番号と dest）・チェックが 0 なら［実行］は押せない・実行の答えは { action: 'run', rows, dest }・やめるは文字 cancel だけ。
//    select が断られたら、チェックと移す先はカードが出たときの選択に戻る（決定者 2026-12-09）。
//  - フォルダの候補（exclusive）は1つだけ選べる・移す先（親）を選び直すと select に dest が付く（作られたイベントは受けない）・問題（problem）があれば押せない。
//  - 中身ごと消える表の注意・印・行の理由。
//  - 戻すカード（undo_confirm）に戻す変更の行（lines）が出る。変更したことの知らせ（ai_app_changed）の［元に戻す］が ai_app_undo を1回だけ呼ぶ。
//  - 保護された設定の確認の窓に、フォルダの保護された設定の行（folder_settings）が出る。

const { installApi, called } = require('./common');

const EVIL = '<img src=x onerror="alert(1)"><script>alert(2)</script>';

module.exports = async h => {
  const a = h.assert;
  const result = {};
  let answerResult = { ok: true };
  let undoResult = { ok: true };
  const calls = installApi(h, {
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }], default_id: 'default' }),
    ai_app_options: async paneId => ({ ok: true, pane: paneId === 0 ? 70 : paneId, choices: [{ id: 'default', name: '偽の LLM', destination: 'api.example.test' }], default_id: 'default', destination: 'api.example.test' }),
    ai_app_start: async () => ({ ok: true, app: true, task_id: 'T1', profile: '偽の LLM' }),
    ai_app_forget: async () => ({ ok: true, forgot: true }),
    ai_app_undo: async () => undoResult,
    ai_answer: async () => answerResult,
    ai_stop: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_conversations: async () => ({ ok: true, items: [] }),
    protected_apply: async () => ({ ok: true }),
  });
  const ask = h.el('ai-ask');
  const askBox = h.el('ai-ask-box');
  const buttonByText = text => askBox.querySelectorAll('button').find(button => button.textContent.startsWith(text));
  const boxes = () => askBox.querySelectorAll('input');
  const answers = () => called(calls, 'ai_answer');
  const lastAnswer = () => JSON.stringify(answers().at(-1).slice(1));
  const PANE = 70;

  const row = (index, title, extra = {}) => ({
    index, title, lines: [{ label: 'ホスト', before: '192.0.2.21', after: '192.0.2.77' }], details: [], note: '', error: '', mark: '', checked: true, selectable: true, ...extra
  });
  const editAsk = (id, extra = {}) => ({
    type: 'ai_ask', gen: PANE, id, kind: 'edit_table', op: 'edit_device', title: '機器の編集の確認', note: '変わる所を確かめてください', rows: [row(0, 'sw1'), row(1, EVIL), row(2, 'sw3')],
    exclusive: false, dests: [], dest_label: '', dest_chosen: null, problem: '', run_label: '3 台のホストを変更', cancel_label: 'やめる', cancel_value: 'cancel',
    confirm_note: '', undo_note: '実行した後、［元に戻す］で1回だけ戻せます', whole_delete: false, notes: [], ...extra
  });
  const close = id => h.receive({ type: 'ai_ask_close', gen: PANE, id, reason: 'answered' });

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();
  ask.value = 'sw1 のホストを 192.0.2.77 に変えて';
  h.fire('ai-ask', 'input');
  h.fire('ai-start', 'click');
  await h.settle();
  a.deepEqual(called(calls, 'ai_app_start')[0].slice(1), [PANE, 'sw1 のホストを 192.0.2.77 に変えて', 'default']);
  h.receive({ type: 'ai_app_started', gen: PANE, ask: 'sw1 のホストを 192.0.2.77 に変えて', profile: '偽の LLM', destination: 'api.example.test', task_id: 'T1' });
  await h.settle();

  // ---- 確かめの表：文字は HTML にならない・1 秒は押せない・人が実際に押したときだけ・答えの形
  h.receive(editAsk('e1'));
  await h.settle();
  a.equal(askBox.children.length, 1);
  a.deepEqual(boxes().map(box => box.checked), [true, true, true]);
  a.ok(askBox.textContent.includes('機器の編集の確認') && askBox.textContent.includes('ホスト：192.0.2.21 → 192.0.2.77') && askBox.textContent.includes('実行した後、［元に戻す］で1回だけ戻せます'));
  a.ok(askBox.textContent.includes(EVIL));   // 文字のまま
  a.equal(askBox.querySelectorAll('img').length + askBox.querySelectorAll('script').length, 0);   // 機器名を HTML にしない
  a.equal(buttonByText('3 台のホストを変更').disabled, true);   // 出てから 1 秒は押せない
  a.ok(boxes().every(box => box.disabled === true) && buttonByText('やめる').disabled === true);
  buttonByText('3 台のホストを変更').humanClick();
  a.equal(answers().length, 0);
  boxes()[0].checked = false;
  boxes()[0].dispatch('change', { trusted: true });   // 1 秒たつまでは、人が動かしても受けない
  a.equal(boxes()[0].checked, true);
  a.equal(answers().length, 0);
  h.advance(1000);
  a.ok(boxes().every(box => box.disabled === false));
  a.equal(buttonByText('3 台のホストを変更').disabled, false);
  a.ok(askBox.querySelectorAll('button').every(button => button.focused !== true));   // 自分では入力の位置を動かさない
  boxes()[0].checked = false;
  boxes()[0].dispatch('change');   // 作られたイベント：受けない
  a.equal(boxes()[0].checked, true);
  buttonByText('3 台のホストを変更').click();   // 作られたクリック：答えない
  await h.settle();
  a.equal(answers().length, 0);
  buttonByText('3 台のホストを変更').humanClick();
  await h.settle();
  a.equal(answers().length, 1);
  a.equal(lastAnswer(), JSON.stringify([PANE, 'e1', { action: 'run', rows: [0, 1, 2], dest: null }, null]));   // 承認の照合値は付けない
  result.runAnswer = JSON.parse(lastAnswer());
  close('e1');
  await h.settle();
  h.receive(editAsk('e2'));
  await h.settle();
  h.advance(1000);
  buttonByText('やめる').humanClick();
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 'e2', 'cancel', null]));
  close('e2');
  result.tableBasics = true;

  // ---- チェックを外すと select が送られる（外した行は入らない）。答えが断られると問いは残り、選択はカードが出たときに戻る（決定者 2026-12-09）。
  // 0 のときは［実行］が押せない（本体が出し直した、チェックが 0 のカードで見る）
  answerResult = { ok: false, code: 'too_soon', message: 'まだ答えられません' };
  h.receive(editAsk('e3'));
  await h.settle();
  h.advance(1000);
  const before = answers().length;
  boxes()[1].checked = false;
  boxes()[1].dispatch('change', { trusted: true });
  await h.settle();
  a.equal(answers().length, before + 1);
  a.equal(lastAnswer(), JSON.stringify([PANE, 'e3', { action: 'select', rows: [0, 2], dest: null }, null]));
  result.selectOnUncheck = JSON.parse(lastAnswer());
  a.deepEqual(boxes().map(box => box.checked), [true, true, true]);   // 断られた：カードが出たときの選択に戻る
  close('e3');
  await h.settle();
  const unchecked = [row(0, 'sw1', { checked: false }), row(1, EVIL, { checked: false }), row(2, 'sw3', { checked: false })];
  h.receive(editAsk('e3b', { rows: unchecked }));   // 本体が出し直した、チェックが 0 のカード
  await h.settle();
  h.advance(1000);
  a.deepEqual(boxes().map(box => box.checked), [false, false, false]);
  a.equal(buttonByText('3 台のホストを変更').disabled, true);   // 0 件は押せない
  const zero = answers().length;
  buttonByText('3 台のホストを変更').humanClick();
  await h.settle();
  a.equal(answers().length, zero);
  close('e3b');
  await h.settle();
  h.receive(editAsk('e3c', { rows: [row(0, 'sw1', { checked: false }), row(1, EVIL, { checked: false }), row(2, 'sw3')] }));   // 3 行目だけを選んだカード
  await h.settle();
  h.advance(1000);
  a.equal(buttonByText('3 台のホストを変更').disabled, false);
  buttonByText('3 台のホストを変更').humanClick();
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 'e3c', { action: 'run', rows: [2], dest: null }, null]));   // 外した行は入らない
  result.zeroDisabled = true;
  close('e3c');
  await h.settle();
  answerResult = { ok: true };   // ここからは選び直しを受ける（本体は、作り直したカードを新しい問いで出し直す）

  // ---- 行えない行（error）は選べない・理由が出る・印が出る・問題があれば押せない
  h.receive(editAsk('e4', {
    rows: [row(0, 'sw1', { mark: 'LLM の許可・承認の決まりが変わります（実行の後に確認が出ます）' }), row(1, 'sw2', { error: '同じ名前の機器があります', checked: false, selectable: false })],
    problem: '行えない行が選ばれています', confirm_note: '実行の後、保護された設定の確認が出ます', run_label: '1 台を移動'
  }));
  await h.settle();
  h.advance(1000);
  a.deepEqual(boxes().map(box => box.checked), [true, false]);
  a.equal(boxes()[1].disabled, true);   // 行えない行は選べない
  a.ok(askBox.textContent.includes('同じ名前の機器があります') && askBox.textContent.includes('LLM の許可・承認の決まりが変わります') && askBox.textContent.includes('実行の後、保護された設定の確認が出ます'));
  a.ok(askBox.textContent.includes('行えない行が選ばれています'));
  a.equal(buttonByText('1 台を移動').disabled, true);   // 問題があれば押せない
  const blocked = answers().length;
  buttonByText('1 台を移動').humanClick();
  await h.settle();
  a.equal(answers().length, blocked);
  result.problemBlocks = true;
  close('e4');
  await h.settle();

  // ---- フォルダの候補（exclusive）は1つだけ選べる
  h.receive(editAsk('e5', {
    op: 'delete_folder', title: 'フォルダの削除の確認', exclusive: true, whole_delete: true, run_label: 'フォルダ「東京」を中身ごと削除', notes: ['手元で見つけた機器：sw9'],
    rows: [row(0, 'フォルダ 東京', { lines: [], details: ['機器 3 台', 'フォルダ 東京/本社'], note: '中身があります', checked: false }),
           row(1, `フォルダ ${EVIL}`, { lines: [], details: [], note: '', checked: false })]
  }));
  await h.settle();
  h.advance(1000);
  a.ok(askBox.textContent.includes('中身ごと消えます') && askBox.textContent.includes('機器 3 台') && askBox.textContent.includes('手元で見つけた機器：sw9'));
  a.equal(askBox.querySelectorAll('img').length + askBox.querySelectorAll('script').length, 0);
  a.deepEqual(boxes().map(box => box.checked), [false, false]);
  a.equal(buttonByText('フォルダ「東京」を中身ごと削除').disabled, true);   // 選ぶまで押せない
  boxes()[0].checked = true;
  boxes()[0].dispatch('change', { trusted: true });
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 'e5', { action: 'select', rows: [0], dest: null }, null]));
  close('e5');
  await h.settle();
  h.receive(editAsk('e5b', {   // 本体が出し直した、1つめを選んだカード
    op: 'delete_folder', title: 'フォルダの削除の確認', exclusive: true, whole_delete: true, run_label: 'フォルダ「東京」を中身ごと削除', notes: [],
    rows: [row(0, 'フォルダ 東京', { lines: [], details: [], note: '' }), row(1, `フォルダ ${EVIL}`, { lines: [], details: [], note: '', checked: false })]
  }));
  await h.settle();
  h.advance(1000);
  a.deepEqual(boxes().map(box => box.checked), [true, false]);
  boxes()[1].checked = true;
  boxes()[1].dispatch('change', { trusted: true });
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 'e5b', { action: 'select', rows: [1], dest: null }, null]));   // 1つだけ（前に選んだ行は外れる）
  result.exclusive = true;
  close('e5b');
  await h.settle();

  // ---- 移す先（親）の選び直し：select に dest が付く。作られたイベントは受けない。選んだ後の［実行］の答えにも dest が付く
  h.receive(editAsk('e6', {
    op: 'move_devices', title: '機器の移動の確認', dests: ['大阪', '東京/支社', EVIL], dest_label: '移す先のフォルダ', dest_chosen: null, run_label: '3 台を移動',
    rows: [row(0, 'sw1', { lines: [{ label: 'フォルダ', before: '東京/本社', after: '' }] }), row(1, 'sw2'), row(2, 'sw3')]
  }));
  await h.settle();
  h.advance(1000);
  const selects = askBox.querySelectorAll('select');
  a.equal(selects.length, 1);
  a.deepEqual(selects[0].options.map(option => option.textContent), ['選んでください', '大阪', '東京/支社', EVIL]);
  a.equal(askBox.querySelectorAll('img').length + askBox.querySelectorAll('script').length, 0);
  a.equal(selects[0].value, '');
  a.ok(askBox.textContent.includes('移す先のフォルダ'));
  a.ok(askBox.textContent.includes('フォルダ：東京/本社') && !askBox.textContent.includes('東京/本社 →'));   // 後が空の行は、矢印を出さない
  selects[0].value = '1';
  selects[0].dispatch('change');   // 作られたイベント：元に戻る
  a.equal(selects[0].value, '');
  const destBefore = answers().length;
  a.equal(destBefore > 0, true);
  selects[0].value = '1';
  selects[0].dispatch('change', { trusted: true });
  await h.settle();
  a.equal(answers().length, destBefore + 1);
  a.equal(lastAnswer(), JSON.stringify([PANE, 'e6', { action: 'select', rows: [0, 1, 2], dest: 1 }, null]));
  result.destSelect = JSON.parse(lastAnswer());
  close('e6');
  await h.settle();
  h.receive(editAsk('e6b', {   // 本体が出し直した、移す先を選んだカード
    op: 'move_devices', title: '機器の移動の確認', dests: ['大阪', '東京/支社', EVIL], dest_label: '移す先のフォルダ', dest_chosen: 1, run_label: '3 台を移動',
    rows: [row(0, 'sw1'), row(1, 'sw2'), row(2, 'sw3')]
  }));
  await h.settle();
  h.advance(1000);
  a.equal(askBox.querySelectorAll('select')[0].value, '1');
  buttonByText('3 台を移動').humanClick();
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 'e6b', { action: 'run', rows: [0, 1, 2], dest: 1 }, null]));
  close('e6b');
  await h.settle();
  answerResult = { ok: true };

  // ---- 戻すカード（undo_confirm）に、戻す変更の行が出る（文字は HTML にならない）
  h.receive({
    type: 'ai_ask', gen: PANE, id: 'u1', kind: 'undo_confirm', title: 'さっきの変更を元に戻します', note: '次の変更を戻します。それ以外の変更は戻しません', devices: [], folders: [],
    keep: ['sw2：実行の後に変わっているため、残します'], lines: ['sw1 のホスト 192.0.2.77 → 192.0.2.21', `${EVIL} のホスト 192.0.2.78 → 192.0.2.22`],
    note_session: '元に戻せるのは、この1回だけです。アプリを終えると戻せなくなります', undo_label: '元に戻す', cancel_label: 'やめる', undo_value: 'undo', cancel_value: 'cancel'
  });
  await h.settle();
  a.ok(askBox.textContent.includes('元に戻す変更（2 件）') && askBox.textContent.includes('sw1 のホスト 192.0.2.77 → 192.0.2.21') && askBox.textContent.includes(EVIL));
  a.ok(askBox.textContent.includes('sw2：実行の後に変わっているため、残します') && askBox.textContent.includes('アプリを終えると戻せなくなります'));
  a.equal(askBox.querySelectorAll('img').length + askBox.querySelectorAll('script').length, 0);
  a.equal(askBox.textContent.includes('元に戻す機器'), false);   // 機器・フォルダの欄は、中身が無ければ出さない
  a.equal(buttonByText('元に戻す').disabled, true);
  h.advance(1000);
  buttonByText('元に戻す').click();   // 作られたクリック
  await h.settle();
  const undoAsks = answers().length;
  buttonByText('元に戻す').humanClick();
  await h.settle();
  a.equal(answers().length, undoAsks + 1);
  a.equal(lastAnswer(), JSON.stringify([PANE, 'u1', 'undo', null]));
  close('u1');
  await h.settle();
  result.undoLines = true;

  // ---- 変更したことの知らせ：変更の要約・［元に戻す］（人が押したときだけ・1回だけ）
  h.receive({
    type: 'ai_app_changed', gen: PANE, op: 'edit_device', count: 1, text: '1 台を編集しました', lines: [`sw1：ホスト 192.0.2.21 → 192.0.2.77`, EVIL],
    undo_available: true, undo_label: '元に戻す', undo_note: 'アプリを終えると戻せません', live_note: '接続中のセッションは切断されません'
  });
  await h.settle();
  const lineBox = h.el('ai-app-lines');
  a.equal(lineBox.hidden, false);
  a.ok(lineBox.textContent.includes('1 台を編集しました') && lineBox.textContent.includes('sw1：ホスト 192.0.2.21 → 192.0.2.77') && lineBox.textContent.includes('接続中のセッションは切断されません')
    && lineBox.textContent.includes('アプリを終えると戻せません'));
  a.ok(lineBox.textContent.includes(EVIL));
  a.equal(lineBox.querySelectorAll('img').length + lineBox.querySelectorAll('script').length, 0);
  a.equal(lineBox.textContent.includes('台を登録しました'), false);   // 登録の文ではなく、変更の文
  const undoButton = () => h.el('ai-app-lines').querySelectorAll('button').find(button => button.textContent === '元に戻す') || h.all('#ai-turns button').find(button => button.textContent === '元に戻す');
  a.equal(undoButton().disabled, false);
  undoButton().click();   // 作られたクリック
  await h.settle();
  a.equal(called(calls, 'ai_app_undo').length, 0);
  undoButton().humanClick();
  await h.settle();
  a.equal(called(calls, 'ai_app_undo').length, 1);
  a.deepEqual(called(calls, 'ai_app_undo')[0].slice(1), [PANE]);
  a.equal(undoButton().disabled, true);
  undoButton().humanClick();   // 二度押しは受けない
  await h.settle();
  a.equal(called(calls, 'ai_app_undo').length, 1);
  result.changedUndoOnce = true;

  // ---- 新しい変更の知らせが来たら、前の知らせの［元に戻す］は押せない（戻せるのは直前の1つだけ。押すと最新の変更を戻すカードが出ていた）
  const undoButtons = () => [...h.el('ai-app-lines').querySelectorAll('button'), ...h.all('#ai-turns button')].filter(button => button.textContent === '元に戻す');
  h.receive({ type: 'ai_app_changed', gen: PANE, op: 'edit_device', count: 1, text: '2 回目の変更', lines: [], undo_available: true, undo_label: '元に戻す', undo_note: '', live_note: '' });
  await h.settle();
  h.receive({ type: 'ai_app_changed', gen: PANE, op: 'edit_device', count: 1, text: '3 回目の変更', lines: [], undo_available: true, undo_label: '元に戻す', undo_note: '', live_note: '' });
  await h.settle();
  const buttons = undoButtons();
  a.equal(buttons.length, 3);
  a.deepEqual(buttons.map(button => button.disabled), [true, true, false]);
  a.ok(h.el('ai-app-lines').textContent.includes('このあと新しい変更をしたため'));
  buttons[1].humanClick();
  await h.settle();
  a.equal(called(calls, 'ai_app_undo').length, 1);   // 古い知らせからは呼ばない
  result.supersededUndo = true;

  // ---- 保護された設定の確認の窓：フォルダの保護された設定の行（folder_settings）が出る。題・説明・ボタンの文字は Python が決めたとおり
  h.receive({
    type: 'ai_app_protected_confirm', gen: PANE,
    result: {
      ok: true, applied: false, confirm: true, token: 'PROT-9', lowerings: [], items: [], moves: [], prompts: [], folder_moves: [],
      title: 'フォルダを中身ごと削除する確認', intro: 'フォルダを中身ごと削除します。内容を確認し、問題なければ［削除する］を押してください。', apply_text: '削除する',
      folder_settings: [{ label: `フォルダ 東京：使用を許可する LLM プロファイル`, before_text: 'default', after_text: '親を引き継ぐ', note: '（フォルダごと消えます）' },
                        { label: 'フォルダ 東京：承認必須「危険」', before_text: 'オフ', after_text: '親を引き継ぐ', note: '（フォルダごと消えます）' }]
    }
  });
  await h.settle();
  a.equal(h.el('protect-dialog').open, true);
  a.equal(h.el('protect-title').textContent, 'フォルダを中身ごと削除する確認');
  a.equal(h.el('protect-apply').textContent, '削除する');
  a.ok(h.el('protect-items').textContent.includes('フォルダ 東京：使用を許可する LLM プロファイル：default → 親を引き継ぐ（フォルダごと消えます）'));
  a.equal(h.el('protect-items').children.length, 2);
  h.el('protect-apply').click();
  await h.settle();
  a.deepEqual(called(calls, 'protected_apply')[0].slice(1), ['PROT-9']);
  a.equal(h.el('protect-dialog').open, false);
  result.protectFolderSettings = true;

  h.receive({ type: 'ai_app_finished', gen: PANE, stopped: false, task_id: 'T1' });
  await h.settle();
  return result;
};
