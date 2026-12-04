'use strict';
// 画面の JavaScript（terminal.js）を、窓を開かずに動かして DOM の状態を確かめるための道具（REQ-30 のテストが使う。tests/gui/test_dom_behavior.py）。
// node の中に、index.html を木にした簡易の DOM と、xterm.js の代わりの偽の端末を作り、本物の terminal.js をそのまま動かす。
// 使い方: node dom_harness.js <index.html> <terminal.js> <シナリオの .js>
// シナリオは `module.exports = async h => { ... return 結果の値 }`（結果は JSON にして標準出力へ出す）。
// これは窓を開くテスト（ui の印）の代わりではない：ブラウザの本物の描き方・ドラッグ・フォーカスは、持ち主の手での確認と ui のテストが見る。

const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');

const [htmlPath, jsPath, scenarioPath] = process.argv.slice(2);
const html = fs.readFileSync(htmlPath, 'utf8');

// ------------------------------------------------------------------ 簡易の DOM
const VOID = new Set(['meta', 'link', 'input', 'br', 'hr', 'img']);
const BOOLEAN_ATTRS = new Set(['hidden', 'disabled', 'open', 'checked', 'draggable']);

class CpEvent extends Event {
  constructor(type, init = {}) {
    super(type, { bubbles: true, cancelable: true });
    Object.assign(this, init);
    // 人が実際に押した・打ったイベント（isTrusted が真）は、init に trusted: true を入れたときだけ。ふつうのシナリオが作るイベント（JavaScript から作ったクリック）は偽
    if (init.trusted === true) Object.defineProperty(this, 'isTrusted', { value: true });
    this.defaultPrevented2 = false;
    this.stopped = false;
  }
  preventDefault() { this.defaultPrevented2 = true; }
  stopPropagation() { this.stopped = true; }
  stopImmediatePropagation() { this.stopped = true; this.stoppedNow = true; }
}

