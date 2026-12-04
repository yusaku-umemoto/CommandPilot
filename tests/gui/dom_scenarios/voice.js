'use strict';
// AI の欄の音声入力（REQ-59）の画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// ボタンの出し入れ・ready まで押せない・カーソルの位置に足す・送らない（ai_start を呼ばない）・Esc で取り消す・端末の中では近道も Esc も効かない・
// 押している間だけの形・直した文字で置き換える（入力欄を書き換えていたら置き換えない）・「補正前に戻す」・AI の作業が動いている間は押せない・落ちたとき。

const { installApi, called } = require('./common');

const VIEW = { ok: true, seq: 1, state: 'starting', available: true, ready: false, gen: null, reason: '', message: '', button_mode: 'toggle', llm_correct: false };

module.exports = async h => {
  const a = h.assert;
  let gen = 0;
  let seq = 1;
  let mode = 'toggle';
  let stopNotice = '';
  const view = (state, extra = {}) => { seq += 1; return { ...VIEW, seq, state, ready: state === 'idle', button_mode: mode, ...extra }; };
  let openView = { ...VIEW };
  const calls = installApi(h, {
    connect: async () => { gen += 1; return { ok: true, generation: gen, label: 'sw1', raw_log: 'a.log', events_log: 'a.events.jsonl', lowered: '', title: `T${gen}`, log_state: 'recording' }; },
    ai_options: async () => ({ ok: true, running: false, device: 'sw1', destination: 'sw1（192.0.2.1:22）', choices: [{ id: 'default', name: '偽の LLM' }] }),
    ai_start: async () => ({ ok: true, task_id: 'T1', device: 'sw1', profile: '偽の LLM' }),
    voice_open: async () => openView,
    voice_start: async g => view('recording', { gen: g }),
    voice_stop: async (g, profileId) => ({ ...view('transcribing', { gen: g }), correcting: stopNotice === '', notice: stopNotice }),
    voice_cancel: async () => ({ ok: true, cancelled: true }),
    voice_view: async () => ({ ...view('idle'), settings: { voice_enabled: true, voice_llm_correct: true, voice_button_mode: 'hold', voice_partspilot_cli: '/opt/x/partspilot-cli' },
      found: { path: '/opt/x/partspilot-cli', how: 'settings', how_label: '設定の場所', version: '1.2.3', component_version: '0.1.0', voice_serve: true }, usable: true, checked: true, status: '',
      engine_note: 'エンジンとマイクは PartsPilot の窓で選びます' }),
    voice_settings_save: async values => ({ ...view('initial', { available: false }), settings: values, found: null, usable: false, checked: false, status: '' }),
  });
  const button = h.el('ai-voice');
  const field = h.el('ai-ask');
  const status = h.el('ai-voice-status');
  const text = () => h.el('ai-voice-text').textContent;
  const typeDraft = value => { field.value = value; h.fire('ai-ask', 'input'); };
  const keydown = (target, init) => target.dispatch('keydown', init);
  const shortcut = { key: ' ', code: 'Space', ctrlKey: true, shiftKey: true };
  const connectDevice = async () => {
    h.all('.cp-device').find(el => el.dataset.name === 'sw1').dispatch('dblclick');
    await h.settle();
  };
  const result = {};

  await h.ready();
  await connectDevice();   // gen 1（機器一覧から開いた接続）
  a.equal(gen, 1);

  // ---- 使えない環境（PartsPilot が無い・音声入力が入っていない）：ボタンも状態の行も出ない。AI の欄は今までどおり
  openView = { ...VIEW, state: 'unavailable', available: false, reason: 'no_voice' };
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(called(calls, 'voice_open').length, 1);   // AI の欄を開いたとき
  a.equal(button.hidden, true);
  a.equal(status.hidden, true);
  typeDraft('仮の依頼');
  a.equal(h.el('ai-start').disabled, false);
  typeDraft('');
  a.equal(h.el('ai-start').disabled, true);
  result.unavailable = { hidden: button.hidden };
  h.fire('ai-close', 'click');

  // ---- 使える環境：準備中（ready の前）はボタンを出すが押せない
  openView = { ...VIEW };
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(called(calls, 'voice_open').length, 2);
  a.equal(button.hidden, false);
  a.equal(button.disabled, true);
  a.equal(text(), '音声入力を準備中です');
  button.click();
  await h.settle();
  a.equal(called(calls, 'voice_start').length, 0);   // 押せない
  a.equal(h.el('ai-voice').closest('.pilot-chat-input') !== null, true);   // 入力欄の枠の中（REQ-86）
  a.ok(h.el('ai-ask').parentNode.contains(button));
  result.starting = { hidden: button.hidden, disabled: button.disabled, text: text() };

  // ---- ready：押せる
  h.receive({ type: 'voice_state', ...view('idle') });
  await h.settle();
  a.equal(button.disabled, false);
  a.equal(status.hidden, true);
  result.idle = { disabled: button.disabled };

  // ---- 古い知らせ（通し番号が小さい）は捨てる
  h.receive({ type: 'voice_state', ...VIEW, seq: 1, state: 'crashed', message: '古い知らせ' });
  await h.settle();
  a.equal(button.disabled, false);

  // ---- 録音：カーソルの位置を覚え、録音中は赤い印・音量・経過の秒を出す
  typeDraft('abcdef');
  field.selectionStart = 3;
  button.click();
  await h.settle();
  a.deepEqual(called(calls, 'voice_start').map(call => call[1]), [1]);
  a.equal(text(), '録音中');
  a.equal(h.el('ai-voice-dot').hidden, false);
  a.equal(h.el('ai-voice-meter').hidden, false);
  a.equal(button.classList.contains('cp-ai-voice--recording'), true);
  a.equal(button.getAttribute('aria-pressed'), 'true');
  a.equal(h.el('ai-voice-seconds').textContent, '0 秒');
  h.receive({ type: 'voice_level', gen: 1, rms: 0.2 });
  a.equal(h.el('ai-voice-meter-bar').style.width, '60%');
  h.advance(3200);
  await h.settle();
  a.equal(h.el('ai-voice-seconds').textContent, '3 秒');
  result.recording = { text: text(), seconds: h.el('ai-voice-seconds').textContent, bar: h.el('ai-voice-meter-bar').style.width };
  a.equal(h.el('ai-start').disabled, true);   // 録音の途中は、始められない（文字が入る前に依頼が出ないように）

  // ---- 止める：文字にしている。録音中の表示は消える
  button.click();
  await h.settle();
  a.deepEqual(called(calls, 'voice_stop')[0].slice(1), [1, 'default']);   // 主のプロファイルも渡す
  a.equal(text(), '文字起こし中');
  a.equal(h.el('ai-voice-dot').hidden, true);
  a.equal(button.disabled, true);

  // ---- 文字は、録音を始めたときのカーソルの位置に足すだけ。送らない（依頼は始まらない）
  h.receive({ type: 'voice_text', gen: 1, id: 'v1', text: 'XYZ', correcting: false });
  h.receive({ type: 'voice_state', ...view('idle') });
  await h.settle();
  a.equal(field.value, 'abcXYZdef');
  a.equal(h.el('ai-ask').value, 'abcXYZdef');
  a.equal(called(calls, 'ai_start').length, 0);   // 送らない
  a.equal(called(calls, 'send_input').length, 0);
  a.equal(button.disabled, false);
  result.inserted = field.value;

  // ---- 部品の文字は、入力欄の値にだけ入る（コマンドとして動かさない）
  field.selectionStart = field.value.length;
  button.click();
  await h.settle();
  h.receive({ type: 'voice_text', gen: 1, id: 'v2', text: ' ; reboot <b>x</b>', correcting: false });
  h.receive({ type: 'voice_state', ...view('idle') });
  await h.settle();
  a.equal(field.value, 'abcXYZdef ; reboot <b>x</b>');
  a.equal(called(calls, 'ai_start').length, 0);
  a.equal(h.all('#ai-pane b').length, 0);   // 文字は textContent と値だけ。要素にならない

  // ---- 直す：LLM で直した文字で置き換える。変わっていれば「補正前に戻す」を出す
  typeDraft('頭 ');
  field.selectionStart = 2;
  button.click();
  await h.settle();
  button.click();
  await h.settle();
  h.receive({ type: 'voice_text', gen: 1, id: 'v3', text: 'ショイント', correcting: true });
  h.receive({ type: 'voice_state', ...view('correcting', { gen: 1 }) });
  await h.settle();
  a.equal(field.value, '頭 ショイント');   // 直す前に、まず入れる
  a.equal(text(), 'LLM で補正中');
  h.receive({ type: 'voice_corrected', gen: 1, id: 'v3', text: 'show int', before: 'ショイント', changed: true, rejected: null });
  h.receive({ type: 'voice_state', ...view('idle') });
  await h.settle();
  a.equal(field.value, '頭 show int');
  a.equal(h.el('ai-voice-undo').hidden, false);
  a.equal(status.hidden, false);
  result.corrected = { value: field.value, undo: !h.el('ai-voice-undo').hidden };
  h.fire('ai-voice-undo', 'click');
  await h.settle();
  a.equal(field.value, '頭 ショイント');   // 補正前に戻す
  a.equal(h.el('ai-voice-undo').hidden, true);
  result.undone = field.value;

  // ---- 利用者が先に入力欄を書き換えていたら、置き換えない
  typeDraft('');
  field.selectionStart = 0;
  button.click();
  await h.settle();
  button.click();
  await h.settle();
  h.receive({ type: 'voice_text', gen: 1, id: 'v4', text: 'ショイント', correcting: true });
  h.receive({ type: 'voice_state', ...view('correcting', { gen: 1 }) });
  await h.settle();
  typeDraft('ショイント と書き足した');
  h.receive({ type: 'voice_corrected', gen: 1, id: 'v4', text: 'show int', before: 'ショイント', changed: true, rejected: null });
  h.receive({ type: 'voice_state', ...view('idle') });
  await h.settle();
  a.equal(field.value, 'ショイント と書き足した');   // 置き換えない
  a.equal(h.el('ai-voice-undo').hidden, true);
  a.ok(text().includes('入力欄が編集されたため'));
  result.edited = { value: field.value, text: text() };

  // ---- 「補正前に戻す」の前に書き換えたら、戻さない
  typeDraft('');
  field.selectionStart = 0;
  button.click();
  await h.settle();
  button.click();
  await h.settle();
  h.receive({ type: 'voice_text', gen: 1, id: 'v5', text: 'ABC', correcting: true });
  h.receive({ type: 'voice_corrected', gen: 1, id: 'v5', text: 'abc', before: 'ABC', changed: true, rejected: null });
  h.receive({ type: 'voice_state', ...view('idle') });
  await h.settle();
  a.equal(field.value, 'abc');
  typeDraft('abc を直接書き換えた');
  typeDraft('x');
  h.fire('ai-voice-undo', 'click');
  await h.settle();
  a.equal(field.value, 'x');   // 元の文字の場所が変わっているので、戻さない
  a.ok(text().includes('戻せません'));

  // ---- 失敗の案内と、直さなかった理由
  typeDraft('');
  button.click();
  await h.settle();
  h.receive({ type: 'voice_failed', gen: 1, code: 'microphone_silent', message: 'システム設定 → プライバシーとセキュリティ → マイクで、CommandPilot を許可してください' });
  h.receive({ type: 'voice_state', ...view('idle') });
  await h.settle();
  a.ok(text().includes('マイクで、CommandPilot を許可'));
  a.equal(h.el('ai-voice-status').className.includes('cp-ai-voice-status--error'), true);
  stopNotice = 'このフォルダは LLM を使えないので直していません';
  button.click();
  await h.settle();
  button.click();
  await h.settle();
  a.equal(text(), '文字起こし中');   // 文字になるまでは、状態を出す
  h.receive({ type: 'voice_text', gen: 1, id: 'v6', text: 'ABC', correcting: false });
  h.receive({ type: 'voice_state', ...view('idle') });
  await h.settle();
  a.equal(text(), 'このフォルダは LLM を使えないので直していません');   // 直さなかった理由は、文字が入ったあとに出る
  stopNotice = '';

  // ---- Esc で取り消す。端末の中のキーでは何もしない
  button.click();
  await h.settle();
  const terminalInner = h.document.createElement('textarea');
  h.el('terminal').appendChild(terminalInner);
  keydown(terminalInner, { key: 'Escape' });
  await h.settle();
  a.equal(called(calls, 'voice_cancel').length, 0);   // 端末にフォーカスがあるときは効かせない
  keydown(h.el('ai-ask'), { key: 'Escape' });
  await h.settle();
  a.deepEqual(called(calls, 'voice_cancel').map(call => call[1]), [1]);
  h.receive({ type: 'voice_state', ...view('idle') });
  await h.settle();
  a.equal(text(), '取り消しました');
  result.cancel = { calls: called(calls, 'voice_cancel').length };

  // ---- 近道：Ctrl＋Shift＋Space（端末の中では効かない）
  const before = called(calls, 'voice_start').length;
  keydown(terminalInner, shortcut);
  await h.settle();
  a.equal(called(calls, 'voice_start').length, before);   // 端末の中では、何もしない（端末へのキーも横取りしない）
  const refused = keydown(terminalInner, shortcut);
  a.equal(refused.defaultPrevented2, false);
  keydown(h.el('ai-ask'), { key: ' ', code: 'Space', ctrlKey: true, shiftKey: false });
  keydown(h.el('ai-ask'), { key: ' ', code: 'Space', ctrlKey: false, shiftKey: true });
  keydown(h.el('ai-ask'), { key: ' ', code: 'Space', ctrlKey: true, shiftKey: true, altKey: true });
  await h.settle();
  a.equal(called(calls, 'voice_start').length, before);   // 違う組み合わせでは動かない
  const pressed = keydown(h.el('ai-ask'), shortcut);
  await h.settle();
  a.equal(called(calls, 'voice_start').length, before + 1);
  a.equal(pressed.defaultPrevented2, true);
  keydown(h.el('ai-ask'), { ...shortcut, repeat: true });   // 押しっぱなしの繰り返しは数えない
  await h.settle();
  a.equal(called(calls, 'voice_start').length, before + 1);
  keydown(h.el('ai-ask'), shortcut);   // もう一度で止める
  await h.settle();
  a.equal(called(calls, 'voice_stop').length >= 1, true);
  h.receive({ type: 'voice_state', ...view('idle') });
  await h.settle();
  result.shortcut = { starts: called(calls, 'voice_start').length - before };

  // ---- 60 秒の上限で部品が自分で止めた：stop を押さなくても、赤い印と秒が消え、待ちへ戻り、次の録音を始められる
  typeDraft('');
  field.selectionStart = 0;
  button.click();
  await h.settle();
  a.equal(h.el('ai-voice-dot').hidden, false);
  a.equal(button.classList.contains('cp-ai-voice--recording'), true);
  h.receive({ type: 'voice_text', gen: 1, id: 'v7', text: '長い文字', limit: true, correcting: false });
  h.receive({ type: 'voice_notice', gen: 1, message: '録音が上限の60秒に来たので、自動で止めました' });
  h.receive({ type: 'voice_state', ...view('idle') });
  await h.settle();
  a.equal(field.value, '長い文字');
  a.equal(h.el('ai-voice-dot').hidden, true);
  a.equal(h.el('ai-voice-meter').hidden, true);
  a.equal(h.el('ai-voice-seconds').textContent, '');
  a.equal(button.classList.contains('cp-ai-voice--recording'), false);
  a.equal(button.disabled, false);
  a.ok(text().includes('上限の60秒'));
  const limitStarts = called(calls, 'voice_start').length;
  button.click();
  await h.settle();
  a.equal(called(calls, 'voice_start').length, limitStarts + 1);   // 次の録音を始められる
  h.receive({ type: 'voice_state', ...view('idle') });
  await h.settle();
  result.limit = { dot: h.el('ai-voice-dot').hidden, seconds: h.el('ai-voice-seconds').textContent };

  // ---- AI の作業が動いている間は、ボタンも押せない
  h.receive({ type: 'ai_started', gen: 1, device: 'sw1', ask: '依頼', profile: '偽の LLM', destination: 'sw1', task_id: 'T9', notices: [], warnings: [] });
  await h.settle();
  a.equal(h.el('ai-ask').disabled, true);
  a.equal(button.disabled, true);
  const blocked = called(calls, 'voice_start').length;
  keydown(h.el('ai-ask'), shortcut);
  await h.settle();
  a.equal(called(calls, 'voice_start').length, blocked);
  h.receive({ type: 'ai_finished', gen: 1, outcome: { exit_code: 0, end_kind: 'done', end_text: '完了', stop_text: '', detail: '', task_id: 'T9', report: null, steps: [], notices: [] }, attention: '', report_text: '' });
  await h.settle();
  a.equal(button.disabled, false);
  result.aiRunning = { blocked: true };

  // ---- 押している間だけ：押して録音、離して止める。クリックでは動かない
  mode = 'hold';
  h.receive({ type: 'voice_state', ...view('idle') });
  await h.settle();
  const starts = called(calls, 'voice_start').length;
  button.click();
  await h.settle();
  a.equal(called(calls, 'voice_start').length, starts);
  button.dispatch('pointerdown', { button: 0 });
  await h.settle();
  a.equal(called(calls, 'voice_start').length, starts + 1);
  a.equal(text(), '録音中');
  const stops = called(calls, 'voice_stop').length;
  button.dispatch('pointerup', {});
  await h.settle();
  a.equal(called(calls, 'voice_stop').length, stops + 1);
  h.receive({ type: 'voice_state', ...view('idle') });
  await h.settle();
  // 近道も、押している間だけ（キーを離したら止める）
  const keyStarts = called(calls, 'voice_start').length;
  keydown(h.el('ai-ask'), shortcut);
  await h.settle();
  a.equal(called(calls, 'voice_start').length, keyStarts + 1);
  const keyStops = called(calls, 'voice_stop').length;
  h.el('ai-ask').dispatch('keyup', { key: ' ', code: 'Space' });
  await h.settle();
  a.equal(called(calls, 'voice_stop').length, keyStops + 1);
  h.receive({ type: 'voice_state', ...view('idle') });
  result.hold = { mode: 'hold' };

  // ---- 落ちた：ボタンは出したまま押せない。理由を出す
  mode = 'toggle';
  h.receive({ type: 'voice_state', ...view('crashed', { message: '音声入力が止まりました（PartsPilot の音声入力が終了しました）' }) });
  await h.settle();
  a.equal(button.hidden, false);
  a.equal(button.disabled, true);
  a.ok(text().includes('音声入力が止まりました'));
  a.equal(h.el('ai-voice-status').className.includes('cp-ai-voice-status--error'), true);
  result.crashed = { disabled: button.disabled };

  // ---- 設定の窓の「音声入力」タブ（REQ-81 件20：AI タブから移した）：音声入力の欄（保存した値・今使えるか・見つけた場所・部品の版）と保存（下の［保存］）
  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-voice', 'click');
  await h.settle();
  a.equal(h.el('voice-enabled').closest('[data-settings-panel]').dataset.settingsPanel, 'voice');
  a.equal(h.el('settings-panel-ai').textContent.includes('音声入力'), false);   // AI タブには、もう無い
  a.equal(h.el('voice-enabled').checked, true);
  a.equal(h.el('voice-llm-correct').checked, true);
  a.equal(h.el('voice-button-mode').value, 'hold');
  a.equal(h.el('voice-cli').value, '/opt/x/partspilot-cli');
  const line = h.el('voice-status').textContent;
  a.ok(line.includes('音声入力は使えます') && line.includes('設定の場所') && line.includes('/opt/x/partspilot-cli') && line.includes('1.2.3') && line.includes('0.1.0'));
  a.equal(h.el('voice-engine-note').textContent, 'エンジンとマイクは PartsPilot の窓で選びます');
  h.el('voice-enabled').checked = false;
  h.el('voice-llm-correct').checked = false;
  h.el('voice-button-mode').value = 'toggle';
  h.el('voice-cli').value = '  ';
  h.fire('settings-save-all', 'click');
  await h.settle();
  h.same(called(calls, 'voice_settings_save')[0][1], { voice_enabled: false, voice_llm_correct: false, voice_button_mode: 'toggle', voice_partspilot_cli: '' });
  a.ok(h.el('voice-message').textContent.includes('保存しました'));
  result.settings = { line, saved: called(calls, 'voice_settings_save')[0][1] };
  return result;
};
