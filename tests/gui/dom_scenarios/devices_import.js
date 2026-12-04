'use strict';
// REQ-78：機器一覧を取り込む。入口（フォルダの右クリックのメニュー・何も無いときの案内のボタン）→ ファイルを選ぶ → 確認（確認の口の引数・表示）→
// 機種が分からない行の選び方を変えると、選び方を付けてもう一度確認 → 「取り込む」は人が実際に押したときだけ札を渡す → 確認の窓が要るときは保護された設定の窓。

const { installApi, called } = require('./common');

const ROW = { name: 'core1', folder: '東京/tokyo', kind: 'ssh', host: '192.0.2.10', port: 22, platform: 'cisco-ios', credential: 'lab-admin' };

const preview = (platforms = {}, extra = {}) => ({
  ok: true, token: 'tok-import-1', can_import: true, ledger: true, folder: '東京', count: 1, add: [ROW], new_folders: ['東京/tokyo'], skipped: [],
  existing: [], not_imported: [{ row: 3, name: 'con1', reason_code: 'console', reason: '接続方式が console の行は取り込みません' }],
  unknown_platform: [{ row: 4, name: 'unk1', platform: 'junos', chosen: platforms['4'] || '' }],
  unused_columns: ['hostname', 'model'], secret_columns: ['password'],
  missing_credentials: [{ name: 'lab-admin', devices: ['core1'], message: '認証情報『lab-admin』が CommandPilot に登録されていません（パスワードは各ソフトの保管庫に別々に登録します）' }],
  credentials_checked: true, errors: [], ...extra,
});

const textsOf = (h, selector) => h.all(selector).map(el => el.textContent);
const rowOf = (h, path) => h.all('.cp-folder-row').find(el => el.dataset.path === path);