class El {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.attrs = {};
    this.children = [];
    this.parentNode = null;
    this.listeners = [];
    this.dataset = {};
    this.style = {};
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
    this.open = false;
    this.draggable = false;
    this.value = '';
    this.type = '';
    this.scrollTop = 0;
    this._text = '';
    this._class = '';
  }
  get id() { return this.attrs.id || ''; }
  set id(value) { this.attrs.id = value; }
  get className() { return this._class; }
  set className(value) { this._class = String(value); }
  get classList() {
    const el = this;
    const list = () => el._class.split(/\s+/).filter(Boolean);
    return {
      add: (...names) => { el._class = [...new Set([...list(), ...names])].join(' '); },
      remove: (...names) => { el._class = list().filter(n => !names.includes(n)).join(' '); },
      toggle: (name, force) => {
        const has = list().includes(name);
        const want = force === undefined ? !has : Boolean(force);
        if (want && !has) el._class = [...list(), name].join(' ');
        if (!want && has) el._class = list().filter(n => n !== name).join(' ');
        return want;
      },
      contains: name => list().includes(name),
    };
  }
  setAttribute(name, value) {
    this.attrs[name] = String(value);
    if (name === 'class') this._class = String(value);
    if (BOOLEAN_ATTRS.has(name)) this[name] = true;
    if (name.startsWith('data-')) this.dataset[name.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(value);
  }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
  set textContent(value) { this.children.forEach(c => { c.parentNode = null; }); this.children = []; this._text = String(value); }
  appendChild(node) { if (node.parentNode) node.remove(); node.parentNode = this; this.children.push(node); return node; }
  append(...nodes) { for (const node of nodes) this.appendChild(typeof node === 'string' ? Object.assign(new El('#text'), { _text: node }) : node); }
  replaceChildren(...nodes) { this.children.forEach(c => { c.parentNode = null; }); this.children = []; this._text = ''; this.append(...nodes); }
  remove() { if (this.parentNode) { this.parentNode.children = this.parentNode.children.filter(c => c !== this); this.parentNode = null; } }
  contains(node) { for (let n = node; n; n = n.parentNode) if (n === this) return true; return false; }
  addEventListener(type, fn, options) {
    const capture = options === true || (options && options.capture === true);
    this.listeners.push({ type, fn, capture });
  }
  removeEventListener(type, fn) { this.listeners = this.listeners.filter(l => !(l.type === type && l.fn === fn)); }
  dispatch(type, init = {}) {
    const event = new CpEvent(type, init);
    Object.defineProperty(event, 'target', { value: this, configurable: true });
    const ancestors = [];
    for (let n = this.parentNode; n; n = n.parentNode) ancestors.unshift(n);
    const call = (node, wanted) => {
      for (const l of [...node.listeners]) if (!event.stoppedNow && l.type === type && wanted(l)) l.fn.call(node, event);
    };
    for (const node of ancestors) {   // 上から、捕まえる側
      if (event.stopped) return event;
      call(node, l => l.capture);
    }
    if (event.stopped) return event;
    call(this, () => true);           // 目的の要素
    for (const node of [...ancestors].reverse()) {   // 下から、浮かぶ側
      if (event.stopped) break;
      call(node, l => !l.capture);
    }
    return event;
  }
  click() { return this.dispatch('click'); }   // 作られたクリック（isTrusted は偽）
  humanClick() { return this.dispatch('click', { trusted: true, detail: 1 }); }   // 人が実際に押したクリック（isTrusted は真）
  focus() { this.focused = true; }
  select() {}
  closest(selector) { for (let n = this; n; n = n.parentNode) if (n.matches && n.matches(selector)) return n; return null; }
  matches(selector) { return parseSelector(selector).some(chain => matchChain(this, chain)); }
  querySelectorAll(selector) {
    const chains = parseSelector(selector);
    const found = [];
    const walk = node => { for (const child of node.children) { if (chains.some(chain => matchChain(child, chain))) found.push(child); walk(child); } };
    walk(this);
    return found;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  getBoundingClientRect() { const width = parseInt(this.style.width, 10) || 256; return { left: 0, top: 0, width, height: 0, right: width, bottom: 0 }; }
  scrollIntoView(options) { this.scrolledIntoView = options === undefined ? true : options; }   // 手順の行へ移った印（REQ-77。シナリオが見る）
  // 画面は HTML を経由しない（DOM の部品と textContent だけ。REQ-77）。innerHTML などに入れたら、その場で落ちる
  get innerHTML() { return ''; }
  set innerHTML(value) { throw new Error('innerHTML は使わない（画面は DOM の部品と textContent だけで描く）'); }
  get outerHTML() { return ''; }
  set outerHTML(value) { throw new Error('outerHTML は使わない（画面は DOM の部品と textContent だけで描く）'); }
  insertAdjacentHTML() { throw new Error('insertAdjacentHTML は使わない（画面は DOM の部品と textContent だけで描く）'); }
  showModal() { this.open = true; }
  close() { this.open = false; }
  get offsetWidth() { return /splitter|ai-edge/.test(this.id) ? 0 : 120; }   // 境目と端の幅は 0 として、幅の計算を分かりやすくする
  get offsetHeight() { return 80; }
  get clientWidth() { return 1180; }
  get options() { return this.children.filter(c => c.tagName === 'OPTION'); }
}

// ---- セレクタ（tag・.class・#id・[attr]・[attr=value]・:not(:disabled)・:disabled と、子孫（空白）・子（>）・コンマ）
function parseSelector(text) {
  return text.split(',').map(part => {
    const tokens = part.trim().replace(/\s*>\s*/g, ' > ').split(/\s+/).filter(Boolean);
    const chain = [];
    let combinator = ' ';
    for (const token of tokens) {
      if (token === '>') { combinator = '>'; continue; }
      chain.push({ combinator, compound: token });
      combinator = ' ';
    }
    return chain;
  });
}
function matchCompound(el, compound) {
  const re = /(\[[^\]]+\])|(:not\(:disabled\))|(:disabled)|([.#]?[\w-]+)|(\*)/g;
  let m;
  while ((m = re.exec(compound)) !== null) {
    if (m[1]) {
      const [, name, value] = /^\[([\w-]+)(?:="?([^"\]]*)"?)?\]$/.exec(m[1]);
      const has = name in el.attrs || (name === 'hidden' && el.hidden);
      if (!has) return false;
      if (value !== undefined && el.attrs[name] !== value) return false;
    } else if (m[2]) { if (el.disabled) return false; }
    else if (m[3]) { if (!el.disabled) return false; }
    else if (m[4]) {
      const t = m[4];
      if (t.startsWith('.')) { if (!el.classList.contains(t.slice(1))) return false; }
      else if (t.startsWith('#')) { if (el.id !== t.slice(1)) return false; }
      else if (el.tagName !== t.toUpperCase()) return false;
    }
  }
  return true;
}
function matchChain(el, chain) {
  const last = chain.length - 1;
  if (!matchCompound(el, chain[last].compound)) return false;
  const up = (node, index) => {
    if (index < 0) return true;
    const { combinator } = chain[index + 1];
    if (combinator === '>') return node.parentNode !== null && matchCompound(node.parentNode, chain[index].compound) && up(node.parentNode, index - 1);
    for (let p = node.parentNode; p; p = p.parentNode) if (matchCompound(p, chain[index].compound) && up(p, index - 1)) return true;
    return false;
  };
  return up(el, last - 1);
}

// ---- HTML を木にする
function parseHtml(source) {
  const root = new El('#document');
  const stack = [root];
  const body = source.replace(/<!--[\s\S]*?-->/g, '').replace(/<!doctype[^>]*>/i, '');
  const re = /<(\/?)([a-zA-Z][\w-]*)([^>]*?)(\/?)>|([^<]+)/g;
  let m;
  while ((m = re.exec(body)) !== null) {
    if (m[5] !== undefined) { const top = stack[stack.length - 1]; if (m[5].trim()) top._text += m[5].replace(/\s+/g, ' '); continue; }
    const [, closing, tag, attrText] = m;
    const name = tag.toLowerCase();
    if (closing) {
      for (let i = stack.length - 1; i > 0; i -= 1) { if (stack[i].tagName === name.toUpperCase()) { stack.length = i; break; } }
      continue;
    }
    const el = new El(name);
    const attrRe = /([\w:-]+)(?:\s*=\s*"([^"]*)")?/g;
    let a;
    while ((a = attrRe.exec(attrText)) !== null) el.setAttribute(a[1], a[2] === undefined ? '' : a[2]);
    if (name === 'option') el.value = el.attrs.value || '';
    if (name === 'input') { el.type = el.attrs.type || 'text'; el.value = el.attrs.value || ''; }
    stack[stack.length - 1].appendChild(el);
    if (!VOID.has(name)) stack.push(el);
  }
  return root;
}

