'use strict';
// REQ-102：一括登録の送る前の確認（register_send）の、送る列のチェックと画像の見せ方（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 確かめること：
//  - 列の一覧（シートごと・見出し・値の例・注意の1行）を出す。チェックを変えると、外す列の並び { action: columns, excluded: [[シート, 列], ...] } を答えとして送る（照合値は付けない）。
//    人が実際に動かしたときだけ受ける・出てから 1 秒は動かせない・文字は textContent（HTML にならない）
//  - 出し直されたカードも、出てから 1 秒は［送る］を押せない。全部の列を外したカード（理由あり・照合値が空）は［送る］を押せない。［送る］のときだけ照合値を付ける
//  - 画像：data:image/ で始まる URL のときだけ img で出す（そうでないときは出さない）。注意「画像には伏せ字が効きません」と名前・大きさは文字で出す
//  - 読んだ表の確認（register_table）：画像から読んだ行のときは、表のそばに画像と注意を出す

const { installApi, called } = require('./common');

const EVIL = '<img src=x onerror="alert(1)"><script>alert(2)</script>';
const PNG_URL = 'data:image/png;base64,iVBORw0KGgo=';
const PANE = 60;

module.exports = async h => {
  const a = h.assert;
  const result = {};
  const calls = installApi(h, {
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_app_options: async paneId => ({ ok: true, pane: paneId === 0 ? PANE : paneId, choices: [{ id: 'default', name: '偽の LLM', destination: 'api.example.test' }], default_id: 'default', destination: 'api.example.test' }),
    ai_app_forget: async () => ({ ok: true, forgot: true }),
    ai_attach_options: async () => ({ ok: true, message: '', attachments: [] }),
    ai_conversations: async () => ({ ok: true, items: [] }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_answer: async () => ({ ok: true }),
    ai_stop: async () => ({ ok: true }),
  });
  const askBox = h.el('ai-ask-box');
  const buttonByText = text => askBox.querySelectorAll('button').find(button => button.textContent.startsWith(text));
  const boxes = () => askBox.querySelectorAll('input');
  const answers = () => called(calls, 'ai_answer');
  const lastAnswer = () => JSON.stringify(answers().at(-1).slice(1));
  const column = (n, header, example, extra = {}) => ({ column: n, header, example, selected: true, warning: '', ...extra });
  const columnsOf = (selected = [true, true, true, true]) => [{ sheet: 1, name: EVIL, columns: [
    column(1, 'Hostname', 'sw-u1', { selected: selected[0] }),
    column(2, 'IP', '198.51.100.31', { selected: selected[1] }),
    column(3, 'User', EVIL, { selected: selected[2], warning: 'パスワード・ユーザー名などらしい列です（User）。送りたくなければ、チェックを外してください' }),
    column(4, 'PW', 'hunter2-secret', { selected: selected[3], warning: 'パスワード・ユーザー名などらしい列です（PW）。送りたくなければ、チェックを外してください' }),
  ] }, { sheet: 2, name: '', columns: [column(1, 'メモ', 'x')] }];
  const sendAsk = (id, extra = {}) => ({
    type: 'ai_ask', gen: PANE, id, kind: 'register_send', title: '機器の一覧を LLM に送ります', note: '確認するまで、一覧の中身は送りません', list_name: 'devices.csv', profile: '偽の LLM', model: 'm1',
    destination: 'api.example.test', text: '行 1: Hostname | IP', warning: '', omitted_rows: 0, send_note: '選んだ列は伏せずにそのまま送ります。送りたくない列は、チェックを外してください',
    columns: columnsOf(), columns_title: '送る列（チェックを外した列は、見出しも値も送りません）', columns_action: 'columns', image: null, reason: '', send_label: '送る', send_value: 'send',
    cancel_label: 'やめる', cancel_value: 'cancel', binding: 'BIND-1', ...extra
  });
  const tableAsk = (id, extra = {}) => ({
    type: 'ai_ask', gen: PANE, id, kind: 'register_table', title: '登録する機器を確認してください', note: '読みました',
    rows: [{ index: 1, name: 'sw-i1', host: '198.51.100.81', kind: 'ssh', port: '', platform: 'linux', platform_label: 'Linux', folder: '東京', credential: '', flagged: false, flag_text: '', checked: true }],
    new_folders: [], not_imported: [], existing: [], missing_credentials: [], secret_columns: [], omitted_rows: 0, revisions_left: 3, register_label: '{n} 台を登録', revise_label: '直してもらう',
    revise_placeholder: '例', cancel_label: 'やめる', undo_note: '', image: null, image_note: '', ...extra
  });

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();

  // ---- 列のチェック：全部選んだ状態で出る・1 秒は動かせない・人が動かしたときだけ・答えの形
  h.receive(sendAsk('s1'));
  await h.settle();
  a.equal(askBox.children.length, 1);
  a.deepEqual(boxes().map(box => box.checked), [true, true, true, true, true]);   // 初めは全部
  a.ok(askBox.textContent.includes('Hostname') && askBox.textContent.includes('198.51.100.31') && askBox.textContent.includes('PW') && askBox.textContent.includes('hunter2-secret'));
  a.ok(askBox.textContent.includes('パスワード・ユーザー名などらしい列です（PW）'));   // 注意の印と1行
  a.ok(askBox.textContent.includes('送りたくない列は、チェックを外してください'));
  a.ok(askBox.textContent.includes(EVIL));   // 文字のまま
  a.equal(askBox.querySelectorAll('img').length + askBox.querySelectorAll('script').length, 0);   // HTML にならない
  a.ok(boxes().every(box => box.disabled === true));   // 出てから 1 秒は動かせない
  boxes()[3].checked = false;
  boxes()[3].dispatch('change', { trusted: true });
  a.equal(boxes()[3].checked, true);   // 受けない（元に戻る）
  a.equal(answers().length, 0);
  h.advance(1000);
  a.ok(boxes().every(box => box.disabled === false));
  boxes()[3].checked = false;
  boxes()[3].dispatch('change');   // 作られたイベント：受けない
  await h.settle();
  a.equal(answers().length, 0);
  a.equal(boxes()[3].checked, true);
  boxes()[3].checked = false;
  boxes()[3].dispatch('change', { trusted: true });
  await h.settle();
  a.equal(answers().length, 1);
  a.equal(lastAnswer(), JSON.stringify([PANE, 's1', { action: 'columns', excluded: [[1, 4]] }, null]));   // 外した列の並び。照合値は付けない
  result.columnAnswer = JSON.parse(lastAnswer());
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 's1', reason: 'answered' });

  // ---- 出し直されたカード：外した列がチェックなしで出る・1 秒は押せない・［送る］は新しい照合値
  h.receive(sendAsk('s2', { columns: columnsOf([true, true, true, false]), binding: 'BIND-2', text: '行 1: Hostname | IP | User' }));
  await h.settle();
  a.deepEqual(boxes().map(box => box.checked), [true, true, true, false, true]);
  a.equal(buttonByText('送る').disabled, true);
  buttonByText('送る').humanClick();
  a.equal(answers().length, 1);   // 1 秒は押せない
  h.advance(1000);
  a.equal(buttonByText('送る').disabled, false);
  boxes()[2].checked = false;   // もう1つ外す：今までの選び（PW 外し）に足した、外す列の並びを送る
  boxes()[2].dispatch('change', { trusted: true });
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 's2', { action: 'columns', excluded: [[1, 3], [1, 4]] }, null]));
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 's2', reason: 'answered' });
  result.reissued = true;

  // ---- 全部外したカード（理由あり・照合値が空）：［送る］を押せない。［やめる］は押せる。選び直せる
  h.receive(sendAsk('s3', { columns: columnsOf([false, false, false, false]).map(sheet => ({ ...sheet, columns: sheet.columns.map(item => ({ ...item, selected: false })) })),
    reason: '送る列がありません。1つ以上の列を選んでください', binding: '', text: '' }));
  await h.settle();
  h.advance(1000);
  a.ok(askBox.textContent.includes('送る列がありません。1つ以上の列を選んでください'));
  a.equal(buttonByText('送る').disabled, true);   // 1 秒たっても押せない
  buttonByText('送る').humanClick();
  await h.settle();
  const before = answers().length;
  a.equal(answers().length, before);
  a.equal(buttonByText('やめる').disabled, false);
  boxes()[0].checked = true;
  boxes()[0].dispatch('change', { trusted: true });   // 選び直しは答えられる
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 's3', { action: 'columns', excluded: [[1, 2], [1, 3], [1, 4], [2, 1]] }, null]));
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 's3', reason: 'answered' });
  result.noneSelected = true;

  // ---- ［送る］のときだけ照合値。［やめる］には付けない
  h.receive(sendAsk('s4', { binding: 'BIND-4' }));
  await h.settle();
  h.advance(1000);
  buttonByText('送る').humanClick();
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 's4', 'send', 'BIND-4']));
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 's4', reason: 'answered' });
  h.receive(sendAsk('s5', { binding: 'BIND-5' }));
  await h.settle();
  h.advance(1000);
  buttonByText('やめる').humanClick();
  await h.settle();
  a.equal(lastAnswer(), JSON.stringify([PANE, 's5', 'cancel', null]));
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 's5', reason: 'answered' });
  result.send = true;

  // ---- 画像：data:image/ のときだけ img。注意・名前・大きさは文字
  const imageOf = (url, extra = {}) => ({ name: `rack${EVIL}.png`, data_url: url, width: 80, height: 60, bytes: 1234, sha256: 'abcd'.repeat(16), warning: '画像には伏せ字が効きません。画像に写っているものはそのまま送ります', ...extra });
  h.receive(sendAsk('s6', { columns: [], image: imageOf(PNG_URL), text: '（この一覧は、添えた画像1枚です。幅 80 × 高さ 60 px。画像の中の機器の一覧を読んでください）', send_note: '一覧は伏せずにそのまま送ります。' }));
  await h.settle();
  const pictures = askBox.querySelectorAll('img');
  a.equal(pictures.length, 1);
  a.equal(pictures[0].src, PNG_URL);
  a.ok(askBox.textContent.includes('画像には伏せ字が効きません。画像に写っているものはそのまま送ります'));
  a.ok(askBox.textContent.includes('幅 80 × 高さ 60 px') && askBox.textContent.includes('1234 バイト') && askBox.textContent.includes(EVIL));
  a.equal(askBox.querySelectorAll('script').length, 0);
  a.equal(boxes().length, 0);   // 画像には列の選びは無い
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 's6', reason: 'answered' });
  for (const [index, url] of ['javascript:alert(1)', 'http://example.invalid/x.png', 'data:text/html;base64,PHNjcmlwdD4=', '', undefined].entries()) {
    h.receive(sendAsk(`b${index}`, { columns: [], image: imageOf(url) }));
    await h.settle();
    a.equal(askBox.querySelectorAll('img').length, 0);   // data:image/ でない URL は、画像として出さない
    a.ok(askBox.textContent.includes('画像には伏せ字が効きません'));
    h.receive({ type: 'ai_ask_close', gen: PANE, id: `b${index}`, reason: 'answered' });
  }
  result.image = true;

  // ---- 読んだ表の確認：画像から読んだ行のときは、画像と注意を表のそばに出す
  h.receive(tableAsk('t1', { image: imageOf(PNG_URL), image_note: '画像から読んだ行です。名前・ホストを画像と見比べてください' }));
  await h.settle();
  a.equal(askBox.querySelectorAll('img').length, 1);
  a.equal(askBox.querySelectorAll('img')[0].src, PNG_URL);
  a.ok(askBox.textContent.includes('画像から読んだ行です。名前・ホストを画像と見比べてください') && askBox.textContent.includes('sw-i1'));
  a.equal(askBox.querySelectorAll('script').length, 0);
  h.receive({ type: 'ai_ask_close', gen: PANE, id: 't1', reason: 'answered' });
  h.receive(tableAsk('t2'));
  await h.settle();
  a.equal(askBox.querySelectorAll('img').length, 0);   // 画像から読んだ行でなければ、画像も注意も出さない
  a.equal(askBox.textContent.includes('画像から読んだ行です'), false);
  result.tableImage = true;

  return result;
};
