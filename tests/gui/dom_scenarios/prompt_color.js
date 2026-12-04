'use strict';
// 端末のプロンプトの色（REQ-82 件33）：表示の直前に、プロンプトの形の行のプロンプトの部分だけに色の指定を足す。
// 機器が色を付けた行・ふつうの出力は触らない。オフなら付けない。描いた文字の数（Python の数）・端末へ送る口・貼り付けの口には色の指定が入らない。

const { installApi, called, DISPLAY, EXTRA } = require('./common');

const ESC = '\x1b';
const CLOSE = `${ESC}[22;39m`;

const STAGES = [{ value: 'manual', label: '手動', description: '' }, { value: 'semi_auto', label: '半自動', description: '' }, { value: 'auto', label: '自動', description: '' }];
const SAFETY = [
  { setting: 'safety.approval_stage', label: '承認の段階', value: 'semi_auto', file: 'semi_auto', saved: 'semi_auto', pending: false },
  { setting: 'safety.host_key_auto_accept', label: 'ホスト鍵の自動許可', value: false, file: false, saved: false, pending: false },
];

module.exports = async h => {
  const a = h.assert;
  let display = { ...DISPLAY, scrollback_lines: 2000, cursor_style: 'block', prompt_color_enabled: true, prompt_color: 'cyan', character: false };
  const calls = installApi(h, {
    app_info: async () => ({ ok: true, display: { ...DISPLAY, prompt_color_enabled: true, prompt_color: 'cyan' },
      comfort_extra: EXTRA, can_connect: true, manual_edit_count: 0, audit_problem: '', detection_error: '' }),
    settings_view: async () => ({ ok: true, display, comfort_extra: EXTRA, stages: STAGES, manual_edits: [], audit_problem: '', detection_error: '', font_choices: ['Menlo'], safety: SAFETY }),
    comfort_save: async values => { display = { ...display, ...values, font_stack: 'monospace', default_fonts: ['Menlo'] }; return { ok: true, display }; },
    paste: async () => ({ ok: true, confirm: false }),
    input_action: async () => ({ ok: true, action: 'paste' }),
  });
  await h.ready();
  h.el('host').value = '127.0.0.1';
  h.el('port').value = '2323';
  h.el('kind').value = 'telnet';
  h.fire('connect-form', 'submit');
  await h.settle();
  const term = h.Terminal.all[0];
  let sentChars = 0;   // Python が数えた文字の数の合計（色の指定を足した分は含まない）
  const send = async (text, chars = text.length) => {
    sentChars += chars;
    term.written.length = 0;
    h.receive({ type: 'output', gen: 1, text, chars, end: chars });
    await h.settle();
    return term.written.join('');
  };
  const colored = prompt => `\x1b[1;38;2;79;193;233m${prompt}${CLOSE}`;

  // Cisco と Linux のプロンプトの形：プロンプトの部分だけに色が付く（あとの文字・前の文字は触らない）
  a.equal(await send('\r\nC1000#'), `\r\n${colored('C1000#')}`);
  a.equal(await send('\r\nR1>show version'), `\r\n${colored('R1>')}show version`);
  a.equal(await send('\r\nR1(config-if)#'), `\r\n${colored('R1(config-if)#')}`);
  a.equal(await send('\r\nuser@host:~$ '), `\r\n${colored('user@host:~$')} `);
  a.equal(await send('\r\nroot@host:/etc# ls'), `\r\n${colored('root@host:/etc#')} ls`);
  a.equal(await send('\r\n[user@host ~]$ '), `\r\n${colored('[user@host ~]$')} `);
  a.equal(await send('\r\nbash-5.1$ '), `\r\n${colored('bash-5.1$')} `);

  // ふつうの出力の行・プロンプトの形ではない行は、そのまま
  const plain = 'Building configuration...\r\n  Current configuration : 1234 bytes\r\nversion 15.2\r\n';
  a.equal(await send(plain), plain);
  a.equal(await send('\r\nthis is a very long line ' + 'x'.repeat(130) + '#'), '\r\nthis is a very long line ' + 'x'.repeat(130) + '#');   // 128 文字を超えた行
  a.equal(await send('\r\nuser@host:~$ ls\r\nfile1  file2\r\n'), `\r\n${colored('user@host:~$')} ls\r\nfile1  file2\r\n`);   // 出力の行は触らない

  // 機器が色を付けた行（色の指定・カーソルの動きが混じった行）は、そのまま
  const device = `\r\n${ESC}[01;32muser@host${ESC}[00m:${ESC}[01;34m~${ESC}[00m$ `;
  a.equal(await send(device), device);
  const moved = `\r\nuser@host:~${ESC}[2K$ `;
  a.equal(await send(moved), moved);
  const oneLineThenPrompt = `${ESC}[0mC1000#`;   // 行の頭に色の指定がある行は、行ごと触らない
  a.equal(await send(`\r\n${oneLineThenPrompt}`), `\r\n${oneLineThenPrompt}`);

  // 題名の指定（ESC ] … BEL）は飛ばして見る：行の中身としては数えない
  const title = `${ESC}]0;user@host${String.fromCharCode(7)}`;
  a.equal(await send(`\r\n${title}user@host:~$ `), `\r\n${title}${colored('user@host:~$')} `);

  // 新しい bash（5.1 以降）は、プロンプトの前に貼り付けのモード（ESC [ ? 2004 h）と題名の指定を毎回送る。色の指定ではないので、行は飛ばさず色を付ける
  const bracketed = `${ESC}[?2004h${title}user@web01:~$ `;
  a.equal(await send(`\r\n${bracketed}`), `\r\n${ESC}[?2004h${title}${colored('user@web01:~$')} `);
  a.equal(await send(`\r\n${ESC}[?2004h[user@web01 ~]$ `), `\r\n${ESC}[?2004h${colored('[user@web01 ~]$')} `);
  // コマンドを打った後：ESC [ ? 2004 l と \r の後の出力の行は触らず、次のプロンプトに色が付く
  const afterCommand = `ls\r\n${ESC}[?2004l\rfile1  file2\r\n${ESC}[?2004h${title}user@web01:~$ `;
  a.equal(await send(afterCommand), `ls\r\n${ESC}[?2004l\rfile1  file2\r\n${ESC}[?2004h${title}${colored('user@web01:~$')} `);
  // 色の指定・カーソルの動きは、今までどおり行を飛ばす（私的なモードの切り替えと混ざっても）
  const mixed = `\r\n${ESC}[?2004h${ESC}[01;32muser@web01${ESC}[00m:~$ `;
  a.equal(await send(mixed), mixed);
  // 私的なモードの切り替えが2つに分かれたプロンプトの間に入っても、揃ったときに行の頭から書き直す
  a.equal(await send('\r\nuser@web01:~'), '\r\nuser@web01:~');
  a.equal(await send('$ '), `\r${colored('user@web01:~$')} `);

  // 2つに分かれて届いたプロンプト：1つ目はそのまま、2つ目で揃ったとき、行の頭（\r）から色付きで書き直す
  a.equal(await send('\r\nR1(config'), '\r\nR1(config');
  a.equal(await send('-if)#'), `\r${colored('R1(config-if)#')}`);
  a.equal(await send(' '), ' ');   // 1つの行に色を付けるのは1回だけ
  a.equal(await send('\r\nC10'), '\r\nC10');
  a.equal(await send('00#show'), `\r${colored('C1000#')}show`);
  // 行が折り返している（文字の幅が桁の数以上）ときは、書き直さない
  term.cols = 8;
  a.equal(await send('\r\nR1(conf'), '\r\nR1(conf');
  a.equal(await send('ig)#'), 'ig)#');
  term.cols = 100;
  // 行の頭が \r ではなく \n だけで始まった行は、前の塊が付いた位置から書き直さない（行の頭がずれているかもしれない）
  a.equal(await send('\nR1(config'), '\nR1(config');
  a.equal(await send(')#'), ')#');

  // 描いた文字の数は、Python が数えた数のまま（色の指定は数えない）
  a.equal(await send('\r\nC1000#', 8), '\r\n' + colored('C1000#'));
  await h.settle(8);
  const done = called(calls, 'display_done');
  a.equal(done.length >= 1, true);
  a.equal(done.reduce((sum, call) => sum + call[1], 0), sentChars);   // 返した数の合計は、Python の数の合計と同じ
  a.equal(done.every(call => call[2] === 1), true);

  // 端末へ送る口・貼り付けの口には、色の指定が入らない
  term.dataHandler('show version\r');
  await h.settle(8);
  const sent = called(calls, 'send_input').map(call => call[2]).join('');
  a.equal(sent.includes(ESC), false);
  a.equal(sent.includes('show version'), true);
  term.keyHandler({ type: 'keydown', key: 'v', ctrlKey: true, metaKey: false, altKey: false, shiftKey: false, isComposing: false, keyCode: 86, preventDefault() {} });
  await h.settle(8);
  for (const call of [...called(calls, 'paste'), ...called(calls, 'paste_clipboard')]) a.equal(JSON.stringify(call).includes('[1;38;2'), false);

  // 設定の「表示とキー」：色の名前を変えて保存すると、これから出る行に効く（すでに出た行はそのまま）。ライトの配色では、ライト用の値になる。オフでは付かない
  h.fire('settings-open', 'click');
  await h.settle();
  a.equal(h.el('display-prompt-color').checked, true);
  a.equal(h.el('display-prompt-color-name').value, 'cyan');
  const saveWith = async (changes) => {
    for (const [id, value] of Object.entries(changes)) {
      if (typeof value === 'boolean') h.el(id).checked = value; else h.el(id).value = value;
      h.fire(id, 'change');
    }
    h.fire('settings-save-all', 'click');
    await h.settle(8);
  };
  await saveWith({ 'display-prompt-color-name': 'green' });
  const saved = called(calls, 'comfort_save').slice(-1)[0][1];
  a.equal(saved.prompt_color, 'green');
  a.equal(saved.prompt_color_enabled, true);
  a.equal(await send('\r\nR1#'), `\r\n\x1b[1;38;2;126;200;80mR1#${CLOSE}`);   // green（ダーク）#7ec850
  await saveWith({ 'display-color': 'light', 'display-prompt-color-name': 'cyan' });
  a.equal(await send('\r\nR1#'), `\r\n\x1b[1;38;2;0;115;158mR1#${CLOSE}`);   // cyan（ライト）#00739e
  await saveWith({ 'display-prompt-color': false });
  a.equal(called(calls, 'comfort_save').slice(-1)[0][1].prompt_color_enabled, false);
  a.equal(await send('\r\nC1000#'), '\r\nC1000#');   // オフ：何もせずそのまま書く
  a.equal(await send('\r\nR1(config'), '\r\nR1(config');
  a.equal(await send(')#'), ')#');
  return { offPlain: true };
};
