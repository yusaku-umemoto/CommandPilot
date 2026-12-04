'use strict';
// 機器一覧：フォルダの右クリックのメニュー・機器を足す入口・ドラッグで整理（確認の窓を必ず通る）。

const { installApi, called } = require('./common');

const MOVE_ROWS = [{ label: '必ず承認「危険」', before_text: '必ず承認する（オン）', after_text: '必ず承認する（オン）', changed: false, lowered: false }];
const confirmFor = extra => ({ ok: true, applied: false, confirm: true, token: 'tok-1', items: [], lowerings: [], prompts: [],
  prompt_warning: '', move_note: '移すと変わることがあります', folder_moves: [], moves: [], ...extra });

const dataTransfer = () => ({ effectAllowed: '', dropEffect: '', types: [], setData(type) { this.types.push(type); } });

const rowOf = (h, path) => h.all('.cp-folder-row').find(el => el.dataset.path === path);
const deviceOf = (h, name) => h.all('.cp-device').find(el => el.dataset.name === name);
const blockOf = (h, path) => rowOf(h, path).parentNode;

module.exports = async h => {
  const a = h.assert;
  const detail = { ok: true, new: true, original: '', fields: { name: '', host: '', kind: 'ssh', port: 22, username: '', encoding: 'utf-8',
    hostname: '', folder: '東京', key_file: '', jump_hosts: [], keepalive: 30, legacy_ssh: false, data_bits: 8, parity: 'none', stop_bits: 1,
    flow_control: 'none', dtr: true, rts: true, enter: 'CR', backspace: 'DEL', credential: '', login_username: '', login_password: '' },
  folders: ['東京', '東京/本社', '大阪'], credentials: [], safety: null };
  const calls = installApi(h, {
    device_detail: async () => detail,
    device_save: async (original, fields) => confirmFor({ moves: [{ device: original, from: '東京', to: fields.folder, rows: MOVE_ROWS, lowered: false, changed: false }] }),
    folder_move: async (path, parent) => confirmFor({ folder_moves: [{ from: path, to: parent ? `${parent}/${path.split('/').pop()}` : path.split('/').pop(), device_count: 2 }],
      moves: [{ device: 'core1', from: '東京/本社', to: '大阪/本社', rows: MOVE_ROWS, lowered: false, changed: false }] }),
    protected_apply: async () => ({ ok: true, applied: true, items: 3, moved: [], folders_moved: [['東京', '大阪/東京']] }),
    folder_add: async () => ({ ok: true, applied: true, folders_added: ['大阪/新'] }),
  });
  await h.ready();
  const out = {};

  // ---- 機器を足す入口：機器一覧の枠の上の「機器を足す」。機器の窓が開く（フォルダの欄は選んでいるフォルダ）
  h.fire('device-add', 'click');
  await h.settle();
  a.equal(called(calls, 'device_detail').length, 1);
  a.equal(called(calls, 'device_detail')[0][1], '');
  a.equal(h.el('device-dialog').open, true);
  h.fire('dev-cancel', 'click');

  // ---- フォルダを右クリックしたメニュー：「この中に機器を足す」「フォルダを足す」
  const folderMenu = h.el('folder-menu');
  a.equal(folderMenu.hidden, true);
  rowOf(h, '大阪').dispatch('contextmenu', { clientX: 30, clientY: 40 });
  a.equal(folderMenu.hidden, false);
  a.equal(folderMenu.querySelectorAll('.cp-menu-item').map(i => i.textContent).join('|'), 'この中に機器を追加|フォルダを追加|機器一覧を取り込む…|名前変更|削除|フォルダの設定（AI・承認）');  // 2026-11-20：フォルダの操作は右クリックにまとめた
  h.fire('folder-menu-add-device', 'click');
  await h.settle();
  a.equal(folderMenu.hidden, true);
  a.equal(h.el('device-dialog').open, true);
  a.equal(h.el('dev-folder').value, '大阪');  // そのフォルダが、フォルダの欄に入っている
  a.equal(h.el('dev-title').textContent, '機器を追加');
  h.fire('dev-cancel', 'click');
  rowOf(h, '東京/本社').dispatch('contextmenu', { clientX: 30, clientY: 40 });
  h.fire('folder-menu-add-folder', 'click');
  a.equal(h.el('name-dialog').open, true);
  a.equal(h.el('name-title').textContent, 'フォルダを追加');
  a.match(h.el('name-prompt').textContent, /東京\/本社/);
  h.el('name-input').value = '新';
  h.fire('name-ok', 'click');
  await h.settle();
  h.same(called(calls, 'folder_add')[0].slice(1), ['東京/本社', '新']);  // そのフォルダの中に足す。今の口を使う
  a.equal(h.el('name-dialog').open, false);

  // ---- ドラッグ：機器を別のフォルダへ → 確認の窓（書かない）→ やめる
  const dragDevice = async (name, targetPath) => {
    const transfer = dataTransfer();
    deviceOf(h, name).dispatch('dragstart', { dataTransfer: transfer });
    const over = blockOf(h, targetPath).dispatch('dragover', { dataTransfer: dataTransfer() });
    const dropped = blockOf(h, targetPath).dispatch('drop', { dataTransfer: dataTransfer() });
    deviceOf(h, name).dispatch('dragend', {});
    await h.settle();
    return { transfer, over, dropped };
  };
  const first = await dragDevice('sw1', '大阪');
  a.deepEqual(first.transfer.types, ['application/x-commandpilot-drag']);  // text/plain は使わない
  a.equal(first.over.defaultPrevented2, true);
  h.same(called(calls, 'device_save')[0].slice(1), ['sw1', { folder: '大阪' }]);  // 機器を直す今の口に、フォルダの欄だけを渡す
  a.equal(h.el('protect-dialog').open, true);
  a.equal(h.el('protect-apply').textContent, '移す');
  a.match(h.el('protect-intro').textContent, /機器を移動します/);
  a.equal(called(calls, 'protected_apply').length, 0);  // 確認の窓の答えまで、書く口は呼ばない
  h.fire('protect-cancel', 'click');
  await h.settle();
  a.equal(h.el('protect-dialog').open, false);
  a.equal(called(calls, 'protected_apply').length, 0);  // 「やめる」では書かない
  a.match(h.el('devices-edit-message').textContent, /取り消しました/);

  // ドラッグ：機器を「移す」で確定する → 書く口が1回だけ呼ばれ、機器一覧を読み直す
  const trees = called(calls, 'device_tree').length;
  await dragDevice('osaka1', '東京/本社');
  h.fire('protect-apply', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_apply').length, 1);
  a.equal(called(calls, 'protected_apply')[0][1], 'tok-1');
  a.equal(called(calls, 'device_tree').length > trees, true);

  // 今いるフォルダ・最上位へは、機器を落とせない（口を呼ばない）
  const saves = called(calls, 'device_save').length;
  const same = await dragDevice('sw1', '東京');
  a.equal(same.over.defaultPrevented2, false);
  a.equal(same.dropped.defaultPrevented2, false);
  const blank = h.el('device-tree');
  deviceOf(h, 'sw1').dispatch('dragstart', { dataTransfer: dataTransfer() });
  a.equal(blank.dispatch('dragover', { dataTransfer: dataTransfer() }).defaultPrevented2, false);
  blank.dispatch('drop', { dataTransfer: dataTransfer() });
  deviceOf(h, 'sw1').dispatch('dragend', {});
  await h.settle();
  a.equal(called(calls, 'device_save').length, saves);

  // ---- フォルダをドラッグして別のフォルダの中へ → 確認の窓（フォルダの行・中の機器ごとの表）
  const dragFolder = async (path, targetPath) => {
    rowOf(h, path).dispatch('dragstart', { dataTransfer: dataTransfer() });
    const target = targetPath === '' ? h.el('device-tree') : blockOf(h, targetPath);
    const over = target.dispatch('dragover', { dataTransfer: dataTransfer() });
    const dropped = target.dispatch('drop', { dataTransfer: dataTransfer() });
    rowOf(h, path).dispatch('dragend', {});
    await h.settle();
    return { over, dropped };
  };
  const moved = await dragFolder('東京', '大阪');
  a.equal(moved.over.defaultPrevented2, true);
  h.same(called(calls, 'folder_move')[0].slice(1), ['東京', '大阪']);
  a.equal(h.el('protect-dialog').open, true);
  a.equal(h.el('protect-apply').textContent, '移す');
  a.match(h.el('protect-intro').textContent, /フォルダを移動します/);
  const folderLine = h.el('protect-folders').textContent;
  a.match(folderLine, /フォルダ 東京 → 大阪\/東京/);
  a.match(folderLine, /配下の機器：2 台/);
  a.match(folderLine, /移すと変わることがあります/);
  a.match(h.el('protect-moves').textContent, /機器 core1：東京\/本社 → 大阪\/本社/);  // 中の機器ごとの前と後の表
  h.fire('protect-cancel', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_apply').length, 1);  // 「やめる」では書かない（前の1回のまま）
  a.equal(h.el('protect-folders').children.length, 0);  // 窓を閉じたら、中身を残さない

  // 自分の下・今の親へは落とせない（画面でも落とせない。口を呼ばない）
  const moves = called(calls, 'folder_move').length;
  for (const [path, target] of [['東京', '東京'], ['東京', '東京/本社'], ['東京/本社', '東京/本社'], ['東京/本社', '東京']]) {
    const result = await dragFolder(path, target);
    a.equal(result.over.defaultPrevented2, false, `${path} → ${target}`);
    a.equal(result.dropped.defaultPrevented2, false, `${path} → ${target}`);
  }
  a.equal(called(calls, 'folder_move').length, moves);

  // 何も無い所（機器一覧の余白）へ落としたフォルダは、最上位へ移す。最上位のフォルダを余白へ落としても何もしない
  const top = await dragFolder('東京/本社', '');
  a.equal(top.over.defaultPrevented2, true);
  h.same(called(calls, 'folder_move')[moves].slice(1), ['東京/本社', '']);
  a.match(h.el('protect-folders').textContent, /フォルダ 東京\/本社 → 本社/);
  h.fire('protect-apply', 'click');
  await h.settle();
  a.equal(called(calls, 'protected_apply').length, 2);
  const noop = await dragFolder('大阪', '');
  a.equal(noop.over.defaultPrevented2, false);
  a.equal(called(calls, 'folder_move').length, moves + 1);

  // 移したフォルダを選んでいたら、選びを新しいパスに替える（afterEdit が folders_moved を見る）
  // 移したあとは、機器一覧を読み直す（device_tree が呼ばれる）
  out.folderMoves = called(calls, 'folder_move').map(call => call.slice(1));
  return out;
};

