'use strict';
// REQ-97（ADR-0047）：機器の一覧を渡して一括登録する画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 確かめること：
//  - 接続していないタブでも資料を添えられる（欄の番号で呼ぶ・範囲の指定は出さない・案内の文が変わる）／送るときは確認の窓を開かず ai_app_start（ai_attach_preview は呼ばない）／
//    答えの attachments_cleared で添付の一覧が空になる／吹き出しには送った文が出る（REQ-105 で、「貼り付けた一覧：N 行」から変えた）。
//  - 3つのカード（register_send・register_table・undo_confirm）：出てから 1 秒は押せない・人が実際に押した（動かした）ときだけ受ける・文字は textContent（HTML にならない）・
//    register_send は［送る］のときだけ binding を答えに付ける・register_table は 0 台は押せない／外した行は答えに入らない／注意の行は初めチェックなし／
//    直す・機種の答えの形／直せる回数が 0 なら直せない・undo_confirm の答え。
//  - 登録したことの知らせ：台数・フォルダ・注意書き・［元に戻す］（人が押したときだけ ai_app_undo・二度押し不可・次の依頼の後も同じ）。
//  - 保護された設定の確認は、今の確認の窓を開く。
//  - 接続中のタブ：ai_attach_preview が decide_first を返したら、確認の窓なしで札なしの ai_start／confirm_required・reopen_confirm なら確認の窓を開き直す（繰り返さない）。

const { installApi, called } = require('./common');

const EVIL = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
const ROW = (id, name, kind) => ({
  id, name, kind, bytes: 2048, sections: 1, chars: 120, images: 0, warnings: [], sheets: ['機器'],
  options: { pdf_text_pages: '', pdf_image_pages: '', sheets: [], cell_range: '', line_range: '' }, thumbnails: []
});
const LIST = ROW(1, 'devices.csv', 'csv');
const LIST2 = ROW(2, '拠点別.xlsx', 'xlsx');

const preview = token => ({
  ok: true, token, min_wait_seconds: 1, expires_seconds: 600,
  destinations: [{ part: 'intake', part_label: '依頼の整理', role: 'fast', profile_id: 'default', profile: '偽の LLM', model: 'm1', api_format: 'anthropic-messages', local: false, images_ok: true }],
  default_raw: false, raw: false, send_images: false, images_selectable: true, images_reason: '', image_count: 0, image_tokens: 0,
  prompt: '送る文の全部', next_step_excerpt: '抜粋', thumbnails: [],
  counts: { values_masked: 0, lines_dropped: 0, known_secrets: 0, extra_rules: 0, total_lines: 0 }, attachments: [], truncated: [],
  raw_warning: '', image_warning: '', key_note: ''
});

