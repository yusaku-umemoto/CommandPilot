'use strict';
// 設定の窓の「保存」のタブ（REQ-32）：メニューから開く・書き出しの欄の動き（パスワードは資格情報があるときだけ・暗号化を外すと警告）・合言葉は送ったらすぐ空になる・
// 上書きの確かめ・取り込みの「中身を見る」→「取り込む」（確認が要るときは確認の窓を通す）・取りやめ・パスワードの無い資格情報の知らせ。

const { installApi, called, DISPLAY, EXTRA } = require('./common');

const VIEW = { ok: true, display: DISPLAY, comfort_extra: EXTRA,
  stages: [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' }, { value: 'auto', label: '自動', description: '' }],
  safety: [{ setting: 'safety.approval_stage', label: '承認の段階', value: 'semi_auto', file: 'semi_auto', saved: 'semi_auto', pending: false },
    { setting: 'safety.host_key_auto_accept', label: 'ホスト鍵の自動許可', value: false, file: false, saved: false, pending: false }],
  manual_edits: [], audit_problem: '', detection_error: '', config_file: '/s/config.toml' };

const PREVIEW = {
  file: 'a.cpconf', encrypted: true, created: '2026-11-17T09:00:00+09:00', app_version: '0.0.1',
  contents: ['devices', 'credentials', 'host_keys', 'commands'],
  devices: { added: ['core1', 'hq1'], changed: [], removed: ['old1'], unchanged: 0 },
  folders: { added: [], changed: [], removed: [], unchanged: 2 },
  credentials: { added: ['lab-cred'], changed: [], removed: [], unchanged: 0 },
  commands: { added: [], changed: [], removed: [], unchanged: 0 }, folder_commands: [],
  host_keys: { added: [{ target: '192.0.2.11:22', fingerprint: 'SHA256:AAAA' }], different: [], same: 0 },
  password_count: null, needs_confirm: true, confirm: {},
};

const CONFIRM = { ok: true, applied: false, confirm: true, token: 'tok-1', title: '設定の取り込みの確認', intro: '取り込むと、手元の設定は置き換わります。',
  apply_text: '取り込む', items: [{ label: 'フォルダ 東京：必ず承認「危険」', before_text: '親を引き継ぐ', after_text: '必ず承認しない（オフ）' }],
  lowerings: [], moves: [], prompts: [], host_keys_added: [{ target: '192.0.2.11:22', fingerprint: 'SHA256:AAAA', device: 'core1', local_fingerprint: '' }],
  host_keys_different: [{ target: '198.51.100.5:22', fingerprint: 'SHA256:BBBB', device: null, local_fingerprint: 'SHA256:CCCC' }] };

module.exports = async h => {
  const a = h.assert;
  let exportReply = { ok: true, file: '/x/out.cpconf', name: 'out.cpconf', contents: ['devices'], encrypted: true, missing_secrets: 0 };
  let applyReply = { ok: true, applied: true, outcome: { backup_path: '/s/backup/config-1.cpconf', steps: ['backup', 'devices'], host_keys_added: 1,
    host_keys_different: [{ target: '198.51.100.5:22' }], missing_passwords: [{ name: 'lab-cred', missing: ['login', 'enable'] }], passwords_unchecked: false } };
  const exportRequests = [];   // 呼ばれた時点の中身の写し（画面は送ったあとに、合言葉の入った要求を空にする）
  const previewRequests = [];
  const calls = installApi(h, {
    settings_view: async () => VIEW,
    config_choose_file: async mode => ({ ok: true, path: mode === 'save' ? '/chosen/out.cpconf' : '/chosen/in.cpconf' }),
    config_export: async request => { exportRequests.push({ ...request, kinds: [...request.kinds] }); return exportReply; },
    config_import_preview: async request => previewRequests.push({ ...request }) && ({ ok: true, token: 'tok-1', encrypted: true, needs_confirm: true, preview: PREVIEW,
      kind_labels: { devices: '機器一覧とフォルダの設定', credentials: '資格情報', host_keys: 'ホスト鍵の記録', commands: '登録コマンド' } }),
    config_import: async (token, confirmed) => (confirmed ? applyReply : CONFIRM),
    config_import_cancel: async () => ({ ok: true }),
  });
  await h.ready();
  const out = {};

  // 窓のメニューの知らせで、設定の窓の「保存」のタブが開く
  h.window.commandpilot.receive({ type: 'open_settings', tab: 'import' });
  await h.settle();
  a.equal(h.el('settings-dialog').open, true);
  a.deepEqual(h.all('[data-settings-panel]').filter(p => !p.hidden).map(p => p.dataset.settingsPanel), ['storage']);
  a.equal(h.el('settings-panel-storage').querySelectorAll('[data-settings-save]').length, 0);   // 保存のタブは、保存のボタンを持たない
  a.equal(h.el('storage-import-file').focused, true);

  // 既定：パスワード以外の4つ・暗号化あり。暗号化を外すと警告が出て、パスワードは資格情報を外すと選べなくなる
  const kinds = () => h.all('[data-storage-kind]').filter(box => box.checked).map(box => box.dataset.storageKind);
  a.deepEqual(kinds(), ['devices', 'credentials', 'host_keys', 'commands']);
  a.equal(h.el('storage-encrypt').checked, true);
  a.equal(h.el('storage-passphrase-box').hidden, false);
  a.equal(h.el('storage-plain-box').hidden, true);
  a.equal(h.el('storage-password-note').hidden, true);
  h.el('storage-kind-passwords').checked = true;
  h.fire('storage-kind-passwords', 'change');
  a.equal(h.el('storage-password-note').hidden, false);
  h.el('storage-kind-credentials').checked = false;
  h.fire('storage-kind-credentials', 'change');
  a.equal(h.el('storage-kind-passwords').disabled, true);
  a.equal(h.el('storage-kind-passwords').checked, false);
  a.equal(h.el('storage-password-note').hidden, true);
  h.el('storage-kind-credentials').checked = true;
  h.fire('storage-kind-credentials', 'change');
  a.equal(h.el('storage-kind-passwords').disabled, false);
  h.el('storage-encrypt').checked = false;
  h.fire('storage-encrypt', 'change');
  a.equal(h.el('storage-passphrase-box').hidden, true);
  a.equal(h.el('storage-plain-box').hidden, false);
  a.match(h.el('storage-plain-box').textContent, /内容が平文で保存されます/);
  h.el('storage-encrypt').checked = true;
  h.fire('storage-encrypt', 'change');
  a.equal(h.el('storage-plain-box').hidden, true);

  // ファイルを選ぶ
  h.fire('storage-export-choose', 'click');
  await h.settle();
  a.equal(h.el('storage-export-file').value, '/chosen/out.cpconf');
  h.fire('storage-import-choose', 'click');
  await h.settle();
  a.equal(h.el('storage-import-file').value, '/chosen/in.cpconf');
  a.deepEqual(called(calls, 'config_choose_file').map(call => call[1]), ['save', 'open']);

  // 書き出す：合言葉は送ったらすぐ欄が空になる（暗号化しない選び方では、確かめの印を付けて送る）
  h.el('storage-passphrase').value = 'fake-pass-phrase-1';
  h.el('storage-passphrase-again').value = 'fake-pass-phrase-1';
  h.fire('storage-export', 'click');
  await h.settle();
  const sent = exportRequests[0];
  a.equal(sent.file, '/chosen/out.cpconf');
  h.same(sent.kinds, ['devices', 'credentials', 'host_keys', 'commands']);
  a.equal(sent.encrypt, true);
  a.equal(sent.passphrase, 'fake-pass-phrase-1');
  a.equal(h.el('storage-passphrase').value, '');
  a.equal(h.el('storage-passphrase-again').value, '');
  a.match(h.el('storage-export-message').textContent, /エクスポートしました：\/x\/out\.cpconf（暗号化あり）/);
  h.el('storage-encrypt').checked = false;
  h.fire('storage-encrypt', 'change');
  h.el('storage-plain-confirm').checked = true;
  h.fire('storage-export', 'click');
  await h.settle();
  const plain = exportRequests[1];
  a.equal(plain.encrypt, false);
  a.equal(plain.confirm_plain, true);
  a.equal(plain.passphrase, '');
  h.el('storage-encrypt').checked = true;
  h.fire('storage-encrypt', 'change');

  // 同じ名前のファイルがある：上書きするかを聞き、「上書きして書き出す」で overwrite を付けて送り直す
  exportReply = { ok: false, code: 'exists', message: 'out.cpconf は、もうあります' };
  h.fire('storage-export', 'click');
  await h.settle();
  a.equal(h.el('storage-overwrite-box').hidden, false);
  a.match(h.el('storage-overwrite-text').textContent, /もうあります/);
  a.equal(exportRequests[2].overwrite, false);
  exportReply = { ok: true, file: '/x/out.cpconf', name: 'out.cpconf', contents: ['devices'], encrypted: true, missing_secrets: 2 };
  h.fire('storage-export-overwrite', 'click');
  await h.settle();
  a.equal(exportRequests[3].overwrite, true);
  a.equal(h.el('storage-overwrite-box').hidden, true);
  a.match(h.el('storage-export-message').textContent, /認証情報ストアに無かったパスワードが 2 件/);
  exportReply = { ok: false, code: 'passphrase_mismatch', message: '合言葉が2回で違います。何も書き出していません' };
  h.fire('storage-export', 'click');
  await h.settle();
  a.match(h.el('storage-export-message').textContent, /2回で違います/);
  a.equal(h.el('storage-export-message').className.includes('error'), true);

  // 取り込み：中身を見る（何も書かない）→ 取り込む → 確認の窓（足すホスト鍵・手元と違う鍵の一覧つき）→ 確認の窓の「取り込む」だけが書く
  h.el('storage-import-passphrase').value = 'fake-pass-phrase-1';
  h.fire('storage-import-preview', 'click');
  await h.settle();
  a.equal(previewRequests[0].passphrase, 'fake-pass-phrase-1');
  a.equal(h.el('storage-import-passphrase').value, '');
  const view = h.el('storage-import-view').textContent;
  a.match(view, /機器：追加 2（core1、hq1）　削除 1（old1）/);
  a.match(view, /SSH ホストキー：追加 1/);
  a.equal(h.el('storage-import-buttons').hidden, false);
  a.equal(called(calls, 'config_import').length, 0);
  h.fire('storage-import-apply', 'click');
  await h.settle();
  a.deepEqual(called(calls, 'config_import')[0].slice(1), ['tok-1', false]);   // 1回目は、確認を出させるだけ
  a.equal(h.el('protect-dialog').open, true);
  a.equal(h.el('protect-title').textContent, '設定の取り込みの確認');
  a.equal(h.el('protect-apply').textContent, '取り込む');
  a.match(h.el('protect-hostkeys').textContent, /追加する SSH ホストキー（1 件）/);
  a.match(h.el('protect-hostkeys').textContent, /ローカル SHA256:CCCC \/ ファイル SHA256:BBBB/);
  a.match(h.el('protect-items').textContent, /必ず承認「危険」/);
  a.equal(h.el('protect-cancel').focused, true);   // 開いたときの入力の位置は「やめる」
  h.fire('protect-apply', 'click');
  await h.settle();
  a.deepEqual(called(calls, 'config_import')[1].slice(1), ['tok-1', true]);   // 確認の窓で押したあとの2回目だけが、書く
  a.equal(h.el('protect-dialog').open, false);
  const result = h.el('storage-import-result').textContent;
  a.match(result, /バックアップ：\/s\/backup\/config-1\.cpconf/);
  a.match(result, /SSH ホストキーを 1 件追加しました/);
  a.match(result, /ローカルと異なる SSH ホストキーが 1 件あります/);
  a.match(result, /lab-cred（ログインのパスワード・enable パスワード）/);
  a.equal(h.el('storage-open-credentials').hidden, false);   // 資格情報の窓から、パスワードを入れられる
  a.equal(h.el('storage-import-buttons').hidden, true);
  a.equal(called(calls, 'device_tree').length >= 2, true);   // 機器一覧を描き直した

  // 確認の窓で「やめる」を押したら、取り込まない
  h.fire('storage-import-preview', 'click');
  await h.settle();
  h.fire('storage-import-apply', 'click');
  await h.settle();
  h.fire('protect-cancel', 'click');
  await h.settle();
  a.equal(called(calls, 'config_import').length, 3);   // 3回目は確認を出させただけ（書く呼び出しは増えていない）
  a.match(h.el('storage-import-message').textContent, /変更を取り消しました/);

  // 取りやめ：見た中身を捨てる
  h.fire('storage-import-cancel', 'click');
  await h.settle();
  a.equal(called(calls, 'config_import_cancel').length, 1);
  a.equal(h.el('storage-import-buttons').hidden, true);

  // 取り込みの失敗は、理由を出して見た中身を片付ける
  applyReply = { ok: false, code: 'stale', message: '設定のファイルが、中身を見たあとに変わりました。' };
  h.fire('storage-import-preview', 'click');
  await h.settle();
  h.fire('storage-import-apply', 'click');
  await h.settle();
  h.fire('protect-apply', 'click');
  await h.settle();
  a.match(h.el('storage-import-message').textContent, /変わりました/);
  a.equal(h.el('storage-import-buttons').hidden, true);

  out.ok = true;
  return out;
};
