'use strict';
// REQ-77・REQ-86：AI の欄のレポートと進捗の画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// 進捗（会話の欄の1手順1行）と詳しいレポート（別の窓）が別で、終わると進捗が畳まれる・人が開け閉めしたら、それに従う・表が見出しつきで条件の数だけの行・
// 「手順N」を押すと進捗が開いてその行へ移る・結果の印に調子の class と文字がある・LLM の文の HTML や崩れた書き方が文字のまま出て要素は作られない・
// コードの囲みのコピーで、コマンドだけが写る・各手順のコマンドも等幅の囲みでコピーできる。

const { installApi } = require('./common');

const STEP = (number, command, extra = {}) => ({
  type: 'ai_progress', gen: 1, section: 'progress', number, phase: 'investigate', phase_text: '調査', command, category: 'read', category_label: '読み取り',
  marks: [], opaque: false, llm_judgment: '', sent: 'sent', sent_text: '送った', result: 'done', result_text: '想定どおり', reason: '',
  log_file: 'a.log', log_chars: number, withheld: false, standing: '', badge: { text: 'OK', tone: 'ok' }, ...extra
});

const ROW = (id, item, status, status_text, tone, value, steps) => ({
  id, item, status, status_text, tone, value, steps, steps_text: steps.map(n => `手順${n}`).join(', ') || '－'
});

const HEADS = { conclusion: '結論', table: '確かめた項目', unknowns: '未解明の点', next: '推奨する次の対応', hops: '乗り込みの記録', detail: '詳しい根拠' };

const LAYOUT = {
  note: '', intro: '', heads: HEADS, is_change: false, commands: [],
  conclusion: [
    'web01 の IP は **192.0.2.11** です。',
    '',
    '- 設定は `ip -brief addr` で確認',
    '- 2 つ目の項目',
    '',
    '1. 番号つき',
    '',
    '### 小見出し',
    '| 名前 | 値 |',
    '| --- | --- |',
    '| eth0 | 192.0.2.11 |',
    '',
    '```',
    'ip -brief addr',
    '```',
  ].join('\n'),
  columns: ['項目', '結果', '分かった値', '根拠'],
  rows: [
    ROW('C1', 'IP アドレスがわかっている', 'met', '達成', 'ok', '192.0.2.11/24', [5]),
    ROW('C2', 'ディスクの空きがわかっている', 'not_met', '未達成', 'ng', '', [5, 6]),
    ROW('C3', '原因がわかっている', 'unverified', '未確認', 'warn', '', []),
  ],
  unknowns: ['<img src=x onerror=alert(1)>', '**閉じていない太字', '```\n閉じていない囲み', '[リンク](http://192.0.2.1/) と ![画像](http://192.0.2.1/a.png)'],
  next_steps: ['ログを見る\n```\ntail -n 50 /var/log/syslog\n```', '<script>alert(1)</script>'],
  hops: [],
  evidence: [{ fact_id: 'F1', command: 'systemctl list-unit-files --no-pager cron* crond* ; ls -l /etc/cron.d', statement: 'cron は enabled', steps: [5], steps_text: '手順5' }],
  criteria: [
    { id: 'C1', text: 'IP アドレスがわかっている（全文）', status: 'met', status_text: '達成', tone: 'ok' },
    { id: 'C2', text: 'ディスクの空きがわかっている（全文）', status: 'not_met', status_text: '未達成', tone: 'ng' },
    { id: 'C3', text: '原因がわかっている（全文）', status: 'unverified', status_text: '未確認', tone: 'warn' },
  ],
};

const FINISHED = layout => ({
  type: 'ai_finished', gen: 1, attention: '', report_text: '【依頼】\n機器：sw1\n【レポート】\n終了状態：レポートを作成しました（終了コード 0）\n【結論】\nweb01',
  outcome: {
    exit_code: 0, end_kind: 'completed', end_text: 'レポートを作成しました', end_badge: { text: '正常', tone: 'ok' }, stop_text: '', detail: '', task_id: 'T1', notices: [], steps: [],
    report: { layout, conclusion: 'web01', made_by: 'llm', stopped_by_limit: false, intro: '', task_id: 'T1' },
  },
});