module.exports = async h => {
  const a = h.assert;
  let folders = [];
  const protect = { ok: true, applied: false, confirm: true, token: 'tok-protect', items: [], lowerings: [], prompts: [], prompt_warning: '',
    move_note: '', folder_moves: [], moves: [] };
  let chosenPath = '/tmp/ledger.csv';
  let importResult = { ok: true, applied: true, imported: 1, folders_created: 1, items: 0 };
  const calls = installApi(h, {
    device_tree: async () => ({ ok: true, folders }),
    devices_import_choose_file: async () => ({ ok: true, path: chosenPath }),
    devices_import_preview: async request => preview(request.platforms),
    devices_import: async () => importResult,
    protected_apply: async () => ({ ok: true, applied: true, items: 0 }),
  });
  await h.ready();

  // 空のときの案内：「機器を追加」の次に「機器一覧を取り込む…」。取り込む先の初めの値は空
  const buttons = () => h.all('#device-tree button').map(c => c.textContent);
  h.same(buttons(), ['機器を追加', '機器一覧を取り込む…']);
  h.all('#device-tree button').find(c => c.textContent === '機器一覧を取り込む…').click();
  await h.settle();
  a.equal(h.el('import-dialog').open, true);
  a.equal(h.el('import-folder').value, '');
  a.equal(h.el('import-apply').disabled, true);   // 確認する前は取り込めない
  h.fire('import-cancel', 'click');
  a.equal(h.el('import-dialog').open, false);

  // 絞り込みのせいで空のときは、案内に取り込みのボタンを出さない
  h.el('device-filter').value = 'zzz';
  h.fire('device-filter', 'input');
  await h.settle();
  h.same(buttons(), ['絞り込みを消す']);
  h.el('device-filter').value = '';
  h.fire('device-filter', 'input');
  await h.settle();

  // フォルダの右クリックのメニュー：取り込む先の初めの値は、そのフォルダ
  folders = [{ name: '東京', path: '東京', command_count: 0, devices: [], children: [] }];
  h.fire('device-filter', 'input');
  await h.settle();
  rowOf(h, '東京').dispatch('contextmenu', { clientX: 30, clientY: 40 });
  a.equal(h.el('folder-menu').hidden, false);
  a.ok(textsOf(h, '#folder-menu .cp-menu-item').includes('機器一覧を取り込む…'));
  h.fire('folder-menu-import', 'click');
  await h.settle();
  a.equal(h.el('import-dialog').open, true);
  a.equal(h.el('import-folder').value, '東京');
  a.equal(h.el('folder-menu').hidden, true);
  h.same(h.el('import-folder-list').children.map(o => o.value), ['東京']);   // 今あるフォルダが候補に出る

  // ファイルを選ぶ → 確認の口の引数
  h.fire('import-choose', 'click');
  await h.settle();
  a.equal(h.el('import-file').value, '/tmp/ledger.csv');
  h.fire('import-check', 'click');
  await h.settle();
  const first = called(calls, 'devices_import_preview');
  a.equal(first.length, 1);
  h.same(first[0].slice(1), [{ file: '/tmp/ledger.csv', folder: '東京', platforms: {} }]);
  const view = h.el('import-view').textContent;
  a.match(view, /UnisonPilot の台帳として読みます/);
  a.match(view, /取り込む機器（1 台）/);
  a.match(view, /core1/);
  a.match(view, /作るフォルダ（1）/);
  a.match(view, /入らない行（1）/);
  a.match(view, /3 行目  con1/);
  a.match(view, /使わない列（2）/);
  a.match(view, /読まなかった列/);
  a.match(view, /認証情報『lab-admin』が CommandPilot に登録されていません/);
  a.equal(h.el('import-apply').disabled, false);

  // 機種の選び方を変えると、選び方を付けてもう一度確認する（行の番号 → 機種）
  const select = h.el('import-view').querySelectorAll('select')[0];
  h.same(select.children.map(o => o.value), ['', 'linux', 'cisco-ios']);
  a.match(select.children[0].textContent, /取り込まない（既定）/);
  select.value = 'cisco-ios';
  select.dispatch('change');
  await h.settle();
  const second = called(calls, 'devices_import_preview');
  a.equal(second.length, 2);
  h.same(second[1].slice(1), [{ file: '/tmp/ledger.csv', folder: '東京', platforms: { 4: 'cisco-ios' } }]);
  const again = h.el('import-view').querySelectorAll('select')[0];
  a.equal(again.value, 'cisco-ios');   // 選んだ機種が残る
  // 「確認する」を押し直すと、前の選び方は持ち越さない
  h.fire('import-check', 'click');
  await h.settle();
  h.same(called(calls, 'devices_import_preview')[2].slice(1), [{ file: '/tmp/ledger.csv', folder: '東京', platforms: {} }]);

  // 確認のあとに取り込む先を書き換えると、古い確認は使えない：札を捨て、機種の選び方を空にし、表を消し、「取り込む」を押せなくする
  const previewsBefore = called(calls, 'devices_import_preview').length;
  a.equal(h.el('import-apply').disabled, false);
  h.el('import-folder').value = '大阪';
  h.fire('import-folder', 'input');
  a.equal(h.el('import-apply').disabled, true);
  a.equal(h.el('import-view').children.length, 0);
  a.match(h.el('import-message').textContent, /もう一度［確認する］を押してください/);
  h.fire('import-apply', 'click', { trusted: true });   // 札も無いので、人が押しても取り込みの口は呼ばない
  await h.settle();
  a.equal(called(calls, 'devices_import').length, 0);
  h.fire('import-check', 'click');   // 押し直すと、今の欄の値で確認し、前の機種の選び方は持ち越さない
  await h.settle();
  const rechecked = called(calls, 'devices_import_preview');
  h.same(rechecked[rechecked.length - 1].slice(1), [{ file: '/tmp/ledger.csv', folder: '大阪', platforms: {} }]);
  a.equal(h.el('import-apply').disabled, false);
  // ファイルを選び直したときも同じ（別のファイルの行の番号に、前の機種の選び方が当たらない）
  chosenPath = '/tmp/other.csv';
  h.fire('import-choose', 'click');
  await h.settle();
  a.equal(h.el('import-file').value, '/tmp/other.csv');
  a.equal(h.el('import-apply').disabled, true);
  a.equal(h.el('import-view').children.length, 0);
  h.el('import-folder').value = '東京';
  chosenPath = '/tmp/ledger.csv';
  h.fire('import-choose', 'click');
  await h.settle();
  h.fire('import-check', 'click');
  await h.settle();
  a.equal(called(calls, 'devices_import_preview').length > previewsBefore, true);
  a.equal(h.el('import-apply').disabled, false);

  // 作られたクリック（JavaScript から作った、isTrusted が偽のもの）では取り込まない
  h.fire('import-apply', 'click');
  await h.settle();
  a.equal(called(calls, 'devices_import').length, 0);
  a.equal(h.el('import-dialog').open, true);

  // 人が実際に押したとき：確認で受けた札を渡す。書けたら閉じて、「N 台を取り込みました」を出す
  h.fire('import-apply', 'click', { trusted: true });
  await h.settle();
  const imported = called(calls, 'devices_import');
  a.equal(imported.length, 1);
  a.equal(imported[0][1], 'tok-import-1');
  a.equal(h.el('import-dialog').open, false);
  a.match(h.el('devices-edit-message').textContent, /1 台を取り込みました（フォルダ 1 個を作りました）/);
  a.ok(called(calls, 'device_tree').length >= 3);   // 機器一覧を読み直す

  // 確認の窓が要る計画になったときは、保護された設定の確認の窓を開く（書くのはそこで押したときだけ）
  importResult = { ...protect };
  h.fire('folder-menu-import', 'click');
  await h.settle();
  h.fire('import-file', 'input');
  h.el('import-file').value = '/tmp/ledger.csv';
  h.fire('import-check', 'click');
  await h.settle();
  h.fire('import-apply', 'click', { trusted: true });
  await h.settle();
  a.equal(h.el('protect-dialog').open, true);
  a.equal(called(calls, 'protected_apply').length, 0);
  h.fire('protect-apply', 'click');
  await h.settle();
  h.same(called(calls, 'protected_apply')[0].slice(1), ['tok-protect']);

  // 取り込めないとき（エラー）：札が無く、「取り込む」は押せない。理由が出る。確認の口の失敗は窓の中に出す
  h.fire('folder-menu-import', 'click');
  await h.settle();
  h.api.devices_import_preview = async () => ({ ...preview(), token: null, can_import: false, count: 0, add: [],
    errors: [{ row: 2, column: 'port', message: 'ポートが誤りです' }] });
  h.el('import-file').value = '/tmp/ledger.csv';
  h.fire('import-check', 'click');
  await h.settle();
  a.match(h.el('import-view').textContent, /エラー（1。直すまで取り込めません）/);
  a.match(h.el('import-view').textContent, /2 行目 port: ポートが誤りです/);
  a.equal(h.el('import-apply').disabled, true);
  h.api.devices_import_preview = async () => ({ ok: false, code: 'table_error', message: 'CSV として読めません' });
  h.fire('import-check', 'click');
  await h.settle();
  a.equal(h.el('import-message').textContent, 'CSV として読めません');
  a.equal(h.el('import-view').children.length, 0);
  return { imports: called(calls, 'devices_import').length };
};