const documentRoot = parseHtml(html);
const byId = new Map();
const indexIds = node => { for (const child of node.children) { if (child.id) byId.set(child.id, child); indexIds(child); } };
indexIds(documentRoot);
const findLiveById = (node, id) => {
  for (const child of node.children) {
    if (child.id === id) return child;
    const found = findLiveById(child, id);
    if (found) return found;
  }
  return null;
};

const rafQueue = [];
// 時計の差し替え（REQ-46：承認の窓を出してから 1 秒は押せない）。画面の performance.now() はこの偽の時計を返す。シナリオが h.advance(ms) で進める。
// setInterval は偽（本物の時間では動かさない）：h.advance が、進めたあとに登録されている関数を1回ずつ呼ぶ
let fakeNowMs = 0;
let intervalSeq = 0;
const intervals = new Map();
const documentObject = Object.assign(documentRoot, {
  // HTML にある id は先に引く。画面の JavaScript が作った要素（フォルダの設定の窓の「必ず承認」の行など。REQ-60）は、木の中から探す
  getElementById: id => byId.get(id) || findLiveById(documentRoot, id),
  createElement: tag => new El(tag),
});
const windowObject = new El('#window');
Object.assign(windowObject, { innerWidth: 1180, innerHeight: 780 });

class FakeTerminal {
  constructor(options) {
    this.options = options; this.cols = 100; this.rows = 30; this.written = [];
    FakeTerminal.all.push(this);
  }
  loadAddon() {} open() {} onSelectionChange() {}
  onData(handler) { this.dataHandler = handler; }   // 打った文字を渡す口（シナリオが dataHandler('x') で打つ）
  attachCustomKeyEventHandler(handler) { this.keyHandler = handler; }   // Ctrl+C・Ctrl+V のキーの口（シナリオが keyHandler(event) で押す）
  write(text, done) { this.written.push(text); if (done) done(); }
  registerMarker() { return { line: this.written.length - 1, isDisposed: false }; }   // 書いた塊ごとの行の目印（「端末のこの位置へ」。REQ-45）
  scrollToLine(line) { this.scrolled = line; }
  focus() {} dispose() { this.disposed = true; } hasSelection() { return false; } getSelection() { return ''; } clearSelection() {}
}
FakeTerminal.all = [];

