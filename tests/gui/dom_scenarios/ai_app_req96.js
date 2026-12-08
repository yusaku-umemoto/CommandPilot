'use strict';
// REQ-96（ADR-0046）：接続していないタブでも AI の欄を使える・アプリの操作の依頼の会話・接続の一覧のカード（承認とは別の種類）の画面の動き
// （dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 確かめること：接続していないタブで入力欄と［送信］が使え、案内の文と送り先（名前と接続先）が送る前から出る・依頼は欄の番号で頼む／行った操作は1行ずつ会話に出て、機器名は文字のまま
// （HTML にならない）／一覧のカード：初めの選び方（Python が決めたとおり）・［すべて選ぶ］・［<N> 台に接続］（0台は押せない）・出てから 1 秒は押せない・人が実際に押したときだけ受ける・
// 押すまで答えを送らない・答えは番号の並びか「やめる」だけ／中止は欄の番号で／空のタブに1台つないでも会話が消えない／調査の文は、つないだタブの入力欄に入る（送信しない）／
// 終わったら欄の番号を捨てる／接続の呼び出しに頼みの印が付く。

const { installApi, called, tabLabels } = require('./common');

const APP_PLACEHOLDER = '「コアスイッチに接続して」のように頼めます。機器の調査は、接続してから頼めます';
const EVIL = '<b>core-sw01</b><img src=x onerror="alert(1)">';

