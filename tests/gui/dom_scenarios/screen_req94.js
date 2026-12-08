'use strict';
// REQ-94 と Windows の実機の報告（W1〜W11）：見えない機器につながない・設定の一覧の読み直し・打ちかけの確認・変換中のキー・カードの位置・メニュー・押せない理由。

const { EXTRA, FOLDERS, DISPLAY, installApi, called, connectFromForm } = require('./common');

const CREDS = [
  { name: '共通', username: 'admin', auth: 'password', key_file: null, has_enable: true, password_text: '保存済み', enable_text: '保存済み' },
  { name: '鍵', username: 'ops', auth: 'key_file', key_file: '/k/id', has_enable: false, password_text: '未設定', enable_text: '未設定' },
];
const COMMAND = { name: '版', mode: 'prompt', mode_label: '1行ずつ', description: '', body: 'show version', wait_seconds: null, line_interval_ms: 0, prompt_timeout_seconds: 30 };

module.exports = async h => {
  const a = h.assert;
  const out = {};
  let folders = FOLDERS;
  let creds = CREDS;
  let storage = { ok: true, mode: 'persistent', state: 'persistent', needs_choice: false, needs_target: false, unsaved: false, error: '', warning: '', file: '', last_file: '' };
  let saveCommand = { ok: false, code: 'invalid_input', message: '名前を入力してください', field: 'name' };
  let commandsView = { ok: true, commands: [], hidden: [] };
  const calls = installApi(h, {
    app_info: async () => ({ ok: true, display: DISPLAY, comfort_extra: EXTRA, can_connect: true, manual_edit_count: 0, audit_problem: '', detection_error: '', storage }),
    device_tree: async text => ({ ok: true, folders: text ? folders.map(f => ({ ...f, devices: f.devices.filter(d => d.name.includes(text)), children: [] })).filter(f => f.devices.length > 0) : folders }),
    credentials_list: async () => ({ ok: true, credentials: creds }),
    credentials_add: async () => ({ ok: true, credential: { name: 'x' } }),
    commands_places: async () => ({ ok: true, places: [{ place: '', label: '全体', commands: [COMMAND] }, { place: '東京', label: '東京', commands: [] }] }),
    commands_save: async () => saveCommand,
    commands_available: async () => ({ ...commandsView, has_device: false, device: '' }),
    storage_view: async () => storage,
    comfort_save: async () => ({ ok: true, display: DISPLAY }),
    settings_view: async () => ({ ok: true, display: DISPLAY, comfort_extra: EXTRA, stages: [], audit_problem: '', detection_error: '', manual_edits: [],
      safety: [{ setting: 'safety.host_key_auto_accept', value: false, file: false, saved: false }, { setting: 'safety.approval_stage', value: 'manual', file: 'manual', saved: 'manual' }] }),
    device_connect: async () => ({ ok: true, generation: 1, label: 'x', raw_log: 'a', events_log: 'b', lowered: '', title: 'x' }),
    ai_options: async () => ({ ok: true, profiles: [], default_profile: '', problem: '' }),
  });
  await h.ready();
  const connect = h.el('device-connect');
  const device = name => h.all('#device-tree .cp-device').find(e => e.dataset.name === name);
  const connects = () => calls.filter(call => call[0].includes('connect') && call[0] !== 'disconnect').length;

  // ---- W1：ボタンに、どこへつなぐかが出る。見えない機器は、押せず・つながらない
  a.equal(connect.disabled, true);
  a.equal(connect.textContent, '選んだ機器に接続');
  device('sw1').click();
  a.equal(connect.textContent, 'sw1 に接続');
  a.equal(connect.title, 'sw1 に接続');
  h.same(connect.children.map(child => child.textContent), ['sw1', ' に接続']);   // 省略されるのは名前だけ
  a.equal(connect.disabled, false);
  h.el('device-filter').value = 'osaka';
  h.fire('device-filter', 'input');
  await h.settle();
  a.equal(connect.disabled, true);
  a.match(h.el('device-connect-hint').textContent, /「sw1」が一覧に表示されていません/);
  const before = connects();
  connect.click();
  await h.settle();
  a.equal(connects(), before);   // 見えない機器にはつながない（ボタンの見た目だけに頼らない）
  h.el('device-filter').value = '';
  h.fire('device-filter', 'input');
  await h.settle();
  a.equal(connect.disabled, false);   // 絞り込みを消すと、選択は戻る
  a.equal(connect.textContent, 'sw1 に接続');
  // フォルダを閉じる → 押せない。読み直しても閉じたまま
  const folderOf = path => h.all('#device-tree .cp-folder-row').find(e => e.dataset.path === path).parentNode;
  folderOf('東京').open = false;
  folderOf('東京').dispatch('toggle');
  a.equal(connect.disabled, true);
  h.window.dispatch('focus');
  await h.settle();
  a.equal(folderOf('東京').open, false);
  a.equal(connect.disabled, true);
  folderOf('東京').open = true;
  folderOf('東京').dispatch('toggle');
  a.equal(connect.disabled, false);
  // 複数：1台でも見えなければ、押せない
  device('osaka1').dispatch('click', { ctrlKey: true, metaKey: true });
  a.equal(connect.textContent, '2 台に接続');
  a.equal(connect.title, 'sw1・osaka1 に接続');
  folderOf('大阪').open = false;
  folderOf('大阪').dispatch('toggle');
  a.equal(connect.disabled, true);
  a.match(h.el('device-connect-hint').textContent, /2 台のうち 1 台（osaka1）/);
  // 消えた機器は、選択から外れる
  folders = [FOLDERS[0]];
  h.window.dispatch('focus');
  await h.settle();
  a.equal(connect.textContent, 'sw1 に接続');
  a.equal(connect.disabled, false);
  folders = FOLDERS;
  out.devices = true;

  // ---- 件5：右上の［設定］→ タブで、一覧・適用範囲・今の保存モードが出る。打ちかけと選んだ行は、タブを行き来しても消えない
  h.fire('settings-open', 'click');
  await h.settle();
  a.equal(h.el('cred-rows').children.length, 0);
  h.el('settings-tab-credentials').click();
  await h.settle();
  a.equal(h.el('cred-rows').children.length, 2);
  a.equal(h.el('settings-tab-credentials').dataset.dirty, 'false');
  h.el('settings-tab-commands').click();
  await h.settle();
  h.same(h.el('cmd-place').options.map(o => o.textContent), ['全体', '東京']);
  a.equal(h.el('cmd-edit-rows').children.length, 1);
  h.el('cmd-edit-rows').children[0].click();
  h.el('cmd-description').value = '打ちかけ';
  h.el('cmd-description').dispatch('input');
  storage = { ...storage, mode: 'memory', state: 'memory' };   // ほかの所で替わった
  h.el('settings-tab-storage').click();
  await h.settle();
  a.equal(h.el('storage-mode-target').value, 'memory');
  h.el('storage-mode-target').value = 'file';   // 選びかけ
  h.el('storage-mode-target').dispatch('change');
  h.el('settings-tab-commands').click();
  await h.settle();
  a.equal(h.el('cmd-description').value, '打ちかけ');
  a.equal(h.el('cmd-edit-rows').children[0].getAttribute('aria-selected'), 'true');
  h.el('settings-tab-storage').click();
  await h.settle();
  a.equal(h.el('storage-mode-target').value, 'file');   // 選びかけは消さない
  a.equal(h.el('storage-mode-open').disabled, false);
  out.tabs = true;

  // ---- 件13：打ちかけがあると印が付き、閉じるときに聞く。下の［保存］では登録しない
  a.equal(h.el('settings-tab-commands').dataset.dirty, 'true');
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(called(calls, 'commands_save').length, 0);
  a.match(h.el('settings-save-result').textContent, /登録コマンド.*［追加］か［変更］/);
  a.equal(h.el('settings-panel-commands').hidden, false);
  h.fire('settings-close', 'click');
  a.equal(h.el('settings-dialog').open, true);
  a.equal(h.el('settings-unsaved-dialog').open, true);
  a.match(h.el('settings-unsaved-text').textContent, /登録コマンド/);
  h.fire('settings-unsaved-cancel', 'click');
  // ほかの設定は保存して、打ちかけのタブで止まる
  h.el('display-font-size').value = '20';
  h.el('display-font-size').dispatch('input');
  h.fire('settings-save-all', 'click');
  await h.settle();
  a.equal(called(calls, 'comfort_save').length, 1);
  a.match(h.el('settings-save-result').textContent, /ほかの設定は保存しました/);
  // 元の値に戻せば、打ちかけではない
  h.el('cmd-description').value = '';
  h.el('cmd-description').dispatch('input');
  a.equal(h.el('settings-tab-commands').dataset.dirty, 'false');
  // パスワードだけを打っても、打ちかけ。値は控えない（長さを変えても、値を変えても、答えは同じ）
  h.el('settings-tab-credentials').click();
  await h.settle();
  h.el('cred-secret').value = 'himitsu-1';
  h.el('cred-secret').dispatch('input');
  a.equal(h.el('settings-tab-credentials').dataset.dirty, 'true');
  h.fire('settings-close', 'click');
  a.equal(h.el('settings-unsaved-dialog').open, true);
  h.fire('settings-unsaved-discard', 'click');
  h.el('settings-dialog').dispatch('close');   // 本物の画面では、閉じると届く
  a.equal(h.el('settings-dialog').open, false);
  a.equal(h.el('cred-secret').value, '');
  a.equal(h.el('cmd-body').value, '');
  a.equal(h.el('storage-mode-target').value, 'memory');
  out.drafts = true;

  // ---- 件7：登録済みを選んでいる間は、認証方式を変えられない。鍵のときは「パスフレーズを変更」。［新規入力］で戻る
  h.fire('settings-open', 'click');
  await h.settle();
  h.el('settings-tab-credentials').click();
  await h.settle();
  a.equal(h.el('cred-auth').disabled, false);
  h.el('cred-secret').value = 'for-new';
  h.el('cred-rows').children[1].click();
  a.equal(h.el('cred-auth').disabled, true);
  a.equal(h.el('cred-auth-note').hidden, false);
  a.equal(h.el('cred-set-secret').textContent, 'パスフレーズを変更');
  a.equal(h.el('cred-secret').value, '');   // 別の認証情報のために打った分を、持ち越さない
  h.el('cred-rows').children[0].click();
  a.equal(h.el('cred-set-secret').textContent, 'パスワードを変更');
  h.fire('cred-new', 'click');
  a.equal(h.el('cred-auth').disabled, false);
  a.equal(h.el('cred-name').value, '');
  a.equal(h.el('settings-tab-credentials').dataset.dirty, 'false');
  // 追加に成功したら、打ちかけではなくなる
  h.el('cred-name').value = 'x';
  h.el('cred-secret').value = 'p';
  h.el('cred-name').dispatch('input');
  a.equal(h.el('settings-tab-credentials').dataset.dirty, 'true');
  creds = [...CREDS, { ...CREDS[0], name: 'x' }];
  h.fire('cred-add', 'click');
  await h.settle();
  a.equal(h.el('settings-tab-credentials').dataset.dirty, 'false');
  out.auth = true;

  // ---- W6：名前・コマンドの誤りは、その欄のそば。打つと消える
  h.el('settings-tab-commands').click();
  await h.settle();
  h.fire('cmd-add', 'click');
  await h.settle();
  a.equal(h.el('cmd-name-error').textContent, '名前を入力してください');
  a.equal(h.el('cmd-edit-message').textContent, '');
  h.el('cmd-name').dispatch('input');
  a.equal(h.el('cmd-name-error').textContent, '');
  saveCommand = { ok: false, code: 'invalid_input', message: 'コマンドを入力してください', field: 'body' };
  h.fire('cmd-add', 'click');
  await h.settle();
  a.equal(h.el('cmd-body-error').textContent, 'コマンドを入力してください');
  h.el('settings-dialog').close();
  h.el('settings-dialog').dispatch('close');
  a.equal(h.el('cmd-body-error').textContent, '');   // 開き直しても残らない
  out.commandErrors = true;

  // ---- W11：見本に、打っている大きさが当たる。範囲の外・空は、前のまま
  const sample = h.el('display-font-sample');
  const type = value => { h.el('display-font-size').value = value; h.el('display-font-size').dispatch('input'); };
  type('24');
  a.equal(sample.style.fontSize, '24px');
  for (const bad of ['', '7', '49', 'abc', '12.5']) { type(bad); a.equal(sample.style.fontSize, '24px', bad); }
  type('48');
  a.equal(sample.style.fontSize, '48px');
  out.sample = true;

  // ---- 件11：変換中（isComposing・229）の Enter・Esc は、どの欄でも画面の処理へ届かない。端末へは届く
  const seen = [];
  for (const id of ['host', 'log-chip-input', 'cmd-name', 'ai-ask', 'device-filter', 'settings-tabs', 'new-tab']) {
    h.el(id).addEventListener('keydown', event => seen.push([id, event.key]));
    for (const key of ['Enter', 'Escape']) {
      h.fire(id, 'keydown', { key, isComposing: true, keyCode: 13 });
      h.fire(id, 'keydown', { key, isComposing: false, keyCode: 229 });
    }
    a.equal(seen.length, 0, id);
    h.fire(id, 'keydown', { key: 'a', isComposing: false, keyCode: 65 });   // ふつうのキーは届く
    a.equal(seen.length, 1, id);
    seen.length = 0;
  }
  let toTerminal = 0;
  h.el('terminal').addEventListener('keydown', () => { toTerminal += 1; });
  h.fire('terminal', 'keydown', { key: 'Enter', isComposing: true, keyCode: 229 });
  a.equal(toTerminal, 1);
  // 変換中に届いた「閉じる」「送る」は、止める。変換が終われば、今までどおり
  h.fire('settings-open', 'click');
  await h.settle();
  h.el('display-font-family').dispatch('compositionstart');
  const cancel = h.fire('settings-dialog', 'cancel');
  a.equal(cancel.defaultPrevented2, true);
  a.equal(h.el('settings-dialog').open, true);
  const connectsNow = connects();
  h.fire('connect-form', 'submit');
  await h.settle();
  a.equal(connects(), connectsNow);
  h.el('display-font-family').dispatch('compositionend');
  h.fire('settings-dialog', 'cancel');
  if (h.el('settings-unsaved-dialog').open) h.fire('settings-unsaved-discard', 'click');
  a.equal(h.el('settings-dialog').open, false);
  h.el('settings-dialog').dispatch('close');
  out.ime = true;

  // ---- 件20・W3・W4：画面を開くと右クリックのメニューが閉じ、中は頭から。開いている間のメニューからの知らせでは、重ねない
  device('sw1').dispatch('contextmenu', { clientX: 10, clientY: 10 });
  a.equal(h.el('device-menu').hidden, false);
  h.all('#settings-dialog .pilot-dialog-body')[0].scrollTop = 300;
  h.receive({ type: 'open_settings', tab: 'export' });
  await h.settle();
  a.equal(h.el('device-menu').hidden, true);
  a.equal(h.el('settings-dialog').open, true);
  a.equal(h.all('#settings-dialog .pilot-dialog-body')[0].scrollTop, 0);
  a.equal(h.el('settings-panel-storage').hidden, false);
  h.el('settings-tab-display').click();
  h.receive({ type: 'open_settings', tab: 'import' });   // もう開いている
  await h.settle();
  a.equal(h.el('settings-panel-storage').hidden, true);
  h.el('settings-dialog').close();
  h.el('settings-dialog').dispatch('close');
  out.dialogs = true;

  // ---- W2：未接続で会話が無ければ［新しい会話］は押せない。案内は1行
  h.fire('ai-toggle', 'click');
  await h.settle();
  a.equal(h.el('ai-unavailable').hidden, true);   // 接続していないタブも AI の欄を使える（REQ-96）
  a.equal(h.el('ai-new-conversation').disabled, true);
  a.equal(h.el('ai-ask').getAttribute('placeholder'), '「コアスイッチに接続して」のように頼めます。機器の調査は、接続してから頼めます');
  // W5：登録コマンドが無ければ［送信内容を確認］は押せず、理由が出る
  h.fire('commands-open', 'click');
  await h.settle();
  a.equal(h.el('commands-prepare').disabled, true);
  a.equal(h.el('commands-prepare-hint').hidden, false);
  a.ok(h.el('commands-prepare-hint').textContent.length > 0);
  h.el('commands-dialog').close();
  out.reasons = true;
  return out;
};
