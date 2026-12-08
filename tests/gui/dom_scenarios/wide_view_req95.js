'use strict';
// REQ-95 件43：端末を広く表示するボタン。上の帯と機器一覧を隠し、戻すと機器一覧の開け閉め・幅・選んでいる機器が前のとおり。
// 承認・警告の帯・AI の欄（右端の「AI」のつまみと承認待ちの印）は残る。Esc では戻らず、Esc は端末に届く。設定には保存しない。値はすべて架空。

const { DISPLAY, EXTRA, installApi, called } = require('./common');

module.exports = async h => {
  const a = h.assert;
  let gen = 0;
  const extra = { ...EXTRA, devices_pane_width: 300 };
  const approval = id => ({
    type: 'ai_ask', gen, id, kind: 'approval', title: '承認が要ります', device: 'sw1', hostname: 'sw1.example', stage_label: '半自動', unit: '1手ごと', unit_note: '',
    commands: ['systemctl restart nginx'], send_texts: ['systemctl restart nginx; printf end'], reply_to: null, reply: null,
    lines: [{ label: '設定を変える', marks: ['再起動'], opaque: false, danger_words: [], llm_judgment: '', reasons: ['一覧に当たった'] }],
    heavy_read: false, need_reasons: ['設定を変えるため'], must_off: ['危険'], batch: false, binding_hash: 'h1',
    choices: [{ value: 'approve', label: '承認する（OK）' }, { value: 'decline', label: '断る' }],
  });
  const calls = installApi(h, {
    app_info: async () => ({ ok: true, display: DISPLAY, comfort_extra: extra, can_connect: true, manual_edit_count: 1, audit_problem: '', detection_error: '' }),
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '必ず承認オフ：危険', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    ai_answer: async () => ({ ok: true }),
    ai_stop: async () => ({ ok: true }),
    settings_view: async () => ({ ok: true, display: DISPLAY, comfort_extra: extra, stages: [], audit_problem: '', detection_error: '', manual_edits: [],
      safety: [{ setting: 'safety.host_key_auto_accept', value: false, file: false, saved: false }, { setting: 'safety.approval_stage', value: 'manual', file: 'manual', saved: 'manual' }] }),
  });
  const visible = el => { for (let node = el; node; node = node.parentNode) if (node.hidden) return false; return true; };
  const top = h.all('header.cp-top')[0];
  const pane = h.el('devices-pane');
  const splitter = h.el('devices-splitter');
  const toggle = h.el('wide-toggle');
  const device = name => h.all('#device-tree .cp-device').find(e => e.dataset.name === name);
  const snapshot = () => ({
    paneHidden: pane.hidden, width: pane.style.width, splitterHidden: splitter.hidden, openHidden: h.el('devices-open').hidden,
    expanded: h.el('devices-toggle').getAttribute('aria-expanded'),
    selected: h.all('#device-tree .cp-device').filter(e => e.getAttribute('aria-selected') === 'true').map(e => e.dataset.name),
    connectText: h.el('device-connect').textContent,
  });
  const resizes = () => called(calls, 'resize').length;
  const saves = () => called(calls, 'comfort_extra_save').length + called(calls, 'comfort_save').length;

  await h.ready();
  const out = {};

  // ---- 初めはふつうの表示（設定には保存しないので、起動のたびにこうなる）。ボタンはタブの列の右端（ログの所の後ろ）にあり、上の帯の外
  a.equal(toggle.getAttribute('aria-pressed'), 'false');
  a.equal(toggle.getAttribute('aria-label'), '端末を広く表示');
  a.equal(toggle.getAttribute('title'), '端末を広く表示');
  a.equal(toggle.textContent, '');   // アイコンだけ（表示される説明は title）
  a.equal(h.all('.cp-wide-toggle .cp-wide-icon').length, 1);
  a.equal(top.contains(toggle), false);
  a.equal(h.all('.cp-tabrow')[0].contains(toggle), true);
  const tabrow = h.all('.cp-tabrow')[0];
  a.equal(tabrow.children[tabrow.children.length - 1], toggle);   // 右端
  a.equal(visible(top), true);
  a.equal(visible(pane), true);
  a.equal(pane.style.width, '300px');
  device('sw1').click();
  a.equal(h.el('device-connect').textContent, 'sw1 に接続');
  const normal = snapshot();
  h.same(normal.selected, ['sw1']);
  a.equal(normal.paneHidden, false);

  // ---- 広く表示：上の帯と機器一覧（境目・「機器一覧を開く」も）が隠れる。残る物は残る
  a.equal(h.el('band').hidden, false);   // 設定ファイルの帯（［設定を開く］つき）
  a.equal(h.el('band-settings').hidden, false);
  toggle.click();
  await h.settle();
  a.equal(toggle.getAttribute('aria-pressed'), 'true');
  a.equal(toggle.getAttribute('aria-label'), '端末を広く表示');   // 読み上げの名前は替えない（押した印 aria-pressed と二重に聞こえないように）
  a.equal(toggle.getAttribute('title'), '元に戻す');
  a.equal(visible(top), false);
  a.equal(visible(pane), false);
  a.equal(visible(splitter), false);
  a.equal(visible(h.el('devices-open')), false);
  for (const id of ['connect-form', 'open-log-folder', 'settings-open', 'ai-toggle']) a.equal(visible(h.el(id)), false, id);
  for (const id of ['tabs', 'new-tab', 'wide-toggle', 'band', 'workspace', 'terminal']) a.equal(visible(h.el(id)), true, id);
  a.equal(visible(h.el('ai-edge')), true);
  a.equal(saves(), 0);   // 設定には保存しない
  out.hidden = true;

  // 帯の［設定を開く］は、上の帯を出さずに今までどおり開く
  h.fire('band-settings', 'click');
  await h.settle();
  a.equal(h.el('settings-dialog').open, true);
  a.equal(visible(top), false);
  h.fire('settings-close', 'click');
  if (h.el('settings-unsaved-dialog').open) h.fire('settings-unsaved-discard', 'click');
  a.equal(h.el('settings-dialog').open, false);

  // ---- Esc では戻らない。Esc は端末に届く（端末のキーの処理は Esc を止めず、止める印も付けない）
  const term = h.Terminal.all[h.Terminal.all.length - 1];
  for (const target of [h.document, h.el('terminal')]) {
    const event = target.dispatch('keydown', { key: 'Escape', code: 'Escape', keyCode: 27 });
    a.equal(event.defaultPrevented2, false);
    a.equal(event.stopped, false);
  }
  a.equal(term.keyHandler({ type: 'keydown', key: 'Escape', keyCode: 27, preventDefault() { throw new Error('Esc を止めた'); } }), true);   // xterm にそのまま渡す
  a.equal(toggle.getAttribute('aria-pressed'), 'true');
  a.equal(visible(top), false);

  // ---- 戻す：機器一覧の開け閉め・幅・選んでいる機器が、前のとおり
  toggle.click();
  await h.settle();
  a.equal(toggle.getAttribute('aria-pressed'), 'false');
  a.equal(toggle.getAttribute('aria-label'), '端末を広く表示');
  a.equal(toggle.getAttribute('title'), '端末を広く表示');
  a.equal(visible(top), true);
  h.same(snapshot(), normal);
  out.restored = true;

  // ---- 機器一覧を閉じていた場合：戻しても閉じたまま（［機器一覧を開く］が出る）。開け直したら元の幅
  h.fire('devices-toggle', 'click');
  const closed = snapshot();
  a.equal(closed.paneHidden, true);
  a.equal(closed.openHidden, false);
  toggle.click();
  await h.settle();
  a.equal(visible(h.el('devices-open')), false);
  toggle.click();
  await h.settle();
  h.same(snapshot(), closed);
  h.fire('devices-open', 'click');
  h.same(snapshot(), normal);

  // ---- 窓が狭いとき（AI の欄を開いている）：機器一覧は自動でたたまれる。利用者が開け直した状態も、広く表示を挟んで変わらない（REQ-94 件10 と矛盾しない）
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(h.el('ai-pane').hidden, false);
  let workspaceWidth = 1180;
  h.el('workspace').constructor.prototype.__defineGetter__('clientWidth', () => workspaceWidth);
  workspaceWidth = 600;
  h.window.dispatch('resize');
  const autoFolded = snapshot();
  a.equal(autoFolded.paneHidden, true);   // 自動でたたんだ
  a.equal(autoFolded.openHidden, false);
  toggle.click();   // 狭い窓で広く表示 → 戻す：自動のたたみのまま
  await h.settle();
  a.equal(visible(pane), false);
  a.equal(visible(h.el('devices-open')), false);
  toggle.click();
  await h.settle();
  h.same(snapshot(), autoFolded);
  h.fire('devices-open', 'click');   // 利用者が開け直した（forced）
  const forced = snapshot();
  a.equal(forced.paneHidden, false);
  toggle.click();
  await h.settle();
  a.equal(visible(pane), false);
  h.window.dispatch('resize');   // 広く表示している間に窓の大きさが変わっても、機器一覧は隠れたまま
  a.equal(visible(pane), false);
  toggle.click();
  await h.settle();
  h.same(snapshot(), forced);   // 開け直した状態を忘れていない
  workspaceWidth = 1180;   // 窓を広げる：開け直しは要らなくなる
  h.window.dispatch('resize');
  await h.settle();
  a.equal(snapshot().paneHidden, false);
  out.narrow = true;

  // ---- 広く表示している間も、AI の欄・右端の「AI」のつまみ・承認待ちの印・タブの印・承認の帯が見える
  h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
  await h.settle();
  a.equal(gen, 1);
  h.el('ai-ask').value = '調べて';
  h.fire('ai-ask', 'input');
  h.fire('ai-start', 'click');
  await h.settle();
  h.receive({ type: 'ai_started', gen, device: 'sw1', ask: '依頼', profile: '偽の LLM', destination: 'sw1（192.0.2.1:22）', task_id: 'T1', notices: [], warnings: [] });
  h.receive(approval('q1'));
  await h.settle();
  const askBox = h.el('ai-ask-box');
  a.ok(askBox.textContent.includes('承認が要ります'));
  const beforeWide = resizes();
  toggle.click();   // 広く表示（AI の欄は開いたまま）
  await h.settle();
  a.ok(resizes() > beforeWide);   // 端末の行と桁を、今の仕組み（fit）で合わせ直した（接続中の端末へ知らせる）
  const aiWidth = h.el('ai-pane').style.width;
  a.equal(visible(top), false);
  a.equal(visible(h.el('ai-pane')), true);
  a.ok(visible(askBox) && askBox.querySelectorAll('button').length === 2);   // 承認の問いが見えて、押せる
  a.equal(h.el('lowered-banner').hidden, false);   // 必ず承認オフの帯
  a.ok(h.el('lowered-banner').textContent.includes('必ず承認オフ：危険'));
  a.equal(visible(h.el('lowered-banner')), true);
  h.fire('ai-close', 'click');   // AI の欄を閉じる（上の帯の AI のボタンは無いので、右端のつまみで開く）
  await h.settle();
  a.equal(visible(h.el('ai-pane')), false);
  a.equal(visible(h.el('ai-toggle')), false);
  a.equal(visible(h.el('ai-edge')), true);
  a.equal(top.contains(h.el('ai-edge')), false);
  a.equal(h.el('ai-edge-mark').hidden, false);   // 承認待ちの印
  a.equal(visible(h.el('ai-edge-mark')), true);
  a.ok(h.el('ai-edge').className.includes('cp-ai-edge--attention'));
  a.ok(h.el('tabs').children.some(item => item.className.includes('cp-tab--ai-attention')));   // タブの印
  a.equal(visible(h.el('tabs')), true);
  h.fire('ai-edge', 'click');   // つまみで開ける
  await h.settle();
  a.equal(visible(h.el('ai-pane')), true);
  a.equal(h.el('ai-pane').style.width, aiWidth);
  a.equal(visible(top), false);   // 開いても、上の帯は出ない
  const beforeBack = resizes();
  toggle.click();   // 戻す
  await h.settle();
  a.ok(resizes() > beforeBack);   // 戻したときも合わせ直す
  a.equal(visible(top), true);
  a.equal(h.el('ai-pane').hidden, false);
  out.ai = true;

  // 送信の口：Esc などでは戻らず、設定への保存の口は一度も呼ばれていない
  a.equal(saves(), 0);
  out.noSave = true;
  return out;
};
