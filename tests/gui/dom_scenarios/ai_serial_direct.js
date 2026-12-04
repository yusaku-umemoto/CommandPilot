'use strict';
// REQ-80（ADR-0041）：接続欄から直接接続したシリアルのタブの AI の欄の画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 欄が使える・機種の選択が出る・推した機種が既定に入る（人が選び直せる）・推せなければ選ぶまで「調査を開始」は押せない・始めると機種が ai_start に渡る・
// つなぎ直すと前の選択が残る・Telnet は今の案内のまま・「シリアル」フォルダの右クリックに名前の変更・削除が出ず、引っぱれない。

const { installApi, called, tabLabels, FOLDERS } = require('./common');

const SERIAL_TREE = [...FOLDERS, { name: 'シリアル', path: 'シリアル', command_count: 0, devices: [], children: [] }];
const NESTED_TREE = [{ name: '東京', path: '東京', command_count: 0, devices: [], children: [{ name: 'シリアル', path: '東京/シリアル', command_count: 0, devices: [], children: [] }] }];

const rowOf = (h, path) => h.all('.cp-folder-row').find(el => el.dataset.path === path);

module.exports = async h => {
  const a = h.assert;
  const out = {};
  let gen = 0;
  let guess = 'cisco-ios';
  let tree = SERIAL_TREE;
  const calls = installApi(h, {
    device_tree: async () => ({ ok: true, folders: tree }),
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'COM3（9600bps）', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async g => (g <= 3
      ? { ok: true, running: false, device: 'C1000（シリアル COM3）', destination: 'COM3（9600bps）', choices: [{ id: 'default', name: '偽の LLM' }], rag_cases: [],
          serial: { port: 'COM3', baud: 9600, platform_guess: guess, prompt_name: guess === '' ? '' : 'C1000' } }
      : { ok: false, code: 'not_from_device_list', message: 'AI アシスタントは機器一覧から開いた接続でのみ使用できます' }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'C1000（シリアル COM3）', profile: '偽の LLM' }),
    ai_stop: async () => ({ ok: true }),
    ai_manual: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
  });
  const typeDraft = text => { h.el('ai-ask').value = text; h.fire('ai-ask', 'input'); };
  const connectSerial = async () => {
    h.el('kind').value = 'serial';
    h.el('device').value = 'COM3';
    h.el('baudrate').value = '9600';
    h.fire('connect-form', 'submit');
    await h.settle();
  };
  const startArgs = () => called(calls, 'ai_start').map(call => call.slice(1));
  await h.ready();

  // ---- 「シリアル」フォルダ：右クリックに名前の変更・削除が出ず、引っぱれない。ほかのフォルダは今のまま。下の階の同じ名前は普通のフォルダ
  const serialRow = rowOf(h, 'シリアル');
  a.equal(serialRow.draggable, false);
  serialRow.dispatch('contextmenu', { clientX: 10, clientY: 10 });
  a.equal(h.el('folder-menu').hidden, false);
  a.equal(h.el('folder-menu-rename').hidden, true);
  a.equal(h.el('folder-menu-remove').hidden, true);
  a.equal(h.el('folder-menu-add-device').hidden, false);   // 機器を入れる・下にフォルダを作る・設定を変えるはできる
  a.equal(h.el('folder-menu-add-folder').hidden, false);
  a.equal(h.el('folder-menu-settings').hidden, false);
  a.equal(h.el('folder-rename').disabled, true);   // 隠しボタンの押せる・押せないも合わせる
  a.equal(h.el('folder-remove').disabled, true);
  const dragged = serialRow.dispatch('dragstart', { dataTransfer: { setData() {}, effectAllowed: '' } });
  a.equal(dragged.defaultPrevented2, true);
  rowOf(h, '東京').dispatch('contextmenu', { clientX: 10, clientY: 10 });
  a.equal(h.el('folder-menu-rename').hidden, false);
  a.equal(h.el('folder-menu-remove').hidden, false);
  a.equal(h.el('folder-rename').disabled, false);
  a.equal(rowOf(h, '東京').draggable, true);
  tree = NESTED_TREE;
  h.fire('device-filter', 'input');
  await h.settle();
  rowOf(h, '東京/シリアル').dispatch('contextmenu', { clientX: 10, clientY: 10 });
  a.equal(h.el('folder-menu-rename').hidden, false);   // 下の階は普通のフォルダ
  a.equal(rowOf(h, '東京/シリアル').draggable, true);
  tree = SERIAL_TREE;
  out.serialFolder = true;

  // ---- 初めての起動：「シリアル」フォルダだけ（機器なし）のときは、空のときと同じ案内の文とボタンが、フォルダの上に出る
  tree = [{ name: 'シリアル', path: 'シリアル', command_count: 0, devices: [], children: [] }];
  h.fire('device-filter', 'input');
  await h.settle();
  const kids = h.el('device-tree').children;
  a.equal(kids[0].textContent, '機器が登録されていません。右クリックまたは下のボタンから追加してください。');
  a.deepEqual(kids[1].children.map(c => c.textContent), ['機器を追加', '機器一覧を取り込む…']);
  a.equal(rowOf(h, 'シリアル') !== undefined, true);
  tree = SERIAL_TREE;
  h.fire('device-filter', 'input');
  await h.settle();
  a.equal(h.el('device-tree').children.filter(c => c.tagName === 'BUTTON').length, 0);   // 機器があれば、案内は出ない
  out.firstRun = true;

  // ---- 接続欄からシリアルでつなぐと、AI の欄が使え、機種の選択が出る。推した機種が既定に入る（プロンプトから推定した、という説明つき）
  h.fire('ai-toggle', 'click');
  await h.settle();
  await connectSerial();   // タブ1（gen 1）
  a.equal(h.el('ai-unavailable').hidden, true);
  a.equal(h.el('ai-platform-field').hidden, false);
  a.equal(h.el('ai-platform').value, 'cisco-ios');
  a.match(h.el('ai-platform-note').textContent, /プロンプトから推定しました/);
  typeDraft('C1000 の状態を調べて');
  a.equal(h.el('ai-start').disabled, false);
  out.guessed = true;

  // ---- 人が選び直せる。空にすると、選ぶまで「調査を開始」は押せない
  h.el('ai-platform').value = '';
  h.fire('ai-platform', 'change');
  a.equal(h.el('ai-start').disabled, true);
  a.match(h.el('ai-platform-note').textContent, /機種を選んでください/);
  typeDraft('C1000 の状態を調べて');
  h.fire('ai-start', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_start').length, 0);   // 押しても始まらない
  out.blocked = true;

  // ---- 調査を開始すると、選んだ機種が ai_start の最後の引数に入る
  h.el('ai-platform').value = 'linux';
  h.fire('ai-platform', 'change');
  a.equal(h.el('ai-start').disabled, false);
  a.equal(h.el('ai-platform-note').textContent, '');   // 人が選び直したので、推定の説明は出さない
  h.fire('ai-start', 'click');
  await h.settle();
  a.deepEqual(startArgs()[0], [1, 'C1000 の状態を調べて', 'default', null, false, true, false, 'linux']);
  out.passed = true;
  h.receive({ type: 'ai_started', gen: 1, device: 'C1000', ask: 'x', profile: '偽の LLM', destination: 'COM3', task_id: 'T2', notices: [], warnings: [], targets: [], targets_text: '' });
  await h.settle();
  a.equal(h.el('ai-platform').disabled, true);   // 動いている間は選び直せない
  h.receive({ type: 'ai_finished', gen: 1, outcome: { exit_code: 0, end_kind: 'done', end_text: '', stop_text: '', detail: '', task_id: 'T2', report: null, steps: [], notices: [] }, attention: '', report_text: '' });
  await h.settle();

  // ---- つなぎ直すと、前の選択（Linux）が既定として残る（推した機種が違っても、人の選択が先）
  guess = 'cisco-ios';
  h.el('reconnect').click();
  await h.settle();
  a.equal(h.el('ai-platform').value, 'linux');
  typeDraft('続けて調べて');
  a.equal(h.el('ai-start').disabled, false);
  out.kept = true;

  // ---- 新しいタブ（別のシリアル）：選択はタブごと。推せない（プロンプトが読めない）ときは空のまま、選ぶまで押せない
  h.fire('new-tab', 'click');
  guess = '';
  await connectSerial();   // 新しいタブ（gen 3）
  a.equal(h.el('ai-platform-field').hidden, false);
  a.equal(h.el('ai-platform').value, '');
  typeDraft('別の機器を調べて');
  a.equal(h.el('ai-start').disabled, true);
  a.match(h.el('ai-platform-note').textContent, /機種を選んでください/);
  tabLabels(h)[0].click();
  await h.settle();
  a.equal(h.el('ai-platform').value, 'linux');   // 前のタブの選択は、そのタブに残っている
  out.perTab = true;

  // ---- Telnet は今の案内のまま（機種の選択は出ない）
  h.fire('new-tab', 'click');
  h.el('host').value = '192.0.2.50';
  h.el('port').value = '23';
  h.el('kind').value = 'telnet';
  h.fire('connect-form', 'submit');
  await h.settle();
  a.equal(h.el('ai-unavailable').hidden, false);
  a.match(h.el('ai-unavailable').textContent, /機器一覧から接続した機器で使用できます/);
  a.equal(h.el('ai-platform-field').hidden, true);
  out.telnet = true;
  return out;
};
