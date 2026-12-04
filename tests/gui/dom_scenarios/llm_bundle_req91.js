'use strict';
// 設定の窓の「AI」タブの［書き出す…］［取り込む…］（REQ-91）の画面の動き（dom_harness.js が動かす。窓は開かない。値はすべて架空）。
// ボタンが一覧の近くにある／取り込みの確認の一覧に名前・形式・モデル・接続先が出る・http:// の印が出る／
// <b> を含む名前が文字として出て、要素は作られない（HTML として解釈しない）／既定のボタンは［やめる］／
// ［やめる］で答えの口に cancel が返る／［取り込む］の結果の文が出て、一覧が出し直される／画面からパスは渡さない。

const { DISPLAY, EXTRA, installApi, called } = require('./common');
const { viewOf, OTHER } = require('./ai_profiles');

const SAFETY = [
  { setting: 'safety.approval_stage', label: '承認の段階', value: 'semi_auto', file: 'semi_auto', saved: 'semi_auto', pending: false },
  { setting: 'safety.host_key_auto_accept', label: 'ホスト鍵の自動許可', value: false, file: false, saved: false, pending: false },
];
const STAGES = [{ value: 'semi_auto', label: '半自動', description: '' }];
const THIRD = '4'.repeat(32);
const pair = (value, label) => ({ value, label });

const importConfirm = (rows, foot) => ({
  kind: 'import_confirm', token: 'tok-import', title: 'プロファイルを取り込む', body: `次の ${rows.length} 件を足します（API キーなし）`,
  choices: [pair('import', '取り込む'), pair('cancel', 'やめる')], focus: 'cancel', rows, foot,
});
const exportConfirm = () => ({
  kind: 'export_confirm', token: 'tok-export', title: 'プロファイルを書き出す', body: '2 件のプロファイルを書き出します。API キーは入りません',
  choices: [pair('export', '書き出す…'), pair('cancel', 'やめる')], focus: 'export',
});

const ROWS = [
  { name: '<b>強調</b> & <script>x</script>', format: 'OpenAI 互換', model: 'm-1', destination: 'https://llm.example.invalid/v1', warning: null },
  { name: '開発用', format: 'OpenAI 互換', model: 'dev', destination: 'http://192.0.2.20:8000/v1', warning: 'http:// の接続先です。通信は暗号化されません' },
  { name: 'a⟨U+000A⟩b', format: 'Codex CLI', model: 'c', destination: '手元の CLI', warning: null },
];
const FOOT = ['接続先に心当たりがあるときだけ取り込んでください。入れた API キーと機器の出力が、この接続先に送られます', 'DriftPilot の指示文 2 件は取り込みません'];