module.exports = async h => {
  const a = h.assert;
  const result = {};
  let gen = 0;
  let nextPane = 49;
  const calls = installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: '192.0.2.2:22', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'core1', destination: 'core1', choices: [{ id: 'default', name: '偽の LLM' }], default_id: 'default' }),
    ai_app_options: async paneId => ({ ok: true, pane: paneId === 0 ? (nextPane += 1) : paneId, choices: [
      { id: 'default', name: '偽の LLM', destination: 'api.example.test' }, { id: 'second', name: '2つ目の LLM', destination: 'second.example.test' }], default_id: 'default', destination: 'api.example.test' }),
    ai_app_start: async () => ({ ok: true, app: true, task_id: 'T1', profile: '偽の LLM' }),
    ai_app_forget: async () => ({ ok: true, forgot: true }),
    ai_answer: async () => ({ ok: true }),
    ai_stop: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_conversations: async () => ({ ok: true, items: [] }),
    device_tree: async () => ({ ok: true, folders: [{ name: '東京', path: '東京', command_count: 0, devices: [{ name: 'core1', kind: 'ssh', host: '192.0.2.2' }], children: [] }] }),
  });
  const ask = h.el('ai-ask');
  const send = h.el('ai-start');
  const askBox = h.el('ai-ask-box');
  const type = text => { ask.value = text; h.fire('ai-ask', 'input'); };
  const boxes = () => askBox.querySelectorAll('input');
  const buttonByText = text => askBox.querySelectorAll('button').find(button => button.textContent.startsWith(text));
  const pick = (id, preselected, extra = {}) => ({
    type: 'ai_ask', gen: 50, id, kind: 'connect_pick', title: '接続する機器を選んでください', note: '候補が複数見つかりました。接続する機器を選んでください',
    items: [{ name: 'core-sw01', folder: '東京/本社', host: '192.0.2.11' }, { name: EVIL, folder: '東京/支社', host: '192.0.2.12' }, { name: 'ap-tokyo-01', folder: '東京/支社', host: '192.0.2.21' }],
    preselected, select_all_label: 'すべて選ぶ', connect_label: '{n} 台に接続', cancel_label: 'やめる', cancel_value: 'cancel', ...extra,
  });

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();

  // ---- 接続していないタブでも、入力欄と［送信］を使える。案内・送り先は送る前から見える。調査に要る道具は出さない
  a.equal(called(calls, 'ai_app_options').length >= 1, true);
  a.equal(called(calls, 'ai_app_options')[0][1], 0);   // 初めは欄の番号を 0 で渡して、番号を振ってもらう
  a.equal(h.el('ai-unavailable').hidden, true);
  a.equal(ask.disabled, false);
  a.equal(ask.getAttribute('placeholder'), APP_PLACEHOLDER);
  a.equal(send.disabled, true);   // 空では送れない
  a.equal(h.el('ai-status-dest').hidden, false);
  a.ok(h.el('ai-status-dest').textContent.includes('偽の LLM') && h.el('ai-status-dest').textContent.includes('api.example.test'));   // 送り先の名前と接続先（送る前から）
  a.equal(h.el('ai-profile-field').hidden, false);   // プロファイルは人が選べる（初めは「今使う設定」）
  a.equal(h.el('ai-profile').value, 'default');
  a.equal(h.el('ai-status-calls').hidden, true);
  a.equal(h.el('ai-rag').hidden, true);
  a.equal(h.el('ai-hop-route').hidden, true);
  a.equal(h.el('ai-stage-field').hidden, true);
  h.el('ai-profile').value = 'second';
  h.fire('ai-profile', 'change');
  await h.settle();
  a.ok(h.el('ai-status-dest').textContent.includes('second.example.test'));   // 選び直すと、送り先も変わる
  h.el('ai-profile').value = 'default';
  h.fire('ai-profile', 'change');
  result.unconnectedUsable = true;

  // ---- 依頼：欄の番号で頼む。受理された文だけが入力欄から消える
  type('コアスイッチに接続して');
  a.equal(send.disabled, false);
  send.click();
  await h.settle();
  const started = called(calls, 'ai_app_start');
  a.equal(started.length, 1);
  a.deepEqual(started[0].slice(1), [50, 'コアスイッチに接続して', 'default']);
  a.equal(ask.value, '');
  a.equal(called(calls, 'ai_start').length, 0);   // 接続していないタブでは、調査の口は呼ばない
  result.asked = true;

  // ---- 依頼が始まる：吹き出し・行った操作が1行ずつ（機器名は文字のまま）
  h.receive({ type: 'ai_app_started', gen: 50, ask: 'コアスイッチに接続して', profile: '偽の LLM', destination: 'api.example.test', task_id: 'T1' });
  h.receive({ type: 'ai_app_line', gen: 50, text: `${EVIL} に接続しました`, level: 'info', op: 'connect' });
  h.receive({ type: 'ai_app_line', gen: 50, text: 'core-sw02：ホストキーの確認待ちです', level: 'warning', op: 'connect' });
  h.receive({ type: 'ai_app_line', gen: 50, text: 'ap-tokyo-01 に接続できませんでした：接続できません', level: 'error', op: 'connect' });
  await h.settle();
  a.equal(h.el('ai-user-bubble').textContent, 'コアスイッチに接続して');
  const lines = h.all('#ai-app-lines p');
  a.equal(lines.length, 3);
  a.ok(lines[0].textContent.includes(EVIL));   // 文字のまま
  a.equal(h.el('ai-app-lines').querySelectorAll('b').length + h.el('ai-app-lines').querySelectorAll('img').length, 0);   // HTML にならない
  a.ok(lines[1].className.includes('cp-ai-app-line--warning') && lines[2].className.includes('cp-ai-app-line--error'));
  a.equal(ask.disabled, true);   // 動いている間は書けない
  a.equal(h.el('ai-stop').disabled, false);   // アプリの操作も、中止できる
  a.equal(h.el('ai-manual').disabled, true);   // 人の番は無い
  result.lines = lines.length;

  // ---- 接続の一覧のカード：初めはどれも選ばない・0台は押せない・出てから 1 秒は押せない
  h.receive(pick('p1', []));
  await h.settle();
  const card = askBox.children[0];
  a.equal(askBox.children.length, 1);
  a.equal(boxes().length, 3);
  a.ok(boxes().every(box => box.checked === false));
  a.ok(askBox.textContent.includes('core-sw01') && askBox.textContent.includes('東京/本社') && askBox.textContent.includes('192.0.2.11'));
  a.ok(askBox.textContent.includes(EVIL));
  a.equal(askBox.querySelectorAll('b').length + askBox.querySelectorAll('img').length, 0);   // 機器名を HTML にしない
  a.equal(buttonByText('0 台に接続').disabled, true);
  a.ok(boxes().every(box => box.disabled === true) && buttonByText('すべて選ぶ').disabled === true && buttonByText('やめる').disabled === true);   // 出てから 1 秒は押せない
  boxes()[0].checked = true;
  boxes()[0].dispatch('change', { trusted: true });   // 1 秒たつまでは、人が動かしても受けない
  a.equal(boxes()[0].checked, false);
  buttonByText('すべて選ぶ').humanClick();
  a.ok(boxes().every(box => box.checked === false));
  h.advance(999);
  a.ok(boxes().every(box => box.disabled === true));
  h.advance(1);
  a.ok(boxes().every(box => box.disabled === false) && buttonByText('すべて選ぶ').disabled === false);
  a.equal(buttonByText('0 台に接続').disabled, true);   // 0台のときは押せない
  a.ok(boxes().every(box => box.focused !== true) && askBox.querySelectorAll('button').every(button => button.focused !== true));   // 自分では入力の位置を動かさない
  result.pickInitial = true;

  // ---- 作られたイベントでは動かない・人が実際に動かしたときだけ・押すまで答えを送らない
  boxes()[1].checked = true;
  boxes()[1].dispatch('change');   // 作られたイベント：元に戻る
  a.equal(boxes()[1].checked, false);
  buttonByText('すべて選ぶ').click();   // 作られたクリック：効かない
  a.ok(boxes().every(box => box.checked === false));
  boxes()[0].checked = true;
  boxes()[0].dispatch('change', { trusted: true });
  a.equal(buttonByText('1 台に接続').disabled, false);
  buttonByText('すべて選ぶ').humanClick();
  a.ok(boxes().every(box => box.checked === true));
  a.ok(buttonByText('3 台に接続') !== undefined);
  buttonByText('3 台に接続').click();   // 作られたクリック：答えを送らない
  await h.settle();
  a.equal(called(calls, 'ai_answer').length, 0);
  a.ok(askBox.children[0] === card);   // 描き直しても、同じカードで、選んだものが残る
  h.receive({ type: 'ai_app_line', gen: 50, text: '別の行', level: 'info', op: 'connect' });
  await h.settle();
  a.ok(askBox.children[0] === card && boxes().every(box => box.checked === true));
  boxes()[1].checked = false;
  boxes()[1].dispatch('change', { trusted: true });
  a.ok(buttonByText('2 台に接続') !== undefined);
  buttonByText('2 台に接続').humanClick();
  await h.settle();
  const answers = called(calls, 'ai_answer');
  a.equal(answers.length, 1);
  a.equal(JSON.stringify(answers[0].slice(1)), JSON.stringify([50, 'p1', [{ device: 1 }, { device: 3 }], null]));   // 欄の番号・問いの ID・選んだ番号の並び。照合値は付けない
  result.pickAnswer = JSON.parse(JSON.stringify(answers[0][3]));

  // ---- 問いが閉じたら消える。初めから選んでおく一覧（複数を頼まれたとき）
  h.receive({ type: 'ai_ask_close', gen: 50, id: 'p1', reason: 'answered' });
  await h.settle();
  a.equal(askBox.children.length, 0);
  h.receive(pick('p2', [0, 1, 2], { note: '複数の機器を頼まれたので、接続する機器を選んでください' }));
  await h.settle();
  a.ok(boxes().every(box => box.checked === true));
  a.ok(buttonByText('3 台に接続') !== undefined);
  h.advance(1000);
  buttonByText('やめる').humanClick();
  await h.settle();
  a.deepEqual(called(calls, 'ai_answer')[1].slice(1), [50, 'p2', 'cancel', null]);   // 「やめる」は文字 cancel だけ
  result.cancel = true;

  // ---- 中止は、欄の番号で
  h.fire('ai-stop', 'click');
  await h.settle();
  a.deepEqual(called(calls, 'ai_stop')[0].slice(1), [50]);

  // ---- 終わる：書けるようになる・欄の番号を捨てる・次の依頼では前の依頼が会話の上に積まれる（レポートのボタンは無い）
  h.receive({ type: 'ai_ask_close', gen: 50, id: 'p2', reason: 'stop' });
  h.receive({ type: 'ai_app_finished', gen: 50, stopped: true, task_id: 'T1' });
  await h.settle();
  a.equal(ask.disabled, false);
  a.equal(h.el('ai-stop').disabled, true);
  a.deepEqual(called(calls, 'ai_app_forget')[0].slice(1), [50]);
  h.receive({ type: 'ai_app_started', gen: 50, ask: '二つ目の依頼', profile: '偽の LLM', destination: 'api.example.test', task_id: 'T2' });
  await h.settle();
  const turns = h.all('#ai-turns .cp-ai-turn');
  a.equal(turns.length, 0);   // 欄の番号を捨てたので、この古い番号の知らせは受けない（新しい依頼は、新しい番号で始まる）
  result.forgot = true;

  // ---- 空のタブに1台つなぐ：頼みの印が付き、会話が消えない。つなぎ終わった後の知らせも欄の番号で届く
  type('core1 につないで');
  send.click();
  await h.settle();
  a.equal(called(calls, 'ai_app_start').length, 2);
  const pane = called(calls, 'ai_app_start')[1][1];
  h.receive({ type: 'ai_app_started', gen: pane, ask: 'core1 につないで', profile: '偽の LLM', destination: 'api.example.test', task_id: 'T3' });
  h.receive({ type: 'ai_app_do', id: 'req1', op: 'connect', name: 'core1', origin: pane });
  await h.settle();
  const connects = called(calls, 'connect');
  a.equal(connects.length, 1);
  a.equal(connects[0][1].device_name, 'core1');
  a.equal(connects[0][1].app_request, 'req1');   // 頼みの印
  a.ok(connects[0][1].ai_request === undefined);
  a.equal(tabLabels(h).length, 1);   // 今のタブが空だったので、そのタブでつないだ
  a.equal(h.el('ai-user-bubble').textContent, 'core1 につないで');   // 会話を消さずに引き継いだ
  h.receive({ type: 'ai_app_line', gen: pane, text: 'core1 に接続しました', level: 'info', op: 'connect' });
  h.receive({ type: 'ai_app_draft', gen: gen, text: 'ログの残り容量を調べてください' });
  await h.settle();
  a.equal(h.all('#ai-app-lines p').length, 1);
  a.equal(called(calls, 'ai_start').length, 0);   // 調査の文は入力欄に入れるだけ。送信は人が押す
  h.receive({ type: 'ai_app_finished', gen: pane, stopped: false, task_id: 'T3' });
  await h.settle();
  a.equal(ask.value, 'ログの残り容量を調べてください');
  a.equal(called(calls, 'ai_start').length, 0);
  a.equal(ask.disabled, false);
  a.deepEqual(called(calls, 'ai_app_forget').at(-1).slice(1), [pane]);
  result.connected = true;

  // ---- ほかの操作：機器一覧の絞り込み（今の関数）。タブの切り替え
  h.receive({ type: 'ai_app_do', id: '', op: 'filter_devices', query: 'core', origin: gen });
  await h.settle();
  a.equal(h.el('device-filter').value, 'core');
  a.ok(called(calls, 'device_tree').some(call => call[1] === 'core'));
  h.fire('new-tab', 'click');
  await h.settle();
  a.equal(tabLabels(h).length, 2);
  h.receive({ type: 'ai_app_do', id: '', op: 'switch_tab', gen, origin: gen });
  await h.settle();
  a.equal(tabLabels(h)[0].attrs['aria-selected'], 'true');
  result.operations = true;

  // ---- 接続していない新しいタブも、同じ扱い（欄の番号は別に振られる）。タブを閉じたら番号を捨てる
  tabLabels(h)[1].click();
  await h.settle();
  a.equal(ask.getAttribute('placeholder'), APP_PLACEHOLDER);
  a.equal(ask.disabled, false);
  const zeros = called(calls, 'ai_app_options').filter(call => call[1] === 0).length;
  a.ok(zeros >= 2);   // タブごとに、欄の番号を振ってもらう
  result.second = zeros;
  return result;
};
