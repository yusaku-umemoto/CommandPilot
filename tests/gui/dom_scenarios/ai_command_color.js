'use strict';
// AI 用シェルの仮のプロンプトと、AI が送ったコマンドの行の色（REQ-85 件6）：端末に描く直前の表示用の文字だけに色の指定を足す。
// AI の番の間だけ、色付きのプロンプトの後ろの同じ行の文字を橙にする。AI の番の外で人が打った行・制御文字が混じった行は橙にしない。
// 描いた文字の数（Python の数）・機器へ送る口・貼り付けの口には、色の指定が入らない。

const { installApi, called } = require('./common');

const ESC = '\x1b';
const CLOSE = `${ESC}[22;39m`;
const PROMPT = `${ESC}[1;38;2;79;193;233m`;   // cyan（ダーク）#4fc1e9
const colored = prompt => `${PROMPT}${prompt}${CLOSE}`;
const orange = text => `${ESC}[38;2;255;158;100m${text}${ESC}[39m`;   // #ff9e64（ダーク）

module.exports = async h => {
  const a = h.assert;
  const calls = installApi(h, { paste: async () => ({ ok: true, confirm: false }) });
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
  const aiTurn = async on => { h.receive({ type: 'title', gen: 1, title: 'T1', ai_turn: on }); await h.settle(); };

  // AI 用シェルの仮のプロンプト（CPSH＋16進8桁＋$）に、プロンプトの色が付く（AI の番でなくても）
  a.equal(await send('\r\nCPSH3936a82a$ '), `\r\n${colored('CPSH3936a82a$')} `);
  a.equal(await send('\r\nCPSHzzzzzzzz$ '), '\r\nCPSHzzzzzzzz$ ');   // 形が違えば付けない
  a.equal(await send('\r\nCPSH3936a82$ '), '\r\nCPSH3936a82$ ');     // 8桁ではない

  // AI の番の外：人が打った行には、橙が付かない
  a.equal(await send('\r\nR1#show version\r\n'), `\r\n${colored('R1#')}show version\r\n`);
  a.equal(await send('\r\nCPSH3936a82a$ ls -l\r\n'), `\r\n${colored('CPSH3936a82a$')} ls -l\r\n`);

  // AI の番の間：色付きのプロンプトの後ろの、同じ行の文字（AI が送ったコマンドの表示）が橙になる
  await aiTurn(true);
  a.equal(await send('\r\nCPSH3936a82a$ ls -l\r\n'), `\r\n${colored('CPSH3936a82a$')}${orange(' ls -l')}\r\n`);
  a.equal(await send('\r\nR1#show version\r\n'), `\r\n${colored('R1#')}${orange('show version')}\r\n`);
  // 出力の行（プロンプトの形ではない行）は橙にしない
  a.equal(await send('total 0\r\n-rw-r--r-- 1 u g 0 file\r\n'), 'total 0\r\n-rw-r--r-- 1 u g 0 file\r\n');
  // 分かれて届いても、同じ行の続きは橙になる。改行で行は終わる
  a.equal(await send('\r\nCPSH3936a82a$'), `\r\n${colored('CPSH3936a82a$')}`);
  a.equal(await send(' show'), orange(' show'));
  a.equal(await send(' version'), orange(' version'));
  a.equal(await send('\r\n'), '\r\n');
  a.equal(await send('Cisco IOS Software\r\n'), 'Cisco IOS Software\r\n');

  // 行の頭へ戻る文字（\r）で行は終わる：機器が折り返して行の頭に戻した後ろには、色が付かない
  a.equal(await send('\r\nR1#show running-config'), `\r\n${colored('R1#')}${orange('show running-config')}`);
  a.equal(await send('\rwrapped text'), '\rwrapped text');

  // 制御文字や機器が付けた色が出てきたら、その行の橙は止まる
  a.equal(await send('\r\nR1#'), `\r\n${colored('R1#')}`);
  a.equal(await send('ab'), orange('ab'));
  a.equal(await send(`${ESC}[K`), `${ESC}[K`);
  a.equal(await send('cd'), 'cd');
  a.equal(await send('\r\nR1#'), `\r\n${colored('R1#')}`);
  a.equal(await send('x\x08'), 'x\x08');
  a.equal(await send('y'), 'y');
  a.equal(await send(`\r\n${ESC}[0mR1#show`), `\r\n${ESC}[0mR1#show`);   // 機器が色を付けた行は、そのまま

  // 色を付けるかどうかは、文字が届いたときの AI の番で決める：AI の番が終わった後に届いた続きは、橙にしない
  a.equal(await send('\r\nR1#show'), `\r\n${colored('R1#')}${orange('show')}`);
  await aiTurn(false);
  a.equal(await send(' ip route\r\n'), ' ip route\r\n');

  // 描いた文字の数は、Python が数えた数のまま（色の指定は数えない）
  await aiTurn(true);
  a.equal(await send('\r\nCPSH3936a82a$ ls\r\n', 20), `\r\n${colored('CPSH3936a82a$')}${orange(' ls')}\r\n`);
  await h.settle(8);
  const done = called(calls, 'display_done');
  a.equal(done.length >= 1, true);
  a.equal(done.reduce((sum, call) => sum + call[1], 0), sentChars);

  // 機器へ送る口・貼り付けの口には、色の指定が入らない
  term.dataHandler('show version\r');
  await h.settle(8);
  const sent = called(calls, 'send_input').map(call => call[2]).join('');
  a.equal(sent.includes(ESC), false);
  a.equal(sent.includes('show version'), true);
  term.keyHandler({ type: 'keydown', key: 'v', ctrlKey: true, metaKey: false, altKey: false, shiftKey: false, isComposing: false, keyCode: 86, preventDefault() {} });
  await h.settle(8);
  for (const call of [...called(calls, 'paste'), ...called(calls, 'paste_clipboard')]) {
    a.equal(JSON.stringify(call).includes('[38;2'), false);
    a.equal(JSON.stringify(call).includes('[1;38;2'), false);
  }
  return { ok: true };
};