module.exports = async h => {
  const a = h.assert;
  let nextImport = { ok: true, confirm: importConfirm(ROWS, FOOT) };
  let nextExport = { ok: true, confirm: exportConfirm() };
  let nextAnswer = { ok: true };
  const afterImport = () => {
    const view = viewOf(THIRD);
    view.profiles = [...view.profiles, { id: THIRD, name: '新規1', format_label: 'OpenAI 互換', in_use: false, has_key: false, selected: true, line: '', title: '   新規1', detail: 'OpenAI 互換 · キー未設定' }];
    view.editor = { ...view.editor, id: THIRD, name: '新規1' };
    return view;
  };
  const calls = installApi(h, {
    settings_view: async () => ({ ok: true, safety: SAFETY, stages: STAGES, config_file: '/s/config.toml', manual_edits: [], audit_problem: '', detection_error: '', display: DISPLAY, comfort_extra: EXTRA }),
    llm_profiles_view: async () => ({ ok: true, view: viewOf('default') }),
    llm_profiles_import: async () => nextImport,
    llm_profiles_export: async () => nextExport,
    llm_profile_answer: async () => nextAnswer,
  });
  await h.ready();
  const result = {};
  const dialog = () => h.el('llm-confirm-dialog');
  const button = value => h.el('llm-confirm-buttons').children.find(b => b.dataset.value === value);
  const descendants = el => el.children.flatMap(c => [c, ...descendants(c)]);

  h.fire('settings-open', 'click');
  await h.settle();
  h.fire('settings-tab-ai', 'click');
  await h.settle();

  // ---- ボタンは一覧の近く（一覧と同じ左の列）にあり、書き出す・取り込む の順
  const side = h.el('llm-list-wrap').parentNode;
  a.equal(h.el('llm-export').closest('.cp-llm-side'), side);
  a.equal(h.el('llm-import').closest('.cp-llm-side'), side);
  a.equal(h.el('llm-export').textContent, '書き出す…');
  a.equal(h.el('llm-import').textContent, '取り込む…');
  a.equal(h.el('llm-add').parentNode.parentNode, h.el('llm-export').parentNode.parentNode);
  result.buttons = true;

  // ---- 取り込みの確認：一覧に名前・形式・モデル・接続先。http:// の印。既定のボタンは［やめる］
  h.el('llm-import').click();
  await h.settle();
  a.equal(dialog().open, true);
  a.equal(h.el('llm-confirm-title').textContent, 'プロファイルを取り込む');
  a.equal(h.el('llm-confirm-body').textContent, '次の 3 件を足します（API キーなし）');
  const items = h.el('llm-confirm-rows').children;
  a.equal(h.el('llm-confirm-rows').hidden, false);
  a.equal(items.length, 3);
  a.ok(items[0].textContent.includes('形式：OpenAI 互換') && items[0].textContent.includes('モデル：m-1'));
  a.ok(items[0].textContent.includes('接続先：https://llm.example.invalid/v1'));
  a.ok(items[1].textContent.includes('接続先：http://192.0.2.20:8000/v1'));
  const warnings = descendants(h.el('llm-confirm-rows')).filter(el => el._class.includes('cp-lowering-warning'));
  a.equal(warnings.length, 1);   // 印は http:// の1件だけ
  a.equal(warnings[0].textContent, 'http:// の接続先です。通信は暗号化されません');
  a.ok(items[2].textContent.includes('接続先：手元の CLI'));
  a.equal(h.el('llm-confirm-foot').hidden, false);
  a.ok(h.el('llm-confirm-foot').textContent.includes('接続先に心当たりがあるときだけ取り込んでください。入れた API キーと機器の出力が、この接続先に送られます'));
  a.ok(h.el('llm-confirm-foot').textContent.includes('DriftPilot の指示文 2 件は取り込みません'));
  a.deepEqual(h.el('llm-confirm-buttons').children.map(b => b.textContent), ['取り込む', 'やめる']);
  a.ok(button('cancel').focused === true && !button('import').focused);   // 最初のフォーカスは［やめる］
  a.ok(button('cancel')._class.includes('pilot-button--primary') && button('import')._class.includes('pilot-button--secondary'));
  result.list = true;

  // ---- <b> を含む名前は文字として出て、要素は作られない
  a.ok(items[0].textContent.includes('<b>強調</b> & <script>x</script>'));
  const tags = descendants(h.el('llm-confirm-rows')).map(el => el.tagName);
  a.ok(!tags.includes('B') && !tags.includes('SCRIPT'));
  a.deepEqual([...new Set(tags)].sort(), ['LI', 'SPAN']);
  a.ok(items[2].textContent.includes('a⟨U+000A⟩b'));   // 制御の文字は、見える形で来たとおりに出す
  result.text = true;

  // ---- ［やめる］：答えの口に cancel が返る（パスは渡さない）。何も足さず、一覧はそのまま
  nextAnswer = { ok: true };
  button('cancel').click();
  await h.settle();
  a.equal(dialog().open, false);
  const answered = called(calls, 'llm_profile_answer');
  a.equal(answered.length, 1);
  a.equal(answered[0][1], 'tok-import');
  a.equal(answered[0][2], 'cancel');
  a.equal(h.all('#llm-profile-rows tr').length, 2);
  a.deepEqual(called(calls, 'llm_profiles_import')[0].length, 3);   // 口の名前・現在の ID・入力欄の値だけ（場所は渡さない）
  result.cancel = true;

  // ---- Esc も［やめる］
  h.el('llm-import').click();
  await h.settle();
  dialog().dispatch('cancel');
  await h.settle();
  a.equal(called(calls, 'llm_profile_answer').at(-1)[2], 'cancel');
  a.equal(dialog().open, false);
  result.escape = true;

  // ---- ［取り込む］：結果の文が出て、一覧が出し直される（足した1件目が選ばれる）
  h.el('llm-import').click();
  await h.settle();
  nextAnswer = { ok: true, message: '3 件を取り込みました。API キー（CLI の形式は CLI の場所）を入れると使えます', message_ok: true, view: afterImport() };
  button('import').click();
  await h.settle();
  a.equal(called(calls, 'llm_profile_answer').at(-1)[2], 'import');
  a.equal(h.el('llm-message').textContent, '3 件を取り込みました。API キー（CLI の形式は CLI の場所）を入れると使えます');
  const rows = h.all('#llm-profile-rows tr');
  a.equal(rows.length, 3);
  a.equal(rows[2].getAttribute('aria-selected'), 'true');
  a.equal(h.el('llm-name').value, '新規1');
  result.done = true;

  // ---- 確認が変わっていたとき（確かめた後の変更）：断りの文が出る
  nextAnswer = { ok: true, message: '確認した後にファイルか今のプロファイルが変わったので、取り込んでいません。もう一度［取り込む…］を押してください', message_ok: false };
  h.el('llm-import').click();
  await h.settle();
  button('import').click();
  await h.settle();
  a.ok(h.el('llm-message').textContent.includes('取り込んでいません'));
  result.changed = true;

  // ---- 取り込めないファイル：確認は出さず、理由の文だけ
  nextImport = { ok: true, message: 'in.json: JSON として読めません', message_ok: false };
  h.el('llm-import').click();
  await h.settle();
  a.equal(dialog().open, false);
  a.equal(h.el('llm-message').textContent, 'in.json: JSON として読めません');
  result.refused = true;

  // ---- 書き出し：件数と「API キーは入りません」の確認 → ［書き出す…］。一覧の無い確認では、一覧と注意書きを隠す
  nextExport = { ok: true, confirm: exportConfirm() };
  nextAnswer = { ok: true, message: '2 件を書き出しました（API キーは入っていません）', message_ok: true };
  h.el('llm-export').click();
  await h.settle();
  a.equal(dialog().open, true);
  a.ok(h.el('llm-confirm-body').textContent.includes('API キーは入りません'));
  a.equal(h.el('llm-confirm-rows').hidden, true);
  a.equal(h.el('llm-confirm-foot').hidden, true);
  a.deepEqual(h.el('llm-confirm-buttons').children.map(b => b.textContent), ['書き出す…', 'やめる']);
  a.ok(button('export').focused === true);
  button('export').click();
  await h.settle();
  a.equal(called(calls, 'llm_profile_answer').at(-1)[2], 'export');
  a.equal(h.el('llm-message').textContent, '2 件を書き出しました（API キーは入っていません）');
  a.deepEqual(called(calls, 'llm_profiles_export')[0].length, 3);
  result.export = true;

  // ---- 書き出しの［やめる］
  h.el('llm-export').click();
  await h.settle();
  button('cancel').click();
  await h.settle();
  a.equal(called(calls, 'llm_profile_answer').at(-1)[2], 'cancel');
  a.equal(dialog().open, false);
  result.exportCancel = true;

  // ---- 保存していない「上限」の変更があるとき：［書き出す…］は先に聞く（［取り込む…］と同じ）。［キャンセル］なら口を呼ばない
  const exportCalls = () => called(calls, 'llm_profiles_export').length;
  const importCalls = () => called(calls, 'llm_profiles_import').length;
  const guard = () => h.el('llm-confirm-body').textContent.includes('上限、または「機密情報を送付可能な LLM」に保存していない変更があります');
  h.el('llm-limits-value').value = '999';
  const exportBefore = exportCalls();
  h.el('llm-export').click();
  await h.settle();
  a.equal(dialog().open, true);
  a.ok(guard());
  a.equal(exportCalls(), exportBefore);   // 聞いている間は呼ばない
  button('no').click();   // ［キャンセル］
  await h.settle();
  a.equal(dialog().open, false);
  a.equal(exportCalls(), exportBefore);
  a.equal(h.el('llm-limits-value').value, '999');   // 打ちかけは残る
  h.el('llm-export').click();
  await h.settle();
  a.ok(guard());
  button('yes').click();   // ［捨てて続ける］
  await h.settle();
  a.equal(exportCalls(), exportBefore + 1);
  a.equal(dialog().open, true);   // 続けて、書き出しの確認が出る
  a.equal(h.el('llm-confirm-title').textContent, 'プロファイルを書き出す');
  button('cancel').click();
  await h.settle();
  // ［取り込む…］も同じ（呼ばれる回数だけ確かめる）
  const importBefore = importCalls();
  h.el('llm-import').click();
  await h.settle();
  a.ok(guard());
  button('no').click();
  await h.settle();
  a.equal(importCalls(), importBefore);
  result.exportGuard = true;

  // ---- プロファイルのファイルが読めないとき：2つのボタンは押せない
  const broken = viewOf('default');
  broken.error = 'llm-profiles.json: JSON として読めません';
  broken.profiles = [];
  broken.editor = null;
  broken.key = null;
  nextAnswer = { ok: true, view: broken };
  h.el('llm-limits-value').value = '';   // 保存した値に戻す（もう聞かれない）
  nextImport = { ok: true, confirm: importConfirm(ROWS, FOOT) };
  h.el('llm-import').click();
  await h.settle();
  button('import').click();
  await h.settle();
  a.equal(h.el('llm-export').disabled, true);
  a.equal(h.el('llm-import').disabled, true);
  result.disabledWhenBroken = true;
  return result;
};
