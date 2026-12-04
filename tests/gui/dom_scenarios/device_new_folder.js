'use strict';
// REQ-70：機器を追加の窓で、その場でフォルダを作れる（フォルダの選択の欄の最後に「新しいフォルダ…」）。初めての起動（フォルダが無い・「シリアル」だけ）では、それが選ばれている。
// 作ったフォルダは選ばれた状態になり、そのまま［機器を保存］で保存できる。勝手にフォルダは作らない。

const { installApi, called } = require('./common');

const fieldsOf = folder => ({ name: '', host: '', kind: 'ssh', port: 22, username: '', encoding: 'utf-8', hostname: '', folder,
  key_file: '', jump_hosts: [], keepalive: 30, legacy_ssh: false, data_bits: 8, parity: 'none', stop_bits: 1, flow_control: 'none',
  dtr: true, rts: true, enter: 'CR', backspace: 'DEL', no_resize_notice: '', credential: '', login_username: '', login_password: '' });

module.exports = async h => {
  const a = h.assert;
  let folders = [];
  let createFails = false;
  const detail = () => ({ ok: true, new: true, original: '', fields: fieldsOf(folders.filter(f => f !== 'シリアル')[0] || ''), folders, credentials: [], safety: null,
    serial_ports: [] });
  const calls = installApi(h, {
    device_detail: async () => detail(),
    folder_add: async (parent, name) => {
      if (createFails) return { ok: false, code: 'invalid_input', message: 'フォルダの名前を入力してください' };
      folders = [...folders, name.trim()];
      return { ok: true, applied: true, changed: true, folders_added: [name.trim()] };
    },
    device_save: async (original, fields) => (fields.folder === ''
      ? { ok: false, code: 'invalid_input', message: '入力に誤りがあります', errors: { name: '機器名は空にできません', folder: 'フォルダは空にできません' } }
      : { ok: true, applied: true, changed: true }),
  });
  await h.ready();
  const options = () => h.el('dev-folder').children.map(child => [child.value, child.textContent]);

  // フォルダが1つも無い：選ぶ欄は「新しいフォルダ…」だけ。名前の欄と［フォルダを作成］が出る。勝手に作らない
  h.fire('device-add', 'click');
  await h.settle();
  a.equal(h.el('device-dialog').open, true);
  h.same(options(), [['', '新しいフォルダ…']]);
  a.equal(h.el('dev-new-folder').hidden, false);
  a.equal(h.el('dev-new-folder-create').textContent, 'フォルダを作成');
  a.equal(called(calls, 'folder_add').length, 0);

  // フォルダを作る前は保存できない（Python が断る。何をすればよいかが欄の下に出て、ほかの欄の誤りも一緒に出る）
  h.el('dev-name').value = 'sw-first';
  h.el('dev-host').value = '192.0.2.10';
  h.fire('dev-save', 'click');
  await h.settle();
  a.equal(h.el('device-dialog').open, true);
  a.equal(h.el('dev-error-name').textContent, '機器名は空にできません');
  a.equal(h.el('dev-error-folder').hidden, false);
  a.match(h.el('dev-error-folder').textContent, /フォルダを作成/);

  // 作れなかったとき：理由が出る。選ぶ欄は変わらない
  createFails = true;
  h.fire('dev-new-folder-create', 'click');
  await h.settle();
  a.equal(h.el('dev-error-folder').hidden, false);
  a.equal(h.el('dev-error-folder').textContent, 'フォルダの名前を入力してください');
  h.same(options(), [['', '新しいフォルダ…']]);
  createFails = false;

  // 名前を入れて作る：今のフォルダの追加の口（最上位。親は空）を呼ぶ。作ったフォルダが選ばれ、名前の欄は隠れる
  h.el('dev-new-folder-name').value = '機器';
  h.fire('dev-new-folder-create', 'click');
  await h.settle();
  h.same(called(calls, 'folder_add').pop().slice(1), ['', '機器']);
  h.same(options(), [['機器', '機器'], ['', '新しいフォルダ…']]);
  a.equal(h.el('dev-folder').value, '機器');
  a.equal(h.el('dev-new-folder').hidden, true);
  a.equal(h.el('dev-error-folder').hidden, true);
  a.equal(h.el('dev-name').value, 'sw-first');   // 書きかけの入力は消えない
  a.equal(h.el('device-dialog').open, true);

  // そのまま保存できる（保存の口に、作ったフォルダが入る）
  h.fire('dev-save', 'click');
  await h.settle();
  const saved = called(calls, 'device_save');
  a.equal(saved.length, 2);   // 1回目は断られた
  a.equal(saved[1][2].folder, '機器');
  a.equal(saved[1][2].name, 'sw-first');
  a.equal(h.el('device-dialog').open, false);

  // 「シリアル」だけのとき（初めての起動）：「シリアル」を勝手に選ばず、作る欄から始まる。「シリアル」も選べる
  folders = ['シリアル'];
  h.fire('device-add', 'click');
  await h.settle();
  h.same(options(), [['シリアル', 'シリアル'], ['', '新しいフォルダ…']]);
  a.equal(h.el('dev-folder').value, '');
  a.equal(h.el('dev-new-folder').hidden, false);
  h.fire('dev-save', 'click');   // 作る前に保存して理由が出ても、あるフォルダを選び直したら、その理由は消える（Windows の報告）
  await h.settle();
  a.equal(h.el('dev-error-folder').hidden, false);
  h.el('dev-folder').value = 'シリアル';
  h.fire('dev-folder', 'change');
  a.equal(h.el('dev-new-folder').hidden, true);
  a.equal(h.el('dev-error-folder').hidden, true);
  h.el('device-dialog').close();

  // フォルダがあるとき：最初のフォルダが選ばれ、作る欄は「新しいフォルダ…」を選んだときだけ出る
  folders = ['機器', '予備'];
  h.fire('device-add', 'click');
  await h.settle();
  a.equal(h.el('dev-new-folder').hidden, true);
  h.same(options(), [['機器', '機器'], ['予備', '予備'], ['', '新しいフォルダ…']]);
  a.equal(h.el('dev-folder').value, '機器');
  h.el('dev-folder').value = '';
  h.fire('dev-folder', 'change');
  a.equal(h.el('dev-new-folder').hidden, false);
  h.fire('dev-cancel', 'click');
  return { folders };
};
