'use strict';
// REQ-95 件45：機器一覧を取り込む入口は、フォルダの右クリック・空いた所の右クリック・見出しの［＋］の3つ。［＋］はキーボードだけで使える（Enter・↑↓・Home・End・Esc）。
// 取り込みの画面の［ひな形を保存…］は、保存先を選ぶ口（devices_template_save。引数なし）を呼び、保存先を知らせて「取り込むファイル」の欄に入れる。値はすべて架空。

const { installApi, called } = require('./common');

module.exports = async h => {
  const a = h.assert;
  let templateResult = { ok: true, path: '/tmp/commandpilot-devices-template.xlsx', kind: 'xlsx' };
  const calls = installApi(h, { devices_template_save: async () => templateResult });
  await h.ready();
  const out = {};
  const dialog = h.el('import-dialog');
  const treeMenu = h.el('tree-menu');
  const plus = h.el('devices-add');
  const itemTexts = menu => menu.querySelectorAll('.cp-menu-item').map(e => e.textContent);
  const focusedIn = menu => menu.querySelectorAll('.cp-menu-item').filter(e => e.focused === true).map(e => e.id);
  const clearFocus = menu => { for (const item of menu.querySelectorAll('.cp-menu-item')) item.focused = false; plus.focused = false; };
  const closeImport = () => { h.fire('import-cancel', 'click'); a.equal(dialog.open, false); };
  const key = (el, name) => el.dispatch('keydown', { key: name });

  // ---- 入口1：フォルダの右クリック（今までどおり。取り込む先の初めの値はそのフォルダ）
  const row = path => h.all('.cp-folder-row').find(e => e.dataset.path === path);
  row('東京').dispatch('contextmenu', { clientX: 30, clientY: 40 });
  a.equal(h.el('folder-menu').hidden, false);
  h.fire('folder-menu-import', 'click');
  await h.settle();
  a.equal(dialog.open, true);
  a.equal(h.el('import-folder').value, '東京');
  closeImport();

  // ---- 入口2：機器一覧の空いた所の右クリック（取り込む先の初めの値は空）
  const tree = h.el('device-tree');
  tree.dispatch('contextmenu', { clientX: 20, clientY: 500 });
  a.equal(treeMenu.hidden, false);
  h.same(itemTexts(treeMenu), ['機器を追加', 'フォルダを追加', '機器一覧を取り込む…']);
  h.fire('tree-menu-import', 'click');
  await h.settle();
  a.equal(dialog.open, true);
  a.equal(h.el('import-folder').value, '');
  a.equal(treeMenu.hidden, true);   // 項目を選んだらメニューは閉じる
  closeImport();
  // 機器・フォルダの上の右クリックは、空いた所のメニューを出さない
  row('東京').dispatch('contextmenu', { clientX: 30, clientY: 40 });
  a.equal(treeMenu.hidden, true);
  h.document.dispatch('pointerdown', {});
  a.equal(h.el('folder-menu').hidden, true);
  out.menuEntry = true;

  // ---- 入口3：見出しの［＋］（［?］の隣）
  const title = h.all('.cp-devices-title')[0];
  const titleIds = title.children.map(e => e.id || e.className);
  a.ok(titleIds.indexOf('devices-add') > titleIds.findIndex(id => String(id).includes('cp-help')));   // ［?］の後
  a.equal(title.children.findIndex(e => e.id === 'devices-add') - title.children.findIndex(e => String(e.className).includes('cp-help')), 1);   // すぐ隣
  a.equal(plus.getAttribute('aria-haspopup'), 'menu');
  a.equal(plus.getAttribute('aria-controls'), 'tree-menu');
  a.equal(plus.getAttribute('aria-expanded'), 'false');
  a.equal(treeMenu.id, 'tree-menu');
  a.ok(h.el('devices-help').textContent.includes('［＋］'));   // ［?］の説明に［＋］のこと
  plus.click();   // Enter・Space もブラウザが click にする
  a.equal(treeMenu.hidden, false);
  a.equal(plus.getAttribute('aria-expanded'), 'true');
  h.same(itemTexts(treeMenu), ['機器を追加', 'フォルダを追加', '機器一覧を取り込む…']);
  h.same(focusedIn(treeMenu), ['tree-menu-add-device']);   // 最初の項目にフォーカス
  // ↑↓・Home・End で項目を移る（端では回る）
  const items = treeMenu.querySelectorAll('.cp-menu-item');
  clearFocus(treeMenu);
  const down = key(items[0], 'ArrowDown');
  a.equal(down.defaultPrevented2, true);
  h.same(focusedIn(treeMenu), ['tree-menu-add-folder']);
  clearFocus(treeMenu);
  key(items[1], 'ArrowDown');
  h.same(focusedIn(treeMenu), ['tree-menu-import']);
  clearFocus(treeMenu);
  key(items[2], 'ArrowDown');
  h.same(focusedIn(treeMenu), ['tree-menu-add-device']);   // 最後の次は最初
  clearFocus(treeMenu);
  key(items[0], 'ArrowUp');
  h.same(focusedIn(treeMenu), ['tree-menu-import']);   // 最初の前は最後
  clearFocus(treeMenu);
  key(items[2], 'ArrowUp');
  h.same(focusedIn(treeMenu), ['tree-menu-add-folder']);
  clearFocus(treeMenu);
  key(items[1], 'End');
  h.same(focusedIn(treeMenu), ['tree-menu-import']);
  clearFocus(treeMenu);
  key(items[2], 'Home');
  h.same(focusedIn(treeMenu), ['tree-menu-add-device']);
  clearFocus(treeMenu);
  key(items[0], 'Tab');   // ほかのキーは何もしない
  h.same(focusedIn(treeMenu), []);
  // Esc で閉じ、フォーカスは［＋］に戻る
  clearFocus(treeMenu);
  h.document.dispatch('keydown', { key: 'Escape' });
  a.equal(treeMenu.hidden, true);
  a.equal(plus.getAttribute('aria-expanded'), 'false');
  a.equal(plus.focused, true);
  // もう一度押すと閉じる（開いているときの［＋］）
  plus.click();
  a.equal(treeMenu.hidden, false);
  plus.click();
  a.equal(treeMenu.hidden, true);
  a.equal(plus.getAttribute('aria-expanded'), 'false');
  // ↓キーでも開ける
  const arrow = key(plus, 'ArrowDown');
  a.equal(arrow.defaultPrevented2, true);
  a.equal(treeMenu.hidden, false);
  h.same(focusedIn(treeMenu), ['tree-menu-add-device']);
  h.document.dispatch('keydown', { key: 'Escape' });
  // 右クリックで開いたメニューを Esc で閉じても、［＋］へはフォーカスを移さない
  clearFocus(treeMenu);
  tree.dispatch('contextmenu', { clientX: 20, clientY: 500 });
  a.equal(plus.getAttribute('aria-expanded'), 'false');
  h.document.dispatch('keydown', { key: 'Escape' });
  a.equal(treeMenu.hidden, true);
  a.equal(plus.focused, false);
  // メニューの外を押したら閉じる
  plus.click();
  h.document.dispatch('pointerdown', {});
  a.equal(treeMenu.hidden, true);
  a.equal(plus.getAttribute('aria-expanded'), 'false');
  // ［＋］から「機器一覧を取り込む…」→ 取り込みの画面（取り込む先の初めの値は空）
  plus.click();
  h.fire('tree-menu-import', 'click');
  await h.settle();
  a.equal(dialog.open, true);
  a.equal(h.el('import-folder').value, '');
  a.equal(treeMenu.hidden, true);
  a.equal(plus.getAttribute('aria-expanded'), 'false');
  out.plus = true;

  // 他のメニューにも ↑↓ が効く（機器一覧のフォルダのメニュー）
  closeImport();
  row('東京').dispatch('contextmenu', { clientX: 30, clientY: 40 });
  const folderItems = h.el('folder-menu').querySelectorAll('.cp-menu-item');
  clearFocus(h.el('folder-menu'));
  key(folderItems[0], 'End');
  h.same(focusedIn(h.el('folder-menu')), ['folder-menu-settings']);
  h.document.dispatch('keydown', { key: 'Escape' });

  // ---- ［ひな形を保存…］（取り込みの画面）
  row('東京').dispatch('contextmenu', { clientX: 30, clientY: 40 });
  h.fire('folder-menu-import', 'click');
  await h.settle();
  a.equal(dialog.open, true);
  const templateButton = h.el('import-template');
  a.equal(templateButton.textContent, 'ひな形を保存…');
  a.ok(h.el('import-template-note').textContent.includes('ひな形'));
  h.same(h.all('#import-dialog .cp-setting-row')[0].children.filter(e => e.tagName === 'BUTTON').map(e => e.id), ['import-choose', 'import-template']);   // ［ファイルを選ぶ…］の隣
  templateButton.click();
  await h.settle();
  const saveCalls = called(calls, 'devices_template_save');
  a.equal(saveCalls.length, 1);
  a.equal(saveCalls[0].length, 1);   // 引数なし（保存先のパスは Python の中だけで持つ。画面からパスは渡さない）
  a.equal(h.el('import-file').value, '/tmp/commandpilot-devices-template.xlsx');   // 取り込むファイルの欄にも入る
  a.ok(h.el('import-message').textContent.includes('/tmp/commandpilot-devices-template.xlsx'));   // 保存先を知らせる
  a.equal(h.el('import-message').className.includes('error'), false);
  // 選ばずに閉じたら何もしない（欄も知らせも変わらない）
  h.el('import-file').value = '/tmp/mine.csv';
  h.el('import-message').textContent = '前の知らせ';
  templateResult = { ok: true, path: null };
  templateButton.click();
  await h.settle();
  a.equal(h.el('import-file').value, '/tmp/mine.csv');
  a.equal(h.el('import-message').textContent, '前の知らせ');
  // 窓が開けない・同じ名前がある・書けない：理由を出して、欄は変えない
  templateResult = { ok: false, code: 'template_error', message: '同じ名前のファイルがあるので書きません（上書きしません）: t.xlsx' };
  templateButton.click();
  await h.settle();
  a.equal(h.el('import-message').textContent, templateResult.message);
  a.equal(h.el('import-message').className.includes('error'), true);
  a.equal(h.el('import-file').value, '/tmp/mine.csv');
  templateResult = { ok: false, code: 'unavailable', message: '保存先を選ぶダイアログを開けません。ターミナルの commandpilot-cli devices template <ファイル> でひな形を書けます' };
  templateButton.click();
  await h.settle();
  a.ok(h.el('import-message').textContent.includes('devices template'));
  // 開いていないとき（閉じたあと）に返ってきた答えは、何も書き換えない
  templateResult = { ok: true, path: '/tmp/late.xlsx', kind: 'xlsx' };
  templateButton.click();
  closeImport();
  await h.settle();
  a.equal(h.el('import-file').value, '/tmp/mine.csv');
  out.template = true;
  return out;
};