// 偽のファイル（REQ-75：依頼の欄へのドラッグ・貼り付け）と、それを読む偽の FileReader。中身は _bytes に持つ
class FakeFileReader {
  readAsDataURL(file) {
    setTimeout(() => {
      if (file._unreadable === true) { this.error = new Error('unreadable'); if (this.onerror) this.onerror(); return; }
      this.result = `data:${file.type || 'application/octet-stream'};base64,${Buffer.from(file._bytes || '').toString('base64')}`;
      if (this.onload) this.onload();
    }, 0);
  }
}

const sandbox = {
  console, document: documentObject, window: windowObject, navigator: { clipboard: { writeText: async () => {}, readText: async () => '' } },
  Terminal: FakeTerminal, FitAddon: { FitAddon: class { fit() {} } }, ResizeObserver: class { observe() {} }, FileReader: FakeFileReader,
  Event, Node: El, Element: El, setTimeout, clearTimeout,
  performance: { now: () => fakeNowMs },
  setInterval: fn => { intervalSeq += 1; intervals.set(intervalSeq, fn); return intervalSeq; },
  clearInterval: id => { intervals.delete(id); },
  requestAnimationFrame: fn => { rafQueue.push(fn); return rafQueue.length; },
};
vm.createContext(sandbox);

const settle = async (rounds = 6) => {
  for (let i = 0; i < rounds; i += 1) {
    await new Promise(resolve => setTimeout(resolve, 2));
    const queued = rafQueue.splice(0);
    for (const fn of queued) fn();
  }
};

const helpers = {
  // 窓の中（vm）で作られた値は、prototype が別なので deepEqual が通らない。JSON を通して比べる
  same: (actual, expected) => assert.deepEqual(JSON.parse(JSON.stringify(actual)), JSON.parse(JSON.stringify(expected))),
  assert, document: documentObject, window: windowObject, settle, Terminal: FakeTerminal, CpEvent,
  navigator: sandbox.navigator,   // 画面の側のクリップボード（シナリオが readText を差し替えて、呼ばれたかを見る）
  el: id => { const e = byId.get(id); if (!e) throw new Error(`HTML に id が無い: ${id}`); return e; },
  all: selector => documentObject.querySelectorAll(selector),
  fire: (id, type, init) => helpers.el(id).dispatch(type, init),
  api: {},
  advance: ms => { fakeNowMs += ms; for (const fn of [...intervals.values()]) fn(); },   // 偽の時計を進める（登録された間隔の関数も1回ずつ動く）
  now: () => fakeNowMs,
  intervalCount: () => intervals.size,
  file: (name, content = '', type = '', extra = {}) => ({ name, type, size: Buffer.byteLength(content), _bytes: Buffer.from(content), ...extra }),   // 偽のファイル（File の代わり）
  receive: event => sandbox.window.commandpilot.receive(event),
  ready: async () => { windowObject.dispatch('pywebviewready'); await settle(); },
};
windowObject.pywebview = { api: new Proxy(helpers.api, {
  get: (target, name) => {
    if (!(name in target)) throw new Error(`偽の api に口が無い: ${String(name)}`);
    return target[name];
  },
}) };

vm.runInContext(fs.readFileSync(jsPath, 'utf8'), sandbox, { filename: 'terminal.js' });

(async () => {
  const scenario = require(require('path').resolve(scenarioPath));
  const result = await scenario(helpers);
  process.stdout.write(JSON.stringify({ ok: true, result: result === undefined ? null : result }));
  process.exit(0);
})().catch(error => {
  process.stderr.write(`${error && error.stack ? error.stack : error}\n`);
  process.exit(1);
});