module.exports = async h => {
  const a = h.assert;
  const result = {};
  let gen = 0;
  let nextPane = 59;
  let attachList = [LIST];
  let undoResult = { ok: true };
  let decideFirst = true;
  let startResult = { ok: true, app: true, task_id: 'T1', profile: '偽の LLM', attachments_cleared: true };
  let previewN = 0;
  const calls = installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_app_options: async paneId => ({ ok: true, pane: paneId === 0 ? (nextPane += 1) : paneId, choices: [{ id: 'default', name: '偽の LLM', destination: 'api.example.test' }], default_id: 'default', destination: 'api.example.test' }),
    ai_app_start: async () => ({ ok: true, app: true, task_id: 'T1', profile: '偽の LLM', attachments_cleared: true }),
    ai_app_forget: async () => ({ ok: true, forgot: true }),
    ai_app_undo: async () => undoResult,
    ai_attach_file: async () => ({ ok: true, results: [{ name: 'devices.csv', ok: true, text: '' }], attachments: attachList }),
    ai_attach_remove: async (g, id) => ({ ok: true, message: '', attachments: attachList.filter(item => item.id !== id) }),
    ai_attach_options: async () => ({ ok: true, message: '', attachments: attachList }),
    ai_attach_preview: async () => { previewN += 1; return decideFirst ? { ok: true, decide_first: true } : preview(`tok-${previewN}`); },
    ai_attach_cancel: async () => ({ ok: true }),
    ai_start: async () => startResult,
    ai_answer: async () => ({ ok: true }),
    ai_stop: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_conversations: async () => ({ ok: true, items: [] }),
    protected_apply: async () => ({ ok: true }),
  });
  const ask = h.el('ai-ask');
  const askBox = h.el('ai-ask-box');
  const typeDraft = text => { ask.value = text; h.fire('ai-ask', 'input'); };
  const drop = async files => {
    h.fire('ai-ask', 'drop', { trusted: true, dataTransfer: { types: ['Files'], files } });
    await h.settle(10);
  };
  const buttonByText = text => askBox.querySelectorAll('button').find(button => button.textContent.startsWith(text));
  const boxes = () => askBox.querySelectorAll('input');
  const answers = () => called(calls, 'ai_answer');
  const lastAnswer = () => JSON.stringify(answers().at(-1).slice(1));
  const PANE = 60;
  const askBase = (id, kind, extra) => ({ type: 'ai_ask', gen: PANE, id, kind, ...extra });
  const sendAsk = (id, extra = {}) => askBase(id, 'register_send', {
    title: 'LLM に送る内容の確認', note: '一覧の中身を、次の LLM に送ります', list_name: `機器一覧${EVIL}.csv`, profile: '偽の LLM', model: 'm1', destination: 'api.example.test',
    text: `この表を読み方に直してください\n${EVIL}`, warning: `パスワード・ユーザー名などらしい語があります（パスワード）${EVIL}`, omitted_rows: 40, send_note: '伏せずにそのまま送ります',
    send_label: '送る', cancel_label: 'やめる', send_value: 'send', cancel_value: 'cancel', binding: 'BIND-1', ...extra
  });
  const tableRows = () => [
    { index: 1, name: 'sw-a', host: '192.0.2.11', kind: 'ssh', port: 22, platform: 'cisco-ios', platform_label: 'Cisco IOS', folder: '東京/本社', credential: 'lab', flagged: false, flag_text: '', checked: true },
    { index: 2, name: EVIL, host: '192.0.2.12', kind: 'ssh', port: 22, platform: 'linux', platform_label: 'Linux', folder: '東京/支社', credential: '', flagged: false, flag_text: '', checked: true },
    { index: 3, name: 'sw-c', host: '192.0.2.13', kind: 'telnet', port: 23, platform: 'cisco-ios', platform_label: 'Cisco IOS', folder: '東京/支社', credential: '', flagged: true, flag_text: 'ホストが他の行と同じです', checked: true },
  ];
  const tableAsk = (id, extra = {}) => askBase(id, 'register_table', {
    rows: tableRows(), new_folders: ['東京', '東京/本社', '東京/支社'],
    not_imported: [{ row: 5, name: 'asa1', reason: '機種が分かりません', pickable: true, chosen: '' }, { row: 6, name: '合計', reason: '合計の行です', pickable: false, chosen: '' }],
    existing: [{ name: 'old1', folder: '東京', requested_folder: '大阪', differing: ['host'], moved: true }],
    missing_credentials: [{ name: 'lab', devices: ['sw-a'], message: '認証情報「lab」が CommandPilot にありません' }],
    secret_columns: ['パスワード'], omitted_rows: 0, revisions_left: 3, register_label: '{n} 台を登録', revise_label: '直してもらう',
    revise_placeholder: '例：東京と大阪でフォルダを分けて', cancel_label: 'やめる', undo_note: '登録したあと、1回だけ元に戻せます', ...extra
  });

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();

  // ---- 接続していないタブ：資料を添えられる。欄の番号で預ける。範囲の指定は出さない。案内の文が変わる
  const hintBefore = h.el('ai-attach-hint').textContent;
  a.equal(h.el('ai-attach-hint').hidden, false);
  a.ok(hintBefore.includes('登録'));
  await drop([h.file('devices.csv', 'name,host\nsw-a,192.0.2.11\n', 'text/csv')]);
  a.equal(called(calls, 'ai_attach_file').length, 1);
  a.deepEqual(called(calls, 'ai_attach_file')[0], ['ai_attach_file', PANE, 'devices.csv', Buffer.from('name,host\nsw-a,192.0.2.11\n').toString('base64')]);   // 欄の番号・名前・中身だけ
  a.equal(h.el('ai-attach-list').hidden, false);
  a.equal(h.el('ai-attach-list').children.length, 1);
  a.equal(h.el('ai-attach-count').textContent, '1 件添付中');
  a.equal([...h.el('ai-attach-list').querySelectorAll('button')].filter(button => button.textContent === '範囲…').length, 0);   // 範囲の指定は出さない
  a.equal(h.el('ai-rag').hidden, true);
  a.equal(h.el('ai-carry').hidden, true);
  result.attachedOnPane = true;
  attachList = [LIST, LIST2];
  h.fire('ai-ask', 'paste', { trusted: true, clipboardData: { files: [h.file('拠点別.xlsx', 'x')], getData: () => '' } });   // 貼り付けでも、同じ
  await h.settle(10);
  a.equal(called(calls, 'ai_attach_file').length, 2);
  a.equal(called(calls, 'ai_attach_file')[1][1], PANE);
  a.equal(h.el('ai-attach-list').children.length, 2);
  [...h.el('ai-attach-list').children[1].querySelectorAll('button')].find(button => button.textContent === '外す').click();
  await h.settle();
  a.deepEqual(called(calls, 'ai_attach_remove')[0], ['ai_attach_remove', PANE, 2]);   // 外すのも、欄の番号で
  a.equal(h.el('ai-attach-list').children.length, 1);
  result.removed = true;

  // ---- 送る：確認の窓を開かず、ai_app_start。受理されたら添付の一覧が空になる（attachments_cleared）。ai_attach_preview・ai_start は呼ばない
  typeDraft('この一覧の機器を登録して');
  h.fire('ai-start', 'click');
  await h.settle();
  a.equal(h.el('ai-attach-dialog').open, false);
  a.equal(called(calls, 'ai_attach_preview').length, 0);
  a.equal(called(calls, 'ai_start').length, 0);
  a.equal(called(calls, 'ai_app_start').length, 1);
  a.deepEqual(called(calls, 'ai_app_start')[0].slice(1), [PANE, 'この一覧の機器を登録して', 'default']);
  a.equal(h.el('ai-attach-list').hidden, true);
  a.equal(h.el('ai-attach-count').textContent, '');
  a.equal(ask.value, '');
  result.startedWithoutConfirm = true;

  // ---- 貼り付けた一覧があっても、吹き出しには送った文（入力欄の文）が出る（REQ-105：「貼り付けた一覧：N 行」には置き換えない。全文の確かめは ai_register_req105.js）
  h.receive({ type: 'ai_app_started', gen: PANE, ask: 'この一覧の機器を登録して', profile: '偽の LLM', destination: 'api.example.test', task_id: 'T1', pasted_lines: 12 });
  await h.settle();
  a.equal(h.el('ai-user-bubble').textContent, 'この一覧の機器を登録して');
  result.pasted = true;

  // ---- LLM に送る内容の確認（register_send）：1 秒は押せない・人が押したときだけ・［送る］のときだけ binding・文字は HTML にならない
  h.receive(sendAsk('s1'));
  await h.settle();
  const sendCard = askBox.children[0];
  a.equal(askBox.children.length, 1);
  a.ok(askBox.textContent.includes('LLM に送る内容の確認') && askBox.textContent.includes('api.example.test') && askBox.textContent.includes('m1'));
  a.ok(askBox.textContent.includes(EVIL));   // 文字のまま
  a.equal(askBox.querySelectorAll('img').length + askBox.querySelectorAll('script').length, 0);   // HTML にならない
  a.ok(askBox.textContent.includes('パスワード・ユーザー名などらしい語があります') && askBox.textContent.includes('省略した行：40 行') && askBox.textContent.includes('伏せずにそのまま送ります'));   // REQ-101：注意の1行と、伏せずに送る旨
  a.equal(askBox.textContent.includes('伏せた行') || askBox.textContent.includes('送らない列') || askBox.textContent.includes('原文のままは送れません'), false);   // 捨てる・伏せる旧い文言は出さない
  a.equal(askBox.querySelectorAll('.cp-ai-register-warning').length, 1);
  a.equal(buttonByText('送る').disabled, true);
  a.equal(buttonByText('やめる').disabled, true);
  buttonByText('送る').humanClick();   // 出てから 1 秒は、人が押しても答えない
  a.equal(answers().length, 0);
  h.advance(999);
  a.equal(buttonByText('送る').disabled, true);
  h.advance(1);
  a.equal(buttonByText('送る').disabled, false);
  a.equal(buttonByText('やめる').disabled, false);
  a.ok(askBox.querySelectorAll('button').every(button => button.focused !== true));   // 自分では入力の位置を動かさない
  buttonByText('送る').click();   // 作られたクリック：答えない
  await h.settle();
  a.equal(answers().length, 0);
  h.receive({ type: 'ai_app_line', gen: PANE, text: '一覧を読みました', level: 'info', op: 'register' });
  await h.settle();
  a.ok(askBox.children[0] === sendCard);   // 描き直しても、同じカード
  buttonByText('送る').humanClick();
  await h.settle();
  a.equal(answers().length, 1);
  a.equal(lastAnswer(), JSON.stringify([PANE, 's1', 'send', 'BIND-1']));   // ［送る］だけ、見せた内容の照合値を付ける
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 's1', reason: 'answered' });
  await h.settle();
  a.equal(askBox.children.length, 0);
  h.receive(sendAsk('s2'));
  await h.settle();
  h.advance(1000);
  buttonByText('やめる').humanClick();
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 's2', 'cancel', null]));   // ［やめる］には照合値を付けない
  result.registerSend = true;

  // ---- 読んだ表の確認（register_table）
  h.receive(tableAsk('t1'));
  await h.settle();
  a.equal(askBox.children.length, 1);
  a.equal(boxes().length, 3);
  a.deepEqual(boxes().map(box => box.checked), [true, true, false]);   // 注意の行は、初めチェックなし
  a.ok(askBox.textContent.includes('sw-a') && askBox.textContent.includes('192.0.2.11') && askBox.textContent.includes('Cisco IOS') && askBox.textContent.includes('ホストが他の行と同じです'));
  a.ok(askBox.textContent.includes(EVIL));
  a.equal(askBox.querySelectorAll('img').length + askBox.querySelectorAll('script').length, 0);   // 機器名を HTML にしない
  a.ok(askBox.textContent.includes('東京') && askBox.textContent.includes('　本社'));   // 作るフォルダ（親が先・深さで字下げ）
  a.ok(askBox.textContent.includes('行 5：asa1（機種が分かりません）') && askBox.textContent.includes('行 6：合計（合計の行です）'));
  a.ok(askBox.textContent.includes('old1') && askBox.textContent.includes('違う項目：host'));
  a.ok(askBox.textContent.includes('認証情報「lab」が CommandPilot にありません') && askBox.textContent.includes('パスワード'));
  a.equal(askBox.querySelectorAll('select').length, 1);   // 機種を選べるのは、選べる行（pickable）だけ
  a.deepEqual(askBox.querySelectorAll('select')[0].options.map(option => option.textContent), ['選ばない', 'Linux', 'Cisco IOS']);
  a.equal(buttonByText('2 台を登録').disabled, true);   // 出てから 1 秒は押せない
  a.ok(boxes().every(box => box.disabled === true) && buttonByText('直してもらう').disabled === true && buttonByText('やめる').disabled === true && askBox.querySelectorAll('select')[0].disabled === true);
  boxes()[0].checked = false;
  boxes()[0].dispatch('change', { trusted: true });   // 1 秒たつまでは、人が動かしても受けない
  a.equal(boxes()[0].checked, true);
  buttonByText('2 台を登録').humanClick();
  a.equal(answers().length, 2);   // 増えない
  h.advance(1000);
  a.ok(boxes().every(box => box.disabled === false));
  a.equal(buttonByText('2 台を登録').disabled, false);
  a.equal(buttonByText('直してもらう').disabled, true);   // 入力が空
  // 作られたイベントでは動かない
  boxes()[0].checked = false;
  boxes()[0].dispatch('change');
  a.equal(boxes()[0].checked, true);
  buttonByText('2 台を登録').click();
  await h.settle();
  a.equal(answers().length, 2);
  // 0 台は押せない
  boxes()[0].checked = false;
  boxes()[0].dispatch('change', { trusted: true });
  a.equal(buttonByText('1 台を登録').disabled, false);
  boxes()[1].checked = false;
  boxes()[1].dispatch('change', { trusted: true });
  a.equal(buttonByText('0 台を登録').disabled, true);
  buttonByText('0 台を登録').humanClick();
  await h.settle();
  a.equal(answers().length, 2);
  // 外した行は答えに入らない。注意の行は、人が選べば入る
  boxes()[2].checked = true;
  boxes()[2].dispatch('change', { trusted: true });
  boxes()[1].checked = true;
  boxes()[1].dispatch('change', { trusted: true });
  a.equal(buttonByText('2 台を登録').disabled, false);
  buttonByText('2 台を登録').humanClick();
  await h.settle();
  a.equal(answers().length, 3);
  a.equal(lastAnswer(), JSON.stringify([PANE, 't1', { action: 'register', rows: [2, 3] }, null]));   // 外した行（1）は入らない。照合値は付けない
  result.tableRegister = JSON.parse(lastAnswer());
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 't1', reason: 'answered' });

  // 直してもらう：空では押せない・作られた入力は受けない・500 文字まで・答えは { action: 'revise', text }
  h.receive(tableAsk('t2'));
  await h.settle();
  h.advance(1000);
  const reviseInput = askBox.querySelectorAll('textarea')[0];
  a.equal(reviseInput.maxLength, 500);
  a.equal(buttonByText('直してもらう').disabled, true);
  reviseInput.value = '作られた入力';
  reviseInput.dispatch('input');
  a.equal(reviseInput.value, '');
  a.equal(buttonByText('直してもらう').disabled, true);
  reviseInput.value = '   ';
  reviseInput.dispatch('input', { trusted: true });
  a.equal(buttonByText('直してもらう').disabled, true);   // 空白だけも「空」
  reviseInput.value = '東京と大阪でフォルダを分けて';
  reviseInput.dispatch('input', { trusted: true });
  a.equal(buttonByText('直してもらう').disabled, false);
  a.ok(askBox.textContent.includes('あと 3 回'));
  buttonByText('直してもらう').click();   // 作られたクリック：答えない
  await h.settle();
  a.equal(answers().length, 3);
  buttonByText('直してもらう').humanClick();
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 't2', { action: 'revise', text: '東京と大阪でフォルダを分けて' }, null]));
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 't2', reason: 'answered' });
  result.tableRevise = true;

  // 機種：選べる行だけ。選ぶと答えになる（作られたイベントは受けない）
  h.receive(tableAsk('t3'));
  await h.settle();
  h.advance(1000);
  const select = askBox.querySelectorAll('select')[0];
  select.value = 'linux';
  select.dispatch('change');   // 作られたイベント：元に戻る
  a.equal(select.value, '');
  a.equal(answers().length, 4);
  select.value = 'linux';
  select.dispatch('change', { trusted: true });
  await h.settle();
  a.equal(answers().length, 5);
  a.equal(lastAnswer(), JSON.stringify([PANE, 't3', { action: 'platform', row: 5, platform: 'linux' }, null]));
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 't3', reason: 'answered' });
  result.tablePlatform = true;

  // 直せる回数が 0：直せない。残りの文が出る
  h.receive(tableAsk('t4', { revisions_left: 0 }));
  await h.settle();
  h.advance(1000);
  a.ok(askBox.textContent.includes('直せるのは3回までです'));
  a.equal(askBox.querySelectorAll('textarea')[0].disabled, true);
  a.equal(buttonByText('直してもらう').disabled, true);
  askBox.querySelectorAll('textarea')[0].value = '直して';
  askBox.querySelectorAll('textarea')[0].dispatch('input', { trusted: true });
  a.equal(buttonByText('直してもらう').disabled, true);
  buttonByText('直してもらう').humanClick();
  await h.settle();
  a.equal(answers().length, 5);
  buttonByText('やめる').humanClick();
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 't4', 'cancel', null]));
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 't4', reason: 'answered' });
  result.tableNoRevisions = true;

  // ---- 元に戻す確認（undo_confirm）
  const undoAsk = id => askBase(id, 'undo_confirm', {
    title: '登録を元に戻しますか', note: '次の機器とフォルダを消します', devices: ['sw-a', EVIL], folders: ['東京/本社'], keep: ['後から足した機器 core1'], note_session: 'この会話の登録だけを戻します',
    undo_label: '元に戻す', cancel_label: 'やめる', undo_value: 'undo', cancel_value: 'cancel'
  });
  h.receive(undoAsk('u1'));
  await h.settle();
  a.ok(askBox.textContent.includes('sw-a') && askBox.textContent.includes(EVIL) && askBox.textContent.includes('東京/本社') && askBox.textContent.includes('後から足した機器 core1') && askBox.textContent.includes('この会話の登録だけを戻します'));
  a.equal(askBox.querySelectorAll('img').length + askBox.querySelectorAll('script').length, 0);
  a.equal(buttonByText('元に戻す').disabled, true);
  buttonByText('元に戻す').humanClick();
  a.equal(answers().length, 6);   // 1 秒は押せない
  h.advance(1000);
  buttonByText('元に戻す').click();
  await h.settle();
  a.equal(answers().length, 6);   // 作られたクリック
  buttonByText('元に戻す').humanClick();
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 'u1', 'undo', null]));
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 'u1', reason: 'answered' });
  h.receive(undoAsk('u2'));
  await h.settle();
  h.advance(1000);
  buttonByText('やめる').humanClick();
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 'u2', 'cancel', null]));
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 'u2', reason: 'answered' });
  result.undoConfirm = true;

  // ---- 登録したことの知らせ：台数・フォルダ・注意書き・［元に戻す］（人が押したときだけ・二度押し不可）
  h.receive({ type: 'ai_app_registered', gen: PANE, count: 3, folders: ['東京', '東京/本社'], llm_note: '一覧の中身を LLM に送りました', undo_available: true, undo_label: '元に戻す', undo_note: '元に戻せるのは1回だけです' });
  await h.settle();
  const lineBox = h.el('ai-app-lines');
  a.equal(lineBox.hidden, false);
  a.ok(lineBox.textContent.includes('3 台を登録しました') && lineBox.textContent.includes('東京・東京/本社') && lineBox.textContent.includes('一覧の中身を LLM に送りました') && lineBox.textContent.includes('元に戻せるのは1回だけです'));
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
  result.undoOnce = true;

  // ---- 保護された設定の確認：今の確認の窓を開く（新しい窓は作らない）。［変更する］で、確認の札と引き換えに書く
  h.receive({
    type: 'ai_app_protected_confirm', gen: PANE,
    result: { ok: true, applied: false, token: 'PROT-1', lowerings: [{ title: '承認の省略', warning: '安全確認が減ります', notes: [], examples: [], device_count: 1, devices: 'sw-a', folders: '' }], items: [], moves: [], prompts: [], folder_moves: [] }
  });
  await h.settle();
  a.equal(h.el('protect-dialog').open, true);
  a.equal(h.el('protect-title').textContent, '安全性を下げる変更の確認');
  a.ok(h.el('protect-lowerings').textContent.includes('承認の省略'));
  h.el('protect-apply').click();
  await h.settle();
  a.deepEqual(called(calls, 'protected_apply')[0].slice(1), ['PROT-1']);
  a.equal(h.el('protect-dialog').open, false);
  result.protectedConfirm = true;

  // ---- 終わる。次の依頼が始まっても、前の依頼の［元に戻す］は使えないまま（押したかどうかを引き継ぐ）
  h.receive({ type: 'ai_app_finished', gen: PANE, stopped: false, task_id: 'T1' });
  await h.settle();
  a.equal(h.el('ai-attach-list').hidden, true);
  a.equal(undoButton().disabled, true);
  undoButton().humanClick();
  await h.settle();
  a.equal(called(calls, 'ai_app_undo').length, 1);
  typeDraft('もう一度登録して');
  h.fire('ai-start', 'click');
  await h.settle();
  const secondPane = called(calls, 'ai_app_start')[1][1];
  h.receive({ type: 'ai_app_started', gen: secondPane, ask: 'もう一度登録して', profile: '偽の LLM', destination: 'api.example.test', task_id: 'T2' });
  await h.settle();
  a.equal(h.el('ai-user-bubble').textContent, 'もう一度登録して');   // 貼り付けた行が無ければ、足さない
  a.equal(h.all('#ai-turns .cp-ai-turn').length, 1);
  a.ok(undoButton() !== undefined);   // 前の依頼の吹き出しの中に、同じ［元に戻す］が残る
  a.equal(undoButton().disabled, true);
  undoButton().humanClick();
  await h.settle();
  a.equal(called(calls, 'ai_app_undo').length, 1);
  result.afterNext = true;
  // 戻せなかった理由は、会話に出る
  undoResult = { ok: false, message: 'もう戻せません' };
  h.receive({ type: 'ai_app_registered', gen: secondPane, count: 1, folders: [], llm_note: '', undo_available: true, undo_label: '元に戻す', undo_note: '' });
  await h.settle();
  const second = h.el('ai-app-lines').querySelectorAll('button').find(button => button.textContent === '元に戻す');
  second.humanClick();
  await h.settle();
  a.equal(called(calls, 'ai_app_undo').length, 2);
  a.ok(h.el('ai-app-lines').textContent.includes('もう戻せません'));
  a.equal(second.disabled, true);
  h.receive({ type: 'ai_app_finished', gen: secondPane, stopped: false, task_id: 'T2' });
  await h.settle();

  // ---- つないでいるタブ：資料つきで送ると、ai_attach_preview が decide_first を返す → 確認の窓なしで、札なしの ai_start
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  attachList = [LIST];
  await drop([h.file('devices.csv', 'a,b\n', 'text/csv')]);
  a.equal(called(calls, 'ai_attach_file').at(-1)[1], 1);   // つないだタブは、接続の通し番号で
  a.equal(h.el('ai-attach-list').children.length, 1);
  typeDraft('この一覧を登録して');
  const startsBefore = called(calls, 'ai_start').length;
  h.fire('ai-start', 'click');
  await h.settle(10);
  a.equal(called(calls, 'ai_attach_preview').length, 1);
  a.equal(h.el('ai-attach-dialog').open, false);   // 確認の窓は開かない
  a.equal(called(calls, 'ai_start').length, startsBefore + 1);
  const decided = called(calls, 'ai_start').at(-1);
  a.equal(decided[1], 1);
  a.equal(decided[2], 'この一覧を登録して');
  a.equal(decided[4], null);   // 札なし
  a.equal(h.el('ai-attach-list').hidden, true);   // attachments_cleared
  result.decideFirst = true;

  // ---- 調査と決まった：confirm_required・reopen_confirm なら、確認の窓を開き直す。開き直した確認でまた decide_first でも、繰り返さない
  startResult = { ok: false, code: 'confirm_required', reopen_confirm: true, message: '資料を送る前の確認が要ります' };
  attachList = [LIST];
  await drop([h.file('devices.csv', 'a,b\n', 'text/csv')]);
  typeDraft('ログを調べて');
  const startsAfterFirst = called(calls, 'ai_start').length;
  h.fire('ai-start', 'click');
  await h.settle(10);
  a.equal(called(calls, 'ai_start').length, startsAfterFirst + 1);   // 1 回だけ
  a.equal(called(calls, 'ai_attach_preview').length, 3);   // 開き直した確認が、もう一度プレビューを頼んだ
  a.equal(h.el('ai-attach-dialog').open, true);
  a.ok(h.el('ai-attach-message').textContent.length > 0);
  a.equal(h.el('ai-attach-send').disabled, true);   // 札は無い：送れない
  h.fire('ai-attach-cancel', 'click');
  await h.settle();
  a.equal(h.el('ai-attach-dialog').open, false);
  // 決める前のプレビューが普通に返れば、今までどおり確認の窓を通る（ai_start は呼ばない）
  decideFirst = false;
  h.fire('ai-start', 'click');
  await h.settle(10);
  a.equal(h.el('ai-attach-dialog').open, true);
  a.equal(called(calls, 'ai_start').length, startsAfterFirst + 1);
  a.ok(h.el('ai-attach-message').textContent === '');
  h.fire('ai-attach-cancel', 'click');
  await h.settle();
  // 決める前に、reopen_confirm で開き直した確認の窓には、断られた理由が出る
  decideFirst = true;
  const previewsBefore = called(calls, 'ai_attach_preview').length;
  h.fire('ai-start', 'click');
  await h.settle(10);
  a.ok(called(calls, 'ai_attach_preview').length === previewsBefore + 2);
  result.reopened = true;
  h.fire('ai-attach-cancel', 'click');
  await h.settle();
  return result;
};
