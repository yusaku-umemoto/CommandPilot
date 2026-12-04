'use strict';
// 設定の覚え方（REQ-33）：②の起動の窓（選ぶまで閉じられない・合言葉は送ったら空・誤りの理由・前回のファイルが無いときの警告と「新しく作る」）・
// 帯（書き戻していない・書き戻し先が無い）・「保存」のタブの覚え方の欄と切り替えの窓（①から：消すか残すか・②：書き出しと同じ欄）・
// ②③から①へ戻す確認の窓・②を閉じるときの知らせ。値はすべて架空。

const { installApi, called, DISPLAY, EXTRA } = require('./common');

const VIEW = { ok: true, display: DISPLAY, comfort_extra: EXTRA,
  stages: [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' }, { value: 'auto', label: '自動', description: '' }],
  safety: [{ setting: 'safety.approval_stage', label: '承認の段階', value: 'semi_auto', file: 'semi_auto', saved: 'semi_auto', pending: false },
    { setting: 'safety.host_key_auto_accept', label: 'ホスト鍵の自動許可', value: false, file: false, saved: false, pending: false }],
  manual_edits: [], audit_problem: '', detection_error: '', config_file: '/s/config.toml' };

const state = (over = {}) => ({ mode: 'file', state: 'ready', needs_choice: false, needs_target: false, unsaved: false, error: '', warning: '',
  file: '/f/last.cpconf', last_file: '/f/last.cpconf', audit_problem: '', in_memory: true, hint: '', password_advice: '自分だけで使うファイルは、パスワードも入れると楽です。', ...over });

const PLAN_FILE = { before: 'persistent', after: 'file', needs_file: true, asks_removal: true, restores: false,
  inventory: { devices: 3 }, inventory_lines: ['機器 3 台・フォルダ 4', '資格情報 2 件', '保管庫の機器のパスワード 3 件'],
  confirm: '手元の設定を②のモードへ移します。', advice: '消す前に、書き出しておくことをおすすめします（消すと、元には戻せません）。',
  password_advice: '自分だけで使うファイルは、パスワードも入れて暗号化すると、起動のたびに入れ直さずに済みます。' };

const CONFIRM = { ok: true, applied: false, confirm: true, token: 'rst-1', restore_token: 'rst-1', title: '手元へ戻す確認', intro: '手元へ戻します。',
  apply_text: '戻す', items: [{ label: 'フォルダ 東京：必ず承認「危険」', before_text: '親を引き継ぐ', after_text: '必ず承認しない（オフ）' }],
  lowerings: [], moves: [], prompts: [], host_keys_added: [], host_keys_different: [] };

const RESTORE_PREVIEW = { ok: true, applied: false, restore_preview: true, restore_token: 'rst-1', needs_confirm: true, after: 'persistent',
  kind_labels: { devices: '機器一覧とフォルダの設定', credentials: '資格情報', host_keys: 'ホスト鍵の記録', commands: '登録コマンド' },
  preview: { file: 'memory', encrypted: false, created: '2026-11-17T09:00:00+09:00', app_version: '0.0.1', contents: ['devices', 'credentials', 'commands'],
    devices: { added: [], changed: [], removed: ['old1', 'old2'], unchanged: 0 }, folders: { added: [], changed: [], removed: [], unchanged: 0 },
    credentials: { added: [], changed: [], removed: ['lab-cred'], unchanged: 0 }, commands: { added: [], changed: [], removed: [], unchanged: 0 },
    folder_commands: [], host_keys: { added: [], different: [], same: 0 }, password_count: null, needs_confirm: true, confirm: {} } };

module.exports = async h => {
  const a = h.assert;
  let info = state({ state: 'needs_passphrase', needs_choice: true, file: '', error: '' });
  let unlockReply = { ok: false, code: 'wrong_passphrase', message: '合言葉が違うか、ファイルが壊れている・書き換えられています。何も変えていません', ...info };
  let createReply = { ok: true, ...state() };
  let applyReply = { ok: true, applied: true, mode: 'file', result: { before: 'persistent', after: 'file', file: 'mine.cpconf', removed: false, remaining: [] }, ...state() };
  const unlocks = [];
  const creates = [];
  const applies = [];
  const calls = installApi(h, {
    app_info: async () => ({ ok: true, display: DISPLAY, comfort_extra: EXTRA, can_connect: true, manual_edit_count: 0,
      audit_problem: '', detection_error: '', storage: info }),
    settings_view: async () => VIEW,
    storage_view: async () => ({ ok: true, ...info }),
    storage_unlock: async passphrase => { unlocks.push(passphrase); return unlockReply; },
    storage_start_empty: async () => ({ ok: true, ...state({ state: 'no_target', needs_target: true, file: '', last_file: '', unsaved: false }) }),
    storage_create_file: async request => { creates.push({ ...request, kinds: [...request.kinds] }); return createReply; },
    storage_mode_plan: async after => ({ ok: true, token: 'plan-1', plan: { ...PLAN_FILE, after }, kinds: [], kind_labels: {} }),
    storage_mode_apply: async request => { applies.push({ ...request, kinds: request.kinds ? [...request.kinds] : undefined }); return applyReply; },
    storage_retry: async () => ({ ok: true, ...state({ unsaved: false }) }),
    storage_open_folder: async () => ({ ok: true, folder: '/f' }),
    storage_close: async () => ({ ok: true }),
    config_choose_file: async () => ({ ok: true, path: '/chosen/mine.cpconf' }),
    config_import_cancel: async () => ({ ok: true }),
  });
  await h.ready();
  const out = {};

  // ---- ②の起動：合言葉を待つ窓。選ぶまで閉じられない
  const start = h.el('storage-start-dialog');
  a.equal(start.open, true);
  a.equal(h.el('storage-start-pass-box').hidden, false);
  a.equal(h.el('storage-start-passphrase').attrs.type, 'password');
  a.equal(h.el('storage-start-create').hidden, true);
  a.equal(h.el('storage-start-empty').textContent, '初期状態で始める');
  a.equal(h.fire('storage-start-dialog', 'cancel').defaultPrevented2, true);   // Esc では閉じない
  a.equal(start.open, true);

  // 誤った合言葉：理由を出し、窓は開いたまま。合言葉の欄は送ったらすぐ空
  h.el('storage-start-passphrase').value = 'fake-wrong-phrase-9';
  h.fire('storage-start-open', 'click');
  await h.settle();
  a.deepEqual(unlocks, ['fake-wrong-phrase-9']);
  a.equal(h.el('storage-start-passphrase').value, '');
  a.match(h.el('storage-start-message').textContent, /合言葉が違うか/);
  a.equal(h.el('storage-start-message').className.includes('error'), true);
  a.equal(start.open, true);

  // 正しい合言葉：読めたら窓が閉じ、機器一覧を描き直す
  const treeCalls = called(calls, 'device_tree').length;
  unlockReply = { ok: true, ...state() };
  h.el('storage-start-passphrase').value = 'fake-pass-phrase-1';
  h.fire('storage-start-open', 'click');
  await h.settle();
  a.equal(start.open, false);
  a.equal(h.el('storage-start-passphrase').value, '');
  a.equal(called(calls, 'device_tree').length > treeCalls, true);
  a.equal(h.el('storage-banner').hidden, true);
  h.window.commandpilot.receive({ type: 'storage_state', storage: state({ state: 'ready' }) });

  // ---- 前回のファイルが無い：警告・「新しく作る」・「作らずに始める」
  h.window.commandpilot.receive({ type: 'storage_state', storage: state({ state: 'missing', needs_choice: true, needs_target: true, file: '',
    warning: '前回のファイル（/f/gone.cpconf）がありません。初期状態で始めます', last_file: '/f/gone.cpconf' }) });
  await h.settle();
  a.equal(start.open, true);
  a.equal(h.el('storage-start-text').textContent, '前回のファイル（/f/gone.cpconf）がありません。初期状態で始めます');
  a.equal(h.el('storage-start-pass-box').hidden, true);
  a.equal(h.el('storage-start-open').hidden, true);
  a.equal(h.el('storage-start-create').hidden, false);
  a.equal(h.el('storage-start-empty').textContent, '作らずに始める');

  // 「新しく作る」：書き出しと同じ欄の窓（既定：パスワード以外・暗号化する）。起動の窓は閉じ、やめれば戻る
  h.fire('storage-start-create', 'click');
  await h.settle();
  const sw = h.el('storage-switch-dialog');
  a.equal(sw.open, true);
  a.equal(start.open, false);
  a.equal(h.el('storage-switch-title').textContent, 'ファイルを作成');
  a.equal(h.el('storage-switch-file-box').hidden, false);
  a.equal(h.el('storage-switch-remove-box').hidden, true);
  a.equal(h.el('storage-switch-forget-box').hidden, true);
  a.equal(h.el('storage-switch-inventory').hidden, true);
  a.equal(h.el('storage-switch-apply').textContent, '作成');
  a.equal(h.el('storage-switch-cancel').focused, true);   // 開いたときの入力の位置は「やめる」
  const kinds = () => h.all('[data-switch-kind]').filter(box => box.checked).map(box => box.dataset.switchKind);
  h.same(kinds(), ['devices', 'credentials', 'host_keys', 'commands']);
  a.equal(h.el('switch-encrypt').checked, true);
  a.equal(h.el('switch-passphrase').attrs.type, 'password');
  a.equal(h.el('switch-passphrase-again').attrs.type, 'password');
  a.equal(h.el('storage-switch-password-advice').textContent, '自分だけで使うファイルは、パスワードも入れると楽です。');   // 案内の文だけ。チェックは入れない
  a.equal(h.el('switch-kind-passwords').checked, false);
  // 暗号化を外すと警告と確かめが出る。パスワードは資格情報を外すと選べなくなる
  h.el('switch-encrypt').checked = false;
  h.fire('switch-encrypt', 'change');
  a.equal(h.el('switch-plain-box').hidden, false);
  a.equal(h.el('switch-passphrase-box').hidden, true);
  a.match(h.el('switch-plain-box').textContent, /内容が平文で保存されます/);
  h.el('switch-encrypt').checked = true;
  h.fire('switch-encrypt', 'change');
  h.el('switch-kind-credentials').checked = false;
  h.fire('switch-kind-credentials', 'change');
  a.equal(h.el('switch-kind-passwords').disabled, true);
  h.el('switch-kind-credentials').checked = true;
  h.fire('switch-kind-credentials', 'change');
  // 場所を選び、合言葉を2回入れて作る：送ったら合言葉の欄は空
  h.fire('switch-choose', 'click');
  await h.settle();
  a.equal(h.el('switch-file').value, '/chosen/mine.cpconf');
  h.el('switch-passphrase').value = 'fake-pass-phrase-1';
  h.el('switch-passphrase-again').value = 'fake-pass-phrase-1';
  h.fire('storage-switch-apply', 'click');
  await h.settle();
  a.equal(creates.length, 1);
  a.equal(creates[0].file, '/chosen/mine.cpconf');
  a.equal(creates[0].encrypt, true);
  a.equal(creates[0].passphrase, 'fake-pass-phrase-1');
  h.same(creates[0].kinds, ['devices', 'credentials', 'host_keys', 'commands']);
  a.equal(h.el('switch-passphrase').value, '');
  a.equal(h.el('switch-passphrase-again').value, '');
  a.equal(sw.open, false);
  // 同じ名前のファイル：上書きするかを聞く
  h.window.commandpilot.receive({ type: 'storage_state', storage: state({ state: 'no_target', needs_target: true, file: '' }) });
  h.fire('storage-banner-create', 'click');
  await h.settle();
  createReply = { ok: false, code: 'exists', message: 'mine.cpconf は、もうあります' };
  h.el('switch-file').value = '/chosen/mine.cpconf';
  h.el('switch-passphrase').value = 'fake-pass-phrase-1';
  h.el('switch-passphrase-again').value = 'fake-pass-phrase-1';
  h.fire('storage-switch-apply', 'click');
  await h.settle();
  a.equal(h.el('switch-passphrase').value, '');   // 断られて窓が開いたままでも、合言葉の欄は送ったらすぐ空
  a.equal(h.el('switch-passphrase-again').value, '');
  a.equal(h.el('switch-overwrite-box').hidden, false);
  a.match(h.el('storage-switch-message').textContent, /もうあります/);
  a.equal(sw.open, true);
  createReply = { ok: true, ...state() };
  h.el('switch-overwrite').checked = true;
  h.el('switch-passphrase').value = 'fake-pass-phrase-1';
  h.el('switch-passphrase-again').value = 'fake-pass-phrase-1';
  h.fire('storage-switch-apply', 'click');
  await h.settle();
  a.equal(creates[creates.length - 1].overwrite, true);
  a.equal(sw.open, false);

  // ---- 帯：書き戻していない・書き戻し先が無い
  h.window.commandpilot.receive({ type: 'storage_state', storage: state({ unsaved: true, error: 'last.cpconf へ書き戻せませんでした：書けません。変更はメモリに残しています' }) });
  a.equal(h.el('storage-banner').hidden, false);
  a.match(h.el('storage-banner-text').textContent, /書き戻せませんでした/);
  a.equal(h.el('storage-banner-retry').hidden, false);
  a.equal(h.el('storage-banner-create').hidden, true);
  h.fire('storage-banner-retry', 'click');
  await h.settle();
  a.equal(called(calls, 'storage_retry').length, 1);
  a.equal(h.el('storage-banner').hidden, true);   // 書けたら帯は消える
  h.window.commandpilot.receive({ type: 'storage_state', storage: state({ state: 'no_target', needs_target: true, file: '', last_file: '' }) });
  a.equal(h.el('storage-banner').hidden, false);
  a.match(h.el('storage-banner-text').textContent, /保存先のファイルがありません/);
  a.equal(h.el('storage-banner-create').hidden, false);
  a.equal(h.el('storage-banner-retry').hidden, true);
  h.window.commandpilot.receive({ type: 'storage_state', storage: state({ mode: 'persistent', state: 'persistent', file: '', last_file: '', in_memory: false }) });
  a.equal(h.el('storage-banner').hidden, true);

  // ---- 「保存」のタブの覚え方の欄と切り替えの窓
  info = state({ mode: 'persistent', state: 'persistent', file: '', last_file: '', in_memory: false });
  h.window.commandpilot.receive({ type: 'open_settings', tab: 'export' });
  await h.settle();
  a.equal(h.el('settings-dialog').open, true);
  // REQ-88 件41：「現在のモード」の行は無い。プルダウンが今のモードを選んだ状態で出て、同じ間は［モードを変更］が押せない。別のモードを選ぶと押せる
  a.equal(h.all('#storage-mode-now').length, 0);
  const openModePlan = after => {   // 今のモードと違うモードを選んでから押す（選んだのが今のモードなら押せない）
    h.el('storage-mode-target').value = after;
    h.fire('storage-mode-target', 'change');
    h.fire('storage-mode-open', 'click');
  };
  a.equal(h.el('storage-mode-file').hidden, true);
  a.equal(h.el('storage-mode-target').value, 'persistent');
  openModePlan('file');
  await h.settle();
  a.deepEqual(called(calls, 'storage_mode_plan').map(call => call[1]), ['file']);
  a.equal(sw.open, true);
  a.match(h.el('storage-switch-title').textContent, /ローカルに保存（通常） → 指定したファイルに保存/);
  a.equal(h.el('storage-switch-remove-box').hidden, false);
  a.equal(h.el('storage-switch-file-box').hidden, false);
  a.equal(h.el('storage-switch-forget-box').hidden, true);
  a.equal(h.el('storage-switch-keep').checked, true);   // 既定は「残す」
  a.equal(h.el('storage-switch-delete').checked, false);
  a.match(h.el('storage-switch-inventory').textContent, /機器 3 台・フォルダ 4/);
  a.match(h.el('storage-switch-inventory').textContent, /保管庫の機器のパスワード 3 件/);
  a.match(h.el('storage-switch-advice').textContent, /書き出しておくことをおすすめします/);
  a.equal(h.el('storage-switch-password-advice').textContent, PLAN_FILE.password_advice);
  a.equal(h.el('storage-switch-apply').textContent, 'モードを変更');
  // 「先に書き出す」は窓を閉じて、書き出しの欄へ（何も切り替えない）
  h.fire('storage-switch-export-first', 'click');
  await h.settle();
  a.equal(sw.open, false);
  a.equal(h.el('storage-export-file').focused, true);
  a.equal(called(calls, 'storage_mode_apply').length, 0);
  // 残す：札と remove_local: false とファイルの欄を送る
  openModePlan('file');
  await h.settle();
  h.el('switch-file').value = '/chosen/mine.cpconf';
  h.el('switch-passphrase').value = 'fake-pass-phrase-1';
  h.el('switch-passphrase-again').value = 'fake-pass-phrase-1';
  h.fire('storage-switch-apply', 'click');
  await h.settle();
  a.equal(applies.length, 1);
  a.equal(applies[0].token, 'plan-1');
  a.equal(applies[0].remove_local, false);
  a.equal(applies[0].file, '/chosen/mine.cpconf');
  a.equal(applies[0].passphrase, 'fake-pass-phrase-1');
  a.equal(h.el('switch-passphrase').value, '');
  a.equal(sw.open, false);
  a.match(h.el('storage-mode-message').textContent, /切り替えました/);
  // 消す：remove_local: true
  openModePlan('memory');
  await h.settle();
  h.el('storage-switch-delete').checked = true;
  h.el('storage-switch-keep').checked = false;
  h.el('switch-file').value = '/chosen/mine.cpconf';
  h.el('switch-passphrase').value = 'fake-pass-phrase-1';
  h.el('switch-passphrase-again').value = 'fake-pass-phrase-1';
  applyReply = { ok: true, applied: true, mode: 'file', result: { before: 'persistent', after: 'file', file: 'mine.cpconf', removed: true, remaining: ['保管庫の lab-cred の enable'] }, ...state() };
  h.fire('storage-switch-apply', 'click');
  await h.settle();
  a.equal(applies[1].remove_local, true);
  a.match(h.el('storage-mode-message').textContent, /削除できなかったものがあります：保管庫の lab-cred の enable/);
  // やめる：何も送らない
  openModePlan('memory');
  await h.settle();
  h.fire('storage-switch-cancel', 'click');
  await h.settle();
  a.equal(sw.open, false);
  a.equal(applies.length, 2);
  a.equal(h.fire('storage-switch-dialog', 'cancel').defaultPrevented2, true);   // Esc は「やめる」と同じ

  // ②から③：閉じると消えることの確かめのチェックが要る
  h.window.commandpilot.receive({ type: 'storage_state', storage: state() });
  const planBefore = { before: 'file', after: 'memory', needs_file: false, asks_removal: false, restores: false, inventory: null, inventory_lines: [],
    confirm: '閉じると今の設定は消えます。よければ切り替えてください', advice: '', password_advice: '' };
  h.api.storage_mode_plan = async after => ({ ok: true, token: 'plan-2', plan: { ...planBefore, after } });
  openModePlan('memory');
  await h.settle();
  a.equal(h.el('storage-switch-forget-box').hidden, false);
  a.equal(h.el('storage-switch-remove-box').hidden, true);
  a.equal(h.el('storage-switch-file-box').hidden, true);
  a.equal(h.el('storage-switch-forget').checked, false);
  h.fire('storage-switch-apply', 'click');
  await h.settle();
  a.equal(applies[2].confirm_forget, false);   // チェックを入れていなければ、false で送る（Python が断る）
  h.fire('storage-switch-cancel', 'click');
  await h.settle();

  // ②③から①：確認が要るときは、取り込みと同じ確認の窓（題・文・ボタンは Python が決める）。そこで押した「戻す」だけが書く
  const planRestore = { before: 'file', after: 'persistent', needs_file: false, asks_removal: false, restores: true, inventory: null, inventory_lines: [],
    confirm: '今のメモリの中身を、手元へ戻します', advice: '', password_advice: '' };
  h.api.storage_mode_plan = async after => ({ ok: true, token: 'plan-3', plan: { ...planRestore, after } });
  openModePlan('persistent');
  await h.settle();
  a.equal(h.el('storage-switch-apply').textContent, 'ローカルに戻す');
  // 1回目：手元を置き換える前に、消えるものを見せる（何も書かない）。やめれば、見せた中身を捨てる
  applyReply = RESTORE_PREVIEW;
  h.fire('storage-switch-apply', 'click');
  await h.settle();
  a.equal(sw.open, true);
  a.equal(h.el('storage-switch-title').textContent, 'ローカルに戻す内容の確認');
  a.match(h.el('storage-switch-inventory').textContent, /機器：削除 2（old1、old2）/);
  a.match(h.el('storage-switch-inventory').textContent, /認証情報：削除 1（lab-cred）/);
  a.equal(h.el('storage-switch-apply').textContent, '戻す');
  a.equal(h.el('protect-dialog').open, false);
  a.equal(applies.length, 4);   // 計画の札で1回呼んだだけ
  h.fire('storage-switch-cancel', 'click');
  await h.settle();
  a.equal(called(calls, 'config_import_cancel').length, 1);
  a.equal(sw.open, false);
  openModePlan('persistent');
  await h.settle();
  h.fire('storage-switch-apply', 'click');
  await h.settle();
  a.equal(applies.length, 5);
  // 「戻す」を押した2回目（restore_token・confirmed: false）：確認が要るなら、取り込みと同じ確認の窓
  applyReply = CONFIRM;
  h.fire('storage-switch-apply', 'click');
  await h.settle();
  a.equal(applies[5].restore_token, 'rst-1');
  a.equal(applies[5].confirmed, false);
  a.equal(called(calls, 'config_import_cancel').length, 1);   // 確認の窓へ進むときは、計画を捨てない
  a.equal(sw.open, false);
  a.equal(h.el('protect-dialog').open, true);
  a.equal(h.el('protect-title').textContent, '手元へ戻す確認');
  a.equal(h.el('protect-apply').textContent, '戻す');
  a.match(h.el('protect-items').textContent, /必ず承認「危険」/);
  a.equal(h.el('protect-cancel').focused, true);
  a.equal(applies[3].token, 'plan-3');
  a.equal(applies.length, 6);   // 確認の窓を出させただけ
  applyReply = { ok: true, applied: true, mode: 'persistent', outcome: { backup_path: '/s/backup/c.cpconf' }, result: { before: 'file', after: 'persistent' },
    ...state({ mode: 'persistent', state: 'persistent', file: '', last_file: '', in_memory: false }) };
  h.fire('protect-apply', 'click');
  await h.settle();
  a.equal(applies.length, 7);
  a.equal(applies[6].restore_token, 'rst-1');
  a.equal(applies[6].confirmed, true);
  a.equal(h.el('protect-dialog').open, false);
  a.equal(h.el('storage-mode-target').value, 'persistent');   // 戻した後は、今のモードを選んだ状態に戻る
  a.equal(h.el('storage-mode-open').disabled, true);

  // ---- ②を閉じるときの知らせ：書いた場所・場所を開く・続ける・閉じる
  const closeDialog = h.el('storage-close-dialog');
  h.window.commandpilot.receive({ type: 'storage_closing', storage: state(), report: { mode: 'file', saved: true, file: '/f/last.cpconf', folder: '/f', retry: false,
    message: '最新の設定を /f/last.cpconf に書き出しました。必要に応じて、このファイルを端末の外の保管先へ移してください', omitted: [] } });
  await h.settle();
  a.equal(closeDialog.open, true);
  a.equal(h.el('storage-close-text').textContent, '最新の設定を /f/last.cpconf に書き出しました。必要に応じて、このファイルを端末の外の保管先へ移してください');
  a.equal(h.el('storage-close-folder').hidden, false);
  a.equal(h.el('storage-close-retry').hidden, true);
  a.equal(h.el('storage-close-exit').focused, true);
  h.fire('storage-close-folder', 'click');
  await h.settle();
  a.equal(called(calls, 'storage_open_folder').length, 1);
  a.equal(h.fire('storage-close-dialog', 'cancel').defaultPrevented2, true);   // Esc は「続ける」と同じ。閉じるのは「閉じる」だけ
  a.equal(called(calls, 'storage_close').length, 0);
  h.fire('storage-close-continue', 'click');
  a.equal(closeDialog.open, false);
  // 書けなかったとき：理由と「もう一度書く」
  h.window.commandpilot.receive({ type: 'storage_closing', storage: state({ unsaved: true }), report: { mode: 'file', saved: false, file: '', folder: '', retry: true,
    message: 'last.cpconf へ書き戻せませんでした。閉じると、書き戻していない変更は消えます', omitted: [] } });
  await h.settle();
  a.equal(closeDialog.open, true);
  a.equal(h.el('storage-close-retry').hidden, false);
  a.equal(h.el('storage-close-folder').hidden, true);
  h.fire('storage-close-exit', 'click');
  await h.settle();
  a.equal(called(calls, 'storage_close').length, 1);

  out.ok = true;
  return out;
};