module.exports = async h => {
  const a = h.assert;
  const calls = installApi(h, {
    connect: async () => ({ ok: true, generation: 1, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: 'T1', log_state: 'recording' }),
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    ai_stop: async () => ({ ok: true }),
    ai_manual: async () => ({ ok: true }),
    ai_unfinished: async () => ({ ok: true, items: [] }),
    ai_report_export: async () => ({ ok: true, saved: true, file: 'T1.txt' }),
  });
  const written = [];
  h.navigator.clipboard.writeText = async text => { written.push(text); };
  const progress = h.el('ai-progress');
  const answer = h.el('ai-answer');   // 答えの吹き出し（数行）。詳しいレポートは窓（ai-report-dialog）で開く
  const dialog = h.el('ai-report-dialog');
  const body = h.el('ai-report-body');
  const result = {};
  const withClass = (root, name) => root.querySelectorAll(`.${name}`);
  const buttonsOf = (root, name) => root.querySelectorAll('button').filter(button => button.className.includes(name));

  await h.ready();
  h.fire('ai-toggle', 'click');
  await h.settle();
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  h.el('ai-ask').value = 'web01 の IP アドレスを調べて';
  h.fire('ai-ask', 'input');
  h.fire('ai-start', 'click');
  await h.settle();
  h.receive({ type: 'ai_started', gen: 1, device: 'sw1', ask: '依頼', profile: '偽の LLM', destination: 'sw1（192.0.2.1:22）', task_id: 'T1', notices: [], warnings: [] });
  for (let number = 1; number <= 6; number += 1) h.receive(STEP(number, number === 5 ? 'systemctl list-unit-files --no-pager cron* crond*' : `cmd${number}`));
  h.receive({ type: 'ai_progress', gen: 1, section: 'progress', kind: 'rag', state: 'searched', count: 1, text: '案件資料を検索しました' });   // 手ではない知らせ（手の数に入らない）
  await h.settle();

  // ---- 進行中：進捗は開いていて、見出しに手の数が出る。レポートはまだ無い
  a.equal(progress.hidden, false);
  a.equal(progress.open, true);
  a.equal(h.el('ai-progress-summary').textContent, '進捗（6 ステップ）');
  a.equal(answer.hidden, true);
  // 各手順は1行：「手順N」・コマンド（長ければ末尾を省き、全文は指したときに出す。押すとコピー）・結果の印（調子の class と文字）・小さな「端末へ」のリンク
  const rows = h.all('#ai-steps li').filter(li => li.getAttribute('data-step') !== null);
  a.equal(rows.length, 6);
  a.ok(rows[4].textContent.includes('手順5'));
  const badge = withClass(rows[4], 'cp-ai-badge')[0];
  a.ok(badge.className.includes('cp-ai-badge--ok') && badge.textContent === 'OK');
  const commandButton = withClass(rows[4], 'cp-ai-step-command')[0];
  a.equal(commandButton.tagName, 'BUTTON');
  a.ok(commandButton.getAttribute('title').includes('systemctl list-unit-files --no-pager cron* crond*'));   // 全文は指したときに出す
  const jump = withClass(rows[4], 'cp-ai-step-jump')[0];
  a.equal(jump.textContent, '端末へ');
  a.equal(jump.getAttribute('title'), '端末の該当箇所へ移動');
  commandButton.click();
  await h.settle();
  a.deepEqual(written, ['systemctl list-unit-files --no-pager cron* crond*']);   // コピーで写るのは、コマンドだけ（押して送る口は無い）
  a.equal(h.all('#ai-steps li').length, 7);
  result.running = { open: progress.open, summary: h.el('ai-progress-summary').textContent };

  // ---- 終わり：進捗は畳まれ、答え（数行）が会話の欄の進捗の下に出る。詳しいレポートは窓で開く
  h.receive(FINISHED(LAYOUT));
  await h.settle();
  a.equal(answer.hidden, false);
  a.equal(progress.open, false);
  a.equal(dialog.open, false);   // 答えだけでは窓は開かない
  a.ok(!progress.contains(answer) && !answer.contains(progress));
  const order = h.el('ai-chat').children.map(child => child.id);
  a.ok(order.indexOf('ai-progress') < order.indexOf('ai-answer'));   // 依頼 → 進み具合 → 答え の並び
  a.ok(progress.className.includes('cp-ai-box--progress'));
  result.finished = { progressOpen: progress.open, answerAfterProgress: order.indexOf('ai-progress') < order.indexOf('ai-answer') };
  h.fire('ai-report-open', 'click');
  await h.settle();
  a.equal(dialog.open, true);

  // ---- 終了状態の印と結論・表・未解明・次の対応・詳しい根拠の順
  const end = withClass(body, 'cp-ai-end')[0];
  a.ok(end.textContent.includes('正常') && end.textContent.includes('終了状態：レポートを作成しました（終了コード 0）'));
  a.ok(withClass(end, 'cp-ai-badge--ok').length === 1);
  const heads = withClass(body, 'cp-ai-report-head').map(el => el.textContent);
  a.deepEqual(heads, ['結論', '確かめた項目', '未解明の点', '推奨する次の対応']);
  const kids = body.children;
  const at = text => kids.findIndex(el => el.textContent === text);
  a.ok(at('結論') < at('確かめた項目') && at('確かめた項目') < at('未解明の点') && at('未解明の点') < at('推奨する次の対応'));
  a.ok(kids.findIndex(el => el.className.includes('cp-ai-detail')) > at('推奨する次の対応'));
  const detail = withClass(body, 'cp-ai-detail')[0];
  a.equal(detail.tagName, 'DETAILS');
  a.equal(detail.open, true);   // 詳しいレポートの窓では、根拠は最初から開いている
  a.ok(detail.textContent.includes('systemctl list-unit-files --no-pager cron* crond* ; ls -l /etc/cron.d') && detail.textContent.includes('ディスクの空きがわかっている（全文）'));
  result.order = heads;

  // ---- 表：見出しつきで、条件の数だけの行。結果の印に調子の class と文字。値は等幅。根拠は「手順N」のボタン
  const table = body.querySelectorAll('table').find(el => el.className.includes('cp-ai-table') && el.querySelectorAll('thead th').length === 4 && el.parentNode === body);
  a.ok(table !== undefined);
  a.deepEqual(table.querySelectorAll('thead th').map(el => el.textContent), ['項目', '結果', '分かった値', '根拠']);
  const dataRows = table.querySelectorAll('tbody tr');
  a.equal(dataRows.length, 3);
  const statusBadges = dataRows.map(row => withClass(row, 'cp-ai-badge')[0]);
  a.deepEqual(statusBadges.map(el => el.textContent), ['達成', '未達成', '未確認']);   // 色だけに頼らず、文字も出す
  a.ok(statusBadges[0].className.includes('cp-ai-badge--ok') && statusBadges[1].className.includes('cp-ai-badge--ng') && statusBadges[2].className.includes('cp-ai-badge--warn'));
  a.equal(withClass(dataRows[0], 'cp-ai-value-code')[0].textContent, '192.0.2.11/24');
  a.equal(withClass(dataRows[0], 'cp-ai-value-code')[0].tagName, 'CODE');
  a.deepEqual(buttonsOf(dataRows[1], 'cp-ai-step-link').map(el => el.textContent), ['手順5', '手順6']);
  a.equal(buttonsOf(dataRows[2], 'cp-ai-step-link').length, 0);
  a.ok(!table.textContent.includes('cron* crond*'));   // コマンドの全文は表に繰り返さない
  result.table = { heads: 4, rows: dataRows.length };

  // ---- 「手順5」を押すと、窓の中の「進捗（全部の行）」の、その手順の行へ移る
  buttonsOf(dataRows[0], 'cp-ai-step-link')[0].click();
  await h.settle();
  const target = h.all('#ai-report-steps li').find(li => li.getAttribute('data-step') === '5');
  a.ok(target.className.includes('cp-ai-step--focus'));
  a.ok(target.scrolledIntoView !== undefined);
  a.equal(h.all('#ai-report-steps li').filter(li => li.className.includes('cp-ai-step--focus')).length, 1);
  a.ok(h.all('#ai-report-steps li').length >= 6);   // 窓には全部の行（説明つき）がある
  a.ok(target.textContent.includes('読み取り'));   // 分類・理由などの説明は、窓の行に出る
  result.jumped = { dialogOpen: dialog.open, focused: true };

  // ---- 人が開け閉めしたら、それに従う（描き直しても、そのまま）
  progress.open = false;
  h.fire('ai-progress', 'toggle');
  h.receive({ type: 'ai_progress', gen: 1, section: 'state', stage: 'semi_auto', stage_label: '半自動', unit: '1手ごと', must_off: [], profile: '偽の LLM', destination: 'sw1', calls: 1, rounds: 1, max_rounds: 15, cost_yen: 0, unpriced_calls: 0, cost_text: '0 円' });
  await h.settle();
  a.equal(progress.open, false);
  progress.open = true;
  h.fire('ai-progress', 'toggle');
  h.receive({ type: 'ai_progress', gen: 1, section: 'state', stage: 'semi_auto', stage_label: '半自動', unit: '1手ごと', must_off: [], profile: '偽の LLM', destination: 'sw1', calls: 2, rounds: 1, max_rounds: 15, cost_yen: 0, unpriced_calls: 0, cost_text: '0 円' });
  await h.settle();
  a.equal(progress.open, true);
  result.humanToggle = true;

  // ---- LLM の文：限られた書き方だけが部品になる。HTML・リンク・画像・崩れた書き方は、文字のまま出て要素は作られない
  const conclusion = body.children.find(el => el.className.includes('cp-ai-rich'));
  a.equal(withClass(conclusion, 'cp-ai-rich-list').length, 2);   // 箇条書きと番号つき
  a.equal(conclusion.querySelectorAll('ul li').length, 2);
  a.equal(conclusion.querySelectorAll('ol li').length, 1);
  a.equal(conclusion.querySelectorAll('strong')[0].textContent, '192.0.2.11');
  a.equal(withClass(conclusion, 'cp-ai-inline-code')[0].textContent, 'ip -brief addr');
  a.equal(conclusion.querySelectorAll('h4')[0].textContent, '小見出し');
  a.equal(conclusion.querySelectorAll('table thead th').length, 2);
  a.equal(conclusion.querySelectorAll('table tbody tr').length, 1);
  a.equal(withClass(conclusion, 'cp-ai-code-text')[0].textContent, 'ip -brief addr');
  const unsafe = body.textContent;
  a.ok(unsafe.includes('<img src=x onerror=alert(1)>') && unsafe.includes('<script>alert(1)</script>'));   // 文字として出る
  a.equal(body.querySelectorAll('script').length, 0);
  a.equal(body.querySelectorAll('img').length, 0);
  a.equal(body.querySelectorAll('a').length, 0);   // リンクは押せない文字
  a.ok(unsafe.includes('[リンク](http://192.0.2.1/)') && unsafe.includes('![画像](http://192.0.2.1/a.png)'));
  a.ok(unsafe.includes('**閉じていない太字'));   // 閉じていない太字は、そのまま文字
  a.equal(withClass(body, 'cp-ai-rich-raw').length, 1);   // 閉じていないコードの囲みは、そのまま文字
  a.ok(withClass(body, 'cp-ai-rich-raw')[0].textContent.includes('```') && withClass(body, 'cp-ai-rich-raw')[0].textContent.includes('閉じていない囲み'));
  result.safe = true;

  // ---- 次の対応のコマンドは、コードの囲み。［コピー］で、コマンドだけが写る
  const nextBox = body.querySelectorAll('.cp-ai-code').find(box => box.textContent.includes('tail -n 50 /var/log/syslog'));
  a.equal(withClass(nextBox, 'cp-ai-code-text')[0].textContent, 'tail -n 50 /var/log/syslog');
  const copy = buttonsOf(nextBox, 'cp-ai-code-copy')[0];
  a.equal(copy.getAttribute('aria-label'), 'コードをコピー');
  written.length = 0;
  copy.click();
  await h.settle();
  a.deepEqual(written, ['tail -n 50 /var/log/syslog']);
  result.copied = written.length;

  // ---- 調子の名前が決まった4つ以外のときは、目立たない印にする
  const odd = JSON.parse(JSON.stringify(LAYOUT));
  odd.rows[0].tone = 'bogus" onclick="x';
  h.receive(FINISHED(odd));
  await h.settle();
  const oddBadge = withClass(body.children.find(el => el.tagName === 'TABLE').querySelectorAll('tbody tr')[0], 'cp-ai-badge')[0];
  a.ok(oddBadge.className.includes('cp-ai-badge--muted') && !oddBadge.className.includes('bogus'));
  result.oddTone = true;

  // ---- 乗り込みの記録は、あるときだけ。詳しい根拠を人が開けたら、描き直しても開いたまま
  a.equal(body.children.filter(el => el.textContent === '乗り込みの記録').length, 0);
  const hopped = JSON.parse(JSON.stringify(LAYOUT));
  hopped.hops = ['機器 web02 に乗り込みました（元：sw1）。元の機器に戻りました'];
  h.receive(FINISHED(hopped));
  await h.settle();
  a.equal(body.children.filter(el => el.textContent === '乗り込みの記録').length, 1);
  const again = withClass(body, 'cp-ai-detail')[0];
  again.open = true;
  again.dispatch('toggle');
  h.receive({ type: 'ai_progress', gen: 1, section: 'state', stage: 'semi_auto', stage_label: '半自動', unit: '1手ごと', must_off: [], profile: '偽の LLM', destination: 'sw1', calls: 3, rounds: 1, max_rounds: 15, cost_yen: 0, unpriced_calls: 0, cost_text: '0 円' });
  await h.settle();
  a.equal(withClass(body, 'cp-ai-detail')[0].open, true);
  result.hops = true;

  // ---- コピー・保存のボタンは、今までどおり Python が作った文字を使う（色は含まない）
  h.fire('ai-report-copy', 'click');
  await h.settle();
  a.ok(written[written.length - 1].startsWith('【依頼】'));
  a.equal(called(calls, 'ai_report_export').length, 0);
  h.fire('ai-report-export', 'click');
  await h.settle();
  a.equal(called(calls, 'ai_report_export').length, 1);
  result.exported = true;
  return result;
};

function called(calls, name) { return calls.filter(call => call[0] === name); }
