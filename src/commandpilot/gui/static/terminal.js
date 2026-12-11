// 端末の画面（タブ・機器一覧・小さな窓）。Python とは window.pywebview.api（画面→Python）と window.commandpilot.receive（Python→画面）だけでつなぐ。
// 文字から JavaScript を作らない。画面の文字は textContent だけで入れる（ADR-0009 決定2）。機器の名前・フォルダの名前・機器が出した質問の文も同じ。
// タブごとに xterm.js の端末を1つ持つ。Python はタブを知らず、接続ごとの通し番号（gen。セッションの ID）で知らせを分ける。
(() => {
  'use strict';

  const $ = id => document.getElementById(id);

  // ---- 日本語の変換中のキー（REQ-94 件11）：変換を決める Enter・取り消す Esc は、変換にだけ使う。画面のキーの処理（確定・取りやめ・閉じる）へは届けない。
  // いちばん先に登録して、ここ1か所で止める（キーの処理を足すたびに確かめなくてよい）。端末への入力は、xterm が変換を扱うので触らない
  let composing = false;
  const inTerminal = target => target instanceof Element && target.closest('#terminal') !== null;
  document.addEventListener('compositionstart', () => { composing = true; }, true);
  document.addEventListener('compositionend', () => { composing = false; }, true);
  document.addEventListener('keydown', event => {
    if ((event.isComposing === true || event.keyCode === 229) && !inTerminal(event.target)) event.stopImmediatePropagation();
  }, true);
  for (const type of ['cancel', 'submit']) {   // 変換中の Esc でダイアログを閉じない・変換中の Enter でフォームを送らない
    document.addEventListener(type, event => {
      if (!composing) return;
      event.preventDefault();
      event.stopImmediatePropagation();
    }, true);
  }
  const form = $('connect-form');
  const kind = $('kind');
  const band = $('band');
  const bandBody = $('band-body');
  const bandAccept = $('band-accept');
  const bandCancel = $('band-cancel');
  const bandReplace = $('band-replace');
  const bandSettings = $('band-settings');
  const bandStop = $('band-stop');
  const bandStopCtrlC = $('band-stop-ctrlc');
  const bandChangePort = $('band-change-port');   // シリアルが開けなかったときの帯の［ポートを変えて再接続…］（REQ-82 件31）
  const tabMenuChangePort = $('tab-menu-change-port');
  const statusMain = $('status-main');
  const statusLog = $('status-log');
  const logStateButton = $('log-state');      // 状態の行の端末ログの印（記録中・一時停止中・書けない。REQ-31）
  const logBadge = $('log-badge');           // 端末の右上の印（記録中は「ログ記録中」・一時停止中は「ログ停止中」。REQ-85 件24）
  const bandClose = $('band-close');          // 帯の×（REQ-31）
  const connectButton = $('connect');
  const disconnectButton = $('disconnect');   // 状態の行の右の「切断」（接続中だけ見える。REQ-30）
  const newSameButton = $('new-same');        // タブのメニューの「同じ機器をもう1つのタブで開く」
  const reconnectButton = $('reconnect');     // タブのメニューの「つなぎ直し」
  const tabMenuDisconnect = $('tab-menu-disconnect');
  const advancedBox = $('connect-advanced');  // 接続の欄の「詳細設定」（開いた・閉じたは覚えない）
  const tabsBar = $('tabs');
  const terminalHost = $('terminal');
  const loweredBanner = $('lowered-banner');
  const borrowedBand = $('ai-borrowed-band');   // AI が使用中の帯（REQ-67）

  const APP_TITLE = 'CommandPilot';
  const NEW_TAB_TITLE = '新しいタブ';
  const MAX_EARLY_GENS = 32;   // 接続の結果より先に届いた知らせをためておく接続の数の上限

  const api = () => window.pywebview.api;

  // 二度押しの守り（2026-12-09 のバグ調査）：同じ処理が終わるまでは、もう一度押しても何もしない（2回送らない）。終わったら（失敗・例外でも）戻す。
  // key は処理の名前（文字）か、引数から名前を作る関数。button を渡すと、処理の間は押せない形にして、終わったら押せる形に戻す
  const busyKeys = new Set();
  const guarded = (key, handler, button = null) => async (...args) => {
    const name = typeof key === 'function' ? key(...args) : key;
    if (busyKeys.has(name)) return undefined;
    busyKeys.add(name);
    if (button !== null) button.disabled = true;
    try {
      return await handler(...args);
    } finally {
      busyKeys.delete(name);
      if (button !== null) button.disabled = false;
    }
  };

  let canConnect = true;       // 設定ファイルが壊れていると false
  let nextTabNumber = 1;
  let copyWarned = false;      // 「コピーできませんでした」は一度だけ出す

  const tabs = [];             // 開いているタブ
  let current = null;          // 今のタブ
  const tabByGen = new Map();  // セッションの ID（gen）→ タブ。接続していないタブの AI の欄の番号（REQ-96。Python が接続の通し番号と同じ数え方で振るので重ならない。その依頼が終わるまで）も入れる
  const early = new Map();     // まだタブに結びつかない gen の知らせ（接続の結果より先に届いたもの）
  const deadGens = new Set();  // 閉じた・つなぎ直して古くなった接続の gen（遅れて届く知らせは捨てる）
  let connecting = 0;          // 接続の呼び出し中のタブの数

  // ---------------------------------------------------------------- 表示とキー（REQ-27）
  // 字体・字の大きさ・色は Python（config.toml の [comfort]）から受け取り、開いている全部のタブに当てる（つなぎ直さない）。
  // 色は端末の表示の部分だけ（窓のほかの部分は OS の明暗に従う）。暗い色は今までの黒地、明るい色は白地に黒い文字
  const THEMES = {
    dark: { background: '#0c0c0c', foreground: '#f2f2f2' },
    light: { background: '#ffffff', foreground: '#1b1b1b', cursor: '#1b1b1b', cursorAccent: '#ffffff', selectionBackground: '#b4d5fe' }
  };
  // Python から受け取るまでの値（Python の既定と同じ）
  let display = {
    font_stack: '"ＭＳ ゴシック", "MS Gothic", "Osaka−等幅", Osaka-Mono, Consolas, "Cascadia Mono", Menlo, Monaco, monospace',
    font_size: 14, color_scheme: 'dark', ctrl_v: 'paste', copy_on_select: true, right_click_paste: true, paste_confirm: false,
    scrollback_lines: 10000, cursor_style: 'block', prompt_color_enabled: true, prompt_color: 'cyan',
    character: false, character_name: ''   // キャラクター（REQ-76）：設定でオンにしたときだけ出す。値が無いときはオフとして扱う
  };
  const themeOf = scheme => ({ ...(THEMES[scheme] || THEMES.dark) });

  // ---------------------------------------------------------------- 帯と状態の行（今のタブのものを出す）

  const makeLine = (line) => {
    const p = document.createElement('p');
    const spec = typeof line === 'string' ? { text: line } : line;
    p.className = spec.cls ? `cp-band-line ${spec.cls}` : 'cp-band-line';
    p.textContent = spec.text;
    return p;
  };

  const renderBand = () => {
    const tab = current;
    // 登録コマンドを送っている間は、ほかの知らせで帯が置き換わっても、中止の2つのボタンを出し続ける（印は tab.sending）
    if (tab !== null && tab.band === null && tab.sending) {
      tab.band = { level: 'info', lines: [tab.sendingText], code: 'registered', options: {} };
    }
    if (tab === null || tab.band === null) {
      band.hidden = true;
      bandClose.hidden = true;
      bandBody.replaceChildren();
      bandAccept.hidden = true;
      bandCancel.hidden = true;
      bandReplace.hidden = true;
      bandSettings.hidden = true;
      bandStop.hidden = true;
      bandStopCtrlC.hidden = true;
      bandChangePort.hidden = true;
      return;
    }
    const b = tab.band;
    band.hidden = false;
    band.className = `pilot-band cp-band pilot-band--${b.level}`;
    bandBody.replaceChildren(...b.lines.map(makeLine));
    bandAccept.hidden = !b.options.accept;
    bandCancel.hidden = !b.options.cancel;
    bandReplace.hidden = !b.options.replace;
    bandSettings.hidden = !b.options.settings;
    bandStop.hidden = !tab.sending;
    bandStopCtrlC.hidden = !tab.sending;
    bandChangePort.hidden = !b.options.portChange || tab.portChange === null;
    bandClose.hidden = false;   // 知らせの帯には、いつも×を付ける（下げた設定の表示は別の要素で、×は付けない）
  };

  // 帯はタブごとに最新の1件を出す。ホスト鍵の確認の帯は、ほかより優先する
  const showBand = (tab, level, lines, code, options = {}) => {
    if (tab.keyConfirm !== null && !options.keyBand) return;
    const shown = { level, lines, code: code || '', options };
    tab.band = shown;
    if (tab === current) renderBand();
    // ただの知らせ（答えも操作も要らないもの）は、8 秒で消す。誤り・注意・答えを求める帯は、閉じるまで残す（鉄則 3）
    const needsAnswer = options.accept || options.cancel || options.replace || options.settings || options.keyBand;
    if (level === 'info' && !needsAnswer && !tab.sending && typeof setTimeout === 'function') {
      setTimeout(() => {
        if (tab.band === shown) hideBand(tab);
      }, 8000);
    }
  };
  const hideBand = tab => {
    if (tab.keyConfirm !== null) return;
    tab.band = null;
    if (tab === current) renderBand();
  };

  const isLocked = tab => tab.connected || tab.busy || tab.keyConfirm !== null;

  const forgetGen = gen => {
    if (gen) {
      tabByGen.delete(gen);
      deadGens.add(gen);
      early.delete(gen);
    }
  };

  // ---- 接続が終わったときの片付け（REQ-93）：手動の切断・再接続・相手からの切断・タブを閉じる、のどれでも同じ片付けを通す
  // 番号 → { tab, ai }：切ったときに、まだ終わっていなかった AI の作業。終わりの知らせ（報告）だけを、その作業の状態（ai）へ届ける。
  // 古い番号の知らせは、ほかのもの（端末の出力・題・問い）を今までどおり全部捨てる。新しい接続の状態には、何も書かない
  const aiTails = new Map();
  const AI_TAIL_TEXT = '切断前の調査を終わらせています';
  const AI_TAIL_TYPES = ['ai_started', 'ai_progress', 'ai_ask_close', 'ai_notice', 'ai_finished', 'ai_app_line', 'ai_app_finished'];   // アプリの操作の依頼（REQ-96）の1行と終わりも、切る前の依頼のものは受け取る
  const aiWorking = tab => tab.ai.running || tab.ai.busy;

  // このタブの確認の画面だけを閉じ、待ちの印を戻す。別のタブの確認の画面には触れない。詳しいレポートは読むだけなので、タブを閉じるとき（closeTab）だけ閉じる
  const closeTabAsks = tab => {
    cancelPromptsOf(tab);
    cancelPrivOf(tab);
    tab.pasting = false;
    if (pasteAsk !== null && pasteAsk.tab === tab) {
      pasteAsk = null;
      if (pasteDialog.open) pasteDialog.close();
      $('paste-body').value = '';
    }
    if (logSwitchTab === tab) closeLogSwitch();
    if (cmdAsk !== null && cmdAsk.tab === tab) {
      cmdAsk = null;
      if (cmdConfirmDialog.open) cmdConfirmDialog.close();
    }
    if (cmdTab === tab) {
      cmdTab = null;
      if (cmdDialog.open) cmdDialog.close();
    }
    if (attachConfirm !== null && attachConfirm.tab === tab) cancelAttachConfirm();
  };

  // 接続が終わった：つながっている印と待ちの印を戻し、確認の画面を閉じ、AI の問いを片付ける（Python が作業を取り消して、終わりの知らせを送ってくる）
  const settleTab = tab => {
    tab.connected = false;
    tab.sending = false;
    tab.inputBuffer = '';   // 切れた接続へ送るつもりでためた打鍵は、次の接続へ持ち越さない
    tab.logState = null;
    tab.aiTurn = false;
    tab.borrowed = false;
    tab.borrowedFrom = '';
    if (tab.band !== null && tab.band.code === 'registered') hideBand(tab);   // 登録コマンドの送信中の帯（中止のボタン）は、もう押しても何も起きない
    closeTabAsks(tab);
    if (!aiWorking(tab)) return;
    Object.assign(tab.ai, { ask: null, wait: null, handover: null, humanTurn: false, resuming: false });
    if (tab.ai.appRunning !== true) aiSay(tab, '接続が切れたため、調査を終わらせています', false);   // アプリの操作の依頼（REQ-96）は、この文を出さない
  };

  // 古い番号を外す（遅れて届く古い知らせが、次の接続に混ざらないように）。AI の作業が終わっていなければ、終わりの知らせだけは受け取れるようにする
  const leaveGen = tab => {
    if (tab.gen && !tab.closed && aiWorking(tab)) aiTails.set(tab.gen, { tab, ai: tab.ai });
    forgetGen(tab.gen);
  };

  const receiveAiTail = event => {
    const tail = aiTails.get(event.gen);
    if (tail === undefined || !AI_TAIL_TYPES.includes(event.type)) return;
    const { tab, ai } = tail;
    if (tab.closed) {
      aiTails.delete(event.gen);
      return;
    }
    receiveAi(tab, event, ai);
    if (event.type !== 'ai_finished' && event.type !== 'ai_app_finished') return;
    aiTails.delete(event.gen);
    if (tab.ai === ai) return;   // まだつなぎ直していない：報告は、このタブの AI の欄にそのまま出ている
    // つなぎ直した後：新しい会話には混ぜずに、終わったことと、報告の開き方だけを知らせる
    const text = '切断前の調査が終わりました。報告は［前の会話を開く］から見られます';
    if (aiConversationEmpty(tab.ai)) {
      tab.ai.previous = null;
      aiSay(tab, text, false);
      loadAiPrevious(tab);
    } else {
      tab.ai.notes.push({ level: 'info', text });
      if (tab === current) renderAi();
    }
  };

  // ---- タブをドラッグして並べ替える（REQ-31）。動かすのは画面のタブの並び（配列）だけ。接続の番号・端末・端末ログ・タブの中身は動かさない
  // （Python は呼ばない）。並びは覚えない（起動のたびに開いた順）
  const TAB_DRAG_TYPE = 'application/x-commandpilot-tab';   // text/plain にはしない（端末の入力欄に文字として落ちないように）
  let tabDrag = null;   // ドラッグ中のタブ

  const clearTabDropMarks = () => {
    for (const el of tabsBar.querySelectorAll('.cp-tab-item--drop-before, .cp-tab-item--drop-after')) {
      el.classList.remove('cp-tab-item--drop-before', 'cp-tab-item--drop-after');
    }
  };

  // source を target の前（after が偽）か後ろに動かす。target が null なら、いちばん後ろ
  const moveTab = (source, target, after) => {
    const from = tabs.indexOf(source);
    if (from < 0 || source === target) return;
    tabs.splice(from, 1);
    let to = target === null ? tabs.length : tabs.indexOf(target);
    if (to < 0) to = tabs.length;
    else if (after) to += 1;
    tabs.splice(to, 0, source);
    renderTabs();
  };

  // ポインターが、そのタブの左半分か右半分か（後ろへ入れるかを決める）
  const dropAfter = (event, element) => {
    const rect = element.getBoundingClientRect();
    return event.clientX > rect.left + rect.width / 2;
  };

  tabsBar.addEventListener('dragover', event => {
    if (tabDrag === null || event.target !== tabsBar) return;   // タブの上は、タブ自身が受ける。何も無い所は、いちばん後ろへ
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
  });
  tabsBar.addEventListener('drop', event => {
    if (tabDrag === null || event.target !== tabsBar) return;
    event.preventDefault();
    const source = tabDrag;
    tabDrag = null;
    clearTabDropMarks();
    moveTab(source, null, true);
  });

  const renderTabs = () => {
    const items = tabs.map(tab => {
      const item = document.createElement('div');
      const attention = aiAttention(tab);   // 承認待ち・質問・止まった（REQ-45）：畳んでいても、別のタブにいても、タブに印を出す
      item.className = (tab.lowered ? 'cp-tab-item cp-tab--lowered' : 'cp-tab-item') + (attention !== '' ? ' cp-tab--ai-attention' : '')
        + (tab === current ? ' cp-tab-item--active' : '');
      item.draggable = true;
      item.addEventListener('dragstart', event => {
        tabDrag = tab;
        event.dataTransfer.effectAllowed = 'move';
        event.dataTransfer.setData(TAB_DRAG_TYPE, tab.token);
        item.classList.add('cp-dragging');
      });
      item.addEventListener('dragend', () => {
        tabDrag = null;
        item.classList.remove('cp-dragging');
        clearTabDropMarks();
      });
      item.addEventListener('dragover', event => {
        if (tabDrag === null || tabDrag === tab) return;
        event.preventDefault();
        event.stopPropagation();
        event.dataTransfer.dropEffect = 'move';
        clearTabDropMarks();
        item.classList.add(dropAfter(event, item) ? 'cp-tab-item--drop-after' : 'cp-tab-item--drop-before');
      });
      item.addEventListener('drop', event => {
        if (tabDrag === null || tabDrag === tab) return;
        event.preventDefault();
        event.stopPropagation();
        const source = tabDrag;
        const after = dropAfter(event, item);
        tabDrag = null;
        clearTabDropMarks();
        moveTab(source, tab, after);
      });
      const label = document.createElement('button');
      label.type = 'button';
      label.className = 'pilot-tab';
      label.setAttribute('role', 'tab');
      label.setAttribute('aria-selected', tab === current ? 'true' : 'false');
      label.textContent = tab.title || NEW_TAB_TITLE;
      if (attention !== '') {
        const mark = document.createElement('span');
        mark.className = 'cp-ai-mark';
        // 色だけで伝えない（鉄則 15）：何が起きているかを文字で添える
        mark.textContent = ({ approval: '● 承認待ち', question: '● 質問', stopped: '● 停止中' })[attention] || '●';
        label.append(mark);
      }
      label.addEventListener('click', () => activate(tab));
      label.addEventListener('contextmenu', event => {   // タブの右クリック：そのタブのメニュー（登録コマンド・切断・もう1つのタブ・つなぎ直し。REQ-30）
        event.preventDefault();
        activate(tab);
        openTabMenu(tab, event.clientX, event.clientY);
      });
      const close = document.createElement('button');
      close.type = 'button';
      close.className = 'cp-tab-close';
      close.setAttribute('aria-label', 'タブを閉じる');
      close.textContent = '×';
      close.addEventListener('click', () => closeTab(tab));
      item.append(label, close);
      return item;
    });
    tabsBar.replaceChildren(...items, $('new-tab'));   // タブの並びに入れるのは「＋」だけ（「登録コマンド ▾」は機器一覧の中。REQ-85 件19）
  };

  // js_api は呼び出しごとに別のスレッドで動くので、続けて送ると前の題が後から着いて残ることがある。1つずつ送り、送っている間に変わったら、
  // 送り終えてから今のタブの題を送り直す（最後に送る題は、いつも今のタブの題）
  let titleSending = false;
  let titleAgain = false;
  const setWindowTitle = async () => {
    if (titleSending) {
      titleAgain = true;
      return;
    }
    titleSending = true;
    try {
      do {
        titleAgain = false;
        try {
          await api().set_window_title(current !== null && current.title ? current.title : '');
        } catch (error) {
          // 窓が閉じかけ
        }
      } while (titleAgain);
    } finally {
      titleSending = false;
    }
  };

  // 今のタブに合わせて、状態の行・ボタン・下げた設定の帯と枠・窓の題を描き直す
  const render = () => {
    const tab = current;
    if (tab === null) return;
    statusMain.textContent = tab.status;
    statusLog.textContent = tab.logText;
    renderLogState(tab);
    connectButton.disabled = !canConnect;
    disconnectButton.hidden = !tab.connected;   // 状態の行の右の「切断」は、接続中だけ見える
    disconnectButton.disabled = !tab.connected;
    tabMenuDisconnect.disabled = !tab.connected;
    newSameButton.disabled = tab.request === null || !canConnect;
    reconnectButton.disabled = tab.request === null || tab.busy || tab.keyConfirm !== null || !canConnect;
    tabMenuChangePort.hidden = tab.portChange === null;   // シリアルのタブだけ（REQ-82 件31）
    tabMenuChangePort.disabled = tab.busy || tab.keyConfirm !== null || !canConnect;
    const chosen = chosenDevices();
    const hiddenDevices = hiddenChosen(chosen);
    // 押せない理由を出す（鉄則 14）。主ボタンは1つだけ（鉄則 13）：機器を選んでいる間は機器一覧の「接続」、それ以外は上の接続の欄の「接続」
    const connectReason = !canConnect ? '設定ファイルを読み込めないため、接続できません'
      : chosen.length === 0 ? '機器を選択すると有効になります'
      : hiddenDevices.length > 0 ? hiddenReason(chosen, hiddenDevices) : '';
    $('device-connect').disabled = connectReason !== '';
    // どこへつなぐかを、ボタンに出す（W1）。長い名前は名前だけを省略し、「に接続」は必ず残す
    const [target, action] = chosen.length === 0 ? ['選んだ機器', 'に接続'] : chosen.length === 1 ? [chosen[0], ' に接続'] : [`${chosen.length} 台`, 'に接続'];
    $('device-connect').replaceChildren(...[['cp-connect-name', target], ['cp-connect-action', action]].map(([cls, text]) => {
      const part = document.createElement('span');
      part.className = cls;
      part.textContent = text;
      return part;
    }));
    $('device-connect').title = chosen.length === 0 ? connectReason : `${chosen.join('・')} に接続`;
    $('device-connect-hint').textContent = connectReason;
    $('device-connect-hint').hidden = connectReason === '';
    const deviceFirst = connectReason === '';
    $('device-connect').classList.toggle('pilot-button--primary', deviceFirst);
    $('device-connect').classList.toggle('pilot-button--secondary', !deviceFirst);
    connectButton.classList.toggle('pilot-button--primary', !deviceFirst);
    connectButton.classList.toggle('pilot-button--secondary', deviceFirst);
    // 接続の欄は、接続中もいつも出す（REQ-82 件28）。入力も［接続］も、設定ファイルが読めるかぎり押せる。
    // 今のタブが使われているとき（接続中・接続の途中・ホスト鍵の確認中）に［接続］を押すと、新しいタブでつなぐ（今のタブは切らない）
    for (const el of form.querySelectorAll('input, select')) el.disabled = !canConnect;
    renderBand();
    // 下げた設定（承認：自動・必ず承認オフ：…・鍵の自動許可・鍵を自動で許可）は、1つの帯と枠で常に出す（ADR-0005 決定4）
    if (tab.lowered) {
      loweredBanner.hidden = false;
      loweredBanner.textContent = tab.lowered;
      terminalHost.classList.add('cp-terminal--lowered');
    } else {
      loweredBanner.hidden = true;
      loweredBanner.textContent = '';
      terminalHost.classList.remove('cp-terminal--lowered');
    }
    // AI の番の間は、端末の枠に「AI が打っています」を出す（必ず承認オフの赤い枠・帯・タブの題は、上のとおり別に出し続ける。REQ-45）
    borrowedBand.hidden = !tab.borrowed;   // 「AI が使用中（元のタブ <Y>）」（REQ-67）
    borrowedBand.textContent = tab.borrowed ? (tab.borrowedFrom ? `AI が使用中（元のタブ ${tab.borrowedFrom}）` : 'AI が使用中') : '';
    typingBadge.hidden = tab.aiTurn !== true;
    terminalHost.classList.toggle('cp-terminal--ai-turn', tab.aiTurn === true);
    renderAi();
    renderTabs();
  };

  // ---- 端末ログの状態の印（REQ-31）。接続していないタブでは隠す。一時停止中は端末の枠に「ログ停止中」を出す
  const LOG_STATE_TEXT = { recording: '● ログ記録中', paused: 'ログ一時停止中', failed: 'ログ書き込みエラー' };
  const LOG_BADGE = { recording: { text: 'ログ記録中', cls: 'cp-log-badge--recording' }, paused: { text: 'ログ停止中', cls: 'cp-log-badge--paused' } };
  const renderLogState = tab => {
    const shown = tab.connected && LOG_STATE_TEXT[tab.logState] !== undefined;
    logStateButton.hidden = !shown;
    logStateButton.textContent = shown ? LOG_STATE_TEXT[tab.logState] : '';
    logStateButton.className = shown ? `cp-log-state cp-log-state--${tab.logState}` : 'cp-log-state';
    // ログ名は、接続中はいつも入力欄で見せる（そのまま書き換えて Enter で変える。2026-11-20）。打っている途中は上書きしない
    const editable = shown && Boolean(tab.logRawName);
    $('log-chip-name').hidden = editable;
    $('log-chip-name').textContent = editable ? '' : (tab.connected ? '' : '接続すると、自動でログを取ります');
    $('log-chip-input').hidden = !editable;
    if (editable && document.activeElement !== $('log-chip-input')) $('log-chip-input').value = tab.logRawName.replace(/\.log$/, '');
    const paused = shown && tab.logState === 'paused';
    // 端末の右上の印（REQ-85 件24）：記録中は「ログ記録中」（赤字）、一時停止中は「ログ停止中」。書けないとき・未接続は出さない
    const badge = shown ? LOG_BADGE[tab.logState] : undefined;
    logBadge.hidden = badge === undefined;
    logBadge.textContent = badge === undefined ? '' : badge.text;
    logBadge.className = badge === undefined ? 'cp-log-badge' : `cp-log-badge ${badge.cls}`;
    terminalHost.classList.toggle('cp-terminal--log-paused', paused);
  };

  // Python から届いた端末ログの状態（log_state の知らせ・接続の結果・止める／再開／切り替えの答え）を、そのタブに当てる
  const applyLogView = (tab, view) => {
    if (view === null || typeof view !== 'object' || !tab.connected) return;   // 答えを待つ間に切れたら、記録中の印を戻さない
    if (typeof view.state === 'string') tab.logState = view.state;
    if (view.raw_log !== undefined) setLogNames(tab, view.raw_log, view.events_log);
    if (tab === current) renderLogState(tab);
  };

  const setLogNames = (tab, raw, events) => {
    tab.logText = raw ? `ログ：${raw}（操作記録：${events || '未作成'}）` : 'ログ：未作成';
    tab.logRawName = raw ? String(raw).split(/[\\/]/).pop() : '';
    if (tab === current) statusLog.textContent = tab.logText;
  };

  const setTitle = (tab, title) => {
    tab.title = title || '';
    renderTabs();
    if (tab === current) setWindowTitle();
  };

  // ---------------------------------------------------------------- 画面→Python（タブごとの順番の列）

  // js_api は呼び出しごとに別のスレッドで動くので、タブごとに1本の順番の列で送る。
  // 貼り付けが前の打鍵を追い越さないようにするため、打鍵も貼り付けも同じ列を通す（ADR-0010 決定9）
  const enqueue = (tab, task) => {
    tab.queue = tab.queue.then(task).catch(() => {
      // 窓が閉じかけなど。送れなかった分は、送り直さない
    });
    return tab.queue;
  };

  const scheduleFlush = tab => {
    if (tab.flushScheduled) return;
    tab.flushScheduled = true;
    enqueue(tab, async () => {
      tab.flushScheduled = false;
      const text = tab.inputBuffer;
      const gen = tab.inputGen;   // 打ったときの接続の番号。つなぎ直した後の接続へは送らない
      tab.inputBuffer = '';
      if (text && tab.connected && tab.gen === gen) await api().send_input(gen, text);
    });
  };

  // 窓の大きさ（桁・行）。呼び出しは1つずつ送り、最後の大きさが必ず届くようにする
  const sendSize = async tab => {
    if (tab.sizeBusy) return;
    tab.sizeBusy = true;
    try {
      while (tab.sizeDirty) {
        tab.sizeDirty = false;
        await api().resize(tab.gen, tab.terminal.cols, tab.terminal.rows);
      }
    } catch (error) {
      // 切れかけの接続。次の変更で改めて送る
    } finally {
      tab.sizeBusy = false;
    }
  };
  const fit = tab => {
    if (tab.closed || tab.pane.hidden) return;   // 開いてすぐ閉じたタブ：片付けた端末の大きさは合わせない
    tab.fitAddon.fit();
    if (tab.connected) {
      tab.sizeDirty = true;
      sendSize(tab);
    }
  };
  new ResizeObserver(() => {
    if (current !== null) fit(current);
  }).observe(terminalHost);

  // 表示とキーの値を受け取ったら、開いている全部のタブの字体・大きさ・色を変え、今のタブの大きさを合わせ直す。
  // 隠れているタブは、開いたとき（activate）に合わせ直す
  const applyDisplay = values => {
    if (values === null || typeof values !== 'object') return;
    display = { ...display, ...values };
    terminalHost.classList.toggle('cp-terminal--light', display.color_scheme === 'light');
    for (const tab of tabs) {
      tab.terminal.options.fontFamily = display.font_stack;
      tab.terminal.options.fontSize = display.font_size;
      tab.terminal.options.theme = themeOf(display.color_scheme);
      tab.terminal.options.scrollback = display.scrollback_lines;
      tab.terminal.options.cursorStyle = display.cursor_style;
    }
    requestAnimationFrame(() => {
      if (current !== null) fit(current);
    });
    renderAi();   // キャラクター（REQ-76）：保存したら、開いている画面にその場で効かせる（見出し・顔・場面。オフに戻せばその場で消える）
  };

  // ---- プロンプトの色（REQ-82 件33）。端末に書く直前の、表示用の文字だけに色の指定（ESC [ … m）を足す。
  // Python が持つ文字（端末ログ・操作記録・AI の画面の写し）・描いた文字の数（水位）・選択してコピーする文字には、何も足さない。
  // 当てるのは、行の頭から見て、Cisco（名前#・名前>・名前(config…)#）か Linux（ユーザー@ホスト:…$・[ユーザー@ホスト ~]$・bash-5.1$）のプロンプトの形に当たる行のプロンプトの部分だけ。
  // 色の指定・カーソルの動き・そのほかの制御文字が混じった行（機器が色を付けた行を含む）と、128 文字を超えた行は触らない（題名の指定 ESC ] … BEL と、私的なモードの切り替え ESC [ ? 数字 h/l は、そのまま通して、行の中身には数えない）
  const PROMPT_COLORS = {
    cyan: ['#4fc1e9', '#00739e'], green: ['#7ec850', '#2e7d32'], yellow: ['#e5c07b', '#8a6d00'],
    magenta: ['#d19ad1', '#a23aa2'], blue: ['#6cb6ff', '#1f5fbf']
  };   // [ダーク, ライト]。どちらの配色でも見分けられる値
  const PROMPT_LINE_LIMIT = 128;
  const PROMPT_CISCO = /^[A-Za-z0-9._-]{1,64}(?:\([A-Za-z0-9._/ -]{1,40}\))?[#>]/;
  const PROMPT_LINUX = /^(?:[A-Za-z0-9._-]+@[A-Za-z0-9._-]+(?::[^\s$#%]*)?[$#%]|\[[A-Za-z0-9._-]+@[A-Za-z0-9._-]+ [^\]\r\n]*\][$#%]|bash-[0-9.]+[$#])/;
  // AI 用シェルの仮のプロンプト（CPSH ＋ 16進8桁 ＋ $。REQ-85 件6。Python の safety/gate/ai_shell.py の形）
  const PROMPT_AI_SHELL = /^CPSH[0-9a-fA-F]{8}\$/;
  // AI が送ったコマンドの行の色（REQ-85 件6）：どのプロンプトの色を選んでも見分けられる橙。[ダーク, ライト]
  const AI_COMMAND_COLORS = ['#ff9e64', '#b35c00'];
  const PROMPT_TOKENS = /\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[\?[0-9;]*[hl]|\x1b|[\r\n]|[^\x1b\r\n]+/g;
  const PROMPT_PRIVATE_MODE = /^\x1b\[\?[0-9;]*[hl]$/;
  const newPromptLine = zero => ({ text: '', skip: false, done: false, zero, cr: false, aiCmd: false });
  const resetPromptLine = tab => { tab.promptLine = newPromptLine(true); };   // 新しい接続の最初の行は、行の頭から始まる
  const promptMatchLength = text => {
    const m = PROMPT_CISCO.exec(text) || PROMPT_LINUX.exec(text) || PROMPT_AI_SHELL.exec(text);
    return m === null ? 0 : m[0].length;
  };
  const textWidth = text => { let width = 0; for (const ch of text) width += ch.codePointAt(0) > 0x7f ? 2 : 1; return width; };
  const promptColorize = (tab, text) => {
    if (display.prompt_color_enabled === false) {
      tab.promptLine = null;
      return text;
    }
    if (tab.promptLine === null || tab.promptLine === undefined) resetPromptLine(tab);
    // 色の名前は表の自分の項目だけを見る（constructor などの名前で、表の外の値を拾わない）
    const pair = typeof display.prompt_color === 'string' && Object.hasOwn(PROMPT_COLORS, display.prompt_color) ? PROMPT_COLORS[display.prompt_color] : PROMPT_COLORS.cyan;
    const hex = pair[display.color_scheme === 'light' ? 1 : 0];
    const open = `\x1b[1;38;2;${parseInt(hex.slice(1, 3), 16)};${parseInt(hex.slice(3, 5), 16)};${parseInt(hex.slice(5, 7), 16)}m`;
    const close = '\x1b[22;39m';
    // AI の番の間（Python の知らせの ai_turn。文字が届いたときの値）は、色を付けたプロンプトの後ろの同じ行の文字（AI が送ったコマンドの表示）を橙にする
    const ai = tab.aiTurn === true;
    const aiCmdHex = AI_COMMAND_COLORS[display.color_scheme === 'light' ? 1 : 0];
    const aiCmdOpen = `\x1b[38;2;${parseInt(aiCmdHex.slice(1, 3), 16)};${parseInt(aiCmdHex.slice(3, 5), 16)};${parseInt(aiCmdHex.slice(5, 7), 16)}m`;
    const aiCmdClose = '\x1b[39m';
    let line = tab.promptLine;
    const parts = [];
    for (const token of text.match(PROMPT_TOKENS) || []) {
      if (token.startsWith('\x1b]') || PROMPT_PRIVATE_MODE.test(token)) {   // 題名の指定（ESC ] … BEL）と、私的なモードの切り替え（ESC [ ? 数字 h／l。新しい bash の貼り付けのモードなど）は、そのまま通す（行の中身としては見ない・行も飛ばさない）
        parts.push(token);
        continue;
      }
      if (token === '\r') {
        line = newPromptLine(true);
        line.cr = true;
        parts.push(token);
        continue;
      }
      if (token === '\n') {
        line = newPromptLine(line.cr);
        parts.push(token);
        continue;
      }
      line.cr = false;
      if (token === '\x1b') {
        line.skip = true;
        line.aiCmd = false;   // 機器が色や動きを付けたら、その行の橙は止める
        parts.push(token);
        continue;
      }
      if (line.aiCmd && !line.skip) {   // 色付きのプロンプトの続き（AI が送ったコマンドの表示）
        if (/[\x00-\x1f\x7f]/.test(token)) {
          line.aiCmd = false;
          line.skip = true;
          parts.push(token);
        } else {
          parts.push(ai ? `${aiCmdOpen}${token}${aiCmdClose}` : token);
        }
        continue;
      }
      if (line.skip || line.done) {
        parts.push(token);
        continue;
      }
      if (/[\x00-\x1f\x7f]/.test(token)) {
        line.skip = true;
        parts.push(token);
        continue;
      }
      const before = line.text.length;
      line.text += token;
      const length = line.text.length > PROMPT_LINE_LIMIT ? 0 : promptMatchLength(line.text);
      if (line.text.length > PROMPT_LINE_LIMIT) line.skip = true;
      if (length === 0) {
        parts.push(token);
        continue;
      }
      line.done = true;   // 1つの行に色を付けるのは1回だけ
      const prompt = line.text.slice(0, length);
      const aiRest = rest => (ai && rest !== '' ? `${aiCmdOpen}${rest}${aiCmdClose}` : rest);
      if (before === 0) {
        parts.push(`${open}${prompt}${close}${aiRest(token.slice(length))}`);
        line.aiCmd = true;
      } else if (line.zero && textWidth(line.text) < tab.terminal.cols) {
        // プロンプトが前の塊から続いて今の塊で揃った：行の頭から、色付きのプロンプトと続きの文字を書き直す（折り返していないときだけ）
        parts.push(`\r${open}${prompt}${close}${aiRest(line.text.slice(length))}`);
        line.aiCmd = true;
      } else {
        parts.push(token);
      }
    }
    tab.promptLine = line;
    return parts.join('');
  };

  // 描き終えた文字の数（Python が数えた数）を足していき、前の呼び出しが終わったらまとめて返す（水位。ADR-0010 決定2）
  const drawn = new Map();
  let drawnBusy = false;
  const flushDrawn = async () => {
    if (drawnBusy) return;
    drawnBusy = true;
    try {
      while (drawn.size > 0) {
        const [gen, count] = drawn.entries().next().value;
        drawn.delete(gen);
        await api().display_done(count, gen);
      }
    } catch (error) {
      // 窓が閉じかけ
    } finally {
      drawnBusy = false;
    }
  };
  const markDrawn = (gen, chars) => {
    drawn.set(gen, (drawn.get(gen) || 0) + chars);
    flushDrawn();
  };

  // ---------------------------------------------------------------- クリップボード（選んだらコピー・貼り付け）

  const warnClipboard = (tab, text) => {
    showBand(tab, 'warning', [text], 'clipboard');
  };

  const copySelection = (tab, text) => {
    if (!text) return;
    let done;
    try {
      done = navigator.clipboard.writeText(text);
    } catch (error) {
      done = Promise.reject(error);
    }
    done.catch(() => {
      if (copyWarned) return;
      copyWarned = true;   // 帯に一度だけ出す
      warnClipboard(tab, 'クリップボードにコピーできませんでした');
    });
  };

  // 貼り付けの確認の小さな窓（改行を含む貼り付けだけ。1行はそのまま送る）
  const pasteDialog = $('paste-dialog');
  let pasteAsk = null;   // 確認中の { tab, gen, token }

  // 行の数え方は Python（terminal/paste.py の count_lines）と同じ：改行（CRLF・CR・LF）で分け、末尾の改行の後の空の行は数えない。空は 0
  const countLines = text => {
    if (text === '') return 0;
    const parts = text.split(/\r\n|\r|\n/);
    if (parts[parts.length - 1] === '') parts.pop();
    return parts.length;
  };

  // 確認の窓の行数の文と「送る」の押せるかを、欄の今の中身に合わせる（空なら送れない）
  const updatePasteSummary = () => {
    const text = $('paste-body').value;
    const lines = countLines(text);
    $('paste-summary').textContent = text === '' ? '貼り付ける内容が空です。内容を入力するか、［キャンセル］を押してください。'
      : `${lines} 行を貼り付けます。内容を確認してください（編集できます）。`;
    $('paste-send').disabled = text === '';
  };
  $('paste-body').addEventListener('input', updatePasteSummary);

  const answerPaste = async send => {
    const ask = pasteAsk;
    if (send && $('paste-body').value === '') return;   // 空にしたら、送れない（窓は開いたまま）
    const edited = $('paste-body').value;   // 人が直した後の中身（直さなければ見せた中身のまま）
    pasteAsk = null;
    if (pasteDialog.open) pasteDialog.close();
    $('paste-body').value = '';
    if (ask === null) return;
    enqueue(ask.tab, async () => {
      try {
        const result = send ? await api().paste_answer(ask.gen, ask.token, true, edited)
          : await api().paste_answer(ask.gen, ask.token, false);
        if (!result.ok) showBand(ask.tab, 'error', [result.message], result.code);
      } finally {
        ask.tab.pasting = false;   // 答え（送る・やめる・Esc）が済んだ：次の貼り付けを受け付ける
      }
    });
  };
  $('paste-send').addEventListener('click', () => answerPaste(true));
  $('paste-cancel').addEventListener('click', () => answerPaste(false));
  pasteDialog.addEventListener('cancel', event => {
    event.preventDefault();   // Esc は「やめる」と同じ
    answerPaste(false);
  });

  // 確認の窓を開いたら true（貼り付けの途中の印は、答えが済むまで残す）。開かなかったら false
  const askPaste = (tab, result, gen) => {
    if (tab.closed || !tab.connected || tab.gen !== gen) return false;   // 答えが届く前に切れた・タブが閉じた：別のタブの上に窓を開かない
    if (pasteAsk !== null) {
      // 前の確認が開いたまま新しい貼り付けが来た（Python は新しい札で置き換える）。前の確認は閉じる
      if (pasteDialog.open) pasteDialog.close();
      // 置き換えられる確認が別のタブのものなら、そのタブの「貼り付け中」の印を下ろす（答えが来ないので、下ろさないと、そのタブの貼り付けが切断まで捨てられる）
      if (pasteAsk.tab !== tab) pasteAsk.tab.pasting = false;
    }
    pasteAsk = { tab, gen: tab.gen, token: result.token };
    $('paste-body').value = result.text;
    updatePasteSummary();
    if (!pasteDialog.open) pasteDialog.showModal();
    $('paste-cancel').focus();   // 開いたときの入力の位置は安全なほう（やめる）。Enter で複数行がそのまま送られないように
    return true;
  };

  const startPaste = (tab, text) => {
    if (!tab.connected || typeof text !== 'string' || text === '') return;
    const gen = tab.gen;   // 貼り付けたときの接続。列の順番が来るまでに切れた・つなぎ直したら、捨てる（新しい接続へ送らない）
    enqueue(tab, async () => {
      if (!tab.connected || tab.gen !== gen) return;
      const result = await api().paste(tab.gen, text);   // 直前に確かめたので、tab.gen は貼り付けたときの番号と同じ
      if (!result.ok) showBand(tab, 'error', [result.message], result.code);
      else if (result.confirm) askPaste(tab, result, gen);
    });
  };

  // Python の側でクリップボードを読んで貼り付ける（REQ-31）。Ctrl+V も右クリックも、いつもこれを使う（REQ-70：画面の側の
  // クリップボードの読み取りは使わない。Windows の WebView2 が、押すたびに「クリップボードの参照」の許可の窓を出すため）。
  // 読めない・空のときは、Python が理由の文を返す（帯に出す。×で閉じられる）。
  // 貼り付けは1回に1つだけ：前の貼り付けが終わる前（答えが返る前・確認の窓が開いている間）に重ねて押した分は捨てる（まとめて何回も送らない）
  const pasteFromPython = tab => {
    if (!tab.connected || tab.pasting) return;
    tab.pasting = true;
    const gen = tab.gen;   // 押したときの接続（列の順番が来るまでに変わっていたら、捨てる）
    enqueue(tab, async () => {
      let waitingAnswer = false;
      try {
        if (!tab.connected || tab.gen !== gen) return;
        const result = await api().paste_clipboard(tab.gen);   // 直前に確かめたので、押したときの番号と同じ
        if (!result.ok) showBand(tab, 'warning', [result.message], result.code);
        else if (result.confirm) waitingAnswer = askPaste(tab, result, gen);
      } finally {
        if (!waitingAnswer) tab.pasting = false;   // 確認の窓を開いたときは、その答えが済んだとき（answerPaste）に下ろす
      }
    });
  };

  const pasteFromClipboard = tab => {
    pasteFromPython(tab);
  };

  // キーの判断は Python に聞く（input_action）。返ってきた動き（copy・paste・sent・none）のとおりに動くだけ。
  // sent（機器へ送った）と none は、画面ですることがない。呼び出しに失敗したとき（窓が閉じかけ）は null
  const askKey = async (tab, key, selected) => {
    try {
      return await api().input_action(tab.gen, key, selected);
    } catch (error) {
      return null;
    }
  };

  // dropPaste が真なら、貼り付けの動きは捨てる（前の貼り付けが終わる前に重ねて押した Ctrl+V。REQ-70）。コピー・機器へ送った動きは捨てない
  const doKeyAction = (tab, reply, copyText, clearAfterCopy, dropPaste = false) => {
    if (reply === null) return;
    if (!reply.ok) {
      showBand(tab, 'error', [reply.message], reply.code);
      return;
    }
    if (reply.action === 'copy') {
      copySelection(tab, copyText);
      if (clearAfterCopy && !tab.closed) tab.terminal.clearSelection();
    } else if (reply.action === 'paste' && tab.connected) {
      if (!dropPaste) pasteFromClipboard(tab);
    }
  };

  // 修飾キーが Ctrl だけの C か V。Cmd（Mac）・Alt・Shift の付いた組み合わせと、日本語の変換中のキーは受け止めない
  // （Mac の Cmd+C・Cmd+V は、今までどおり OS のコピー・貼り付け）
  const ctrlKeyKind = event => {
    if (!event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return null;
    if (event.isComposing || event.keyCode === 229) return null;
    const key = typeof event.key === 'string' ? event.key.toLowerCase() : '';
    return key === 'c' ? 'ctrl_c' : key === 'v' ? 'ctrl_v' : null;
  };

  const handleCtrlKey = (tab, key) => {
    const terminal = tab.terminal;
    const selected = terminal.hasSelection();
    const text = selected ? terminal.getSelection() : '';   // 押したときに選んでいた文字
    if (key === 'ctrl_c') {
      // 選ばずに押した Ctrl+C は、ためていた打鍵を捨てて、順番の列を通さずにすぐ送る（今までと同じ。送信の口も優先の口へ回す）
      if (!selected) tab.inputBuffer = '';
      askKey(tab, key, selected).then(reply => doKeyAction(tab, reply, text, true));
      return;
    }
    // Ctrl+V は、先に打った文字の後に届くよう、タブの順番の列から送る
    // 前の貼り付けが終わる前（答えが返る前・確認の窓が開いている間）に押した Ctrl+V は、押した時点で「重ねて押した」と覚えておく。
    // Python の答えが「貼り付け」のときだけ捨てる（「Ctrl+V を機器へ送信する」の設定のときの Ctrl+V は、捨てずに送る）
    const pressedWhilePasting = tab.pasting;
    const gen = tab.gen;   // 押したときの接続（列の順番が来るまでに変わっていたら、捨てる）
    enqueue(tab, async () => {
      if (tab.gen !== gen) return;
      doKeyAction(tab, await askKey(tab, key, selected), text, false, pressedWhilePasting);
    });
  };

  // ---------------------------------------------------------------- 小さな窓（パスワード・パスフレーズ・keyboard-interactive）

  const promptDialog = $('prompt-dialog');
  const promptQueue = [];   // 聞く順番を待っている質問
  let promptNow = null;     // 今出している質問 { event, inputs }

  const closePromptDialog = () => {
    for (const input of $('prompt-fields').querySelectorAll('input')) input.value = '';   // 答えを残さない
    $('prompt-fields').replaceChildren();
    if (promptDialog.open) promptDialog.close();
    promptNow = null;
  };

  const sendPromptAnswer = async (id, answers) => {
    try {
      await api().prompt_answer(id, answers);
    } catch (error) {
      // 窓が閉じかけ
    }
  };

  const showNextPrompt = () => {
    if (promptNow !== null || promptQueue.length === 0) return;
    const event = promptQueue.shift();
    const heading = event.kind === 'passphrase' ? '秘密鍵のパスフレーズ'
      : event.kind === 'password' ? 'パスワード' : '認証の入力要求（キーボードインタラクティブ）';
    $('prompt-title').textContent = `${heading}：${event.device}`;
    $('prompt-stage').textContent = event.stage_count > 1 ? `経由する段：${event.stage}（踏み台）` : `機器：${event.device}`;
    const details = [];
    if (event.key_file) details.push(`秘密鍵ファイル：${event.key_file}`);
    if (event.title) details.push(event.title);
    if (event.instructions) details.push(event.instructions);
    $('prompt-detail').textContent = details.join('\n');
    $('prompt-detail').hidden = details.length === 0;
    const inputs = [];
    const fields = [];
    const questions = event.questions.length > 0 ? event.questions
      : [{ text: heading, echo: false }];
    for (const question of questions) {
      const wrapper = document.createElement('label');
      wrapper.className = 'cp-prompt-field';
      const text = document.createElement('span');
      text.textContent = question.text;
      const input = document.createElement('input');
      input.className = 'pilot-input';
      // パスワードとパスフレーズ、機器が「見せない」と印をつけた質問は伏せて入力させる
      input.type = (event.kind !== 'interactive' || !question.echo) ? 'password' : 'text';
      input.autocomplete = 'off';
      input.spellcheck = false;
      wrapper.append(text, input);
      fields.push(wrapper);
      inputs.push(input);
    }
    $('prompt-fields').replaceChildren(...fields);
    promptNow = { event, inputs };
    promptDialog.showModal();
    inputs[0].focus();
  };

  const answerPrompt = async accept => {
    const now = promptNow;
    if (now === null) return;
    const answers = accept ? now.inputs.map(input => input.value) : null;
    closePromptDialog();
    await sendPromptAnswer(now.event.id, answers);
    showNextPrompt();
  };
  $('prompt-ok').addEventListener('click', () => answerPrompt(true));
  $('prompt-cancel').addEventListener('click', () => answerPrompt(false));
  promptDialog.addEventListener('cancel', event => {
    event.preventDefault();   // Esc は「やめる」と同じ
    answerPrompt(false);
  });
  promptDialog.addEventListener('keydown', event => {
    if (event.key === 'Enter' && event.target.tagName === 'INPUT') {
      event.preventDefault();
      answerPrompt(true);
    }
  });

  // Python が質問を取り消した（接続の処理が終わった・時間切れ・タブを閉じた）：出している窓を閉じ、待ちの列からも外す
  const dropPrompt = id => {
    const index = promptQueue.findIndex(event => event.id === id);
    if (index >= 0) promptQueue.splice(index, 1);
    if (promptNow !== null && promptNow.event.id === id) {
      closePromptDialog();
      showNextPrompt();
    }
  };

  // タブを閉じたとき、そのタブの接続の途中の質問を「やめる」にする
  const cancelPromptsOf = tab => {
    for (const event of promptQueue.filter(item => item.tab === tab.token)) {
      dropPrompt(event.id);
      sendPromptAnswer(event.id, null);
    }
    if (promptNow !== null && promptNow.event.tab === tab.token) {
      const id = promptNow.event.id;
      closePromptDialog();
      sendPromptAnswer(id, null);
      showNextPrompt();
    }
  };

  // ---------------------------------------------------------------- タブ

  const newTabObject = () => {
    const pane = document.createElement('div');
    pane.className = 'cp-term-pane';
    pane.hidden = true;
    terminalHost.appendChild(pane);
    // convertEol は使わない（シリアルの改行の補いは Python のセッションがする）
    const terminal = new Terminal({
      cursorBlink: true,
      cursorStyle: display.cursor_style,
      scrollback: display.scrollback_lines,
      fontFamily: display.font_stack,
      fontSize: display.font_size,
      theme: themeOf(display.color_scheme),
      // 機器の出力の OSC 8 のリンク（ESC ] 8 ; ; URL）は、押しても何も開かない。xterm.js の既定（confirm で聞いて window.open で開く）を使わせない。
      // 機器の出力は信用しないデータなので、画面から外のページを開く口を作らない
      linkHandler: { activate: () => {}, allowNonHttpProtocols: false }
    });
    const fitAddon = new FitAddon.FitAddon();
    terminal.loadAddon(fitAddon);
    terminal.open(pane);
    const tab = {
      token: `t${nextTabNumber}`,   // Python へは、質問の知らせにそのまま返してもらう印として渡すだけ
      pane, terminal, fitAddon,
      gen: 0,
      title: '',
      lowered: '',
      status: '未接続',
      logText: '',
      band: null,
      logState: null,          // 端末ログの状態（recording・paused・failed。接続していなければ null。REQ-31）
      sending: false,          // 登録コマンドを送っている間 true（帯が置き換わっても中止のボタンを出し続ける印。REQ-26）
      sendingText: '',
      connected: false,
      busy: false,
      closed: false,
      keyConfirm: null,        // 「知らない鍵」の確認中なら { passcode, fingerprint }
      replaceInfo: null,       // 「違う鍵」の受け入れ直しの確認中なら、断られたときの返り値（合言葉・指紋・名前など。パスワードは入れない）
      request: null,           // つなぎ直し・同じ設定でもう1本のための設定（パスワードは入れない）
      portChange: null,        // シリアルのタブだけ { request, serial }：［ポートを変えて再接続…］が使う、試した要求と、つながったときの今のポート・速さ（REQ-82 件31）
      pendingParams: null,     // 確認の間の接続の要求
      heldPassword: '',        // 確認の間だけ持つパスワード（その場で打つ SSH。受け入れ・取り消し・タブを閉じたら捨てる）
      copyTimer: null,
      aiTurn: false,           // AI の番の間だけ true（端末の枠に「AI が打っています」を出す。Python の題の知らせの ai_turn から。REQ-45）
      ai: newAiState(),        // このタブの AI の欄の中身（REQ-45）
      aiRequest: null,         // AI が開いたタブの、頼みの番号（接続の呼び出しに付ける。つながった・失敗したら外す。REQ-67）
      appRequest: null,        // AI の欄から頼まれた接続（REQ-96）の頼みの印（接続の呼び出しに app_request として付ける。結果が出たら外す。接続の設定には渡らない）
      appPane: null,           // 接続していないタブの AI の欄の番号（REQ-96。ai_app_options が振る。タブを閉じたら・つないで依頼が終わったら捨てる）
      borrowed: false,         // AI が使用中のタブ（帯を出し、このタブでは AI 調査を始められない。REQ-67）
      borrowedFrom: '',        // 使用中のとき、元のタブの機器名
      queue: Promise.resolve(),
      pasting: false,          // Ctrl+V・右クリックの貼り付けの途中（確認の窓が開いている間も）。重ねて押した分は捨てる（REQ-70）
      inputBuffer: '',
      inputGen: 0,             // ためている打鍵を打ったときの接続の番号
      appOptionsLoading: null, // 接続していないタブの AI の欄の選択肢を読んでいる途中の約束（同時に2回読まない）
      flushScheduled: false,
      sizeDirty: false,
      sizeBusy: false
    };
    nextTabNumber += 1;

    terminal.onData(data => {
      if (!tab.connected) return;
      if (data === '\x03') {
        // Ctrl+C だけはためずにすぐ送る。ためていた打鍵は捨てる（Python の送信の口も、ふだんの列の残りを捨てて先に送る）
        tab.inputBuffer = '';
        api().send_input(tab.gen, data).catch(() => {});
        return;
      }
      if (tab.inputBuffer === '' || tab.inputGen !== tab.gen) {   // ためた打鍵は、打ったときの接続の分だけ（前の接続の残りは捨てる）
        tab.inputBuffer = '';
        tab.inputGen = tab.gen;
      }
      tab.inputBuffer += data;
      scheduleFlush(tab);
    });
    // Ctrl だけの C・V は、端末の部品にもブラウザの既定の動きにも渡さず、Python の判断で動く（REQ-27）
    terminal.attachCustomKeyEventHandler(event => {
      const key = ctrlKeyKind(event);
      if (key === null) return true;
      event.preventDefault();
      if (event.type === 'keydown') handleCtrlKey(tab, key);
      return false;
    });
    terminal.onSelectionChange(() => {
      // 選んでいる間に何度も書かないよう、少し待って、選んだ文字があるときだけ Python に聞く（オフなら何もしない）
      if (tab.copyTimer !== null) clearTimeout(tab.copyTimer);
      tab.copyTimer = setTimeout(async () => {
        tab.copyTimer = null;
        if (tab.closed || !terminal.hasSelection()) return;
        const text = terminal.getSelection();
        if (!text) return;
        doKeyAction(tab, await askKey(tab, 'selection', true), text, false);
      }, 120);
    });
    // 貼り付けは xterm.js より先に受けて止め、改行を含むものは確認を挟む（1行はそのまま送る）
    pane.addEventListener('paste', event => {
      event.preventDefault();
      event.stopPropagation();
      const text = event.clipboardData ? event.clipboardData.getData('text') : '';
      startPaste(tab, text);
    }, true);
    // 右クリックはメニューを常に出さずに、Python に聞く。オンならクリップボードの文字を貼り付ける（Tera Term と同じ）。オフなら何もしない
    pane.addEventListener('contextmenu', async event => {
      event.preventDefault();
      doKeyAction(tab, await askKey(tab, 'right_click', terminal.hasSelection()), '', false);
    });
    return tab;
  };

  const activate = tab => {
    if (current === tab) return;
    if (current !== null) current.pane.hidden = true;
    current = tab;
    tab.pane.hidden = false;
    render();
    setWindowTitle();
    if (aiOpen) refreshAiOptions(tab);   // タブを切り替えると、そのタブの欄に変わる（依頼できるかは、そのタブの接続で確かめ直す）
    requestAnimationFrame(() => {
      fit(tab);
      if (tab === current) tab.terminal.focus();
    });
  };

  const addTab = () => {
    const tab = newTabObject();
    tabs.push(tab);
    activate(tab);
    return tab;
  };

  // AI が新しいタブを後ろで開く（REQ-67）：元のタブの表示は奪わない。つないで、頼みの番号で結果を AI の作業に答える
  const openTabForAi = event => {
    const tab = newTabObject();
    tabs.push(tab);
    tab.aiRequest = event.id;
    renderTabs();
    connectTab(tab, { device_name: event.device_name }, null);
  };

  // AI が開いたタブの接続を取り消す（断る・帯を閉じる・タブを閉じる）。AI の作業には「止める」答えになる
  const cancelAiRequest = tab => {
    if (tab.aiRequest === null) return;
    const id = tab.aiRequest;
    tab.aiRequest = null;
    api().ai_tab_cancel(id).catch(() => {});
  };

  // 接続していないタブの AI の欄の番号を捨てる（REQ-96。Python は、動いていれば取り消す）
  const forgetAppPane = tab => {
    if (tab.appPane === null) return;
    const pane = tab.appPane;
    tab.appPane = null;
    tabByGen.delete(pane);
    api().ai_app_forget(pane).catch(() => {});
  };

  const closeTab = async tab => {
    if (tab.closed) return;
    tab.closed = true;
    cancelAiRequest(tab);
    forgetAppPane(tab);
    if (tab.keyConfirm !== null) {
      const passcode = tab.keyConfirm.passcode;
      tab.keyConfirm = null;
      api().cancel_host_key(passcode).catch(() => {});
    }
    if (tab.replaceInfo !== null) {
      const passcode = tab.replaceInfo.replace_passcode;
      tab.replaceInfo = null;
      if (replaceTab === tab) closeReplaceDialog();
      api().cancel_host_key(passcode).catch(() => {});
    }
    tab.heldPassword = '';
    closeTabAsks(tab);   // このタブの確認の画面を閉じる（もう無いタブを指さない）
    if (aiReportView !== null && aiReportView.tab === tab) {   // 詳しいレポートと［ポートを変えて再接続…］は、タブを閉じるときだけ閉じる
      aiReportView = null;
      if (aiReportDialog.open) aiReportDialog.close();
    }
    if (portChangeNow !== null && portChangeNow.tab === tab) closePortChange();
    if (tab.gen) {
      forgetGen(tab.gen);
      if (tab.connected) api().disconnect(tab.gen).catch(() => {});   // 機器へは何も書かず、セッションを閉じる
    }
    tab.connected = false;
    tab.sending = false;
    const index = tabs.indexOf(tab);
    tabs.splice(index, 1);
    tab.terminal.dispose();
    tab.pane.remove();
    if (tabs.length === 0) {
      current = null;
      addTab();
    } else if (current === tab) {
      current = null;
      activate(tabs[Math.min(index, tabs.length - 1)]);
    } else {
      renderTabs();
    }
  };

  // ---------------------------------------------------------------- 接続

  // シリアルのポートは、つながっているものをプルダウンで選ぶ（Tera Term のように「COM3: USB Serial Port」と見せる）。一覧に無いときは手で入れる
  const MANUAL_PORT = '__manual__';
  // REQ-82 件31：Python が USB シリアルを先・シリアルではない口（Bluetooth-Incoming-Port など）を後ろに並べて group（usb・other・not_serial）を付けて返す。
  // 今の値が無いときは、シリアルではない口でない最初のポートを選ぶ。シリアルではない口しか無いときは、先頭に空の項目を置いてそれを選ぶ
  const NOT_SERIAL_NOTE = '（シリアル機器ではない可能性があります）';
  const NO_USB_SERIAL = 'USB シリアルが見つかりません（一覧から選択するか、手動で入力）';
  const fillPortSelect = (select, ports, current, valueOf) => {
    const options = ports.map(item => [valueOf(item), item.group === 'not_serial' ? `${item.label}${NOT_SERIAL_NOTE}` : item.label]);
    if (current && !options.some(([value]) => value === current) && !ports.some(item => item.device === current)) {
      options.push([current, `${current}（現在の設定）`]);
    }
    const firstSerial = ports.find(item => item.group !== 'not_serial');
    const fallback = firstSerial ? valueOf(firstSerial) : '';
    if (options.length === 0) options.push(['', '接続されているシリアルポートが見つかりません']);
    else if (!firstSerial) options.unshift(['', NO_USB_SERIAL]);
    options.push([MANUAL_PORT, '手動で入力…']);
    select.replaceChildren(...options.map(([value, text]) => {
      const option = document.createElement('option');
      option.value = value;
      option.textContent = text;
      return option;
    }));
    const byDevice = ports.find(item => item.device === current);
    select.value = byDevice ? valueOf(byDevice) : (current || fallback);
  };
  const loadSerialPorts = async () => {
    try {
      const detail = await api().device_detail('');
      return detail && detail.ok && Array.isArray(detail.serial_ports) ? detail.serial_ports : [];
    } catch (error) {
      return [];
    }
  };
  const syncToolbarPort = () => {
    const manual = $('device-select').value === MANUAL_PORT;
    $('device').hidden = !(kind.value === 'serial' && manual);
    if (!manual) $('device').value = $('device-select').value;
  };
  const refreshToolbarPorts = async () => {
    fillPortSelect($('device-select'), await loadSerialPorts(), $('device').value, item => item.device);
    syncToolbarPort();
  };
  $('device-select').addEventListener('change', syncToolbarPort);
  $('speed-probe').addEventListener('click', async () => {
    const tab = current;
    const say = (text, isError = false) => {
      if (tab !== null) showBand(tab, isError ? 'error' : 'info', [text]);
    };
    const speed = await probeSpeed($('device').value.trim(), { data_bits: 8, parity: 'none', stop_bits: 1 }, say);
    if (speed !== null) $('baudrate').value = String(speed);
  });
  $('device-select').addEventListener('focus', refreshToolbarPorts);

  const updateFields = () => {
    for (const el of form.querySelectorAll('[data-kinds]')) {
      el.hidden = !el.dataset.kinds.split(' ').includes(kind.value);
    }
    $('port').placeholder = kind.value === 'telnet' ? '23' : '22';
    if (kind.value === 'serial') refreshToolbarPorts();
    else $('device').hidden = true;
  };
  kind.addEventListener('change', updateFields);
  updateFields();

  // その場で打つ接続の要求（パスワードはここでは持たない。接続の呼び出しにだけ付ける）
  const formRequest = () => ({
    kind: kind.value,
    host: $('host').value,
    port: $('port').value,
    username: $('username').value,
    legacy: $('legacy').checked,
    device: $('device').value,
    baudrate: $('baudrate').value,
    encoding: $('encoding').value,
    enter: $('enter').value,
    backspace: $('backspace').value
  });

  // 実際に使った方式と接続先（機器一覧から開く接続は、接続欄で選んでいる方式を使わず、登録の方式でつなぐ）
  const KIND_NAMES = { ssh: 'SSH', telnet: 'Telnet', serial: 'シリアル' };
  const withKind = (kindName, label) => (KIND_NAMES[kindName] ? `${KIND_NAMES[kindName]} ${label}` : label);

  const stageLine = stage => (stage && stage.count > 1 ? stage.label : null);

  const showUnknownKey = (tab, result) => {
    tab.keyConfirm = { passcode: result.passcode, fingerprint: result.fingerprint };
    const lines = [
      '初めて接続するホストです。SSH ホストキーのフィンガープリントを確認してから受け入れてください',
      `機器：${result.host}:${result.port === null ? '' : result.port}`,
      { text: `フィンガープリント：${result.key_type} ${result.fingerprint}`, cls: 'cp-band-fingerprint' }
    ];
    const stage = stageLine(result.stage);
    if (stage) lines.splice(1, 0, `経由する段：${stage}（踏み台）`);
    showBand(tab, 'warning', lines, 'host_key_unknown', { keyBand: true, accept: true, cancel: true });
  };

  // 違う鍵：断った帯。新しい鍵を取り直せているとき（replace_available）だけ「受け入れ直す」を出す（人が指紋と機器の名前を確かめる窓へ）
  const showChangedKey = (tab, result) => {
    const lines = [
      result.message,
      `機器：${result.host}:${result.port === null ? '' : result.port}`,
      { text: `登録済みのフィンガープリント：${result.expected_fingerprint}`, cls: 'cp-band-fingerprint' },
      { text: `現在のフィンガープリント：${result.actual_fingerprint}`, cls: 'cp-band-fingerprint' },
      `known_hosts ファイル：${result.known_hosts}`
    ];
    const stage = stageLine(result.stage);
    if (stage) lines.splice(1, 0, `経由する段：${stage}（踏み台）`);
    showBand(tab, 'error', lines, 'host_key_changed', { replace: result.replace_available === true });
  };

  // 接続の結果より先に届いた知らせは、gen ごとにためておき、結果で gen がタブに結びついたときに順に処理する
  const holdEarly = event => {
    if (connecting === 0) return;
    if (!early.has(event.gen)) {
      if (early.size >= MAX_EARLY_GENS) early.delete(early.keys().next().value);
      early.set(event.gen, []);
    }
    early.get(event.gen).push(event);
  };

  // fromField が真のときだけ、入力欄のパスワードを使う（接続の欄の送信）。つなぎ直し・同じ設定でもう1本は使わず、要るときは小さな窓で聞く
  // replace が真のときは、「違う鍵」の受け入れ直し（名前を打った答え { passcode, name }）で、記録を差し替えて開き直す
  const connectTab = async (tab, request, accept, fromField = false, replace = null) => {
    if (tab.busy || tab.connected || tab.closed) return;
    fit(tab);
    const params = { ...request, columns: tab.terminal.cols, rows: tab.terminal.rows, tab: tab.token };
    if (tab.aiRequest !== null) params.ai_request = tab.aiRequest;   // AI が開いたタブ：TCP の待ちは5秒になり、結果が AI の作業に答えられる（REQ-67）
    if (tab.appRequest !== null) {   // AI の欄から頼まれた接続（REQ-96）：頼みの印を付ける。Python が結果（開けた・ホストキーの確認待ち・失敗）をその依頼に答える。印は1回だけ使う
      params.app_request = tab.appRequest;
      tab.appRequest = null;
    }
    if (request.kind === 'ssh') {
      if (accept || replace) params.password = tab.heldPassword;   // 確認の間だけタブが持っていたもの
      else if (fromField) params.password = $('password').value;
    }
    tab.heldPassword = '';
    if (fromField || accept) $('password').value = '';
    tab.busy = true;
    tab.keyConfirm = null;
    tab.status = '接続しています…';
    connecting += 1;
    hideBand(tab);
    render();
    let result;
    try {
      if (replace) result = await api().replace_and_connect(params, replace.passcode, replace.name);
      else if (accept) result = await api().accept_and_connect(params, accept.passcode, accept.fingerprint);
      else result = await api().connect(params);
    } catch (error) {
      result = { ok: false, code: 'error', message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    connecting -= 1;
    tab.busy = false;
    const heldForConfirm = typeof params.password === 'string' ? params.password : '';
    delete params.password;
    if (tab.closed) {
      // 接続の途中でタブが閉じられた：できた接続は閉じる
      if (result.ok) api().disconnect(result.generation).catch(() => {});
      early.delete(result.generation);
      return;
    }
    if (!result.ok && result.ai_close === true) {   // AI が開いたタブが届かなかった：一度もつながらなかった空のタブは閉じる（AI は今の機器から乗り込む。REQ-67）
      tab.aiRequest = null;
      closeTab(tab);
      return;
    }
    if (result.code !== 'host_key_unknown') tab.aiRequest = null;   // 答えが済んだ（つながった・失敗した）。知らない鍵の確認のときだけ、頼みを残す
    if (result.ok) {
      tab.request = request;
      tab.portChange = result.kind === 'serial' ? { request, serial: result.serial || null } : null;
      resetPromptLine(tab);   // プロンプトの色の「今の行」の覚えは、新しい接続で捨てる（REQ-82 件33）
      tab.pendingParams = null;
      if (tab.gen && tab.gen !== result.generation) leaveGen(tab);   // 相手から切られたタブで、別の接続を始めた：前の番号をここで外す
      tab.gen = result.generation;
      tabByGen.set(tab.gen, tab);
      tab.connected = true;
      tab.status = `接続中：${withKind(result.kind, result.label)}`;
      tab.lowered = result.lowered || '';
      tab.replaceInfo = null;
      tab.title = result.title || '';
      tab.logState = typeof result.log_state === 'string' ? result.log_state : 'recording';
      setLogNames(tab, result.raw_log, result.events_log);
      if (aiReportView !== null && aiReportView.tab === tab && aiReportView.view.latest === true) {
        aiReportView.view = { ...aiCurrentView(tab.ai), latest: false };   // 前の接続の報告を開いたまま：見ている中身を、新しい接続の（空の）状態に替えない
      }
      // この欄から頼んだ接続で、空のタブに1台つないだとき（REQ-96）は、会話を消さずに引き継ぐ（依頼はまだ続いている）。それ以外は、AI の欄も新しく始める
      if (tab.ai.appRunning !== true) {
        forgetAppPane(tab);   // 接続していないタブの欄の番号は、つないだら要らない（この接続からは、接続の通し番号で呼ぶ。REQ-96）
        tab.ai = { ...newAiState(), draft: tab.ai.draft, profileId: tab.ai.profileId, platform: tab.ai.platform };   // 新しい接続は、AI の欄も新しく始める（依頼の下書きと、直接つないだシリアルの機種の選択は、既定として残す。REQ-80）
      }
      tab.aiTurn = false;
      if ([...aiTails.values()].some(tail => tail.tab === tab)) aiSay(tab, AI_TAIL_TEXT, false);
      render();
      if (aiOpen) refreshAiOptions(tab);
      setWindowTitle();
      if (tab === current) tab.terminal.focus();
      tab.sizeDirty = true;
      sendSize(tab);
      const held = early.get(result.generation) || [];
      early.delete(result.generation);
      for (const event of held) receive(event);   // 結果より先に届いた知らせ（最初の出力・切断など）
      return;
    }
    if (result.code === 'host_key_unknown') {
      tab.status = '未接続';
      tab.pendingParams = request;
      tab.heldPassword = heldForConfirm;   // パスワードは、確認の間だけこのタブが持つ（まだ認証に使っていない）
      showUnknownKey(tab, result);
      render();
      return;
    }
    tab.status = '未接続';
    if (replace) {
      // 受け入れ直しの失敗：名前の打ち間違いは窓を開き直して残りの回数を見せる。確認が捨てられた・そのほかは帯に出す
      if (result.code === 'replace_name_mismatch' && result.discarded !== true && tab.replaceInfo !== null) {
        tab.heldPassword = heldForConfirm;
        render();
        openReplaceDialog(tab, `${result.message}（あと ${result.remaining} 回）`);
        return;
      }
      tab.replaceInfo = null;
    }
    if (result.code === 'host_key_changed') {
      tab.replaceInfo = result.replace_available === true ? result : null;
      tab.pendingParams = request;
      tab.heldPassword = tab.replaceInfo !== null ? heldForConfirm : '';
      showChangedKey(tab, result);
    } else {
      if (result.serial_retry === true) tab.portChange = { request, serial: null };   // ポートが開けなかったシリアル：試した要求を覚え、選び直せるようにする
      const tried = typeof result.tried_label === 'string' ? [`接続先：${withKind(result.tried_kind, result.tried_label)}`] : [];
      showBand(tab, 'error', [...tried, result.message], result.code, { portChange: result.serial_retry === true });
    }
    render();
  };

  // 今のタブが空いていればそのタブで、使っていれば新しいタブで接続する
  const tabForNewConnection = () => (current !== null && !isLocked(current) ? current : addTab());

  form.addEventListener('submit', event => {
    event.preventDefault();
    if (!canConnect) return;
    connectTab(tabForNewConnection(), formRequest(), null, true);   // 空いているタブならそのタブ、使っているなら新しいタブ（今のタブは切らない。REQ-82 件28）
  });
  bandAccept.addEventListener('click', () => {
    const tab = current;
    if (tab === null || tab.keyConfirm === null || tab.pendingParams === null) return;
    const accept = tab.keyConfirm;
    connectTab(tab, tab.pendingParams, accept);
  });
  // 「知らない鍵」の確認を取り消す（「やめる」と、帯の×が使う）
  const cancelKeyConfirm = async tab => {
    if (tab === null || tab.keyConfirm === null) return;
    const passcode = tab.keyConfirm.passcode;
    tab.keyConfirm = null;
    tab.pendingParams = null;
    tab.heldPassword = '';
    cancelAiRequest(tab);   // AI が開いたタブなら、AI の作業は「止める」（知らないホストキーを受け入れない。REQ-67）
    hideBand(tab);
    render();
    try {
      await api().cancel_host_key(passcode);
    } catch (error) {
      // 窓が閉じかけ
    }
  };
  bandCancel.addEventListener('click', () => cancelKeyConfirm(current));
  // 切断：状態の行の右のボタンと、タブのメニューの「切断」は、同じ処理（REQ-30）
  const disconnectCurrent = async () => {
    const tab = current;
    if (tab === null || !tab.connected) return;
    const working = aiWorking(tab);
    const { gen } = tab;
    settleTab(tab);
    let result = null;
    try {
      result = await api().disconnect(tab.gen);
    } catch (error) {
      // 窓が閉じかけ
    }
    if (tab.gen !== gen || tab.closed) return;   // 答えを待つ間に、このタブはもうつなぎ直した（新しい接続の番号を捨てない）
    leaveGen(tab);
    // 答えを待つ間に、同じタブで新しい接続を始めた（接続の途中・ホスト鍵の確認中）：「切断したらタブを閉じる」で新しい接続ごと閉じない・状態を上書きしない
    if (isLocked(tab)) return;
    tab.status = '未接続';
    if (result !== null && typeof result.title === 'string') setTitle(tab, result.title);   // AI の番の途中で切った：「AI 操作中」を外した題
    if (result !== null && result.close_tab === true && !working) {   // 設定がオンで、AI の番の途中でなければ、Python がタブを閉じる印を返す（REQ-31）。AI の作業の途中なら、終わりの報告を見せるために閉じない
      closeTab(tab);
      return;
    }
    render();
  };
  disconnectButton.addEventListener('click', disconnectCurrent);
  tabMenuDisconnect.addEventListener('click', disconnectCurrent);
  newSameButton.addEventListener('click', () => {
    const source = current;
    if (source === null || source.request === null) return;
    const tab = addTab();   // 新しいタブで、同じ設定（パスワードは持たないので、要るときは小さな窓で聞く）
    connectTab(tab, source.request, null);
  });
  // 同じタブで、古い接続を切り（古い番号を捨て）、与えられた要求でつなぎ直す。つなぎ直しと［ポートを変えて再接続…］が使う
  const reconnectTab = async (tab, request) => {
    const { gen } = tab;
    if (tab.connected) {
      settleTab(tab);
      try {
        const result = await api().disconnect(tab.gen);   // 古い接続を閉じる（端末ログも閉じる）。つなぎ直しでは、タブを閉じる印は見ない
        if (result && typeof result.title === 'string') setTitle(tab, result.title);
      } catch (error) {
        // 窓が閉じかけ
      }
    }
    if (tab.gen !== gen || tab.closed || tab.busy) return;   // 答えを待つ間に、もう片方の［再接続］が先につないだ・つないでいる
    leaveGen(tab);
    tab.terminal.write('\r\n[再接続]\r\n');
    await connectTab(tab, request, null);   // 同じタブで開き直す。端末ログは新しいファイルの組になる
  };
  reconnectButton.addEventListener('click', () => {
    const tab = current;
    if (tab === null || tab.request === null || tab.busy || tab.keyConfirm !== null) return;
    reconnectTab(tab, tab.request);
  });

  // ---- ［ポートを変えて再接続…］（REQ-82 件31）：シリアルのタブで、ポートと速さを選び直して、同じタブでつなぎ直す
  // 直接つないだシリアル：要求の device と baudrate を選び直した値にする。機器一覧から開いたタブ：既定は「この接続だけ」
  // （要求に serial_override を付ける。機器一覧は変えない）。「機器一覧の登録も変える」は、機器の詳細を読み直してホストと速さを書き換えて保存してから、機器の名前でつなぐ
  const portChangeDialog = $('port-change-dialog');
  let portChangeNow = null;   // 開いている間の { tab, viaDevice, name }
  const portChangeSay = (text) => { $('port-change-message').textContent = text; };
  const syncPortChangeManual = () => { $('port-change-manual-field').hidden = $('port-change-port').value !== MANUAL_PORT; };
  const closePortChange = () => {
    if (portChangeDialog.open) portChangeDialog.close();
    portChangeNow = null;
  };

  const openPortChange = async tab => {
    if (tab === null || tab.portChange === null || tab.busy || tab.keyConfirm !== null) return;
    const { request, serial } = tab.portChange;
    const viaDevice = typeof request.device_name === 'string';
    let ports;
    let nowDevice;
    let nowBaud;
    let nowPort = '';
    if (viaDevice) {
      const detail = await callApi(() => api().device_detail(request.device_name), '機器の設定を読めませんでした');
      ports = detail.ok && Array.isArray(detail.serial_ports) ? detail.serial_ports : [];
      const override = request.serial_override;
      if (override) {
        nowDevice = override.device;
        nowBaud = override.baudrate;
      } else if (serial) {
        nowDevice = serial.device;
        nowBaud = serial.baudrate;
      } else {
        nowDevice = detail.ok ? detail.fields.host : '';
        nowBaud = detail.ok ? detail.fields.port : '';
      }
      if (serial && nowDevice === serial.device) nowPort = serial.port;
    } else {
      ports = await loadSerialPorts();
      nowDevice = request.device;
      nowBaud = request.baudrate;
      nowPort = serial ? serial.port : '';
    }
    if (tab.closed || tab.busy || tab.keyConfirm !== null) return;
    portChangeNow = { tab, viaDevice, name: viaDevice ? request.device_name : '' };
    const shown = nowPort && nowPort !== nowDevice ? `${nowPort}（指定：${nowDevice}）` : nowDevice;
    $('port-change-current').textContent = `今のポート：${shown || '（不明）'}／ボーレート：${nowBaud || '（不明）'}`;
    fillPortSelect($('port-change-port'), ports, nowDevice, item => (viaDevice ? item.value : item.device));
    $('port-change-manual').value = '';
    $('port-change-baud').value = String(nowBaud || '');
    $('port-change-scope').hidden = !viaDevice;
    $('port-change-scope-tab').checked = true;
    syncPortChangeManual();
    portChangeSay('');
    if (!portChangeDialog.open) portChangeDialog.showModal();
    $('port-change-port').focus();
  };

  const applyPortChange = guarded('port-change', async () => {   // 二度押しで2回つなぎ直さない
    const now = portChangeNow;
    if (now === null) return;
    const { tab } = now;
    const picked = $('port-change-port').value;
    const device = (picked === MANUAL_PORT ? $('port-change-manual').value : picked).trim();
    const baud = $('port-change-baud').value.trim();
    if (device === '') {
      portChangeSay('ポートを選ぶか、手動で入力してください');
      return;
    }
    if (!/^[0-9]+$/.test(baud) || Number(baud) < 1) {
      portChangeSay('ボーレートは 1 以上の整数にしてください');
      return;
    }
    if (tab.closed || tab.busy || tab.keyConfirm !== null || tab.portChange === null) {
      closePortChange();
      return;
    }
    const base = tab.portChange.request;
    let request;
    if (!now.viaDevice) {
      request = { ...base, device, baudrate: baud };
    } else if ($('port-change-scope-device').checked) {
      const detail = await callApi(() => api().device_detail(now.name), '機器の設定を読めませんでした');
      if (!detail.ok) {
        portChangeSay(detail.message);
        return;
      }
      const saved = await callApi(() => api().device_save(detail.original, { ...detail.fields, host: device, port: baud }), '機器一覧を保存できませんでした');
      if (!saved.ok) {
        portChangeSay(Object.values(saved.errors || {}).join('／') || saved.message || '機器一覧を保存できませんでした');
        return;
      }
      if (!saved.applied) {
        portChangeSay('確認が必要な変更のため、ここでは保存できません。機器の編集画面から変えてください');
        return;
      }
      await afterEdit(saved, '保存しました');
      request = { device_name: now.name };   // 登録を変えたので、機器の名前でつなぐ（要求の差し替えは付けない）
    } else {
      request = { device_name: now.name, serial_override: { device, baudrate: Number(baud) } };
    }
    closePortChange();
    if (tab.closed || tab.busy || tab.keyConfirm !== null) return;
    await reconnectTab(tab, request);
  });
  $('port-change-port').addEventListener('change', syncPortChangeManual);
  $('port-change-ok').addEventListener('click', applyPortChange);
  $('port-change-cancel').addEventListener('click', closePortChange);
  portChangeDialog.addEventListener('cancel', event => {
    event.preventDefault();
    closePortChange();
  });
  tabMenuChangePort.addEventListener('click', () => openPortChange(current));
  bandChangePort.addEventListener('click', () => openPortChange(current));
  $('new-tab').addEventListener('click', () => addTab());
  $('open-log-folder').addEventListener('click', async () => {
    const tab = current;
    try {
      const result = await api().open_log_folder(tab !== null && tab.connected ? tab.gen : null);   // 接続中のタブは、そのタブの今のログのフォルダ（切り替えた後は新しい置き場所）
      if (!result.ok && tab !== null) showBand(tab, 'error', [result.message], result.code);
    } catch (error) {
      if (tab !== null) showBand(tab, 'error', ['ログフォルダを開けませんでした'], 'open_folder_failed');
    }
  });

  // ---------------------------------------------------------------- 右クリックのメニュー（REQ-30）
  // タブのメニュー（登録コマンド・切断・同じ機器をもう1つのタブで開く・つなぎ直し）と、機器一覧のフォルダのメニュー。
  // 窓（ダイアログ）ではなく、HTML に置いた小さな枠。外をクリックするか Esc・項目を選ぶと閉じる

  const tabMenu = $('tab-menu');
  const folderMenu = $('folder-menu');
  const logMenu = $('log-menu');   // 端末ログの状態の印を押したときのメニュー（REQ-31）
  const deviceMenu = $('device-menu');   // 機器の右クリック
  const treeMenu = $('tree-menu');       // 機器一覧の何も無い所の右クリック
  let folderMenuPath = null;   // フォルダのメニューを開いたフォルダのパス
  const devicesAddButton = $('devices-add');   // 機器一覧の見出しの［＋］（REQ-95）：空いた所の右クリックと同じメニュー（treeMenu）を、ボタンのすぐ下に開く
  let menuOpener = null;   // メニューを開いたボタン（Esc で閉じたとき、フォーカスを戻す先。右クリックで開いたメニューは null）

  const hideMenus = () => {
    tabMenu.hidden = true;
    folderMenu.hidden = true;
    logMenu.hidden = true;
    deviceMenu.hidden = true;
    treeMenu.hidden = true;
    menuOpener = null;
    devicesAddButton.setAttribute('aria-expanded', 'false');
  };

  // above が真なら、(x, y) の上に出す（状態の行の印のように、窓の下にあるものから開くメニュー）
  const showMenu = (menu, x, y, above = false, opener = null) => {
    hideMenus();
    menuOpener = opener;
    menu.hidden = false;
    const left = Math.max(0, Math.min(x, window.innerWidth - menu.offsetWidth));
    const top = Math.max(0, Math.min(above ? y - menu.offsetHeight : y, window.innerHeight - menu.offsetHeight));
    menu.style.left = `${left}px`;
    menu.style.top = `${top}px`;
    const first = Array.from(menu.querySelectorAll('.cp-menu-item')).find(item => !item.disabled && !item.hidden);   // 隠れた項目（記録中の「再開」など）には入れない
    if (first !== undefined) first.focus();   // 押せる項目が1つも無いメニューもある
  };

  // ダイアログを開くとき（全部のダイアログに同じに当てる。REQ-94 件20・Windows の報告 W4）：右クリックのメニューを閉じ、前に開いたときのスクロールの位置を頭へ戻す
  for (const dialog of document.querySelectorAll('dialog')) {
    const showModal = dialog.showModal.bind(dialog);
    dialog.showModal = () => {
      hideMenus();
      showModal();
      for (const body of dialog.querySelectorAll('.pilot-dialog-body')) body.scrollTop = 0;
    };
  }
  const anyDialogOpen = () => Array.from(document.querySelectorAll('dialog')).some(dialog => dialog.open);

  const openTabMenu = (tab, x, y) => {
    if (tab !== current) return;
    render();   // 項目を押せるかは、描き直しで決まる（今までのボタンと同じ条件）
    showMenu(tabMenu, x, y);
  };

  for (const menu of [tabMenu, folderMenu, logMenu, deviceMenu, treeMenu]) menu.addEventListener('click', hideMenus);   // 項目の処理のあとで閉じる
  document.addEventListener('pointerdown', event => {
    if (!(event.target instanceof Element) || (event.target.closest('.cp-menu') === null && event.target.closest('#devices-add') === null)) hideMenus();   // ［＋］を押して閉じるときは、押した（click）側で閉じる
  }, true);
  document.addEventListener('contextmenu', event => {
    if (!(event.target instanceof Element) || event.target.closest('.cp-menu') === null) hideMenus();
  }, true);   // 別の所を右クリックしたら、開いているメニューは閉じる（タブ・フォルダの右クリックは、そのあと開き直す）
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    const opener = menuOpener;
    const wasOpen = Array.from(document.querySelectorAll('.cp-menu')).some(menu => !menu.hidden);
    hideMenus();
    if (opener !== null && wasOpen) opener.focus();   // ［＋］から開いたメニューを Esc で閉じたら、［＋］へフォーカスを戻す（REQ-95）
  });
  // メニューの中は ↑↓・Home・End で項目を移れる（REQ-95。全部のメニューに効く。最後の次は最初へ、最初の前は最後へ）
  for (const menu of [tabMenu, folderMenu, logMenu, deviceMenu, treeMenu]) {
    menu.addEventListener('keydown', event => {
      if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
      const items = Array.from(menu.querySelectorAll('.cp-menu-item')).filter(item => !item.disabled && !item.hidden);
      if (items.length === 0) return;
      event.preventDefault();
      const index = items.indexOf(event.target);
      const next = event.key === 'Home' ? 0
        : event.key === 'End' ? items.length - 1
          : event.key === 'ArrowDown' ? (index + 1) % items.length
            : (index <= 0 ? items.length - 1 : index - 1);
      items[next].focus();
    });
  }
  window.addEventListener('blur', hideMenus);
  // 機器一覧の［?］のツールチップ（REQ-85 件13）：マウスを載せたとき・キーボードで［?］に移ったときに出る（CSS）。Esc で消し、マウスが離れる・フォーカスが外れると、次に出せる状態へ戻す
  const helpBox = document.querySelector('.cp-help');
  if (helpBox !== null) {
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape') helpBox.classList.add('cp-help--dismissed');
    });
    const rearmHelp = () => helpBox.classList.remove('cp-help--dismissed');
    helpBox.addEventListener('mouseenter', rearmHelp);
    helpBox.addEventListener('focusin', rearmHelp);
  }
  $('tab-menu-commands').addEventListener('click', () => openCommands(current));

  // ---------------------------------------------------------------- 端末ログの一時停止・再開・切り替え（REQ-31）
  // 状態の行の印を押すとメニュー：記録中・書けないときは「一時停止」。一時停止中は「再開」「ログのファイルを切り替える」「ログのフォルダを開く」。
  // 記録中は、切り替えを出さない（Python も断る）。処理は Python がする（画面は頼んで、返ってきた状態を描くだけ）
  const logSwitchDialog = $('log-switch-dialog');
  let logSwitchTab = null;

  const openLogMenu = () => {
    const tab = current;
    if (tab === null || !tab.connected || LOG_STATE_TEXT[tab.logState] === undefined) return;
    const paused = tab.logState === 'paused';
    $('log-menu-pause').hidden = paused;
    $('log-menu-rename').hidden = paused;   // 記録中：止めて、名前を変えて、続ける（1つの操作に見せる）
    $('log-menu-resume').hidden = !paused;
    $('log-menu-switch').hidden = !paused;
    $('log-menu-folder').hidden = false;
    const rect = logStateButton.getBoundingClientRect();
    showMenu(logMenu, rect.left, rect.bottom, false);   // タブの列にあるので、下に開く
  };
  logStateButton.addEventListener('click', openLogMenu);

  const logCall = async (tab, call, failMessage) => {
    const result = await callApi(call, failMessage);
    if (!result.ok) {
      showBand(tab, 'error', [result.message], result.code);
      return null;
    }
    applyLogView(tab, result.log);
    return result;
  };
  $('log-menu-pause').addEventListener('click', () => {
    const tab = current;
    if (tab !== null && tab.connected) logCall(tab, () => api().log_pause(tab.gen), '端末ログを止められませんでした');
  });
  $('log-menu-resume').addEventListener('click', () => {
    const tab = current;
    if (tab !== null && tab.connected) logCall(tab, () => api().log_resume(tab.gen), '端末ログを再開できませんでした');
  });
  $('log-menu-view').addEventListener('click', async () => {   // 「ログを表示」（REQ-85 件18）：いま書いているログのファイルを、OS の既定のアプリで開く
    const tab = current;
    if (tab === null || !tab.connected) return;
    const result = await callApi(() => api().open_log_file(tab.gen), 'ログファイルを開けませんでした');
    if (!result.ok) showBand(tab, 'error', [result.message], result.code);
  });
  $('log-menu-folder').addEventListener('click', async () => {
    const tab = current;
    if (tab === null || !tab.connected) return;
    const result = await callApi(() => api().open_log_folder(tab.gen), 'ログフォルダを開けませんでした');
    if (!result.ok) showBand(tab, 'error', [result.message], result.code);
  });

  const logSwitchSay = (text, isError = true) => sayTo('log-switch-message', text, isError);
  // 名前を変えるために自分で止めたログ { tab, gen }：切り替えをやめた・切り替えられなかったら、再開する（止めたままにしない）。
  // 人が先に止めていたログは、やめても止めたまま
  let logSwitchResume = null;
  const resumeLogIfOurs = held => {
    if (held === null) return;
    const { tab, gen } = held;
    if (tab.closed || !tab.connected || tab.gen !== gen || tab.logState !== 'paused') return;
    logCall(tab, () => api().log_resume(gen), '端末ログを再開できませんでした');
  };
  const closeLogSwitch = () => {
    if (logSwitchDialog.open) logSwitchDialog.close();
    logSwitchTab = null;
    const held = logSwitchResume;
    logSwitchResume = null;
    resumeLogIfOurs(held);   // 切り替えずに閉じた（キャンセル・Esc・タブが切れた）
  };
  // タブの列のファイル名を押すと、その場で名前を変えられる（記録中なら止めて、新しい名前のファイルへ切り替えて続ける。2026-11-20）
  const renameLog = async (tab, name) => {
    let held = null;
    if (tab.logState !== 'paused') {
      const gen = tab.gen;
      const paused = await logCall(tab, () => api().log_pause(tab.gen), '端末ログを止められませんでした');
      if (paused === null) return false;
      held = { tab, gen };
    }
    const result = await callApi(() => api().log_switch(tab.gen, name, ''), 'ログファイル名を変更できませんでした');
    if (!result.ok) {
      showBand(tab, 'error', [result.message], result.code);
      resumeLogIfOurs(held);   // 自分で止めた分は、再開して元のファイルに書き続ける
      return false;
    }
    applyLogView(tab, result.log);
    return true;
  };
  // 入力欄から離れた・Esc：今の名前に戻す（変えるのは Enter か、名前を変えて離れたとき）
  const closeLogChipInput = () => {
    const tab = current;
    if (tab !== null && tab.logRawName) $('log-chip-input').value = tab.logRawName.replace(/\.log$/, '');
    $('log-chip-input').blur();
  };
  $('log-chip-input').addEventListener('focus', () => $('log-chip-input').select());
  let logChipBusy = false;
  const commitLogChip = async () => {
    const tab = current;
    const name = $('log-chip-input').value.trim();
    if (logChipBusy || tab === null || !tab.connected) {
      closeLogChipInput();
      return;
    }
    if (!name || name === (tab.logRawName || '').replace(/\.log$/, '')) {
      closeLogChipInput();
      return;
    }
    logChipBusy = true;
    try {
      if (await renameLog(tab, name)) closeLogChipInput();
    } finally {
      logChipBusy = false;
    }
  };
  $('log-chip-input').addEventListener('keydown', event => {
    if (event.key === 'Enter') {
      event.preventDefault();
      commitLogChip();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      closeLogChipInput();
    }
  });
  $('log-chip-input').addEventListener('blur', () => commitLogChip());

  $('log-menu-rename').addEventListener('click', async () => {
    const tab = current;
    if (tab === null || !tab.connected) return;
    let held = null;
    if (tab.logState !== 'paused') {
      const gen = tab.gen;
      const paused = await logCall(tab, () => api().log_pause(tab.gen), '端末ログを止められませんでした');
      if (paused === null) return;
      held = { tab, gen };
    }
    // 止めている間だけ切り替えられる（REQ-31）。切り替えると再開する。窓を開けなかったとき・やめたときは、自分で止めた分を再開する
    if (!(await openLogSwitch(tab, held))) resumeLogIfOurs(held);
  });
  // 切り替えの窓を開く。開けたら true。held は、名前を変えるために自分で止めたログ（やめたら再開する。人が止めていたなら null）
  const openLogSwitch = async (tab, held = null) => {
    if (tab === null || !tab.connected || tab.logState !== 'paused') return false;
    const defaults = await callApi(() => api().log_switch_defaults(tab.gen), 'ログ切り替えの初期値を読み込めませんでした');
    if (!defaults.ok) {
      showBand(tab, 'error', [defaults.message], defaults.code);
      return false;
    }
    if (!tab.connected) return false;   // 答えを待つ間に切れた
    if (logSwitchTab !== null && logSwitchTab !== tab) closeLogSwitch();   // 別のタブの切り替えの窓が開いていた：そちらはやめる
    if (logSwitchTab !== tab) logSwitchResume = null;
    logSwitchTab = tab;
    if (held !== null) logSwitchResume = held;   // 同じタブで開き直したときは、前に自分で止めた印を残す
    $('log-switch-name').value = defaults.name;
    $('log-switch-dir').value = defaults.directory;
    logSwitchSay('');
    if (!logSwitchDialog.open) logSwitchDialog.showModal();
    $('log-switch-name').focus();
    return true;
  };
  $('log-menu-switch').addEventListener('click', () => openLogSwitch(current));
  $('log-switch-choose').addEventListener('click', async () => {
    const tab = logSwitchTab;
    if (tab === null) return;
    const result = await callApi(() => api().log_choose_folder(tab.gen), 'フォルダ選択ダイアログを開けませんでした');
    if (!result.ok) {
      logSwitchSay(result.message);
      return;
    }
    if (typeof result.directory === 'string' && result.directory) $('log-switch-dir').value = result.directory;
  });
  $('log-switch-ok').addEventListener('click', guarded('log-switch', async () => {   // 二度押しで2回切り替えない
    const tab = logSwitchTab;
    if (tab === null) return;
    logSwitchSay('');
    const result = await callApi(() => api().log_switch(tab.gen, $('log-switch-name').value, $('log-switch-dir').value),
      'ログファイルを切り替えられませんでした');
    if (!result.ok) {
      logSwitchSay(result.message);   // 窓は開いたまま。止めたまま・古いファイルもそのまま
      return;
    }
    if (logSwitchTab === tab) {
      logSwitchResume = null;   // 切り替えると Python が再開する（ここでは再開を頼まない）
      closeLogSwitch();
    }
    applyLogView(tab, result.log);
  }));
  $('log-switch-cancel').addEventListener('click', closeLogSwitch);
  logSwitchDialog.addEventListener('cancel', event => {
    event.preventDefault();
    closeLogSwitch();
  });

  // ---------------------------------------------------------------- 機器一覧

  const deviceTree = $('device-tree');
  const devicesError = $('devices-error');
  let selectedDevice = null;       // 選んでいる機器の名前（最後に選んだもの。編集・複製・削除の対象）
  const selectedDevices = new Set();   // まとめて選んでいる機器（Shift・Ctrl・⌘ を押しながら。まとめて接続する）
  let lastClickedDevice = null;    // Shift で範囲を選ぶときの起点
  let selectedFolder = null;       // 選んでいるフォルダのパス（東京/本社 の形。「フォルダの設定」の対象）
  let devicesRequest = 0;          // 読み直しの番号（遅れて届いた古い結果を捨てる）
  const folderCommandCounts = new Map();   // フォルダのパス → 登録コマンドの件数（フォルダを消す確認に出す）
  // 「シリアル」フォルダ（REQ-80。ADR-0041）：接続欄から直接つないだシリアルの決まりの置き場所。名前の変更・削除・移動はできない（Python の SERIAL_FOLDER_NAME と同じ名前。
  // 下の階の同じ名前のフォルダは普通のフォルダなので、いちばん上の階のパス＝名前そのものだけが当たる）
  const SERIAL_FOLDER_NAME = 'シリアル';
  const isSerialFolder = path => path === SERIAL_FOLDER_NAME;

  // 選んでいる機器のうち、今の一覧で見えないもの（絞り込みで外れている・閉じたフォルダの中）があれば、接続しない（Windows の報告 W1）。
  // 選択そのものは残すので、絞り込みを消す・フォルダを開くと、また接続できる。消えた機器は、読み直したときに選択から外す
  const chosenDevices = () => (selectedDevices.size > 0 ? Array.from(selectedDevices) : (selectedDevice !== null ? [selectedDevice] : []));
  const deviceShown = button => {
    for (let node = button.parentNode; node && node !== deviceTree; node = node.parentNode) {
      if (node.tagName === 'DETAILS' && !node.open) return false;
    }
    return true;
  };
  const hiddenChosen = names => {
    if (names.length === 0) return [];
    const shown = new Set(deviceButtons().filter(deviceShown).map(button => button.dataset.name));
    return names.filter(name => !shown.has(name));
  };
  const hiddenReason = (names, hidden) => {
    const how = '絞り込みを消すか、フォルダを開くと接続できます';
    return names.length === 1 ? `選んだ機器「${names[0]}」が一覧に表示されていません。${how}`
      : `選んだ ${names.length} 台のうち ${hidden.length} 台（${hidden.join('・')}）が一覧に表示されていません。${how}`;
  };
  const forgetMissingDevices = () => {   // 絞り込んでいない一覧に無い機器は、もう無い
    const names = new Set(deviceButtons().map(button => button.dataset.name));
    for (const name of Array.from(selectedDevices)) if (!names.has(name)) selectedDevices.delete(name);
    if (selectedDevice !== null && !names.has(selectedDevice)) selectedDevice = selectedDevices.values().next().value ?? null;
    if (lastClickedDevice !== null && !names.has(lastClickedDevice)) lastClickedDevice = null;
  };
  const closedFolders = new Set();   // 閉じているフォルダのパス（読み直しても閉じたまま。絞り込んでいる間は、当たった機器が見えるように全部開く）
  let treeFiltered = false;

  // 機器一覧の編集のボタン（機器・フォルダを選んでいるときだけ押せる。REQ-28）
  const updateEditButtons = () => {
    for (const id of ['device-edit', 'device-duplicate', 'device-remove']) $(id).disabled = selectedDevice === null;
    for (const id of ['folder-rename', 'folder-remove']) $(id).disabled = selectedFolder === null || isSerialFolder(selectedFolder);
  };

  // 機器一覧をキーボードでも操作する（鉄則 18）：↑↓ 移動・Shift+↑↓ 範囲・Space 選ぶ/外す・Enter 接続・F2 編集・Delete 削除・
  // Shift+F10 かメニューキーで右クリックのメニュー
  const deviceButtons = () => Array.from(deviceTree.querySelectorAll('.cp-device'));
  const focusDevice = (button, extend) => {
    if (!button) return;
    button.focus();
    const name = button.dataset.name;
    const all = deviceButtons().map(el => el.dataset.name);
    if (extend && lastClickedDevice !== null && all.includes(lastClickedDevice)) {   // 起点が一覧に無い（読み直して消えた）ときは、範囲にしない（クリックと同じ）
      const [from, to] = [all.indexOf(lastClickedDevice), all.indexOf(name)].sort((x, y) => x - y);
      selectedDevices.clear();
      for (const each of all.slice(from, to + 1)) selectedDevices.add(each);
    } else {
      selectedDevices.clear();
      selectedDevices.add(name);
      lastClickedDevice = name;
    }
    selectedDevice = name;
    markSelectedDevices();
    updateEditButtons();
    render();
  };
  deviceTree.addEventListener('keydown', event => {
    const button = event.target instanceof Element ? event.target.closest('.cp-device') : null;
    if (button === null) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const list = deviceButtons().filter(deviceShown);   // 移るのは見えている機器だけ（閉じたフォルダの中の機器へは移らない）
      const index = list.indexOf(button);
      if (index < 0) return;
      focusDevice(list[index + (event.key === 'ArrowDown' ? 1 : -1)], event.shiftKey);
    } else if (event.key === ' ') {
      event.preventDefault();
      const name = button.dataset.name;
      if (selectedDevices.has(name) && selectedDevices.size > 1) selectedDevices.delete(name);
      else selectedDevices.add(name);
      lastClickedDevice = name;
      selectedDevice = name;
      markSelectedDevices();
      updateEditButtons();
      render();
    } else if (event.key === 'Enter') {
      event.preventDefault();
      if (!selectedDevices.has(button.dataset.name)) focusDevice(button, false);
      connectSelected();
    } else if (event.key === 'F2') {
      event.preventDefault();
      focusDevice(button, false);
      $('device-edit').click();
    } else if (event.key === 'Delete' || (event.key === 'Backspace' && (event.metaKey || event.ctrlKey))) {
      event.preventDefault();
      focusDevice(button, false);
      $('device-remove').click();
    } else if (event.key === 'ContextMenu' || (event.key === 'F10' && event.shiftKey)) {
      event.preventDefault();
      const rect = button.getBoundingClientRect();
      button.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, clientX: rect.left + 20, clientY: rect.bottom }));
    }
  });

  const markSelectedDevices = () => {
    for (const other of deviceTree.querySelectorAll('.cp-device')) {
      other.setAttribute('aria-selected', selectedDevices.has(other.dataset.name) ? 'true' : 'false');
    }
  };
  let deviceMenuFolder = null;   // 機器のメニューを開いた機器のフォルダ（「機器を追加」の初めのフォルダ）
  // 選んでいる機器を、まとめて接続する（1台ずつ新しいタブで。今のタブが空ならそこを使う）
  const connectSelected = () => {
    const names = chosenDevices();
    if (hiddenChosen(names).length > 0) {   // 見えない機器には接続しない（ボタンの見た目だけに頼らない）
      render();
      return;
    }
    for (const name of names) connectDevice(name);
    if (names.length > 1 && current !== null) {   // 押した結果をすぐ返す（鉄則 22）。進み具合は各タブの題と状態の行に出る
      showBand(current, 'info', [`${names.length} 台への接続を開始しました（${names.join('・')}）。機器ごとにタブを開きます`]);
    }
  };

  const connectDevice = name => {
    if (!canConnect || typeof name !== 'string') return;
    const tab = tabForNewConnection();
    // 機器の設定（方式・ホスト・ポート・文字コード・改行など）は、Python が devices.json を読み直して決める
    connectTab(tab, { device_name: name }, null);
  };

  // ---- ドラッグで整理（REQ-30）：機器を別のフォルダへ、フォルダを別のフォルダの中（何も無い所は最上位）へ落とす。
  // 落としたあとは、機器の移動・フォルダの移動と同じ確認の窓（移す前に、効く設定の前と後を見せる）を通り、「移す」を押したときだけ書く
  const DRAG_TYPE = 'application/x-commandpilot-drag';   // text/plain にはしない（端末の入力欄に文字として落ちないように）
  let dragItem = null;                      // ドラッグ中のもの { type: 'device', name } か { type: 'folder', path }
  const deviceFolders = new Map();          // 機器の名前 → 今いるフォルダのパス（今のフォルダへの移動は何もしない）
  const parentOf = path => path.split('/').slice(0, -1).join('/');

  // 落とせるか。target はフォルダのパス（空は最上位）。フォルダは、自分自身・自分の下・今の親へは落とせない（画面でも落とせないようにする。Python も断る）
  const canDrop = target => {
    if (dragItem === null) return false;
    if (dragItem.type === 'device') return target !== '' && deviceFolders.get(dragItem.name) !== target;
    return target !== parentOf(dragItem.path) && target !== dragItem.path && !target.startsWith(`${dragItem.path}/`);
  };

  const clearDropMarks = () => {
    for (const el of deviceTree.querySelectorAll('.cp-folder--drop')) el.classList.remove('cp-folder--drop');
    deviceTree.classList.remove('cp-device-tree--drop');
  };

  const startDrag = (event, item, element) => {
    dragItem = item;
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData(DRAG_TYPE, item.type);
    element.classList.add('cp-dragging');
  };
  const endDrag = element => {
    dragItem = null;
    element.classList.remove('cp-dragging');
    clearDropMarks();
  };

  const makeFolder = (folder, prefix = '') => {
    const path = prefix ? `${prefix}/${folder.name}` : folder.name;
    const details = document.createElement('details');
    details.className = 'cp-folder';
    details.open = treeFiltered || !closedFolders.has(path);
    let openShown = details.open;   // 最後に知っている開け閉め。作ったときに開いた知らせ（プログラムで開いた分）では描き直さない
    details.addEventListener('toggle', () => {
      if (!deviceTree.contains(details)) return;   // 作り直す前の一覧の知らせ
      if (details.open === openShown) return;   // 読み直すたびに、開いているフォルダの数だけ全体を描き直さない
      openShown = details.open;
      if (!treeFiltered) {
        if (details.open) closedFolders.delete(path);
        else closedFolders.add(path);
      }
      render();   // 選んだ機器が見えるかで、接続のボタンが変わる
    });
    const summary = document.createElement('summary');
    summary.className = 'cp-folder-row';
    summary.dataset.path = path;
    summary.setAttribute('aria-selected', path === selectedFolder ? 'true' : 'false');
    summary.textContent = folder.name;
    const selectFolder = () => {   // 選んだフォルダを「フォルダの設定」の対象にする
      selectedFolder = path;
      for (const other of deviceTree.querySelectorAll('.cp-folder-row')) {
        other.setAttribute('aria-selected', other.dataset.path === selectedFolder ? 'true' : 'false');
      }
      $('folder-settings-open').disabled = false;
      updateEditButtons();
    };
    summary.addEventListener('click', selectFolder);   // 開閉はそのまま
    summary.addEventListener('contextmenu', event => {   // フォルダの右クリック：「この中に機器を足す」「フォルダを足す」
      event.preventDefault();
      selectFolder();
      folderMenuPath = path;
      for (const id of ['folder-menu-rename', 'folder-menu-remove']) $(id).hidden = isSerialFolder(path);   // 「シリアル」フォルダは名前の変更・削除を出さない（REQ-80）
      showMenu(folderMenu, event.clientX, event.clientY);
    });
    summary.draggable = !isSerialFolder(path);   // 「シリアル」フォルダは引っぱって動かせない（REQ-80）
    summary.addEventListener('dragstart', event => {
      if (isSerialFolder(path)) {
        event.preventDefault();
        return;
      }
      startDrag(event, { type: 'folder', path }, summary);
    });
    summary.addEventListener('dragend', () => endDrag(summary));
    // このフォルダの枠（子の中を含む）が落とす先。いちばん内側のフォルダが受ける（stopPropagation）
    details.addEventListener('dragover', event => {
      event.stopPropagation();
      if (!canDrop(path)) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      clearDropMarks();
      details.classList.add('cp-folder--drop');
    });
    details.addEventListener('drop', event => {
      event.stopPropagation();
      if (!canDrop(path)) return;
      event.preventDefault();
      const item = dragItem;
      endDrag(summary);
      dropOn(item, path);
    });
    details.appendChild(summary);
    const body = document.createElement('div');
    body.className = 'cp-folder-children';
    for (const device of folder.devices) {
      const item = document.createElement('button');
      item.type = 'button';
      item.className = 'cp-device';
      item.setAttribute('role', 'treeitem');
      item.setAttribute('aria-selected', device.name === selectedDevice ? 'true' : 'false');
      item.dataset.name = device.name;
      deviceFolders.set(device.name, path);
      item.draggable = true;
      item.addEventListener('dragstart', event => startDrag(event, { type: 'device', name: device.name }, item));
      item.addEventListener('dragend', () => endDrag(item));
      const name = document.createElement('span');
      name.textContent = device.name;
      const detail = document.createElement('span');
      detail.className = 'cp-device-kind';
      detail.textContent = `  ${device.kind}・${device.host}`;
      item.append(name, detail);
      if (selectedDevices.has(device.name)) item.setAttribute('aria-selected', 'true');
      item.addEventListener('click', event => {
        const all = Array.from(deviceTree.querySelectorAll('.cp-device')).map(el => el.dataset.name);
        if (event.shiftKey && lastClickedDevice !== null && all.includes(lastClickedDevice)) {
          const [from, to] = [all.indexOf(lastClickedDevice), all.indexOf(device.name)].sort((a, b) => a - b);
          if (!(event.metaKey || event.ctrlKey)) selectedDevices.clear();
          for (const name of all.slice(from, to + 1)) selectedDevices.add(name);
        } else if (event.metaKey || event.ctrlKey) {
          if (selectedDevices.has(device.name)) selectedDevices.delete(device.name);
          else selectedDevices.add(device.name);
          lastClickedDevice = device.name;
        } else {
          selectedDevices.clear();
          selectedDevices.add(device.name);
          lastClickedDevice = device.name;
        }
        selectedDevice = selectedDevices.has(device.name) ? device.name : (selectedDevices.values().next().value ?? null);
        markSelectedDevices();
        updateEditButtons();
        render();
      });
      item.addEventListener('dblclick', () => connectDevice(device.name));
      item.addEventListener('contextmenu', event => {   // 機器の右クリック：接続・編集・複製・削除・機器を追加
        event.preventDefault();
        event.stopPropagation();
        if (!selectedDevices.has(device.name)) {
          selectedDevices.clear();
          selectedDevices.add(device.name);
          lastClickedDevice = device.name;
        }
        selectedDevice = device.name;
        markSelectedDevices();
        updateEditButtons();
        const single = selectedDevices.size === 1;
        const hidden = hiddenChosen(chosenDevices());
        $('device-menu-connect').textContent = single ? '接続' : `一括接続（${selectedDevices.size} 台）`;
        $('device-menu-connect').disabled = !canConnect || hidden.length > 0;
        $('device-menu-connect').title = hidden.length > 0 ? hiddenReason(chosenDevices(), hidden) : '';
        for (const id of ['device-menu-edit', 'device-menu-duplicate', 'device-menu-remove']) $(id).disabled = !single;
        deviceMenuFolder = path;
        showMenu(deviceMenu, event.clientX, event.clientY);
      });
      body.appendChild(item);
    }
    for (const child of folder.children) body.appendChild(makeFolder(child, path));
    details.appendChild(body);
    return details;
  };

  const loadDevices = async () => {
    devicesRequest += 1;
    const mine = devicesRequest;
    let result;
    try {
      result = await api().device_tree($('device-filter').value);
    } catch (error) {
      result = { ok: false, message: '機器一覧を読めませんでした' };
    }
    if (mine !== devicesRequest) return;
    if (!result.ok) {
      devicesError.hidden = false;
      devicesError.textContent = result.message;
      deviceTree.replaceChildren();
      render();
      return;
    }
    devicesError.hidden = true;
    devicesError.textContent = '';
    treeFiltered = $('device-filter').value.trim() !== '';
    folderCommandCounts.clear();
    deviceFolders.clear();
    const collectCounts = folders => {
      for (const folder of folders) {
        folderCommandCounts.set(folder.path, folder.command_count);
        collectCounts(folder.children);
      }
    };
    collectCounts(result.folders);
    if (result.folders.length === 0) {   // 空のときは、なぜ空かと、次に押すボタンを出す（鉄則 20）
      const filter = $('device-filter').value.trim();
      const empty = document.createElement('p');
      empty.className = 'cp-prompt-line';
      empty.textContent = filter ? `「${filter}」に一致する機器はありません。` : '機器が登録されていません。右クリックまたは下のボタンから追加してください。';
      const next = document.createElement('button');
      next.type = 'button';
      next.className = 'pilot-button pilot-button--secondary';
      next.textContent = filter ? '絞り込みを消す' : '機器を追加';
      next.addEventListener('click', () => {
        if (filter) {
          $('device-filter').value = '';
          loadDevices();
        } else {
          openDeviceDialog('', undefined);
        }
      });
      const buttons = aiEl('div', 'cp-ai-buttons cp-tree-guide');   // ボタンの間を空け、狭ければ折り返す（REQ-94 件17）
      buttons.append(next);
      const children = [empty, buttons];
      if (!filter) {   // 何も無いとき（絞り込みのせいではないとき）：機器一覧を取り込む入口（REQ-78）
        const importButton = document.createElement('button');
        importButton.type = 'button';
        importButton.className = 'pilot-button pilot-button--secondary';
        importButton.textContent = '機器一覧を取り込む…';
        importButton.addEventListener('click', () => openImport(''));
        buttons.append(importButton);
      }
      deviceTree.replaceChildren(...children);
      if (!treeFiltered) forgetMissingDevices();
      updateEditButtons();
      render();
      return;
    }
    // 初めての起動（REQ-80）：「シリアル」フォルダだけで機器が無いときは、空のときと同じ案内（機器を追加・取り込む）も、フォルダの上に出す
    const onlyEmptySerial = result.folders.length === 1 && isSerialFolder(result.folders[0].path) && result.folders[0].devices.length === 0
      && result.folders[0].children.length === 0 && $('device-filter').value.trim() === '';
    const guide = [];
    if (onlyEmptySerial) {
      const empty = document.createElement('p');
      empty.className = 'cp-prompt-line';
      empty.textContent = '機器が登録されていません。右クリックまたは下のボタンから追加してください。';
      const add = document.createElement('button');
      add.type = 'button';
      add.className = 'pilot-button pilot-button--secondary';
      add.textContent = '機器を追加';
      add.addEventListener('click', () => openDeviceDialog('', undefined));
      const importButton = document.createElement('button');
      importButton.type = 'button';
      importButton.className = 'pilot-button pilot-button--secondary';
      importButton.textContent = '機器一覧を取り込む…';
      importButton.addEventListener('click', () => openImport(''));
      const buttons = aiEl('div', 'cp-ai-buttons cp-tree-guide');
      buttons.append(add, importButton);
      guide.push(empty, buttons);
    }
    deviceTree.replaceChildren(...guide, ...result.folders.map(folder => makeFolder(folder)));
    $('folder-settings-open').disabled = selectedFolder === null;
    if (!treeFiltered) forgetMissingDevices();
    updateEditButtons();
    render();
  };

  $('device-filter').addEventListener('input', () => loadDevices());
  // 機器一覧は、窓に戻ってきたとき（窓が前に来たとき）に自動で読み直す（CLI やエディタで devices.json を直してから戻った場合。読み直しのボタンは出さない）
  if (typeof window.addEventListener === 'function') {
    window.addEventListener('focus', () => {
      if (!$('devices-pane').hidden && dragItem === null) loadDevices();
    });
  }
  $('device-connect').addEventListener('click', () => connectSelected());
  const toggleDevicesPane = () => {   // 狭くて自動でたたんだときも、利用者が開け直せる（REQ-94 W10）
    if (devicesPane.hidden) {
      devicesWanted = true;
      devicesForced = true;
    } else {
      devicesWanted = false;
      devicesForced = false;
    }
    applyPanes();
  };
  $('devices-toggle').addEventListener('click', toggleDevicesPane);
  $('devices-open').addEventListener('click', toggleDevicesPane);

  // 何も無い所（木の余白）へ落としたフォルダは、最上位へ移す（機器は最上位へは置けない）
  deviceTree.addEventListener('dragover', event => {
    if (!canDrop('')) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    clearDropMarks();
    deviceTree.classList.add('cp-device-tree--drop');
  });
  deviceTree.addEventListener('dragleave', event => {
    if (!(event.relatedTarget instanceof Node) || !deviceTree.contains(event.relatedTarget)) clearDropMarks();
  });
  deviceTree.addEventListener('drop', event => {
    if (!canDrop('')) return;
    event.preventDefault();
    const item = dragItem;
    dragItem = null;
    clearDropMarks();
    dropOn(item, '');
  });

  // ---- 機器一覧の幅（REQ-30）：境目をドラッグか矢印キーで変える。離したとき（キーは少し待って）設定に覚え、次の起動でも同じ幅で開く。
  // 覚えた幅が窓より広いときは、窓に収まる幅に縮めて見せる（設定の値は直さない）。値は 0（既定）か 160〜2000 のピクセル
  const devicesPane = $('devices-pane');
  const splitter = $('devices-splitter');
  let paneWidth = 0;             // 覚えている幅（0 は既定）
  let paneLimits = { min: 160, max: 2000 };
  let paneSaveTimer = null;

  // 機器一覧｜端末｜AI の欄の幅を決める（REQ-94 件10・W10）。窓の大きさ・欄の開け閉め・境目のドラッグのたびに、ここ1か所で計算し直す。
  //  ・端末に幅を残す。足りなければ、先に機器一覧、次に AI の欄を縮める（どちらも、読める最小の幅まで）
  //  ・両方を最小にしても端末が読めない幅なら、機器一覧を自動でたたむ（forced：利用者が開け直したときは、たたまない）
  //  ・縮める・たたむのは表示だけ。利用者が選んだ幅は覚えておき、窓を広げたら戻す（設定にも保存しない）
  const TERMINAL_MIN = 240;        // 端末の最小の幅
  const TERMINAL_READABLE = 400;   // 両方の欄を開いているときに、端末へ残す幅
  const paneLayout = ({ total, devices, ai, devicesOpen, aiOpened, forced, devicesMin }) => {
    const tight = devicesOpen && aiOpened && total < devicesMin + AI_MIN_WIDTH + TERMINAL_READABLE;
    const showDevices = devicesOpen && (!tight || forced);
    const terminal = showDevices && aiOpened && !tight ? TERMINAL_READABLE : TERMINAL_MIN;
    const devicesMax = Math.max(devicesMin, total - terminal - (aiOpened ? ai : 0));
    const devicesWidth = showDevices ? Math.min(devices, devicesMax) : 0;
    const aiMax = Math.max(AI_MIN_WIDTH, total - terminal - devicesWidth);
    return { tight, showDevices, terminal, devicesMax, devicesWidth, aiMax, aiWidth: aiOpened ? Math.min(ai, aiMax) : 0 };
  };
  let devicesWanted = true;    // 利用者が機器一覧を開いているか（自動でたたんでいる間も true のまま）
  let devicesForced = false;   // 狭いときに、利用者が開け直した
  let wideMode = false;        // 端末を広く表示している間（REQ-95）。上の帯と機器一覧を隠す。設定には保存しない（起動したときはいつもふつうの表示）
  let paneDefault = 256;       // 既定の幅（CSS の 16em。描いた実際の幅で覚え直す）
  const layoutNow = (devices, ai) => {
    const width = id => (aiOpen || id !== 'ai-splitter' ? $(id).offsetWidth || 0 : 0);
    const total = $('workspace').clientWidth - width('devices-splitter') - width('ai-splitter') - (aiOpen ? 0 : aiEdge.offsetWidth || 0);
    return paneLayout({ total, devices: devices || paneDefault, ai, devicesOpen: devicesWanted && !wideMode, aiOpened: aiOpen, forced: devicesForced, devicesMin: paneLimits.min });
  };
  const applyPanes = () => {
    if ($('workspace').clientWidth <= 0) return;   // まだ描かれていない
    if (devicesPane.style.width === '' && !devicesPane.hidden) paneDefault = Math.round(devicesPane.getBoundingClientRect().width) || paneDefault;
    const layout = layoutNow(paneWidth, aiWidth);
    if (!layout.tight && !wideMode) devicesForced = false;   // 広くなったら、次に狭くなったときはまた自動でたたむ（広く表示している間は、利用者の開け直しを忘れない。戻したあとも、窓の幅による自動のたたみ方を変えないため）
    const opened = layout.showDevices && devicesPane.hidden;
    devicesPane.hidden = !layout.showDevices;
    splitter.hidden = !layout.showDevices;
    $('devices-open').hidden = layout.showDevices || wideMode;   // 閉じている間だけ、タブの列に「機器一覧を開く」を出す（広く表示している間は出さない）
    $('devices-toggle').setAttribute('aria-expanded', layout.showDevices ? 'true' : 'false');
    if (layout.showDevices) {
      devicesPane.style.width = paneWidth === 0 && layout.devicesWidth === paneDefault ? '' : `${layout.devicesWidth}px`;
      splitter.setAttribute('aria-valuenow', String(layout.devicesWidth));
    }
    if (aiOpen) {
      aiPane.style.width = `${layout.aiWidth}px`;
      aiSplitter.setAttribute('aria-valuenow', String(layout.aiWidth));
    }
    if (opened) loadDevices();   // 閉じていた間の変更を読み直す
    requestAnimationFrame(() => {
      if (current !== null) fit(current);
    });
  };
  const applyPaneWidth = (width, limits) => {
    if (limits) paneLimits = { min: limits.min, max: limits.max };
    paneWidth = Number.isInteger(width) ? width : 0;
    applyPanes();
  };
  window.addEventListener('resize', () => applyPanes());

  // ---- 端末を広く表示（REQ-95）：上の帯（直接接続の欄・ログフォルダ・認証情報・設定・AI のボタン）と機器一覧を隠す。ウィンドウの大きさは変えない。
  // 残すのは、タブの列・承認・警告・通知の帯・AI の欄（右端の「AI」のつまみと承認待ちの印を含む）。機器一覧を隠すのは applyPanes の1か所（開け閉め・幅・利用者の開け直しは書き換えない）なので、
  // 戻せば、機器一覧の開け閉め・幅・選んでいる機器は前のとおり。Esc では戻さない（端末へ送るキーのため。キーの処理は足さない）。端末の行と桁は、今の仕組み（fit）で合わせ直す。
  const wideToggle = $('wide-toggle');
  const topBar = document.querySelector('header.cp-top');   // 上の帯
  const setWide = on => {
    wideMode = on;
    topBar.hidden = on;
    wideToggle.setAttribute('aria-pressed', on ? 'true' : 'false');
    const label = on ? '元に戻す' : '端末を広く表示';
    wideToggle.setAttribute('title', label);
    applyPanes();
    requestAnimationFrame(() => {   // 上の帯の高さが変わる（幅は applyPanes が合わせる）。まだ描かれていないとき（applyPanes が何もしないとき）も、端末の大きさを合わせ直す
      if (current !== null) fit(current);
    });
  };
  wideToggle.addEventListener('click', () => setWide(!wideMode));

  const savePaneWidth = async width => {
    const result = await callApi(() => api().comfort_extra_save({ devices_pane_width: width }), '機器一覧の表示幅を保存できませんでした');
    if (!result.ok) {
      editSay(result.message, true);
      return;
    }
    paneWidth = result.comfort_extra.devices_pane_width;
  };
  const clampPane = width => Math.max(paneLimits.min, Math.min(paneLimits.max, layoutNow(paneWidth, aiWidth).devicesMax, Math.round(width)));

  splitter.addEventListener('pointerdown', event => {
    if (event.button !== undefined && event.button !== 0) return;
    event.preventDefault();
    splitter.classList.add('cp-splitter--dragging');
    const left = devicesPane.getBoundingClientRect().left;
    let width = null;
    const move = moveEvent => {
      width = clampPane(moveEvent.clientX - left);
      paneWidth = width;
      applyPanes();
    };
    const up = () => {
      document.removeEventListener('pointermove', move);
      document.removeEventListener('pointerup', up);
      document.removeEventListener('pointercancel', up);
      splitter.classList.remove('cp-splitter--dragging');
      requestAnimationFrame(() => {
        if (current !== null) fit(current);
      });
      if (width !== null) savePaneWidth(width);
    };
    document.addEventListener('pointermove', move);
    document.addEventListener('pointerup', up);
    document.addEventListener('pointercancel', up);
  });
  splitter.addEventListener('keydown', event => {
    const step = event.key === 'ArrowLeft' ? -16 : event.key === 'ArrowRight' ? 16 : 0;
    if (step === 0) return;
    event.preventDefault();
    const width = clampPane(layoutNow(paneWidth, aiWidth).devicesWidth + step);
    paneWidth = width;
    applyPanes();
    if (paneSaveTimer !== null) clearTimeout(paneSaveTimer);
    paneSaveTimer = setTimeout(() => {
      paneSaveTimer = null;
      savePaneWidth(width);
    }, 400);
  });

  // ---------------------------------------------------------------- 資格情報の窓（REQ-23）

  // 資格情報は、設定の窓の「資格情報」のタブで直す（2026-11-20 の画面の整理。別の窓にしない）
  const credRows = $('cred-rows');
  let credItems = [];           // 一覧（秘密は来ない）
  let credSelected = null;      // 選んでいる資格情報の名前
  let credRemoveAsk = null;     // 消す確認の { name, token }（1回目の答えで受け取り、2回目の「本当に消す」で返す）
  let credUnknownNote = '';     // 「不明」の説明（一覧の答えで受け取る。REQ-69）

  const credSay = (text, isError = false) => {
    $('cred-message').textContent = text;
    $('cred-message').className = isError ? 'cp-prompt-line cp-cred-message-error' : 'cp-prompt-line';
  };

  // パスワードの欄は、読んだらすぐ空にする（読むのはここ1か所だけ。画面に残さない）
  const takeSecret = id => {
    const input = $(id);
    const value = input.value;
    input.value = '';
    return value;
  };

  const updateCredFields = () => {
    const keyFile = $('cred-auth').value === 'key_file';
    $('cred-keyfile-field').hidden = !keyFile;
    $('cred-secret-label').textContent = keyFile ? '秘密鍵のパスフレーズ（任意）' : 'パスワード';
    $('cred-set-secret').textContent = keyFile ? 'パスフレーズを変更' : 'パスワードを変更';
    // パスワードなし（Enter だけでログインする機器。決定者 2026-12-09）。印を付けたら、パスワードの欄は使わない
    $('cred-no-password-field').hidden = keyFile;
    if (keyFile) $('cred-no-password').checked = false;
    $('cred-secret').disabled = !keyFile && $('cred-no-password').checked;
    if ($('cred-secret').disabled) takeSecret('cred-secret');
    // 登録済みの認証情報は、認証方式を変えられない（前の方式のパスワードが残るため。REQ-94 件7）。変えるときは新しく追加する
    $('cred-auth').disabled = credSelected !== null;
    $('cred-auth-note').hidden = credSelected === null;
  };
  $('cred-auth').addEventListener('change', updateCredFields);
  $('cred-no-password').addEventListener('change', updateCredFields);

  const resetCredRemove = () => {
    credRemoveAsk = null;
    $('cred-remove').textContent = '削除';
  };

  const renderCredRows = () => {
    const rows = credItems.map(item => {
      const tr = document.createElement('tr');
      tr.className = 'cp-cred-row';
      tr.setAttribute('aria-selected', item.name === credSelected ? 'true' : 'false');
      const cells = [item.name, item.username, item.auth === 'key_file' ? '秘密鍵ファイル' : 'パスワード',
        item.password_text === undefined ? '' : item.password_text,
        item.key_file || '', item.enable_text !== undefined ? item.enable_text : (item.has_enable ? 'あり' : 'なし')];
      for (const text of cells) {
        const td = document.createElement('td');
        td.textContent = text;
        tr.appendChild(td);
      }
      tr.addEventListener('click', () => selectCred(item.name));
      return tr;
    });
    credRows.replaceChildren(...rows);
    const anyUnknown = credItems.some(item => item.password_state === 'unknown' || item.enable_state === 'unknown');
    $('cred-unknown-note').textContent = anyUnknown ? credUnknownNote : '';
    $('cred-unknown-note').hidden = !anyUnknown;
    $('cred-selected').textContent = credSelected === null
      ? '一覧から選択すると、編集・パスワード変更・削除ができます'
      : `選択中の認証情報：${credSelected}`;
    updateCredFields();
  };

  const selectCred = name => {
    const item = credItems.find(candidate => candidate.name === name);
    const changed = item === undefined || item.name !== credSelected;
    credSelected = item === undefined ? null : item.name;
    resetCredRemove();
    if (item !== undefined) {
      $('cred-name').value = item.name;
      $('cred-username').value = item.username;
      $('cred-auth').value = item.auth;
      $('cred-keyfile').value = item.key_file || '';
      if (changed) {   // 前に選んでいた認証情報のための打ちかけを、別の認証情報へ持ち越さない
        takeSecret('cred-secret');
        takeSecret('cred-enable');
      }
      draftClean('cred_draft');
    }
    renderCredRows();
  };
  // 選択を外して、欄を空にする（新しく追加するとき・設定の画面を閉じたとき）
  const clearCredForm = () => {
    credSelected = null;
    resetCredRemove();
    for (const id of ['cred-name', 'cred-username', 'cred-keyfile']) $(id).value = '';
    takeSecret('cred-secret');
    takeSecret('cred-enable');
    $('cred-auth').value = 'password';
    $('cred-no-password').checked = false;
    updateCredFields();
    renderCredRows();
  };
  $('cred-new').addEventListener('click', () => {
    clearCredForm();
    credSay('');
    draftClean('cred_draft');
    $('cred-name').focus();
  });

  const loadCredentials = async () => {
    let result;
    try {
      result = await api().credentials_list();
    } catch (error) {
      result = { ok: false, message: '認証情報の一覧を読めませんでした' };
    }
    if (!result.ok) {
      credItems = [];
      renderCredRows();
      credSay(result.message, true);
      return;
    }
    credItems = result.credentials;
    credUnknownNote = typeof result.unknown_note === 'string' ? result.unknown_note : '';
    if (credSelected !== null && !credItems.some(item => item.name === credSelected)) credSelected = null;
    renderCredRows();
  };

  // 呼び出しの結果を出す。失敗の文は Python が作ったもの（秘密は入っていない）
  const credCall = async (call, doneText) => {
    let result;
    try {
      result = await call();
    } catch (error) {
      result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    if (!result.ok) {
      credSay(result.message, true);
      return null;
    }
    credSay(typeof doneText === 'function' ? doneText(result) : doneText);
    return result;
  };

  $('credentials-open').addEventListener('click', () => {
    credSay('');
    resetCredRemove();
    openSettingsOn('credentials');   // 一覧は、タブを開いたときの動き（settingsTabHooks）が読む
  });
  const closeCredDialog = () => {
    clearCredForm();
    credSay('');
  };

  $('cred-add').addEventListener('click', guarded('cred-add', async () => {   // 二度押しの2回目が、空にしたパスワードの欄のまま送られないように
    resetCredRemove();
    const auth = $('cred-auth').value;
    const params = {
      name: $('cred-name').value,
      username: $('cred-username').value,
      auth,
      key_file: auth === 'key_file' ? $('cred-keyfile').value : '',
      secret: takeSecret('cred-secret'),
      enable: takeSecret('cred-enable'),
      no_password: auth === 'password' && $('cred-no-password').checked
    };
    const result = await credCall(() => api().credentials_add(params), done => `追加しました：${done.credential.name}`);
    delete params.secret;
    delete params.enable;
    if (result !== null) {
      credSelected = result.credential.name;
      draftClean('cred_draft');
      await loadCredentials();
    }
    refreshDirtyMarks();   // パスワードの欄を空にした
  }));

  $('cred-update').addEventListener('click', async () => {
    resetCredRemove();
    if (credSelected === null) {
      credSay('先に、一覧から認証情報を選択してください', true);
      return;
    }
    const changes = { new_name: $('cred-name').value, username: $('cred-username').value };
    if ($('cred-auth').value === 'key_file') changes.key_file = $('cred-keyfile').value;
    const result = await credCall(() => api().credentials_update(credSelected, changes), done => {
      const lines = [`更新しました：${done.credential.name}`];
      if (done.devices_updated.length > 0) lines.push(`この認証情報を使う機器の設定も更新しました：${done.devices_updated.join('、')}`);
      lines.push(...done.notes);
      return lines.join('\n');
    });
    if (result !== null) {
      credSelected = result.credential.name;
      draftClean('cred_draft');   // 打ちかけのパスワードは、この［変更］では保存していないので、打ちかけのまま残す
      await loadCredentials();
    }
  });

  const setCredSecret = async (kind, id, doneText) => {
    resetCredRemove();
    if (credSelected === null) {
      credSay('先に、一覧から認証情報を選択してください', true);
      return;
    }
    const value = takeSecret(id);
    // パスワードなしの印があれば、ログインのパスワードを「パスワードなし」にする
    const sendKind = kind === 'password' && $('cred-auth').value === 'password' && $('cred-no-password').checked ? 'no_password' : kind;
    const result = await credCall(() => api().credentials_set_secret(credSelected, sendKind, value), doneText);
    refreshDirtyMarks();   // パスワードの欄を空にした
    if (result !== null) await loadCredentials();
  };
  $('cred-set-secret').addEventListener('click', () => setCredSecret(
    'password', 'cred-secret', $('cred-auth').value === 'key_file' ? 'パスフレーズを変更しました' : 'パスワードを変更しました'));
  $('cred-set-enable').addEventListener('click', () => setCredSecret(
    'enable', 'cred-enable', 'enable パスワードを変更しました（空にした場合は、未設定に戻しました）'));

  // 確かめる（REQ-69）：選んだ認証情報の秘密を、その1つだけ OS の認証情報ストアから読んで、保存済みかを一覧に出す。押したときだけ読む
  $('cred-check').addEventListener('click', async () => {
    resetCredRemove();
    if (credSelected === null) {
      credSay('先に、一覧から認証情報を選択してください', true);
      return;
    }
    const name = credSelected;
    const result = await credCall(() => api().credentials_check(name), done => done.message);
    if (result !== null) {
      credItems = credItems.map(item => (item.name === name ? result.credential : item));
      renderCredRows();
    }
  });

  // 消す：1回目は使っている機器の名前を見せ、2回目の「本当に消す」で消す（確かめの合言葉が合ったときだけ）
  $('cred-remove').addEventListener('click', async () => {
    if (credSelected === null) {
      credSay('先に、一覧から認証情報を選択してください', true);
      return;
    }
    if (credRemoveAsk === null || credRemoveAsk.name !== credSelected) {
      const name = credSelected;
      const result = await credCall(() => api().credentials_remove(name), done => (done.devices_error
        ? `${done.devices_error}。使用中の機器がある可能性があります。削除すると、その機器は自動ログインされなくなり、手動入力が必要です。削除する場合は［削除を確定］を押してください`
        : done.devices.length > 0
        ? `「${name}」を使用中の機器：${done.devices.join('、')}。削除すると、これらの機器は自動ログインされなくなり、手動入力が必要です。削除する場合は［削除を確定］を押してください`
        : `「${name}」を使用中の機器はありません。削除する場合は［削除を確定］を押してください`));
      if (result !== null && result.confirm) {
        credRemoveAsk = { name, token: result.token };
        $('cred-remove').textContent = '削除を確定';
      }
      return;
    }
    const ask = credRemoveAsk;
    resetCredRemove();
    const result = await credCall(() => api().credentials_remove(ask.name, ask.token), `削除しました：${ask.name}`);
    if (result !== null) {
      credSelected = null;
      draftClean('cred_draft');
      await loadCredentials();
    }
  });

  // ---------------------------------------------------------------- 特権のパスワードを送るかの確認（REQ-23）

  const privDialog = $('privileged-dialog');
  const privQueue = [];   // 聞く順番を待っている確認 { tab, gen, id }
  let privNow = null;     // 今出している確認

  const closePriv = () => {
    if (privDialog.open) privDialog.close();
    privNow = null;
  };

  const showNextPriv = () => {
    if (privNow !== null || privQueue.length === 0) return;
    privNow = privQueue.shift();
    $('privileged-detail').textContent = `機器：${privNow.tab.title || '（名前なし）'}`;
    privDialog.showModal();
    $('privileged-cancel').focus();   // 開いたときの入力の位置は「送らない」。Enter で送ってしまわないように
  };

  const answerPriv = async send => {
    const now = privNow;
    if (now === null) return;
    closePriv();
    try {
      const result = await api().privileged_answer(now.gen, now.id, send);
      if (!result.ok) showBand(now.tab, 'error', [result.message], result.code);
      else if (result.result === 'stale') {
        showBand(now.tab, 'warning', ['画面の状態が変わったため、enable パスワードを送信しませんでした'], 'privileged_stale');
      }
    } catch (error) {
      // 窓が閉じかけ
    }
    showNextPriv();
  };
  $('privileged-send').addEventListener('click', () => answerPriv(true));
  $('privileged-cancel').addEventListener('click', () => answerPriv(false));
  privDialog.addEventListener('cancel', event => {
    event.preventDefault();   // Esc は「送らない」と同じ
    answerPriv(false);
  });

  // Python が確認を取り消した（人が打った・AI の番になった・形でなくなった）：窓を閉じ、待ちの列からも外す
  const dropPriv = (gen, id) => {
    const index = privQueue.findIndex(item => item.gen === gen && item.id === id);
    if (index >= 0) privQueue.splice(index, 1);
    if (privNow !== null && privNow.gen === gen && privNow.id === id) {
      closePriv();
      showNextPriv();
    }
  };

  // タブを閉じたとき、そのタブの確認を捨てる（Python 側も、セッションを閉じて確認を捨てる）
  const cancelPrivOf = tab => {
    for (const item of privQueue.filter(candidate => candidate.tab === tab)) dropPriv(item.gen, item.id);
    if (privNow !== null && privNow.tab === tab) {
      closePriv();
      showNextPriv();
    }
  };

  // ---------------------------------------------------------------- 保護された設定（REQ-25）
  // 変える口は、この画面の設定の窓・フォルダの設定の窓だけ。安全を下げる変更は、確認の窓（例と警告つき）を通さないと書かれない。
  // 文字はすべて textContent で入れる（機器の名前・フォルダの名前・Python が作った例の文も同じ）。

  const boolText = value => (value ? 'オン' : 'オフ');

  const lineOf = (cls, text) => {
    const p = document.createElement('p');
    p.className = cls;
    p.textContent = text;
    return p;
  };

  const sayTo = (id, text, isError = false) => {
    $(id).textContent = text;
    $(id).className = isError ? 'cp-prompt-line cp-cred-message-error' : 'cp-prompt-line';
  };

  const callApi = async (call, failMessage) => {
    try {
      return await call();
    } catch (error) {
      return { ok: false, message: failMessage || '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
  };

  // ---- 下げる変更の確認の窓
  const protectDialog = $('protect-dialog');
  let protectNow = null;   // 確認中の { token, say, done }

  const closeProtect = () => {
    if (protectDialog.open) protectDialog.close();
    protectNow = null;
    $('protect-items').replaceChildren();
    $('protect-folders').replaceChildren();
    $('protect-moves').replaceChildren();
    $('protect-prompts').replaceChildren();
    $('protect-hostkeys').replaceChildren();
    $('protect-lowerings').replaceChildren();
  };

  // 機器のフォルダを移す確認（REQ-28）：移す機器ごとに、今効いている値と、移した後に効く値を並べる。変わる所と下がる所に印を付ける
  const moveBox = move => {
    const box = document.createElement('div');
    box.className = 'cp-move';
    box.appendChild(lineOf('cp-move-title', `機器 ${move.device}：${move.from} → ${move.to}`));
    const table = document.createElement('table');
    table.className = 'cp-move-table';
    const head = document.createElement('tr');
    for (const text of ['項目', '現在の値', '移動後の値', '']) {
      const cell = document.createElement('th');
      cell.textContent = text;
      head.appendChild(cell);
    }
    table.appendChild(head);
    for (const row of move.rows) {
      const tr = document.createElement('tr');
      tr.className = row.lowered ? 'cp-move-row-lowered cp-move-row-changed' : (row.changed ? 'cp-move-row-changed' : '');
      for (const text of [row.label, row.before_text, row.after_text, row.lowered ? '▼ 安全性が下がる' : (row.changed ? '変更' : '')]) {
        const cell = document.createElement('td');
        cell.textContent = text;
        tr.appendChild(cell);
      }
      table.appendChild(tr);
    }
    box.appendChild(table);
    return box;
  };

  // フォルダを移す確認（REQ-30）：「フォルダ A → B」の行と、中の機器の数・説明。中の機器ごとの前と後の表は、上の moveBox が並べる
  const folderMoveBox = (item, note) => {
    const box = document.createElement('div');
    box.className = 'cp-move';
    box.appendChild(lineOf('cp-move-title', `フォルダ ${item.from} → ${item.to ? item.to : '（最上位）'}`));
    box.appendChild(lineOf('cp-lowering-line', `配下の機器：${item.device_count} 台（配下のフォルダ内も含みます）`));
    if (note) box.appendChild(lineOf('cp-setting-note', note));
    return box;
  };

  // 聞く形を足す・変える確認（REQ-28）：形の一覧（足す形に印）と警告
  const promptBox = (item, warning) => {
    const box = document.createElement('div');
    box.className = 'cp-lowering';
    box.appendChild(lineOf('cp-lowering-title', `機器 ${item.device}：自動ログインのプロンプトのパターンを追加・変更`));
    if (warning) box.appendChild(lineOf('cp-lowering-warning', warning));
    for (const [label, part] of [['ユーザー名プロンプトのパターン', item.username], ['パスワードプロンプトのパターン', item.password]]) {
      box.appendChild(lineOf('cp-lowering-line', `${label}（${part.after.length} 個。追加するパターン：${part.added.length} 個）`));
      for (const pattern of part.after) {
        box.appendChild(lineOf('cp-prompt-pattern', part.added.includes(pattern) ? `＋ ${pattern}` : `　 ${pattern}`));
      }
    }
    return box;
  };

  const lowering = item => {
    const box = document.createElement('div');
    box.className = 'cp-lowering';
    box.appendChild(lineOf('cp-lowering-title', item.title));
    if (item.warning) box.appendChild(lineOf('cp-lowering-warning', item.warning));
    for (const note of item.notes) box.appendChild(lineOf('cp-lowering-line', note));
    if (item.examples.length > 0) {
      box.appendChild(lineOf('cp-lowering-line', '例：'));
      for (const example of item.examples) box.appendChild(lineOf('cp-lowering-example', example));
    }
    if (item.device_count > 0) box.appendChild(lineOf('cp-lowering-line', `影響する機器（${item.device_count} 台）：${item.devices}`));
    if (item.folders) box.appendChild(lineOf('cp-lowering-line', `影響するフォルダ：${item.folders}`));
    return box;
  };

  // 設定の取り込み（REQ-32）：足すホスト鍵の記録（ホスト:ポートと指紋）と、手元の鍵と違うので置き換えずに残す記録
  const hostKeysBox = result => {
    const boxes = [];
    const lines = (title, note, keys, withLocal) => {
      const box = document.createElement('div');
      box.className = 'cp-move';
      box.appendChild(lineOf('cp-move-title', title));
      if (note) box.appendChild(lineOf('cp-setting-note', note));
      for (const key of keys) {
        box.appendChild(lineOf('cp-prompt-pattern', withLocal
          ? `${key.target}　ローカル ${key.local_fingerprint} / ファイル ${key.fingerprint}` : `${key.target}　${key.fingerprint}`));
      }
      return box;
    };
    const added = result.host_keys_added || [];
    const different = result.host_keys_different || [];
    if (added.length > 0) boxes.push(lines(`追加する SSH ホストキー（${added.length} 件）`, 'ローカルに無いホスト:ポートの SSH ホストキーだけを追加します。内容を確認した場合のみ追加されます。', added, false));
    if (different.length > 0) {
      boxes.push(lines(`ローカルのホストキーと異なる記録（${different.length} 件。置き換えません）`,
        'ローカルの記録をそのまま維持します。次回の接続時に、機器名を入力して SSH ホストキーを再登録してください。', different, true));
    }
    return boxes;
  };

  // settle は、確認が終わったこと（'applied'＝適用した・'cancelled'＝取りやめた・'failed'＝失敗）を知らせる関数（REQ-81 件23。まとめた［保存］が待つ）
  const openProtect = (result, say, done, apply, settle) => {
    // 前の確認が開いたまま新しい確認が来た（AI からの頼みなど）：前の確認は答えが来ないので、取りやめたとして待っている側（まとめた［保存］など）を解く
    if (protectNow !== null) protectNow.settle('cancelled');
    protectNow = { token: result.token, say, done, apply, settle: settle || (() => {}) };
    const moves = result.moves || [];
    const prompts = result.prompts || [];
    const folderMoves = result.folder_moves || [];   // フォルダを移す確認（REQ-30）
    const lowered = result.lowerings.length > 0;
    $('protect-title').textContent = lowered ? '安全性を下げる変更の確認' : '変更の確認';
    // ボタンの文字：機器・フォルダを移すだけなら「移す」、ほかの変更（聞く形・設定の値）を含むなら「変更する」。説明文は同じ言葉で書く
    const applyText = (moves.length > 0 || folderMoves.length > 0) && prompts.length === 0 && (result.items || []).every(item => item.setting === 'folder')
      ? '移す' : '変更する';
    $('protect-apply').textContent = applyText;
    $('protect-intro').textContent = lowered
      ? `次の変更により、承認などの安全確認が減ります。内容を確認し、問題なければ［${applyText}］を押してください。`
      : `${folderMoves.length > 0 ? 'フォルダを移動します。移動先のフォルダから継承する値に変わることがあります。' : moves.length > 0 ? '機器を移動します。移動先のフォルダで適用される値に変わります。' : '自動ログインのプロンプトのパターンを追加・変更します。'}内容を確認し、問題なければ［${applyText}］を押してください。`;
    $('protect-folders').replaceChildren(...folderMoves.map(item => folderMoveBox(item, result.move_note || '')));
    $('protect-items').replaceChildren(...(result.items || []).map(
      item => lineOf('cp-protect-item', `${item.label}：${item.before_text} → ${item.after_text}`)),
    // REQ-98：AI から頼まれた、フォルダを中身ごと消す・その戻しで、消える・戻るフォルダの保護された設定（同じ行の形。注意の文を足す）
    ...(Array.isArray(result.folder_settings) ? result.folder_settings : []).map(
      item => lineOf('cp-protect-item', `${item.label}：${item.before_text} → ${item.after_text}${typeof item.note === 'string' ? item.note : ''}`)));
    $('protect-moves').replaceChildren(...moves.map(moveBox));
    $('protect-prompts').replaceChildren(...prompts.map(item => promptBox(item, result.prompt_warning || '')));
    $('protect-lowerings').replaceChildren(...result.lowerings.map(lowering));
    $('protect-hostkeys').replaceChildren(...hostKeysBox(result));
    if (typeof result.title === 'string') {   // 設定の取り込みの確認（REQ-32）：題・説明・ボタンの文字は Python が決める
      $('protect-title').textContent = result.title;
      $('protect-intro').textContent = result.intro;
      $('protect-apply').textContent = result.apply_text;
    }
    if (!protectDialog.open) protectDialog.showModal();
    $('protect-cancel').focus();   // 開いたときの入力の位置は「やめる」。Enter で安全が下がってしまわないように
  };

  const answerProtect = async apply => {
    const now = protectNow;
    if (now === null) return;
    closeProtect();
    if (!apply) {
      now.say('変更を取り消しました');
      now.settle('cancelled');
      return;
    }
    let outcome = 'failed';   // 後の片付け（done）が例外で止まっても、待っている側（設定の［保存］など）は必ず解く
    try {
      const result = await callApi(() => (now.apply ? now.apply(now.token) : api().protected_apply(now.token)));
      if (!result.ok) {
        now.say(result.message, true);
        if (now.apply) await now.done(result);   // 取り込みは、失敗しても見た中身が捨てられるので、画面の側も片付ける
        return;
      }
      await now.done(result);   // 機器一覧の編集は、書いた結果（名前の対応など）を受け取る
      now.say(now.apply ? 'インポートしました' : '保存しました');
      outcome = 'applied';
    } finally {
      now.settle(outcome);
    }
  };
  $('protect-apply').addEventListener('click', () => answerProtect(true));
  $('protect-cancel').addEventListener('click', () => answerProtect(false));
  protectDialog.addEventListener('cancel', event => {
    event.preventDefault();   // Esc は「やめる」と同じ
    answerProtect(false);
  });

  // 変更を頼む。上げる変更はすぐ書かれ、下げる変更は確認の窓が開く（「変更する」を押すまで書かれない）
  // 終わると、'applied'（適用した）・'cancelled'（確認で取りやめた）・'failed'（失敗）のどれかで解ける約束（Promise）を返す。今の呼び出し元は、待たなくてよい
  const submitProtected = async (request, say, done) => {
    const result = await callApi(() => api().protected_plan(request));
    if (!result.ok) {
      say(result.message, true);
      return 'failed';
    }
    if (result.applied) {
      await done();
      say(result.items === 0 ? '変更される設定はありません' : '保存しました');
      return 'applied';
    }
    return new Promise(resolve => openProtect(result, say, done, undefined, resolve));
  };

  // ---- コマンドの分類ルールの窓（REQ-84）
  // 一覧の行を開いて、行の分類だけを上書きする。窓の変更は、設定の［保存］とは別で、窓のボタンから保護された設定の確認の窓（openProtect）を通る
  // （軽くする上書きは確認と監査ログ、重くする上書きはすぐ書く）。画面が Python へ渡すのは、機種・識別子・新しい分類だけ。
  // 承認の画面の「パターン」ボタンは、openRulesDialog({ os, ident }) で、この窓をその行を選んだ状態で開く（Python が今の一覧から引き直し、無ければ断る）。
  const rulesDialog = $('rules-dialog');
  const RULES_CATEGORIES = [['read', '参照系'], ['change', '変更'], ['unknown', '分類不明'], ['danger', '危険']];
  const rulesNow = { os: 'linux', row: null, busy: false };
  const rulesSay = (text, isError) => {
    const box = $('rules-message');
    box.textContent = text || '';
    box.classList.toggle('cp-cred-message-error', isError === true);
  };
  const rulesOpenButton = (row, label) => {
    const button = aiEl('button', 'pilot-button pilot-button--secondary cp-rules-pick', label);
    button.type = 'button';
    button.addEventListener('click', () => rulesShowRow(row));
    return button;
  };
  const rulesRowLine = (label, value) => aiEl('p', 'cp-rules-line', `${label}${value}`);

  const rulesShowRow = row => {
    rulesNow.row = row;
    $('rules-row').hidden = false;
    $('rules-row-title').textContent = `${row.item}`;
    const body = [
      rulesRowLine('ファイル：', row.file), rulesRowLine('区分：', row.section_label || row.section), rulesRowLine('項目：', row.item),
      rulesRowLine('説明：', row.note || '（説明なし）'), rulesRowLine('今の分類：', row.category_label), rulesRowLine('元の分類：', row.original_label),
    ];
    const conditions = aiEl('pre', 'cp-rules-conditions', row.conditions || '');
    conditions.title = '行の条件（読むだけ。直せるのは分類だけです）';
    $('rules-row-body').replaceChildren(aiEl('p', 'cp-rules-line', '行の条件（読むだけ）：'), conditions, ...body);
    const select = $('rules-new');
    select.replaceChildren(...RULES_CATEGORIES.map(([value, text]) => {
      const option = document.createElement('option');
      option.value = value;
      option.textContent = text;
      return option;
    }));
    select.value = row.category;
    $('rules-remove').disabled = row.category === row.original;
  };

  const rulesRenderOverrides = view => {
    const nodes = [];
    for (const item of view.overrides) {
      const state = item.state === 'effective' ? '効いています' : '使えません（対象が見つからない・元の分類が今と違う）';
      nodes.push(aiEl('p', 'cp-rules-line', `${item.item}（${item.file}）：${item.original_label} → ${item.new_label}　${state}`));
    }
    for (const item of view.pending) nodes.push(aiEl('p', 'cp-rules-line cp-rules-pending', `確認待ち（効いていません）：${item.text}`));
    for (const error of view.errors) nodes.push(aiEl('p', 'cp-rules-line cp-cred-message-error', `${error.location ? `${error.location}：` : ''}${error.message}`));
    if (nodes.length === 0) nodes.push(aiEl('p', 'cp-rules-line', '（上書きはありません）'));
    $('rules-overrides').replaceChildren(...nodes);
  };

  const rulesLoadOverrides = async () => {
    const view = await callApi(() => api().rules_overrides(rulesNow.os), '上書きの一覧を読めませんでした');
    if (!view.ok) {
      rulesSay(view.message, true);
      return;
    }
    rulesRenderOverrides(view);
  };

  const rulesRenderResults = (view, ok) => {
    if (!ok) {
      $('rules-results').replaceChildren();
      return;
    }
    const nodes = [];
    if (view.command) nodes.push(aiEl('p', 'cp-rules-line', `「${view.command}」の分類：${view.category_label}・${view.decision_label}`));
    for (const row of view.rows) {
      const line = aiEl('div', 'cp-rules-result');
      line.append(rulesOpenButton(row, '開く'), aiEl('span', 'cp-rules-line', `${row.item}（${row.file}）：${row.category_label}`));
      nodes.push(line);
    }
    if (view.rows.length === 0) nodes.push(aiEl('p', 'cp-rules-line', view.command ? '一覧の行に当たりません（規則・該当なし・LLM・許可リストで決まった行です）' : '（行がありません）'));
    if (view.truncated) nodes.push(aiEl('p', 'cp-rules-line', `一覧の最初の部分だけを出しています（全部で ${view.total} 行）。コマンドを入れて探してください`));
    $('rules-results').replaceChildren(...nodes);
  };

  const rulesSearch = async () => {
    const view = await callApi(() => api().rules_search(rulesNow.os, $('rules-command').value), '行を探せませんでした');
    if (!view.ok) {
      rulesSay(view.message, true);
      rulesRenderResults(view, false);
      return;
    }
    rulesSay('');
    rulesRenderResults(view, true);
  };

  const rulesFillOses = oses => {
    const select = $('rules-os');
    // 数だけでなく中身で比べる（同じ数の別の機種の並びに変わったときも作り直す）
    if (select.options.length === oses.length && oses.every((name, index) => select.options[index].value === name)) return;
    select.replaceChildren(...oses.map(name => {
      const option = document.createElement('option');
      option.value = name;
      option.textContent = name;
      return option;
    }));
  };

  // 窓を開く。ident が付いていれば、その行を引き直して選んだ状態にする（引き直せなければ窓は開かず、呼んだ側の say で知らせる）
  const openRulesDialog = async (options = {}) => {
    const say = typeof options.say === 'function' ? options.say : rulesSay;
    rulesNow.row = null;
    $('rules-row').hidden = true;
    $('rules-results').replaceChildren();
    rulesSay('');
    if (typeof options.os === 'string' && typeof options.ident === 'string') {
      const found = await callApi(() => api().rules_row(options.os, options.ident), '行を開けませんでした');
      if (!found.ok) {
        say(found.message, true);
        return false;
      }
      rulesNow.os = options.os;
      rulesFillOses(found.oses);
      $('rules-os').value = rulesNow.os;
      if (!rulesDialog.open) rulesDialog.showModal();
      rulesShowRow(found.row);
      await rulesLoadOverrides();
      return true;
    }
    const first = await callApi(() => api().rules_overrides(rulesNow.os), '分類ルールを読めませんでした');
    if (!first.ok) {
      say(first.message, true);
      return false;
    }
    rulesFillOses(first.oses);
    $('rules-os').value = rulesNow.os;
    rulesRenderOverrides(first);
    if (!rulesDialog.open) rulesDialog.showModal();
    return true;
  };

  const rulesPlan = async newValue => {
    const row = rulesNow.row;
    if (row === null || rulesNow.busy) return;
    rulesNow.busy = true;
    const result = await callApi(() => api().rules_override_plan(rulesNow.os, row.ident, newValue), '上書きを変えられませんでした');
    rulesNow.busy = false;
    if (!result.ok) {
      rulesSay(result.message, true);
      return;
    }
    const finish = async () => {
      const refreshed = await callApi(() => api().rules_row(rulesNow.os, row.ident), '行を読み直せませんでした');
      if (refreshed.ok) rulesShowRow(refreshed.row);
      await rulesLoadOverrides();
      if ($('rules-command').value.trim()) await rulesSearch();
    };
    if (result.applied) {
      rulesSay(result.items === 0 ? '変わる上書きはありません' : '上書きを保存しました（次に始める調査・送信から効きます）');
      await finish();
      return;
    }
    openProtect(result, (text, isError) => rulesSay(text, isError === true), finish);
  };

  $('rules-os').addEventListener('change', () => {
    rulesNow.os = $('rules-os').value;
    rulesNow.row = null;
    $('rules-row').hidden = true;
    $('rules-results').replaceChildren();
    rulesSay('');
    rulesLoadOverrides();
  });
  $('rules-search').addEventListener('click', () => rulesSearch());
  $('rules-command').addEventListener('keydown', event => {
    if (event.key === 'Enter') {
      event.preventDefault();
      rulesSearch();
    }
  });
  $('rules-apply').addEventListener('click', event => {
    if (event.isTrusted !== true) return;
    rulesPlan($('rules-new').value);
  });
  $('rules-remove').addEventListener('click', event => {
    if (event.isTrusted !== true) return;
    rulesPlan('remove');
  });
  $('rules-close').addEventListener('click', () => rulesDialog.close());
  $('settings-open-rules').addEventListener('click', async () => {
    const opened = await openRulesDialog({ say: (text, isError) => { const box = $('settings-rules-message'); box.textContent = text; box.classList.toggle('cp-cred-message-error', isError === true); } });
    if (opened) $('settings-rules-message').textContent = '';
  });

  // 手で書き換えられた設定の一覧（画面で確かめるまで、下げた値は効かない）。「この値を使う」「元に戻す」も同じ道を通る
  const renderEdits =(listId, titleId, edits, say, done) => {
    $(titleId).hidden = edits.length === 0;
    $(listId).replaceChildren(...edits.map(edit => {
      const box = document.createElement('div');
      box.className = 'cp-edit';
      box.appendChild(lineOf('cp-protect-item', edit.label));
      box.appendChild(lineOf('cp-protect-item', `最後に画面で保存した値：${edit.saved_text}　ファイルの値：${edit.found_text}`));
      box.appendChild(lineOf(edit.lowered ? 'cp-setting-note cp-setting-note-pending' : 'cp-setting-note',
        edit.lowered ? '安全性を下げる書き換えです。画面で確認するまで適用されず、保存済みの値で動作しています'
          : '安全性を上げる書き換えです。すぐに適用されています'));
      const buttons = document.createElement('div');
      buttons.className = 'cp-edit-buttons';
      const make = (text, mode) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'pilot-button pilot-button--secondary';
        button.textContent = text;
        button.addEventListener('click', guarded(`edit:${edit.place}:${edit.setting}`, () => submitProtected(   // 確認が済むまで、もう一度押しても頼み直さない
          { mode, items: [{ place: edit.place, setting: edit.setting }] }, say, done)));
        return button;
      };
      buttons.append(make('この値を使う', 'adopt'), make('元に戻す', 'revert'));
      box.appendChild(buttons);
      return box;
    }));
  };

  const refreshSettingsButton = async () => {
    const info = await callApi(() => api().app_info());
    if (info.ok) $('settings-open').textContent = info.manual_edit_count > 0 ? `設定（確認待ち ${info.manual_edit_count}）` : '設定';
  };

  // ---- 設定の窓（「安全」の欄）
  const settingsDialog = $('settings-dialog');

  // ---- 保存は設定の画面の下の［保存］の1つ（REQ-81 件23）。タブごとに「今の欄の値を集める（snapshot）」「保存する（save）」の組を、保存する順に登録する。
  // 読み込んだときの値（baseline）と今の値を比べて、変えたタブの名前の後ろに「●」を付ける。［保存］は、変えたものだけを順に保存し、失敗・取りやめたらそこで止める。
  // 一覧の操作（プロファイルの作る・複製・消す、キーの保存・削除など）は、その場のまま（この仕組みには入れない）
  const settingsSavers = [];   // { key, tab, label, snapshot(), save(値), after() }
  const settingsBaseline = new Map();   // key → 読み込んだときの値（JSON の文字）
  const registerSaver = saver => { settingsSavers.push(saver); return saver; };
  const saverDirty = saver => {
    if (!settingsBaseline.has(saver.key)) return false;
    const now = saver.snapshot();
    if (now === null) return false;   // 欄が使えない（読めなかった・保存していないプロファイル）：保存するものが無い
    return JSON.stringify(now) !== settingsBaseline.get(saver.key);
  };
  const markClean = key => {
    const saver = settingsSavers.find(item => item.key === key);
    if (saver !== undefined) settingsBaseline.set(key, JSON.stringify(saver.snapshot()));
    refreshDirtyMarks();
  };
  // 「認証情報」「登録コマンド」の打ちかけ（REQ-94 件13）：保存は［追加］［変更］で、下の［保存］では登録しない。打ちかけがあるかだけを見る。
  // パスワードの欄は、空かどうかだけを見て、値は控えない。基準はいつも「パスワードは空」なので、打ってあれば打ちかけになる
  const registerDraft = (key, tab, fields, secrets = []) => registerSaver({
    key, tab, draft: true, save: async () => ({ ok: true }),
    snapshot: () => [...fields.map(id => $(id).value), ...secrets.map(id => $(id).value !== '')],
    clean: () => JSON.stringify([...fields.map(id => $(id).value), ...secrets.map(() => false)])
  });
  registerDraft('cred_draft', 'credentials', ['cred-name', 'cred-username', 'cred-auth', 'cred-keyfile'], ['cred-secret', 'cred-enable']);
  registerDraft('cmd_draft', 'commands', ['cmd-name', 'cmd-description', 'cmd-mode', 'cmd-timeout', 'cmd-wait', 'cmd-interval', 'cmd-body']);
  const draftClean = key => {
    settingsBaseline.set(key, settingsSavers.find(item => item.key === key).clean());
    refreshDirtyMarks();
  };
  const dirtyTabs = () => {
    const tabs = [];
    for (const saver of settingsSavers) if (saverDirty(saver) && !tabs.includes(saver.tab)) tabs.push(saver.tab);
    return tabs;
  };
  const SETTINGS_DIRTY_LABEL = '保存していない変更があります';
  const settingsTabLabels = {};   // タブの名前 → 表示の名前（印を付ける前の文字）
  const refreshDirtyMarks = () => {
    const dirty = dirtyTabs();
    for (const button of document.querySelectorAll('#settings-tabs [data-settings-tab]')) {
      const name = button.dataset.settingsTab;
      if (settingsTabLabels[name] === undefined) settingsTabLabels[name] = button.textContent.trim();
      const mark = button.querySelector('.cp-tab-dirty');
      const isDirty = dirty.includes(name);
      if (isDirty && mark === null) {
        const span = document.createElement('span');
        span.className = 'cp-tab-dirty';
        span.setAttribute('aria-label', SETTINGS_DIRTY_LABEL);
        span.setAttribute('title', SETTINGS_DIRTY_LABEL);
        span.textContent = '●';
        button.appendChild(span);
      } else if (!isDirty && mark !== null) mark.remove();
      button.dataset.dirty = isDirty ? 'true' : 'false';
    }
  };
  settingsDialog.addEventListener('input', () => refreshDirtyMarks());
  settingsDialog.addEventListener('change', () => refreshDirtyMarks());
  let settingsRows = null;   // setting → { value（今効いている値）, file, saved, pending }
  let settingsStages = [];

  const settingsSay = (text, isError = false) => sayTo('settings-message', text, isError);
  const rowNote = (row, show) => {
    if (row.pending) {
      return `設定ファイルの値は「${show(row.file)}」ですが、画面で確認するまで適用されません。現在は「${show(row.value)}」で動作しています`;
    }
    return row.file !== row.value ? `設定ファイルの値は「${show(row.file)}」です。安全側の「${show(row.value)}」で動作しています` : '';
  };
  const setNote = (id, row, show) => {
    $(id).textContent = rowNote(row, show);
    $(id).className = row.pending ? 'cp-prompt-line cp-setting-note cp-setting-note-pending' : 'cp-prompt-line cp-setting-note';
  };

  // ---- 設定の窓の「表示とキー」の欄（REQ-27。安全の欄とは別のボタンで保存する。保護された設定ではない）
  const displaySay = (text, isError = false) => sayTo('display-message', text, isError);

  // フォント名のプルダウン（REQ-70）：いちばん上は「OS の既定（空欄）」、次にその PC に入っている等幅のフォント（Python が OS から集める）、
  // 最後に「その他（名前を入力）」。「その他」を選んだとき、または保存した名前が一覧に無いときは、打ち込みの欄（display-font-family）を出す。
  // 保存する値は、いつもこの打ち込みの欄の中身（選んだ名前も、ここへ入れる）。見本は、選んだフォントを JS で当てる（style の属性は書かない）
  const FONT_OTHER = '__other__';
  const FONT_SAMPLE = 'ABCDEFG abcdefg 0123456789 {}[]<>~|\\/\n日本語の表示サンプル：ホスト名 ｱｲｳｴｵ\n┌──┬──┐ │表│表│ └──┴──┘';
  let fontChoices = [];
  let fontDefaultStack = 'monospace';
  const fontStackOf = name => {
    const clean = String(name).replace(/["'\\;{}<>]/g, '').trim();
    return clean === '' ? fontDefaultStack : `"${clean}", monospace`;
  };
  const updateFontSample = () => {
    $('display-font-sample').style.fontFamily = fontStackOf($('display-font-family').value);
    $('display-font-sample').textContent = FONT_SAMPLE;
    // 打っている大きさも見本に当てる（W11）。範囲の外・空・数字でないときは、前の大きさのまま
    const size = readNumber('display-font-size');
    if (typeof size === 'number' && Number.isInteger(size) && size >= 8 && size <= 48) {
      $('display-font-sample').style.fontSize = `${size}px`;
    }
  };
  const renderFontSelect = (current, defaults) => {
    const select = $('display-font-select');
    const names = fontChoices.length > 0 ? fontChoices : defaults;
    const entries = [['', 'OS の既定（空欄）'], ...names.map(name => [name, name]), [FONT_OTHER, 'その他（名前を入力）']];
    const known = current === '' || names.includes(current);
    fillSelect(select, entries, known ? current : FONT_OTHER);
    $('display-font-other').hidden = known;
    updateFontSample();
  };
  $('display-font-select').addEventListener('change', () => {
    const value = $('display-font-select').value;
    if (value === FONT_OTHER) {
      $('display-font-other').hidden = false;
      $('display-font-family').focus();
    } else {
      $('display-font-family').value = value;
      $('display-font-other').hidden = true;
    }
    updateFontSample();
  });
  $('display-font-family').addEventListener('input', updateFontSample);
  $('display-font-size').addEventListener('input', updateFontSample);

  const fillDisplay = values => {
    $('display-font-family').value = values.font_family;
    fontDefaultStack = [...values.default_fonts.map(name => `"${String(name).replace(/["\\]/g, '')}"`), 'monospace'].join(', ');   // 空欄（OS の既定）の見本
    renderFontSelect(values.font_family, values.default_fonts);
    $('display-font-note').textContent = `空欄の場合、この OS の既定（${values.default_fonts.join('・')}）を使用します。フォント名は1つだけ指定します`;
    $('display-font-size').value = String(values.font_size);
    updateFontSample();
    $('display-color').value = values.color_scheme;
    $('display-ctrl-v').value = values.ctrl_v;
    $('display-copy-on-select').checked = values.copy_on_select === true;
    $('display-right-click').checked = values.right_click_paste === true;
    $('display-paste-confirm').checked = values.paste_confirm === true;
    $('display-scrollback').value = String(values.scrollback_lines);
    $('display-cursor').value = values.cursor_style;
    $('display-prompt-color').checked = values.prompt_color_enabled !== false;   // 値が無いときは既定のオン
    $('display-prompt-color-name').value = values.prompt_color || 'cyan';
    $('display-character').checked = values.character === true;   // REQ-76：値が無いときはオフ。札の文字の名前は Python の1か所から届く
    $('display-character-label').textContent = values.character_name ? `キャラクター（${values.character_name}）を表示する` : 'キャラクターを表示する';
  };
  const displaySnapshot = () => ({
    font_family: $('display-font-family').value.trim(), font_size: $('display-font-size').value.trim(), color_scheme: $('display-color').value,
    ctrl_v: $('display-ctrl-v').value, copy_on_select: $('display-copy-on-select').checked, right_click_paste: $('display-right-click').checked,
    paste_confirm: $('display-paste-confirm').checked, scrollback_lines: $('display-scrollback').value.trim(), cursor_style: $('display-cursor').value,
    prompt_color_enabled: $('display-prompt-color').checked, prompt_color: $('display-prompt-color-name').value,
    character: $('display-character').checked
  });
  const saveDisplay = async () => {
    displaySay('');
    // 字の大きさは、REQ-26 の数の欄と同じ読み方（全角の数字は半角に直し、読めない文字はそのまま Python へ渡して断ってもらう）
    const result = await callApi(() => api().comfort_save({
      font_family: $('display-font-family').value.trim(),
      font_size: readNumber('display-font-size'),
      color_scheme: $('display-color').value,
      ctrl_v: $('display-ctrl-v').value,
      copy_on_select: $('display-copy-on-select').checked,
      right_click_paste: $('display-right-click').checked,
      paste_confirm: $('display-paste-confirm').checked,
      scrollback_lines: readNumber('display-scrollback'),
      cursor_style: $('display-cursor').value,
      prompt_color_enabled: $('display-prompt-color').checked,
      prompt_color: $('display-prompt-color-name').value,
      character: $('display-character').checked
    }), '表示とキーを保存できませんでした');
    if (!result.ok) {
      displaySay(result.message, true);
      return { ok: false, message: result.message };
    }
    applyDisplay(result.display);   // 開いている全部のタブにすぐ効かせる（つなぎ直さない）
    fillDisplay(result.display);
    displaySay('保存しました。開いているタブにすぐ反映されます');
    return { ok: true };
  };
  registerSaver({ key: 'display', tab: 'display', snapshot: displaySnapshot, save: saveDisplay });

  // ---- 設定の窓の「接続」「端末ログ」のタブ（REQ-30。表示とキーと同じく、保護された設定ではない。保存は comfort_extra_save）
  const connectSay = (text, isError = false) => sayTo('connect-message', text, isError);
  const logSay = (text, isError = false) => sayTo('log-message', text, isError);

  // 接続の欄の「詳細設定」の初めの値（古いSSH・文字コード・Enter の改行・BS/DEL）を、設定の既定値に合わせる。機器一覧から接続するときは使わない
  const applyConnectDefaults = extra => {
    if (extra === null || typeof extra !== 'object') return;
    $('legacy').checked = extra.default_legacy_ssh === true;
    $('encoding').value = extra.default_encoding;
    $('enter').value = extra.default_enter;
    $('backspace').value = extra.default_backspace;
  };

  const LOG_NAME_FORMAT_DEFAULT = '%Y%m%d-%H%M%S_{device}_{kind}';
  // part：'connect'（接続のタブの欄だけ）・'log'（端末ログのタブの欄だけ）・'all'。まとめた［保存］で片方を保存したとき、もう片方の打ちかけの欄を消さないため
  const fillExtra = (extra, part = 'all') => {
    if (part !== 'log') {
      $('connect-default-legacy').checked = extra.default_legacy_ssh === true;
      $('connect-default-encoding').value = extra.default_encoding;
      $('connect-default-enter').value = extra.default_enter;
      $('connect-default-backspace').value = extra.default_backspace;
      $('connect-close-tab').checked = extra.close_tab_on_disconnect === true;
      $('connect-resize-notice').checked = extra.resize_notice_after_connect === true;
      $('connect-paste-line-delay').value = String(extra.paste_line_delay_ms ?? 10);
      $('connect-paste-char-delay').value = String(extra.paste_char_delay_ms ?? 0);
    }
    if (part !== 'connect') {
      $('log-dir').value = extra.terminal_log_dir;
      $('log-timestamp').checked = extra.terminal_log_timestamp === true;
      $('log-omit-pager').checked = extra.terminal_log_omit_pager === true;
      $('log-plain').checked = extra.terminal_log_plain !== false;
      $('log-name-format').value = extra.terminal_log_name_format || '';
      $('log-name-example').textContent = extra.log_name_example ? `例：${extra.log_name_example}` : '';
      $('log-current').textContent = `現在の保存先（次回の接続から使用）：${extra.log_directory}`;
    }
  };

  const connectSnapshot = () => ({
    default_legacy_ssh: $('connect-default-legacy').checked, default_encoding: $('connect-default-encoding').value, default_enter: $('connect-default-enter').value,
    default_backspace: $('connect-default-backspace').value, close_tab_on_disconnect: $('connect-close-tab').checked,
    resize_notice_after_connect: $('connect-resize-notice').checked, paste_line_delay_ms: $('connect-paste-line-delay').value.trim(),
    paste_char_delay_ms: $('connect-paste-char-delay').value.trim()
  });
  const saveConnect = async () => {
    connectSay('');
    const result = await callApi(() => api().comfort_extra_save({
      default_legacy_ssh: $('connect-default-legacy').checked,
      default_encoding: $('connect-default-encoding').value,
      default_enter: $('connect-default-enter').value,
      default_backspace: $('connect-default-backspace').value,
      close_tab_on_disconnect: $('connect-close-tab').checked,
      resize_notice_after_connect: $('connect-resize-notice').checked,
      paste_line_delay_ms: readNumber('connect-paste-line-delay'),
      paste_char_delay_ms: readNumber('connect-paste-char-delay')
    }), '接続の既定値を保存できませんでした');
    if (!result.ok) {
      connectSay(result.message, true);
      return { ok: false, message: result.message };
    }
    fillExtra(result.comfort_extra, 'connect');
    applyConnectDefaults(result.comfort_extra);   // 上の接続の欄にもすぐ入れる
    connectSay('保存しました。接続欄の詳細設定と、新規登録する機器の初期値に反映されます');
    return { ok: true };
  };
  registerSaver({ key: 'connect', tab: 'connect', snapshot: connectSnapshot, save: saveConnect });

  // ファイル名の規則を AI に考えてもらう（REQ-81 件13）：［AI アシスタント］を押すと「どんなファイル名にしたいか」を聞く欄が開く。
  // 送るのは入力した文だけ。欄に入れるだけで、保存は［保存］を押したとき
  const logNameSay = (text, isError = false) => sayTo('log-name-suggest-message', text, isError);
  $('log-name-assist').addEventListener('click', () => {
    $('log-name-ask').hidden = false;
    logNameSay('');
    $('log-name-wish').focus();
  });
  $('log-name-cancel').addEventListener('click', () => {
    $('log-name-ask').hidden = true;
    $('log-name-wish').value = '';
    logNameSay('');
    $('log-name-assist').focus();
  });
  $('log-name-suggest').addEventListener('click', async () => {
    const wish = $('log-name-wish').value.trim();
    if (!wish) {
      logNameSay('作成したいファイル名の形式を入力してください', true);
      return;
    }
    logNameSay('作成中…');
    $('log-name-suggest').disabled = true;
    try {
      const result = await callApi(() => api().log_name_suggest(wish), 'AI に依頼できませんでした');
      if (!result.ok) {
        logNameSay(result.message, true);
        return;
      }
      $('log-name-format').value = result.rule;
      $('log-name-example').textContent = result.example ? `例：${result.example}` : '';
      logNameSay(`${result.explanation}（${result.profile} の提案。使う場合は［保存］を押してください）`);
      refreshDirtyMarks();
    } finally {
      $('log-name-suggest').disabled = false;
    }
  });

  const logSnapshot = () => ({
    terminal_log_dir: $('log-dir').value.trim(), terminal_log_timestamp: $('log-timestamp').checked, terminal_log_omit_pager: $('log-omit-pager').checked,
    terminal_log_plain: $('log-plain').checked, terminal_log_name_format: $('log-name-format').value.trim()
  });
  const saveLog = async () => {
    logSay('');
    const result = await callApi(() => api().comfort_extra_save({
      terminal_log_dir: $('log-dir').value.trim(),
      terminal_log_timestamp: $('log-timestamp').checked,
      terminal_log_omit_pager: $('log-omit-pager').checked,
      terminal_log_plain: $('log-plain').checked,
      terminal_log_name_format: $('log-name-format').value.trim() || LOG_NAME_FORMAT_DEFAULT   // 空にしたら既定の規則へ戻す
    }), '端末ログの設定を保存できませんでした');
    if (!result.ok) {
      logSay(result.message, true);
      return { ok: false, message: result.message };
    }
    fillExtra(result.comfort_extra, 'log');
    logSay('保存しました。次回の接続から適用されます（現在の接続のログには影響しません・ログファイルを切り替えたときは、新しいファイルから適用されます）');
    return { ok: true };
  };
  registerSaver({ key: 'log', tab: 'log', snapshot: logSnapshot, save: saveLog });

  // ---- 設定の窓のタブ（REQ-30）。タブのボタン（data-settings-tab）と中身（data-settings-panel）は、
  // 名前でそろえる。タブを足すときは、HTML に組を置くだけでよい（保存は、上の registerSaver で組を登録する）
  const settingsTabButtons = Array.from(document.querySelectorAll('#settings-tabs [data-settings-tab]'));
  const settingsTabHooks = {
    // 開くたびに一覧を読み直す（右上の［設定］から開いたときも。REQ-94 件5）。打ちかけの入力と選んでいる行は、そのまま
    credentials: () => {
      if (!settingsBaseline.has('cred_draft')) draftClean('cred_draft');
      loadCredentials();
    },
    commands: () => {
      updateCommandFields();
      if (!settingsBaseline.has('cmd_draft')) draftClean('cmd_draft');
      loadPlaces();
    }
  };
  const showSettingsTab = name => {
    for (const button of settingsTabButtons) {
      button.setAttribute('aria-selected', button.dataset.settingsTab === name ? 'true' : 'false');
    }
    for (const panel of settingsDialog.querySelectorAll('[data-settings-panel]')) panel.hidden = panel.dataset.settingsPanel !== name;
    settingsDialog.querySelector('.pilot-dialog-body').scrollTop = 0;
    if (settingsTabHooks[name] !== undefined) settingsTabHooks[name]();   // タブごとの「開いたとき」の動き（HTML の組と同じ名前で登録する）
  };
  for (const button of settingsTabButtons) button.addEventListener('click', () => showSettingsTab(button.dataset.settingsTab));
  $('settings-tabs').addEventListener('keydown', event => {
    const step = event.key === 'ArrowLeft' ? -1 : event.key === 'ArrowRight' ? 1 : 0;
    if (step === 0) return;
    const index = settingsTabButtons.findIndex(button => button.getAttribute('aria-selected') === 'true');
    const next = settingsTabButtons[(index + step + settingsTabButtons.length) % settingsTabButtons.length];
    event.preventDefault();
    showSettingsTab(next.dataset.settingsTab);
    next.focus();
  });
  let settingsManualEdits = 0;   // 手で書き換えられて確かめ待ちの設定の数（あれば「安全」のタブで開く）

  // 設定を読めなかった理由・監査ログの問題・検出の誤りは、どのタブで開いても見えるよう、タブの外の行に出す（空なら隠す）
  const showSettingsProblem = text => {
    $('settings-problem').hidden = !text;
    $('settings-problem').textContent = text;
  };

  // ---- 設定の窓の「AI」タブ（REQ-57）：LLM のプロファイルの登録と、役割ごとのプロファイル。
  // 画面は、Python が返した欄の表（view）のとおりに出し入れするだけ。確かめ（保存していない変更・3択・削除・キーの置き換え・接続テストの送る前の確認）は、
  // Python が返した選択肢のとおりに窓を出し、押した答えを llm_profile_answer へ返す（Python は、待っている確かめの札と合う答えだけを受ける）。
  // **キーは入力欄にだけ置く**：画面にも Python にも、保存・削除・断ったあとは残さない（空にする）。キーの値は Python から届かない。
  const LLM_WIRE_IDS = {
    auth_header: 'llm-auth-header', max_output_tokens: 'llm-max-tokens', max_tokens_name: 'llm-max-tokens-name', thinking: 'llm-thinking',
    thinking_name: 'llm-thinking-name', thinking_on: 'llm-thinking-on', thinking_off: 'llm-thinking-off', query: 'llm-query',
    custom_url: 'llm-custom-url', custom_auth: 'llm-custom-auth', custom_headers: 'llm-custom-headers', custom_body: 'llm-custom-body',
    answer_path: 'llm-answer-path', cli_path: 'llm-cli-path', timeout_seconds: 'llm-timeout', cli_effort: 'llm-cli-effort',
  };
  const LLM_WIRE_PANE_FIELDS = ['max_output_tokens', 'max_tokens_name', 'thinking', 'query'];
  const LLM_CLI_FORMATS = ['codex-cli', 'claude-code-cli'];
  const llm = { view: null, currentId: '', optionsReady: false, sending: false };
  const llmSavers = {};   // まとめた［保存］に登録する4つ（profile・limits・roles・local）。下で作る
  const llmSay = (text, isError = false) => sayTo('llm-message', text, isError);

  const llmOptions = (select, items) => {
    select.replaceChildren(...items.map(item => {
      const option = document.createElement('option');
      option.value = item.value;
      option.textContent = item.label;
      return option;
    }));
  };

  const llmTyped = () => {
    const wire = {};
    for (const [name, id] of Object.entries(LLM_WIRE_IDS)) wire[name] = $(id).value;
    return { name: $('llm-name').value, api_format: $('llm-api-format').value, model: $('llm-model').value, base_url: $('llm-base-url').value, wire };
  };

  // 形式を変えたとき：形式ごとの表（view.format_fields）のとおりに欄を出し入れし、接続先の薄い文字と、Thinking（深さ）の選択肢を入れ替える
  const llmApplyFormat = () => {
    if (llm.view === null) return;
    const format = $('llm-api-format').value;
    const fields = llm.view.format_fields[format] || [];
    for (const el of document.querySelectorAll('[data-llm-field]')) el.hidden = !fields.includes(el.dataset.llmField);
    $('llm-wire-pane').hidden = !LLM_WIRE_PANE_FIELDS.some(name => fields.includes(name));
    $('llm-base-url').placeholder = llm.view.base_url_hints[format] || '';
    const effort = llm.view.choices.cli_effort[format] || [{ value: '', label: '既定（指定を付けない）' }];
    const before = $('llm-cli-effort').value;
    llmOptions($('llm-cli-effort'), effort);
    $('llm-cli-effort').value = effort.some(item => item.value === before) ? before : '';
    llmShowHttpWarning();
  };

  // http:// の警告（ADR-0017 決定4）。custom は送り先の URL を見る。CLI の形式は接続先を使わないので出さない
  const llmShowHttpWarning = () => {
    const warning = $('llm-http-warning');
    const format = $('llm-api-format').value;
    const url = (format === 'custom-http-json' ? $('llm-custom-url').value : $('llm-base-url').value).trim();
    if (llm.view === null || LLM_CLI_FORMATS.includes(format) || !/^http:\/\//i.test(url)) {
      warning.hidden = true;
      warning.textContent = '';
      return;
    }
    let host = url.slice(7).split(/[/?#]/)[0].replace(/^.*@/, '');
    host = host.startsWith('[') ? host.slice(0, host.indexOf(']') + 1) : host.split(':')[0];
    const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(host.toLowerCase());
    warning.textContent = loopback ? llm.view.http_warning : `${llm.view.http_warning}。${llm.view.http_remote_note}`;
    warning.hidden = false;
  };

  const llmFillEditor = editor => {
    $('llm-api-format').value = editor.api_format;
    llm.currentId = editor.id;
    $('llm-name').value = editor.name;
    $('llm-model').value = editor.model;
    $('llm-base-url').value = editor.base_url;
    llmApplyFormat();   // Thinking（深さ）の選択肢を、この形式のものにしてから値を入れる
    for (const [name, id] of Object.entries(LLM_WIRE_IDS)) $(id).value = editor.wire[name] === undefined ? '' : editor.wire[name];
    $('llm-editor-name').textContent = editor.name;
    llmShowHttpWarning();
  };

  const llmRenderList = view => {
    $('llm-profile-rows').replaceChildren(...view.profiles.map(row => {
      const tr = document.createElement('tr');
      tr.className = 'cp-llm-row';
      tr.setAttribute('aria-selected', row.selected ? 'true' : 'false');
      tr.dataset.id = row.id;
      const cell = document.createElement('td');
      cell.append(aiEl('div', 'cp-llm-row-title', row.title), aiEl('div', 'cp-llm-row-detail', row.detail));
      tr.append(cell);
      tr.addEventListener('click', () => llmSelect(row.id));
      return tr;
    }));
  };

  const llmRenderRoles = roles => {
    const choicesOf = (first, row) => {
      const items = [{ value: '', label: first }, ...roles.choices.map(item => ({ value: item.id, label: item.name }))];
      if (row.missing) items.push({ value: row.value, label: roles.missing_label });   // 消えたプロファイルを指していても、そのまま見せる（保存で消さない）
      return items;
    };
    llm.roleSelects = { roles: {}, parts: {} };
    const line = (store, key, id, label, first, row) => {
      const div = aiEl('div', 'cp-llm-role-row');
      const select = document.createElement('select');
      select.id = id;
      select.className = 'pilot-input';
      select.setAttribute('aria-label', label);
      llmOptions(select, choicesOf(first, row));
      select.value = row.value;
      store[key] = select;
      div.append(aiEl('span', '', label), select);
      return div;
    };
    $('llm-role-rows').replaceChildren(...roles.rows.map(row => line(llm.roleSelects.roles, row.role, `llm-role-${row.role}`, row.label, roles.main_option, row)));
    $('llm-part-rows').replaceChildren(...roles.parts.map(row => line(llm.roleSelects.parts, row.name, `llm-part-${row.name}`, `${row.label}（${row.role}）`, roles.part_default_option, row)));
    $('llm-roles-note').textContent = roles.note;
    $('llm-roles-warnings').hidden = roles.warnings.length === 0;
    $('llm-roles-warnings').textContent = roles.warnings.join('\n');
    if (roles.error !== '') sayTo('llm-roles-message', roles.error, true);
  };

  // 「上限」の区切り（REQ-62）：縛り方・上限の値・読める量・単価・為替。選べない縛り方は押せなくして、横に理由を出す。
  // 画面は要求（llm_limits_save）を作って結果を描くだけ。選べない縛り方は Python（core）でも断る
  const LLM_LIMIT_VALUE_LABELS = { yen: '月の上限（円。空欄は既定値）', tokens: '月の上限（入力＋出力のトークン数。空欄は既定値）', calls: '月の上限（呼び出し回数。空欄は既定値）', none: '', '': '' };
  const llmNumberText = value => (value === null || value === undefined ? '' : String(value));
  let llmLimitRadios = [];   // 縛り方の選択（作り直すたびに入れ替える）
  const llmLimitKind = () => {
    const checked = llmLimitRadios.find(radio => radio.checked);
    return checked === undefined ? '' : checked.value;
  };
  const llmLimitValueLabel = () => {
    const kind = llmLimitKind();
    $('llm-limits-value-label').textContent = LLM_LIMIT_VALUE_LABELS[kind] || '月の上限（上限の種類を選ぶと入力できます）';
    $('llm-limits-value').disabled = kind === '' || kind === 'none';
  };
  const llmRenderLimits = limits => {
    $('llm-limits-title').textContent = limits.title;
    $('llm-limits-note').hidden = !limits.note;
    $('llm-limits-note').textContent = limits.note;
    $('llm-limits-body').hidden = !limits.editable;
    if (!limits.editable) return;
    const p = limits.profile;
    $('llm-limits-tokens').textContent = p.tokens.text;
    $('llm-limits-price-text').textContent = p.price_text;
    const kinds = [{ kind: '', label: '自動（費用 → トークン数 → 回数の順に、使用可能なものを選択）', available: true, reason: null }, ...p.choices];
    const current = p.limit_kind_written ? p.limit_kind : '';
    llmLimitRadios = [];
    $('llm-limits-kinds').replaceChildren(...kinds.map(item => {
      const label = document.createElement('label');
      const kindText = `${item.label}${item.available ? '' : `（選べません：${item.reason}）`}`;
      label.className = kindText.length > 30 ? 'cp-check cp-check--wrap' : 'cp-check';   // 長い文（自動（費用 → トークン数 → …）など）は折り返す（REQ-88 件40）
      const input = document.createElement('input');
      input.type = 'radio';
      input.setAttribute('name', 'llm-limit-kind');
      input.value = item.kind;
      input.className = 'pilot-check';
      input.checked = item.kind === current;
      input.disabled = !item.available;   // 選べない縛り方は押せない
      input.dataset.limitKind = item.kind;
      input.addEventListener('change', () => {   // 同じ組の中で、1つだけ選ばれる
        for (const radio of llmLimitRadios) radio.checked = radio === input;
        // 縛り方を替えたら、月の上限の欄は、その縛り方の書いた値（無ければ空）に入れ替える。前の縛り方の数
        // （例：トークンの 2,000万）を、新しい縛り方（例：費用の円）の上限として保存しないため
        $('llm-limits-value').value = item.kind === '' || item.kind === 'none' ? '' : llmNumberText(p.written[item.kind]);
        llmLimitValueLabel();
      });
      llmLimitRadios.push(input);
      label.append(input, ` ${kindText}`);
      return label;
    }));
    const written = p.written;
    const shownKind = p.limit_kind_written ? p.limit_kind : '';
    $('llm-limits-value').value = shownKind === '' || shownKind === 'none' ? '' : llmNumberText(written[shownKind]);
    llmLimitValueLabel();
    $('llm-limits-context').value = llmNumberText(p.context.written);
    $('llm-limits-context-state').textContent = p.context.text;
    $('llm-limits-price-in').value = p.price !== null && p.price.source === 'user' ? llmNumberText(p.price.input_yen_per_million) : '';
    $('llm-limits-price-out').value = p.price !== null && p.price.source === 'user' ? llmNumberText(p.price.output_yen_per_million) : '';
    const noPrice = p.local_llm;   // 手元の LLM は単価 0。押せなくして、理由を出す
    $('llm-limits-price-in').disabled = noPrice;
    $('llm-limits-price-out').disabled = noPrice;
    $('llm-limits-price-note').textContent = noPrice ? 'ローカルの LLM は単価が 0 のため、単価を入力できません（費用は選べません）' : p.price_text;
    $('llm-limits-fx').value = p.yen_per_usd === limits.fx_default ? '' : llmNumberText(p.yen_per_usd);
    $('llm-limits-fx-note').textContent = `${limits.fx_note}（今：1ドル＝${p.yen_per_usd}円）`;
    $('llm-limits-usage').textContent = `このプロファイルの今月：${p.usage.line}`;
    $('llm-limits-pc-usage').textContent = p.usage.pc_line;
    if (p.problem) {
      $('llm-limits-note').hidden = false;
      $('llm-limits-note').textContent = `${p.problem}。上限の種類を選び直してください`;
    }
  };

  // 「PC 内の LLM」の印（REQ-72）。保護された設定：付ける（下げる向き）ときは確認の窓が開き、「変更する」を押すまで書かれない。
  // 外すときは確認なしで書かれる。画面は要求（protected_plan）を作って結果を描くだけ。文はすべて textContent で入れる
  const llmRenderLocal = local => {
    $('llm-local-title').textContent = local.title;
    $('llm-local-label').textContent = local.label;
    $('llm-local-help').textContent = local.help;
    $('llm-local').checked = local.effective;
    $('llm-local').disabled = !local.editable;
    $('llm-local-pending').hidden = !local.pending;
    $('llm-local-pending').textContent = local.pending ? local.pending_text : '';
    $('llm-local-note').hidden = !local.note;
    $('llm-local-note').textContent = local.note;
  };

  const llmRender = (view, keepEdits, withRoles = false) => {
    llm.view = view;
    $('llm-problem').hidden = view.error === null;
    $('llm-problem').textContent = view.error === null ? '' : view.error;
    $('llm-storage-note').hidden = !view.storage_note;
    $('llm-storage-note').textContent = view.storage_note;
    if (!llm.optionsReady) {
      llmOptions($('llm-api-format'), view.choices.format);
      llmOptions($('llm-auth-header'), view.choices.auth);
      llmOptions($('llm-custom-auth'), view.choices.custom_auth);
      llmOptions($('llm-thinking'), view.choices.thinking);
      llmOptions($('llm-new-template'), view.choices.template);
      $('llm-new-template').value = view.default_template;
      llm.optionsReady = true;
    }
    for (const id of ['llm-add', 'llm-duplicate', 'llm-delete', 'llm-export', 'llm-import', 'llm-key-save', 'llm-key-delete', 'llm-key-check', 'llm-check', 'llm-use']) $(id).disabled = view.error !== null;
    if (view.error !== null) {
      $('llm-profile-rows').replaceChildren();
      return;
    }
    // 保存は下の［保存］にまとめたので、上限・「機密情報を送付可能な LLM」・役割の選びかけは、入れ直す（キーの保存・接続テストなど）で消さない
    // （プロファイルを選び直すとき〈keepEdits が偽〉は、その別のプロファイルの値に替える）。消さなかったものは、読み込んだ値のまま（印が残る）
    const keepLimits = keepEdits && saverDirty(llmSavers.limits);
    const keepLocal = keepEdits && saverDirty(llmSavers.local);
    const typedLimits = keepLimits ? llmLimitsSnapshot() : null;
    const typedLocal = keepLocal ? llmLocalSnapshot() : null;
    llmRenderLimits(view.limits);
    llmRenderLocal(view.local);
    if (typedLimits !== null) llmApplyLimits(typedLimits);
    if (typedLocal !== null) $('llm-local').checked = typedLocal;
    llmRenderList(view);
    if (!keepEdits && view.editor !== null) llmFillEditor(view.editor);
    else llmApplyFormat();
    $('llm-key-state').textContent = view.key === null ? '' : view.key.text;
    $('llm-key-note').textContent = view.key_note;
    $('llm-use').textContent = view.editor !== null && view.editor.in_use ? '既定です' : '既定にする';
    $('llm-use').disabled = view.editor !== null && view.editor.in_use;
    // 役割の選びかけも消さない（選択肢はいつも作り直す。保存した直後〈withRoles〉は、保存した値に替える）
    const keepRoles = !withRoles && llm.roleSelects !== undefined && saverDirty(llmSavers.roles);
    const typedRoles = keepRoles ? llmRolesSnapshot() : null;
    llmRenderRoles(view.roles);
    if (typedRoles !== null) llmApplyRoles(typedRoles);
    // 読み込んだ値を覚える（これと今の値を比べて、変えたタブに印を付ける）
    if (!keepEdits) settingsBaseline.set('llm_profile', JSON.stringify(llmProfileSnapshot()));
    if (!keepLimits) settingsBaseline.set('llm_limits', JSON.stringify(llmLimitsSnapshot()));
    if (!keepLocal) settingsBaseline.set('llm_local', JSON.stringify(llmLocalSnapshot()));
    if (!keepRoles) settingsBaseline.set('llm_roles', JSON.stringify(llmRolesSnapshot()));
    refreshDirtyMarks();
  };

  settingsTabHooks.ai = () => {   // 「AI」タブを開いたとき：読むだけで、ファイルは作らない（読み直すのは、窓を開き直したとき）
    if (llm.view === null) loadLlm();
  };
  // 「音声入力」タブ（REQ-81 件20。AI タブから移した）を開いたとき：保存した値と、今使えるか（見つけた場所・部品の版）を読む。子プロセスは起こさない
  settingsTabHooks.voice = () => {
    if (!settingsBaseline.has('voice')) loadVoiceSettings();
    else refreshVoiceStatus();   // 打ちかけの値は消さず、今使えるかの行だけ読み直す
  };

  const loadLlm = async selected => {
    const result = await callApi(() => api().llm_profiles_view(selected === undefined ? llm.currentId : selected), 'LLM のプロファイルを読めませんでした');
    if (!result.ok) {
      llmSay(result.message, true);
      return;
    }
    llmRender(result.view, false);
  };

  // 取り込みの確認の一覧（REQ-91）：足す名前・形式・モデル・接続先。値はすべて textContent に入れる（HTML として解釈させない）。
  // 警告（http://）は別の要素で出す。一覧の無い確かめでは隠す
  const llmFillConfirmList = confirm => {
    const rowsEl = $('llm-confirm-rows');
    const footEl = $('llm-confirm-foot');
    const rows = Array.isArray(confirm.rows) ? confirm.rows : [];
    rowsEl.replaceChildren(...rows.map(row => {
      const item = document.createElement('li');
      const name = document.createElement('span');
      name.className = 'cp-llm-confirm-row-name';
      name.textContent = row.name;
      const detail = document.createElement('span');
      detail.className = 'cp-llm-confirm-row-line';
      detail.textContent = `形式：${row.format}　モデル：${row.model}`;
      const destination = document.createElement('span');
      destination.className = 'cp-llm-confirm-row-line';
      destination.textContent = `接続先：${row.destination}`;
      item.append(name, detail, destination);
      if (row.warning) {
        const warning = document.createElement('span');
        warning.className = 'cp-llm-confirm-row-line cp-lowering-warning';
        warning.textContent = row.warning;
        item.append(warning);
      }
      return item;
    }));
    rowsEl.hidden = rows.length === 0;
    const foot = Array.isArray(confirm.foot) ? confirm.foot : [];
    footEl.textContent = foot.join('\n');
    footEl.hidden = foot.length === 0;
  };

  // 確かめの窓（はい／いいえ・3択・送る／送らない）。押した答えの値を返す。Esc は、取りやめの答え（いいえ・キャンセル・送らない）
  const llmAsk = (confirm, changed) => new Promise(resolve => {
    const dialog = $('llm-confirm-dialog');
    $('llm-confirm-title').textContent = confirm.title;
    $('llm-confirm-body').textContent = confirm.body;
    $('llm-confirm-note').hidden = changed !== true;
    $('llm-confirm-note').textContent = changed === true ? '確認内容が変わったため、再度確認してください' : '';
    llmFillConfirmList(confirm);
    const escape = (confirm.choices.find(item => ['no', 'cancel', 'dont_send'].includes(item.value)) || confirm.choices[confirm.choices.length - 1]).value;
    let done = false;
    const finish = value => {
      if (done) return;
      done = true;
      dialog.removeEventListener('cancel', onCancel);
      if (dialog.open) dialog.close();
      resolve(value);
    };
    const onCancel = event => {
      event.preventDefault();
      finish(escape);
    };
    dialog.addEventListener('cancel', onCancel);
    const buttons = confirm.choices.map(item => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = `pilot-button ${item.value === confirm.focus ? 'pilot-button--primary' : 'pilot-button--secondary'}`;
      button.dataset.value = item.value;
      button.textContent = item.label;
      button.addEventListener('click', () => finish(item.value));
      return button;
    });
    $('llm-confirm-buttons').replaceChildren(...buttons);
    dialog.showModal();
    const first = buttons.find(button => button.dataset.value === confirm.focus);
    if (first !== undefined) first.focus();   // 最初のフォーカスは、Python が決めた安全なほう（3択は「新しいプロファイルとして保存」）
  });

  const llmCheckLine = (text, ok) => {
    const el = $('llm-check-result');
    el.textContent = text;
    el.className = ok === false ? 'cp-prompt-line cp-cred-message-error' : 'cp-prompt-line';
  };

  // Python の返事を描く。確かめがあれば窓を出し、押した答えを返して、その返事をまた描く
  // 返り値は { ok, cancelled, message }（まとめた［保存］が、止めるかを決めるために見る。ok は、そのまま続けてよいか）
  const llmApply = async result => {
    if (!result.ok) {
      llmSay(result.message, true);
      return { ok: false, cancelled: false, message: result.message };
    }
    if (result.clear_key === true) $('llm-key-input').value = '';
    if (result.check_line !== undefined) {
      llmCheckLine(result.check_line, result.check_ok);
      llm.sending = result.sending === true;
      $('llm-check').disabled = llm.sending;
    }
    if (result.confirm !== undefined) {
      const confirm = result.confirm;
      if (result.view !== undefined) llmRender(result.view, false);   // 書き換えてから次の確かめへ進んだとき（書き出し・取り込み）：先に一覧を読み直す
      const choice = await llmAsk(confirm, result.changed);
      if (confirm.kind === 'key_replace') {
        if (choice === 'yes') {
          return llmApply(await callApi(() => api().llm_key_save(llm.currentId, $('llm-key-input').value, confirm.token)));
        }
        $('llm-key-input').value = '';
        await callApi(() => api().llm_profile_answer(confirm.token, 'no'));
        return { ok: false, cancelled: true, message: '' };
      }
      const answered = await llmApply(await callApi(() => api().llm_profile_answer(confirm.token, choice, llmTyped())));
      const cancelled = ['no', 'cancel', 'dont_send'].includes(choice);
      return { ok: answered.ok && !cancelled, cancelled: answered.cancelled || cancelled, message: answered.message };
    }
    if (result.view !== undefined) llmRender(result.view, result.keep_edits === true);
    if (result.message) llmSay(result.message, result.message_ok === false);
    else if (result.view !== undefined) llmSay('');
    if (result.focus === 'name') {
      $('llm-name').focus();
      $('llm-name').select();
    }
    return { ok: result.message_ok !== false, cancelled: false, message: result.message || '' };
  };

  const llmCall = async call => {
    if (llm.view === null) return { ok: true, cancelled: false, message: '' };
    return llmApply(await callApi(call));
  };

  // 上限・「機密情報を送付可能な LLM」の印は、プロファイルごとの値。選びかけがあるまま別のプロファイルへ移ると消えるので、先に聞く
  // （プロファイルの欄の選びかけは、Python が聞く）
  const llmGuardPerProfileEdits = async () => {
    if (!saverDirty(llmSavers.limits) && !saverDirty(llmSavers.local)) return true;
    const choice = await llmAsk({
      title: '保存していない変更', body: '上限、または「機密情報を送付可能な LLM」に保存していない変更があります。変更を捨てて、続けますか？',
      choices: [{ value: 'yes', label: '捨てて続ける' }, { value: 'no', label: 'キャンセル' }], focus: 'no'
    });
    return choice === 'yes';
  };
  const llmSelect = async id => {
    if (id === llm.currentId) return;
    if (!await llmGuardPerProfileEdits()) return;
    return llmCall(() => api().llm_profile_select(llm.currentId, llmTyped(), id));
  };

  $('llm-api-format').addEventListener('change', llmApplyFormat);
  $('llm-base-url').addEventListener('input', llmShowHttpWarning);
  $('llm-custom-url').addEventListener('input', llmShowHttpWarning);
  // ［新規作成］：押すと、その場で種類を選ぶ小さな画面を出す（REQ-81 件19）。［作成］で、選んだ種類のまま新規作成の口を呼ぶ
  // （保存していない変更があるときの3択は、今までどおり Python が聞く）
  const llmNewDialog = $('llm-new-dialog');
  $('llm-add').addEventListener('click', async () => {
    if (llm.view === null || llm.view.error !== null) return;
    if (!await llmGuardPerProfileEdits()) return;
    $('llm-new-template').value = llm.view.default_template;
    llmNewDialog.showModal();
    $('llm-new-template').focus();
  });
  $('llm-new-cancel').addEventListener('click', () => llmNewDialog.close());
  llmNewDialog.addEventListener('cancel', event => {
    event.preventDefault();
    llmNewDialog.close();
  });
  $('llm-new-create').addEventListener('click', () => {
    const template = $('llm-new-template').value;
    llmNewDialog.close();
    llmCall(() => api().llm_profile_add(llm.currentId, llmTyped(), template));
  });
  $('llm-duplicate').addEventListener('click', async () => {
    if (!await llmGuardPerProfileEdits()) return;
    llmCall(() => api().llm_profile_duplicate(llm.currentId, llmTyped()));
  });
  $('llm-delete').addEventListener('click', () => llmCall(() => api().llm_profile_delete(llm.currentId)));
  // ［書き出す…］［取り込む…］（REQ-91）：ファイルの場所は Python が OS の窓で選ぶ（ここからパスは渡さない）。API キーは入らない。
  // 保存していない変更があるときの3択・確かめの窓は Python が返す
  $('llm-export').addEventListener('click', async () => {
    if (llm.view === null || llm.view.error !== null) return;
    if (!await llmGuardPerProfileEdits()) return;   // 書き換えた後の一覧の描き直しで、上限・印の打ちかけが消えるため、先に聞く
    llmCall(() => api().llm_profiles_export(llm.currentId, llmTyped()));
  });
  $('llm-import').addEventListener('click', async () => {
    if (llm.view === null || llm.view.error !== null) return;
    if (!await llmGuardPerProfileEdits()) return;
    llmCall(() => api().llm_profiles_import(llm.currentId, llmTyped()));
  });
  $('llm-use').addEventListener('click', () => llmCall(() => api().llm_profile_use(llm.currentId, llmTyped())));
  $('llm-check').addEventListener('click', () => llmCall(() => api().llm_check(llm.currentId, llmTyped())));
  // 「機密情報を送付可能な LLM」の印（REQ-72）は、［保存］のときに安全の設定と一緒に保存する（下げる向きなら確認の画面が1回出る）。ここでは欄を変えるだけ
  $('llm-local').addEventListener('change', () => {
    const local = llm.view === null ? null : llm.view.local;
    if (local === null || !local.editable) $('llm-local').checked = !$('llm-local').checked;
  });
  $('llm-key-save').addEventListener('click', () => llmCall(() => api().llm_key_save(llm.currentId, $('llm-key-input').value)));
  $('llm-key-delete').addEventListener('click', () => llmCall(() => api().llm_key_delete(llm.currentId)));
  $('llm-key-check').addEventListener('click', () => llmCall(() => api().llm_key_check(llm.currentId)));
  $('llm-choose-cli').addEventListener('click', async () => {
    const result = await callApi(() => api().llm_choose_cli($('llm-cli-path').value));
    if (!result.ok) llmSay(result.message, true);
    else if (result.path) {
      $('llm-cli-path').value = result.path;
      refreshDirtyMarks();
    }
  });
  // CLI のパスの［確認］（REQ-81 件14）：空欄なら PATH とよくある入れ場所から探し、入っていればその場所で、CLI が動くか（版が取れるか）を出す。何も書かない
  const llmCliCheckLine = (text, ok) => {
    $('llm-cli-check-result').textContent = text;
    $('llm-cli-check-result').className = ok === false ? 'cp-prompt-line cp-cred-message-error' : 'cp-prompt-line cp-setting-note';
  };
  $('llm-cli-check').addEventListener('click', async () => {
    llmCliCheckLine('確認中…', true);
    $('llm-cli-check').disabled = true;
    try {
      const result = await callApi(() => api().llm_cli_check($('llm-api-format').value, $('llm-cli-path').value), 'CLI を確認できませんでした');
      if (!result.ok) llmCliCheckLine(result.message, false);
      else llmCliCheckLine(result.cli_line, result.cli_ok);
    } finally {
      $('llm-cli-check').disabled = false;
    }
  });

  // まとめた［保存］に登録する AI タブの4つ（保存する順：プロファイルの欄 → 上限 → 役割ごとのプロファイル。「機密情報を送付可能な LLM」は、最後に安全の設定と一緒）
  const llmUsable = () => llm.view !== null && llm.view.error === null;
  const llmProfileSnapshot = () => (llmUsable() && llm.view.editor !== null ? llmTyped() : null);
  const llmLimitsSnapshot = () => (llmUsable() && llm.view.limits.editable ? {
    limit_kind: llmLimitKind(), limit_value: $('llm-limits-value').value, context_tokens: $('llm-limits-context').value,
    price_input: $('llm-limits-price-in').value, price_output: $('llm-limits-price-out').value, yen_per_usd: $('llm-limits-fx').value
  } : null);
  const llmApplyLimits = typed => {   // 選びかけの上限の欄を、そのまま戻す（欄を作り直したあと）
    for (const radio of llmLimitRadios) radio.checked = radio.value === typed.limit_kind && !radio.disabled;
    $('llm-limits-value').value = typed.limit_value;
    $('llm-limits-context').value = typed.context_tokens;
    $('llm-limits-price-in').value = typed.price_input;
    $('llm-limits-price-out').value = typed.price_output;
    $('llm-limits-fx').value = typed.yen_per_usd;
    llmLimitValueLabel();
  };
  const llmRolesSnapshot = () => {
    if (!llmUsable() || llm.roleSelects === undefined) return null;
    const values = store => Object.fromEntries(Object.entries(store).map(([name, select]) => [name, select.value]));
    return { roles: values(llm.roleSelects.roles), parts: values(llm.roleSelects.parts) };
  };
  const llmApplyRoles = typed => {   // 選びかけの役割を、そのまま戻す（選択肢を作り直したあと。選択肢に無い値は戻さない）
    const put = (store, values) => {
      for (const [name, value] of Object.entries(values)) {
        const select = store[name];
        if (select !== undefined && Array.from(select.options).some(option => option.value === value)) select.value = value;
      }
    };
    put(llm.roleSelects.roles, typed.roles);
    put(llm.roleSelects.parts, typed.parts);
  };
  const llmLocalSnapshot = () => (llmUsable() && llm.view.local.editable ? $('llm-local').checked : null);
  const llmStillSame = id => llm.currentId === id;   // 「新しいプロファイルとして保存」を選ぶと、見ているプロファイルが替わる
  // プロファイルを保存すると、AI タブの欄が保存済みの値で読み直される（上限・「機密情報を送付可能な LLM」の打ちかけが消える）。
  // 同じプロファイルのままなら、保存の前に控えた打ちかけの値を欄に戻す（比べる基準は保存済みの値のまま。あとの保存が失敗・取りやめになっても、印が残る）
  const llmRestoreTyped = typed => {
    if (!llmUsable()) return;
    const limits = typed.get('llm_limits');
    if (limits !== undefined && limits !== null && llm.view.limits.editable) llmApplyLimits(limits);
    const local = typed.get('llm_local');
    if (local !== undefined && local !== null && llm.view.local.editable) $('llm-local').checked = local;
    refreshDirtyMarks();
  };
  llmSavers.profile = registerSaver({
    key: 'llm_profile', tab: 'ai', snapshot: llmProfileSnapshot,
    save: async () => llmCall(() => api().llm_profile_save(llm.currentId, llmTyped()))
  });
  llmSavers.limits = registerSaver({
    key: 'llm_limits', tab: 'ai', snapshot: llmLimitsSnapshot,
    save: async typed => {
      if (!llmUsable() || !llm.view.limits.editable) return { ok: true };
      const result = await llmCall(() => api().llm_limits_save(llm.currentId, typed));
      return result;
    }
  });
  llmSavers.roles = registerSaver({
    key: 'llm_roles', tab: 'ai', snapshot: llmRolesSnapshot,
    save: async typed => {
      if (!llmUsable() || llm.view.roles.error !== '') return { ok: true };
      const parts = {};
      for (const [name, value] of Object.entries(typed.parts)) if (value) parts[name] = value;
      const result = await callApi(() => api().llm_roles_save({ fast: typed.roles.fast, strong: typed.roles.strong, parts }));
      sayTo('llm-roles-message', result.message, !result.ok);
      if (result.ok && result.view !== undefined) llmRender(result.view, true, true);   // 入れた値（プロファイルの欄）は残し、役割の欄だけ読み直す
      return { ok: result.ok, message: result.message };
    }
  });
  // 「機密情報を送付可能な LLM」は、安全の設定（下の saveSafety）が、同じ変更の計画に入れて保存する
  llmSavers.local = registerSaver({ key: 'llm_local', tab: 'ai', snapshot: llmLocalSnapshot, save: async () => ({ ok: true }), viaSafety: true });
  settingsDialog.addEventListener('close', () => {   // 窓を閉じたら、打ちかけのキーを捨て、次に開いたときに読み直す
    $('llm-key-input').value = '';
    llm.view = null;
  });
  // 接続テストの結果（別のスレッドが1回送って返す。送っている間は、結果の行が「送っています…」）
  const llmCheckDone = event => {
    llm.sending = false;
    $('llm-check').disabled = llm.view === null || llm.view.error !== null;
    llmCheckLine(event.line, event.ok);
    // 確かめた結果（トークン数・単価・選べる縛り方）が変わるので、「上限」の欄を読み直す（入れかけの値は残す）
    if (llm.view !== null && llm.view.error === null && event.profile_id === llm.currentId) {
      const id = llm.currentId;
      callApi(() => api().llm_profiles_view(id)).then(result => {
        // 答えを待つ間に窓を閉じた・別のプロファイルを選び直した：古い中身で描かない
        if (result.ok && settingsDialog.open && llm.view !== null && llm.currentId === id) llmRender(result.view, true);
      });
    }
  };

  // 「安全」のタブの全体の既定の LLM プロファイル（REQ-70）：いちばん上のフォルダの既定。フォルダの設定が「親フォルダから継承」のまま上まで行ったときに使う。
  // 保存は他の安全の設定と同じ道（確認の窓・監査ログ）。広げるとき（選択・すべて）は確認の窓が出る
  const LLM_DEFAULT_SETTING = 'safety.llm_profiles_default';
  const settingsLlmBoxes = new Map();   // プロファイルの ID → checkbox
  let settingsLlmKnown = new Map();
  const updateLlmDefault = () => {
    const mode = $('settings-llm-default').value;
    $('settings-llm-list').hidden = mode !== 'list';
    $('settings-llm-warning').hidden = mode !== 'all';
  };
  $('settings-llm-default').addEventListener('change', updateLlmDefault);
  const renderLlmDefault = (row, choices) => {
    settingsLlmBoxes.clear();
    settingsLlmKnown = new Map(choices.map(profile => [profile.id, profile.name]));
    const value = row.value;
    if (Array.isArray(value)) for (const id of value) if (!settingsLlmKnown.has(id)) settingsLlmKnown.set(id, id);
    $('settings-llm-list').replaceChildren(...[...settingsLlmKnown.entries()].map(([id, name]) => {
      const label = document.createElement('label');
      label.className = 'cp-check';
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.className = 'pilot-check';
      box.checked = Array.isArray(value) && value.includes(id);
      settingsLlmBoxes.set(id, box);
      const text = document.createElement('span');
      text.textContent = ` ${name}`;
      label.append(box, text);
      return label;
    }));
    $('settings-llm-default').value = Array.isArray(value) ? 'list' : value;
    updateLlmDefault();
    const show = item => llmText(item, settingsLlmKnown);
    $('settings-note-llm').textContent = `現在の値：${show(row.value)}`
      + (row.pending ? `。設定ファイルの値は「${show(row.file)}」ですが、画面で確認するまで適用されません` : !sameLlm(row.file, row.value) ? `。設定ファイルの値は「${show(row.file)}」です。安全側の「${show(row.value)}」で動作しています` : '');
    $('settings-note-llm').className = row.pending ? 'cp-prompt-line cp-setting-note cp-setting-note-pending' : 'cp-prompt-line cp-setting-note';
  };

  const loadSettings = async () => {
    const result = await callApi(() => api().settings_view(), '設定を読めませんでした');
    // 読めないとき：表示とキー・接続・端末ログ・安全は、読み込んだ値の記録が無いので保存の対象にならない。AI・音声入力の保存（別のファイル）は、できる
    if (!result.ok) {
      settingsRows = null;
      settingsSay(result.message, true);
      showSettingsProblem(result.message);
      return;
    }
    if (Array.isArray(result.font_choices)) fontChoices = result.font_choices;   // REQ-70：その PC の等幅のフォント（初めて聞いたときに Python が OS から集める）
    // 保存していない変更がある欄は、読み直しで消さない（［この値を使う］などで読み直しても、打ちかけは残す）。読み込んだ値は、変えていないものだけ覚え直す
    const saverOf = key => settingsSavers.find(item => item.key === key);
    const wasDirty = Object.fromEntries(['display', 'connect', 'log', 'safety', 'update'].map(key => [key, saverDirty(saverOf(key))]));   // 読み直す前に見ておく
    const safetyTyped = wasDirty.safety ? safetySnapshot() : null;   // 欄を作り直す前に、打ちかけの値を控える
    if (!wasDirty.display) fillDisplay(result.display);
    if (!wasDirty.connect) fillExtra(result.comfort_extra, 'connect');
    if (!wasDirty.log) fillExtra(result.comfort_extra, 'log');
    settingsStages = result.stages;
    settingsRows = Object.fromEntries(result.safety.map(row => [row.setting, row]));
    $('settings-auto-accept').checked = settingsRows['safety.host_key_auto_accept'].value === true;
    setNote('settings-note-auto', settingsRows['safety.host_key_auto_accept'], boolText);
    const llmRow = settingsRows[LLM_DEFAULT_SETTING];
    $('settings-llm-default-row').hidden = llmRow === undefined;   // この項目を返さない古い返事のときは、欄を出さない（保存にも含めない）
    if (llmRow !== undefined) renderLlmDefault(llmRow, Array.isArray(result.profile_choices) ? result.profile_choices : []);
    if (safetyTyped !== null) applySafety(safetyTyped);   // 打ちかけの安全の設定は、そのまま戻す
    const problems = [result.audit_problem, result.detection_error].filter(text => text);
    showSettingsProblem(problems.join('\n'));
    settingsManualEdits = result.manual_edits.length;
    renderEdits('settings-edits', 'settings-edits-title', result.manual_edits, settingsSay, afterSettingsChange);
    for (const key of ['display', 'connect', 'log', 'safety']) if (!wasDirty[key]) markClean(key);   // 打ちかけの欄は、読み込んだ値の記録を替えない（印も残る）
    if (result.update !== undefined && result.update !== null && !wasDirty.update) {   // REQ-89：「更新」タブ（値が無い古い返事のときは何もしない）
      updateFill(result.update);
      markClean('update');
    }
  };

  const afterSettingsChange = async () => {
    await loadSettings();
    await refreshSettingsButton();
    if (typeof loadAiStage === 'function') loadAiStage();   // 承認モードは AI の欄の入力欄のそばにある（手での書き換えを確かめた後などに、選択を合わせる。REQ-86）
  };

  // ふだんは「表示とキー」のタブで開く。帯の「設定を開く」から（引数が click の知らせ）開くときと、確かめ待ちの設定があるときは「安全」のタブで開く
  const openSettings = async from => {
    settingsSay('');
    const toSafety = from instanceof Event;
    showSettingsTab(toSafety ? 'safety' : 'display');
    if (!settingsDialog.open) settingsDialog.showModal();
    await loadSettings();
    if (!toSafety && settingsManualEdits > 0) showSettingsTab('safety');
  };
  // 設定の窓を、決まったタブで開く（資格情報・登録コマンドの入口）
  settingsDialog.addEventListener('close', () => refreshOpenAi());   // 全体の既定・手での書き換えの確認で、LLM の許可が変わったかもしれない
  const openSettingsOn = name => {
    settingsSay('');
    showSettingsTab(name);
    if (!settingsDialog.open) settingsDialog.showModal();
    loadSettings();
  };
  $('settings-open').addEventListener('click', () => openSettings());
  bandSettings.addEventListener('click', openSettings);
  settingsDialog.addEventListener('close', () => {   // 閉じたら、読み込んだ値の記録と印を捨てる（次に開いたときに読み直す）
    settingsBaseline.clear();
    refreshDirtyMarks();
    settingsResult('');
  });
  settingsDialog.addEventListener('close', () => {   // 「認証情報」「登録コマンド」の打ちかけ（パスワードも）を、閉じたら捨てる
    closeCredDialog();
    clearCommandForm();
  });

  // 「安全」のタブ（SSH ホストキーの自動受け入れ・全体の既定の LLM プロファイル）の、今の欄の値と、そのまま戻す処理
  const safetySnapshot = () => {
    if (settingsRows === null) return null;
    const mode = $('settings-llm-default').value;
    return {
      auto: $('settings-auto-accept').checked, llm_mode: mode,
      llm_ids: mode === 'list' ? [...settingsLlmBoxes.entries()].filter(([, box]) => box.checked).map(([id]) => id).sort() : []
    };
  };
  const applySafety = typed => {
    $('settings-auto-accept').checked = typed.auto;
    $('settings-llm-default').value = typed.llm_mode;
    for (const [id, box] of settingsLlmBoxes.entries()) box.checked = typed.llm_ids.includes(id);
    updateLlmDefault();
  };
  const safetySaver = registerSaver({ key: 'safety', tab: 'safety', snapshot: safetySnapshot, save: async () => ({ ok: true }), viaSafety: true });

  // 安全の設定（SSH ホストキー・全体の既定の LLM）と「機密情報を送付可能な LLM」の印は、1つの変更の計画にまとめて頼む。
  // 安全性を下げる変更があれば、確認の画面が1回だけ出る（取りやめたら、どれも書かれない）。監査ログにも1回で残る
  const saveSafety = async (typed, localInfo) => {
    const changes = [];
    const safety = typed.get('safety');
    if (safety !== undefined && settingsRows !== null) {
      const add = (setting, value) => {
        if (value !== settingsRows[setting].value) changes.push({ place: 'config.toml', setting, value });
      };
      add('safety.host_key_auto_accept', safety.auto);
      if (settingsRows[LLM_DEFAULT_SETTING] !== undefined) {
        let llmValue = safety.llm_mode;
        if (safety.llm_mode === 'list') {
          llmValue = safety.llm_ids;
          if (llmValue.length === 0) {
            const message = '「選択したプロファイルのみ」の場合は、1つ以上選択してください。AI を使用しない場合は「許可しない」を選びます';
            settingsSay(message, true);
            return { ok: false, message };
          }
        }
        if (!sameLlm(settingsRows[LLM_DEFAULT_SETTING].value, llmValue)) {
          changes.push({ place: 'config.toml', setting: LLM_DEFAULT_SETTING, value: llmValue });
        }
      }
    }
    const local = typed.get('llm_local');
    if (local !== undefined && localInfo !== null && local !== localInfo.effective) {
      changes.push({ place: localInfo.place, setting: localInfo.setting, value: local });
    }
    if (changes.length === 0) return { ok: true, nothing: true };
    const outcome = await submitProtected({ mode: 'set', changes }, settingsSay, async () => {
      settingsBaseline.delete('safety');   // 書いたので、読み直した値を新しい基準にする
      await afterSettingsChange();
      if (llmUsable()) {
        settingsBaseline.delete('llm_local');
        await loadLlm(llm.currentId);
      }
    });
    if (outcome === 'applied') return { ok: true };
    return { ok: false, cancelled: outcome === 'cancelled', message: outcome === 'cancelled' ? '安全の設定の変更は取りやめました' : '安全の設定を保存できませんでした' };
  };

  // ［保存］：変えたものだけを、決まった順に保存する。途中で失敗したり、確認で取りやめたりしたら、そこで止める
  // （保存できたタブの印は消え、止まったタブは印を残してそのタブを開き、理由を出す）
  const settingsResult = (text, isError = false) => sayTo('settings-save-result', text, isError);
  const SETTINGS_SAVE_ORDER = ['display', 'connect', 'log', 'llm_profile', 'llm_limits', 'llm_roles', 'voice', 'update'];
  let settingsSaving = false;
  const settingsLabelOf = tab => settingsTabLabels[tab] || tab;
  const saveAllSettings = async () => {
    if (settingsSaving) return false;
    refreshDirtyMarks();   // 表示名を控える
    const pending = settingsSavers.filter(saver => saver.draft !== true && saverDirty(saver));
    const drafts = settingsSavers.filter(saver => saver.draft === true && saverDirty(saver)).map(saver => saver.tab);
    // 「認証情報」「登録コマンド」の打ちかけは、ここでは登録しない。ほかを保存した後に、そのタブを開いて知らせる（REQ-94 件13）
    const stopAtDraft = () => {
      if (drafts.length === 0) return true;
      showSettingsTab(drafts[0]);
      refreshDirtyMarks();
      const saved = pending.length > 0 ? 'ほかの設定は保存しました。' : '';
      settingsResult(`${saved}${drafts.map(settingsLabelOf).join('・')}に、入力したままの内容があります。タブの中の［追加］か［変更］を押すと登録されます（この［保存］では登録しません）`, true);
      return false;
    };
    if (pending.length === 0) {
      if (drafts.length > 0) return stopAtDraft();
      settingsResult('変更された設定はありません');
      return true;
    }
    settingsSaving = true;
    $('settings-save-all').disabled = true;
    settingsResult('保存中…');
    try {
      const typed = new Map(pending.map(saver => [saver.key, saver.snapshot()]));   // 先に全部の値を集める（プロファイルを保存すると、AI タブの欄が読み直されるため）
      const localInfo = llmUsable() && llm.view.local.editable ? llm.view.local : null;
      const startId = llm.currentId;
      const stop = (tab, outcome, what) => {
        showSettingsTab(tab);
        refreshDirtyMarks();
        const reason = outcome.message ? `：${outcome.message}` : '';
        settingsResult(outcome.cancelled === true ? `${settingsLabelOf(tab)}の保存を取りやめました（取りやめたタブの変更は残っています）` : `${settingsLabelOf(tab)}の${what}を保存できませんでした${reason}`, outcome.cancelled !== true);
        return false;
      };
      for (const key of SETTINGS_SAVE_ORDER) {
        const saver = pending.find(item => item.key === key);
        if (saver === undefined) continue;
        const outcome = await saver.save(typed.get(key));
        if (!outcome.ok) {
          if (key === 'llm_profile' && llmStillSame(startId)) llmRestoreTyped(typed);   // 保存できなかった（取りやめを含む）：打ちかけの上限・印を残す
          return stop(saver.tab, outcome, key === 'llm_limits' ? '上限' : key === 'llm_roles' ? '役割の設定' : '設定');
        }
        markClean(key);
        if (key === 'llm_profile') {
          if (!llmStillSame(startId)) {   // 「新しいプロファイルとして保存」で、見ているプロファイルが替わった：上限・印・安全の設定は、元のプロファイルの値なので、ここで止める
            // 止めるかは、まだ保存していないもので見る（このあとに保存する上限・役割・音声入力と、安全・印）。先に保存し終えた表示とキーなどは数えない
            const afterProfile = SETTINGS_SAVE_ORDER.slice(SETTINGS_SAVE_ORDER.indexOf('llm_profile') + 1);
            const REST_NAMES = { llm_limits: '上限', llm_roles: '役割の設定', voice: '音声入力', update: '更新', safety: '安全', llm_local: '「機密情報を送付可能な LLM」のチェック' };
            const rest = pending.filter(item => afterProfile.includes(item.key) || item.viaSafety === true).map(item => REST_NAMES[item.key]);
            if (rest.length > 0) {
              showSettingsTab('ai');
              refreshDirtyMarks();
              settingsResult(`新しいプロファイルとして保存しました。見ているプロファイルが替わったため、残りの設定（${rest.join('・')}）は保存していません。確認して、もう一度［保存］を押してください`);
              return false;
            }
          } else {
            llmRestoreTyped(typed);
          }
        }
      }
      if (pending.some(item => item.viaSafety === true)) {
        const outcome = await saveSafety(typed, localInfo);   // （プロファイルが替わったときは、上で止まっている）
        const safetyTab = pending.some(item => item.key === 'safety') ? 'safety' : 'ai';
        if (!outcome.ok) return stop(safetyTab, outcome, '安全の設定');
        markClean('safety');
        markClean('llm_local');
      }
      const tabs = [...new Set(pending.map(item => item.tab))].map(settingsLabelOf);
      settingsResult(`保存しました（${tabs.join('・')}）`);
      return stopAtDraft();
    } finally {
      settingsSaving = false;
      $('settings-save-all').disabled = false;
      refreshDirtyMarks();
    }
  };
  $('settings-save-all').addEventListener('click', () => saveAllSettings());

  // 閉じるとき（［閉じる］・Esc）：保存していない変更があれば、小さな画面で知らせる。初めのフォーカスは［キャンセル］
  const settingsUnsavedDialog = $('settings-unsaved-dialog');
  const requestCloseSettings = () => {
    refreshDirtyMarks();
    const tabs = dirtyTabs();
    if (tabs.length === 0) {
      settingsDialog.close();
      return;
    }
    $('settings-unsaved-text').textContent = `保存していない変更があります：${tabs.map(settingsLabelOf).join('・')}`;
    if (!settingsUnsavedDialog.open) settingsUnsavedDialog.showModal();
    $('settings-unsaved-cancel').focus();
  };
  $('settings-close').addEventListener('click', requestCloseSettings);
  settingsDialog.addEventListener('cancel', event => {
    event.preventDefault();
    requestCloseSettings();
  });
  $('settings-unsaved-cancel').addEventListener('click', () => settingsUnsavedDialog.close());
  settingsUnsavedDialog.addEventListener('cancel', event => {
    event.preventDefault();
    settingsUnsavedDialog.close();
  });
  $('settings-unsaved-discard').addEventListener('click', () => {
    settingsUnsavedDialog.close();
    settingsDialog.close();
  });
  $('settings-unsaved-save').addEventListener('click', async () => {
    settingsUnsavedDialog.close();
    if (await saveAllSettings()) settingsDialog.close();   // 全部保存できたときだけ閉じる（止まったら、止まったタブを開いたまま残る）
  });

  // ---- 設定の画面を、メインウィンドウの中で動かす・最大化する（REQ-81 件15）
  // 見出しの帯（settings-titlebar）をドラッグすると動く（pointer の入力）。帯がメインウィンドウからはみ出さないように止め、ウィンドウの大きさが変わったときも押し戻す。
  // 右端の［最大化］（最大化中は［元に戻す］）か、見出しのダブルクリックで、最大化と元に戻すを切り替える。最大化している間は動かせない。
  // 位置と最大化の状態は、アプリを開いている間は覚える（閉じて開き直しても、そのまま）
  const makeDialogMovable = (dialog, bar, button) => {
    const state = { maximized: false, x: null, y: null };
    let drag = null;
    const size = () => {
      const rect = dialog.getBoundingClientRect();
      return { width: rect.width, height: rect.height, left: rect.left, top: rect.top };
    };
    const clampPosition = (x, y) => {
      const box = size();
      const maxX = Math.max(0, window.innerWidth - box.width);
      const maxY = Math.max(0, window.innerHeight - box.height);
      return { x: Math.min(Math.max(0, x), maxX), y: Math.min(Math.max(0, y), maxY) };
    };
    const apply = () => {
      const moved = !state.maximized && state.x !== null;
      dialog.classList.toggle('cp-dialog-maximized', state.maximized);
      dialog.classList.toggle('cp-dialog-moved', moved);
      dialog.style.left = moved ? `${state.x}px` : '';
      dialog.style.top = moved ? `${state.y}px` : '';
      const label = state.maximized ? '元に戻す' : '最大化';   // ボタンはアイコン（文字は書かない）。名前は aria-label と title で伝える（REQ-88 件37）
      button.setAttribute('aria-label', label);
      button.setAttribute('title', label);
      button.setAttribute('aria-pressed', state.maximized ? 'true' : 'false');
    };
    const toggle = () => {
      state.maximized = !state.maximized;
      apply();
    };
    button.addEventListener('click', toggle);
    bar.addEventListener('dblclick', event => {
      if (button.contains(event.target)) return;   // アイコンの上でも、ボタンの押下として扱う（帯のダブルクリックにしない）
      toggle();
    });
    bar.addEventListener('pointerdown', event => {
      if (state.maximized || button.contains(event.target) || (typeof event.button === 'number' && event.button !== 0)) return;
      const box = size();
      drag = { pointer: event.pointerId, startX: event.clientX, startY: event.clientY, left: state.x === null ? box.left : state.x, top: state.y === null ? box.top : state.y };
      if (typeof bar.setPointerCapture === 'function' && event.pointerId !== undefined) bar.setPointerCapture(event.pointerId);
    });
    bar.addEventListener('pointermove', event => {
      if (drag === null || (event.pointerId !== undefined && drag.pointer !== undefined && event.pointerId !== drag.pointer)) return;
      const next = clampPosition(drag.left + event.clientX - drag.startX, drag.top + event.clientY - drag.startY);
      state.x = next.x;
      state.y = next.y;
      apply();
    });
    const endDrag = () => { drag = null; };
    bar.addEventListener('pointerup', endDrag);
    bar.addEventListener('pointercancel', endDrag);
    window.addEventListener('resize', () => {   // ウィンドウが小さくなったとき、はみ出した分を押し戻す
      if (state.x === null || state.maximized) return;
      const next = clampPosition(state.x, state.y);
      state.x = next.x;
      state.y = next.y;
      apply();
    });
    return state;
  };
  makeDialogMovable(settingsDialog, $('settings-titlebar'), $('settings-maximize'));

  // ---- 設定の書き出し・取り込み（「保存」のタブ。REQ-32）
  // 合言葉は takeSecret で読んだらすぐ欄を空にし、Python へ渡すだけ（覚えない・文字にも残さない）。文字はすべて textContent で入れる。
  // 書き出し：入れるものを選び、暗号化（既定）なら合言葉を2回、暗号化しないなら「中身がそのまま読めます」を確かめて、書き出す。
  // 取り込み：ファイルを選んで「中身を見る」（何も書かない）→「取り込む」。確認が要るとき（保護された設定が変わる・ホスト鍵の記録を足す）は、
  // 下げる変更と同じ確認の窓を通して、そこで押した「取り込む」だけが書く。
  const storageSay = (id, text, isError = false) => sayTo(id, text, isError);
  const storageKinds = () => Array.from(document.querySelectorAll('[data-storage-kind]')).filter(box => box.checked).map(box => box.dataset.storageKind);

  const updateStorageForm = () => {
    const passwords = $('storage-kind-passwords');
    const credentials = $('storage-kind-credentials');
    passwords.disabled = !credentials.checked;   // パスワードは、資格情報を入れるときだけ入れられる
    if (!credentials.checked) passwords.checked = false;
    $('storage-password-note').hidden = !passwords.checked;
    const encrypt = $('storage-encrypt').checked;
    $('storage-passphrase-box').hidden = !encrypt;
    $('storage-plain-box').hidden = encrypt;
    if (encrypt) $('storage-plain-confirm').checked = false;
    $('storage-overwrite-box').hidden = true;
  };
  for (const id of ['storage-kind-credentials', 'storage-kind-passwords', 'storage-encrypt', 'storage-export-file']) {
    $(id).addEventListener(id === 'storage-export-file' ? 'input' : 'change', updateStorageForm);
  }

  const chooseStorageFile = async (mode, inputId) => {
    const result = await callApi(() => api().config_choose_file(mode, $(inputId).value), 'ファイル選択ダイアログを開けませんでした');
    if (!result.ok) {
      storageSay(mode === 'save' ? 'storage-export-message' : 'storage-import-message', result.message, true);
      return;
    }
    if (typeof result.path === 'string' && result.path) {
      $(inputId).value = result.path;
      updateStorageForm();
    }
  };
  $('storage-export-choose').addEventListener('click', () => chooseStorageFile('save', 'storage-export-file'));
  $('storage-import-choose').addEventListener('click', () => chooseStorageFile('open', 'storage-import-file'));

  const exportSettings = async overwrite => {
    const encrypt = $('storage-encrypt').checked;
    const request = {
      file: $('storage-export-file').value, kinds: storageKinds(), encrypt, overwrite: overwrite === true,
      passphrase: encrypt ? takeSecret('storage-passphrase') : '', passphrase_again: encrypt ? takeSecret('storage-passphrase-again') : '',
      confirm_plain: !encrypt && $('storage-plain-confirm').checked,
    };
    const result = await callApi(() => api().config_export(request), 'エクスポートできませんでした');
    request.passphrase = request.passphrase_again = '';
    if (!result.ok) {
      if (result.code === 'exists') {   // 同じ名前のファイルがある：上書きするかを聞く（合言葉は欄に戻っていないので、入れ直してから押す）
        $('storage-overwrite-text').textContent = `${result.message}。上書きする場合は、パスフレーズを入力し直して［上書きしてエクスポート］を押してください。`;
        $('storage-overwrite-box').hidden = false;
        storageSay('storage-export-message', '');
        return;
      }
      storageSay('storage-export-message', result.message, true);
      return;
    }
    $('storage-overwrite-box').hidden = true;
    const missing = result.missing_secrets > 0 ? `　OS の認証情報ストアに無かったパスワードが ${result.missing_secrets} 件あります（「なし」として扱いました）` : '';
    storageSay('storage-export-message', `エクスポートしました：${result.file}（${result.encrypted ? '暗号化あり' : '暗号化なし'}）${missing}`);
  };
  $('storage-export').addEventListener('click', () => exportSettings(false));
  $('storage-export-overwrite').addEventListener('click', () => exportSettings(true));

  let importToken = null;   // 見た中身の札（Python が1件だけ覚えている）

  const resetImportView = () => {
    importToken = null;
    $('storage-import-view').replaceChildren();
    $('storage-import-buttons').hidden = true;
  };

  const diffText = (label, diff) => {
    if (diff === null || diff === undefined) return null;
    const parts = [];
    for (const [title, names] of [['追加', diff.added], ['変更', diff.changed], ['削除', diff.removed]]) {
      if (names.length > 0) parts.push(`${title} ${names.length}（${names.slice(0, 20).join('、')}${names.length > 20 ? `　ほか ${names.length - 20}` : ''}）`);
    }
    parts.push(`同一 ${diff.unchanged}`);
    return `${label}：${parts.join('　')}`;
  };

  const importPreviewLines = (preview, labels) => {
    const lines = [
      `ファイル：${preview.file}（${preview.encrypted ? '暗号化あり' : '暗号化なし'}。${preview.created} にエクスポート）`,
      `入っているもの：${preview.contents.map(kind => labels[kind] || kind).join('・')}`,
    ];
    for (const [label, diff] of [['機器', preview.devices], ['フォルダ', preview.folders], ['認証情報', preview.credentials], ['登録コマンド（全体）', preview.commands]]) {
      const text = diffText(label, diff);
      if (text !== null) lines.push(text);
    }
    for (const folder of preview.folder_commands) lines.push(diffText(`登録コマンド（フォルダ ${folder.folder}）`, folder));
    if (preview.contents.includes('host_keys')) {
      lines.push(`SSH ホストキー：追加 ${preview.host_keys.added.length}　ローカルと異なるため維持 ${preview.host_keys.different.length}　同一 ${preview.host_keys.same}（ローカルにだけある記録は削除しません）`);
    }
    if (preview.password_count !== null) lines.push(`パスワード：${preview.password_count} 件（値は表示しません）`);
    return lines;
  };
  const renderImportPreview = (preview, labels) => {
    $('storage-import-view').replaceChildren(...importPreviewLines(preview, labels).map(text => lineOf('cp-protect-item', text)));
  };

  $('storage-import-preview').addEventListener('click', async () => {
    resetImportView();
    $('storage-import-result').replaceChildren();
    $('storage-open-credentials').hidden = true;
    const request = { file: $('storage-import-file').value, passphrase: takeSecret('storage-import-passphrase') };
    const result = await callApi(() => api().config_import_preview(request), '内容をプレビューできませんでした');
    request.passphrase = '';
    if (!result.ok) {
      storageSay('storage-import-message', result.message, true);
      return;
    }
    importToken = result.token;
    renderImportPreview(result.preview, result.kind_labels);
    $('storage-import-buttons').hidden = false;
    storageSay('storage-import-message', result.needs_confirm
      ? 'インポート前に、安全設定・SSH ホストキーの確認ダイアログが表示されます。' : '［インポート］を押すと、ローカルの設定がファイルの内容で置き換わります。');
  });

  const afterImport = async result => {
    resetImportView();
    if (!result.ok) return;
    const outcome = result.outcome;
    const lines = [outcome.backup_path ? `バックアップ：${outcome.backup_path}（元に戻す場合は、このファイルをインポートしてください）` : 'インポートしました（このモードでは、ローカルにバックアップを残しません）'];
    if (outcome.host_keys_added > 0) lines.push(`SSH ホストキーを ${outcome.host_keys_added} 件追加しました`);
    if (outcome.host_keys_different.length > 0) {
      lines.push(`ローカルと異なる SSH ホストキーが ${outcome.host_keys_different.length} 件あります（次回の接続時に再登録してください）：`);
      for (const key of outcome.host_keys_different) lines.push(`　${key.target}`);
    }
    if (outcome.missing_passwords.length > 0) {
      lines.push('パスワードが未設定の認証情報があります（設定の「認証情報」タブで入力できます）：');
      for (const item of outcome.missing_passwords) {
        lines.push(`　${item.name}（${item.missing.map(kind => (kind === 'enable' ? 'enable パスワード' : 'ログインのパスワード')).join('・')}）`);
      }
    }
    if (outcome.passwords_unchecked) lines.push('OS の認証情報ストアを利用できないため、パスワードの有無を確認できませんでした');
    $('storage-import-result').replaceChildren(...lines.map(text => lineOf('cp-protect-item', text)));
    $('storage-open-credentials').hidden = outcome.missing_passwords.length === 0;
    await loadDevices();   // 機器一覧を描き直す
    await afterSettingsChange();
  };

  $('storage-import-apply').addEventListener('click', guarded('storage-import', async () => {   // 二度押しで2回取り込まない（処理の間は押せない形）
    if (importToken === null) return;
    const token = importToken;
    const result = await callApi(() => api().config_import(token, false), 'インポートできませんでした');
    if (!result.ok) {
      resetImportView();
      storageSay('storage-import-message', result.message, true);
      return;
    }
    if (result.confirm) {   // 確認が要る：下げる変更と同じ確認の窓。そこで押した「取り込む」だけが書く
      openProtect(result, (text, isError) => storageSay('storage-import-message', text, isError), afterImport,
        confirmedToken => api().config_import(confirmedToken, true));
      return;
    }
    await afterImport(result);
    storageSay('storage-import-message', 'インポートしました');
  }, $('storage-import-apply')));

  $('storage-import-cancel').addEventListener('click', async () => {
    resetImportView();
    await callApi(() => api().config_import_cancel());
    storageSay('storage-import-message', 'インポートを取り消しました（何も変更していません）');
  });

  $('storage-open-credentials').addEventListener('click', () => $('credentials-open').click());

  // ウィンドウのメニュー「設定の入出力」（Mac）：設定の画面の「保存モード」のタブを開く
  const openStorage = async () => {
    settingsSay('');
    showSettingsTab('storage');
    if (!settingsDialog.open) settingsDialog.showModal();
    updateStorageForm();
    await loadSettings();
  };
  updateStorageForm();

  // ---- 設定の覚え方（「保存」のタブの一番上と、起動・閉じるときの窓、帯。REQ-33）
  // モード：① 完全に覚える（persistent）・② ファイルがあれば覚える（file）・③ 閉じたら必ず忘れる（memory）。状態は Python が持ち、画面は描くだけ。
  // 合言葉は takeSecret で読んだらすぐ欄を空にし、Python へ渡すだけ（覚えない）。文字はすべて textContent で入れる。
  // ②の起動の窓（storage-start-dialog）は、選ぶまで閉じられない。切り替えの窓（storage-switch-dialog）は、①から②③のとき手元を消すかを聞き、②のとき書き出しと同じ欄を出す。
  const MODE_TEXT = { persistent: 'ローカルに保存（通常）', file: '指定したファイルに保存', memory: '保存しない（終了時に破棄）' };
  // 選んだモードの説明（1行。REQ-81 件16）
  const MODE_DESC = {
    persistent: '設定をローカルの設定フォルダに保存します。',
    file: '起動時に前回のファイルを読み込み、設定を変えるたびにそのファイルへ保存します（ローカルには保存しません）。',
    memory: '起動時に何も読み込まず、設定はメモリ上にだけ置き、終了時に破棄します。'
  };
  const startDialog = $('storage-start-dialog');
  const switchDialog = $('storage-switch-dialog');
  const closeDialog = $('storage-close-dialog');
  let storageState = { mode: 'persistent', state: 'persistent', needs_choice: false, needs_target: false, unsaved: false, error: '', warning: '', file: '', last_file: '' };
  let storageClosing = null;   // 閉じるときの知らせ（書き出したファイルの場所など）
  let switchNow = null;        // 切り替えの窓の中身：{ kind: 'switch' | 'create', token, plan }
  const storageMessage = (id, text, isError = false) => sayTo(id, text, isError);

  const storageBannerText = state => {
    const lines = [];
    if (state.mode === 'file' && state.state === 'no_target') {
      lines.push('保存先のファイルがありません。変更はメモリ上にのみ保持され、終了すると失われます。');
    } else if (state.mode === 'file' && state.unsaved && state.error) {
      lines.push(state.error);
    } else if (state.mode === 'file' && state.unsaved) {
      lines.push('書き戻していない変更があります。');
    } else if (state.error) {
      lines.push(state.error);
    }
    if (state.audit_problem) lines.push(state.audit_problem);
    if (state.detection_error) lines.push(state.detection_error);
    return lines.join('\n');
  };

  const renderStorageStart = state => {
    if (!state.needs_choice) {
      if (startDialog.open) startDialog.close();
      return;
    }
    const waiting = state.state === 'needs_passphrase';
    const missing = state.state === 'missing';
    $('storage-start-text').textContent = missing ? state.warning : `前回のファイル（${state.last_file}）を開きます。`;
    const reason = !missing && state.error ? state.error : '';
    $('storage-start-reason').hidden = !reason;
    $('storage-start-reason').textContent = reason;
    $('storage-start-pass-box').hidden = !waiting;
    $('storage-start-open').hidden = missing;
    $('storage-start-open').textContent = waiting ? '開く' : 'もう一度読む';
    $('storage-start-create').hidden = !missing;
    $('storage-start-empty').textContent = missing ? '作らずに始める' : '初期状態で始める';
    if (!startDialog.open && !switchDialog.open) startDialog.showModal();
    if (waiting) $('storage-start-passphrase').focus();
  };

  // ---- 置き場所の欄（「設定の覚え方」タブのいちばん上。REQ-58）
  // 場所と、②③のモードの1行は Python が決めて返す。画面は textContent で出すだけ。「開く」は場所の種類（settings・data・logs）だけを Python へ渡し、
  // パスの文字は渡さない。「コピー」は、最後に受け取ったパスの文字だけをクリップボードへ入れる（Python へコピーは頼まない）。
  const PLACE_KINDS = ['settings', 'data', 'logs'];
  const placePaths = { settings: '', data: '', logs: '' };   // 最後に受け取ったパス（コピーに使う）
  const placesSay = (text, isError = false) => sayTo('places-message', text, isError);

  const loadLocations = async () => {
    const view = await callApi(() => api().locations_view(), '保存先を読み込めませんでした');
    if (!view.ok) {
      placesSay(view.message, true);
      return;
    }
    placePaths.settings = view.settings_dir;
    placePaths.data = view.data_dir;
    placePaths.logs = view.logs_dir;
    for (const kind of PLACE_KINDS) document.querySelector(`[data-place-path="${kind}"]`).textContent = placePaths[kind];
    $('places-mode-line').hidden = !view.mode_line;
    $('places-mode-line').textContent = view.mode_line || '';
  };
  const reloadLocationsIfShown = () => {   // 覚え方が変わったとき、「設定の覚え方」のタブが見えていれば読み直す
    if (settingsDialog.open && !$('settings-panel-storage').hidden) loadLocations();
  };
  // タブを開いたときに、今の保存モードも読み直す（REQ-94 件5）。選びかけの「変更後のモード」は消さない
  let storageDrawn = 0;   // 描いた回数（読んでいる間に新しい状態が届いたら、古い答えで上書きしない）
  settingsTabHooks.storage = async () => {
    loadLocations();
    const seen = storageDrawn;
    const view = await callApi(() => api().storage_view());
    if (view.ok && seen === storageDrawn) renderStorage(view, true);
  };
  settingsDialog.addEventListener('close', () => {   // 選びかけのモードは、閉じたら捨てる
    $('storage-mode-target').value = storageState.mode;
    showStorageModeDescription();
    syncStorageModeButton();
  });

  for (const button of document.querySelectorAll('[data-place-open]')) {
    button.addEventListener('click', async () => {
      const result = await callApi(() => api().locations_open(button.dataset.placeOpen), 'フォルダを開けませんでした');
      if (!result.ok) {
        placesSay(result.message, true);
        return;
      }
      placesSay(result.missing ? `まだフォルダがありません。最も近い既存のフォルダ（${result.opened}）を開きました` : '開きました');
    });
  }
  for (const button of document.querySelectorAll('[data-place-copy]')) {
    button.addEventListener('click', () => {
      const text = placePaths[button.dataset.placeCopy];
      if (!text) return;
      let done;
      try {
        done = navigator.clipboard.writeText(text);
      } catch (error) {
        done = Promise.reject(error);
      }
      done.then(() => placesSay('コピーしました'))
        .catch(() => placesSay('コピーできませんでした（クリップボードを利用できません。パスを選択してコピーしてください）', true));
    });
  }

  // 選んだ（変更後の）モードの説明を1行だけ出す
  const showStorageModeDescription = () => {
    $('storage-mode-desc').textContent = MODE_DESC[$('storage-mode-target').value] || '';
  };
  // 選んだモードが今のモードと同じ間は、［モードを変更］を押せない（今と違うモードを選んだときだけ押せる。REQ-88 件41）。選び直す・描き直すたびに直す
  const storageModeIsCurrent = () => $('storage-mode-target').value === storageState.mode;
  const syncStorageModeButton = () => {
    $('storage-mode-open').disabled = storageModeIsCurrent();
  };
  $('storage-mode-target').addEventListener('change', () => {
    showStorageModeDescription();
    syncStorageModeButton();
  });

  const renderStorage = (state, fromTab = false) => {
    if (state === undefined || state === null) return;
    const choosing = fromTab && $('storage-mode-target').value !== storageState.mode ? $('storage-mode-target').value : state.mode;
    storageState = state;
    storageDrawn += 1;
    if (!fromTab) reloadLocationsIfShown();
    const place = state.file || state.last_file;
    $('storage-mode-file').hidden = state.mode !== 'file';
    $('storage-mode-file').textContent = state.mode === 'file' ? `ファイル：${place || '（まだありません）'}` : '';
    $('storage-mode-hint').hidden = !state.hint;
    $('storage-mode-hint').textContent = state.hint || '';
    $('storage-mode-target').value = choosing;   // 今のモードを選んだ状態で出す（今のモードを別に書く行は無い）
    showStorageModeDescription();
    syncStorageModeButton();
    const text = storageBannerText(state);
    $('storage-banner').hidden = !text;
    $('storage-banner-text').textContent = text;
    $('storage-banner-retry').hidden = !(state.mode === 'file' && state.state === 'ready' && state.unsaved);
    $('storage-banner-create').hidden = !(state.mode === 'file' && state.needs_target && !state.needs_choice);
    renderStorageStart(state);
  };

  const refreshAfterStorageChange = async () => {
    await loadDevices();
    await afterSettingsChange();
  };

  // ②の起動の窓
  $('storage-start-open').addEventListener('click', async () => {
    const passphrase = takeSecret('storage-start-passphrase');
    storageMessage('storage-start-message', '');
    const result = await callApi(() => api().storage_unlock(passphrase), '前回のファイルを読めませんでした');
    if (!result.ok) {
      if (result.state) renderStorage(result);
      storageMessage('storage-start-message', result.message, true);
      return;
    }
    renderStorage(result);
    await refreshAfterStorageChange();
  });
  $('storage-start-empty').addEventListener('click', async () => {
    const result = await callApi(() => api().storage_start_empty(), '初期状態で始められませんでした');
    if (!result.ok) {
      storageMessage('storage-start-message', result.message, true);
      return;
    }
    renderStorage(result);
    await refreshAfterStorageChange();
  });
  startDialog.addEventListener('cancel', event => event.preventDefault());   // 選ぶまで閉じられない

  // 切り替えの窓・ファイルを作る窓
  const switchKinds = () => Array.from(document.querySelectorAll('[data-switch-kind]')).filter(box => box.checked).map(box => box.dataset.switchKind);
  const updateSwitchForm = () => {
    const passwords = $('switch-kind-passwords');
    const credentials = $('switch-kind-credentials');
    passwords.disabled = !credentials.checked;   // パスワードは、資格情報を入れるときだけ入れられる
    if (!credentials.checked) passwords.checked = false;
    $('switch-password-note').hidden = !passwords.checked;
    const encrypt = $('switch-encrypt').checked;
    $('switch-passphrase-box').hidden = !encrypt;
    $('switch-plain-box').hidden = encrypt;
    if (encrypt) $('switch-plain-confirm').checked = false;
  };
  for (const id of ['switch-kind-credentials', 'switch-kind-passwords', 'switch-encrypt']) $(id).addEventListener('change', updateSwitchForm);

  const resetSwitchForm = () => {
    for (const box of document.querySelectorAll('[data-switch-kind]')) box.checked = box.dataset.switchKind !== 'passwords';   // 既定：パスワード以外
    $('switch-encrypt').checked = true;   // 既定：暗号化する
    $('switch-plain-confirm').checked = false;
    $('switch-passphrase').value = '';
    $('switch-passphrase-again').value = '';
    $('switch-file').value = '';
    $('switch-overwrite').checked = false;
    $('switch-overwrite-box').hidden = true;
    $('storage-switch-keep').checked = true;
    $('storage-switch-delete').checked = false;
    $('storage-switch-forget').checked = false;
    storageMessage('storage-switch-message', '');
    updateSwitchForm();
  };

  const showSwitch = (kind, plan, token) => {
    switchNow = { kind, token, plan };
    resetSwitchForm();
    const creating = kind === 'create';
    $('storage-switch-title').textContent = creating ? 'ファイルを作成' : `保存モードを変更：${MODE_TEXT[plan.before]} → ${MODE_TEXT[plan.after]}`;
    $('storage-switch-confirm').textContent = creating ? '現在の設定を新しいファイルにエクスポートし、以降はそのファイルへ保存します。' : plan.confirm;
    $('storage-switch-confirm').hidden = !$('storage-switch-confirm').textContent;
    const inventory = !creating && plan.inventory ? plan.inventory_lines : [];
    $('storage-switch-inventory').hidden = inventory.length === 0;
    $('storage-switch-inventory').replaceChildren(...inventory.map(text => lineOf('cp-protect-item', text)));
    const advice = !creating && plan.advice ? plan.advice : '';
    $('storage-switch-advice').hidden = !advice;
    $('storage-switch-advice').textContent = advice;
    $('storage-switch-remove-box').hidden = creating || !plan.asks_removal;
    $('storage-switch-forget-box').hidden = creating || !(plan.before === 'file' && plan.after === 'memory');
    const needsFile = creating || plan.needs_file;
    $('storage-switch-file-box').hidden = !needsFile;
    $('storage-switch-password-advice').textContent = creating ? (storageState.password_advice || '') : (plan.password_advice || '');
    $('storage-switch-apply').textContent = creating ? '作成' : plan.restores ? 'ローカルに戻す' : 'モードを変更';
    if (startDialog.open) startDialog.close();
    if (!switchDialog.open) switchDialog.showModal();
    $('storage-switch-cancel').focus();   // 開いたときの入力の位置は「やめる」
  };

  // keepRestore が true のときは、②③から①へ戻す計画を捨てない（確認の窓へ進むとき）。それ以外で閉じるときは、見せた中身を捨てる
  const closeSwitch = keepRestore => {
    const was = switchNow;
    if (was !== null && was.kind === 'restore' && keepRestore !== true) callApi(() => api().config_import_cancel());   // 失敗しても窓は閉じる（Python の側の計画は、次の計画で置き換わる）
    switchNow = null;
    $('switch-passphrase').value = '';
    $('switch-passphrase-again').value = '';
    if (switchDialog.open) switchDialog.close();
    renderStorage(storageState);   // 起動の窓から来ていたら、その窓を開き直す
  };

  const openSwitchPlan = async after => {
    storageMessage('storage-mode-message', '');
    const result = await callApi(() => api().storage_mode_plan(after), 'モード変更の計画を作成できませんでした');
    if (!result.ok) {
      storageMessage('storage-mode-message', result.message, true);
      return;
    }
    showSwitch('switch', result.plan, result.token);
  };
  $('storage-mode-open').addEventListener('click', () => {
    if (storageModeIsCurrent()) return;   // 今のモードのままでは、何もしない（ボタンも押せない）
    openSwitchPlan($('storage-mode-target').value);
  });

  const openCreateFile = () => showSwitch('create', null, null);
  $('storage-start-create').addEventListener('click', openCreateFile);
  $('storage-banner-create').addEventListener('click', openCreateFile);
  $('storage-banner-retry').addEventListener('click', async () => {
    const result = await callApi(() => api().storage_retry(), '再度書き込めませんでした');
    if (result.state) renderStorage(result);
    if (!result.ok) storageMessage('storage-mode-message', result.message, true);
  });

  $('switch-choose').addEventListener('click', async () => {
    const result = await callApi(() => api().config_choose_file('save', $('switch-file').value), 'ファイル選択ダイアログを開けませんでした');
    if (!result.ok) {
      storageMessage('storage-switch-message', result.message, true);
      return;
    }
    if (typeof result.path === 'string' && result.path) $('switch-file').value = result.path;
  });

  // 「先に書き出す」：切り替えの窓を閉じて、書き出しの欄へ（消す前に、書き出すよう勧める）
  $('storage-switch-export-first').addEventListener('click', () => {
    closeSwitch();
    storageMessage('storage-mode-message', '先に下の「設定のエクスポート」でエクスポートしてから、もう一度モードを変更してください。');
    $('storage-export-file').focus();
  });

  const switchFileRequest = () => {
    const encrypt = $('switch-encrypt').checked;
    return {
      file: $('switch-file').value, kinds: switchKinds(), encrypt, overwrite: $('switch-overwrite').checked,
      passphrase: encrypt ? takeSecret('switch-passphrase') : '', passphrase_again: encrypt ? takeSecret('switch-passphrase-again') : '',
      confirm_plain: !encrypt && $('switch-plain-confirm').checked,
    };
  };

  const afterStorageApplied = async result => {
    renderStorage(result);
    await refreshAfterStorageChange();
    const removed = result.result && result.result.removed;
    const remaining = result.result && result.result.remaining ? result.result.remaining : [];
    storageMessage('storage-mode-message', remaining.length > 0
      ? `切り替えました。削除できなかったものがあります：${remaining.join('・')}` : removed ? '切り替えました（ローカルの設定を削除しました）' : '切り替えました');
  };

  // ②③から①へ戻す：手元を置き換える前に、足す・変わる・消えるものを見せる。「戻す」を押したときだけ、次へ進む
  const showRestorePreview = result => {
    switchNow = { kind: 'restore', token: result.restore_token, plan: { needs_file: false, before: storageState.mode, after: 'persistent', restores: true } };
    $('storage-switch-title').textContent = 'ローカルに戻す内容の確認';
    $('storage-switch-confirm').hidden = false;
    $('storage-switch-confirm').textContent = 'ローカルの設定は、次のとおり置き換わります。「削除」される項目を確認してください。［戻す］を選んだ場合のみ変更されます（現在のローカル設定のバックアップを設定フォルダの backup に保存します）。';
    const lines = importPreviewLines(result.preview, result.kind_labels);
    $('storage-switch-inventory').hidden = false;
    $('storage-switch-inventory').replaceChildren(...lines.map(text => lineOf('cp-protect-item', text)));
    $('storage-switch-advice').hidden = true;
    $('storage-switch-remove-box').hidden = true;
    $('storage-switch-forget-box').hidden = true;
    $('storage-switch-file-box').hidden = true;
    $('storage-switch-apply').textContent = '戻す';
    storageMessage('storage-switch-message', result.needs_confirm ? '［戻す］を押すと、安全設定・SSH ホストキーの確認ダイアログが表示されます。' : '');
    $('storage-switch-cancel').focus();
  };

  const submitSwitch = guarded('storage-switch', async () => {   // 二度押しで2回切り替えない（処理の間は押せない形）
    const now = switchNow;
    if (now === null) return;
    const creating = now.kind === 'create';
    const restoring = now.kind === 'restore';
    const needsFile = creating || now.plan.needs_file;
    const request = needsFile ? switchFileRequest() : {};
    let call;
    if (creating) {
      call = () => api().storage_create_file(request);
    } else if (restoring) {
      call = () => api().storage_mode_apply({ restore_token: now.token, confirmed: false });
    } else {
      request.token = now.token;
      if (!$('storage-switch-remove-box').hidden) request.remove_local = $('storage-switch-delete').checked;
      if (!$('storage-switch-forget-box').hidden) request.confirm_forget = $('storage-switch-forget').checked;
      call = () => api().storage_mode_apply(request);
    }
    const result = await callApi(call, '切り替えられませんでした');
    request.passphrase = request.passphrase_again = '';
    if (!result.ok) {
      if (result.code === 'exists') {   // 同じ名前のファイルがある：上書きするかを聞く（合言葉は欄に戻っていないので、入れ直してから押す）
        $('switch-overwrite-box').hidden = false;
        storageMessage('storage-switch-message', `${result.message}。上書きする場合は、チェックを入れ、パスフレーズを入力し直して、もう一度押してください。`, true);
        return;
      }
      if (result.state) renderStorage({ ...storageState, ...result });
      storageMessage('storage-switch-message', result.message, true);
      if (result.code === 'plan_invalid') switchNow = null;
      return;
    }
    if (result.restore_preview) {   // ②③から①へ：1回目は、中身を見せるだけ（何も書かない）
      showRestorePreview(result);
      return;
    }
    if (result.confirm) {   // ②③から①へ：取り込みと同じ確認の窓。そこで押した「戻す」だけが書く
      closeSwitch(true);
      openProtect(result, (text, isError) => storageMessage('storage-mode-message', text === 'インポートしました' ? 'ローカルに戻しました' : text, isError),
        async applied => { if (applied.ok) await afterStorageApplied(applied); },
        confirmedToken => api().storage_mode_apply({ restore_token: confirmedToken, confirmed: true }));
      return;
    }
    switchNow = null;
    $('switch-passphrase').value = '';
    if (switchDialog.open) switchDialog.close();
    await afterStorageApplied(result);
  }, $('storage-switch-apply'));
  $('storage-switch-apply').addEventListener('click', submitSwitch);
  $('storage-switch-cancel').addEventListener('click', closeSwitch);
  switchDialog.addEventListener('cancel', event => {
    event.preventDefault();   // Esc は「やめる」と同じ
    closeSwitch();
  });

  // ②を閉じるときの知らせ：書き出した場所（場所を開くボタン付き）。「閉じる」を押したあとに閉じる
  const showClosing = event => {
    storageClosing = event.report;
    renderStorage(event.storage);
    $('storage-close-title').textContent = storageClosing.saved ? '設定をエクスポートしました' : '閉じる前に';
    $('storage-close-text').textContent = storageClosing.message;
    storageMessage('storage-close-message', '');
    $('storage-close-folder').hidden = !storageClosing.file;
    $('storage-close-retry').hidden = !storageClosing.retry;
    if (!closeDialog.open) closeDialog.showModal();
    $('storage-close-exit').focus();
  };
  $('storage-close-folder').addEventListener('click', async () => {
    const result = await callApi(() => api().storage_open_folder(), '保存先を開けませんでした');
    if (!result.ok) storageMessage('storage-close-message', result.message, true);
  });
  $('storage-close-retry').addEventListener('click', async () => {
    const result = await callApi(() => api().storage_retry(), '再度書き込めませんでした');
    if (result.state) renderStorage(result);
    if (!result.ok) {
      storageMessage('storage-close-message', result.message, true);
      return;
    }
    $('storage-close-text').textContent = `最新の設定を ${result.file} にエクスポートしました。必要に応じて、このファイルをこの端末の外の保管先へ移動してください`;
    $('storage-close-retry').hidden = true;
    $('storage-close-folder').hidden = false;
  });
  $('storage-close-continue').addEventListener('click', () => closeDialog.close());
  closeDialog.addEventListener('cancel', event => {
    event.preventDefault();   // Esc は「続ける」と同じ（閉じるのは「閉じる」を押したときだけ）
    closeDialog.close();
  });
  $('storage-close-exit').addEventListener('click', async () => {
    await callApi(() => api().storage_close(), '閉じられませんでした');
  });

  // ---- フォルダの設定の窓
  const folderDialog = $('folder-dialog');
  let folderState = null;               // folder_settings の返り値
  const folderMustSelects = new Map();  // 必ず承認の setting → select
  // 必ず承認の項目が、AI が送ろうとするどんなコマンドを指すか（承認の段階に関係なく、当たれば必ず人に確かめる）
  const MUST_APPROVE_HINTS = {
    unknown: '分類できないコマンド（参照系・変更のどちらとも判定できない）',
    outbound: '外部へ通信するコマンド（curl・wget・scp など）。宛先を指定した ping・traceroute は参照系として扱います（承認なし）',
    disconnect_risk: '経路やインターフェースを変更して、接続が切断されるおそれのあるコマンド',
    dangerous: '再起動・設定の消去・ファイルの削除など、取り返しのつかないコマンド',
    hop: '機器一覧にある別の機器へ、接続中の機器から ssh・telnet で乗り込むコマンド（AI が1段だけ乗り込む）',
  };
  const folderLlmBoxes = new Map();     // プロファイルの ID → checkbox

  const folderSay = (text, isError = false) => sayTo('folder-message', text, isError);
  const triToText = value => (value === true ? 'true' : value === false ? 'false' : 'inherit');
  const textToTri = text => (text === 'true' ? true : text === 'false' ? false : 'inherit');
  const sameList = (a, b) => JSON.stringify([...a].sort()) === JSON.stringify([...b].sort());

  const effectiveNote = (id, row, show, same) => {
    const parts = [`現在の値：${show(row.effective)}（継承元：${row.source_label}）`];
    const pending = row.pending || !same(row.file_effective, row.effective);
    if (pending) parts.push(`設定ファイルの値は「${show(row.file_effective)}」ですが、画面で確認するまで適用されません`);
    $(id).textContent = parts.join('。');
    $(id).className = pending ? 'cp-prompt-line cp-setting-note cp-setting-note-pending' : 'cp-prompt-line cp-setting-note';
  };

  // LLM の許可の値の比べ方と文（REQ-70）：「すべてのプロファイル」は文字 'all'、選んだプロファイルは ID の並び、許可しないは空の並びか 'none'
  const ALL_PROFILES_TEXT = 'すべてのプロファイル';
  const sameLlm = (a, b) => (a === 'all' || b === 'all' ? a === b : sameList(Array.isArray(a) ? a : [], Array.isArray(b) ? b : []));
  const llmText = (value, known) => {
    if (value === 'all') return ALL_PROFILES_TEXT;
    if (!Array.isArray(value) || value.length === 0) return '許可しない';
    return value.map(id => known.get(id) || id).join('、');
  };

  const updateLlmList = () => {
    $('folder-llm-list').hidden = $('folder-llm-mode').value !== 'list';
    $('folder-llm-all-warning').hidden = $('folder-llm-mode').value !== 'all';   // 「すべて」を選ぶときの注意（保存では確認の窓にも出る）
  };
  $('folder-llm-mode').addEventListener('change', updateLlmList);

  // ---- RAG で検索する案件（REQ-75。ADR-0039 決定3）
  // 値は「親フォルダから継承」（inherit）・「なし」（none）・選んだ案件の名前の並び。案件の一覧は、窓を開いたとき裏で PartsPilot の rag-status を読む（rag_cases。30秒）。
  // 読めない間（読み込み中・読めなかった）は、案件を足せない（外す・継承・なしだけ）。保存済みで一覧に無い名前には「（見つかりません）」を付ける（外せる。検索には使われない）。
  // 保存は、ほかの項目と同じ道（計画 → 確認 → 適用）。案件を足す変更は、安全性を下げる変更として確認の窓が出る。文はすべて textContent で入れる。
  const folderRagBoxes = new Map();   // 案件の名前 → checkbox（出している順）
  let folderRagLoad = { state: 'idle', cases: [], message: '' };   // 案件の一覧の読み込み：idle・loading・ok・failed
  let folderRagSeq = 0;
  let folderRagBusy = '';             // 索引を更新している案件の名前
  let folderRagRow = null;            // 描いている行の値（folder_settings の rag_cases）

  const ragCaseMarks = row => {
    const marks = [];
    if (!row.indexed) marks.push('未索引');
    else {
      if (row.stale) marks.push('索引が古い');
      if (row.unreadable) marks.push('読めない資料あり');
    }
    return marks.length === 0 ? '' : `［${marks.join('・')}］`;
  };

  // 案件の識別子の形（PartsPilot-rag の case_id。英小文字と数字の32文字）。保存した値が識別子か名前かを見分ける
  const RAG_ID = /^[a-z0-9]{32}$/;
  // 識別子 → 案件の名前。最後に読んだ一覧から作る（フォルダの設定の窓も AI の欄も使う）。名前の形の値は、名前そのもの
  const ragNames = new Map();
  const rememberRagNames = cases => {
    for (const row of cases) if (typeof row.case_id === 'string' && row.case_id !== '') ragNames.set(row.case_id, row.name);
  };
  const ragNameOf = value => (RAG_ID.test(value) ? (ragNames.get(value) || null) : value);

  const ragCheckedNames = () => [...folderRagBoxes.entries()].filter(([, box]) => box.checked).map(([key]) => key);

  // 一覧の1行（案件）に、保存する値（識別子か名前）・結べるか・理由が付いている。付いていない（古い形の）行は、名前で結べる行として扱う
  const ragRowValue = row => (typeof row.value === 'string' && row.value !== '' ? row.value : row.name);
  const ragRowBindable = row => row.bindable !== false;

  // 描く。keep が真なら、いま選んでいる値を残す（読み込みが終わった・索引を更新したあと）。偽なら、保存済みの値に戻す（窓を開いた・保存した）
  const renderFolderRag = (rag, keep) => {
    folderRagRow = rag;
    const saved = Array.isArray(rag.own) ? rag.own : [];
    const picked = new Set(keep && folderRagBoxes.size > 0 ? ragCheckedNames() : saved);
    if (!keep) $('folder-rag-mode').value = Array.isArray(rag.own) ? 'list' : rag.own;
    const loaded = folderRagLoad.state === 'ok';
    const cases = loaded ? folderRagLoad.cases : [];
    // 行ごとの鍵（保存する値）。保存済みの値が識別子でなく名前なら（古い PartsPilot で結んだもの）、その名前を鍵にして、勝手に識別子へ書き換えない
    const entries = [];   // { key, row, missing }
    const used = new Set();
    for (const row of cases) {
      let key = ragRowValue(row);
      if (!used.has(key) && key !== row.name && !picked.has(key) && picked.has(row.name) && saved.includes(row.name)) key = row.name;
      if (!ragRowBindable(row) && typeof row.case_id === 'string' && picked.has(row.case_id)) key = row.case_id;   // いま結んである（あとで結べなくなった）
      if (used.has(key)) continue;
      used.add(key);
      entries.push({ key, row, missing: false });
    }
    for (const value of saved) {
      if (!used.has(value)) { used.add(value); entries.push({ key: value, row: undefined, missing: loaded }); }
    }
    folderRagBoxes.clear();
    $('folder-rag-list').replaceChildren(...entries.map(({ key, row, missing }) => {
      const item = document.createElement('div');
      item.className = 'cp-rag-item';
      const label = document.createElement('label');
      label.className = 'cp-check';
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.className = 'pilot-check';
      box.checked = picked.has(key);
      const blocked = row !== undefined && !ragRowBindable(row);
      if (blocked && !box.checked) box.disabled = true;   // 結べない案件は選べない（いま結んである場合は、外すことだけできる）
      box.addEventListener('change', () => {
        if (blocked && box.checked) box.checked = false;
      });
      folderRagBoxes.set(key, box);
      const shown = row !== undefined ? row.name : (ragNameOf(key) || (RAG_ID.test(key) ? `識別子 ${key.slice(0, 8)}…` : key));
      const mark = missing ? '（見つかりません）' : row !== undefined ? ragCaseMarks(row) : '';
      const text = document.createElement('span');
      text.textContent = ` ${shown}${mark === '' ? '' : `　${mark}`}`;
      label.append(box, text);
      item.append(label);
      if (blocked) {
        const reason = document.createElement('div');
        reason.className = 'cp-setting-note cp-rag-reason';
        reason.textContent = row.reason || '結べない案件です';
        item.append(reason);
      }
      if (row !== undefined && (!row.indexed || row.stale)) {   // 識別子がまだ無い案件も、索引を作れば識別子ができる
        const update = document.createElement('button');
        update.type = 'button';
        update.className = 'pilot-button pilot-button--secondary';
        update.textContent = folderRagBusy === row.name ? '更新中…' : '索引を更新';
        update.disabled = folderRagBusy !== '';
        update.addEventListener('click', () => updateFolderRagIndex(row.name));
        item.append(update);
      }
      return item;
    }));
    const mode = $('folder-rag-mode').value;
    $('folder-rag-list').hidden = mode !== 'list';
    $('folder-rag-warning').hidden = mode !== 'list';
    const status = $('folder-rag-status');
    if (folderRagLoad.state === 'loading') status.textContent = '案件の一覧を読み込み中…';
    else if (folderRagLoad.state === 'failed') status.textContent = `案件の一覧を読めません：${folderRagLoad.message}（案件を足すことはできません。外す・継承・なしは選べます）`;
    else if (loaded) status.textContent = folderRagLoad.cases.length === 0 ? '案件がありません（PartsPilot の資料フォルダーに案件のフォルダーを作ってください）' : folderRagLoad.message;
    else status.textContent = '';
    status.hidden = mode !== 'list' || status.textContent === '';
    const ragShow = value => (value.length === 0 ? 'なし' : value.map(item => ragNameOf(item) || `識別子 ${item.slice(0, 8)}…`).join('、'));
    effectiveNote('folder-rag-note', rag, ragShow, sameList);
  };
  $('folder-rag-mode').addEventListener('change', () => {
    if (folderRagRow !== null) renderFolderRag(folderRagRow, true);
  });

  const readRagCases = async () => {
    try {
      return await api().rag_cases();
    } catch (error) {
      return { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
  };
  const applyRagCases = result => {
    if (result.ok) rememberRagNames(result.cases);
    folderRagLoad = result.ok
      ? { state: 'ok', cases: result.cases, message: result.notice || '' }
      : { state: 'failed', cases: [], message: result.message || '案件の一覧を読めませんでした' };
    if (folderRagRow !== null) renderFolderRag(folderRagRow, true);
  };
  // 窓を開いたとき、裏で案件の一覧を読む（窓を閉じた・開き直したあとに届いた答えは捨てる）
  const loadFolderRag = async () => {
    folderRagSeq += 1;
    const seq = folderRagSeq;
    folderRagLoad = { state: 'loading', cases: [], message: '' };
    if (folderRagRow !== null) renderFolderRag(folderRagRow, true);
    const result = await readRagCases();
    if (seq !== folderRagSeq || !folderDialog.open) return;
    applyRagCases(result);
  };
  const updateFolderRagIndex = async name => {
    if (folderRagBusy !== '') return;
    const seq = folderRagSeq;
    folderRagBusy = name;
    if (folderRagRow !== null) renderFolderRag(folderRagRow, true);
    let result;
    try {
      result = await api().rag_index(name);
    } catch (error) {
      result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    folderRagBusy = '';
    if (seq !== folderRagSeq || !folderDialog.open) {
      if (folderDialog.open && folderRagRow !== null) renderFolderRag(folderRagRow, true);   // 開き直した窓のボタンを「更新中…」から戻す
      return;
    }
    if (result.ok) folderSay(result.notice || `索引を更新しました：${name}`, result.review === true);
    else folderSay(result.message || '索引を更新できませんでした', true);
    applyRagCases(await readRagCases());   // 印（未索引・索引が古い）を読み直す
  };

  // 継承の選択肢の文字（REQ-81 件24）。機器一覧のいちばん上に見えるフォルダは、見えない全体の既定を継ぐので「全体の既定に従う（今：○○）」。
  // 下のフォルダは今までどおり「親フォルダから継承」。保存の値（inherit）は変えない
  const INHERIT_TEXT = '親フォルダから継承';
  const inheritText = (result, nowText) => (result.is_top === true ? `全体の既定に従う（今：${nowText}）` : INHERIT_TEXT);
  const setInheritOption = (select, text) => {
    for (const option of Array.from(select.options)) if (option.value === 'inherit') option.textContent = text;
  };
  const renderFolder = result => {
    folderState = result;
    $('folder-path').textContent = `フォルダ：${result.path}${result.parent ? `（親：${result.parent}）` : '（最上位）'}`;
    const llm = result.llm_profiles;
    folderLlmBoxes.clear();
    const known = new Map(result.available_profiles.map(profile => [profile.id, profile.name]));
    if (Array.isArray(llm.own)) for (const id of llm.own) if (!known.has(id)) known.set(id, id);
    const boxes = [...known.entries()].map(([id, name]) => {
      const label = document.createElement('label');
      label.className = 'cp-check';
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.className = 'pilot-check';
      box.checked = Array.isArray(llm.own) && llm.own.includes(id);
      folderLlmBoxes.set(id, box);
      const text = document.createElement('span');
      text.textContent = ` ${name}`;
      label.append(box, text);
      return label;
    });
    $('folder-llm-list').replaceChildren(...boxes);
    const globalDefault = result.global_default || { llm_profiles: [], must_approve: {}, host_key_auto_accept: false };
    setInheritOption($('folder-llm-mode'), inheritText(result, llmText(globalDefault.llm_profiles, known)));
    $('folder-llm-mode').value = Array.isArray(llm.own) ? 'list' : llm.own;
    updateLlmList();
    effectiveNote('folder-llm-note', llm, value => llmText(value, known), sameLlm);
    if (result.rag_cases !== undefined) renderFolderRag(result.rag_cases, false);   // RAG で検索する案件（REQ-75）
    folderMustSelects.clear();
    $('folder-must').replaceChildren(...result.must_approve.map(row => {
      const wrapper = document.createElement('div');
      wrapper.className = 'cp-setting-row';
      const label = document.createElement('label');
      label.className = 'cp-prompt-field';
      const name = document.createElement('span');
      name.textContent = `承認必須：${row.label}`;
      const select = document.createElement('select');
      select.className = 'pilot-input';
      for (const [value, text] of [['inherit', inheritText(result, globalDefault.must_approve[row.item] === false ? '承認必須にしない（オフ）' : '承認必須にする（オン）')], ['true', '承認必須にする（オン）'], ['false', '承認必須にしない（オフ）']]) {
        const option = document.createElement('option');
        option.value = value;
        option.textContent = text;
        select.appendChild(option);
      }
      select.value = triToText(row.own);
      folderMustSelects.set(row.setting, select);
      label.append(name, select);
      const hint = document.createElement('p');
      hint.className = 'cp-prompt-line cp-setting-note';
      hint.textContent = MUST_APPROVE_HINTS[row.item] || '';
      const note = document.createElement('p');
      note.id = `folder-note-${row.item}`;
      wrapper.append(label, hint, note);
      return wrapper;
    }));
    for (const row of result.must_approve) {
      effectiveNote(`folder-note-${row.item}`, row, value => (value ? '承認必須にする（オン）' : '承認必須にしない（オフ）'),
        (a, b) => a === b);
    }
    setInheritOption($('folder-auto'), inheritText(result, globalDefault.host_key_auto_accept === true ? '許可する（オン）' : '許可しない（オフ）'));
    $('folder-auto').value = triToText(result.host_key_auto_accept.own);
    effectiveNote('folder-auto-note', result.host_key_auto_accept, value => (value ? '許可する（オン）' : '許可しない（オフ）'),
      (a, b) => a === b);
    renderAiShellSettings(result);
    renderEdits('folder-edits', 'folder-edits-title', result.manual_edits, folderSay, reloadFolder);
  };

  // AI 用のシェル（REQ-63）：環境変数を引き継ぐ・シェルの設定を読み込む（どちらも既定はオフ。オンにするのは確認の画面を通る）と、覚えた「常に承認」の一覧
  const renderAiShellSettings = result => {
    $('folder-ai-env').value = triToText(result.ai_shell_inherit_env.own);
    effectiveNote('folder-ai-env-note', result.ai_shell_inherit_env, value => (value ? '継承する（オン）' : '継承しない（オフ）'), (a, b) => a === b);
    $('folder-ai-rc').value = triToText(result.ai_shell_load_rc.own);
    effectiveNote('folder-ai-rc-note', result.ai_shell_load_rc, value => (value ? '読み込む（オン）' : '読み込まない（オフ）'), (a, b) => a === b);
    const always = result.always_approve;
    const nodes = [];
    const entryLine = (cls, text) => {
      const row = document.createElement('div');
      row.className = `cp-always-item ${cls}`;
      const label = document.createElement('span');
      label.textContent = text;
      row.append(label);
      return row;
    };
    for (const item of always.own) {
      const row = entryLine('cp-always-item--own', `${item.text}（このフォルダ）`);
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'pilot-button pilot-button--secondary cp-always-remove';
      remove.textContent = '削除';
      remove.addEventListener('click', async () => {   // 外すのは厳しくする向きなので、確認の画面は出さずに、すぐ反映する
        const removed = await callApi(() => api().folder_always_remove(result.path, [item.index]), '削除できませんでした');
        if (!removed.ok) {
          folderSay(removed.message, true);
          return;
        }
        folderSay('削除しました');
        await reloadFolder();
      });
      row.append(remove);
      nodes.push(row);
    }
    for (const item of always.inherited) nodes.push(entryLine('cp-always-item--inherited', `${item.text}（継承元：${item.source}。削除は、そのフォルダの設定ダイアログから）`));
    for (const item of always.waiting) {
      nodes.push(entryLine('cp-always-item--waiting cp-setting-note-pending', `${item.text}（手動で追加されたパターン。確認するまで適用されません）`));
    }
    if (nodes.length === 0) nodes.push(entryLine('cp-always-item--none', '許可リストに登録されたパターンはありません'));
    $('folder-always').replaceChildren(...nodes);
  };

  const reloadFolder = async () => {
    if (folderState === null) return;
    const result = await callApi(() => api().folder_settings(folderState.path), 'フォルダの設定を読めませんでした');
    if (!result.ok) {
      folderSay(result.message, true);
      return;
    }
    renderFolder(result);
    await refreshSettingsButton();
  };

  // REQ-60：フォルダの設定の窓は、設定の窓・機器の窓の上にも開く（下の窓は閉じない）。options.say は読めなかったときの理由を出す場所
  // （既定は機器一覧の誤りの行）、options.onClose は窓を閉じたときに1回だけ呼ぶ（機器の窓の安全の表示の読み直し）
  let folderOnClose = null;
  const openFolderSettings = async (path, options = {}) => {
    folderSay('');
    const result = await callApi(() => api().folder_settings(path), 'フォルダの設定を読めませんでした');
    if (!result.ok) {
      if (typeof options.say === 'function') {
        options.say(result.message, true);
      } else {
        devicesError.hidden = false;
        devicesError.textContent = result.message;
      }
      return;
    }
    folderOnClose = typeof options.onClose === 'function' ? options.onClose : null;
    folderRagLoad = { state: 'loading', cases: [], message: '' };   // 前に読んだ案件の一覧は使わない（開くたびに、裏で読み直す）
    renderFolder(result);
    if (!folderDialog.open) folderDialog.showModal();
    loadFolderRag();
  };
  const closeFolderDialog = () => {
    if (folderDialog.open) folderDialog.close();
    const hook = folderOnClose;
    folderOnClose = null;   // 1回だけ（閉じる操作と、窓の close の知らせの両方から呼ばれても、読み直しは1回）
    if (hook !== null) hook();
  };
  $('folder-settings-open').addEventListener('click', () => {
    if (selectedFolder !== null) openFolderSettings(selectedFolder);
  });
  $('folder-close').addEventListener('click', closeFolderDialog);
  folderDialog.addEventListener('cancel', event => {
    event.preventDefault();
    closeFolderDialog();
  });
  folderDialog.addEventListener('close', closeFolderDialog);
  folderDialog.addEventListener('close', () => refreshOpenAi());
  // 設定の窓の「安全」のタブの「フォルダの設定を開く…」（REQ-60）：機器一覧のいちばん上のフォルダの、フォルダの設定の窓を、設定の窓の上に開く。
  // 画面の木（絞り込み中かもしれない）ではなく、絞り込みなしで読んだ機器一覧を使う。フォルダが無いときは理由を出して、窓は開かない
  const settingsFolderSay = (text, isError = false) => {
    $('settings-folder-message').textContent = text;
    $('settings-folder-message').className = isError ? 'cp-prompt-line cp-cred-message-error' : 'cp-prompt-line cp-setting-note';
  };
  $('settings-open-folder-settings').addEventListener('click', async () => {
    settingsFolderSay('');
    const result = await callApi(() => api().device_tree(''), '機器一覧を読めませんでした');
    if (!result.ok) {
      settingsFolderSay(result.message, true);
      return;
    }
    if (result.folders.length === 0) {
      settingsFolderSay('機器一覧にフォルダがありません。機器一覧でフォルダを追加してから開いてください', true);
      return;
    }
    openFolderSettings(result.folders[0].path, { say: settingsFolderSay });
  });
  $('folder-save').addEventListener('click', guarded('folder-save', async () => {   // 確認が済むまで、もう一度押しても頼み直さない
    if (folderState === null) return;
    const changes = [];
    const llm = folderState.llm_profiles;
    const mode = $('folder-llm-mode').value;
    let llmValue = mode;
    if (mode === 'list') {
      llmValue = [...folderLlmBoxes.entries()].filter(([, box]) => box.checked).map(([id]) => id);
      if (llmValue.length === 0) {
        folderSay('「選択したプロファイルのみ」の場合は、1つ以上選択してください。AI を使用しない場合は「許可しない」を選びます', true);
        return;
      }
    }
    const llmSame = Array.isArray(llm.own) ? Array.isArray(llmValue) && sameList(llm.own, llmValue) : llm.own === llmValue;   // 'all' は文字どうしで比べる
    if (!llmSame) changes.push({ place: folderState.place, setting: llm.setting, value: llmValue });
    const rag = folderState.rag_cases;
    if (rag !== undefined) {   // RAG で検索する案件（REQ-75）。選んだ案件は、保存済みの並びを先に、足した案件を後ろに（結んだ順）
      const ragMode = $('folder-rag-mode').value;
      let ragValue = ragMode;
      if (ragMode === 'list') {
        const saved = Array.isArray(rag.own) ? rag.own : [];
        const checked = new Set(ragCheckedNames());
        ragValue = [...saved.filter(name => checked.has(name)), ...ragCheckedNames().filter(name => !saved.includes(name))];
        if (ragValue.length === 0) {
          folderSay('「選択した案件のみ」の場合は、1つ以上選択してください。案件を使わない場合は「なし」を選びます', true);
          return;
        }
        if (ragValue.length > 20) {
          folderSay('1つのフォルダに結べる案件は 20 件までです', true);
          return;
        }
      }
      const ragSame = Array.isArray(rag.own) ? Array.isArray(ragValue) && JSON.stringify(rag.own) === JSON.stringify(ragValue) : rag.own === ragValue;
      if (!ragSame) changes.push({ place: folderState.place, setting: rag.setting, value: ragValue });
    }
    for (const row of folderState.must_approve) {
      const value = textToTri(folderMustSelects.get(row.setting).value);
      if (value !== row.own) changes.push({ place: folderState.place, setting: row.setting, value });
    }
    const auto = textToTri($('folder-auto').value);
    if (auto !== folderState.host_key_auto_accept.own) {
      changes.push({ place: folderState.place, setting: folderState.host_key_auto_accept.setting, value: auto });
    }
    for (const [id, row] of [['folder-ai-env', folderState.ai_shell_inherit_env], ['folder-ai-rc', folderState.ai_shell_load_rc]]) {
      const value = textToTri($(id).value);
      if (value !== row.own) changes.push({ place: folderState.place, setting: row.setting, value });   // オンは確認の画面を通る。オフ・引き継ぐは確認なし
    }
    if (changes.length === 0) {
      folderSay('変更された設定はありません');
      return;
    }
    await submitProtected({ mode: 'set', changes }, folderSay, reloadFolder);
  }));

  // ---- 「違う鍵」の受け入れ直しの窓（古い鍵と新しい鍵の指紋を並べ、機器の名前を打って一致したときだけ差し替える）
  const replaceDialog = $('replace-dialog');
  let replaceTab = null;   // 窓が確認している対象のタブ

  const closeReplaceDialog = () => {
    if (replaceDialog.open) replaceDialog.close();
    $('replace-name').value = '';
    replaceTab = null;
  };

  const openReplaceDialog = (tab, message = '') => {
    const info = tab.replaceInfo;
    if (info === null) return;
    replaceTab = tab;
    const multi = info.stage && info.stage.count > 1;
    $('replace-stage').textContent = multi ? `経由する段：${info.stage.label}（踏み台。この段の機器の SSH ホストキーが異なります）` : '';
    $('replace-stage').className = multi ? 'cp-prompt-line cp-replace-stage-strong' : 'cp-prompt-line';
    $('replace-stage').hidden = !multi;
    $('replace-target').textContent = `機器：${info.host}:${info.port === null ? '' : info.port}`;
    $('replace-old').textContent = `登録済みのフィンガープリント：${info.old_key_type} ${info.old_fingerprint}`;
    $('replace-new').textContent = `現在のフィンガープリント：${info.new_key_type} ${info.new_fingerprint}`;
    $('replace-name-label').textContent = `確認のため、機器名「${info.type_name}」を入力してください`;
    $('replace-name').value = '';
    $('replace-message').textContent = message;
    if (!replaceDialog.open) replaceDialog.showModal();
    $('replace-cancel').focus();   // 開いたときの入力の位置は「やめる」。名前は、あとから選んで打つ
  };

  const answerReplace = accept => {
    const tab = replaceTab;
    if (tab === null) return;
    const info = tab.replaceInfo;
    if (accept) {
      const name = $('replace-name').value;
      if (info === null || tab.pendingParams === null) {
        closeReplaceDialog();
        return;
      }
      if (!name.trim()) {
        $('replace-message').textContent = '機器名を入力してください';
        return;
      }
      closeReplaceDialog();
      connectTab(tab, tab.pendingParams, null, false, { passcode: info.replace_passcode, name });
      return;
    }
    closeReplaceDialog();
    if (info === null) return;
    tab.replaceInfo = null;
    tab.pendingParams = null;
    tab.heldPassword = '';
    callApi(() => api().cancel_host_key(info.replace_passcode));   // 確認を捨てる。記録は変えない
    showBand(tab, 'error', ['再登録を取り消しました。known_hosts は変更していません'], 'replace_cancelled');
  };
  $('replace-ok').addEventListener('click', () => answerReplace(true));
  $('replace-cancel').addEventListener('click', () => answerReplace(false));
  replaceDialog.addEventListener('cancel', event => {
    event.preventDefault();   // Esc は「やめる」と同じ
    answerReplace(false);
  });
  $('replace-name').addEventListener('keydown', event => {
    if (event.key === 'Enter') {
      event.preventDefault();
      answerReplace(true);
    }
  });
  bandReplace.addEventListener('click', () => {
    if (current !== null && current.replaceInfo !== null) openReplaceDialog(current);
  });

  // ---------------------------------------------------------------- 機器一覧の編集（REQ-28）
  // 機器を足す・直す・消す・複製、フォルダを足す・名前を変える・消す。入力の誤りは欄ごとの理由を欄の下に出し、窓は閉じない。
  // 機器のフォルダを移す・前に無かった聞く形を足すときは、保護された設定の確認の窓（protect-dialog）を通す（書くのはその窓の答えだけ）。
  // 文字はすべて textContent（または value）で入れる。

  const editSay = (text, isError = false) => sayTo('devices-edit-message', text, isError);

  // 書いたあと：選んでいる機器・フォルダの名前を新しい名前に替え、消えたものは選びを外し、機器一覧を読み直す
  const afterEdit = async (result, text = '') => {
    const lower = value => String(value).toLowerCase();
    for (const [from, to] of (result.renamed || [])) {
      if (selectedDevice !== null && lower(selectedDevice) === lower(from)) selectedDevice = to;
      for (const name of Array.from(selectedDevices)) {
        if (lower(name) === lower(from)) {
          selectedDevices.delete(name);
          selectedDevices.add(to);
        }
      }
    }
    for (const [from, to] of [...(result.folders_renamed || []), ...(result.folders_moved || [])]) {
      if (selectedFolder !== null && (selectedFolder === from || selectedFolder.startsWith(`${from}/`))) {
        selectedFolder = `${to}${selectedFolder.slice(from.length)}`;
      }
    }
    if (selectedDevice !== null && (result.removed || []).some(name => lower(name) === lower(selectedDevice))) selectedDevice = null;
    for (const name of Array.from(selectedDevices)) {
      if ((result.removed || []).some(removed => lower(removed) === lower(name))) selectedDevices.delete(name);
    }
    if (selectedFolder !== null && (result.folders_removed || []).includes(selectedFolder)) selectedFolder = null;
    await loadDevices();
    updateEditButtons();
    refreshOpenAi();   // フォルダを移すと、使える LLM プロファイルが変わる
    if (text) editSay(text);
  };

  // ---- 名前を入れる小さな窓（複製・フォルダを足す・フォルダの名前を変える）
  const nameDialog = $('name-dialog');
  let nameNow = null;   // { submit: 名前 → 結果, text: 成功の文 }

  const closeNameDialog = () => {
    if (nameDialog.open) nameDialog.close();
    nameNow = null;
  };

  const openNameDialog = (title, prompt, label, initial, submit, text) => {
    $('name-title').textContent = title;
    // ボタンの文字は、押すと何が起きるか分かる動詞にする（鉄則 24）
    $('name-ok').textContent = title.includes('複製') ? '複製する' : title.includes('追加') ? '追加する' : title.includes('名前') ? '名前を変更' : '決める';
    $('name-prompt').textContent = prompt;
    $('name-label').textContent = label;
    $('name-input').value = initial;
    $('name-error').textContent = '';
    nameNow = { submit, text };
    if (!nameDialog.open) nameDialog.showModal();
    $('name-input').focus();
    $('name-input').select();
  };

  const answerName = guarded('name', async () => {   // ［OK］の二度押し・Enter の連打で2回送らない
    const now = nameNow;
    if (now === null) return;
    const result = await callApi(() => now.submit($('name-input').value));
    if (!result.ok) {
      $('name-error').textContent = (result.errors && result.errors.name) || result.message;   // 誤りは窓の中に出し、閉じない
      return;
    }
    closeNameDialog();
    await afterEdit(result, now.text);
  });
  $('name-ok').addEventListener('click', answerName);
  $('name-cancel').addEventListener('click', closeNameDialog);
  nameDialog.addEventListener('cancel', event => {
    event.preventDefault();
    closeNameDialog();
  });
  $('name-input').addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.isComposing) {   // 日本語の変換を決める Enter では決めない
      event.preventDefault();
      answerName();
    }
  });

  // ---- 消す前の確認の窓（初めの入力の位置は「やめる」）
  const removeDialog = $('remove-dialog');
  let removeNow = null;   // { run: 消す呼び出し, text: 成功の文 }

  const closeRemoveDialog = () => {
    if (removeDialog.open) removeDialog.close();
    removeNow = null;
  };

  const openRemoveDialog = (title, body, detail, run, text) => {
    $('remove-title').textContent = title;
    $('remove-body').textContent = body;
    $('remove-detail').textContent = detail;
    removeNow = { run, text };
    if (!removeDialog.open) removeDialog.showModal();
    $('remove-cancel').focus();   // 開いたときの入力の位置は「やめる」。Enter で消してしまわないように
  };

  $('remove-ok').addEventListener('click', async () => {
    const now = removeNow;
    if (now === null) return;
    closeRemoveDialog();
    const result = await callApi(now.run);
    if (!result.ok) {
      editSay(result.message, true);
      return;
    }
    await afterEdit(result, now.text);
  });
  $('remove-cancel').addEventListener('click', closeRemoveDialog);
  removeDialog.addEventListener('cancel', event => {
    event.preventDefault();   // Esc は「やめる」と同じ
    closeRemoveDialog();
  });

  // ---------------------------------------------------------------- 機器一覧を取り込む（REQ-78）
  // ファイルを選ぶ → 取り込む先のフォルダ → 確認（何台入るか・入らない行と理由・使わない列・足りない認証情報・作るフォルダ）→ 取り込む。
  // 表を読む・UnisonPilot の台帳に読み替える処理は Python（確認の口 devices_import_preview）。ここは要求を作って結果を描くだけ。
  // 文字はすべて textContent で入れる（機器の名前・理由・列の名前も同じ）。パスワードらしい列は、見出しの名前だけが届く。
  // 「取り込む」は、人が実際に押したとき（isTrusted が真）だけ動く。書くのは、確認で受けた札と引き換えの devices_import だけ。
  const importDialog = $('import-dialog');
  let importNow = null;   // { token: 確認の札（無ければ null）, platforms: 機種が分からない行の選び方（行の番号 → 機種） }
  const importSay = (text, isError = false) => sayTo('import-message', text, isError);

  const closeImport = () => {
    if (importDialog.open) importDialog.close();
    importNow = null;
  };

  const openImport = folder => {
    $('import-file').value = '';
    $('import-folder').value = folder || '';
    $('import-folder-list').replaceChildren(...Array.from(folderCommandCounts.keys()).map(path => {
      const option = document.createElement('option');
      option.value = path;
      return option;
    }));
    $('import-view').replaceChildren();
    $('import-apply').disabled = true;
    importSay('');
    importNow = { token: null, platforms: {} };
    if (!importDialog.open) importDialog.showModal();
    $('import-file').focus();
  };

  const importSection = (title, lines) => {
    const box = document.createElement('div');
    box.className = 'cp-import-section';
    box.append(lineOf('cp-section-title', title), ...lines.map(text => lineOf('cp-protect-item', text)));
    return box;
  };

  const importDevicesTable = devices => {
    const table = document.createElement('table');
    table.className = 'pilot-table';
    const thead = document.createElement('thead');   // 見出しは thead（長い表でも上に止まる）、機器の行は tbody（1行おきの色）
    const head = document.createElement('tr');
    for (const title of ['機器名', 'フォルダ', '接続方式', 'ホスト', 'ポート', '機種', '認証情報']) {
      const cell = document.createElement('th');
      cell.textContent = title;
      head.append(cell);
    }
    thead.append(head);
    const tbody = document.createElement('tbody');
    table.append(thead, tbody);
    for (const device of devices) {
      const row = document.createElement('tr');
      for (const text of [device.name, device.folder || '（最上位）', device.kind, device.host, String(device.port), device.platform, device.credential]) {
        const cell = document.createElement('td');
        cell.textContent = text;
        row.append(cell);
      }
      tbody.append(row);
    }
    const wrap = document.createElement('div');
    wrap.className = 'pilot-table-wrap';
    wrap.append(table);
    return wrap;
  };

  // 機種が分からない行：行ごとに選ぶ（既定は取り込まない）。選び方を変えると、確認を作り直す
  const importPlatformRow = item => {
    const row = document.createElement('div');
    row.className = 'cp-import-platform';
    row.append(lineOf('cp-protect-item', `${item.row} 行目  ${item.name}（platform: ${item.platform || '（空）'}）`));
    const select = document.createElement('select');
    select.className = 'pilot-input';
    for (const [value, text] of [['', '取り込まない（既定）'], ['linux', 'Linux として取り込む'], ['cisco-ios', 'Cisco IOS として取り込む']]) {
      const option = document.createElement('option');
      option.value = value;
      option.textContent = text;
      select.append(option);
    }
    select.value = item.chosen;
    select.addEventListener('change', () => {
      const now = importNow;
      if (now === null) return;
      if (select.value) now.platforms[String(item.row)] = select.value;
      else delete now.platforms[String(item.row)];
      importPreview();
    });
    row.append(select);
    return row;
  };

  const renderImport = result => {
    const parts = [];
    if (result.ledger) parts.push(lineOf('cp-prompt-line', 'UnisonPilot の台帳として読みます'));
    parts.push(lineOf('cp-section-title', `取り込む機器（${result.count} 台）`));
    if (result.count > 0) parts.push(importDevicesTable(result.add));
    if (result.new_folders.length > 0) parts.push(importSection(`作るフォルダ（${result.new_folders.length}）`, result.new_folders));
    if (result.errors.length > 0) {
      parts.push(importSection(`エラー（${result.errors.length}。直すまで取り込めません）`,
        result.errors.map(item => `${item.row === null ? '' : `${item.row} 行目 `}${item.column ? `${item.column}: ` : ''}${item.message}`)));
    }
    if (result.not_imported.length > 0) {
      parts.push(importSection(`入らない行（${result.not_imported.length}）`,
        result.not_imported.map(item => `${item.row} 行目  ${item.name}  ${item.reason}`)));
    }
    if (result.unknown_platform.length > 0) {
      const box = importSection(`機種が分からない行（${result.unknown_platform.length}。選んだ行だけ取り込みます）`, []);
      box.append(...result.unknown_platform.map(importPlatformRow));
      parts.push(box);
    }
    if (result.skipped.length > 0) parts.push(importSection(`飛ばす機器（中身が同じ。${result.skipped.length}）`, result.skipped.map(item => `${item.folder}  ${item.name}`)));
    if (result.existing.length > 0) {
      parts.push(importSection(`既にある機器（変えません。${result.existing.length}）`, result.existing.map(item => (item.moved
        ? `${item.name}  別のフォルダ。移動しません（今: ${item.folder} / 取り込み: ${item.requested_folder}）。違う欄: ${item.differing.join('・')}`
        : `${item.folder}  ${item.name}  違う欄: ${item.differing.join('・')}`))));
    }
    if (result.unused_columns.length > 0) parts.push(importSection(`使わない列（${result.unused_columns.length}）`, [result.unused_columns.join('・')]));
    if (result.secret_columns.length > 0) {
      parts.push(importSection(`読まなかった列（パスワードなどの秘密が入る列。${result.secret_columns.length}）`, [result.secret_columns.join('・')]));
    }
    if (result.missing_credentials.length > 0) {
      parts.push(importSection(`CommandPilot に無い認証情報（${result.missing_credentials.length}。取り込みは止めません）`,
        result.missing_credentials.map(item => `${item.message}（使う機器: ${item.devices.join('・')}）`)));
    }
    if (result.ledger && !result.credentials_checked) {
      parts.push(lineOf('cp-prompt-line', '認証情報の一覧を読めないため、登録されているかを調べていません'));
    }
    $('import-view').replaceChildren(...parts);
  };

  const importPreview = async () => {
    const now = importNow;
    if (now === null) return;
    const request = { file: $('import-file').value, folder: $('import-folder').value, platforms: { ...now.platforms } };
    now.token = null;
    now.previewSeq = (now.previewSeq || 0) + 1;   // 頼みごとの通し番号（後から頼んだ確認・欄を変えて捨てた確認より古い答えは使わない）
    const seq = now.previewSeq;
    $('import-apply').disabled = true;
    const result = await callApi(() => api().devices_import_preview(request));
    if (importNow !== now || now.previewSeq !== seq) return;   // 待っている間に閉じた・開き直した・頼み直した・ファイルか取り込む先を変えた
    if (!result.ok) {
      $('import-view').replaceChildren();
      importSay(result.message, true);
      return;
    }
    importSay('');
    renderImport(result);
    now.token = result.token;
    $('import-apply').disabled = !result.can_import;
  };

  // 確認のあとに、ファイルか取り込む先を変えたとき：古い確認は使えない（札を捨て、機種の選び方を空にし、表を消して、押し直しを案内する）
  const dropImportPreview = () => {
    const now = importNow;
    if (now === null) return;
    const hadPreview = now.token !== null || $('import-view').children.length > 0;
    now.token = null;
    now.previewSeq = (now.previewSeq || 0) + 1;   // 待っている確認の答えは、届いても使わない（変える前のファイルの札で取り込まない）
    now.platforms = {};
    $('import-apply').disabled = true;
    $('import-view').replaceChildren();
    importSay(hadPreview ? '取り込む内容が変わりました。もう一度［確認する］を押してください' : '');
  };
  $('import-file').addEventListener('input', dropImportPreview);
  $('import-folder').addEventListener('input', dropImportPreview);

  $('import-check').addEventListener('click', () => {
    if (importNow === null) return;
    importNow.platforms = {};   // ファイルを読み直すときは、前の選び方を持ち越さない
    importPreview();
  });

  $('import-choose').addEventListener('click', async () => {
    const now = importNow;
    if (now === null) return;
    const result = await callApi(() => api().devices_import_choose_file($('import-file').value));
    if (importNow !== now) return;   // 選んでいる間に窓を閉じた・開き直した
    if (!result.ok) {
      importSay(result.message, true);   // 窓が開けないときは、パスを直接入力してもらう
      return;
    }
    if (result.path) {
      $('import-file').value = result.path;
      dropImportPreview();   // 別のファイルを選んだので、前の確認は使えない
    }
  });

  // ひな形を保存（REQ-95）：保存先を選ぶ窓は Python が開き、書くのも Python（画面からパスは渡さない）。同じ名前のファイルを置き換えるかは、その窓が確かめる。
  // 保存できたら保存先を知らせ、そのパスを「取り込むファイル」の欄にも入れる。選ばずに閉じたら何もしない
  $('import-template').addEventListener('click', async () => {
    if (importNow === null) return;
    const now = importNow;
    const result = await callApi(() => api().devices_template_save());
    if (importNow !== now) return;   // 待っている間に閉じた・開き直した
    if (!result.ok) {
      importSay(result.message, true);   // 窓が開けない・同じ名前がある・書けない：理由を出す
      return;
    }
    if (result.path) {
      $('import-file').value = result.path;
      dropImportPreview();   // 欄の中身が変わったので、前の確認は使えない
      importSay(`ひな形を保存しました（今の機器 ${result.devices} 台入り）: ${result.path}。機器を書き足してから［確認する］を押してください`);
    }
  });

  $('import-apply').addEventListener('click', async event => {
    if (event.isTrusted !== true) return;   // JavaScript から作ったクリックでは取り込まない（取り込むのは、人が実際に取り込みを押したときだけ）
    const now = importNow;
    if (now === null || now.token === null) return;
    const token = now.token;
    now.token = null;   // 札は1回だけ。押せるのは、確認し直したあと
    $('import-apply').disabled = true;
    const result = await callApi(() => api().devices_import(token));
    if (!result.ok) {
      importSay(result.message, true);   // 確認のあとに機器一覧が変わった等：何も書いていない。もう一度［確認する］から
      return;
    }
    closeImport();
    if (result.applied) {
      const folders = result.folders_created > 0 ? `（フォルダ ${result.folders_created} 個を作りました）` : '';
      await afterEdit(result, typeof result.imported === 'number' ? `${result.imported} 台を取り込みました${folders}` : '取り込むものはありませんでした');
      return;
    }
    openProtect(result, editSay, afterEdit);   // 確認の窓が要る計画のとき：「変更する」を押したときだけ書かれる
  });

  $('import-cancel').addEventListener('click', closeImport);
  importDialog.addEventListener('cancel', event => {
    event.preventDefault();   // Esc は「閉じる」と同じ
    closeImport();
  });

  // ---- 機器の窓（足す・直すで共通）
  const deviceDialog = $('device-dialog');
  const NEW_FOLDER_VALUE = '';   // フォルダの選択の欄の「新しいフォルダ…」の値（いつも最後に出る。選んだままでは保存できない）
  const DEV_FIELDS = ['name', 'host', 'kind', 'port', 'username', 'encoding', 'hostname', 'folder', 'key_file', 'jump_hosts',
    'keepalive', 'legacy_ssh', 'data_bits', 'parity', 'stop_bits', 'flow_control', 'dtr', 'rts', 'enter', 'backspace',
    'no_resize_notice', 'platform', 'shell', 'no_marker', 'credential', 'login_username', 'login_password', 'hop_vrf', 'hop_source'];
  const DEV_CHECKS = new Set(['legacy_ssh', 'dtr', 'rts', 'no_marker']);
  const DEV_DEFAULT_PORTS = { ssh: '22', telnet: '23', serial: '9600' };
  const devEl = field => $(`dev-${field.replace(/_/g, '-')}`);
  const devErrorEl = field => $(`dev-error-${field.replace(/_/g, '-')}`);
  let deviceNow = null;       // { original: 直す元の名前（足すときは空） }
  let devKindBefore = 'ssh';  // 方式を切り替えたとき、前の方式の既定のポートのままなら新しい既定に替える

  const fillSelect = (select, entries, value) => {
    const options = entries.map(([optionValue, text]) => {
      const option = document.createElement('option');
      option.value = optionValue;
      option.textContent = text;
      return option;
    });
    select.replaceChildren(...options);
    select.value = value;
  };

  // 方式に合わない欄のまとまりは隠す（隠した欄の値は、保存のとき既定に戻る）
  const updateDeviceKind = () => {
    const kindValue = devEl('kind').value;
    for (const el of deviceDialog.querySelectorAll('[data-dev-kinds]')) {
      el.hidden = !el.dataset.devKinds.split(' ').includes(kindValue);
    }
    const serial = kindValue === 'serial';
    $('dev-host-label').textContent = serial ? 'ポート名（COM3・/dev/cu.usbserial-…・usb:… の形）' : 'IP アドレス/ホスト名';
    $('dev-port-label').textContent = serial ? 'ボーレート（bps）' : 'ポート';
    $('dev-serial-port-wrap').hidden = !serial;
    $('dev-host-wrap').hidden = serial && $('dev-serial-port').value !== MANUAL_PORT;
    // シリアルの速度は、シリアルの詳細の中の欄で入れる（ふだんは 9600 のまま。値は同じ「ポート」の欄に入る）
    $('dev-port-wrap').hidden = serial;
    if (serial) $('dev-serial-speed').value = devEl('port').value;
    if (devEl('port').value.trim() === DEV_DEFAULT_PORTS[devKindBefore]) devEl('port').value = DEV_DEFAULT_PORTS[kindValue];
    if (serial && devKindBefore !== 'serial' && $('dev-serial-port').value && $('dev-serial-port').value !== MANUAL_PORT) {
      devEl('host').value = $('dev-serial-port').value;
    }
    devKindBefore = kindValue;
  };
  devEl('kind').addEventListener('change', updateDeviceKind);
  $('dev-serial-speed').addEventListener('input', () => { devEl('port').value = $('dev-serial-speed').value; });
  // シリアルの速度を自動で探す（よく使う速度で順に開き、Enter を1回ずつ送る。人がボタンを押したときだけ）
  const probeSpeed = async (port, settings, say) => {
    if (!port) {
      say('先にシリアルポートを選択してください', true);
      return null;
    }
    say('検出中…（ボーレートごとに Enter を1回送信します。10 秒ほどかかります）');
    const result = await callApi(() => api().serial_probe_speed(port, settings.data_bits, settings.parity, settings.stop_bits),
      'ボーレートを検出できませんでした');
    if (!result.ok) {
      say(result.message, true);
      return null;
    }
    if (result.speed === null) {
      const errors = result.errors.length > 0 ? `（開けなかった理由：${result.errors.join('・')}）` : '';
      say(`応答を読めるボーレートが見つかりませんでした。機器の電源とケーブル、データビット・パリティを確認してください${errors}`, true);
      return null;
    }
    say(`${result.speed} bps で正常な応答を確認しました。ボーレート欄に入力しました（保存は［保存］を押したとき）`);
    return result.speed;
  };
  $('dev-speed-probe').addEventListener('click', async () => {
    const speed = await probeSpeed(devEl('host').value.trim(), {
      data_bits: Number(devEl('data-bits').value), parity: devEl('parity').value, stop_bits: Number(devEl('stop-bits').value)
    }, (text, isError = false) => sayTo('dev-speed-probe-message', text, isError));
    if (speed !== null) {
      $('dev-serial-speed').value = String(speed);
      devEl('port').value = String(speed);
    }
  });
  let devSerialPorts = [];
  $('dev-serial-port').addEventListener('change', () => {
    const value = $('dev-serial-port').value;
    if (value !== MANUAL_PORT) devEl('host').value = value;
    updateDeviceKind();
  });
  $('dev-serial-port').addEventListener('focus', async () => {
    devSerialPorts = await loadSerialPorts();
    fillPortSelect($('dev-serial-port'), devSerialPorts, devEl('host').value, item => item.value);
  });

  // 機種が cisco-ios のときは、シェルの種類と終わりの目印の欄を隠し、「ネットワーク機器では使いません」と出す（値は残す。設定は誤りにしない）
  const updatePlatformNote = () => {
    const network = devEl('platform').value === 'cisco-ios';
    $('dev-linux-ai').hidden = network;
    $('dev-platform-note').hidden = !network;
  };
  devEl('platform').addEventListener('change', updatePlatformNote);
  devEl('shell').addEventListener('change', updatePlatformNote);

  const showDeviceErrors = (errors, message) => {
    const known = new Set(DEV_FIELDS);
    for (const field of DEV_FIELDS) {
      const text = errors && errors[field] ? errors[field] : '';
      devErrorEl(field).textContent = text;
      devErrorEl(field).hidden = text === '';
    }
    const extra = Object.entries(errors || {}).filter(([field]) => !known.has(field)).map(([field, text]) => `${field}${text}`);
    $('dev-message').textContent = [message, ...extra].filter(Boolean).join('　');
  };

  // 機器の窓の安全の表示（表示だけ。REQ-60）：各行に、その値をどこから引き継いだか（フォルダのパス・全体の設定・組み込みの初期値）を出す。
  // 変えるのは、フォルダの設定の窓（「フォルダの設定を開く…」で、この機器のフォルダを開く）
  const renderDeviceSafety = safety => {
    $('dev-safety').hidden = false;
    $('dev-open-folder-settings').hidden = safety === null;
    if (safety === null) {
      $('dev-safety').replaceChildren(lineOf('cp-prompt-line', '新しい機器です。所属フォルダは記録されます。適用される安全設定は、選択したフォルダで決まります。'));
      return;
    }
    const from = label => `（継承元：${label}）`;
    const lines = [
      lineOf('cp-prompt-line cp-dev-safety-title', 'この機器に適用されている安全設定（フォルダの設定で決まります。ここでは変更できません）'),
      lineOf('cp-prompt-line', `使用できる LLM プロファイル：${safety.llm_text}${from(safety.llm_source_label)}`),
      ...safety.must_approve.map(item => lineOf('cp-prompt-line', `承認必須：${item.label} ${item.on ? 'オン' : 'オフ'}${from(item.source_label)}`)),
      lineOf('cp-prompt-line', `SSH ホストキーの自動受け入れ（登録済みのものと異なる場合のみ）：${safety.host_key_auto_accept ? 'オン' : 'オフ'}${from(safety.host_key_source_label)}`)
    ];
    if (typeof safety.ai_shell_inherit_env === 'boolean') {   // REQ-63：AI 用のシェルの設定と、効いている「常に承認」の件数
      lines.push(
        lineOf('cp-prompt-line', `AI 用シェルにユーザーの環境変数を引き継ぐ：${safety.ai_shell_inherit_env ? 'オン' : 'オフ'}${from(safety.ai_shell_inherit_env_source_label)}`),
        lineOf('cp-prompt-line', `AI 用シェルでユーザーのシェル設定を読み込む：${safety.ai_shell_load_rc ? 'オン' : 'オフ'}${from(safety.ai_shell_load_rc_source_label)}`),
      );
    }
    if (safety.pending) {
      lines.push(lineOf('cp-setting-note cp-setting-note-pending',
        'この機器は、手動で編集されたフォルダに属しており、画面で確認するまで安全側の値で動作しています'));
    }
    $('dev-safety').replaceChildren(...lines);
  };
  // 機器の窓の「フォルダの設定を開く…」：この機器のフォルダを、機器の窓の上に開く（機器の窓は閉じないので、書きかけの入力は消えない）。
  // 閉じたら、安全の表示だけを読み直す（機器の欄には触らない）
  $('dev-open-folder-settings').addEventListener('click', () => {
    const now = deviceNow;
    if (now === null || !now.safetyFolder) return;
    const name = now.original;
    openFolderSettings(now.safetyFolder, {
      say: (text, isError) => sayTo('dev-message', text, isError),
      onClose: async () => {
        if (deviceNow === null || deviceNow.original !== name) return;
        const detail = await callApi(() => api().device_detail(name), '機器の設定を読めませんでした');
        if (detail.ok && deviceNow !== null && deviceNow.original === name) {
          deviceNow.safetyFolder = detail.safety ? detail.safety.folder : '';
          renderDeviceSafety(detail.safety);
        }
      }
    });
  });

  // フォルダを選ぶ欄：今あるフォルダと、最後に「新しいフォルダ…」（REQ-70）。選ぶと、その場でフォルダを作る欄が出る。
  // 勝手にフォルダを作ることはしない（人が名前を入れて［フォルダを作成］を押したときだけ作る）
  const showNewFolder = () => { $('dev-new-folder').hidden = devEl('folder').value !== NEW_FOLDER_VALUE; };
  const fillFolders = (folders, value) => {
    fillSelect(devEl('folder'), [...folders.map(path => [path, path]), [NEW_FOLDER_VALUE, '新しいフォルダ…']], value);
    $('dev-new-folder-name').value = '';
    showNewFolder();
  };
  devEl('folder').addEventListener('change', () => {
    showNewFolder();
    devErrorEl('folder').textContent = '';   // 選び直したら、前の選び方への理由は消す
    devErrorEl('folder').hidden = true;
  });

  const fillDevice = detail => {
    const fields = detail.fields;
    const folders = detail.folders.includes(fields.folder) || !fields.folder ? detail.folders : [...detail.folders, fields.folder];
    fillFolders(folders, fields.folder || NEW_FOLDER_VALUE);   // 初めての起動（「シリアル」のほかにフォルダが無い）では、Python が空を返す
    const names = fields.credential && !detail.credentials.includes(fields.credential)
      ? [...detail.credentials, fields.credential] : detail.credentials;
    fillSelect(devEl('credential'), [['', '（なし）'], ...names.map(name => [name, name])], fields.credential || '');
    for (const field of DEV_FIELDS) {
      if (field === 'folder' || field === 'credential') continue;
      const value = fields[field];
      if (DEV_CHECKS.has(field)) devEl(field).checked = value === true;
      else devEl(field).value = Array.isArray(value) ? value.join(',') : String(value === null || value === undefined ? '' : value);
    }
    devKindBefore = devEl('kind').value;
  };

  // 機器の窓で、その場でフォルダを作る（REQ-70）：今のフォルダの追加の口（folder_add）をそのまま呼ぶ。作るのはいちばん上のフォルダで、
  // 設定はすべて「親フォルダから継承」。作れたら選べるフォルダを読み直し、作ったフォルダを選んだ状態にする
  const createDeviceFolder = guarded('device-folder', async () => {   // 二度押しで同じフォルダを2回作りに行かない
    const now = deviceNow;
    if (now === null) return;
    const name = $('dev-new-folder-name').value;
    devErrorEl('folder').textContent = '';
    devErrorEl('folder').hidden = true;
    const result = await callApi(() => api().folder_add('', name));
    if (!result.ok) {
      devErrorEl('folder').textContent = result.message || 'フォルダを作れませんでした';
      devErrorEl('folder').hidden = false;
      return;
    }
    const detail = await callApi(() => api().device_detail(now.original), '機器の設定を読めませんでした');
    if (!detail.ok) {
      devErrorEl('folder').textContent = detail.message;
      devErrorEl('folder').hidden = false;
      return;
    }
    if (deviceNow !== now) return;
    const made = detail.folders.includes(name.trim()) ? name.trim() : (detail.folders[detail.folders.length - 1] || '');
    fillFolders(detail.folders, made);
    sayTo('dev-message', `フォルダ「${made}」を作りました。このフォルダに機器を保存できます`, false);
    await afterEdit(result, '');
  });
  $('dev-new-folder-create').addEventListener('click', createDeviceFolder);

  const collectDevice = () => {
    const result = {};
    for (const field of DEV_FIELDS) result[field] = DEV_CHECKS.has(field) ? devEl(field).checked : devEl(field).value;
    return result;
  };

  const closeDeviceDialog = () => {
    if (deviceDialog.open) deviceDialog.close();
    deviceNow = null;
  };

  // folder は、足すときに初めから入れておくフォルダ（フォルダの右クリックの「この中に機器を足す」。無ければ選んでいるフォルダ）
  let lastPlatform = '';   // 前回保存した機器の機種（画面は保存場所を使わない決まりなので、アプリを開いている間だけ）
  const openDeviceDialog = async (name, folder) => {
    editSay('');
    const detail = await callApi(() => api().device_detail(name), '機器の設定を読めませんでした');
    if (!detail.ok) {
      editSay(detail.message, true);
      return;
    }
    deviceNow = { original: detail.original };
    $('dev-title').textContent = detail.new ? '機器を追加' : `機器を編集：${detail.original}`;
    fillDevice(detail);
    if (detail.new && (lastPlatform === 'linux' || lastPlatform === 'cisco-ios')) devEl('platform').value = lastPlatform;
    devSerialPorts = Array.isArray(detail.serial_ports) ? detail.serial_ports : [];
    fillPortSelect($('dev-serial-port'), devSerialPorts, devEl('kind').value === 'serial' ? devEl('host').value : '', item => item.value);
    const preset = typeof folder === 'string' ? folder : selectedFolder;
    if (detail.new && preset !== null && detail.folders.includes(preset)) devEl('folder').value = preset;
    showNewFolder();
    updateDeviceKind();
    updatePlatformNote();
    showDeviceErrors({}, '');
    deviceNow.snapshot = JSON.stringify(collectDevice());   // 書きかけの変更があるかを、閉じるときに比べる
    deviceNow.discardAsked = false;
    deviceNow.safetyFolder = detail.safety ? detail.safety.folder : '';
    renderDeviceSafety(detail.safety);
    if (!deviceDialog.open) deviceDialog.showModal();
    devEl('name').focus();
  };

  const saveDevice = guarded('device-save', async () => {   // 二度押しで2回保存しない
    const now = deviceNow;
    if (now === null) return;
    showDeviceErrors({}, '');
    const result = await callApi(() => api().device_save(now.original, collectDevice()));
    if (!result.ok) {
      const errors = { ...result.errors };
      if (errors.folder && devEl('folder').value === NEW_FOLDER_VALUE) {   // REQ-70：フォルダを作る前は、Python が断る（空のフォルダ）。何をすればよいかを出す
        errors.folder = '先に、新しいフォルダの名前を入れて［フォルダを作成］を押してください';
      }
      showDeviceErrors(errors, result.message);   // 欄ごとの理由を欄の下に出す。窓は閉じない（何も保存していない）
      return;
    }
    lastPlatform = devEl('platform').value;   // 新しい機器の機種の初めの値は、前回保存した機種にする（鉄則 12。アプリを開いている間だけ覚える）
    closeDeviceDialog();
    if (result.applied) {
      await afterEdit(result, result.changed === false ? '変更された欄はありません' : '保存しました');
      return;
    }
    openProtect(result, editSay, afterEdit);   // 移す・聞く形を足す：確認の窓。「移す／変更する」を押したときだけ書かれる
  });
  $('dev-save').addEventListener('click', saveDevice);
  // 書きかけの変更があるときは、1回目の「キャンセル」で知らせ、2回目で捨てて閉じる（鉄則 23）
  const cancelDeviceDialog = () => {
    const now = deviceNow;
    if (now !== null && !now.discardAsked && JSON.stringify(collectDevice()) !== now.snapshot) {
      now.discardAsked = true;
      $('dev-message').textContent = '書きかけの変更があります。もう一度［キャンセル］を押すと、保存せずに閉じます';
      return;
    }
    closeDeviceDialog();
  };
  $('dev-cancel').addEventListener('click', cancelDeviceDialog);
  deviceDialog.addEventListener('cancel', event => {
    event.preventDefault();
    cancelDeviceDialog();
  });

  // ---- 機器一覧のボタン
  $('device-add').addEventListener('click', () => openDeviceDialog('', undefined));
  $('device-edit').addEventListener('click', () => {
    if (selectedDevice !== null) openDeviceDialog(selectedDevice);
  });
  $('device-duplicate').addEventListener('click', () => {
    if (selectedDevice === null) return;
    const source = selectedDevice;
    openNameDialog('機器を複製', `機器「${source}」の設定をコピーし、名前を変えて同じフォルダに追加します。`, '新しい名前',
      `${source}-copy`, name => api().device_duplicate(source, name), '複製しました');
  });
  $('device-remove').addEventListener('click', () => {
    if (selectedDevice === null) return;
    const name = selectedDevice;
    openRemoveDialog('機器を削除', `機器「${name}」を機器一覧から削除します。`,
      '接続中のタブは切断されません。他の機器の踏み台に指定されている機器は削除できません。',
      () => api().device_remove(name), '削除しました');
  });
  // フォルダを足す（parent は、足す先のフォルダのパス。空は最上位）。機器一覧のボタンと、フォルダの右クリックのメニューが使う
  const addFolderIn = parent => {
    openNameDialog('フォルダを追加', parent ? `フォルダ「${parent}」の中に追加します。` : '最上位に追加します。', 'フォルダの名前', '',
      name => api().folder_add(parent, name), 'フォルダを追加しました（LLM の許可・承認必須・SSH ホストキーの自動受け入れは、すべて親フォルダから継承します）');
  };
  $('folder-add').addEventListener('click', () => addFolderIn(selectedFolder === null ? '' : selectedFolder));
  $('folder-menu-add-device').addEventListener('click', () => {
    if (folderMenuPath !== null) openDeviceDialog('', folderMenuPath);
  });
  $('folder-menu-add-folder').addEventListener('click', () => {
    if (folderMenuPath !== null) addFolderIn(folderMenuPath);
  });
  $('folder-menu-import').addEventListener('click', () => {
    if (folderMenuPath !== null) openImport(folderMenuPath);   // 取り込む先の初めの値は、右クリックしたフォルダ（REQ-78）
  });
  // 右クリックのメニューから、画面に出していない編集のボタンと同じ処理を呼ぶ（2026-11-20 の画面の整理）
  $('folder-menu-rename').addEventListener('click', () => $('folder-rename').click());
  $('folder-menu-remove').addEventListener('click', () => $('folder-remove').click());
  $('folder-menu-settings').addEventListener('click', () => $('folder-settings-open').click());
  $('device-menu-connect').addEventListener('click', () => connectSelected());
  $('device-menu-edit').addEventListener('click', () => $('device-edit').click());
  $('device-menu-duplicate').addEventListener('click', () => $('device-duplicate').click());
  $('device-menu-remove').addEventListener('click', () => $('device-remove').click());
  $('device-menu-add').addEventListener('click', () => openDeviceDialog('', deviceMenuFolder === null ? undefined : deviceMenuFolder));
  $('tree-menu-add-device').addEventListener('click', () => openDeviceDialog('', undefined));
  $('tree-menu-add-folder').addEventListener('click', () => addFolderIn(''));
  $('tree-menu-import').addEventListener('click', () => openImport(''));   // 取り込む先の初めの値は空（REQ-95）
  // 機器一覧の見出しの［＋］（REQ-95）：空いた所の右クリックと同じメニューを、ボタンのすぐ下に開く（もう一度押すと閉じる。↓キーでも開ける）
  const openAddMenu = () => {
    const rect = devicesAddButton.getBoundingClientRect();
    showMenu(treeMenu, rect.left, rect.bottom, false, devicesAddButton);
    devicesAddButton.setAttribute('aria-expanded', 'true');
  };
  devicesAddButton.addEventListener('click', () => {
    if (!treeMenu.hidden && menuOpener === devicesAddButton) hideMenus();
    else openAddMenu();
  });
  devicesAddButton.addEventListener('keydown', event => {
    if (event.key !== 'ArrowDown') return;
    event.preventDefault();
    openAddMenu();
  });
  deviceTree.addEventListener('contextmenu', event => {   // 機器一覧の何も無い所の右クリック：機器を追加・フォルダを追加
    if (event.target instanceof Element && event.target.closest('.cp-device, .cp-folder-row') !== null) return;
    event.preventDefault();
    showMenu(treeMenu, event.clientX, event.clientY);
  });

  // ドラッグで落としたとき（REQ-30）：機器はフォルダの欄だけを、フォルダは新しい口「フォルダを移す」を呼ぶ。
  // どちらも書かずに確認が返り、確認の窓（前と後の表）の「移す」を押したときだけ書かれる（今の機器の移動と同じ流れ）
  const dropOn = async (item, target) => {
    editSay('');
    const result = await callApi(() => (item.type === 'device'
      ? api().device_save(item.name, { folder: target })
      : api().folder_move(item.path, target)));
    if (!result.ok) {
      editSay(result.message, true);
      return;
    }
    if (result.applied) {   // 今の場所へ落としたなど、変わる所が無かったとき
      await afterEdit(result, result.changed === false ? '変更される箇所はありません' : '保存しました');
      return;
    }
    openProtect(result, editSay, afterEdit);
  };
  $('folder-rename').addEventListener('click', () => {
    if (selectedFolder === null) return;
    const path = selectedFolder;
    openNameDialog('フォルダの名前変更', `フォルダ「${path}」の名前を変更します。配下のフォルダと機器の所属も新しい名前に更新されます。許可などの設定は変わりません。`,
      '新しい名前', path.split('/').pop(), name => api().folder_rename(path, name), 'フォルダ名を変更しました');
  });
  $('folder-remove').addEventListener('click', () => {
    if (selectedFolder === null) return;
    const path = selectedFolder;
    const commands = folderCommandCounts.get(path) || 0;
    openRemoveDialog('フォルダを削除', `フォルダ「${path}」を削除します。`,
      commands > 0 ? `このフォルダの登録コマンド ${commands} 件も削除されます。機器またはフォルダが残っている場合は削除できません。`
        : '機器またはフォルダが残っている場合は削除できません。', () => api().folder_remove(path), 'フォルダを削除しました');
  });

  // ---------------------------------------------------------------- 登録コマンド（REQ-26）
  // 一覧（全体とフォルダ。出どころ付き）から選ぶ → 送る前の確認（送る先・送り方・中身の全文）→ 「送る」を押したときだけ送る。
  // 送っている間は帯に中止の2つのボタン（次を送らない／Ctrl+C も送る）を出す。文字はすべて textContent で入れる。

  const cmdDialog = $('commands-dialog');
  const cmdConfirmDialog = $('command-confirm-dialog');
  // 登録コマンドの一覧の直しは、設定の窓の「登録コマンド」のタブ（2026-11-20 の画面の整理）。選んで送る窓と、送る前の確認の窓は残す
  let cmdTab = null;           // 一覧を開いたタブ
  let cmdItems = [];           // 一覧（使える件。隠れた件を含む）
  let cmdSelected = null;      // 選んでいる件 { origin, name }
  let cmdAsk = null;           // 確認の画面に見せている件 { tab, gen, token }
  let cmdPlaces = [];          // 編集の窓の場所ごとの一覧
  let cmdEditSelected = null;  // 編集の窓で選んでいる件の名前
  let cmdRemoveArmed = null;   // 「本当に消す」を待っている件の名前

  const cmdSay = (id, text, isError = false) => {
    $(id).textContent = text;
    $(id).className = isError ? 'cp-prompt-line cp-cred-message-error' : 'cp-prompt-line';
  };

  const cmdCell = (row, text) => {
    const td = document.createElement('td');
    td.textContent = text;
    row.appendChild(td);
  };

  const modeText = item => {
    if (item.mode === 'wait') return `1行ずつ送信（${item.wait_seconds} 秒待つ）`;
    if (item.mode === 'continuous') return `連続して送信（間隔 ${item.line_interval_ms} ミリ秒）`;
    return `1行ずつ送信（プロンプトの表示を待つ。最大 ${item.prompt_timeout_seconds} 秒）`;
  };

  const renderCommandRows = () => {
    const rows = cmdItems.map(item => {
      const hidden = item.hidden_by !== '';
      const row = document.createElement('tr');
      row.className = hidden ? 'cp-cmd-row cp-cmd-hidden' : 'cp-cmd-row';
      if (!hidden && cmdSelected !== null && cmdSelected.origin === item.origin && cmdSelected.name === item.name) {
        row.setAttribute('aria-selected', 'true');
      }
      cmdCell(row, item.name);
      cmdCell(row, item.mode_label);
      cmdCell(row, hidden ? `${item.origin}（${item.hidden_by} の同名コマンドが優先されます）` : item.origin);
      cmdCell(row, item.description);
      if (!hidden) {
        row.addEventListener('click', () => {
          cmdSelected = { origin: item.origin, name: item.name };
          cmdSay('commands-message', `選択中：${item.name}（${modeText(item)}・${item.lines} 行）`);
          renderCommandRows();
        });
      }
      return row;
    });
    $('commands-rows').replaceChildren(...rows);
    const reason = cmdTab === null || !cmdTab.connected ? '送信するには、接続中のタブから開いてください'
      : cmdSelected === null ? (cmdItems.length === 0 ? '登録コマンドがありません。［一覧を編集］から追加できます' : '一覧から登録コマンドを選択すると有効になります') : '';
    $('commands-prepare').disabled = reason !== '';   // 押せない理由を、ボタンの下の行に出す（W5）
    $('commands-prepare').title = reason;
    $('commands-prepare-hint').textContent = reason;
    $('commands-prepare-hint').hidden = reason === '';
  };

  let cmdLoadSeq = 0;   // 一覧の読み直しの番号（遅れて届いた古い答え・別のタブから開き直す前の答えは捨てる）
  const loadCommands = async () => {
    const tab = cmdTab;
    const gen = tab !== null && tab.connected ? tab.gen : 0;
    cmdLoadSeq += 1;
    const seq = cmdLoadSeq;
    const result = await callApi(() => api().commands_available(gen), '登録コマンドの一覧を読めませんでした');
    if (seq !== cmdLoadSeq || cmdTab !== tab || (tab !== null && tab.connected ? tab.gen : 0) !== gen) return;   // 待つ間に開き直した・切れた・つなぎ直した
    if (!result.ok) {
      cmdItems = [];
      renderCommandRows();
      cmdSay('commands-message', result.message, true);
      return;
    }
    cmdItems = [...result.commands, ...result.hidden];
    if (cmdSelected !== null && !result.commands.some(i => i.origin === cmdSelected.origin && i.name === cmdSelected.name)) {
      cmdSelected = null;
    }
    $('commands-target').textContent = result.has_device
      ? `機器「${result.device}」で使用できる登録コマンド（全体と、この機器のフォルダの一覧）`
      : '全体の登録コマンド（機器一覧から選んだ接続の場合は、フォルダの一覧も表示されます）';
    renderCommandRows();
  };

  const openCommands = tab => {
    cmdTab = tab;
    cmdSelected = null;
    cmdItems = [];
    cmdSay('commands-message', '');
    renderCommandRows();
    if (!cmdDialog.open) cmdDialog.showModal();
    loadCommands();
  };
  $('commands-open').addEventListener('click', () => openCommands(current));
  $('commands-close').addEventListener('click', () => cmdDialog.close());
  cmdDialog.addEventListener('cancel', event => {
    event.preventDefault();
    cmdDialog.close();
  });

  // 送る前の確認：中身は Python が変数を置き換えて検査したものをそのまま見せる。「送る」を押したときだけ送る
  $('commands-prepare').addEventListener('click', guarded('commands-prepare', async () => {   // 二度押しで2回確かめに行かない・確認の窓を2回開かない
    const tab = cmdTab;
    if (tab === null || !tab.connected) {
      cmdSay('commands-message', '送信するには、接続中のタブから開いてください', true);
      return;
    }
    if (cmdSelected === null) {
      cmdSay('commands-message', '先に、一覧から登録コマンドを選択してください', true);
      return;
    }
    const gen = tab.gen;
    const result = await callApi(() => api().command_prepare(gen, cmdSelected.origin, cmdSelected.name), '送る前の確認を作れませんでした');
    if (cmdTab !== tab || !tab.connected || tab.gen !== gen) return;   // 答えを待つ間に切れた・閉じた
    if (!result.ok) {
      cmdSay('commands-message', result.message, true);
      return;
    }
    cmdAsk = { tab, gen: tab.gen, token: result.token };
    $('command-confirm-target').textContent = `送信先：${result.target}（タブ：${result.tab}）　登録コマンド：${result.name}（${result.origin}）`;
    $('command-confirm-mode').textContent = `送信方法：${modeText(result)}　${result.lines} 行`;
    $('command-confirm-warning').textContent = result.warning;
    $('command-confirm-warning').hidden = result.warning === '';
    $('command-confirm-body').textContent = result.text;
    $('command-confirm-message').textContent = '';
    if (cmdDialog.open) cmdDialog.close();
    if (!cmdConfirmDialog.open) cmdConfirmDialog.showModal();
    $('command-confirm-cancel').focus();   // 開いた直後の Enter で送らない
  }));

  const answerCommand = guarded('command-send', async send => {   // ［送る］の二度押しで2回送らない
    const ask = cmdAsk;
    if (ask === null) {
      cmdConfirmDialog.close();
      return;
    }
    if (!send) {
      cmdAsk = null;
      cmdConfirmDialog.close();
      return;
    }
    const result = await callApi(() => api().command_send(ask.gen, ask.token), '登録コマンドを送れませんでした');
    if (cmdAsk !== ask) return;   // 待つ間に切れた・ほかの確認に替わった
    if (!result.ok) {
      $('command-confirm-message').textContent = result.message;
      return;
    }
    cmdAsk = null;
    cmdConfirmDialog.close();
  });
  $('command-confirm-send').addEventListener('click', () => answerCommand(true));
  $('command-confirm-cancel').addEventListener('click', () => answerCommand(false));
  cmdConfirmDialog.addEventListener('cancel', event => {
    event.preventDefault();   // Esc は「やめる」と同じ
    answerCommand(false);
  });

  // 送っている間の帯の中止
  const stopCommand = sendCtrlC => {
    if (current === null || !current.connected) return;
    api().command_stop(current.gen, sendCtrlC).catch(() => {});
  };
  bandStop.addEventListener('click', () => stopCommand(false));
  bandStopCtrlC.addEventListener('click', () => stopCommand(true));

  // 帯の×（REQ-31）：そのタブの帯を消す。答えを求める帯は、×で閉じたら「やめる」と同じ扱いにする（黙って先へ進めない）。
  //  ・知らない鍵の確認（受け入れて接続／やめる）：「やめる」と同じ（受け入れず、確認を取り消す）
  //  ・違う鍵の受け入れ直し：受け入れ直しの確認を取り消す（記録は変えない）
  //  ・登録コマンドを送っている間の帯：「次を送らない」と同じ（残りを送らずに止める。Ctrl+C は送らない。送り続けたまま帯だけを消すことはしない）
  bandClose.addEventListener('click', () => {
    const tab = current;
    if (tab === null || tab.band === null) return;
    if (tab.keyConfirm !== null) {
      cancelKeyConfirm(tab);
      return;
    }
    // 登録コマンドの帯のときだけ「次を送らない」。送っている間に出たほかの知らせ（クリップボード・ログに書けない など）の×は、
    // その知らせの帯を消すだけにして、登録コマンドは止めない（消すと、登録コマンドの帯と中止のボタンに戻る）
    if (tab.sending && tab.band.code === 'registered') {
      stopCommand(false);
      return;
    }
    if (tab.replaceInfo !== null) {
      const info = tab.replaceInfo;
      if (replaceTab === tab) closeReplaceDialog();
      tab.replaceInfo = null;
      tab.pendingParams = null;
      tab.heldPassword = '';
      callApi(() => api().cancel_host_key(info.replace_passcode));   // 確認を捨てる。記録は変えない
    }
    hideBand(tab);
  });

  // 足す・直す・消す（全体とフォルダ）
  // 数の欄。空なら null（書かない）。全角の数字は半角に直して読む。数として読めない文字は、黙って捨てずにそのまま渡す
  // （Python の検査が「は整数にしてください」などと断る。読めない数を「書かなかった」扱いにしない）
  const readNumber = id => {
    const raw = $(id).value.trim();
    if (raw === '') return null;
    const text = raw.normalize('NFKC');
    return /^[0-9]+(\.[0-9]+)?$/.test(text) ? Number(text) : raw;
  };

  const updateCommandFields = () => {
    const mode = $('cmd-mode').value;
    $('cmd-timeout-field').hidden = mode !== 'prompt';
    $('cmd-wait-field').hidden = mode !== 'wait';
    $('cmd-interval-field').hidden = mode !== 'continuous';
  };
  $('cmd-mode').addEventListener('change', updateCommandFields);

  const cmdPlace = () => $('cmd-place').value;
  const cmdPlaceItems = () => {
    const found = cmdPlaces.find(place => place.place === cmdPlace());
    return found === undefined ? [] : found.commands;
  };

  const renderEditRows = () => {
    const rows = cmdPlaceItems().map(item => {
      const row = document.createElement('tr');
      row.className = 'cp-cmd-row';
      if (cmdEditSelected === item.name) row.setAttribute('aria-selected', 'true');
      cmdCell(row, item.name);
      cmdCell(row, item.mode_label);
      cmdCell(row, item.description);
      row.addEventListener('click', () => {
        cmdEditSelected = item.name;
        cmdRemoveArmed = null;
        $('cmd-remove').textContent = '削除';
        $('cmd-name').value = item.name;
        $('cmd-description').value = item.description;
        $('cmd-mode').value = item.mode;
        $('cmd-timeout').value = item.mode === 'prompt' ? String(item.prompt_timeout_seconds) : '';
        $('cmd-wait').value = item.wait_seconds === null ? '' : String(item.wait_seconds);
        $('cmd-interval').value = item.mode === 'continuous' ? String(item.line_interval_ms) : '';
        $('cmd-body').value = item.body;
        updateCommandFields();
        clearCommandErrors();
        draftClean('cmd_draft');
        cmdSay('cmd-edit-selected', `選択中：${item.name}`);
        renderEditRows();
      });
      return row;
    });
    $('cmd-edit-rows').replaceChildren(...rows);
  };

  const loadPlaces = async () => {
    const result = await callApi(() => api().commands_places(), '登録コマンドの一覧を読めませんでした');
    if (!result.ok) {
      cmdSay('cmd-edit-message', result.message, true);
      return;
    }
    cmdPlaces = result.places;
    const options = result.places.map(place => {
      const option = document.createElement('option');
      option.value = place.place;
      option.textContent = place.label;
      return option;
    });
    const keepPlace = cmdPlace();   // 選んでいる適用範囲は、読み直しても変えない
    $('cmd-place').replaceChildren(...options);
    $('cmd-place').value = result.places.some(place => place.place === keepPlace) ? keepPlace : '';
    if (cmdEditSelected !== null && !cmdPlaceItems().some(item => item.name === cmdEditSelected)) {   // ほかの所で消された
      cmdEditSelected = null;
      cmdSay('cmd-edit-selected', '');
    }
    renderEditRows();
  };

  const commandFromForm = () => {
    const mode = $('cmd-mode').value;
    const body = $('cmd-body').value;
    const item = { name: $('cmd-name').value, description: $('cmd-description').value, body, mode };
    if (mode === 'prompt') item.prompt_timeout_seconds = readNumber('cmd-timeout');
    if (mode === 'wait') item.wait_seconds = readNumber('cmd-wait');
    if (mode === 'continuous') item.line_interval_ms = readNumber('cmd-interval');
    return item;
  };

  const cmdFieldErrors = ['name', 'body'];
  const clearCommandErrors = () => {
    for (const field of cmdFieldErrors) $(`cmd-${field}-error`).textContent = '';
    cmdSay('cmd-edit-message', '');
  };
  for (const id of ['cmd-name', 'cmd-description', 'cmd-mode', 'cmd-timeout', 'cmd-wait', 'cmd-interval', 'cmd-body']) {
    $(id).addEventListener('input', clearCommandErrors);   // 直し始めたら、前の誤りの文を消す
  }

  const saveCommand = guarded('command-save', async original => {   // 二度押しで2回保存しない
    cmdRemoveArmed = null;
    $('cmd-remove').textContent = '削除';
    const place = cmdPlace();
    clearCommandErrors();
    const result = await callApi(() => api().commands_save(place, original, commandFromForm()), '登録コマンドを保存できませんでした');
    if (!result.ok) {
      if (cmdFieldErrors.includes(result.field)) {   // 名前・コマンドの誤りは、その欄のそばに出す（W6）
        $(`cmd-${result.field}-error`).textContent = result.message;
        $(`cmd-${result.field}`).focus();
      } else {
        cmdSay('cmd-edit-message', result.message, true);
      }
      return;
    }
    cmdEditSelected = result.name;
    draftClean('cmd_draft');
    cmdSay('cmd-edit-message', '');   // 成功の知らせは出さない（「選択中：」の行で、今どれを選んでいるかが分かる。決定者 2026-11-28）
    await loadPlaces();
  });
  $('cmd-add').addEventListener('click', () => saveCommand(null));
  $('cmd-update').addEventListener('click', () => {
    if (cmdEditSelected === null) {
      cmdSay('cmd-edit-message', '先に、一覧から編集する登録コマンドを選択してください', true);
      return;
    }
    saveCommand(cmdEditSelected);
  });
  $('cmd-remove').addEventListener('click', async () => {
    if (cmdEditSelected === null) {
      cmdSay('cmd-edit-message', '先に、一覧から削除する登録コマンドを選択してください', true);
      return;
    }
    if (cmdRemoveArmed !== cmdEditSelected) {   // 消すのは2回押し（1回目は確かめるだけ）
      cmdRemoveArmed = cmdEditSelected;
      $('cmd-remove').textContent = '削除を確定';
      cmdSay('cmd-edit-message', `「${cmdEditSelected}」を削除します。削除する場合は［削除を確定］を押してください`);
      return;
    }
    const place = cmdPlace();
    const name = cmdEditSelected;
    cmdRemoveArmed = null;
    $('cmd-remove').textContent = '削除';
    const result = await callApi(() => api().commands_remove(place, name), '登録コマンドを削除できませんでした');
    if (!result.ok) {
      cmdSay('cmd-edit-message', result.message, true);
      return;
    }
    cmdEditSelected = null;
    cmdSay('cmd-edit-selected', '');
    cmdSay('cmd-edit-message', `削除しました：${name}`);
    draftClean('cmd_draft');
    await loadPlaces();
  });
  $('cmd-place').addEventListener('change', () => {
    cmdEditSelected = null;
    cmdRemoveArmed = null;
    $('cmd-remove').textContent = '削除';
    cmdSay('cmd-edit-selected', '');
    renderEditRows();
  });
  // 選択を外して、欄を空にする（設定の画面を閉じたとき）
  const clearCommandForm = () => {
    cmdEditSelected = null;
    cmdRemoveArmed = null;
    $('cmd-remove').textContent = '削除';
    for (const id of ['cmd-name', 'cmd-description', 'cmd-timeout', 'cmd-wait', 'cmd-interval', 'cmd-body']) $(id).value = '';
    $('cmd-mode').value = 'prompt';
    $('cmd-place').value = '';
    clearCommandErrors();
    cmdSay('cmd-edit-selected', '');
    updateCommandFields();
    renderEditRows();
  };
  $('commands-edit').addEventListener('click', () => {
    clearCommandForm();
    cmdDialog.close();
    openSettingsOn('commands');   // 一覧は、タブを開いたときの動き（settingsTabHooks）が読む
  });
  // （元の「一覧を直す」の窓の閉じ方は、設定の窓の閉じ方に任せる）

  // ---------------------------------------------------------------- AI に頼む欄（REQ-45。ADR-0029）
  // 機器一覧｜端末｜境目｜AI の欄。欄の中身はタブごとに持つ（tab.ai）。開け閉めと幅は、このアプリを動かしている間だけ覚える（ファイルには保存しない）。
  // 承認・質問は Python から届く知らせ（ai_ask）を出し、答えは「人が実際に押したとき」（isTrusted が真）だけ ai_answer で返す
  // （JavaScript から作ったクリックは受けない。答えは、画面に出した問いの ID と、承認なら照合値を付けて返す）。
  // 承認のボタンは問いごとに作り直し、autofocus も focus() も使わない（端末に打っていた Enter・Space が承認に入らないように。新しい問いが出ても、入力の位置は端末のまま）。
  // 機器・LLM から来た文は、Python が見えない文字を \xNN・\uNNNN に直した後のものを、textContent だけで入れる。
  const AI_DEFAULT_WIDTH = 360;
  const AI_MIN_WIDTH = 240;
  const AI_MAX_MARKS = 4000;
  const AI_STOP_ENDS = ['needs_human', 'awaiting_approval', 'send_unknown', 'limit', 'failed', 'anomaly', 'incomplete'];
  const aiPane = $('ai-pane');
  const aiSplitter = $('ai-splitter');
  const aiToggle = $('ai-toggle');
  const aiEdge = $('ai-edge');
  const typingBadge = $('ai-typing-badge');
  const recoveryDialog = $('ai-recovery-dialog');
  let aiOpen = false;
  let aiWidth = AI_DEFAULT_WIDTH;
  let recoveryItems = [];

  const newAiState = () => ({
    draft: '', profileId: '', choices: [], busy: false, running: false, unavailable: '', message: '', messageError: false,
    noPermission: null,   // LLM の許可が無いフォルダの機器のとき { folder, openSafety }（［フォルダの設定を開く…］を出す。REQ-70）
    destination: '', profileName: '', state: null, steps: [], ask: null, handover: null, wait: null, outcome: null, reportText: '',
    stoppedSeen: true, marks: [], taskId: '', notices: [], requestNotice: '', shell: null, hop: null, hopNote: '',   // hopNote：登録の経路では届かず今の機器から乗り込んだ、という注記（REQ-67）。shell：AI 用のシェル（まっさらな sh）の様子の知らせ（REQ-63）。hop：ほかの機器への乗り込みの様子の知らせ（REQ-65）
    voiceNote: '', voiceNoteError: false, voiceUndo: null, voicePending: null,   // 音声入力（REQ-59）：状態の行の文・「直す前に戻す」・直し待ちの入れた文字
    attachments: [], attachBusy: false, attachRange: null,   // 資料の添付（REQ-72）：添付の一覧の要約（本文・パスは持たない）・読み取り中・範囲を直している資料の番号
    carry: [], carryOn: true, carryReason: '',   // 前の依頼の資料・「前の資料を使う」の印（最初は入っている）・使えない理由（REQ-74。本文は持たない）
    rag: true, ragCases: [],   // 「PartsPilot-RAG」のチェック（既定でオン。タブごと）と、この機器に結んだ案件の名前（ai_options が返す。REQ-75）
    progressOpen: true, focusStep: 0, detailOpen: true,   // REQ-77：進捗の囲みを開いているか（始めると開き、終わると畳む。人が開け閉めしたらそれに従う。タブごと）・レポートの「手順N」から移った手順の番号・「詳しい根拠」を開いているか
    // REQ-80（ADR-0041 決定3）：接続欄から直接接続したシリアルのタブの機種。platform は人が選んだ機種（''・'cisco-ios'・'linux'。選ぶまで「調査を開始」は押せない。
    // タブの間だけ覚え、ファイルには書かない。つなぎ直しても前の選択を既定として残す）、platformGuess は Python がプロンプトから推した機種（空は推せなかった）、serial は ai_options が返すポート・速さ
    platform: '', platformGuess: '', serial: null,
    hopInSession: false,   // 「ほかの機器へは、今の機器から乗り込む」のチェック（既定はオフ。タブごと・タブの間だけ覚える。REQ-79）
    // REQ-86（ADR-0042）：チャットの形。conversationId は会話の id（Python が付ける。続けて質問すると同じ id で新しい作業になる）、turns は前の依頼（吹き出し・答えの数行・詳しいレポートの元。
    // メモリの中だけ）、userText は今の依頼の文、answerLines は今の答えの数行（3行まで）、statusDetail は状況の行から外した値（詳しいレポートの先頭に出す）、
    // callsLine は状況の行の「呼び出し N 回（今月 M／上限）」、usageLine は作業の前のその文、notes は会話の欄の知らせ、humanTurn は人の番か（［AI に戻す］を出す）
    conversationId: '', turns: [], userText: '', sentText: '', answerLines: [], statusDetail: null, callsLine: '', usageLine: '', notes: [], humanTurn: false,
    previous: null, previousOpen: false, previousBusy: false, previousAgain: false, unfinishedTurn: null, optionsOpen: false, resuming: false, stageBusy: false,
    // REQ-96（ADR-0046）：AI にアプリの操作を頼む。appLines は今の依頼で行った操作の1行ずつ（{ text, level }。文字は textContent だけで出す）、appRunning はアプリの操作の依頼が動いている間、
    // appDone は終わった（次の依頼のとき、前の依頼として会話の上に積む）、runGen は動いている依頼の欄の番号（接続していないタブでは欄の番号。中止・答えの宛先）、
    // appDestinations は接続していないタブで選べるプロファイルごとの送り先の接続先（送る前から欄に見せる）
    appLines: [], appRunning: false, appDone: false, runGen: 0, appDestinations: {},
    // REQ-97（ADR-0047）：機器の一覧を渡して一括登録する。appRegistered は、この依頼で登録したことの知らせ（台数・フォルダ・［元に戻す］。押したかどうかは知らせごとに持つ）
    appRegistered: []
  });

  // 承認単位の表示。「計画ごと」を設定していても、いまはステップごとに承認を求める（approval.py の注記と同じ内容）
  const approvalUnitShown = unit => (unit === '計画ごと' ? `${unit}（現在はステップごとに承認）` : unit);

  const aiEl = (tag, cls, text) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
  };

  // 注意の印：承認待ち（approval）・質問（question）・止まった（stopped）・無し（空）
  const aiAttention = tab => {
    const ai = tab.ai;
    if (tab.aiRequest !== null && tab.keyConfirm !== null) return 'question';   // AI が開いたタブが、知らないホストキーの確認を待っている（REQ-67）
    if (ai.ask !== null) return ai.ask.kind === 'approval' ? 'approval' : 'question';
    if (ai.handover !== null && ai.running) return 'stopped';
    if (!ai.running && ai.outcome !== null && !ai.stoppedSeen && AI_STOP_ENDS.includes(ai.outcome.end_kind)) return 'stopped';
    return '';
  };

  // 接続欄から直接つないだシリアルのタブか（REQ-80。機器一覧から開いた接続には機器名がある。SSH・Telnet は含まない）
  const isDirectSerial = tab => tab.request !== null && tab.request.kind === 'serial'
    && (typeof tab.request.device_name !== 'string' || tab.request.device_name === '');
  const AI_PLATFORMS = ['cisco-ios', 'linux'];
  const aiPlatformOf = ai => (AI_PLATFORMS.includes(ai.platform) ? ai.platform : '');   // 選んだ機種（無ければ空）
  // ai_start・ai_attach_preview の最後に足す引数（REQ-80）：直接接続したシリアルのタブで機種を選んでいるときだけ [機種]。ほかのタブは何も足さない（引数の並びは今のまま）
  const aiPlatformArgs = tab => (isDirectSerial(tab) && aiPlatformOf(tab.ai) !== '' ? [aiPlatformOf(tab.ai)] : []);

  // 切断・接続前・その場で打った接続のタブでは、依頼の欄を使えない（理由を出す）。接続欄から直接つないだシリアルは使える（「シリアル」フォルダの決まりで。REQ-80）
  // 接続していないタブでも、AI の欄を使える（REQ-96。ADR-0046 決定5）：頼めるのはアプリの操作だけ（接続・ログ・タブの切り替え・機器一覧の絞り込み）。調査は接続してから。
  // 接続していないタブの欄は、Python が振った「欄の番号」（tab.appPane）で呼ぶ（aiAppOnly）
  const aiAppOnly = tab => !tab.connected && !tab.closed;
  // 資料の添付の口（ai_attach_file・ai_attach_remove）に渡す番号（REQ-97）：接続していないタブは欄の番号、つないでいるタブは接続の通し番号
  const attachGen = tab => (aiAppOnly(tab) && tab.appPane !== null ? tab.appPane : tab.gen);
  const AI_APP_PLACEHOLDER = '「コアスイッチに接続して」のように頼めます。機器の調査は、接続してから頼めます';
  const AI_PLACEHOLDER = '調べたいことを入力';
  // 接続していないタブの、資料の案内（REQ-97）。接続中のタブの案内（HTML の文）は、起動のときに覚えておき、タブを切り替えたら戻す
  const AI_APP_ATTACH_HINT = '機器の一覧（Excel・CSV・テキストなど）は、依頼の欄へのドラッグ、またはコピー＆ペーストで渡せます。「この一覧の機器を登録して」のように頼めます。';
  const aiAttachHintDefault = $('ai-attach-hint').textContent;
  const aiLocalProblem = tab => {
    if (tab.borrowed) return 'このタブは、別の AI の作業が使用中です。その作業が終わってから AI アシスタントを開始してください';
    if (!tab.connected) return '';
    if (tab.request === null || typeof tab.request.device_name !== 'string' || tab.request.device_name === '') {
      if (isDirectSerial(tab)) return '';
      return 'AI は、機器一覧から接続した機器で使用できます。この機器を機器一覧に追加してから、ダブルクリックで接続してください';
    }
    return '';
  };

  const aiSay = (tab, text, isError) => {
    tab.ai.message = text;
    tab.ai.messageError = isError === true;
    if (tab === current) renderAi();
  };

  // LLM の許可が無いという失敗の答え（folder と open_safety つき）なら、その場に置くボタンの情報。そうでなければ null（REQ-70）
  const noPermissionOf = result => (result && result.code === 'folder_no_llm_permission' && typeof result.folder === 'string' && result.folder !== ''
    ? { folder: result.folder, openSafety: result.open_safety === true } : null);

  // 結んだ案件が識別子（名前を知らない）のとき、裏で案件の一覧（rag_cases）を1回読んで名前に直す。画面は止めない。読めなければ黙って「案件 N 件」のまま
  let ragNamesLoading = false;
  const resolveRagNames = tab => {
    if (ragNamesLoading || tab.ai.ragCases.every(value => ragNameOf(value) !== null)) return;
    ragNamesLoading = true;
    (async () => {
      let result = null;
      try {
        result = await api().rag_cases();
      } catch (error) {
        result = null;
      }
      ragNamesLoading = false;
      if (result && result.ok && Array.isArray(result.cases)) {
        rememberRagNames(result.cases);
        if (!tab.closed && tab === current) renderAi();
      }
    })();
  };

  // 開いている AI の欄の、許可と送り先を読み直す。LLM の許可が変わる操作（設定・フォルダの設定・機器の移動）の後に、どこから開いたかに依らず呼ぶ。
  // ほかのタブは、切り替えたときに読み直す
  const refreshOpenAi = () => {
    if (aiOpen && current !== null) refreshAiOptions(current);
  };
  // 接続していないタブ：選べるプロファイル（全部。初めは「今使う設定」）と、送り先の名前・接続先（送る前から欄に見せる）。何も送らない。初めて呼ぶと、欄の番号が振られる
  // 同時に2回呼ばれたら（タブの切り替えと依頼の Enter など）、読んでいる途中の約束をそのまま返す（欄の番号を2つ振らせない。待つ側は同じ答えを待つ）
  const refreshAppOptions = tab => {
    if (tab.appOptionsLoading) return tab.appOptionsLoading;
    const loading = loadAppOptions(tab).finally(() => {
      if (tab.appOptionsLoading === loading) tab.appOptionsLoading = null;
    });
    tab.appOptionsLoading = loading;
    return loading;
  };
  const loadAppOptions = async (tab, retried = false) => {
    const asked = tab.appPane === null ? 0 : tab.appPane;
    let result;
    try {
      result = await api().ai_app_options(asked);
    } catch (error) {
      return;
    }
    if (tab.closed || tab.connected) {
      if (result && result.ok && tab.appPane === null) api().ai_app_forget(result.pane).catch(() => {});   // 答えを待つ間に閉じた・つないだ：振られた番号は使わない
      return;
    }
    // 2026-12-08：AI が頼んだ接続が失敗した後、欄の番号を捨てた（依頼の終わり）のと行き違いに、古い番号での答え（このタブは開いていません）が届き、AI の欄が使えなくなっていた。
    // 待つ間に番号が変わった・古い番号を断られたときは、その答えを使わず、新しい番号を振ってもらう（1回だけ）
    if (asked !== 0 && (tab.appPane !== asked || (!result.ok && result.code === 'no_tab'))) {
      if (tab.appPane === asked) {
        tabByGen.delete(asked);
        tab.appPane = null;
      }
      if (!retried && tab.appPane === null) await loadAppOptions(tab, true);   // 振り直しも待つ（待っている依頼が、新しい番号で送れるように）
      return;
    }
    if (result.ok) {
      tab.appPane = result.pane;
      tabByGen.set(result.pane, tab);
      tab.ai.unavailable = '';
      tab.ai.noPermission = null;
      tab.ai.choices = result.choices.map(choice => ({ id: choice.id, name: choice.name, usage_line: '' }));
      tab.ai.appDestinations = Object.fromEntries(result.choices.map(choice => [choice.id, choice.destination || '']));
      tab.ai.destination = result.destination || '';
      if (!tab.ai.choices.some(choice => choice.id === tab.ai.profileId)) tab.ai.profileId = result.default_id;   // 初めは「今使う設定」。選び直したら、そのタブの間はそれを使う
    } else {
      tab.ai.unavailable = result.message || '';
      tab.ai.choices = [];
    }
    if (tab === current) renderAi();
  };

  const refreshAiOptions = async tab => {
    if (aiAppOnly(tab) && aiLocalProblem(tab) === '') {
      refreshAppOptions(tab);
      return;
    }
    if (aiLocalProblem(tab) !== '') return;
    const gen = tab.gen;
    let result;
    try {
      result = await api().ai_options(gen);
    } catch (error) {
      return;
    }
    if (tab.closed || tab.gen !== gen) return;
    if (isDirectSerial(tab) && result.serial && typeof result.serial === 'object') {   // 直接つないだシリアル（REQ-80）：ポート・速さと、プロンプトから推した機種
      tab.ai.serial = { port: result.serial.port, baud: result.serial.baud, promptName: result.serial.prompt_name || '' };
      tab.ai.platformGuess = AI_PLATFORMS.includes(result.serial.platform_guess) ? result.serial.platform_guess : '';
      if (aiPlatformOf(tab.ai) === '' && tab.ai.platformGuess !== '') tab.ai.platform = tab.ai.platformGuess;   // 機種がまだ空なら、推した機種を既定に入れる（決めるのは人。選び直せる）
    }
    if (result.ok) {
      tab.ai.unavailable = '';
      tab.ai.noPermission = null;
      tab.ai.choices = result.choices;
      tab.ai.usageLine = result.usage && typeof result.usage.line === 'string' ? result.usage.line : '';   // 作業の前の「呼び出し 0 回（今月 M／上限）」（REQ-86。選んだプロファイルごとの文は choices[].usage_line）
      tab.ai.destination = result.destination || '';
      tab.ai.ragCases = Array.isArray(result.rag_cases) ? result.rag_cases : [];   // この機器のフォルダに結んだ案件（REQ-75。識別子か名前。「PartsPilot-RAG」の横に出す）
      resolveRagNames(tab);
      applyMaterials(tab, result);
      // 今のタブで選んだものが選択肢に無いときは、既定のプロファイル（default_id。そのフォルダで使えなければ使えるものの先頭）を選ぶ。空のままにしない（REQ-81 件32）。
      // タブで選び直したら、そのタブの間はそれを使う（選んだものが選択肢にある間は、ここで替えない）
      if (!tab.ai.choices.some(choice => choice.id === tab.ai.profileId)) {
        const preferred = tab.ai.choices.find(choice => choice.id === result.default_id);
        tab.ai.profileId = preferred !== undefined ? preferred.id : (tab.ai.choices.length > 0 ? tab.ai.choices[0].id : '');
      }
    } else {
      tab.ai.unavailable = result.message;
      tab.ai.choices = [];
      tab.ai.noPermission = noPermissionOf(result);
    }
    if (tab === current) renderAi();
    if (result.ok && tab.ai.previous === null) loadAiPrevious(tab);   // このタブの会話が空のとき、この機器の前の会話（再起動の前のものを含む）を読む（REQ-86）
  };

  // ---- 前の依頼の資料の引き継ぎ（REQ-74。ADR-0037 決定9）と、AI が自分で検索する案件資料（REQ-75。ADR-0039）
  // 前の資料（carry）は、タブごとの tab.ai に持つ。画面が持つのは名前・出典・文字数・印のセルの数だけ（本文は Python の側）。キー（key）だけを Python へ返す（中身は渡さない）。
  // 文はすべて textContent で入れる。前の資料の［外す］は、人が実際に押したとき（isTrusted が真）だけ受ける。
  // 案件資料は、AI が自分で検索する（人は検索の言葉も候補の選択もしない）。画面は「PartsPilot-RAG」のチェック（使わない側へだけ変えられる）と、検索する案件の名前を出すだけ。
  const carryActive = ai => ai.carryOn === true && ai.carry.length > 0;
  const aiHasMaterials = ai => ai.attachments.length > 0 || carryActive(ai);

  const applyMaterials = (tab, result) => {
    if (result === null || typeof result !== 'object') return;
    const ai = tab.ai;
    if (Array.isArray(result.carry)) {
      if (ai.carry.length === 0 && result.carry.length > 0) ai.carryOn = true;   // 前の資料を使う印は、最初は入れておく
      ai.carry = result.carry;
    }
    if (typeof result.carry_reason === 'string') ai.carryReason = result.carry_reason;
  };

  const materialMeta = item => {
    const parts = [`${item.chars} 文字`];
    if (item.secret_cells > 0) parts.push(`秘密として印が付いたセル ${item.secret_cells} 件`);
    return parts.join('・');
  };

  const materialRow = (tab, item, locked, remover) => {
    const row = aiEl('li', 'cp-ai-attach-item');
    const head = aiEl('div', 'cp-ai-attach-head');
    head.append(aiEl('span', 'cp-ai-attach-name', item.name));
    head.append(aiEl('span', 'cp-ai-attach-meta', materialMeta(item)));
    const remove = aiEl('button', 'pilot-button pilot-button--secondary', '外す');
    remove.type = 'button';
    remove.disabled = locked;
    remove.addEventListener('click', async event => {
      if (event.isTrusted !== true) return;   // 人が実際に押したときだけ
      tab.ai.attachBusy = true;
      let result;
      try {
        result = await remover(attachGen(tab), item.key);   // 添付の［外す］と同じ番号（接続していないタブは欄の番号）
      } catch (error) {
        result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
      }
      tab.ai.attachBusy = false;
      applyMaterials(tab, result);
      if (result.ok === false && typeof result.message === 'string') aiSay(tab, result.message, true);
      if (tab === current) renderAi();
    });
    head.append(remove);
    row.append(head);
    return row;
  };

  // 「PartsPilot-RAG」のチェックと、検索する案件の名前。案件が無いときは押せず、案件を選ぶ場所を案内する（チェックでできるのは「使わない」だけ）
  const renderAiRag = (tab, problem) => {
    const ai = tab.ai;
    const none = ai.ragCases.length === 0;
    $('ai-rag').hidden = problem !== '';
    $('ai-rag-use').disabled = ai.running || ai.busy || none;
    $('ai-rag-use').checked = !none && ai.rag === true;
    const names = ai.ragCases.map(ragNameOf);
    const shown = names.every(name => name !== null) ? names.join('、') : `案件 ${ai.ragCases.length} 件`;   // 名前に直せない識別子があるときは、件数だけ
    $('ai-rag-note').textContent = none ? 'フォルダの設定で案件を選んでください' : `検索する案件：${shown}`;
  };

  $('ai-rag-use').addEventListener('change', () => {
    if (current === null) return;
    current.ai.rag = $('ai-rag-use').checked;
  });

  // 「ほかの機器へは、今の機器から乗り込む」のチェック（REQ-79）。動いている間は押せない。チェックの値は ai_start の最後の引数として渡す（真そのものだけがオン）
  const renderAiHopRoute = (tab, problem) => {
    const ai = tab.ai;
    $('ai-hop-route').hidden = problem !== '';
    $('ai-hop-route-use').disabled = ai.running || ai.busy;
    $('ai-hop-route-use').checked = ai.hopInSession === true;
  };

  $('ai-hop-route-use').addEventListener('change', () => {
    if (current === null) return;
    current.ai.hopInSession = $('ai-hop-route-use').checked;
  });

  const renderAiCarry = (tab, problem) => {
    const ai = tab.ai;
    const locked = ai.running || ai.busy || ai.attachBusy || problem !== '';
    $('ai-carry').hidden = ai.carry.length === 0;
    $('ai-carry-label').textContent = `前の資料を使う（${ai.carry.length} 件）`;
    $('ai-carry-use').checked = ai.carryOn === true;
    $('ai-carry-use').disabled = locked;
    $('ai-carry-list').replaceChildren(...ai.carry.map(item => materialRow(tab, item, locked, (gen, key) => api().ai_carry_remove(gen, key))));
    $('ai-carry-note').hidden = ai.carryReason === '' || ai.carry.length === 0;
    $('ai-carry-note').textContent = ai.carryReason;
  };

  $('ai-carry-use').addEventListener('change', () => {
    if (current === null) return;
    current.ai.carryOn = $('ai-carry-use').checked;
    renderAi();
  });

  // ---- 資料の添付（REQ-72。ADR-0037）
  // 資料は Python の側で読み、結果も Python の側に持つ。画面が持つのは要約（名前・形式・大きさ・区切り・警告）と縮小画像（data: の URL）だけ。
  // ファイルのパスは画面から送らず、画面へも返らない（ファイルを選ぶ窓は Python が開く）。文はすべて textContent で入れる（HTML の文字列として組み立てる書き方は使わない）。
  const ATTACH_KIND_LABELS = {
    image: '画像', pdf: 'PDF', docx: 'Word', xlsx: 'Excel', pptx: 'PowerPoint', vsdx: 'Visio', csv: 'CSV', tsv: 'TSV', text: 'テキスト',
    json: 'JSON', yaml: 'YAML', xml: 'XML'
  };
  const ATTACH_LINE_KINDS = ['text', 'csv', 'tsv', 'yaml', 'xml'];   // 行の範囲を指定できる形式（共通部品の ExtractOptions.line_range）
  const attachSizeText = bytes => (bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MiB` : bytes >= 1024 ? `${Math.ceil(bytes / 1024)} KiB` : `${bytes} B`);

  const attachCall = async (tab, call) => {
    tab.ai.attachBusy = true;
    if (tab === current) renderAi();
    let result;
    try {
      result = await call();
    } catch (error) {
      result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    tab.ai.attachBusy = false;
    if (Array.isArray(result.attachments)) tab.ai.attachments = result.attachments;
    return result;
  };

  const attachSayResults = (tab, result) => {
    const failed = Array.isArray(result.results) ? result.results.filter(row => row.ok !== true) : [];
    if (failed.length > 0) aiSay(tab, failed.map(row => `${row.name}：${row.text}`).join('\n'), true);
    else if (result.ok === false) aiSay(tab, result.message || '資料を扱えませんでした', true);
    else aiSay(tab, '', false);
  };

  const attachRangeEditor = (tab, item) => {
    const box = aiEl('div', 'cp-ai-attach-range');
    const fields = [];
    const field = (key, label, value, hint) => {
      const wrap = document.createElement('label');
      wrap.className = 'cp-prompt-field';
      wrap.append(aiEl('span', '', label));
      const input = document.createElement('input');
      input.type = 'text';
      input.className = 'pilot-input';
      input.value = value;
      input.spellcheck = false;
      if (hint) input.placeholder = hint;
      wrap.append(input);
      fields.push([key, input]);
      box.append(wrap);
    };
    const options = item.options;
    if (item.kind === 'pdf') {
      field('pdf_text_pages', '文字を読むページ（空欄は先頭から）', options.pdf_text_pages, '例：1-3,5');
      field('pdf_image_pages', '画像として渡すページ', options.pdf_image_pages, '例：2');
    } else if (item.kind === 'xlsx') {
      field('sheets', '読むシート（コンマ区切り。空欄は全部）', options.sheets.join(','), item.sheets.join(','));
      field('cell_range', 'セルの範囲', options.cell_range, '例：A1:F200');
    } else {
      field('line_range', '行の範囲', options.line_range, '例：1-200');
    }
    const apply = aiEl('button', 'pilot-button pilot-button--secondary', '範囲を適用');
    apply.type = 'button';
    apply.addEventListener('click', async () => {
      const request = {};
      for (const [key, input] of fields) request[key] = key === 'sheets' ? input.value.split(',').map(name => name.trim()).filter(Boolean) : input.value;
      const result = await attachCall(tab, () => api().ai_attach_options(tab.gen, item.id, request));
      if (result.ok) tab.ai.attachRange = null;
      attachSayResults(tab, result);
      if (tab === current) renderAi();
    });
    box.append(apply);
    return box;
  };

  const attachRow = (tab, item, locked) => {
    const row = aiEl('li', 'cp-ai-attach-item');
    const head = aiEl('div', 'cp-ai-attach-head');
    head.append(aiEl('span', 'cp-ai-attach-name', item.name));
    const parts = [ATTACH_KIND_LABELS[item.kind] || item.kind, attachSizeText(item.bytes), `${item.sections} 区切り`];
    if (item.images > 0) parts.push(`画像 ${item.images} 枚`);
    head.append(aiEl('span', 'cp-ai-attach-meta', parts.join('・')));
    if (!aiAppOnly(tab) && (item.kind === 'pdf' || item.kind === 'xlsx' || ATTACH_LINE_KINDS.includes(item.kind))) {   // 接続していないタブ（REQ-97）は、範囲の指定を出さない（読み方は AI が決め、人は表で確かめる）
      const range = aiEl('button', 'pilot-button pilot-button--secondary', '範囲…');
      range.type = 'button';
      range.disabled = locked;
      range.addEventListener('click', () => {
        tab.ai.attachRange = tab.ai.attachRange === item.id ? null : item.id;
        renderAi();
      });
      head.append(range);
    }
    const remove = aiEl('button', 'pilot-button pilot-button--secondary', '外す');
    remove.type = 'button';
    remove.disabled = locked;
    remove.addEventListener('click', async () => {
      const result = await attachCall(tab, () => api().ai_attach_remove(attachGen(tab), item.id));
      attachSayResults(tab, result);
      if (tab === current) renderAi();
    });
    head.append(remove);
    row.append(head);
    for (const warning of item.warnings) row.append(aiEl('div', 'cp-ai-attach-warn cp-setting-note-pending', `注意：${warning}`));
    if (tab.ai.attachRange === item.id) row.append(attachRangeEditor(tab, item));
    for (const url of item.thumbnails) {
      if (typeof url !== 'string' || !url.startsWith('data:image/')) continue;
      const img = document.createElement('img');
      img.src = url;
      img.alt = `${item.name} の縮小画像`;
      img.className = 'cp-ai-attach-thumb';
      row.append(img);
    }
    return row;
  };

  const renderAiAttachments = (tab, problem) => {
    const ai = tab.ai;
    const locked = ai.running || ai.busy || ai.attachBusy || problem !== '';
    $('ai-attach-count').textContent = ai.attachments.length === 0 ? '' : `${ai.attachments.length} 件添付中`;
    const list = $('ai-attach-list');
    list.hidden = ai.attachments.length === 0;
    list.replaceChildren(...ai.attachments.map(item => attachRow(tab, item, locked)));
  };

  // ---- 依頼の欄へのドラッグと貼り付け（REQ-75。ADR-0039 決定4）
  // ファイルは、人が実際にドラッグして落としたとき・貼り付けたとき（isTrusted が真）だけ受ける。JavaScript がファイルを1つずつ読み、名前と中身（base64）だけを Python へ渡す
  // （パスは受けない・渡さない）。形式（20）・1ファイル 20 MiB・名前（最後の部分だけ・制御文字を除く・255文字まで）は、JavaScript でも確かめる（Python でも、中身を戻す前に確かめる）。
  // 文字だけの貼り付けは、今までどおり文字として貼る。依頼の欄の外にファイルを落としても、画面が移らない（窓全体で既定の動きを止める）。
  const ATTACH_EXTENSIONS = [
    '.png', '.jpg', '.jpeg', '.webp', '.pdf', '.docx', '.xlsx', '.pptx', '.vsdx', '.csv', '.tsv', '.txt', '.md', '.log', '.cfg', '.conf', '.json', '.yaml', '.yml', '.xml'
  ];
  const ATTACH_MAX_BYTES = 20 * 1024 * 1024;
  const ATTACH_NAME_MAX = 255;
  const ATTACH_NAME_DROP = /[\u0000-\u001f\u007f-\u009f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]/g;
  const PASTED_IMAGE_NAMES = { 'image/png': 'pasted-image.png', 'image/jpeg': 'pasted-image.jpg', 'image/webp': 'pasted-image.webp' };   // 名前の無い貼り付けの画像（png・jpeg・webp だけ）
  const GENERIC_IMAGE_NAMES = ['', 'image.png', 'image.jpg', 'image.jpeg', 'image.webp'];   // 表などをコピーしたときに、文字と一緒に付いてくる画像の名前
  const aiAskBox = $('ai-ask');

  const cleanAttachName = name => {
    const last = String(name === undefined || name === null ? '' : name).replace(/\\/g, '/').split('/').pop();
    let kept = last.replace(ATTACH_NAME_DROP, '').trim();
    if (kept.length > ATTACH_NAME_MAX) {
      const dot = kept.lastIndexOf('.');
      const suffix = dot > 0 && kept.length - dot <= 16 ? kept.slice(dot) : '';
      kept = kept.slice(0, ATTACH_NAME_MAX - suffix.length) + suffix;
    }
    return kept;
  };

  // 1つのファイルを確かめる：{ name } か、断る理由つきの { name, error }
  const checkAttachFile = file => {
    const name = cleanAttachName(file.name) || PASTED_IMAGE_NAMES[file.type] || '';
    if (name === '') return { name: '?', error: 'ファイルの名前が使えません（空・長すぎる・制御文字・パスの区切りを含む）' };
    const dot = name.lastIndexOf('.');
    const extension = dot > 0 ? name.slice(dot).toLowerCase() : '';
    if (!ATTACH_EXTENSIONS.includes(extension)) {
      return { name, error: 'この形式の資料は読めません（読めるのは PDF・Word・Excel・PowerPoint・Visio・CSV・TSV・テキスト・JSON・YAML・XML・画像です）' };
    }
    if (typeof file.size === 'number' && file.size > ATTACH_MAX_BYTES) return { name, error: '資料が大きすぎます（1ファイル 20 MiB までです）' };
    return { name };
  };

  const readAsBase64 = file => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const text = String(reader.result);
      const comma = text.indexOf(',');
      resolve(comma >= 0 ? text.slice(comma + 1) : '');
    };
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });

  const attachDropped = async (tab, files) => {
    const ai = tab.ai;
    const problem = aiLocalProblem(tab) || ai.unavailable;
    if (problem !== '') {
      aiSay(tab, problem, true);
      return;
    }
    if (ai.running || ai.busy || ai.attachBusy || tab.attachDropping === true) {
      aiSay(tab, 'AI の作業が動いている間、または資料を読んでいる間は、資料を足せません', true);
      return;
    }
    if (aiAppOnly(tab) && tab.appPane === null) {   // 接続していないタブ（REQ-97）：欄の番号がまだ無ければ振ってもらう（資料はその番号で預ける）
      tab.attachDropping = true;
      await refreshAppOptions(tab);
      tab.attachDropping = false;
      if (tab.closed || tab.connected || tab.appPane === null) {
        aiSay(tab, tab.ai.unavailable || '資料を足せません', true);
        return;
      }
    }
    tab.attachDropping = true;
    aiSay(tab, '', false);
    const failed = [];
    try {
      for (const file of files) {
        const checked = checkAttachFile(file);
        if (checked.error !== undefined) {
          failed.push(`${checked.name}：${checked.error}`);
          continue;
        }
        let data;
        try {
          data = await readAsBase64(file);
        } catch (error) {
          failed.push(`${checked.name}：ファイルを読めませんでした`);
          continue;
        }
        const result = await attachCall(tab, () => api().ai_attach_file(attachGen(tab), checked.name, data));   // 名前と中身だけ。パスは無い
        if (Array.isArray(result.results)) {
          for (const row of result.results) if (row.ok !== true) failed.push(`${row.name}：${row.text}`);
        } else if (result.ok === false) {
          failed.push(result.message || '資料を扱えませんでした');
        }
      }
    } finally {
      tab.attachDropping = false;
    }
    aiSay(tab, failed.join('\n'), failed.length > 0);
    if (tab === current) renderAi();
  };

  const dragHasFiles = event => event.dataTransfer !== undefined && event.dataTransfer !== null && Array.from(event.dataTransfer.types || []).includes('Files');
  const pastedFiles = data => {
    const direct = Array.from(data.files || []);
    if (direct.length > 0) return direct;
    return Array.from(data.items || []).filter(item => item.kind === 'file').map(item => item.getAsFile()).filter(file => file !== null && file !== undefined);
  };

  aiAskBox.addEventListener('dragover', event => {
    if (!dragHasFiles(event)) return;
    event.preventDefault();   // 落とせる印
    event.dataTransfer.dropEffect = 'copy';
  });
  aiAskBox.addEventListener('drop', event => {
    if (!dragHasFiles(event)) return;
    event.preventDefault();   // 画面が移らない・ファイルの名前が文字として入らない
    if (event.isTrusted !== true) return;   // 人が実際に落としたときだけ（JavaScript から作ったドロップでは添えない）
    if (current === null) return;
    attachDropped(current, Array.from(event.dataTransfer.files || []));
  });
  aiAskBox.addEventListener('paste', event => {
    const data = event.clipboardData;
    if (data === undefined || data === null) return;
    const files = pastedFiles(data);
    if (files.length === 0) return;   // 文字だけの貼り付けは、今までどおり文字として貼る
    const text = typeof data.getData === 'function' ? data.getData('text') : '';
    if (text !== '' && files.every(file => String(file.type).startsWith('image/') && GENERIC_IMAGE_NAMES.includes(file.name))) return;   // 文字と一緒に付いた画像（表のコピーなど）は、文字として貼る
    event.preventDefault();
    if (event.isTrusted !== true) return;   // 人が実際に貼り付けたときだけ
    if (current === null) return;
    attachDropped(current, files);
  });
  // 依頼の欄の外にファイルを落としても、画面が移らない（窓全体で既定の動きを止める）。依頼の欄の外では「落とせない」形にする
  window.addEventListener('dragover', event => {
    if (!dragHasFiles(event) || event.target === aiAskBox) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'none';
  });
  window.addEventListener('drop', event => {
    if (dragHasFiles(event)) event.preventDefault();
  });

  // 送る前の確認の窓。選択（伏せる／原文・画像）を変えるたびに、プレビューと札を作り直す。出てから 1 秒（作り直すたびに数え直し）は、送れない。
  // 送る・選択の切り替えは、人が実際に押したとき（isTrusted が真）だけ受ける。キャンセル・Esc は、札を捨てて何も送らない
  const ATTACH_WAIT_MS = 1000;
  const attachDialog = $('ai-attach-dialog');
  let attachConfirm = null;   // { tab, token, shownAt, busy, data }
  let attachTimer = null;

  const attachLeft = state => (typeof state.shownAt === 'number' ? Math.max(0, ATTACH_WAIT_MS - (performance.now() - state.shownAt)) : ATTACH_WAIT_MS);

  const attachTick = () => {
    const state = attachConfirm;
    if (state === null) {
      if (attachTimer !== null) clearInterval(attachTimer);
      attachTimer = null;
      return;
    }
    const left = attachLeft(state);
    const waiting = left > 0 || state.busy === true || state.data === null;
    $('ai-attach-send').disabled = waiting || state.sending === true;
    $('ai-attach-wait').textContent = state.busy === true ? '更新しています…' : '';   // REQ-106：押せない 1 秒の残りの秒は出さない（ボタンを薄くするだけ）
    if (!waiting && attachTimer !== null) {
      clearInterval(attachTimer);
      attachTimer = null;
    }
  };

  const startAttachTimer = () => {
    if (attachTimer !== null) clearInterval(attachTimer);
    attachTimer = setInterval(attachTick, 100);
    attachTick();
  };

  const attachCountsText = data => {
    if (data.raw) return '機密候補は伏せません（資料の中身だけ。依頼の文・機器の出力・調査メモは、今までどおり伏せます）';
    const c = data.counts;
    if (c.total_lines === 0) return '伏せた行はありません';
    return `伏せた行：${c.total_lines} 行（値を伏せた ${c.values_masked}・行ごと送らない ${c.lines_dropped}・既知の秘密 ${c.known_secrets}・キーの形・ブロック ${c.extra_rules}）`;
  };

  const ATTACH_ORIGIN_LABELS = { attachment: '添付', carried: '前の資料' };
  const attachSourceText = row => {
    const where = typeof row.case === 'string' && row.case !== '' ? `${row.case}／${row.source}` : row.name;
    const extra = [`${row.chars} 文字`];
    if (row.secret_cells > 0) extra.push(`秘密として印が付いたセル ${row.secret_cells} 件`);
    return `${ATTACH_ORIGIN_LABELS[row.origin] || '添付'}：${where}（${extra.join('・')}）`;
  };

  const renderAttachConfirm = state => {
    const data = state.data;
    if (data === null) return;
    $('ai-attach-dests').replaceChildren(...data.destinations.map(row => aiEl(
      'li', '', `${row.part_label}（${row.role}）→ ${row.profile}・${row.model || 'モデル未設定'}・${row.local ? '機密情報を送付可能な LLM' : '外部'}`)));
    $('ai-attach-mode-masked').checked = !data.raw;
    $('ai-attach-mode-raw').checked = data.raw;
    $('ai-attach-raw-warning').hidden = !data.raw;
    $('ai-attach-raw-warning').textContent = data.raw ? data.raw_warning : '';
    $('ai-attach-counts').textContent = attachCountsText(data);
    $('ai-attach-sources').replaceChildren(...data.attachments.map(row => aiEl('li', '', attachSourceText(row))));
    $('ai-attach-secret').hidden = !(data.secret_cells > 0);
    $('ai-attach-secret').textContent = data.secret_cells > 0
      ? (data.raw ? `秘密として印が付いたセルが ${data.secret_cells} 件あります（原文で送ります）` : `PartsPilot が秘密として印を付けたセル ${data.secret_cells} 件を伏せます`) : '';
    $('ai-attach-carry-note').hidden = !data.carry_reason;
    $('ai-attach-carry-note').textContent = data.carry_reason || '';
    $('ai-attach-images').checked = data.send_images;
    $('ai-attach-images').disabled = !data.images_selectable || data.image_count === 0;
    $('ai-attach-images-note').textContent = !data.images_selectable ? data.images_reason
      : data.image_count === 0 ? '読み取れた画像はありません' : `読み取れた画像：${data.image_count} 枚（既定は送りません。選んだときだけ、依頼の整理と報告に送ります）`;
    $('ai-attach-image-warning').hidden = !data.send_images;
    $('ai-attach-image-warning').textContent = data.send_images ? `${data.image_warning}（見積もり約 ${data.image_tokens} トークン）` : '';
    $('ai-attach-thumbs').replaceChildren(...data.thumbnails.filter(item => typeof item.url === 'string' && item.url.startsWith('data:image/')).map(item => {
      const img = document.createElement('img');
      img.src = item.url;
      img.alt = `${item.name}（縮小）`;
      return img;
    }));
    $('ai-attach-prompt').textContent = data.prompt;
    $('ai-attach-excerpt').textContent = data.next_step_excerpt;
    $('ai-attach-key-note').textContent = data.key_note;
  };

  // プレビューと札を（作り直して）受け取る。作り直すたびに 1 秒を数え直し、更新中は送れない
  const loadAttachPreview = async (state, raw, images, note = '') => {
    const tab = state.tab;
    state.busy = true;
    state.token = '';
    state.shownAt = null;
    state.sending = false;
    startAttachTimer();
    let result;
    try {
      result = await api().ai_attach_preview(tab.gen, tab.ai.draft, tab.ai.profileId === '' ? null : tab.ai.profileId, raw, images, carryActive(tab.ai), ...aiPlatformArgs(tab));
    } catch (error) {
      result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    if (attachConfirm !== state) return;   // 途中でキャンセルされた
    state.busy = false;
    if (result.ok === true && result.decide_first === true) {
      // 資料つきの依頼が、機器の一覧の登録の頼みかもしれないとき（REQ-97）：先に AI が、アプリの操作か調査かを決める。確認の窓は作らず（開いていたら閉じ）、札なしで始める。
      // 調査と決まったときは Python が「確認が要る」と断り（reopen_confirm）、startAi が確認の窓を開き直す。開き直した確認でまた「先に決める」と返ってきても、繰り返さない
      if (state.reopened !== true) {
        closeAttachConfirm();
        startAi(tab, null);
        return;
      }
      state.data = null;
      $('ai-attach-message').textContent = 'プレビューを作れませんでした';
      $('ai-attach-message').className = 'cp-prompt-line cp-cred-message-error';
      attachTick();
      return;
    }
    if (!result.ok && result.code === 'carry_unusable') {
      // 前の資料だけで、しかも使えない：理由を欄に出し、使う印を外して、確認の画面は開かない
      applyMaterials(tab, result);
      tab.ai.carryOn = false;
      tab.ai.carryReason = result.carry_reason || result.message || '';
      closeAttachConfirm();
      if (tab === current) renderAi();
      return;
    }
    if (result.ok && result.use_carry !== true && result.carry_reason) {   // ほかの資料はあるが、前の資料は使えない：前の資料なしで進める
      tab.ai.carryOn = false;
      tab.ai.carryReason = result.carry_reason;
      if (tab === current) renderAi();
    }
    if (!result.ok) {
      state.data = null;
      $('ai-attach-message').textContent = result.message || 'プレビューを作れませんでした';
      $('ai-attach-message').className = 'cp-prompt-line cp-cred-message-error';
      attachTick();
      return;
    }
    state.data = result;
    state.token = result.token;
    state.shownAt = performance.now();   // 出てから 1 秒は押せない（作り直すたびに数え直す）
    $('ai-attach-message').textContent = note;   // 断られた理由は、作り直したあとも残す
    $('ai-attach-message').className = note === '' ? 'cp-prompt-line' : 'cp-prompt-line cp-cred-message-error';
    renderAttachConfirm(state);
    startAttachTimer();
  };

  const closeAttachConfirm = () => {
    attachConfirm = null;
    if (attachTimer !== null) clearInterval(attachTimer);
    attachTimer = null;
    if (attachDialog.open) attachDialog.close();
  };

  // reopened：「先に決める」の後で、調査と決まって開き直した確認の窓（REQ-97。もう一度「先に決める」を受けて繰り返さない）。note：開き直した理由（Python の文）
  const openAttachConfirm = (tab, reopened = false, note = '') => {
    const ai = tab.ai;
    if (ai.running || ai.busy || !aiHasMaterials(ai)) return;
    if (ai.draft.trim() === '') {
      aiSay(tab, '依頼内容を入力してください', true);
      return;
    }
    if (aiAppOnly(tab)) {   // 接続していないタブ（REQ-97）：資料を添えていても、確認の窓は開かない（アプリの操作の依頼。資料を LLM に送る前の確認は、AI が出す問い register_send で行う）
      startAppAi(tab);
      return;
    }
    attachConfirm = { tab, token: '', shownAt: null, busy: true, data: null, sending: false, reopened };
    $('ai-attach-message').textContent = '';
    $('ai-attach-send').disabled = true;
    if (!attachDialog.open) attachDialog.showModal();
    loadAttachPreview(attachConfirm, null, false, note);   // 選択の既定は Python が決める（送り先が全部「機密情報を送付可能な LLM」なら原文、そうでなければ伏せる。画像は送らない）
  };

  const cancelAttachConfirm = async () => {
    const state = attachConfirm;
    closeAttachConfirm();
    if (state === null) return;
    try {
      await api().ai_attach_cancel(state.tab.gen);   // 札を捨てる。何も送らない
    } catch (error) {
      // 通信できなくても、窓は閉じる（札は期限で切れる）
    }
  };

  const changeAttachChoice = event => {
    if (event.isTrusted !== true) return;   // 人が実際に切り替えたときだけ（JavaScript から作ったイベントでは切り替えない）
    const state = attachConfirm;
    if (state === null || state.busy === true || state.sending === true) return;
    loadAttachPreview(state, $('ai-attach-mode-raw').checked, $('ai-attach-images').checked);
  };
  $('ai-attach-mode-masked').addEventListener('change', changeAttachChoice);
  $('ai-attach-mode-raw').addEventListener('change', changeAttachChoice);
  $('ai-attach-images').addEventListener('change', changeAttachChoice);

  $('ai-attach-send').addEventListener('click', async event => {
    if (event.isTrusted !== true) return;   // 人が実際に押したときだけ
    const state = attachConfirm;
    if (state === null || state.busy === true || state.sending === true || state.data === null || state.token === '') return;
    if (attachLeft(state) > 0) return;   // 出てから 1 秒は送らない（押せない形にした見た目だけに頼らない）
    state.sending = true;
    $('ai-attach-send').disabled = true;
    const tab = state.tab;
    const result = await startAi(tab, state.token);
    if (attachConfirm !== state) return;
    state.sending = false;
    if (result !== null && result.ok) {
      closeAttachConfirm();
      return;
    }
    // 断られた（札が使えない・内容が変わった・1 秒たっていない など）：札はもう使えないので、作り直して、もう一度確かめてもらう
    $('ai-attach-message').textContent = result === null ? '' : (result.message || '送れませんでした');
    $('ai-attach-message').className = 'cp-prompt-line cp-cred-message-error';
    if (result !== null && result.confirm_again === true) loadAttachPreview(state, state.data.raw, state.data.send_images, result.message || '');
    else attachTick();
  });
  $('ai-attach-cancel').addEventListener('click', cancelAttachConfirm);
  attachDialog.addEventListener('cancel', event => {
    event.preventDefault();   // Esc は「キャンセル」と同じ
    cancelAttachConfirm();
  });

  // ---- 状態の帯・進み具合
  // ---- 状況の行（REQ-86 決定2）：項目は3つだけ。「呼び出し N 回（今月 M／上限）」・LLM プロファイル・承認モード。
  // 承認単位・承認必須を無効にしている項目・送信先と接続先・ラウンド・推定料金は、状況の行に出さない（詳しいレポートの先頭に出す。statusDetailRows）。
  // AI 用のシェル・乗り込みの帯の文・依頼の知らせ・承認モードが変わった知らせは、状況の行ではなく、会話の欄の知らせ（aiNoteItems）として出す
  const aiChosenChoice = ai => ai.choices.find(choice => choice.id === ai.profileId);
  const aiCallsLine = ai => {
    if (ai.state !== null && typeof ai.state.calls_line === 'string' && ai.state.calls_line !== '') return ai.state.calls_line;
    if (ai.state !== null) return `呼び出し ${ai.state.calls} 回`;
    if (ai.callsLine !== '') return ai.callsLine;   // 終わった後も、最後の文を残す
    const chosen = aiChosenChoice(ai);
    if (chosen !== undefined && typeof chosen.usage_line === 'string' && chosen.usage_line !== '') return chosen.usage_line;   // 作業の前：選んだプロファイルの今月の使用量と、呼び出し 0 回
    return ai.usageLine !== '' ? ai.usageLine : '呼び出し 0 回';
  };

  // 詳しいレポートの先頭の「状況」：Python が渡した status_detail（label と text の並び）があればそれ。無ければ、状態の知らせから作る
  const statusDetailRows = (detail, state) => {
    if (Array.isArray(detail)) return detail.map(row => ({ label: String(row.label), text: String(row.text) }));
    if (state === null || state === undefined) return [];
    const rows = [
      { label: '承認単位', text: approvalUnitShown(state.unit) },
      { label: '承認必須を無効にしている項目', text: state.must_off.length > 0 ? state.must_off.join('・') : 'なし', warn: state.must_off.length > 0 },
      { label: '送信先', text: state.targets_text ? `LLM：${state.targets_text}／接続先の機器：${state.destination || '（不明）'}` : `LLM プロファイル「${state.profile}」／接続先の機器：${state.destination || '（不明）'}` },
      { label: 'ラウンド', text: `${state.rounds}/${state.max_rounds}` },
      { label: '推定料金', text: state.cost_text }
    ];
    if (state.usage_text) rows.push({ label: '使用量', text: state.usage_text });
    return rows;
  };

  // 会話の欄の知らせ：[クラス, 文] の並び。依頼の知らせ（変更の依頼と整理した）・調べるときの知らせ・AI 用のシェル（REQ-63）・乗り込み（REQ-65・REQ-67）・Python から届いた知らせ
  const aiNoteItems = ai => {
    const items = [];
    if (ai.requestNotice !== '') items.push(['cp-ai-request-notice', ai.requestNotice]);
    for (const text of ai.notices) items.push(['cp-ai-note-line', text]);
    if (ai.shell !== null) {
      for (const text of ai.shell.lines) items.push([ai.shell.stuck || ai.shell.problem !== '' ? 'cp-ai-must-off cp-ai-shell-note' : 'cp-ai-shell-note', text]);
    }
    if (ai.hop !== null) {
      for (const text of ai.hop.lines) items.push([ai.hop.warning ? 'cp-ai-must-off cp-ai-hop-note' : 'cp-ai-hop-note', text]);
    }
    if (ai.hopNote !== '') items.push(['cp-ai-must-off cp-ai-hop-note', ai.hopNote]);   // 登録の経路では届かなかったため、今の機器から乗り込みました（理由：…）（REQ-67）
    for (const note of ai.notes) items.push([note.level === 'warning' ? 'cp-ai-note-line cp-ai-must-off' : 'cp-ai-note-line', note.text]);
    return items;
  };

  const renderAiState = (ai, problem, appOnly = false) => {
    $('ai-state').hidden = problem !== '';
    $('ai-status-calls').textContent = aiCallsLine(ai);
    $('ai-status-calls').hidden = appOnly;   // 接続していないタブは、使用量を数えて出さない（送り先だけを見せる）
    const choose = ai.choices.length >= 2;   // プロファイルが複数あるときは、状況の行の中の選択で選ぶ（作業中は押せない）。1つなら名前だけ
    const chosen = aiChosenChoice(ai);
    const name = ai.running ? ai.profileName : (chosen !== undefined ? chosen.name : ai.profileName);
    $('ai-status-profile').textContent = name === '' ? '' : `LLM プロファイル：${name}`;
    $('ai-status-profile').hidden = choose || name === '';
    // 接続していないタブ（REQ-96）：選んだプロファイルの送り先（名前と接続先）を、送る前から欄に見せる（ここへ送られる、と分かるように）
    const destination = appOnly && chosen !== undefined ? (ai.appDestinations[chosen.id] || '') : '';
    $('ai-status-dest').hidden = destination === '';
    $('ai-status-dest').textContent = destination === '' ? '' : `送り先：${chosen.name}（${destination}）`;
    $('ai-notes').replaceChildren(...aiNoteItems(ai).map(([cls, text]) => aiEl('p', cls, text)));
  };

  // 端末ログのその位置へ：画面は、受け取った文字の通し番号と、端末の表示の行の対応（目印）を覚えている。表示から消えていれば、端末ログのファイル名と位置を出す
  const recordLogMark = (tab, end) => {
    if (typeof tab.terminal.registerMarker !== 'function') return;
    let marker = null;
    try {
      marker = tab.terminal.registerMarker(0);
    } catch (error) {
      marker = null;
    }
    if (marker === null || marker === undefined) return;
    tab.ai.marks.push({ end, marker });
    if (tab.ai.marks.length > AI_MAX_MARKS) tab.ai.marks.shift();
  };

  const goToLog = (tab, step) => {
    const mark = tab.ai.marks.find(item => item.end >= step.log_chars && item.marker.isDisposed !== true);
    if (mark !== undefined && typeof tab.terminal.scrollToLine === 'function') {
      tab.terminal.scrollToLine(mark.marker.line);
      aiSay(tab, `端末の表示の ${mark.marker.line + 1} 行目へ移動しました（${step.number}. ${step.command}）`, false);
      return;
    }
    aiSay(tab, `画面のスクロールバッファから消えています。端末ログ：${step.log_file || '（なし）'}（${step.log_chars} 文字目）を参照してください`, false);
  };

  // ---- LLM の自由な文を、限られた書き方だけ画面の部品にして描く（REQ-77）
  // 使える書き方：見出し（行頭の #）・箇条書き（行頭の - か *）・番号つきの箇条書き（行頭の 1.）・表（縦線と区切りの行）・コードの囲み（バッククォート3つ）・太字（アスタリスク2つ）・
  // 行内のコード（バッククォート1つ）。**HTML を経由しない**：DOM の部品を作り、文字は textContent（文字列の追加）だけで入れる（innerHTML は使わない）。
  // リンク・画像・HTML は、書いたままの文字として出す（要素は作らない）。閉じていない囲み・太字などの崩れた書き方も、そのまま文字で出す。
  const AI_TONES = ['ok', 'ng', 'warn', 'muted'];
  // 結果の印（バッジ）。文字と調子（色）は Python が値から決めて渡す（LLM に色を決めさせない）。色だけに頼らず、文字も出す
  const aiBadge = (text, tone) => aiEl('span', `cp-ai-badge cp-ai-badge--${AI_TONES.includes(tone) ? tone : 'muted'}`, text);

  const copyAiText = async (button, text) => {
    let label = 'コピーしました';
    try {
      await navigator.clipboard.writeText(text);
    } catch (error) {
      label = 'コピーできませんでした';
    }
    button.textContent = label;
    setTimeout(() => { button.textContent = 'コピー'; }, 1500);
  };

  // コードの囲み：等幅の文字と［コピー］のボタン。押すと、囲みの中の文字だけをクリップボードへ写す（押して機器へ送る口は作らない）
  // insertTab を渡すと、［コピー］の隣に［端末に入れる］を置く（REQ-83）。押すと、端末の入力の行に文字だけを入れる（Enter は送らない。実行は人が Enter を押したとき）
  const aiCodeBox = (text, copyLabel, insertTab) => {
    const box = aiEl('div', 'cp-ai-code');
    box.append(aiEl('pre', 'cp-ai-code-text', text));
    const copy = aiEl('button', 'pilot-button pilot-button--secondary cp-ai-code-copy', 'コピー');
    copy.type = 'button';
    copy.setAttribute('aria-label', copyLabel);
    copy.addEventListener('click', () => { copyAiText(copy, text); });
    box.append(copy);
    if (insertTab !== undefined && insertTab !== null) {
      const insert = aiEl('button', 'pilot-button pilot-button--secondary cp-ai-code-insert', '端末に入れる');
      insert.type = 'button';
      insert.setAttribute('aria-label', 'コマンドを端末の入力の行に入れる（Enter は送りません）');
      insert.addEventListener('click', () => { insertAiCommand(insertTab, text); });
      box.append(insert);
    }
    return box;
  };

  // ［端末に入れる］を押せない間：AI の操作中・調査が動いている間・承認や質問の待ち・未接続（Python の ai_insert_command も同じ決まりで断る）
  const aiInsertBlocked = tab => tab.aiTurn === true || tab.ai.running || tab.ai.busy || tab.ai.ask !== null || tab.connected !== true;
  const insertAiCommand = async (tab, text) => {
    if (aiInsertBlocked(tab)) {
      refreshInsertButtons();
      return;
    }
    let result;
    try {
      result = await api().ai_insert_command(tab.gen, text);
    } catch (error) {
      result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    if (result.ok) {
      aiSay(tab, '端末の入力の行に入れました。実行するときは、端末で Enter を押してください', false);
      if (tab === current) tab.terminal.focus();
    } else {
      aiSay(tab, result.message, true);
    }
  };
  // 状態が変わるたびに、押せるかを描き直す（AI の操作の始まり・終わり、調査の開始・終了、承認や質問の出入り、切断）
  const refreshInsertButtons = () => {
    const tab = current;
    const blocked = tab === null || aiInsertBlocked(tab);
    for (const button of document.querySelectorAll('#ai-report-body .cp-ai-code-insert')) button.disabled = blocked;
  };

  const AI_INLINE = /`([^`\n]+)`|\*\*([^*\n]+)\*\*/g;
  const aiInline = (parent, text) => {
    let last = 0;
    for (const match of text.matchAll(AI_INLINE)) {
      if (match.index > last) parent.append(text.slice(last, match.index));
      if (match[1] !== undefined) parent.append(aiEl('code', 'cp-ai-inline-code', match[1]));
      else parent.append(aiEl('strong', '', match[2]));
      last = match.index + match[0].length;
    }
    if (last < text.length) parent.append(text.slice(last));
  };

  const AI_TABLE_SEPARATOR = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;
  const AI_BULLET = /^\s*[-*+]\s+(.*)$/;
  const AI_NUMBERED = /^\s*\d{1,3}[.)]\s+(.*)$/;
  const AI_HEADING = /^\s*(#{1,6})\s+(.+?)\s*$/;
  const aiCells = line => {
    let body = line.trim();
    if (body.startsWith('|')) body = body.slice(1);
    if (body.endsWith('|')) body = body.slice(0, -1);
    return body.split('|').map(cell => cell.trim());
  };

  // insertable は { tab, commands }（変更の依頼の報告の「次にできること」だけ）。commands にちょうど入っているコードの囲みに［端末に入れる］を付ける（REQ-83）
  const aiRichText = (text, insertable) => {
    const root = aiEl('div', 'cp-ai-rich');
    const lines = String(text).split('\n');
    let paragraph = [];
    const flush = () => {
      if (paragraph.length === 0) return;
      const block = aiEl('p', '');
      paragraph.forEach((line, index) => {
        if (index > 0) block.append(aiEl('br', ''));
        aiInline(block, line);
      });
      root.append(block);
      paragraph = [];
    };
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (/^\s*```/.test(line)) {   // コードの囲み
        let end = i + 1;
        while (end < lines.length && !/^\s*```\s*$/.test(lines[end])) end += 1;
        if (end >= lines.length) {   // 閉じていない囲み：残りを、そのまま文字で出す
          flush();
          root.append(aiEl('p', 'cp-ai-rich-raw', lines.slice(i).join('\n')));
          break;
        }
        flush();
        const body = lines.slice(i + 1, end).join('\n');
        const insertTab = insertable !== undefined && insertable !== null && insertable.commands.includes(body) ? insertable.tab : null;
        root.append(aiCodeBox(body, 'コードをコピー', insertTab));
        i = end + 1;
        continue;
      }
      if (line.trim() === '') {
        flush();
        i += 1;
        continue;
      }
      const heading = AI_HEADING.exec(line);
      if (heading !== null) {
        flush();
        const node = aiEl('h4', `cp-ai-rich-h cp-ai-rich-h${heading[1].length}`);
        aiInline(node, heading[2]);
        root.append(node);
        i += 1;
        continue;
      }
      if (line.includes('|') && i + 1 < lines.length && AI_TABLE_SEPARATOR.test(lines[i + 1]) && aiCells(line).length === aiCells(lines[i + 1]).length) {   // 表（区切りの行つき）
        flush();
        const columns = aiCells(line).length;
        const table = aiEl('table', 'cp-ai-table');
        const thead = aiEl('thead', '');
        const head = aiEl('tr', '');
        for (const cell of aiCells(line)) {
          const th = aiEl('th', '');
          aiInline(th, cell);
          head.append(th);
        }
        thead.append(head);
        table.append(thead);
        const body = aiEl('tbody', '');
        i += 2;
        while (i < lines.length && lines[i].includes('|') && lines[i].trim() !== '') {
          const row = aiEl('tr', '');
          const cells = aiCells(lines[i]);
          for (let column = 0; column < columns; column += 1) {
            const td = aiEl('td', '');
            aiInline(td, cells[column] || '');
            row.append(td);
          }
          body.append(row);
          i += 1;
        }
        table.append(body);
        root.append(table);
        continue;
      }
      const bullet = AI_BULLET.exec(line);
      const numbered = bullet === null ? AI_NUMBERED.exec(line) : null;
      if (bullet !== null || numbered !== null) {   // 箇条書き・番号つき
        flush();
        const ordered = numbered !== null;
        const list = aiEl(ordered ? 'ol' : 'ul', 'cp-ai-rich-list');
        while (i < lines.length) {
          const found = (ordered ? AI_NUMBERED : AI_BULLET).exec(lines[i]);
          if (found === null) break;
          const item = aiEl('li', '');
          aiInline(item, found[1]);
          list.append(item);
          i += 1;
        }
        root.append(list);
        continue;
      }
      paragraph.push(line);
      i += 1;
    }
    flush();
    return root;
  };

  // ---- 進捗の一覧（REQ-86 決定2）：1手順1行「手順N　コマンド　判定・結果　端末へ」。
  // 番号の欄は中身の幅に合わせる（固定の幅にしない。2桁・3桁でも左が切れない）。コマンドは長ければ末尾を省き、全文は指したとき（title）に出す。コマンドを押すとコピーできる。
  // 分類・印・LLM の判定・理由・「出力は LLM に送信していません」は、指したときの説明（title）と、詳しいレポートの窓（full の行）に出す。
  // 結果の印（OK・要確認・承認待ち・拒否・送信結果不明・未送信）は、行に残す。「端末へ」は行の右の小さなリンク（動きは「端末の該当箇所へ移動」と同じ）
  const AI_STEP_COMMAND_LIMIT = 40;
  const aiStepIsNote = step => step.kind === 'substituted' || step.kind === 'ai_question' || step.kind === 'rag';
  const aiShortCommand = text => {
    const one = String(text).replace(/\s+/g, ' ').trim();
    return one.length > AI_STEP_COMMAND_LIMIT ? `${one.slice(0, AI_STEP_COMMAND_LIMIT)}…` : one;
  };
  const aiStepMeta = step => {
    const meta = [];
    if (step.phase_text) meta.push(step.phase_text);
    if (step.category_label) meta.push(step.category_label);
    if (Array.isArray(step.marks) && step.marks.length > 0) meta.push(`フラグ：${step.marks.join('・')}`);
    if (step.opaque) meta.push('内容を判定できない実行（スクリプト・eval など）');
    if (step.llm_judgment) meta.push(`LLM の判定：${step.llm_judgment}`);
    if (step.standing) meta.push(step.standing);   // 「常に承認」に当たった行の印（REQ-63）
    if (step.sent_text) meta.push(step.sent_text);
    if (step.result_text) meta.push(`実行結果：${step.result_text}`);
    if (step.reason) meta.push(`理由：${step.reason}`);
    if (step.withheld) meta.push('出力は LLM に送信していません');
    return meta.join('　');
  };

  // 端末へ移る前に、詳しいレポートの窓が開いていれば閉じる（窓の後ろの端末が見えるように）
  const aiReportDialog = $('ai-report-dialog');
  const aiStepRows = (tab, steps, full) => steps.map(step => {
    if (aiStepIsNote(step)) {   // 代わりに呼んだ知らせ・AI の質問と答え（REQ-73）・資料の検索（REQ-75）（手ではない。番号・コマンド・端末ログの位置は無い）
      const note = aiEl('li', 'cp-ai-step cp-ai-step--notice');
      note.append(aiEl('div', 'cp-ai-step-meta', step.text));
      return note;
    }
    const li = aiEl('li', `cp-ai-step cp-ai-step--line${step.sent === 'send_unknown' ? ' cp-ai-step--unknown' : ''}${step.sent === 'refused' ? ' cp-ai-step--refused' : ''}${tab.ai.focusStep === step.number ? ' cp-ai-step--focus' : ''}`);
    li.setAttribute('data-step', String(step.number));
    const detail = aiStepMeta(step);
    if (detail !== '') li.setAttribute('title', detail);
    const head = aiEl('div', 'cp-ai-step-head');
    head.append(aiEl('span', 'cp-ai-step-no', `手順${step.number}`));
    const command = aiEl('button', 'cp-ai-step-command', aiShortCommand(step.command));
    command.type = 'button';
    command.setAttribute('title', `${step.command}\n（押すとコピーします）`);
    command.setAttribute('aria-label', `コマンドをコピー：${step.command}`);
    command.addEventListener('click', async () => {
      let label = 'コピーしました';
      try {
        await navigator.clipboard.writeText(step.command);
      } catch (error) {
        label = 'コピーできませんでした';
      }
      command.textContent = label;
      setTimeout(() => { command.textContent = aiShortCommand(step.command); }, 1500);
    });
    head.append(command);
    const result = aiEl('span', 'cp-ai-step-result');
    if (step.badge) result.append(aiBadge(step.badge.text, step.badge.tone));   // OK・要確認・承認待ち・拒否・送信結果不明・未送信（調子は Python が決める）
    const shortResult = step.result_text || step.sent_text || '';
    if (shortResult !== '') result.append(step.badge ? ' ' : '', aiEl('span', 'cp-ai-step-result-text', shortResult));
    head.append(result);
    if (step.log_chars !== null && step.log_chars !== undefined) {
      const jump = aiEl('button', 'cp-ai-step-jump', '端末へ');
      jump.type = 'button';
      jump.setAttribute('title', '端末の該当箇所へ移動');
      jump.setAttribute('aria-label', '端末の該当箇所へ移動');
      jump.addEventListener('click', () => {
        if (aiReportDialog.open) aiReportDialog.close();
        goToLog(tab, step);
      });
      head.append(jump);
    }
    li.append(head);
    if (full && detail !== '') li.append(aiEl('div', 'cp-ai-step-meta', detail));
    return li;
  });

  const aiStepCount = steps => steps.filter(step => !aiStepIsNote(step)).length;

  // ---- 会話の欄：前の依頼（吹き出し・進み具合・答え）を、新しいものを下にして積む（REQ-86 決定1・2）。メモリの中だけ。再起動の後は［前の会話を開く］で記録から作り直す
  let turnsShown = null;   // { ai, version }：同じ中身なら作り直さない（畳んだ進捗の開け閉め・スクロールの位置を保つ）
  const aiAnswerNodes = (lines, buttons) => {
    const nodes = lines.map((text, index) => aiEl('p', index === 0 ? 'cp-ai-answer-line cp-ai-answer-line--first' : 'cp-ai-answer-line', text));
    if (buttons !== null) nodes.push(buttons);   // アプリの操作の依頼（REQ-96）には、詳しいレポートが無い
    return nodes;
  };
  // 今のアプリの操作の依頼：行った操作の1行ずつ（文字は textContent だけ。機器名・フォルダ名を HTML にしない。REQ-96）。終わったら、次の依頼のとき前の依頼として積む
  const renderAiApp = tab => {
    const ai = tab.ai;
    const box = $('ai-app-lines');
    box.hidden = ai.appLines.length === 0 && ai.appRegistered.length === 0;
    box.replaceChildren(...ai.appLines.map(line => aiEl('p', `cp-ai-app-line cp-ai-app-line--${line.level}`, line.text)), ...ai.appRegistered.map(entry => registeredCard(tab, entry)));
  };

  // 登録したことの知らせ（REQ-97。ai_app_registered）：台数・作ったフォルダ・LLM の注意書き・［元に戻す］。文字は textContent だけ。
  // ［元に戻す］は、人が実際に押したときだけ ai_app_undo（その知らせの番号）を呼ぶ。押したら、結果を待つ間も、依頼が終わった後も、次の依頼が始まった後も、二度とは押せない（押したかどうかは知らせごとに持つ）。
  // 戻せない理由（{ ok: false, message }）は、その知らせの下に出す。確認（undo_confirm）が要るときは、Python が問いを出す（ここでは何もしない）。
  // 部品は知らせごとに1つだけ作って使い回す（今の依頼から、前の依頼の吹き出しへ移っても、同じ部品）
  // 戻せるのは直前の変更1つだけ（Python が覚えるのも1つ）。新しい変更の知らせが来たら、前の知らせの［元に戻す］は押せなくする
  // （公開前のレビューで見つけた：古い知らせのボタンを押すと、押した変更ではなく最新の変更を戻すカードが出ていた）。全部のタブで1つ
  const undoEntries = [];
  const SUPERSEDED_NOTE = 'このあと新しい変更をしたため、この変更は［元に戻す］では戻せません';
  const rememberUndo = entry => {
    if (entry.undo_available) {
      for (const old of undoEntries.splice(0)) {
        if (old.used === true) continue;
        old.used = true;
        old.superseded = true;
        if (old.node !== undefined) {
          const button = old.node.querySelector('.cp-ai-registered-undo');
          if (button !== null) button.disabled = true;
          old.node.append(aiEl('p', 'cp-ai-registered-undo-note', SUPERSEDED_NOTE));
        }
      }
      undoEntries.push(entry);
    }
    return entry;
  };

  const registeredCard = (tab, entry) => {
    if (entry.node !== undefined) return entry.node;
    const box = aiEl('div', 'cp-ai-registered');
    // REQ-98：機器一覧の変更（ai_app_changed）も同じ部品で出す（text は行った変更の1行、lines は変わった所の行、live_note は接続中のセッションの注意）
    box.append(aiEl('p', 'cp-ai-registered-count', entry.text !== '' ? entry.text : `${entry.count} 台を登録しました`));
    for (const line of entry.lines) box.append(aiEl('p', 'cp-ai-registered-line', line));
    if (entry.live_note !== '') box.append(aiEl('p', 'cp-ai-registered-note', entry.live_note));
    if (entry.folders.length > 0) box.append(aiEl('p', 'cp-ai-registered-folders', `作ったフォルダ：${entry.folders.join('・')}`));
    if (entry.llm_note !== '') box.append(aiEl('p', 'cp-ai-registered-note', entry.llm_note));
    const message = aiEl('p', 'cp-ai-registered-message cp-cred-message-error', '');
    message.hidden = true;
    if (entry.undo_available) {
      const undo = aiEl('button', 'pilot-button pilot-button--secondary cp-ai-registered-undo', entry.undo_label);
      undo.type = 'button';
      undo.disabled = entry.used === true;
      undo.addEventListener('click', async event => {
        if (event.isTrusted !== true || entry.used === true) return;   // 人が実際に押したときだけ。二度押しは受けない
        entry.used = true;
        undo.disabled = true;
        let result;
        try {
          // 欄の番号は、依頼が終わると捨てられる（つないだタブは接続の通し番号、そうでなければ新しい欄の番号で呼ぶ。戻す物を見せるカードを、今のタブの欄に出すため）
          let gen = entry.gen;
          if (!tab.closed) {
            if (tab.connected) gen = tab.gen;
            else {
              if (tab.appPane === null) await refreshAppOptions(tab);
              if (tab.appPane !== null) gen = tab.appPane;
            }
          }
          result = await api().ai_app_undo(gen);
        } catch (error) {
          result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
        }
        if (result !== null && typeof result === 'object' && result.ok === false) {
          message.textContent = typeof result.message === 'string' && result.message !== '' ? result.message : '元に戻せませんでした';
          message.hidden = false;
        }
      });
      box.append(undo);
      if (entry.undo_note !== '') box.append(aiEl('p', 'cp-ai-registered-undo-note', entry.undo_note));
    } else if (entry.undo_note !== '') {
      box.append(aiEl('p', 'cp-ai-registered-undo-note', entry.undo_note));
    }
    if (entry.superseded === true) box.append(aiEl('p', 'cp-ai-registered-undo-note', SUPERSEDED_NOTE));   // 描く前に新しい変更が来ていた
    box.append(message);
    entry.node = box;
    return box;
  };

  const registeredEntry = event => ({
    gen: event.gen,
    count: Number.isFinite(Number(event.count)) ? Number(event.count) : 0,
    folders: Array.isArray(event.folders) ? event.folders.map(item => (typeof item === 'string' ? item : String(item === null || item === undefined ? '' : item.path !== undefined ? item.path : item.name))) : [],
    llm_note: typeof event.llm_note === 'string' ? event.llm_note : '',
    text: typeof event.text === 'string' ? event.text : '',
    lines: Array.isArray(event.lines) ? event.lines.map(item => String(item)) : [],
    live_note: typeof event.live_note === 'string' ? event.live_note : '',
    undo_available: event.undo_available === true,
    undo_label: typeof event.undo_label === 'string' && event.undo_label !== '' ? event.undo_label : '元に戻す',
    undo_note: typeof event.undo_note === 'string' ? event.undo_note : '',
    used: false
  });
  // 使い方の質問の答え（REQ-99。ai_app_answer）：本文は改行を残して textContent だけで入れる（HTML にしない。答えの中の文は信用しないデータ）。もとにした節の題を添える。
  // 部品は知らせごとに1つだけ作って使い回す（registeredCard は entry.node があればそれを返す）
  const answerEntry = event => {
    const box = aiEl('div', 'cp-ai-registered cp-ai-answer');
    box.append(aiEl('p', `cp-ai-answer-text${event.kind === 'not_written' ? ' cp-ai-answer-text--not-written' : ''}`, typeof event.text === 'string' ? event.text : ''));
    const sources = Array.isArray(event.sources) ? event.sources.map(item => String(item)).filter(item => item !== '') : [];
    if (sources.length > 0) box.append(aiEl('p', 'cp-ai-registered-note cp-ai-answer-sources', `もとにした説明：${sources.join('、')}`));
    return { gen: event.gen, count: 0, folders: [], llm_note: '', text: '', lines: [], live_note: '', undo_available: false, undo_label: '', undo_note: '', used: false, node: box };
  };
  // 前の依頼を会話の上に積む（調査の依頼も、アプリの操作の依頼も。次の依頼が始まるとき）
  const stackPreviousTurn = ai => {
    if (ai.userText === '') return;
    if (ai.outcome !== null) {   // 続けての質問（REQ-86）：前の依頼（吹き出し・進み具合・答え）を、会話の上に積む
      ai.turns.push({
        task_id: ai.taskId, ask: ai.userText, answer_lines: ai.answerLines.length > 0 ? ai.answerLines : aiAnswerFallback(ai.outcome), outcome: ai.outcome, steps: ai.steps,
        status_detail: ai.statusDetail, state: ai.state, report_text: ai.reportText, notes: aiNoteItems(ai), progressOpen: false, latest: false, has_report: true
      });
    } else if (ai.appDone === true) {
      ai.turns.push({
        task_id: ai.taskId, ask: ai.userText, answer_lines: ai.appLines.map(line => line.text), app: true, outcome: null, steps: [], status_detail: null, state: null,
        report_text: '', notes: [], progressOpen: false, latest: false, has_report: false, registered: ai.appRegistered
      });
    }
    ai.appLines = [];
    ai.appDone = false;
    ai.appRegistered = [];   // 登録の知らせ（REQ-97）は前の依頼へ移った（同じ部品・同じ「押した」の印のまま）
  };
  const aiTurnNode = (tab, turn) => {
    const root = aiEl('div', 'cp-ai-turn');
    root.setAttribute('data-task', String(turn.task_id || ''));
    const ask = aiEl('div', 'pilot-bubble pilot-bubble--me cp-ai-bubble', turn.ask);
    root.append(ask);
    if (Array.isArray(turn.steps) && turn.steps.length > 0) {
      const progress = aiEl('details', 'cp-ai-section cp-ai-box cp-ai-box--progress');
      progress.open = turn.progressOpen === true;
      progress.addEventListener('toggle', () => { turn.progressOpen = progress.open; });
      progress.append(aiEl('summary', 'cp-ai-box-title', `進捗（${aiStepCount(turn.steps)} ステップ）`));
      const list = aiEl('ol', 'cp-ai-steps', '');
      list.replaceChildren(...aiStepRows(tab, turn.steps, false));
      progress.append(list);
      root.append(progress);
    }
    if (Array.isArray(turn.notes) && turn.notes.length > 0) {
      const notes = aiEl('div', 'cp-ai-notes', '');
      notes.replaceChildren(...turn.notes.map(([cls, text]) => aiEl('p', cls, text)));
      root.append(notes);
    }
    const buttons = aiEl('div', 'cp-ai-buttons');
    const open = aiEl('button', 'pilot-button pilot-button--secondary cp-ai-turn-report', '詳しいレポート');
    open.type = 'button';
    open.addEventListener('click', () => openAiReport(tab, turn));
    const copy = aiEl('button', 'pilot-button pilot-button--secondary cp-ai-turn-copy', 'コピー');
    copy.type = 'button';
    copy.addEventListener('click', () => copyTurnReport(tab, turn, copy));
    buttons.append(open, copy);
    const answer = aiEl('section', 'pilot-bubble pilot-bubble--ai cp-ai-bubble cp-ai-answer');
    answer.append(...aiAnswerNodes(turn.answer_lines, turn.app === true ? null : buttons));
    if (turn.app === true && Array.isArray(turn.registered)) answer.append(...turn.registered.map(entry => registeredCard(tab, entry)));   // 前の依頼で登録したこと（［元に戻す］は、押したかどうかをそのまま引き継ぐ。REQ-97）
    root.append(answer);
    return root;
  };
  const renderAiTurns = tab => {
    const ai = tab.ai;
    const version = ai.turns.length;
    // 件数だけでなく、並びそのもの（turns の配列）も同じときだけ作り直さない（前の会話を開く・［新しい会話］で配列を入れ替えると、件数が同じでも中身が違う）
    if (turnsShown !== null && turnsShown.ai === ai && turnsShown.turns === ai.turns && turnsShown.version === version && turnsShown.tab === tab) return;
    turnsShown = { ai, turns: ai.turns, version, tab };
    $('ai-turns').replaceChildren(...ai.turns.map(turn => aiTurnNode(tab, turn)));
  };

  // 今の依頼：依頼の吹き出し・進み具合（畳める）・答え。同じ id のまま（押したときの動きと Python への頼み方を変えない）
  const renderAiSteps = tab => {
    const ai = tab.ai;
    $('ai-user-bubble').hidden = ai.userText === '';
    $('ai-user-bubble').textContent = ai.userText;
    $('ai-progress').hidden = ai.steps.length === 0;
    $('ai-progress-summary').textContent = `進捗（${aiStepCount(ai.steps)} ステップ）`;
    $('ai-progress').open = ai.progressOpen === true;   // 始めると開く・終わると畳む。人が開け閉めしたら、それに従う（タブごと）
    $('ai-steps').replaceChildren(...aiStepRows(tab, ai.steps, false));
  };

  // ---- 承認・質問
  // 窓が画面に描かれてから 1 秒は、ボタンを押せない（ダブルクリックの2回目・キーの押しっぱなしが、続けて出た次の窓に入らないように。REQ-46）。
  // 数え始めるのは窓が描き終わったとき（決定者 2026-12-09）：DOM に入れて requestAnimationFrame を2回待ってから、その問いの ID を付けて Python に「描いた」と返し（ai_drawn）、
  // Python が受けた返事が来た時刻から 1 秒を数える（Python は合図を受けた時刻から数え、合図が来ていない問いの答えを断る。返事の後から数えるので、画面が先に押せる形にはならない）。
  // 畳んだ欄を開いた・別のタブから戻ったときも、描き終わったときから数え直す（合図は問いごとに最初の1回だけ Python に送る。2回目からは画面の中だけで数え直す）。
  const AI_ANSWER_DELAY_MS = 1000;
  const AI_DELAY_TICK_MS = 100;
  const aiNow = () => performance.now();   // 戻されても狂わない時計
  let aiDelayTimer = null;
  let aiDelayLive = null;   // いま見えている窓のボタンと残りの表示（0.1秒ごとに、この部品を直接書き換える。欄は作り直さない）

  const aiDelayLeft = ask => (typeof ask.shownAt === 'number' ? Math.max(0, AI_ANSWER_DELAY_MS - (aiNow() - ask.shownAt)) : AI_ANSWER_DELAY_MS);
  const aiAskGen = (tab, ask) => (typeof ask.gen === 'number' ? ask.gen : tab.gen);   // 問いの知らせに付いてきた番号（接続していないタブでは欄の番号。REQ-96）
  const aiAskVisible = (tab, ask) => aiOpen && current === tab && tab.ai.ask === ask;

  // 描き終わった合図を出す。描くまで（合図の返事が来るまで）は shownAt が無いので押せない。合図が届かなかったときは、欄を開き直す（見えなくなって、また見える）まで出し直さない
  // （描くたびに出し直すと、届かないまま描き直しが続く）。そのあいだは押せないまま（安全側）
  const aiArmDraw = (tab, a) => {
    if (typeof a.shownAt === 'number' || a.drawWaiting === true || a.drawFailed === true) return;
    a.drawWaiting = true;
    requestAnimationFrame(() => requestAnimationFrame(() => aiDrawn(tab, a)));
  };

  const aiDrawn = async (tab, a) => {
    if (!aiAskVisible(tab, a)) {   // 描く前に隠れた・別の問いに替わった：見えたときに出し直す
      a.drawWaiting = false;
      return;
    }
    if (a.drawnSent !== true) {
      let result;
      try {
        result = await api().ai_drawn(aiAskGen(tab, a), a.id);
      } catch (error) {
        result = { ok: false, code: 'error' };
      }
      a.drawWaiting = false;
      if (result.ok !== true) {
        a.drawFailed = true;
        if (result.code !== 'stale_question' && result.code !== 'no_question' && tab.ai.ask === a) {
          aiSay(tab, '確認の表示をアプリ本体に伝えられなかったため、ボタンを押せません。AI アシスタントの欄を閉じて、開き直してください', true);
        }
        return;
      }
      a.drawnSent = true;
    }
    a.drawWaiting = false;
    if (!aiAskVisible(tab, a)) return;   // 返事を待つ間に隠れた：見えたときに数え直す
    a.shownAt = aiNow();   // 1 秒を数え始める（Python が合図を受けた後）
    renderAi();
  };
  // REQ-106：押せない 1 秒の間も、残りの秒の文は出さない（ボタンを薄くするだけ。決定者 2026-12-08）。空の文の欄は CSS で隠れる
  const aiDelayText = () => '';

  const stopAiDelayTimer = () => {
    if (aiDelayTimer !== null) clearInterval(aiDelayTimer);
    aiDelayTimer = null;
    aiDelayLive = null;
  };

  const tickAiDelay = () => {
    const live = aiDelayLive;
    if (live === null) {
      stopAiDelayTimer();
      return;
    }
    const left = aiDelayLeft(live.ask);
    if (left > 0) return;
    if (live.note !== null && live.note !== undefined) live.note.hidden = true;
    if (typeof live.refresh === 'function') live.refresh();   // AI の質問のカード：選んだ状態に合わせて、ボタンと欄を使えるようにする（REQ-73）
    else for (const button of live.buttons) button.disabled = live.ask.stale === true || live.ask.sending === true;
    stopAiDelayTimer();
  };

  // 答えに付ける照合値：承認の問いは binding_hash。LLM に送る内容の確認（register_send。REQ-97）は、［送る］のときだけ binding（見せた内容の照合値。［やめる］には付けない）。
  // そのほかの問い（AI の質問・接続の一覧・読んだ表・元に戻す確認）には付けない
  const aiAnswerBinding = (ask, value) => {
    if (ask.kind === 'approval') return ask.binding_hash;
    if (ask.kind === 'register_send' && value === ask.send_value && typeof ask.binding === 'string') return ask.binding;
    return null;
  };

  const answerAi = async (tab, ask, value) => {
    if (tab.ai.ask !== ask || ask.stale === true || ask.sending === true) return;   // 出し直された・取り消された・もう答えた問いには答えない
    if (aiDelayLeft(ask) > 0) return;   // 出てから 1 秒は答えない（押せない形にした見た目だけに頼らない）
    const gen = tab.gen;
    const askGen = typeof ask.gen === 'number' ? ask.gen : tab.gen;   // 問いの知らせに付いてきた番号（接続していないタブでは欄の番号。REQ-96）
    const aiAppOnlyAsk = askGen !== tab.gen;
    ask.sending = true;
    renderAi();
    let result;
    try {
      result = await api().ai_answer(askGen, ask.id, value, aiAnswerBinding(ask, value));
    } catch (error) {
      result = { ok: false, code: 'error', message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    ask.sending = false;
    if (!aiAppOnlyAsk && (!tab.connected || tab.gen !== gen)) return;   // 答えを待つ間に切れた：問いはもう片付けてある（接続していないタブの欄の番号で聞いた問いは、つないだ後も同じ欄の番号で答える。REQ-96）
    if (result.ok) {
      if (tab.ai.ask === ask) tab.ai.ask = null;
      aiSay(tab, '', false);
      return;
    }
    if (result.code === 'changed') {   // 承認の中身が変わった：この画面は使えなくして、出し直された問いを待つ
      ask.stale = true;
      aiSay(tab, '内容が更新されました。もう一度内容を確認してください', true);
      return;
    }
    if (result.code === 'stale_question' || result.code === 'no_question') {
      if (tab.ai.ask === ask) tab.ai.ask = null;
    }
    if (result.code === 'not_drawn' && tab.ai.ask === ask) {   // Python に描き終わった合図が届いていない：合図を出し直し、そこから 1 秒を数え直す
      Object.assign(ask, { shownAt: null, drawnSent: false, drawWaiting: false, drawFailed: false });
    }
    // 'too_soon'（出してから 1 秒たっていない）：問いは消さずに、理由の文を出す（もう一度押せば答えになる）
    aiSay(tab, result.message || '回答を受け付けられませんでした', true);
  };

  const askRow = (label, value) => aiEl('p', '', `${label}${value}`);

  // 「常に承認」の範囲（REQ-63）：コマンドの語を1つずつ並べ、押した語までを「同じ」とする（その語まで同じなら、後ろは何でもよい）。既定は行の全部（この行だけ）。
  // 画面が Python に渡すのは、境目の番号（先頭から何語まで）だけ。語の文字は渡さない（覚えるものは、Python が申し出から作る）
  const standingBoundary = a => (typeof a.boundary === 'number' ? a.boundary : a.standing_offer.words.length);

  const standingPicker = a => {
    const words = a.standing_offer.words;
    const boundary = standingBoundary(a);
    const nodes = [aiEl('p', '', `許可リストに追加する範囲（登録先フォルダ：${a.standing_offer.folder}）：`)];
    nodes.push(aiEl('p', 'cp-ai-standing-hint', '単語をクリックすると、その単語までが一致すれば以降の引数は問わないパターンになります。クリックしない場合は、このコマンドと完全に一致する場合だけ許可します。'));
    const row = aiEl('div', 'cp-ai-standing-words');
    words.forEach((word, index) => {
      const chip = aiEl('button', `pilot-button pilot-button--secondary cp-ai-standing-word${index < boundary ? ' cp-ai-standing-word--same' : ''}`, word);
      chip.type = 'button';
      chip.setAttribute('aria-pressed', index === boundary - 1 ? 'true' : 'false');
      chip.disabled = a.stale === true || a.sending === true;
      chip.addEventListener('click', event => {
        if (event.isTrusted !== true) return;
        a.boundary = index + 1;
        renderAi();
      });
      row.append(chip);
    });
    nodes.push(row);
    nodes.push(aiEl('p', 'cp-ai-standing-summary', boundary >= words.length
      ? '現在の範囲：このコマンドのみ（完全一致）'
      : `現在の範囲：「${words.slice(0, boundary).join(' ')}」まで一致すれば、以降は何でもよい（ただし、以降に - で始まる新しい引数が増えた場合は再度確認します）`));
    return nodes;
  };

  // 「常に承認」：境目の番号だけを Python に渡し、確認の画面（保護された設定の変更）で人が「変更する」を押して保存できたときだけ、答えを送る。
  // やめたときは、承認の画面に戻る（問いは残っている）
  const startAlways = async (tab, ask) => {
    if (tab.ai.ask !== ask || ask.stale === true || ask.sending === true) return;
    if (aiDelayLeft(ask) > 0) return;
    ask.sending = true;
    renderAi();
    let result;
    try {
      result = await api().ai_always_plan(tab.gen, ask.id, standingBoundary(ask));
    } catch (error) {
      result = { ok: false, code: 'error', message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    ask.sending = false;
    if (!result.ok) {
      if (result.code === 'no_question' && tab.ai.ask === ask) tab.ai.ask = null;
      aiSay(tab, result.message || '「今後も許可」を開始できませんでした', true);
      return;
    }
    const send = async () => {
      renderAi();
      await answerAi(tab, ask, 'approve_always');
    };
    if (result.applied) {   // すでに覚えている：確認なしで答える
      if (result.saved === false) aiSay(tab, 'この確認はすでに終了しています', true);
      else await send();
      return;
    }
    openProtect(result, (text, isError) => aiSay(tab, text, isError === true), async saved => {
      if (saved && saved.standing_saved === false) {
        aiSay(tab, 'この確認はすでに終了しているため、回答を送信しませんでした', true);
        return;
      }
      await send();
    });
  };

  // ---- 承認の画面のコマンド欄（REQ-84）
  // コマンドの並びを1回だけ出し、各コマンドの横に短いラベル「判定・決めたもの」（例：変更・パターン）を付ける。
  // 送る文字がコマンドと本当に違うとき（エスケープ・置き換えで変わったとき）だけ、「送信する文字列」を出して、違う所に印を付ける。
  // 終了マーカーなどコードが足す部分と、判定の理由の文は、各コマンドの下の「詳細」に畳む。画面は textContent だけで組み立てる（HTML にしない）。
  const SEGMENT_TEXT = { changed: '変わった所', removed: '消えた所' };

  const segmentsNode = view => {
    const pre = aiEl('pre', 'cp-ai-send-text cp-ai-send-diff');
    for (const segment of view.segments) {
      const kind = segment.kind === 'changed' || segment.kind === 'removed' ? segment.kind : 'same';
      const span = aiEl('span', `cp-ai-seg cp-ai-seg--${kind}`, segment.text);
      if (kind !== 'same') span.title = SEGMENT_TEXT[kind];
      pre.append(span);
    }
    return pre;
  };

  // 「パターン」ボタン：押すと、分類ルールの窓を、その行を開いた状態で出す（画面から渡すのは機種と識別子だけ）。人が実際に押したときだけ受ける。
  // 待っている承認はそのまま残る（窓を開くだけで、問いには何もしない）
  const patternButton = (a, tab, pattern, single) => {
    // 決定者 2026-12-09：「パターン」では分からないので「根拠を見る」（分類ルールの窓で、当たった型を開く）
    const button = aiEl('button', 'pilot-button pilot-button--secondary cp-ai-pattern', single ? '根拠を見る' : `根拠を見る：${pattern.name}`);
    button.type = 'button';
    button.title = `この判定のもとになった分類ルールの型「${pattern.name}」を開く`;
    button.disabled = a.sending === true;
    button.addEventListener('click', event => {
      if (event.isTrusted !== true) return;
      openRulesDialog({ os: pattern.os, ident: pattern.ident, say: (text, isError) => { if (tab !== undefined && tab !== null) aiSay(tab, text, isError === true); } });
    });
    return button;
  };

  // 各コマンドの横のラベル：判定をやさしい言葉で（「読むだけ（参照系）」）。決めたもの（型・LLM・許可リストなど）は指したときの説明と「詳細」に出し、
  // 型に当たった行だけ［根拠を見る］を付ける（決定者 2026-12-09：「参照系・パターン」では分からない）
  const labelNodes = (line, a, tab) => {
    const label = aiEl('span', 'cp-ai-label', line.plain || line.label);
    if (line.decision_text) label.title = line.decision_text;
    const nodes = [label];
    const patterns = Array.isArray(line.patterns) ? line.patterns : [];
    if (line.decision === 'pattern' && patterns.length > 0) patterns.forEach(pattern => nodes.push(patternButton(a, tab, pattern, patterns.length === 1)));
    if (line.marks.length > 0) nodes.push(aiEl('span', 'cp-ai-label-marks', `フラグ：${line.marks.join('・')}`));
    return nodes;
  };

  const detailsBox = (view, line) => {
    const box = aiEl('details', 'cp-ai-details');
    box.append(aiEl('summary', '', '詳細'));   // 見出しは「詳細」だけ（付け足す文字の説明は中に出す。決定者 2026-12-09）
    if (view.added) {
      box.append(aiEl('p', '', `送信時にコードが付け足す文字：${view.added_note || '付け足し'}`));
      box.append(aiEl('pre', 'cp-ai-send-text cp-ai-send-added', view.added));
    }
    box.append(aiEl('p', '', '実際に送る文字（全文）：'));
    box.append(aiEl('pre', 'cp-ai-send-text', view.full));
    if (line !== null) {
      box.append(aiEl('p', '', '分類と理由：'));
      if (line.decision_text) box.append(aiEl('p', '', `判定のしかた：${line.decision_text}`));
      if (line.opaque) box.append(aiEl('p', '', '内容を判定できない実行：該当（LLM に問い合わせず「分類不明」としました）'));
      if (line.danger_words.length > 0) box.append(aiEl('p', '', `後半に危険なコマンド名を含む：${line.danger_words.join('・')}（LLM に問い合わせず「分類不明」としました）`));
      if (line.llm_judgment) box.append(aiEl('p', '', `LLM の判定：${line.llm_judgment}`));
      for (const text of line.reasons) box.append(aiEl('p', '', `- ${text}`));
    }
    return box;
  };

  const approvalCommands = (a, tab) => {
    const nodes = [aiEl('p', '', a.reply_to === null ? 'コマンド：' : '元のコマンド：')];
    const views = Array.isArray(a.send_views) ? a.send_views : [];
    a.commands.forEach((command, index) => {
      const given = views[index];
      // 送る文字の情報が無い問い（ゲートの古い形）は、素のコマンドだけを出し、送る文字の全文は「詳細」に入れる
      const view = given !== undefined ? given
        : { command, sent_command: command, differs: false, segments: [], added: '', added_note: '', full: a.send_texts[index] !== undefined ? a.send_texts[index] : command };
      const line = a.lines[index] !== undefined ? a.lines[index] : null;
      // 複数行のとき、承認が要る行に印を付ける（理由は一番上に出す。決定者 2026-12-09）
      const needed = a.commands.length > 1 && Array.isArray(a.need_lines) && a.need_lines.includes(index + 1);
      const row = aiEl('div', needed ? 'cp-ai-cmd-row cp-ai-cmd-row--need' : 'cp-ai-cmd-row');
      if (a.commands.length > 1) row.append(aiEl('span', 'cp-ai-cmd-number', `${index + 1}行目`));
      row.append(aiEl('pre', 'cp-ai-cmd-text', view.command));
      if (line !== null) row.append(...labelNodes(line, a, tab));
      if (needed) row.append(aiEl('span', 'cp-ai-cmd-need', '← 承認が要るのはこの行'));
      nodes.push(row);
      if (view.differs) {
        nodes.push(aiEl('p', 'cp-ai-send-differs', '送信する文字列（コマンドと違います。印の付いた所が、変わった所・消えた所です）：'));
        nodes.push(segmentsNode(view));
      }
      nodes.push(detailsBox(view, line));
    });
    return nodes;
  };

  const askBody = (a, tab) => {
    const nodes = [aiEl('h3', '', a.title)];
    if (a.kind === 'approval') {
      // 承認が要る理由を一番上に（決定者 2026-12-09：一番下まで読まないと分からなかった）
      const need = aiEl('div', 'cp-ai-need');
      need.append(aiEl('p', 'cp-ai-need-title', '承認が必要な理由：'));
      for (const text of a.need_reasons) need.append(aiEl('p', 'cp-ai-need-line', `- ${text}`));
      nodes.push(need);
      // 機器名・ホスト名・承認モードと単位は、短く1行ずつ（ADR-0015 決定5：ホスト名は未登録でも出す）
      nodes.push(askRow('機器：', `${a.device}（ホスト名：${a.hostname || '未登録'}）`));
      nodes.push(askRow('承認モード：', `${a.stage_label}（${a.unit}）`));   // 計画ごとのときの「現在はステップごとに承認」は、次の「注記」の行に出る
      if (a.unit_note) nodes.push(askRow('注記：', a.unit_note));
      nodes.push(...approvalCommands(a, tab));
      if (a.reply_to !== null) {
        nodes.push(aiEl('p', '', '機器の確認プロンプト（画面の最終行）：'));
        nodes.push(aiEl('pre', '', a.reply_to));
        nodes.push(aiEl('p', '', '送信する応答（空欄は Enter のみ）：'));
        nodes.push(aiEl('pre', '', a.reply));
      }
      if (a.heavy_read) nodes.push(aiEl('p', '', '高負荷フラグ：参照系ですが、機器や回線に負荷がかかるおそれがあります'));
      if (a.must_off.length > 0) nodes.push(aiEl('p', 'cp-ai-must-off', `承認必須を無効にしている項目：${a.must_off.join('・')}`));
      if (a.ai_shell_note) nodes.push(aiEl('p', 'cp-ai-must-off cp-ai-shell-note', `AI 用シェル：${a.ai_shell_note}`));
      if (a.hop) {   // ほかの機器への乗り込み（REQ-65）：乗り込み元・行き先の機器の名前と、行き先のフォルダ。足したユーザーは「AI の案」と並べて見せる
        nodes.push(aiEl('p', 'cp-ai-hop-note', `乗り込み：${a.hop.source} → ${a.hop.dest}（行き先のフォルダ：${a.hop.dest_folder}）`));
        if (a.hop.host_replaced) nodes.push(aiEl('p', 'cp-ai-hop-note', `行き先の名前を、機器一覧に登録したアドレスに置き換えました：${a.hop.host_replaced}`));   // 名前だけで当たった行き先（REQ-88）
        nodes.push(aiEl('p', '', a.hop.host_replaced ? 'AI の案（アドレスに置き換える前）：' : (a.hop.user_added ? 'AI の案（ユーザーを足す前）：' : 'AI の案：')));
        nodes.push(aiEl('pre', '', a.hop.ai_proposal));
        if (a.hop.route_order) {   // 道の選び方（REQ-67）：選ぶ順・登録の経路の中身・ホストキーを確認できないこと
          nodes.push(aiEl('p', 'cp-ai-hop-note', a.hop.route_order));
          nodes.push(aiEl('p', 'cp-ai-hop-note', `登録の経路：${a.hop.route_a}`));
          if (a.hop.hostkey_note) nodes.push(aiEl('p', 'cp-ai-must-off cp-ai-hop-note', a.hop.hostkey_note));   // 人が「今の機器から乗り込む」を選んだときは、選ぶ順の文に含まれるので空（REQ-79）
        }
        if (a.hop.added.length > 0) nodes.push(aiEl('p', 'cp-ai-hop-note', `CommandPilot が足したもの：${a.hop.added.join('・')}`));
        if (a.hop.skipped.length > 0) nodes.push(aiEl('p', 'cp-ai-hop-note', `付けなかった項目：${a.hop.skipped.join('・')}`));
      }
      if (a.standing_offer) nodes.push(...standingPicker(a));
    } else if (a.kind === 'send_unknown') {
      nodes.push(askRow('機器名：', a.device), askRow('コマンド：', a.command), askRow('状況：', a.scene));
      if (a.after_sent) nodes.push(aiEl('p', '', '送信後に接続が切断されました（コマンドは送信済みです）'));
      nodes.push(aiEl('p', '', a.note));
    } else if (a.kind === 'target_mismatch') {
      nodes.push(askRow('機器名：', a.device), askRow(a.registered_label || '機器一覧のホスト名：', a.registered_host));
      nodes.push(askRow('プロンプトのホスト名：', a.prompt_host || '（プロンプトから読めませんでした）'), askRow('画面の最後の行：', a.prompt_line));
      nodes.push(aiEl('p', '', a.note));
    } else if (a.kind === 'long_stall') {
      nodes.push(askRow('機器名：', a.device), askRow('コマンド：', a.command), aiEl('p', '', a.note));
    } else if (a.kind === 'limit') {
      nodes.push(aiEl('p', '', a.limit_text), aiEl('p', '', a.note));
      if (a.can_wait && a.max_wait_seconds) nodes.push(aiEl('p', '', `最大待機時間：${a.max_wait_seconds} 秒`));
    } else if (a.kind === 'continue') {
      nodes.push(aiEl('p', '', a.text), aiEl('p', '', `ここまでのラウンド数：${a.rounds}`));
    }
    return nodes;
  };

  // ---- AI の質問のカード（REQ-73。ADR-0038）
  // AI が作った選択肢つきの問い。複数の問いは1枚にまとめ、全部に答えるまで［答える］は押せない。問い・選択肢は textContent だけで入れる（HTML にしない）。
  // 選んだ状態の既定は無い（おすすめも、選ばれていない状態で出す）。「その他（自由に書く）」を選ぶと、文を書く欄を出す（文字数の上限は Python 側が最後に確かめる）。
  // 今の承認の窓と同じ守り：出てから 1 秒は全部のボタンと欄が使えない・人が実際に押した・打ったときだけ受ける（isTrusted）・自分では入力の位置を動かさない。
  // 欄が描き直されても、選んだもの・書いた文字・入力中の位置が消えないよう、カードの部品は問いに持たせて使い回す（ask.card）。
  const AI_OTHER_MAX = 500;

  const aiQuestionDone = (a, index) => {
    const pick = a.picks[index];
    if (pick === null || pick === undefined) return false;
    if (pick.other !== true) return true;
    const text = a.others[index].trim();
    return text !== '' && text.length <= AI_OTHER_MAX;
  };

  const aiQuestionRefresh = a => {
    const locked = a.stale === true || a.sending === true || aiDelayLeft(a) > 0;
    for (const part of a.parts) {
      part.choiceButtons.forEach((button, i) => {
        button.disabled = locked;
        const on = a.picks[part.index] !== null && a.picks[part.index].other !== true && a.picks[part.index].choice === i + 1;
        button.setAttribute('aria-pressed', on ? 'true' : 'false');
        button.classList.toggle('cp-ai-choice--on', on);
      });
      const otherOn = a.picks[part.index] !== null && a.picks[part.index].other === true;
      part.otherButton.disabled = locked;
      part.otherButton.setAttribute('aria-pressed', otherOn ? 'true' : 'false');
      part.otherButton.classList.toggle('cp-ai-choice--on', otherOn);
      part.otherInput.hidden = !otherOn;
      part.otherInput.disabled = locked;
    }
    let complete = true;
    for (let i = 0; i < a.questions.length; i += 1) if (!aiQuestionDone(a, i)) complete = false;
    a.submit.disabled = locked || !complete;
  };

  const aiQuestionAnswerValue = a => a.questions.map((_question, index) => {
    const pick = a.picks[index];
    return pick.other === true ? { other: a.others[index].trim() } : { choice: pick.choice };
  });

  const aiQuestionCard = (tab, a) => {
    if (a.card !== undefined) return a.card;
    a.picks = a.questions.map(() => null);
    a.others = a.questions.map(() => '');
    a.parts = [];
    const card = aiEl('div', 'cp-ai-ask--question cp-ai-ask--ai-question');
    card.append(aiEl('h3', '', a.title));
    card.append(aiEl('p', 'cp-ai-ask-delay', a.app === true ? '操作についての質問です' : a.phase === 'before' ? `調べる前の質問です（${a.number}回目）` : `調べている途中の質問です（${a.number}回目）`));
    a.questions.forEach((question, index) => {
      const block = aiEl('div', 'cp-ai-q');
      block.append(aiEl('p', 'cp-ai-q-text', a.questions.length > 1 ? `問い${index + 1}：${question.text}` : question.text));
      const list = aiEl('div', 'cp-ai-choices');
      const choiceButtons = question.choices.map((label, i) => {
        const mark = question.recommended === i + 1 ? a.recommended_mark : '';
        const button = aiEl('button', 'pilot-button pilot-button--secondary cp-ai-choice', `${label}${mark}`);
        button.type = 'button';
        button.setAttribute('aria-pressed', 'false');
        button.addEventListener('click', event => {
          if (event.isTrusted !== true) return;
          if (a.stale === true || a.sending === true || aiDelayLeft(a) > 0) return;
          a.picks[index] = { choice: i + 1 };
          aiQuestionRefresh(a);
        });
        // ダブルクリックで、その選択肢を選んで答える（決定者 2026-12-08）。ほかの問いにまだ答えていないときは、選ぶだけ。守りは［答える］と同じ（人が実際に押した・出てから 1 秒・送っている途中は受けない）
        button.addEventListener('dblclick', event => {
          if (event.isTrusted !== true) return;
          if (a.stale === true || a.sending === true || aiDelayLeft(a) > 0) return;
          a.picks[index] = { choice: i + 1 };
          aiQuestionRefresh(a);
          if (!a.submit.disabled) answerAi(tab, a, aiQuestionAnswerValue(a));
        });
        list.append(button);
        return button;
      });
      const otherButton = aiEl('button', 'pilot-button pilot-button--secondary cp-ai-choice', a.other_label);
      otherButton.type = 'button';
      otherButton.setAttribute('aria-pressed', 'false');
      otherButton.addEventListener('click', event => {
        if (event.isTrusted !== true) return;
        if (a.stale === true || a.sending === true || aiDelayLeft(a) > 0) return;
        a.picks[index] = { other: true };
        aiQuestionRefresh(a);
      });
      list.append(otherButton);
      const otherInput = aiEl('input', 'pilot-input cp-ai-other');
      otherInput.type = 'text';
      otherInput.maxLength = AI_OTHER_MAX;
      otherInput.hidden = true;
      otherInput.setAttribute('aria-label', `問い${index + 1}の答え（自由に書く）`);
      otherInput.addEventListener('input', event => {
        if (event.isTrusted !== true) {
          otherInput.value = a.others[index];   // 人が打った文字ではない：受けない
          return;
        }
        a.others[index] = otherInput.value;
        aiQuestionRefresh(a);
      });
      block.append(list, otherInput);
      card.append(block);
      a.parts.push({ index, choiceButtons, otherButton, otherInput });
    });
    const submit = aiEl('button', 'pilot-button', '答える');
    submit.type = 'button';
    submit.addEventListener('click', event => {
      if (event.isTrusted !== true) return;
      if (a.submit.disabled) return;
      answerAi(tab, a, aiQuestionAnswerValue(a));
    });
    a.submit = submit;
    const row = aiEl('div', 'cp-ai-buttons');
    row.append(submit);
    card.append(row);
    a.note = aiEl('p', 'cp-ai-ask-delay', '');
    a.note.hidden = true;
    card.append(a.note);
    a.card = card;
    return card;
  };

  // ---- 機器の一覧を渡して一括登録するときの3つのカード（REQ-97。承認とは別の種類の問い register_send・register_table・undo_confirm）
  // register_send：LLM に送る文と送り先の確認（［送る］のときだけ、見せた内容の照合値 binding を答えに付ける）。register_table：読んだ表の確認（登録する行のチェック・直してもらう・機種の選び方）。
  // undo_confirm：登録を元に戻す確認。どれも connect_pick と同じ守り：出てから 1 秒は押せない・人が実際に押した（動かした）ときだけ受ける（isTrusted）・自分では入力の位置を動かさない
  // （入力の位置を動かす呼び出しも、自動で入る印も使わない）・文字は textContent だけ（機器名・列の名前・LLM の文も HTML にしない）・カードは問いに持たせて使い回す（描き直しても選んだ・書いたものが消えない）・
  // 答えは answerAi 経由（古い問い・答え済みの問いには答えない）。押すまで、何も登録しない・何も送らない。
  const AI_REGISTER_KINDS = ['register_send', 'register_table', 'undo_confirm', 'edit_table'];   // REQ-98：edit_table（機器一覧の編集の確かめの表）も同じ守りで出す
  const REGISTER_REVISE_MAX = 500;   // 「直してもらう」の文の長さ（Python も同じ上限で確かめる）
  const REGISTER_PLATFORM_CHOICES = [['', '選ばない'], ['linux', 'Linux'], ['cisco-ios', 'Cisco IOS']];

  const registerLocked = a => a.stale === true || a.sending === true || aiDelayLeft(a) > 0;
  const registerText = value => (value === undefined || value === null ? '' : String(value));
  const registerItemText = item => (typeof item === 'string' ? item : item !== null && typeof item === 'object' ? registerText(item.name !== undefined ? item.name : item.text !== undefined ? item.text : item.path) : registerText(item));
  const registerList = value => (Array.isArray(value) ? value : []);
  const registerCount = value => (Array.isArray(value) ? value.length : Number.isFinite(Number(value)) ? Math.max(0, Number(value)) : 0);

  // 木の1行：「東京/本社」の形の文字列は、深さ（/ の数）で字下げして、最後の部分だけを出す。{ name か path, depth } の形も受ける
  const registerFolderLine = item => {
    let path = '';
    let depth = null;
    if (item !== null && typeof item === 'object') {
      path = registerText(item.path !== undefined ? item.path : item.name);
      if (Number.isInteger(item.depth) && item.depth >= 0) depth = item.depth;
    } else {
      path = registerText(item);
    }
    const parts = path.split('/');
    const level = depth === null ? parts.length - 1 : depth;
    const label = item !== null && typeof item === 'object' && item.name !== undefined && depth !== null ? registerText(item.name) : parts[parts.length - 1];
    return aiEl('p', 'cp-ai-register-line cp-ai-register-folder', `${'　'.repeat(Math.min(level, 8))}${label}`);
  };

  const registerButton = (label, secondary, onPress) => {
    const button = aiEl('button', secondary ? 'pilot-button pilot-button--secondary' : 'pilot-button', label);
    button.type = 'button';
    button.addEventListener('click', event => {
      if (event.isTrusted !== true || button.disabled) return;   // 人が実際に押したときだけ
      onPress();
    });
    return button;
  };

  const registerSection = (title, nodes) => {
    const box = aiEl('div', 'cp-ai-register-section');
    box.append(aiEl('p', 'cp-ai-register-title', title), ...nodes);
    return box;
  };

  const registerFinish = (a, card, buttons) => {
    const row = aiEl('div', 'cp-ai-buttons');
    row.append(...buttons);
    card.append(row);
    a.note_delay = aiEl('p', 'cp-ai-ask-delay', '');
    a.note_delay.hidden = true;
    card.append(a.note_delay);
    a.card = card;
    return card;
  };

  // 送る画像1枚（REQ-102）：data:image/ で始まる URL のときだけ img で出す（それ以外は、画像を出さない）。名前・大きさ・注意の文は textContent だけ。HTML にしない
  const REGISTER_IMAGE_PREFIX = 'data:image/';
  const registerImageNode = (image, note) => {
    if (image === null || typeof image !== 'object') return null;
    const box = aiEl('div', 'cp-ai-register-image-box');
    const url = typeof image.data_url === 'string' ? image.data_url : '';
    if (url.startsWith(REGISTER_IMAGE_PREFIX)) {
      const picture = document.createElement('img');
      picture.className = 'cp-ai-register-image';
      picture.alt = registerText(image.name);
      picture.src = url;
      box.append(picture);
    }
    box.append(aiEl('p', 'cp-ai-register-fact', `${registerText(image.name)}・幅 ${registerText(image.width)} × 高さ ${registerText(image.height)} px・${registerText(image.bytes)} バイト・SHA-256 ${registerText(image.sha256)}`));
    if (registerText(image.warning) !== '') box.append(aiEl('p', 'cp-ai-register-fact cp-ai-register-warning', registerText(image.warning)));
    if (registerText(note) !== '') box.append(aiEl('p', 'cp-ai-register-fact cp-ai-register-warning', registerText(note)));
    return box;
  };

  // 送る列のチェック（REQ-102。表のとき）：チェックを変えると、外す列の並び {action: columns, excluded: [[シート, 列], ...]} を答えとして送り、本体が作り直したカードを待つ
  // （このカードの［送る］は、選び直した後の新しいカードでだけ押せる）。人が実際に動かしたときだけ受ける・出てから 1 秒は動かせない・文字は textContent だけ
  const registerColumnKeys = a => {
    const keys = [];
    for (const sheet of registerList(a.columns)) {
      for (const column of registerList(sheet.columns)) keys.push({ sheet: sheet.sheet, column: column.column, selected: column.selected !== false });
    }
    return keys;
  };

  const registerSendUsable = a => registerText(a.reason) === '' && typeof a.binding === 'string' && a.binding !== '';

  const registerSendRefresh = a => {
    const locked = registerLocked(a);
    a.sendButton.disabled = locked || !registerSendUsable(a);
    a.cancelButton.disabled = locked;
    for (const box of a.columnBoxes || []) box.disabled = locked;
  };

  const registerColumnsNode = (tab, a) => {
    const sheets = registerList(a.columns);
    a.columnBoxes = [];
    if (sheets.length === 0) return null;
    const section = aiEl('div', 'cp-ai-register-section');
    section.append(aiEl('p', 'cp-ai-register-title', registerText(a.columns_title)));
    const keys = registerColumnKeys(a);
    for (const sheet of sheets) {
      const table = aiEl('table', 'pilot-table cp-ai-register-table cp-ai-register-columns');
      const head = aiEl('tr', '');
      for (const title of ['送る', '列', '見出し', '値の例', '注意']) head.append(aiEl('th', '', title));
      const thead = aiEl('thead', '');
      thead.append(head);
      table.append(thead);
      const body = aiEl('tbody', '');
      for (const column of registerList(sheet.columns)) {
        const line = aiEl('tr', registerText(column.warning) !== '' ? 'cp-ai-register-row cp-ai-register-row--flagged' : 'cp-ai-register-row');
        const mark = aiEl('td', '');
        const box = document.createElement('input');
        box.type = 'checkbox';
        box.checked = column.selected !== false;
        box.setAttribute('aria-label', `シート ${registerText(sheet.sheet)} の列 ${registerText(column.column)} を送る`);
        const initial = box.checked;
        box.addEventListener('change', async event => {
          if (event.isTrusted !== true || registerLocked(a)) {
            box.checked = initial;   // 人が実際に動かしたのではない・まだ押せない：受けない
            return;
          }
          const excluded = [];
          for (const key of keys) {
            const on = key.sheet === sheet.sheet && key.column === column.column ? box.checked : key.selected;
            if (!on) excluded.push([key.sheet, key.column]);
          }
          await answerAi(tab, a, { action: registerText(a.columns_action) || 'columns', excluded });
          if (tab.ai.ask === a) box.checked = initial;   // 受け付けられなかった：問いは残っている。表示を戻す
        });
        a.columnBoxes.push(box);
        mark.append(box);
        line.append(mark);
        for (const text of [column.column, column.header, column.example, column.warning]) line.append(aiEl('td', '', registerText(text)));
        body.append(line);
      }
      table.append(body);
      const wrap = aiEl('div', 'pilot-table-wrap');
      wrap.append(aiEl('p', 'cp-ai-register-fact', `シート ${registerText(sheet.sheet)}${registerText(sheet.name) !== '' ? `「${registerText(sheet.name)}」` : ''}`), table);
      section.append(wrap);
    }
    return section;
  };

  const registerSendCard = (tab, a) => {
    const card = aiEl('div', 'cp-ai-ask--question cp-ai-ask--register');
    card.append(aiEl('h3', '', a.title), aiEl('p', '', registerText(a.note)));
    card.append(askRow('一覧：', registerText(a.list_name)), askRow('LLM プロファイル：', registerText(a.profile)), askRow('モデル：', registerText(a.model)), askRow('送り先：', registerText(a.destination)));
    const columnsNode = registerColumnsNode(tab, a);
    if (columnsNode !== null) card.append(columnsNode);
    const imageNode = registerImageNode(a.image === undefined ? null : a.image, '');
    if (imageNode !== null) card.append(imageNode);
    if (registerText(a.reason) !== '') card.append(aiEl('p', 'cp-ai-register-fact cp-ai-register-warning', registerText(a.reason)));
    card.append(aiEl('p', 'cp-ai-register-title', 'LLM に送る文（この文だけを送ります）'), aiEl('pre', 'cp-ai-register-text', registerText(a.text)));
    // REQ-101：一覧は伏せずにそのまま送る（捨てた列・伏せた行は無い）。パスワード・ユーザー名などらしい語があれば、注意の1行（textContent だけで入れる。送る文は変えない）
    if (registerText(a.warning) !== '') card.append(aiEl('p', 'cp-ai-register-fact cp-ai-register-warning', registerText(a.warning)));
    const omitted = registerCount(a.omitted_rows);
    if (omitted > 0) card.append(aiEl('p', 'cp-ai-register-fact', `省略した行：${omitted} 行`));
    if (registerText(a.send_note) !== '') card.append(aiEl('p', 'cp-ai-register-fact', registerText(a.send_note)));
    a.sendButton = registerButton(registerText(a.send_label), false, () => answerAi(tab, a, a.send_value));
    a.cancelButton = registerButton(registerText(a.cancel_label), true, () => answerAi(tab, a, a.cancel_value));
    a.refreshCard = () => registerSendRefresh(a);
    return registerFinish(a, card, [a.sendButton, a.cancelButton]);
  };

  const registerUndoRefresh = a => {
    const locked = registerLocked(a);
    a.undoButton.disabled = locked;
    a.cancelButton.disabled = locked;
  };

  const registerUndoCard = (tab, a) => {
    const card = aiEl('div', 'cp-ai-ask--question cp-ai-ask--register');
    card.append(aiEl('h3', '', a.title), aiEl('p', '', registerText(a.note)));
    const devices = registerList(a.devices);
    const folders = registerList(a.folders);
    const keep = registerList(a.keep);
    const changes = registerList(a.lines);   // REQ-98：戻す変更の行（例：「sw1 のホスト 192.0.2.21 → 192.0.2.11」）
    if (changes.length > 0) card.append(registerSection(`元に戻す変更（${changes.length} 件）`, changes.map(item => aiEl('p', 'cp-ai-register-line', registerItemText(item)))));
    if (devices.length > 0) card.append(registerSection(`元に戻す機器（${devices.length} 台）`, devices.map(item => aiEl('p', 'cp-ai-register-line', registerItemText(item)))));
    if (folders.length > 0) card.append(registerSection(`消すフォルダ（${folders.length} 個）`, folders.map(item => aiEl('p', 'cp-ai-register-line', registerItemText(item)))));
    if (keep.length > 0) card.append(registerSection('そのまま残すもの', keep.map(item => aiEl('p', 'cp-ai-register-line', registerItemText(item)))));
    if (registerText(a.note_session) !== '') card.append(aiEl('p', 'cp-ai-register-fact', registerText(a.note_session)));
    a.undoButton = registerButton(registerText(a.undo_label), false, () => answerAi(tab, a, a.undo_value));
    a.cancelButton = registerButton(registerText(a.cancel_label), true, () => answerAi(tab, a, a.cancel_value));
    a.refreshCard = () => registerUndoRefresh(a);
    return registerFinish(a, card, [a.undoButton, a.cancelButton]);
  };

  const registerTableRefresh = a => {
    const locked = registerLocked(a);
    const count = a.checked.filter(Boolean).length;
    a.boxes.forEach((box, index) => {
      box.checked = a.checked[index];
      box.disabled = locked;
    });
    for (const select of a.selects) select.disabled = locked;
    a.registerButton.disabled = locked || count === 0;
    a.registerButton.textContent = registerText(a.register_label).replace('{n}', String(count));
    const left = Number(a.revisions_left) > 0 ? Math.floor(Number(a.revisions_left)) : 0;
    a.reviseInput.disabled = a.stale === true || a.sending === true || left === 0;
    a.reviseButton.disabled = locked || left === 0 || a.reviseText.trim() === '';
    a.cancelButton.disabled = locked;
  };

  const registerTableCard = (tab, a) => {
    const rows = registerList(a.rows);
    a.checked = rows.map(row => row.checked === true && row.flagged !== true);   // 初めは、Python が選んだとおり。注意の印の付いた行は、人が選ぶまで外しておく
    a.boxes = [];
    a.selects = [];
    a.reviseText = '';
    const card = aiEl('div', 'cp-ai-ask--question cp-ai-ask--register cp-ai-ask--register-table');
    card.append(aiEl('h3', '', registerText(a.title)));
    if (registerText(a.note) !== '') card.append(aiEl('p', '', registerText(a.note)));
    const table = aiEl('table', 'pilot-table cp-ai-register-table');
    const head = aiEl('tr', '');
    for (const title of ['', '機器名', 'ホスト', '接続方式', 'ポート', '機種', 'フォルダ', '認証情報', '注意']) head.append(aiEl('th', '', title));
    const thead = aiEl('thead', '');
    thead.append(head);
    table.append(thead);
    const body = aiEl('tbody', '');
    rows.forEach((row, index) => {
      const line = aiEl('tr', row.flagged === true ? 'cp-ai-register-row cp-ai-register-row--flagged' : 'cp-ai-register-row');
      const mark = aiEl('td', '');
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.setAttribute('aria-label', `${registerText(row.name)} を登録する`);
      box.addEventListener('change', event => {
        if (event.isTrusted !== true || registerLocked(a)) {
          box.checked = a.checked[index];   // 人が実際に動かしたのではない・まだ押せない：受けない
          return;
        }
        a.checked[index] = box.checked;
        registerTableRefresh(a);
      });
      a.boxes.push(box);
      mark.append(box);
      line.append(mark);
      for (const text of [row.name, row.host, row.kind, row.port, row.platform_label !== undefined ? row.platform_label : row.platform, row.folder, row.credential, row.flagged === true ? row.flag_text : '']) {
        line.append(aiEl('td', '', registerText(text)));
      }
      body.append(line);
    });
    table.append(body);
    const wrap = aiEl('div', 'pilot-table-wrap');
    wrap.append(table);
    // 画像から読んだ行のとき（REQ-102）：名前・ホストを見比べられるように、送った画像と注意を表のそばに出す
    const imageNode = registerImageNode(a.image === undefined ? null : a.image, a.image_note);
    if (imageNode !== null) card.append(imageNode);
    if (rows.length > 0) card.append(wrap);
    else card.append(aiEl('p', 'cp-ai-register-fact cp-ai-register-empty', '登録できる機器は、まだありません'));   // 空の表（見出しとスクロールバーだけ）は出さない（画面で試して見つけた）
    const newFolders = registerList(a.new_folders);
    if (newFolders.length > 0) card.append(registerSection(`作るフォルダ（${newFolders.length} 個）`, newFolders.map(registerFolderLine)));
    // REQ-106：入れるフォルダを選ぶ欄（今あるフォルダ・新しいフォルダの名前）。選んだ値は画面の中だけで、LLM には送らない
    const folderChoices = registerList(a.folder_choices).map(registerText).filter(text => text !== '');
    const folderPicker = (label, chosen, send) => {
      const holder = aiEl('span', 'cp-ai-register-folder-pick');
      const select = aiEl('select', 'pilot-input cp-ai-register-folder-select');
      select.setAttribute('aria-label', label);
      const NEW = '\u0000new';
      const addOption = (value, text) => {
        const option = document.createElement('option');
        option.value = value;
        option.textContent = text;
        select.append(option);
      };
      addOption('', '選ばない');
      for (const path of folderChoices) addOption(path, path);
      addOption(NEW, registerText(a.new_folder_label) || '（新しいフォルダの名前を書く）');
      const initial = folderChoices.includes(chosen) ? chosen : '';
      select.value = initial;
      const input = aiEl('input', 'pilot-input cp-ai-register-folder-new');
      input.type = 'text';
      input.placeholder = registerText(a.new_folder_placeholder);
      input.setAttribute('aria-label', `${label}（新しいフォルダの名前）`);
      input.hidden = true;
      const ok = aiEl('button', 'pilot-button pilot-button--secondary cp-ai-register-folder-ok', '入れる');
      ok.type = 'button';
      ok.hidden = true;
      select.addEventListener('change', async event => {
        if (event.isTrusted !== true || registerLocked(a)) {
          select.value = initial;   // 人が実際に動かしたのではない・まだ押せない：受けない
          return;
        }
        if (select.value === NEW) {   // 新しいフォルダ：名前を書いて［入れる］で送る
          input.hidden = false;
          ok.hidden = false;
          return;
        }
        input.hidden = true;
        ok.hidden = true;
        const picked = select.value;
        if (picked !== '' && !folderChoices.includes(picked)) {
          select.value = initial;
          return;
        }
        const accepted = await send(picked);
        if (!accepted && tab.ai.ask === a) select.value = initial;
      });
      ok.addEventListener('click', async event => {
        if (event.isTrusted !== true || registerLocked(a)) return;
        const typed = input.value.trim();
        if (typed === '') return;
        await send(typed);
      });
      a.selects.push(select);
      holder.append(select, input, ok);
      return holder;
    };
    const notImported = registerList(a.not_imported);
    if (notImported.length > 0) {
      const lines = notImported.map(item => {
        const line = aiEl('div', 'cp-ai-register-line');
        line.append(aiEl('span', '', `行 ${registerText(item.row)}：${registerText(item.name)}（${registerText(item.reason)}）`));
        // 選ぶ欄には「機種」「フォルダ」の名前を付けて、行の文の下に並べる（画面で試して見つけた：名前の無い「選ばない」が2つ並び、どちらが何か分からなかった）
        const picks = aiEl('div', 'cp-ai-register-picks');
        const labeled = (name, control) => {
          const field = aiEl('label', 'cp-ai-register-pick');
          field.append(aiEl('span', 'cp-ai-register-pick-name', name), control);
          picks.append(field);
        };
        if (item.pickable === true) {   // 機種が分からない行だけ：人が選ぶと、その行を入れた表を出し直してもらう（選ぶまで、その行は登録しない）
          const select = aiEl('select', 'pilot-input cp-ai-register-platform');
          select.setAttribute('aria-label', `行 ${registerText(item.row)} の機種`);
          for (const [value, label] of REGISTER_PLATFORM_CHOICES) {
            const option = document.createElement('option');
            option.value = value;
            option.textContent = label;
            select.append(option);
          }
          const chosen = REGISTER_PLATFORM_CHOICES.some(([value]) => value === item.chosen) ? item.chosen : '';
          select.value = chosen;
          select.addEventListener('change', async event => {
            if (event.isTrusted !== true || registerLocked(a)) {
              select.value = chosen;   // 人が実際に動かしたのではない・まだ押せない：受けない
              return;
            }
            const picked = select.value;
            if (!REGISTER_PLATFORM_CHOICES.some(([value]) => value === picked)) {
              select.value = chosen;
              return;
            }
            await answerAi(tab, a, { action: 'platform', row: item.row, platform: picked });
            if (tab.ai.ask === a) select.value = chosen;   // 受け付けられなかった：問いは残っている。選び直しの表示を戻す
          });
          a.selects.push(select);
          labeled('機種', select);
        }
        if (item.needs_folder === true) {   // REQ-106：フォルダが決まらない行：人が選ぶと、その行を入れた表を出し直してもらう（選ぶまで、その行は登録しない）
          labeled('フォルダ', folderPicker(`行 ${registerText(item.row)} のフォルダ`, registerText(item.chosen_folder), async folder => {
            if (folder === '' && registerText(item.chosen_folder) === '') return false;   // 選んでいない行の「選ばない」は何も送らない
            await answerAi(tab, a, { action: 'folder', row: item.row, folder });
            return tab.ai.ask !== a;
          }));
        }
        if (picks.children.length > 0) line.append(picks);
        return line;
      });
      // REQ-106：フォルダが決まらない行が1つ以上あるときだけ、「まとめてフォルダを入れる」欄を出す（行ごとに選んだ行は、Python が数えない）
      const bulkFolder = a.bulk_folder !== null && typeof a.bulk_folder === 'object' ? a.bulk_folder : null;
      if (bulkFolder !== null && registerCount(bulkFolder.count) > 0) {
        const line = aiEl('div', 'cp-ai-register-line cp-ai-register-bulk');
        line.append(aiEl('span', '', registerText(bulkFolder.label)));
        line.append(folderPicker('フォルダが決まらない行に、まとめて入れるフォルダ', '', async folder => {
          if (folder === '') return false;   // 「選ばない」は何も送らない
          await answerAi(tab, a, { action: 'folder_all', folder });
          return tab.ai.ask !== a;
        }));
        lines.unshift(line);
      }
      // REQ-103：機種が空の行が1つ以上あるときだけ、行の一覧の上に「まとめて同じ機種を入れる」欄を出す。行ごとに選んだ行・扱えない機種の行は、Python が数えない
      const bulk = a.bulk_platform !== null && typeof a.bulk_platform === 'object' ? a.bulk_platform : null;
      if (bulk !== null && registerCount(bulk.count) > 0) {
        const line = aiEl('div', 'cp-ai-register-line cp-ai-register-bulk');
        line.append(aiEl('span', '', registerText(bulk.label)));
        const select = aiEl('select', 'pilot-input cp-ai-register-platform cp-ai-register-platform-all');
        select.setAttribute('aria-label', '機種が空の行に、まとめて入れる機種');
        for (const [value, label] of REGISTER_PLATFORM_CHOICES) {
          const option = document.createElement('option');
          option.value = value;
          option.textContent = label;
          select.append(option);
        }
        select.value = '';
        select.addEventListener('change', async event => {
          if (event.isTrusted !== true || registerLocked(a)) {
            select.value = '';   // 人が実際に動かしたのではない・まだ押せない：受けない
            return;
          }
          const picked = select.value;
          if (picked === '' || !REGISTER_PLATFORM_CHOICES.some(([value]) => value === picked)) {
            select.value = '';   // 「選ばない」は何も送らない
            return;
          }
          await answerAi(tab, a, { action: 'platform_all', platform: picked });
          if (tab.ai.ask === a) select.value = '';   // 受け付けられなかった：問いは残っている。表示を戻す
        });
        a.selects.push(select);
        line.append(select);
        lines.unshift(line);
      }
      // 人が機種・フォルダを選んで表に入った行は、選び直せるようにここに残すが、「登録しない行」の数には入れない（画面で試して見つけた：全部選んでも「登録しない行（3 行）」と出ていた）
      const pickedCount = notImported.filter(item => item.picked === true).length;
      // 機種・フォルダを選べば登録できる行は「登録しない行」と呼ばない（画面で試して見つけた：選べば登録できる1行が「登録しない行」の下にあった）
      const waitingCount = notImported.filter(item => item.picked !== true && (item.pickable === true || item.needs_folder === true)).length;
      const skippedCount = notImported.length - pickedCount - waitingCount;
      const heading = [
        waitingCount > 0 ? `選ぶと登録できる行（${waitingCount} 行）` : '',
        pickedCount > 0 ? `選んで表に入れた行（${pickedCount} 行）` : '',
        skippedCount > 0 ? `登録しない行（${skippedCount} 行）` : '',
      ].filter(text => text !== '').join('・');
      card.append(registerSection(heading, lines));
    }
    const existing = registerList(a.existing);
    if (existing.length > 0) {
      card.append(registerSection(`すでにある機器（${existing.length} 台。登録しません）`, existing.map(item => {
        const parts = [`${registerText(item.name)}（${registerText(item.folder)}）`];
        if (registerText(item.requested_folder) !== '' && item.requested_folder !== item.folder) parts.push(`一覧のフォルダ：${registerText(item.requested_folder)}`);
        const differing = registerList(item.differing).map(registerItemText);
        if (differing.length > 0) parts.push(`違う項目：${differing.join('・')}`);
        if (item.moved === true) parts.push('フォルダが違います');
        return aiEl('p', 'cp-ai-register-line', parts.join('　'));
      })));
    }
    const missing = registerList(a.missing_credentials);
    if (missing.length > 0) {
      card.append(registerSection(`CommandPilot に無い認証情報（${missing.length}。登録は止めません）`,
        missing.map(item => aiEl('p', 'cp-ai-register-line', `${registerText(item.message)}（使う機器：${registerList(item.devices).map(registerItemText).join('・')}）`))));
    }
    const secrets = registerList(a.secret_columns);
    if (secrets.length > 0) card.append(aiEl('p', 'cp-ai-register-fact', `読まなかった列（パスワードなどの秘密）：${secrets.map(registerItemText).join('・')}`));
    const omitted = registerCount(a.omitted_rows);
    if (omitted > 0) card.append(aiEl('p', 'cp-ai-register-fact', `省略した行：${omitted} 行`));
    // 直してもらう：文で頼む（500文字まで。3回まで）。空では押せない
    const left = Number(a.revisions_left) > 0 ? Math.floor(Number(a.revisions_left)) : 0;
    const revise = aiEl('div', 'cp-ai-register-revise');
    const input = aiEl('textarea', 'pilot-input cp-ai-register-revise-text');
    input.rows = 2;
    input.maxLength = REGISTER_REVISE_MAX;
    input.spellcheck = false;
    input.setAttribute('placeholder', registerText(a.revise_placeholder));
    input.setAttribute('aria-label', '直してほしいこと');
    input.addEventListener('input', event => {
      if (event.isTrusted !== true) {
        input.value = a.reviseText;   // 人が打った文字ではない：受けない
        return;
      }
      a.reviseText = input.value.slice(0, REGISTER_REVISE_MAX);
      if (input.value !== a.reviseText) input.value = a.reviseText;
      registerTableRefresh(a);
    });
    revise.append(input);
    revise.append(aiEl('p', 'cp-ai-ask-delay cp-ai-register-left', left === 0 ? '直せるのは3回までです' : `あと ${left} 回、直してもらえます`));
    card.append(revise);
    if (registerText(a.undo_note) !== '') card.append(aiEl('p', 'cp-ai-register-fact', registerText(a.undo_note)));
    a.registerButton = registerButton('', false, () => {
      const chosen = [];
      a.checked.forEach((on, index) => {
        if (on) chosen.push(rows[index].index);
      });
      if (chosen.length === 0) return;
      answerAi(tab, a, { action: 'register', rows: chosen });
    });
    a.reviseButton = registerButton(registerText(a.revise_label), true, () => {
      const text = a.reviseText.trim().slice(0, REGISTER_REVISE_MAX);
      if (text === '' || !(Number(a.revisions_left) > 0)) return;
      answerAi(tab, a, { action: 'revise', text });
    });
    a.reviseInput = input;
    a.cancelButton = registerButton(registerText(a.cancel_label), true, () => answerAi(tab, a, 'cancel'));
    a.refreshCard = () => registerTableRefresh(a);
    return registerFinish(a, card, [a.registerButton, a.reviseButton, a.cancelButton]);
  };

  // 機器一覧の編集の確かめの表（REQ-98。edit_table）：変わる所（今 → 新）・チェック（フォルダの候補は1つだけ）・移す先（親）の選び方・LLM の決まりが変わる印・［<何をするか>］・［やめる］。
  // 答えは cancel か { action: 'select'|'run', rows: [行の番号（0から）], dest: 番号か null }。チェック・移す先を変えるたびに select を送り、本体が計画と印を作り直したカードを出し直す。
  // 人が実際に押した・動かしたときだけ受ける（isTrusted）・出てから 1 秒は動かせない・文字は textContent だけ・カードは問いに持たせて使い回す。押すまで、何も書かない。
  const editRowLines = row => registerList(row.lines).map(item => {
    const before = registerText(item.before);
    const after = registerText(item.after);
    // 片方だけのとき（前が空：新しく付く値・後が空：変わらない値。例：フォルダの名前の変更の「中の機器 4 台」）は、矢印を出さない
    const text = before !== '' && after !== '' ? `${before} → ${after}` : (before !== '' ? before : after);
    return aiEl('p', 'cp-ai-edit-line', `${registerText(item.label)}：${text}`);
  });

  const editChosenRows = (a, rows) => {
    const chosen = [];
    a.checked.forEach((on, index) => {
      if (on) chosen.push(rows[index].index);
    });
    return chosen;
  };

  const editTableRefresh = a => {
    const locked = registerLocked(a);
    const count = a.checked.filter(Boolean).length;
    a.boxes.forEach((box, index) => {
      box.checked = a.checked[index];
      box.disabled = locked || a.selectable[index] !== true;
    });
    if (a.destSelect !== null) a.destSelect.disabled = locked;
    a.runButton.disabled = locked || count === 0 || registerText(a.problem) !== '';
    a.runButton.textContent = registerText(a.run_label);
    a.cancelButton.disabled = locked;
  };

  // 選び直しの送信が断られた（1 秒たっていない・古い問い・通信の失敗など）：チェックと移す先を、このカードが出たときの選択（本体が知っている選択）に戻す（決定者 2026-12-09）。
  // 戻さないと、本体が受けていない選択が表に残り、そのまま［実行］の答えに入る
  const editTableRestore = a => {
    a.checked = [...a.checkedAtOpen];
    a.dest = a.destAtOpen;
    if (a.destSelect !== null) a.destSelect.value = a.dest === null ? '' : String(a.dest);
    editTableRefresh(a);
  };

  const editTableCard = (tab, a) => {
    const rows = registerList(a.rows);
    a.checked = rows.map(row => row.checked === true && row.selectable !== false);
    a.checkedAtOpen = [...a.checked];   // カードが出たときの選択（断られたら、ここへ戻す）
    a.selectable = rows.map(row => row.selectable !== false);
    a.boxes = [];
    a.dest = Number.isInteger(a.dest_chosen) ? a.dest_chosen : null;
    a.destAtOpen = a.dest;
    a.destSelect = null;
    const card = aiEl('div', 'cp-ai-ask--question cp-ai-ask--register cp-ai-ask--edit-table');
    card.append(aiEl('h3', '', registerText(a.title)));
    if (registerText(a.note) !== '') card.append(aiEl('p', '', registerText(a.note)));
    if (a.whole_delete === true) card.append(aiEl('p', 'cp-ai-register-fact cp-ai-register-warning cp-ai-edit-whole', '中身ごと消えます'));
    for (const text of registerList(a.notes)) card.append(aiEl('p', 'cp-ai-register-fact', registerText(text)));
    const exclusive = a.exclusive === true;
    const dests = registerList(a.dests);
    const sendSelect = async () => {
      await answerAi(tab, a, { action: 'select', rows: editChosenRows(a, rows), dest: a.dest });
      if (tab.ai.ask === a) editTableRestore(a);   // 受け付けられなかった：問いは残っている。選択をカードが出たときに戻す
    };
    if (dests.length > 0) {
      const line = aiEl('div', 'cp-ai-register-line cp-ai-edit-dest');
      line.append(aiEl('span', '', `${registerText(a.dest_label)}：`));
      const select = aiEl('select', 'pilot-input cp-ai-edit-dest-select');
      select.setAttribute('aria-label', registerText(a.dest_label));
      const blank = document.createElement('option');
      blank.value = '';
      blank.textContent = '選んでください';
      select.append(blank);
      dests.forEach((label, index) => {
        const option = document.createElement('option');
        option.value = String(index);
        option.textContent = registerText(label);
        select.append(option);
      });
      select.value = a.dest === null ? '' : String(a.dest);
      select.addEventListener('change', event => {
        if (event.isTrusted !== true || registerLocked(a)) {
          select.value = a.dest === null ? '' : String(a.dest);   // 人が実際に動かしたのではない・まだ押せない：受けない
          return;
        }
        const picked = select.value === '' ? null : Number(select.value);
        if (picked !== null && !(Number.isInteger(picked) && picked >= 0 && picked < dests.length)) {
          select.value = a.dest === null ? '' : String(a.dest);
          return;
        }
        a.dest = picked;
        sendSelect();
      });
      a.destSelect = select;
      line.append(select);
      card.append(line);
    }
    const list = aiEl('div', 'cp-ai-edit-rows');
    rows.forEach((row, index) => {
      const item = aiEl('div', registerText(row.error) !== '' ? 'cp-ai-edit-row cp-ai-edit-row--error' : 'cp-ai-edit-row');
      const head = aiEl('label', 'cp-check cp-ai-edit-head');
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.setAttribute('aria-label', `${registerText(row.title)} を行う`);
      box.addEventListener('change', event => {
        if (event.isTrusted !== true || registerLocked(a) || a.selectable[index] !== true) {
          box.checked = a.checked[index];   // 人が実際に動かしたのではない・まだ押せない：受けない
          return;
        }
        if (exclusive) a.checked = a.checked.map((_on, other) => other === index && box.checked);
        else a.checked[index] = box.checked;
        editTableRefresh(a);
        sendSelect();
      });
      a.boxes.push(box);
      head.append(box, aiEl('span', 'cp-ai-edit-title', registerText(row.title)));
      item.append(head);
      item.append(...editRowLines(row));
      for (const text of registerList(row.details)) item.append(aiEl('p', 'cp-ai-register-line cp-ai-edit-detail', registerText(text)));
      if (registerText(row.note) !== '') item.append(aiEl('p', 'cp-ai-register-fact', registerText(row.note)));
      if (registerText(row.mark) !== '') item.append(aiEl('p', 'cp-ai-register-fact cp-ai-register-warning cp-ai-edit-mark', registerText(row.mark)));
      if (registerText(row.error) !== '') item.append(aiEl('p', 'cp-ai-register-fact cp-ai-register-warning cp-ai-edit-error', registerText(row.error)));
      list.append(item);
    });
    card.append(list);
    if (registerText(a.problem) !== '') card.append(aiEl('p', 'cp-ai-register-fact cp-ai-register-warning cp-ai-edit-problem', registerText(a.problem)));
    if (registerText(a.confirm_note) !== '') card.append(aiEl('p', 'cp-ai-register-fact cp-ai-register-warning', registerText(a.confirm_note)));
    if (registerText(a.undo_note) !== '') card.append(aiEl('p', 'cp-ai-register-fact', registerText(a.undo_note)));
    a.runButton = registerButton('', false, () => {
      const chosen = editChosenRows(a, rows);
      if (chosen.length === 0 || registerText(a.problem) !== '') return;
      answerAi(tab, a, { action: 'run', rows: chosen, dest: a.dest });
    });
    a.cancelButton = registerButton(registerText(a.cancel_label), true, () => answerAi(tab, a, registerText(a.cancel_value)));
    a.refreshCard = () => editTableRefresh(a);
    return registerFinish(a, card, [a.runButton, a.cancelButton]);
  };

  const registerCard = (tab, a) => {
    if (a.card !== undefined) return a.card;
    if (a.kind === 'register_send') return registerSendCard(tab, a);
    if (a.kind === 'undo_confirm') return registerUndoCard(tab, a);
    if (a.kind === 'edit_table') return editTableCard(tab, a);
    return registerTableCard(tab, a);
  };

  // ---- 接続する機器のチェックの一覧のカード（REQ-96。承認とは別の種類の問い connect_pick）
  // 機器名・フォルダ・ホストを textContent だけで入れる（HTML にしない）。［すべて選ぶ］と［<N> 台に接続］（0台のときは押せない）・［やめる］。押すまで、何もつながない。
  // 今の承認の窓と同じ守り：出てから 1 秒は全部のボタンとチェックが使えない・人が実際に押した・動かしたときだけ受ける（isTrusted）・自分では入力の位置を動かさない。
  // 答えは、選んだ機器の番号（1から）の並び [{ device: 番号 }] か、文字 cancel だけ（承認の答えや照合値は付けない）。カードは問いに持たせて使い回す（描き直しても、選んだものが消えない）
  const connectPickRefresh = a => {
    const locked = a.stale === true || a.sending === true || aiDelayLeft(a) > 0;
    const count = a.checked.filter(Boolean).length;
    a.boxes.forEach((box, index) => {
      box.checked = a.checked[index];
      box.disabled = locked;
    });
    a.all.disabled = locked;
    a.connect.disabled = locked || count === 0;
    a.connect.textContent = a.connect_label.replace('{n}', String(count));
    a.cancel.disabled = locked;
  };

  const connectPickCard = (tab, a) => {
    if (a.card !== undefined) return a.card;
    a.checked = a.items.map((_item, index) => a.preselected.includes(index));   // 初めは、Python が決めたとおり（1台を頼まれて候補が複数：どれも選ばない／複数を頼まれた：全部選ぶ）
    a.boxes = [];
    const card = aiEl('div', 'cp-ai-ask--question cp-ai-ask--connect-pick');
    card.append(aiEl('h3', '', a.title), aiEl('p', 'cp-ai-ask-delay', a.note));
    const list = aiEl('div', 'cp-ai-pick-list');
    a.items.forEach((item, index) => {
      const row = aiEl('label', 'cp-check cp-ai-pick-row');
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.addEventListener('change', event => {
        if (event.isTrusted !== true || a.stale === true || a.sending === true || aiDelayLeft(a) > 0) {
          box.checked = a.checked[index];   // 人が実際に動かしたのではない・まだ押せない：受けない
          return;
        }
        a.checked[index] = box.checked;
        connectPickRefresh(a);
      });
      a.boxes.push(box);
      row.append(box, aiEl('span', 'cp-ai-pick-name', item.name), aiEl('span', 'cp-ai-pick-folder', item.folder), aiEl('span', 'cp-ai-pick-host', item.host));
      list.append(row);
    });
    card.append(list);
    const all = aiEl('button', 'pilot-button pilot-button--secondary', a.select_all_label);
    all.type = 'button';
    all.addEventListener('click', event => {
      if (event.isTrusted !== true || a.stale === true || a.sending === true || aiDelayLeft(a) > 0) return;
      a.checked = a.items.map(() => true);
      connectPickRefresh(a);
    });
    const connect = aiEl('button', 'pilot-button', '');
    connect.type = 'button';
    connect.addEventListener('click', event => {
      if (event.isTrusted !== true || connect.disabled) return;
      const chosen = a.checked.map((on, index) => (on ? { device: index + 1 } : null)).filter(item => item !== null);
      if (chosen.length === 0) return;
      answerAi(tab, a, chosen);
    });
    const cancel = aiEl('button', 'pilot-button pilot-button--secondary', a.cancel_label);
    cancel.type = 'button';
    cancel.addEventListener('click', event => {
      if (event.isTrusted !== true || cancel.disabled) return;
      answerAi(tab, a, a.cancel_value);
    });
    Object.assign(a, { all, connect, cancel });
    const row = aiEl('div', 'cp-ai-buttons');
    row.append(all, connect, cancel);
    card.append(row);
    a.note_delay = aiEl('p', 'cp-ai-ask-delay', '');
    a.note_delay.hidden = true;
    card.append(a.note_delay);
    a.card = card;
    return card;
  };

  // 承認などの問いの窓を作り直すかを決める鍵：中身を変える値（送っている・古くなった・許可リストに足す範囲）が変わったときだけ作り直す
  const askViewKey = a => `${a.id}|${a.stale === true}|${a.sending === true}|${a.boundary === undefined ? '' : a.boundary}`;
  const renderAiAsk = tab => {
    const ai = tab.ai;
    const a = ai.ask;
    const boxes = [];
    if (ai.handover !== null && ai.running) {   // 人に操作を渡す：知らせだけ（待たない）
      const h = ai.handover;
      const box = aiEl('div', 'cp-ai-ask--handover');
      box.append(aiEl('h3', '', h.title), askRow('機器名：', h.device), aiEl('p', '', h.text));
      if (h.command) box.append(askRow('コマンド：', h.command));
      if (h.detail) box.append(askRow('詳しく：', h.detail));
      for (const note of h.notes) box.append(aiEl('p', '', note));
      boxes.push(box);
    }
    if (ai.wait !== null) boxes.push(aiEl('div', 'cp-ai-ask--wait', `LLM の呼び出し枠が空くのを待っています（最長であと ${ai.wait} 秒）。中止できます`));
    stopAiDelayTimer();
    let delayNote = null;
    if (a !== null && a.kind === 'ai_question') {   // AI の質問（REQ-73）：カードは問いに持たせて使い回す（描き直しても選んだもの・書いた文字が消えない）
      aiArmDraw(tab, a);
      const card = aiQuestionCard(tab, a);
      aiQuestionRefresh(a);
      const cardLeft = aiDelayLeft(a);
      a.note.hidden = cardLeft <= 0;
      if (cardLeft > 0) {
        a.note.textContent = aiDelayText(cardLeft);
        aiDelayLive = { ask: a, buttons: [], note: a.note, refresh: () => aiQuestionRefresh(a) };
      }
      boxes.push(card);
    } else if (a !== null && a.kind === 'connect_pick') {   // 接続する機器の一覧（REQ-96）：カードは問いに持たせて使い回す。出てから 1 秒は押せない
      aiArmDraw(tab, a);
      const card = connectPickCard(tab, a);
      connectPickRefresh(a);
      const pickLeft = aiDelayLeft(a);
      a.note_delay.hidden = pickLeft <= 0;
      if (pickLeft > 0) {
        a.note_delay.textContent = aiDelayText(pickLeft);
        aiDelayLive = { ask: a, buttons: [], note: a.note_delay, refresh: () => connectPickRefresh(a) };
      }
      boxes.push(card);
    } else if (a !== null && AI_REGISTER_KINDS.includes(a.kind)) {   // 機器の一覧の一括登録（REQ-97）：LLM へ送る内容の確認・読んだ表の確認・元に戻す確認。カードは問いに持たせて使い回す。出てから 1 秒は押せない
      aiArmDraw(tab, a);
      const card = registerCard(tab, a);
      a.refreshCard();
      const registerLeft = aiDelayLeft(a);
      a.note_delay.hidden = registerLeft <= 0;
      if (registerLeft > 0) {
        a.note_delay.textContent = aiDelayText(registerLeft);
        aiDelayLive = { ask: a, buttons: [], note: a.note_delay, refresh: () => a.refreshCard() };
      }
      boxes.push(card);
    } else if (a !== null && a.askView !== undefined && a.askView.key === askViewKey(a)) {
      // 同じ問いで、見せる中身（送っている・古くなった・許可の範囲）が変わっていない：作り直さない（進み具合が届くたびに作り直すと、
      // 押しかけのボタンが入れ替わってクリックが落ち、開いた「詳細」も畳まれる）。出てから 1 秒の押せない形だけを当て直す
      aiArmDraw(tab, a);
      const left = aiDelayLeft(a);
      for (const button of a.askView.buttons) button.disabled = a.stale === true || a.sending === true || left > 0;
      if (left > 0) aiDelayLive = { ask: a, buttons: a.askView.buttons, note: null };
      boxes.push(a.askView.box);
    } else if (a !== null) {
      aiArmDraw(tab, a);   // 描き終わった合図を出す（1 秒は、その返事から数える。見えていなかった間は、renderAi が消している）
      const box = aiEl('div', `cp-ai-ask--${a.kind === 'approval' ? 'approval' : 'question'}`);
      box.append(...askBody(a, tab));
      if (a.kind === 'limit') {   // 「上限を上げる」：案内だけ（今の作業には効かない）
        const guide = aiEl('p', '', '');
        guide.hidden = true;
        const raise = aiEl('button', 'pilot-button pilot-button--secondary', '上限を上げるには');
        raise.type = 'button';
        raise.addEventListener('click', () => {
          guide.textContent = `${a.guidance.text}（ファイル：${a.guidance.file}／項目：${a.guidance.item}）`;
          guide.hidden = false;
        });
        box.append(raise, guide);
      }
      const row = aiEl('div', 'cp-ai-buttons');
      const left = aiDelayLeft(a);
      const answerButtons = [];
      for (const choice of a.choices) {
        // 問いごとに作り直す。focus() も autofocus も使わない。人が実際に押したときだけ動く
        const button = aiEl('button', 'pilot-button pilot-button--secondary', choice.label);
        button.type = 'button';
        button.disabled = a.stale === true || a.sending === true;
        if (left > 0) button.disabled = true;   // 出てから 1 秒は押せない形
        button.addEventListener('click', event => {
          if (event.isTrusted !== true) return;
          if (choice.value === 'approve_always') startAlways(tab, a);
          else answerAi(tab, a, choice.value);
        });
        answerButtons.push(button);
        row.append(button);
      }
      box.append(row);
      if (left > 0) {   // REQ-106：残りの秒の文は出さない（ボタンを薄くするだけ）。0.1秒ごとに、ボタンだけを書き換える
        aiDelayLive = { ask: a, buttons: answerButtons, note: null };
      }
      a.askView = { key: askViewKey(a), box, buttons: answerButtons };   // 同じ中身のあいだは、この部品を使い回す
      boxes.push(box);
    }
    if (aiDelayLive !== null) aiDelayTimer = setInterval(tickAiDelay, AI_DELAY_TICK_MS);
    $('ai-asks').hidden = boxes.length === 0;
    const shownNow = Array.from($('ai-ask-box').children);
    // 中身が同じ部品の並びなら、入れ替えない（入れ替えると、書いている途中の欄の入力の位置が外れる。REQ-73）
    if (shownNow.length !== boxes.length || shownNow.some((node, index) => node !== boxes[index])) $('ai-ask-box').replaceChildren(...boxes);
  };

  // ---- 報告（REQ-77）：終了状態の印 → 結論 → 確かめた項目（表）→ 未解明の点 → 推奨する次の対応 → 乗り込みの記録 → 詳しい根拠（畳む）。進捗とは別の囲み
  // 「手順N」を押すと、進捗の囲みを開いて、その手順の行へ移る（行を目立たせる）
  const goToStep = (tab, number) => {
    tab.ai.focusStep = number;
    renderAiReportDialog();   // 詳しいレポートの窓の「進捗（全部の行）」の、その手順の行へ移る
    const row = Array.from($('ai-report-steps').children).find(item => item.getAttribute('data-step') === String(number));
    if (row !== undefined) row.scrollIntoView({ block: 'center' });
  };

  const aiStepLinks = (tab, steps) => {
    const wrap = aiEl('span', 'cp-ai-step-links');
    if (steps.length === 0) {
      wrap.append('－');
      return wrap;
    }
    steps.forEach((number, index) => {
      if (index > 0) wrap.append(' ');
      const link = aiEl('button', 'cp-ai-step-link', `手順${number}`);
      link.type = 'button';
      link.addEventListener('click', () => goToStep(tab, number));
      wrap.append(link);
    });
    return wrap;
  };

  const aiTextList = (tag, items, insertable) => {
    const list = aiEl(tag, 'cp-ai-report-list');
    for (const text of items) {
      const li = aiEl('li', '');
      li.append(aiRichText(text, insertable));
      list.append(li);
    }
    if (items.length === 0) list.append(aiEl('li', '', '（なし）'));
    return list;
  };

  const aiTable = (tab, layout) => {
    const table = aiEl('table', 'cp-ai-table');
    const thead = aiEl('thead', '');
    const head = aiEl('tr', '');
    for (const column of layout.columns) head.append(aiEl('th', '', column));
    thead.append(head);
    table.append(thead);
    const body = aiEl('tbody', '');
    for (const row of layout.rows) {
      const tr = aiEl('tr', '');
      tr.append(aiEl('td', '', row.item));
      const status = aiEl('td', '');
      status.append(aiBadge(row.status_text, row.tone));   // 色は値（結果の状態）から Python が決める。文字（達成・未達成・未確認）も出す
      tr.append(status);
      const value = aiEl('td', 'cp-ai-value');
      if (row.value) value.append(aiEl('code', 'cp-ai-value-code', row.value));   // 分かった値（IP・版など）は等幅で目立たせる
      tr.append(value);
      const steps = aiEl('td', '');
      steps.append(aiStepLinks(tab, row.steps));
      tr.append(steps);
      body.append(tr);
    }
    table.append(body);
    return table;
  };

  const aiDetail = (tab, layout) => {
    const detail = aiEl('details', 'cp-ai-detail');
    detail.append(aiEl('summary', 'cp-ai-detail-summary', layout.heads.detail));
    detail.open = tab.ai.detailOpen !== false;   // 詳しいレポートの窓では、根拠は最初から開いている。人が畳んだら、描き直しても畳んだまま（タブごと）
    detail.addEventListener('toggle', () => { tab.ai.detailOpen = detail.open; });
    detail.append(aiEl('p', 'cp-ai-end', '根拠'));
    const evidence = aiEl('ul', 'cp-ai-report-list');
    for (const item of layout.evidence) {
      const li = aiEl('li', 'cp-ai-evidence');
      if (item.steps.length > 0) li.append(aiStepLinks(tab, item.steps), ' ');
      if (item.command) li.append(aiCodeBox(item.command, 'コマンドをコピー'));
      li.append(aiEl('div', '', item.statement));
      evidence.append(li);
    }
    if (layout.evidence.length === 0) evidence.append(aiEl('li', '', '（なし）'));
    detail.append(evidence);
    detail.append(aiEl('p', 'cp-ai-end', '完了条件'));
    const criteria = aiEl('ul', 'cp-ai-report-list');
    for (const item of layout.criteria) {
      const li = aiEl('li', '');
      li.append(aiBadge(item.status_text, item.tone), ` ${item.id} ${item.text}`);
      criteria.append(li);
    }
    if (layout.criteria.length === 0) criteria.append(aiEl('li', '', '（なし）'));
    detail.append(criteria);
    return detail;
  };

  // 詳しいレポートの中身（結論・表・未解明の点・次の対応・根拠・完了条件・止めた理由）。insertable は、［端末に入れる］を出してよいとき（今の作業の報告）だけ true
  const aiReportNodes = (tab, out, canInsert) => {
    const end = aiEl('p', 'cp-ai-end');
    if (out.end_badge) end.append(aiBadge(out.end_badge.text, out.end_badge.tone), ' ');
    end.append(`終了状態：${out.end_text}（終了コード ${out.exit_code}）`);
    const nodes = [end];
    if (out.stop_text) nodes.push(aiEl('p', '', `停止理由：${out.stop_text}`));
    if (out.detail) nodes.push(aiEl('p', '', `理由：${out.detail}`));
    const r = out.report;
    if (r !== null && r.layout) {
      const layout = r.layout;
      if (layout.note) nodes.push(aiEl('p', 'cp-ai-note', layout.note));
      if (layout.intro) nodes.push(aiEl('p', '', layout.intro));
      if (layout.achievement && layout.achievement.text) {   // 依頼の達成状況（終了状態はレポートを作れたかで、別のもの）
        const achieved = aiEl('p', 'cp-ai-achievement', '達成状況：');
        achieved.append(aiBadge(layout.achievement.text, layout.achievement.tone));
        nodes.push(achieved);
      }
      // 見出しの言葉は並び（Python の report_layout）から受ける。CLI の出力・コピーと同じ言葉になる（変更の依頼は「次にできること」。REQ-83）
      const heads = layout.heads;
      const insertable = layout.is_change === true && canInsert ? { tab, commands: layout.commands || [] } : null;
      nodes.push(aiEl('h4', 'cp-ai-report-head', heads.conclusion), aiRichText(layout.conclusion));
      nodes.push(aiEl('h4', 'cp-ai-report-head', heads.table));
      nodes.push(layout.rows.length > 0 ? aiTable(tab, layout) : aiEl('p', '', '（なし）'));
      nodes.push(aiEl('h4', 'cp-ai-report-head', heads.unknowns), aiTextList('ul', layout.unknowns));
      nodes.push(aiEl('h4', 'cp-ai-report-head', heads.next), aiTextList('ol', layout.next_steps, insertable));
      if (layout.hops.length > 0) {   // 入った機器・道・プロンプトの確かめ・戻ったか（REQ-79。空のときは出さない）
        nodes.push(aiEl('h4', 'cp-ai-report-head', heads.hops));
        const hops = aiEl('ul', 'cp-ai-report-list');
        for (const text of layout.hops) hops.append(aiEl('li', '', text));
        nodes.push(hops);
      }
      nodes.push(aiDetail(tab, layout));
    }
    return nodes;
  };

  // ---- 答えの吹き出し（REQ-86 決定2）：数行の要約と、［詳しいレポート］［コピー］。詳しいレポートは窓で開く
  const aiAnswerFallback = out => {
    const lines = [`終了状態：${out.end_text}`];
    if (out.stop_text) lines.push(`停止理由：${out.stop_text}`);
    else if (out.detail) lines.push(`理由：${out.detail}`);
    return lines;
  };
  const renderAiAnswer = tab => {
    const ai = tab.ai;
    const out = ai.outcome;
    $('ai-answer').hidden = out === null;
    if (out === null) return;
    const lines = ai.answerLines.length > 0 ? ai.answerLines : aiAnswerFallback(out);
    $('ai-answer-lines').replaceChildren(...lines.map((text, index) => aiEl('p', index === 0 ? 'cp-ai-answer-line cp-ai-answer-line--first' : 'cp-ai-answer-line', text)));
  };

  // ---- 詳しいレポートの窓（REQ-86 決定2）：状況（状況の行から外した値）→ レポート本体 → 進捗の全部の行。［コピー］［テキストファイルに保存］はこの窓に置く
  // 見るのは今の作業の報告か、会話の前の答えの報告（タブを開いている間は画面が覚えている。再起動の後は、記録から作り直したものを Python が返す）
  let aiReportView = null;   // { tab, view }
  const aiCurrentView = ai => ({
    task_id: ai.taskId, outcome: ai.outcome, steps: ai.steps, status_detail: ai.statusDetail, state: ai.state, report_text: ai.reportText, latest: true
  });
  const renderAiReportDialog = () => {
    if (aiReportView === null) return;
    const { tab } = aiReportView;
    const view = aiReportView.view.latest === true ? aiCurrentView(tab.ai) : aiReportView.view;
    if (view.outcome === null || view.outcome === undefined) return;
    const detail = view.status_detail !== undefined && view.status_detail !== null ? view.status_detail : view.outcome.status_detail;
    $('ai-report-status').replaceChildren(...statusDetailRows(detail, view.state).map(row => aiEl('p', row.warn || (row.label.includes('承認必須') && row.text !== 'なし') ? 'cp-ai-must-off' : '', `${row.label}：${row.text}`)));
    $('ai-report-body').replaceChildren(...aiReportNodes(tab, view.outcome, view.latest === true));
    $('ai-report-steps').replaceChildren(...aiStepRows(tab, Array.isArray(view.steps) ? view.steps : [], true));
    $('ai-report-copy').disabled = !view.report_text;
    $('ai-report-export').disabled = view.latest !== true || !view.report_text;   // 書き出せるのは、Python が持っている今の報告だけ
    refreshInsertButtons();
  };
  const openAiReport = async (tab, source) => {
    let view = source === 'current' ? aiCurrentView(tab.ai) : source;
    if (view.outcome === null || view.outcome === undefined) {   // 再起動の後に開いた会話の答え：記録から作り直した報告を Python に頼む
      let result;
      try {
        result = await api().ai_conversation_report(tab.gen, view.task_id);
      } catch (error) {
        result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
      }
      if (!result.ok || result.outcome === null || typeof result.outcome !== 'object') {
        aiSay(tab, result.message || '詳しいレポートを読めませんでした', true);
        return;
      }
      view.outcome = result.outcome;
      view.report_text = result.report_text || '';
      if (!Array.isArray(view.steps) && Array.isArray(result.outcome.steps)) view.steps = result.outcome.steps;
    }
    aiReportView = { tab, view };
    $('ai-report-message').textContent = '';
    renderAiReportDialog();
    if (!aiReportDialog.open) aiReportDialog.showModal();
  };
  const copyReportText = async (text, say) => {
    try {
      await navigator.clipboard.writeText(text);
      say('コピーしました', false);
    } catch (error) {
      say('コピーできませんでした（［テキストファイルに保存］を使ってください）', true);
    }
  };
  const copyTurnReport = async (tab, turn, button) => {
    if (!turn.report_text) {   // 記録から作り直した答え：報告の文を Python から受けてから写す
      let result;
      try {
        result = await api().ai_conversation_report(tab.gen, turn.task_id);
      } catch (error) {
        result = { ok: false };
      }
      if (result.ok) {
        turn.report_text = result.report_text || '';
        if (turn.outcome === null || turn.outcome === undefined) turn.outcome = result.outcome;
      }
    }
    const text = turn.report_text || turn.answer_lines.join('\n');
    let label = 'コピーしました';
    try {
      await navigator.clipboard.writeText(text);
    } catch (error) {
      label = 'コピーできませんでした';
    }
    button.textContent = label;
    setTimeout(() => { button.textContent = 'コピー'; }, 1500);
  };

  // ---- 再起動の後の記録（続きからは動かさない。ボタンは「記録を閉じる」「新しく頼む」だけ）
  const recoveryNode = item => {
    const root = aiEl('div', `cp-ai-recovery-item${item.has_unknown ? ' cp-ai-recovery-item--unknown' : ''}`);
    root.append(aiEl('p', '', `作業の ID：${item.task_id}${item.readable ? `　機器：${item.device}` : ''}`));
    if (!item.readable) {
      root.append(aiEl('p', 'cp-ai-unknown', item.problem));
      return root;
    }
    root.append(aiEl('p', '', `依頼：${item.ask}`));
    root.append(aiEl('p', '', `開始時刻：${item.started_at}　最終記録時刻：${item.last_at}`));
    root.append(aiEl('p', '', item.notice));
    if (item.has_unknown) root.append(aiEl('p', 'cp-ai-unknown', '送信結果不明のステップがあります。機器の画面と端末ログで確認してください（自動で再送信はしません）'));
    const sent = aiEl('ul', '');
    for (const entry of item.sent) {
      const li = aiEl('li', entry.unknown ? 'cp-ai-unknown' : '', `${entry.command}（${entry.text}）`);
      sent.append(li);
    }
    if (item.sent.length === 0) sent.append(aiEl('li', '', '送信したコマンドの記録はありません'));
    root.append(aiEl('p', '', '送信したコマンド：'), sent);
    if (item.omitted > 0) root.append(aiEl('p', '', `長いため、${item.omitted} 件を省いています`));
    if (item.memo.length > 0) {
      const memo = aiEl('ul', '');
      for (const text of item.memo) memo.append(aiEl('li', '', text));
      root.append(aiEl('p', '', '調査メモ：'), memo);
    }
    const row = aiEl('div', 'cp-ai-buttons');
    const closeButton = aiEl('button', 'pilot-button pilot-button--secondary', '記録を閉じる');
    closeButton.type = 'button';
    closeButton.addEventListener('click', () => closeRecord(item, 'close'));
    const newButton = aiEl('button', 'pilot-button pilot-button--secondary', '新しい調査を開始');
    newButton.type = 'button';
    newButton.addEventListener('click', () => closeRecord(item, 'new_request'));
    row.append(closeButton, newButton);
    root.append(row);
    return root;
  };

  const renderRecoveryBanner = () => {
    const unknown = recoveryItems.filter(item => item.has_unknown).length;
    $('ai-recovery-banner').hidden = recoveryItems.length === 0;
    $('ai-recovery-text').textContent = recoveryItems.length === 0 ? '' :
      `終了していない AI の作業の記録が ${recoveryItems.length} 件あります${unknown > 0 ? `（送信結果不明のものを ${unknown} 件含みます）` : ''}。作業は再開しません`;
    if (recoveryDialog.open) $('ai-recovery-list').replaceChildren(...recoveryItems.map(recoveryNode));
  };

  const closeRecord = guarded(item => `ai-record:${item.task_id}`, async (item, choice) => {   // 同じ記録を2回閉じに行かない
    let result;
    try {
      result = await api().ai_record_close(item.task_id, choice);
    } catch (error) {
      result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました。記録はそのまま残しています' };
    }
    if (!result.ok) {   // 書けなかった：理由を出して、記録をそのまま残す
      $('ai-recovery-message').textContent = result.message;
      if (current !== null) aiSay(current, result.message, true);
      return;
    }
    $('ai-recovery-message').textContent = '';
    recoveryItems = recoveryItems.filter(other => other.task_id !== item.task_id);
    renderRecoveryBanner();
    if (recoveryItems.length === 0 && recoveryDialog.open) recoveryDialog.close();
    if (choice === 'new_request') {
      if (recoveryDialog.open) recoveryDialog.close();
      setAiOpen(true);
      $('ai-ask').focus();
    }
    renderAi();
  });

  const refreshRecovery = async () => {
    let result;
    try {
      result = await api().ai_unfinished();
    } catch (error) {
      return;
    }
    recoveryItems = result.ok ? result.items : [];
    renderRecoveryBanner();
    renderAi();
  };

  $('ai-recovery-open').addEventListener('click', () => {
    $('ai-recovery-message').textContent = '';
    $('ai-recovery-list').replaceChildren(...recoveryItems.map(recoveryNode));
    recoveryDialog.showModal();
  });
  $('ai-recovery-close').addEventListener('click', () => recoveryDialog.close());
  recoveryDialog.addEventListener('cancel', event => {
    event.preventDefault();
    recoveryDialog.close();
  });

  const renderAiRecovery = tab => {
    const device = tab.request !== null && typeof tab.request.device_name === 'string' ? tab.request.device_name.toLowerCase() : '';
    const mine = device === '' ? [] : recoveryItems.filter(item => item.readable && String(item.device).toLowerCase() === device);
    $('ai-recovery').hidden = mine.length === 0;
    $('ai-recovery-box').replaceChildren(...mine.map(recoveryNode));
  };

  // ---- キャラクターの場面（REQ-76。ADR-0040 決定3）。絵は飾り：結果・承認・安全の文・ボタンの意味と並び・フォーカスの順は変えない
  // 場面は今のタブの AI の状態から、上から順に当てて決める。オフのときは空（絵の要素はどれも見えず、場所も空けない）
  const aiScene = (tab, problem) => {
    if (display.character !== true) return '';
    const ai = tab.ai;
    if (ai.ask !== null || (tab.aiRequest !== null && tab.keyConfirm !== null)) return 'confirm';   // 承認・AI の質問・AI が開いたタブのホストキーの確認を待つ
    if (ai.handover !== null && ai.running) return 'warning';   // 人の判断の待ち（引き継ぎ）
    if (ai.running || ai.busy) return 'progress';   // 調べている（LLM の答え待ち・機器の出力待ち・始める途中）
    if (ai.outcome !== null) {   // 終わった：レポートを作った（未達成の条件があれば warning）／ほかの終わり方
      const badge = ai.outcome.end_badge;
      return ai.outcome.end_kind === 'completed' && !(badge && badge.tone === 'warn') ? 'success' : 'warning';
    }
    if (problem !== '' || ai.messageError) return 'warning';   // 使えない理由がある・始めるときの誤り
    return 'welcome';   // 依頼の前
  };
  let aiSceneShown = '';
  const restartAnimatedPicture = scene => {
    // 1回だけ動く絵（success_motion）は、場面に入るたびに最初から動かす（同じ絵の要素を作り直す）
    const motion = Array.from(scene.children).find(child => child.className.split(/\s+/).includes('pilot-character--motion'));
    if (motion === undefined || motion.tagName !== 'IMG') return;
    const fresh = document.createElement('img');
    fresh.id = motion.id;
    fresh.className = motion.className;
    fresh.setAttribute('src', motion.getAttribute('src'));
    fresh.setAttribute('alt', '');
    scene.replaceChildren(fresh, ...Array.from(scene.children).filter(child => child !== motion));
  };
  const renderAiCharacter = (tab, problem) => {
    const scene = aiScene(tab, problem);
    const box = $('ai-character');
    box.hidden = scene === '';
    for (const picture of box.children) {
      const shown = picture.dataset.scene === scene;
      if (shown && scene === 'success' && aiSceneShown !== 'success') restartAnimatedPicture(picture);
      picture.hidden = !shown;
    }
    aiSceneShown = scene;
  };

  // 機種の選択（REQ-80。ADR-0041 決定3）：直接つないだシリアルのタブだけで見せる。推した機種が既定に入っているときは、その説明を出す。決めるのは人
  const renderAiPlatform = (tab, problem) => {
    const ai = tab.ai;
    const show = isDirectSerial(tab) && problem === '';
    $('ai-platform-field').hidden = !show;
    $('ai-platform').value = aiPlatformOf(ai);
    $('ai-platform').disabled = ai.running || ai.busy;
    const guessed = ai.platformGuess !== '' && aiPlatformOf(ai) === ai.platformGuess;
    $('ai-platform-note').hidden = !show;
    $('ai-platform-note').textContent = aiPlatformOf(ai) === '' ? '機種を選んでください（選ぶまで「調査を開始」は押せません）'
      : guessed ? 'プロンプトから推定しました。違うときは選び直してください' : '';
  };

  // ---- 欄の全体
  // ---- 会話の欄のスクロール（REQ-86）：新しいものが来たら下までスクロールする。人が上を読んでいる間（下から離れている間）は動かさない
  const aiChat = $('ai-chat');
  let aiChatPinned = true;
  aiChat.addEventListener('scroll', () => {
    aiChatPinned = aiChat.scrollHeight - aiChat.scrollTop - aiChat.clientHeight < 24;
  });
  // 承認・質問のカードが新しく出たときは、カードの頭（「承認が必要です」と機器名）が見える位置にする（REQ-94 件16）。
  // カードが変わらない描き直しでは動かさない。カードが片付いたら、出る前に下まで見ていたときは、また下へついていく
  let aiCardShown = null;
  let aiPinnedBeforeCard = true;
  const aiCardOf = ai => (ai.ask !== null ? ai.ask : ai.handover !== null && ai.running ? ai.handover : null);
  const scrollAiChat = ai => {
    const card = aiCardOf(ai);
    if (card !== aiCardShown) {
      if (aiCardShown === null) aiPinnedBeforeCard = aiChatPinned;
      aiCardShown = card;
      if (card === null) {
        aiChatPinned = aiPinnedBeforeCard;
      } else {
        const top = aiChat.scrollTop + $('ai-asks').getBoundingClientRect().top - aiChat.getBoundingClientRect().top;
        aiChat.scrollTop = Math.max(0, Math.min(top, aiChat.scrollHeight - aiChat.clientHeight));
        aiChatPinned = false;
      }
    }
    if (aiChatPinned && card === null) aiChat.scrollTop = aiChat.scrollHeight;
  };

  // ---- 承認モード（REQ-86 決定3。ADR-0042）：入力欄のそば（状況の行）に置く。設定の画面からは外した。
  // 値は、今の設定の読み出し（settings_view）。変えるのは、今の保護された設定の口（protected_plan → 下げる側は確認の画面 → protected_apply）だけ。新しい口は作らない。
  // 下げる側（自動へ・半自動へ…）は確認の画面を必ず通り、やめたら選択を元の値に戻す。上げる側は確認なしですぐ効く（監査ログには残る）。
  // 作業中も人の番の間も変えられる（実行中の作業には、次のコマンドの判定から効く。Python の側）。押せないのは、確認の画面が出ている間だけ
  const AI_STAGE_SETTING = 'safety.approval_stage';
  const STAGE_AUTO_MARK = '承認モード：自動';
  const aiStage = { stages: [], value: '', row: null, edit: null, loaded: false, busy: false };
  const aiStageLabel = value => {
    const found = aiStage.stages.find(stage => stage.value === value);
    return found === undefined ? String(value) : found.label;
  };
  const loadAiStage = async () => {
    let result;
    try {
      result = await api().settings_view();
    } catch (error) {
      return;
    }
    if (result === null || typeof result !== 'object' || result.ok !== true || !Array.isArray(result.stages) || !Array.isArray(result.safety)) return;
    const row = result.safety.find(item => item.setting === AI_STAGE_SETTING);
    if (row === undefined) return;
    aiStage.stages = result.stages;
    aiStage.row = row;
    aiStage.value = row.value;
    aiStage.edit = (Array.isArray(result.manual_edits) ? result.manual_edits : []).find(edit => edit.setting === AI_STAGE_SETTING) || null;
    aiStage.loaded = true;
    renderAi();
  };
  const renderAiStage = (tab, problem) => {
    const select = $('ai-stage');
    const options = aiStage.loaded ? aiStage.stages : [{ value: '', label: tab.ai.state !== null && tab.ai.state.stage_label ? tab.ai.state.stage_label : '（確認中）' }];
    const key = options.map(stage => `${stage.value}:${stage.label}`).join('|');
    if (select.dataset.stages !== key) {
      select.dataset.stages = key;
      select.replaceChildren(...options.map(stage => {
        const option = document.createElement('option');
        option.value = stage.value;
        option.textContent = stage.label;
        return option;
      }));
    }
    select.value = aiStage.loaded ? aiStage.value : '';
    select.disabled = !aiStage.loaded || aiStage.busy;
    const row = aiStage.row;
    const note = !aiStage.loaded || row === null ? '' : rowNote(row, aiStageLabel);   // 手で書き換えて確かめ待ちのとき・安全側の値で動いているとき（今の注記）
    $('ai-stage-note').hidden = note === '';
    $('ai-stage-note-text').textContent = note;
    $('ai-stage-note').className = row !== null && row.pending ? 'cp-prompt-line cp-setting-note cp-setting-note-pending' : 'cp-prompt-line cp-setting-note';
    $('ai-stage-adopt').hidden = !(row !== null && row.pending && aiStage.edit !== null);
    $('ai-stage-adopt').disabled = aiStage.busy;
  };
  // 開いている全部のタブの枠とタイトルの印「承認モード：自動」を直す（今は、つないだときにしか作らないため）。Python の知らせ（ai_stage_changed）でも、変えた直後でも呼ぶ（同じ結果になる）
  const applyStageMark = stage => {
    for (const tab of tabs) {
      const marks = tab.lowered === '' ? [] : tab.lowered.split('　').filter(Boolean);
      const rest = marks.filter(mark => mark !== STAGE_AUTO_MARK);
      tab.lowered = (stage === 'auto' ? [STAGE_AUTO_MARK, ...rest] : rest).join('　');
      const bare = (tab.title || '').split(` [${STAGE_AUTO_MARK}]`).join('');
      tab.title = stage === 'auto' && bare !== '' ? `${bare} [${STAGE_AUTO_MARK}]` : bare;
    }
    renderTabs();
    if (current !== null) {
      setWindowTitle();
      render();
    }
  };
  const stageChanged = (stage, label) => {
    aiStage.value = stage;
    if (!aiStage.stages.some(item => item.value === stage)) aiStage.stages = [...aiStage.stages, { value: stage, label: label || stage }];
    applyStageMark(stage);
    loadAiStage();
    renderAi();
  };
  $('ai-stage').addEventListener('change', async () => {
    const tab = current;
    const before = aiStage.value;
    const wanted = $('ai-stage').value;
    if (tab === null || !aiStage.loaded || aiStage.busy || wanted === before) {
      $('ai-stage').value = aiStage.loaded ? aiStage.value : '';
      return;
    }
    aiStage.busy = true;
    renderAi();
    const say = (text, isError) => {
      const shown = text === '保存しました' ? `承認モードを「${aiStageLabel(wanted)}」にしました` : text === '変更を取り消しました' ? `承認モードの変更を取りやめました（「${aiStageLabel(before)}」のままです）` : text;
      aiSay(tab, shown, isError === true);
    };
    let outcome;
    try {
      outcome = await submitProtected({ mode: 'set', changes: [{ place: 'config.toml', setting: AI_STAGE_SETTING, value: wanted }] }, say, async () => {});
    } catch (error) {
      outcome = 'failed';
    }
    aiStage.busy = false;
    if (outcome === 'applied') {
      aiStage.value = wanted;
      applyStageMark(wanted);
    } else {
      $('ai-stage').value = before;   // やめた・失敗：選択を元の値に戻す
    }
    await loadAiStage();
    renderAi();
  });
  $('ai-stage-adopt').addEventListener('click', async () => {   // 手で書き換えて確かめ待ちの値を、確かめて使う（設定の画面の［この値を使う］と同じ道）
    const tab = current;
    if (tab === null || aiStage.edit === null || aiStage.busy) return;
    aiStage.busy = true;
    renderAi();
    let outcome;
    try {
      outcome = await submitProtected({ mode: 'adopt', items: [{ place: aiStage.edit.place, setting: aiStage.edit.setting }] }, (text, isError) => aiSay(tab, text, isError === true), async () => {});
    } catch (error) {
      outcome = 'failed';
    }
    aiStage.busy = false;
    await loadAiStage();
    if (outcome === 'applied') applyStageMark(aiStage.value);
    renderAi();
  });

  // ---- 前の会話（REQ-86 決定1。再起動の後も）：機器ごとの会話の一覧は、作業記録から Python が毎回計算する。このタブの会話が空のときだけ、［前の会話を開く］を出す。
  // 選ぶと前のやり取りを並べ、次の質問はその会話の続きになる（前の作業の事実を引き継いだ新しい作業。止まった作業を途中から動かすことはしない）
  const aiConversationEmpty = ai => ai.turns.length === 0 && ai.userText === '' && !ai.running;
  const loadAiPrevious = async tab => {
    if (tab.ai.previousBusy) {
      tab.ai.previousAgain = true;   // 読んでいる途中：終わったら、もう一度読む
      return;
    }
    if (!aiConversationEmpty(tab.ai)) return;
    const gen = tab.gen;
    tab.ai.previousBusy = true;
    let result;
    try {
      result = await api().ai_conversations(gen);
    } catch (error) {
      tab.ai.previousBusy = false;
      tab.ai.previousAgain = false;   // 読めなかった：「もう一度読む」の印も戻す（次に呼ばれたときに読み直す）
      return;
    }
    tab.ai.previousBusy = false;
    if (tab.closed || tab.gen !== gen) return;
    if (tab.ai.previousAgain) {
      tab.ai.previousAgain = false;
      loadAiPrevious(tab);
      return;
    }
    tab.ai.previous = result.ok && Array.isArray(result.items) ? result.items : [];
    if (tab === current) renderAi();
  };
  const renderAiPrevious = (tab, problem) => {
    const ai = tab.ai;
    const items = ai.previous === null ? [] : ai.previous;
    const show = problem === '' && aiConversationEmpty(ai) && items.length > 0;
    $('ai-previous').hidden = !show;
    $('ai-previous-open').textContent = `前の会話を開く（${items.length} 件）`;
    $('ai-previous-list').hidden = !show || !ai.previousOpen;
    $('ai-previous-list').replaceChildren(...items.map(item => {
      const li = aiEl('li', 'cp-ai-previous-item');
      const button = aiEl('button', 'pilot-button pilot-button--secondary cp-ai-previous-pick', `${item.started_at || ''}　${item.title || '（依頼なし）'}${item.unfinished ? '（終わっていない作業あり）' : ''}`);
      button.type = 'button';
      button.addEventListener('click', () => openAiPrevious(tab, item));
      li.append(button);
      return li;
    }));
  };
  const openAiPrevious = guarded(tab => `ai-previous:${tab.token}`, async (tab, item) => {   // 二度押しで2つの会話を重ねて開かない
    const ai = tab.ai;
    if (ai.running || ai.busy || !aiConversationEmpty(ai)) return;
    const gen = tab.gen;
    let result;
    try {
      result = await api().ai_open_conversation(gen, item.conversation_id);
    } catch (error) {
      result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    if (tab.closed || tab.ai !== ai || tab.gen !== gen || ai.running || ai.busy) return;   // 待つ間につなぎ直した・依頼を始めた：今の欄を上書きしない
    if (!result.ok) {
      aiSay(tab, result.message || '前の会話を開けませんでした', true);
      return;
    }
    ai.conversationId = result.conversation_id || item.conversation_id;
    ai.turns = (Array.isArray(result.turns) ? result.turns : []).map(turn => ({
      task_id: turn.task_id, ask: turn.ask, answer_lines: Array.isArray(turn.answer_lines) ? turn.answer_lines : [], outcome: null, steps: null, status_detail: undefined,
      state: null, report_text: '', notes: [], progressOpen: false, latest: false, has_report: turn.has_report !== false, end_text: turn.end_text || ''
    }));
    ai.unfinishedTurn = result.unfinished || null;
    ai.notes = [];
    if (ai.unfinishedTurn !== null) {   // 止まった作業：続きからは動かさない。続けて質問すると、先にその作業の記録を閉じる（Python の側）
      const unknown = Number(ai.unfinishedTurn.unknown_count) || 0;
      ai.notes.push({ level: 'warning', text: `終わっていない作業があります${unknown > 0 ? `（送れたか不明のコマンド ${unknown} 件）` : ''}。続けて質問すると、その作業の記録を閉じて、新しい作業として調べます（続きからは動かしません）` });
    }
    ai.previousOpen = false;
    aiChatPinned = true;
    turnsShown = null;   // 並びを入れ替えた：前の吹き出しを描き直す
    renderAi();
  });
  $('ai-previous-open').addEventListener('click', () => {
    if (current === null) return;
    current.ai.previousOpen = !current.ai.previousOpen;
    renderAi();
  });

  // 今の依頼（と前の依頼の吹き出し）を、会話から外す（［新しい会話］）。記録は残っている
  const resetAiConversation = ai => {
    Object.assign(ai, {
      conversationId: '', turns: [], userText: '', sentText: '', answerLines: [], statusDetail: null, callsLine: '', notes: [], humanTurn: false, unfinishedTurn: null, previous: null,
      steps: [], state: null, ask: null, handover: null, wait: null, outcome: null, reportText: '', taskId: '', notices: [], requestNotice: '', shell: null, hop: null, hopNote: '',
      progressOpen: true, focusStep: 0, detailOpen: true, message: '', messageError: false, appLines: [], appDone: false, appRegistered: []
    });
  };
  $('ai-new-conversation').addEventListener('click', async () => {
    const tab = current;
    if (tab === null || tab.ai.running || tab.ai.busy) return;
    const ai = tab.ai;
    const gen = tab.gen;
    let result = { ok: true };   // 切断した後は、画面の会話を片付けるだけ（Python の側は、切断のときにもう片付けている）
    if (tab.connected) try {
      result = await api().ai_new_conversation(gen);
    } catch (error) {
      result = { ok: true };   // 口が無い・読めなくても、画面の会話は片付ける（記録は残っている）
    }
    // 答えを待つ間に次の依頼を始めた・つなぎ直した・閉じた：始まった依頼の表示を消さない
    if (tab.closed || tab.ai !== ai || tab.gen !== gen || ai.running || ai.busy) return;
    if (result.ok === false) {
      aiSay(tab, result.message || '新しい会話を始められませんでした', true);
      return;
    }
    resetAiConversation(tab.ai);
    aiChatPinned = true;
    renderAi();
    loadAiPrevious(tab);
  });

  $('ai-options').addEventListener('toggle', () => {   // オプションの開け閉め：タブの間だけ覚える
    if (current !== null && !(isDirectSerial(current) && aiPlatformOf(current.ai) === '')) current.ai.optionsOpen = $('ai-options').open;
  });

  const renderAi = () => {
    // どの機器について頼んでいるかを、欄の見出しに出す（鉄則 17）
    const aiDevice = current !== null && current.connected && current.request !== null && typeof current.request.device_name === 'string'
      ? current.request.device_name : '';
    // 見出し（REQ-76）：キャラクターがオフなら「AI アシスタント：<機器>」、オンなら「<名前>で調査：<機器>」（名前は Python の1か所から届く）
    const characterOn = display.character === true;
    const headTitle = characterOn ? `${display.character_name || 'キャラクター'}で調査` : 'AI アシスタント';
    $('ai-title').textContent = aiDevice ? `${headTitle}：${aiDevice}` : headTitle;
    $('ai-title-face').hidden = !characterOn;
    const mark = tabs.some(tab => aiAttention(tab) !== '' && (!aiOpen || tab !== current));
    $('ai-toggle-mark').hidden = !mark;
    $('ai-edge-mark').hidden = !mark;
    aiEdge.classList.toggle('cp-ai-edge--attention', mark);
    aiToggle.setAttribute('aria-expanded', aiOpen ? 'true' : 'false');
    aiPane.hidden = !aiOpen;
    aiSplitter.hidden = !aiOpen;
    aiEdge.hidden = aiOpen;
    for (const other of tabs) {   // 見えていない窓は、見えたときに 1 秒を数え直す（畳んだ欄を開いた・タブを切り替えた直後も押せない）
      if ((!aiOpen || other !== current) && other.ai.ask !== null) {
        other.ai.ask.shownAt = null;
        other.ai.ask.drawFailed = false;   // 描き終わった合図が届かなかった窓も、見え直したときに合図を出し直す（2026-12-09）
      }
    }
    const tab = current;
    if (!aiOpen || tab === null) {
      stopAiDelayTimer();
      aiSceneShown = '';
      $('ai-character').hidden = true;
      return;
    }
    const ai = tab.ai;
    if (ai.outcome !== null) ai.stoppedSeen = true;   // 欄を開いて見た：「止まった」の印は消す
    const problem = aiLocalProblem(tab) || ai.unavailable;
    const appOnly = aiAppOnly(tab);   // 接続していないタブ（REQ-96）：頼めるのはアプリの操作だけ。添付・案件資料・乗り込み・音声入力・機種・承認モードは出さない
    renderAiCharacter(tab, problem);   // キャラクターの場面（オフのときは何も出さない。REQ-76）
    $('ai-unavailable').hidden = problem === '';
    $('ai-unavailable').textContent = problem;
    // LLM の許可が無いとき：その場に［フォルダの設定を開く…］（全体の既定を継承しているときは［設定の「安全」タブを開く］も）を置く（REQ-70）
    $('ai-nopermission').hidden = ai.noPermission === null;
    $('ai-open-safety').hidden = ai.noPermission === null || !ai.noPermission.openSafety;
    const askField = $('ai-ask');
    if (askField.value !== ai.draft) askField.value = ai.draft;
    askField.disabled = ai.running || problem !== '';
    const placeholder = appOnly ? AI_APP_PLACEHOLDER : AI_PLACEHOLDER;   // 接続していないタブの案内：「『コアスイッチに接続して』のように頼めます。機器の調査は、接続してから頼めます」
    if (askField.getAttribute('placeholder') !== placeholder) askField.setAttribute('placeholder', placeholder);
    const choicesKey = ai.choices.map(choice => choice.id).join('|');
    const select = $('ai-profile');
    if (select.dataset.choices !== choicesKey) {
      select.dataset.choices = choicesKey;
      select.replaceChildren(...ai.choices.map(choice => {
        const option = document.createElement('option');
        option.value = choice.id;
        option.textContent = choice.name;
        return option;
      }));
    }
    select.value = ai.profileId;
    select.disabled = ai.running;
    $('ai-profile-field').hidden = ai.choices.length < 2;   // 状況の行の中で選ぶ（REQ-86。選択肢が1つなら名前だけ）
    renderAiPlatform(tab, problem);
    updateAiStart(tab);
    // オプション（REQ-86）：畳んで入れる。開け閉めはタブの間だけ覚える。機種を選ぶまで始められないときは、選べるように開いておく
    $('ai-options').open = ai.optionsOpen === true || platformMissing(tab);
    renderAiAttachments(tab, problem);
    renderAiCarry(tab, problem);
    renderAiRag(tab, problem);
    renderAiHopRoute(tab, problem);
    renderVoice(tab, problem);
    if (appOnly) {   // 接続していないタブ（REQ-96）：頼めるのはアプリの操作だけ。案件資料の検索・乗り込み・前の資料・音声入力は出さない（どれも、接続した機器の調査のためのもの）。
      // 資料の添付だけは使える（REQ-97：機器の一覧を渡して登録を頼む）。範囲の指定は出さない
      for (const id of ['ai-rag', 'ai-hop-route', 'ai-carry']) $(id).hidden = true;
      voiceButton.hidden = true;
      voiceButton.disabled = true;
    }
    $('ai-attach-hint').hidden = false;
    if ($('ai-attach-hint').textContent !== (appOnly ? AI_APP_ATTACH_HINT : aiAttachHintDefault)) $('ai-attach-hint').textContent = appOnly ? AI_APP_ATTACH_HINT : aiAttachHintDefault;
    $('ai-stop').disabled = !ai.running || (!tab.connected && !ai.appRunning);   // 切れた後は、Python がもう取り消している（接続していないタブのアプリの操作は、欄の番号で中止できる）
    // 手動で操作（REQ-86 決定4）：作業を終わらせず、人の番にする。人の番の間は［AI に戻す］に替わる
    $('ai-manual').hidden = ai.humanTurn;
    $('ai-manual').disabled = !ai.running || ai.humanTurn || !tab.connected || ai.appRunning === true;   // アプリの操作に、人の番は無い
    $('ai-resume').hidden = !(ai.running && ai.humanTurn);
    $('ai-resume').disabled = ai.resuming;
    const messageIsNew = ai.message !== '' && $('ai-message').textContent !== ai.message;
    $('ai-message').textContent = ai.message;
    if (messageIsNew) $('ai-request').scrollTop = $('ai-request').scrollHeight;   // 窓が低いときも、出した知らせが見えるように
    $('ai-message').className = ai.messageError ? 'cp-prompt-line cp-cred-message-error' : 'cp-prompt-line';
    $('ai-new-conversation').disabled = ai.running || ai.busy || (!tab.connected && aiConversationEmpty(ai));   // つないでいなくて、片付ける会話も無い（W2）
    renderAiRecovery(tab);
    renderAiState(ai, problem, appOnly);
    renderAiStage(tab, problem);
    if (appOnly) {   // 承認モードは、機器へ送るときの決まり。接続していないタブには出さない
      $('ai-stage-field').hidden = true;
      $('ai-stage-note').hidden = true;
      $('ai-stage-adopt').hidden = true;
    } else {
      $('ai-stage-field').hidden = false;
    }
    renderAiPrevious(tab, problem);
    renderAiTurns(tab);
    renderAiSteps(tab);
    renderAiApp(tab);
    renderAiAnswer(tab);
    renderAiAsk(tab);
    if (aiReportDialog.open) renderAiReportDialog();
    scrollAiChat(ai);
  };

  const setAiOpen = open => {
    aiOpen = open;
    renderAi();
    applyPanes();
    renderTabs();
    if (open && current !== null) refreshAiOptions(current);
    if (open) loadAiStage();   // 承認モードの選択に、今効いている値を出す（REQ-86）
    if (open) voiceOpen();   // AI の欄を開いたとき：音声入力（PartsPilot）を窓に1つ起こす（REQ-59）
    requestAnimationFrame(() => {
      if (current !== null) fit(current);
    });
  };
  aiToggle.addEventListener('click', () => setAiOpen(!aiOpen));
  aiEdge.addEventListener('click', () => setAiOpen(true));
  $('ai-close').addEventListener('click', () => setAiOpen(false));

  // 幅：引っぱると変わる（矢印キーでも変えられる）。このアプリを動かしている間だけ覚える
  const clampAi = width => Math.max(AI_MIN_WIDTH, Math.min(layoutNow(paneWidth, aiWidth).aiMax, Math.round(width)));
  const showAiWidth = width => {
    aiWidth = width;
    applyPanes();
  };
  aiSplitter.addEventListener('pointerdown', event => {
    if (event.button !== undefined && event.button !== 0) return;
    event.preventDefault();
    aiSplitter.classList.add('cp-splitter--dragging');
    const startX = event.clientX;
    const startWidth = layoutNow(paneWidth, aiWidth).aiWidth;   // 縮めて見せているときは、見えている幅から動かす
    const move = moveEvent => showAiWidth(clampAi(startWidth - (moveEvent.clientX - startX)));
    const up = () => {
      document.removeEventListener('pointermove', move);
      document.removeEventListener('pointerup', up);
      document.removeEventListener('pointercancel', up);
      document.removeEventListener('lostpointercapture', up);
      aiSplitter.classList.remove('cp-splitter--dragging');
    };
    // ポインターを端末の上や窓の外へ動かしても、離すまでつまみが受け取る（離した知らせを取りこぼして、引っぱったままにならない）
    try {
      aiSplitter.setPointerCapture(event.pointerId);
    } catch (error) {
      // つかめない（指の番号が無い）：今までどおり document で受ける
    }
    document.addEventListener('pointermove', move);
    document.addEventListener('pointerup', up);
    document.addEventListener('pointercancel', up);
    document.addEventListener('lostpointercapture', up);
  });
  aiSplitter.addEventListener('keydown', event => {
    const step = event.key === 'ArrowLeft' ? 16 : event.key === 'ArrowRight' ? -16 : 0;
    if (step === 0) return;
    event.preventDefault();
    showAiWidth(clampAi(layoutNow(paneWidth, aiWidth).aiWidth + step));
  });

  // ---- 依頼・中止・手動に切り替える
  // 送信ボタン：依頼が空・作業中・使えない理由がある・機種が未選択・音声入力の途中（文字が入る前）は押せない
  const platformMissing = tab => isDirectSerial(tab) && aiPlatformOf(tab.ai) === '';   // 直接つないだシリアルは、機種を選ぶまで始められない（REQ-80）
  // AI が動いている間は、送信ボタンを中止ボタンにする（決定者 2026-12-08。押すと［中止］と同じ）
  const AI_SEND_TITLE = '送信（Enter。Shift＋Enter で改行）。AI には参照系コマンドだけを提案するよう指示し、機器へ送る前に必ず安全チェックを行います';
  const AI_STOP_TITLE = '中止（送信中のステップは、結果を受け取ってから止まります。Ctrl+C は送りません）';
  const updateAiStart = tab => {
    const ai = tab.ai;
    const button = $('ai-start');
    const running = ai.running === true;
    button.classList.toggle('pilot-chat-send--stop', running);
    button.setAttribute('aria-label', running ? '中止' : '送信');
    button.title = running ? AI_STOP_TITLE : AI_SEND_TITLE;
    $('ai-start-send-icon').hidden = running;
    $('ai-start-stop-icon').hidden = !running;
    button.disabled = running ? (!tab.connected && !ai.appRunning)
      : ai.draft.trim() === '' || ai.busy || (aiLocalProblem(tab) || ai.unavailable) !== ''
        || platformMissing(tab) || (voiceActive() && voice.gen === tab.gen);
  };
  // token は、資料を添えたときの確認の画面で出した札（無ければ null）。資料があるのに札が無い始め方は、Python が断る（confirm_required）
  const startAi = async (tab, token) => {
    const ai = tab.ai;
    if (ai.running || ai.busy) return null;
    if (ai.draft.trim() === '') {
      aiSay(tab, '依頼内容を入力してください', true);
      return null;
    }
    if (isDirectSerial(tab) && aiPlatformOf(ai) === '') {   // 直接接続したシリアルは、機種を選ぶまで始めない（ボタンも押せないが、ここでも断る。REQ-80）
      aiSay(tab, '機種を選んでください（Cisco IOS／Linux）', true);
      return null;
    }
    if (aiAppOnly(tab)) return startAppAi(tab);   // 接続していないタブ（REQ-96）：アプリの操作だけ。欄の番号で頼む
    const gen = tab.gen;
    ai.busy = true;
    aiSay(tab, '', false);
    const sent = ai.draft;
    ai.sentText = sent;   // 吹き出しに出す、送った文（REQ-105。メモリの中だけ。アプリの操作の依頼が始まった知らせで使い、使ったら空に戻す）
    let result;
    try {
      result = await api().ai_start(tab.gen, sent, ai.profileId === '' ? null : ai.profileId, token === undefined ? null : token, carryActive(ai), ai.rag === true, ai.hopInSession === true, ...aiPlatformArgs(tab));
    } catch (error) {
      result = { ok: false, code: 'error', message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    ai.busy = false;
    if (!result.ok) ai.sentText = '';
    if (!result.ok && !ai.running) {   // 始まらなかった：終わりの知らせは来ない
      aiTails.delete(gen);
      if (tab.ai !== ai && tab.ai.message === AI_TAIL_TEXT) aiSay(tab, '', false);
    }
    if (tab.ai !== ai || tab.closed) return result;   // 答えを待つ間につなぎ直した：新しい接続の欄には何も書かない
    if (result.ok) {
      if (ai.draft.startsWith(sent)) ai.draft = ai.draft.slice(sent.length);   // 受理された文だけを入力欄から消す（待つ間に書き足した文は残す）
      if (result.attachments_cleared === true) {
        ai.attachments = [];   // 送った資料は、次の依頼へ持ち越さない（添付の一覧は空に。前の資料は、今送った分に置き換わる）
        applyMaterials(tab, result);
        ai.carryOn = true;
      }
      ai.previous = null;
      setAiOpen(true);   // 依頼を始めると欄が開く
      aiSay(tab, '', false);
      return result;
    }
    if (result.code === 'confirm_required' && result.reopen_confirm === true && aiHasMaterials(ai)) {
      // 「先に決める」で始めたら、調査だった（REQ-97）：資料を送る前の確認が要る。確認の窓を開き直す（札は、その窓で作る）
      aiSay(tab, '', false);
      openAttachConfirm(tab, true, result.message || '');
      return result;
    }
    if (result.code === 'profile_required' && Array.isArray(result.choices)) ai.choices = result.choices;
    ai.noPermission = noPermissionOf(result);
    aiSay(tab, result.message || '調査を開始できませんでした', true);
    return result;
  };
  // 接続していないタブから、アプリの操作を頼む（REQ-96）。送る先のプロファイルは、欄で人が選んだもの（初めは「今使う設定」）。欄の番号は ai_app_options が振ったもの
  const startAppAi = async tab => {
    const ai = tab.ai;
    ai.busy = true;   // 欄の番号を振ってもらう待ちの間も「作業中」にする（Enter の2回目で重ねて送らない）
    try {
      if (tab.appPane === null) await refreshAppOptions(tab);
    } finally {
      ai.busy = false;
    }
    if (tab.closed || tab.connected || tab.appPane === null) {
      aiSay(tab, ai.unavailable || 'AI アシスタントを開始できません', true);
      return null;
    }
    ai.busy = true;
    aiSay(tab, '', false);
    const sent = ai.draft;
    const pane = tab.appPane;
    ai.sentText = sent;   // 吹き出しに出す、送った文（REQ-105。メモリの中だけ）
    let result;
    try {
      result = await api().ai_app_start(pane, sent, ai.profileId === '' ? null : ai.profileId);
    } catch (error) {
      result = { ok: false, code: 'error', message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    ai.busy = false;
    if (!result.ok) ai.sentText = '';
    if (tab.closed) return result;
    if (result.ok) {
      if (ai.draft.startsWith(sent)) ai.draft = ai.draft.slice(sent.length);   // 受理された文だけを入力欄から消す
      if (result.attachments_cleared === true) ai.attachments = [];   // 送った資料は、Python が預かりから外した（REQ-97）：添付の一覧も空に
      ai.previous = null;
      setAiOpen(true);
      aiSay(tab, '', false);
      return result;
    }
    aiSay(tab, result.message || 'アプリの操作を始められませんでした', true);
    return result;
  };
  // 資料を添えてあるときは、「調査を開始」で確認の窓を開く（送る前に、送り先と実際に送る中身を確かめる）。ない（添えていない）ときは、今までどおり
  const sendAi = () => {
    if (current === null) return;
    if (current.ai.running) {   // 動いている間は中止ボタン
      stopAi(current);
      return;
    }
    if (aiHasMaterials(current.ai)) openAttachConfirm(current);
    else startAi(current, null);
  };
  $('ai-start').addEventListener('click', sendAi);
  // Enter で送信・Shift+Enter で改行（決定者 2026-12-08）。日本語の変換中の Enter（確定）は送らない。動いている間の Enter は何もしない（中止は押したときだけ）
  $('ai-ask').addEventListener('keydown', event => {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing === true || event.keyCode === 229) return;
    event.preventDefault();
    if (current === null || current.ai.running || $('ai-start').disabled) return;
    sendAi();
  });
  // LLM の許可が無いときのボタン（REQ-70）：そのフォルダの設定の窓を開く。閉じたら、許可が変わったかを読み直す（refreshOpenAi）
  $('ai-open-folder-settings').addEventListener('click', () => {
    const tab = current;
    if (tab === null || tab.ai.noPermission === null) return;
    openFolderSettings(tab.ai.noPermission.folder, {
      say: (text, isError) => aiSay(tab, text, isError)
    });
  });
  $('ai-open-safety').addEventListener('click', () => {
    const tab = current;
    if (tab === null || tab.ai.noPermission === null) return;
    openSettingsOn('safety');
  });
  $('ai-ask').addEventListener('input', () => {
    if (current === null) return;
    current.ai.draft = $('ai-ask').value;
    updateAiStart(current);
  });
  $('ai-profile').addEventListener('change', () => {
    if (current === null) return;
    current.ai.profileId = $('ai-profile').value;
    if (aiAppOnly(current)) renderAi();   // 接続していないタブ：選んだプロファイルの送り先（名前と接続先）を、送る前に見せ直す（REQ-96）
  });
  $('ai-platform').addEventListener('change', () => {   // 機種を選ぶ（REQ-80。タブの間だけ覚える）
    if (current === null) return;
    current.ai.platform = AI_PLATFORMS.includes($('ai-platform').value) ? $('ai-platform').value : '';
    renderAi();
  });
  const stopAi = async tab => {
    if (tab === null || !tab.ai.running) return;
    let result;
    try {
      result = await api().ai_stop(tab.ai.runGen > 0 ? tab.ai.runGen : tab.gen);   // 接続していないタブのアプリの操作は、欄の番号で止める（REQ-96）
    } catch (error) {
      result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    aiSay(tab, result.ok ? '中止しています（送信中のステップは結果を受信してから停止します。Ctrl+C は送信しません）' : result.message, !result.ok);
  };
  $('ai-stop').addEventListener('click', () => stopAi(current));
  $('ai-manual').addEventListener('click', async () => {
    const tab = current;
    if (tab === null || !tab.ai.running) return;
    let result;
    try {
      result = await api().ai_manual(tab.gen);
    } catch (error) {
      result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    aiSay(tab, result.ok ? '手動で操作に切り替えています（作業は終わりません。端末を操作したあと［AI に戻す］で同じ作業を続けます）' : result.message, !result.ok);
  });
  $('ai-resume').addEventListener('click', async () => {   // AI に戻す（REQ-86 決定4）：同じ作業を続ける。戻せない理由（入力途中の文字など）は Python が返す
    const tab = current;
    if (tab === null || !tab.ai.running || !tab.ai.humanTurn || tab.ai.resuming) return;
    tab.ai.resuming = true;
    renderAi();
    let result;
    try {
      result = await api().ai_resume(tab.gen);
    } catch (error) {
      result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    tab.ai.resuming = false;
    aiSay(tab, result.ok ? '' : (result.message || 'AI に戻せませんでした'), !result.ok);
    renderAi();
  });

  // ---- 音声入力（REQ-59。ADR-0032）
  // 依頼の入力欄の横のマイクのボタン。PartsPilot の音声入力（Python が子プロセスを窓に1つ持つ）があるときだけ出し、ready まで押せない。
  // 文字は、録音を始めたときのカーソルの位置に足すだけ（入力欄の値と textContent だけで行う）。**送らない**：依頼を始めるのは「始める」だけで、
  // このブロックから ai_start は呼ばない。端末（機器へ打つ所）には付けない：近道と Esc は、キーの出どころが端末の中なら何もしない（端末へのキーを横取りしない）。
  // Python から来る状態の知らせには通し番号 seq が付く。古い知らせは捨てる。
  const voiceButton = $('ai-voice');
  const VOICE_ACTIVE = ['recording', 'transcribing', 'correcting', 'cancelling'];
  const VOICE_STATE_TEXT = { recording: '録音中', transcribing: '文字起こし中', correcting: 'LLM で補正中', cancelling: '取り消し中' };
  const voice = {
    state: 'initial', available: false, ready: false, gen: null, mode: 'toggle', message: '', seq: 0,
    level: 0, startedAt: 0, timer: null, insertAt: 0, busy: false, starting: false, releasePending: false, holdByKey: false
  };
  const voiceActive = () => VOICE_ACTIVE.includes(voice.state);
  const fromTerminal = event => event.target instanceof Element && event.target.closest('#terminal') !== null;

  const stopVoiceTimer = () => {
    if (voice.timer !== null) {
      clearInterval(voice.timer);
      voice.timer = null;
    }
  };
  const startVoiceTimer = () => {
    // 経過の秒を描き直す。使えない理由は今のタブのものを渡す（空を渡すと、使えないタブでボタンが押せる形に戻る）
    if (voice.timer === null) voice.timer = setInterval(() => { if (current !== null && aiOpen) renderVoice(current, aiLocalProblem(current) || current.ai.unavailable); }, 250);
  };

  // 状態（ボタン・状態の行）を描く。録音中の音量の表示と経過の秒もここ。文字は textContent だけ
  const renderVoiceMeter = () => {
    $('ai-voice-meter-bar').style.width = `${Math.round(Math.min(1, Math.max(0, voice.level) * 3) * 100)}%`;
  };
  const renderVoice = (tab, problem) => {
    const ai = tab.ai;
    const mine = voice.gen === tab.gen && voiceActive();
    const recording = voice.state === 'recording' && mine;
    const appOnly = aiAppOnly(tab);   // 接続していないタブ（REQ-96）には、マイクを出さない（録音中の 250ms ごとの描き直しでも、見える形に戻さない）
    voiceButton.hidden = !voice.available;
    if (appOnly) voiceButton.hidden = true;
    const canStart = voice.state === 'idle' && !ai.running && !ai.busy && problem === '';
    voiceButton.disabled = !(canStart || recording);
    if (appOnly) voiceButton.disabled = true;
    voiceButton.classList.toggle('cp-ai-voice--recording', recording);
    voiceButton.classList.toggle('pilot-voice-button--recording', recording);   // 入力欄の枠の中のマイク（pilot.css の形）の録音中の赤
    voiceButton.setAttribute('aria-pressed', recording ? 'true' : 'false');
    let text = '';
    let isError = false;
    if (voice.available) {
      if (voice.state === 'starting') text = '音声入力を準備中です';
      else if (voice.state === 'crashed') {
        text = voice.message;
        isError = true;
      } else if (mine) text = VOICE_STATE_TEXT[voice.state];
      else if (voiceActive()) text = '別のタブで音声入力を使用中です';
      else if (ai.voiceNote !== '') {
        text = ai.voiceNote;
        isError = ai.voiceNoteError;
      }
    }
    const undo = voice.available && ai.voiceUndo !== null;
    $('ai-voice-status').hidden = text === '' && !undo;
    $('ai-voice-status').className = isError ? 'cp-ai-voice-status cp-ai-voice-status--error' : 'cp-ai-voice-status';
    $('ai-voice-text').textContent = text;
    $('ai-voice-dot').hidden = !recording;
    $('ai-voice-meter').hidden = !recording;
    $('ai-voice-seconds').textContent = recording ? `${Math.max(0, Math.floor((aiNow() - voice.startedAt) / 1000))} 秒` : '';
    $('ai-voice-undo').hidden = !undo;
    if (recording) renderVoiceMeter();
  };

  const applyVoiceView = view => {
    if (view === undefined || view === null || typeof view.state !== 'string') return;
    if (typeof view.seq === 'number') {
      if (view.seq < voice.seq) return;   // 古い知らせ（後から届いた、前の状態）は捨てる
      voice.seq = view.seq;
    }
    const before = voice.state;
    voice.state = view.state;
    voice.available = view.available === true;
    voice.ready = view.ready === true;
    voice.gen = typeof view.gen === 'number' ? view.gen : null;
    voice.mode = view.button_mode === 'hold' ? 'hold' : 'toggle';
    voice.message = typeof view.message === 'string' ? view.message : '';
    if (voice.state === 'recording') {
      if (before !== 'recording') {
        voice.startedAt = aiNow();
        voice.level = 0;
      }
      startVoiceTimer();
    } else {
      stopVoiceTimer();
      voice.startedAt = 0;
      voice.level = 0;
    }
    renderAi();
    voiceShowStatus(view);
  };

  const voiceOpen = async () => {
    let view;
    try {
      view = await api().voice_open();
    } catch (error) {
      return;   // 音声入力が使えない環境でも、AI の欄は今までどおり動く
    }
    applyVoiceView(view);
  };

  const voiceSay = (tab, text, isError) => {
    tab.ai.voiceNote = text;
    tab.ai.voiceNoteError = isError === true;
    if (tab === current) renderAi();
  };

  const voiceStart = async tab => {
    if (voice.busy || voice.state !== 'idle' || !voice.available) return false;
    const ai = tab.ai;
    if (ai.running || ai.busy || aiLocalProblem(tab) !== '' || ai.unavailable !== '' || aiAppOnly(tab)) return false;   // 接続していないタブでは録音しない（近道のキーでも）
    const field = $('ai-ask');
    voice.insertAt = typeof field.selectionStart === 'number' ? field.selectionStart : ai.draft.length;   // 録音を始めたときのカーソルの位置
    voice.busy = true;
    voice.starting = true;
    voice.releasePending = false;
    ai.voiceNote = '';
    ai.voiceUndo = null;
    ai.voicePending = null;
    let result;
    try {
      result = await api().voice_start(tab.gen);
    } catch (error) {
      result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    voice.busy = false;
    voice.starting = false;
    if (!result.ok) {
      voiceSay(tab, result.message || '録音を開始できませんでした', true);
      return false;
    }
    applyVoiceView(result);
    if (voice.releasePending) {   // 押している間だけ：始まる前に離された
      voice.releasePending = false;
      voiceStop(tab);
    }
    return true;
  };

  const voiceStop = async tab => {
    if (voice.busy || voice.state !== 'recording' || voice.gen !== tab.gen) return;
    voice.busy = true;
    let result;
    try {
      result = await api().voice_stop(tab.gen, tab.ai.profileId === '' ? null : tab.ai.profileId);
    } catch (error) {
      result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    voice.busy = false;
    if (!result.ok) {
      voiceSay(tab, result.message || '録音を停止できませんでした', true);
      return;
    }
    applyVoiceView(result);
    if (typeof result.notice === 'string' && result.notice !== '') voiceSay(tab, result.notice, false);   // 例：このフォルダは LLM を使えないので直していません
  };

  const voiceCancel = async tab => {
    let result;
    try {
      result = await api().voice_cancel(tab.gen);
    } catch (error) {
      return;
    }
    if (result.ok && result.cancelled === true) voiceSay(tab, '取り消しました', false);
  };

  const voiceToggle = tab => (voice.state === 'recording' && voice.gen === tab.gen ? voiceStop(tab) : voiceStart(tab));
  const voiceRelease = () => {   // 押している間だけ：離したら止める（始まる前に離されたときは、始まってすぐ止める）
    const tab = current;
    if (voice.mode !== 'hold' || tab === null) return;
    if (voice.starting) {
      voice.releasePending = true;
      return;
    }
    if (voice.state === 'recording' && voice.gen === tab.gen) voiceStop(tab);
  };

  voiceButton.addEventListener('click', () => {
    if (current !== null && voice.mode !== 'hold') voiceToggle(current);   // 押している間だけの形では、押す・離すで動かす
  });
  voiceButton.addEventListener('pointerdown', event => {
    if (voice.mode !== 'hold' || current === null || (event.button !== undefined && event.button !== 0)) return;
    voiceStart(current);
  });
  for (const type of ['pointerup', 'pointercancel', 'pointerleave']) voiceButton.addEventListener(type, voiceRelease);

  // 近道：Ctrl＋Shift＋Space（Mac も Ctrl）。Esc は取り消し。どちらも、キーの出どころが端末の中なら何もしない
  const isVoiceShortcut = event => event.ctrlKey === true && event.shiftKey === true && event.altKey !== true && event.metaKey !== true
    && (event.code === 'Space' || event.key === ' ');
  document.addEventListener('keydown', event => {
    const tab = current;
    if (tab === null || fromTerminal(event)) return;
    if (event.key === 'Escape') {
      if (voiceActive() && voice.gen === tab.gen) voiceCancel(tab);
      return;
    }
    if (!aiOpen || !isVoiceShortcut(event) || aiAppOnly(tab)) return;   // 接続していないタブには、音声入力が無い
    event.preventDefault();
    if (event.repeat === true) return;
    if (voice.mode === 'hold') {
      if (voice.state === 'idle') {
        voice.holdByKey = true;
        voiceStart(tab);
      }
    } else voiceToggle(tab);
  });
  document.addEventListener('keyup', event => {
    if (voice.holdByKey && (event.code === 'Space' || event.key === ' ' || event.key === 'Control' || event.key === 'Shift')) {
      voice.holdByKey = false;
      voiceRelease();
    }
  });
  window.addEventListener('blur', () => {
    if (voice.holdByKey) {
      voice.holdByKey = false;
      voiceRelease();
    }
  });

  // 部品から来た文字：録音を始めたときのカーソルの位置に足すだけ。直した文字が来たら、入力欄がその後書き換えられていないときだけ置き換える
  const voicePut = (tab, value) => {
    tab.ai.draft = value;
    if (tab === current) {
      const field = $('ai-ask');
      field.value = value;
      updateAiStart(tab);
    }
  };
  const voiceText = (tab, event) => {
    const ai = tab.ai;
    if (typeof event.text !== 'string' || event.text === '') return;
    const value = ai.draft;
    const at = Math.max(0, Math.min(voice.insertAt, value.length));
    const next = value.slice(0, at) + event.text + value.slice(at);
    ai.voicePending = event.correcting === true ? { start: at, text: event.text, value: next } : null;
    voice.insertAt = at + event.text.length;   // 次に届いた文字は、今の文字の後ろに足す（前に割り込まない）
    voicePut(tab, next);
    if (tab === current) {
      const field = $('ai-ask');
      const caret = at + event.text.length;
      try {
        field.selectionStart = caret;
        field.selectionEnd = caret;
      } catch (error) {
        // カーソルを動かせなくても、文字は入っている
      }
    }
    renderAi();
  };
  const voiceCorrected = (tab, event) => {
    const ai = tab.ai;
    const pending = ai.voicePending;
    ai.voicePending = null;
    if (pending === null) return;
    if (event.changed !== true || typeof event.text !== 'string' || event.text === '') {
      if (typeof event.rejected === 'string' && ai.voiceNote === '') voiceSay(tab, 'LLM による補正は使用していません（辞書による補正のみ）', false);
      return;
    }
    if (ai.draft !== pending.value) {   // その前に入力欄を書き換えていた：置き換えない
      voiceSay(tab, '入力欄が編集されたため、LLM による補正は反映していません', false);
      return;
    }
    const before = typeof event.before === 'string' && event.before !== '' ? event.before : pending.text;
    voicePut(tab, ai.draft.slice(0, pending.start) + event.text + ai.draft.slice(pending.start + pending.text.length));
    if (voice.insertAt >= pending.start + pending.text.length) voice.insertAt += event.text.length - pending.text.length;   // 置き換えで長さが変わった分、足す位置もずらす
    ai.voiceUndo = { start: pending.start, corrected: event.text, before };
    renderAi();
  };
  $('ai-voice-undo').addEventListener('click', () => {
    const tab = current;
    if (tab === null || tab.ai.voiceUndo === null) return;
    const ai = tab.ai;
    const undo = ai.voiceUndo;
    ai.voiceUndo = null;
    if (ai.draft.slice(undo.start, undo.start + undo.corrected.length) === undo.corrected) {
      voicePut(tab, ai.draft.slice(0, undo.start) + undo.before + ai.draft.slice(undo.start + undo.corrected.length));
      renderAi();
    } else voiceSay(tab, '入力欄が編集されているため、補正前には戻せません', true);
  });

  // Python から届く音声入力の知らせ（そのタブのもの）
  const receiveVoice = (tab, event) => {
    switch (event.type) {
      case 'voice_level':
        if (voice.state === 'recording' && voice.gen === tab.gen) {
          voice.level = typeof event.rms === 'number' ? event.rms : 0;
          if (tab === current && aiOpen) renderVoiceMeter();
        }
        return;
      case 'voice_text':
        voiceText(tab, event);
        return;
      case 'voice_corrected':
        voiceCorrected(tab, event);
        return;
      case 'voice_failed':
        tab.ai.voicePending = null;
        voiceSay(tab, typeof event.message === 'string' ? event.message : '音声入力でエラーが起きました', true);
        return;
      case 'voice_notice':
        voiceSay(tab, typeof event.message === 'string' ? event.message : '', false);
        return;
      default:
    }
  };

  // 設定の窓の「音声入力」タブの欄（REQ-81：AI タブから移した。保存した値・今使えるか・見つけた場所・部品の版）
  const voiceShowStatus = view => {
    if (view === undefined || view === null || view.found === undefined) return;
    let text = '';
    if (view.found !== null) {
      const found = view.found;
      const head = found.voice_serve === true ? '音声入力は使えます' : 'PartsPilot は見つかりましたが、音声入力が入っていません（PartsPilot で音声入力を追加してください）';
      text = `${head}（見つけた場所：${found.how_label}・${found.path}／PartsPilot のバージョン：${found.version || '不明'}／音声入力パーツのバージョン：${found.component_version || '不明'}）`;
    } else if (typeof view.status === 'string' && view.status !== '') text = view.status;
    else if (view.checked !== true) text = '確認中…';
    $('voice-status').textContent = text;
  };
  const voiceFill = view => {
    const settings = view.settings || {};
    $('voice-enabled').checked = settings.voice_enabled === true;
    $('voice-llm-correct').checked = settings.voice_llm_correct === true;
    $('voice-button-mode').value = settings.voice_button_mode === 'hold' ? 'hold' : 'toggle';
    $('voice-cli').value = typeof settings.voice_partspilot_cli === 'string' ? settings.voice_partspilot_cli : '';
    if (typeof view.engine_note === 'string') $('voice-engine-note').textContent = view.engine_note;
    voiceShowStatus(view);
    markClean('voice');   // 読み込んだ値を覚える（これと今の値を比べて、変えたタブに印を付ける）
  };
  const refreshVoiceStatus = async () => {   // 状態が変わったとき：保存前の入力は消さずに、今使えるかの行だけ読み直す
    const result = await callApi(() => api().voice_view(false), '');
    if (result.ok) voiceShowStatus(result);
  };
  const loadVoiceSettings = async () => {
    const result = await callApi(() => api().voice_view(true), '音声入力の設定を読めませんでした');
    if (!result.ok) {
      sayTo('voice-message', result.message, true);
      return;
    }
    voiceFill(result);
  };
  const voiceSnapshot = () => ({
    voice_enabled: $('voice-enabled').checked, voice_llm_correct: $('voice-llm-correct').checked,
    voice_button_mode: $('voice-button-mode').value, voice_partspilot_cli: $('voice-cli').value.trim()
  });
  registerSaver({
    key: 'voice', tab: 'voice', snapshot: voiceSnapshot,
    save: async values => {
      const result = await callApi(() => api().voice_settings_save(values));
      if (!result.ok) {
        sayTo('voice-message', result.message, true);
        return { ok: false, message: result.message };
      }
      sayTo('voice-message', '保存しました。動作中の音声入力を停止しました（AI アシスタントの欄を開くと、この設定で動作します）', false);
      voiceFill(result);
      applyVoiceView(result);
      if (aiOpen) voiceOpen();
      return { ok: true };
    }
  });
  $('voice-choose-cli').addEventListener('click', async () => {
    const result = await callApi(() => api().llm_choose_cli($('voice-cli').value));
    if (!result.ok) sayTo('voice-message', result.message, true);
    else if (result.path) {
      $('voice-cli').value = result.path;
      refreshDirtyMarks();   // 画面から入れた値は、入力の知らせが出ない
    }
  });

  // ---- 進捗の囲みの開け閉め（人が開け閉めしたら、それに従う。タブごとに覚える。REQ-77）
  $('ai-progress').addEventListener('toggle', () => {
    if (current !== null) current.ai.progressOpen = $('ai-progress').open;
  });

  // ---- 詳しいレポートの窓（REQ-86 決定2）：開く・閉じる・動かす・コピー・書き出し
  makeDialogMovable(aiReportDialog, $('ai-report-titlebar'), $('ai-report-maximize'));
  $('ai-report-open').addEventListener('click', () => {
    if (current !== null && current.ai.outcome !== null) openAiReport(current, 'current');
  });
  $('ai-report-close').addEventListener('click', () => aiReportDialog.close());
  aiReportDialog.addEventListener('close', () => { aiReportView = null; });
  $('ai-answer-copy').addEventListener('click', async () => {
    const tab = current;
    if (tab === null || tab.ai.outcome === null) return;
    const button = $('ai-answer-copy');
    let label = 'コピーしました';
    try {
      await navigator.clipboard.writeText(tab.ai.reportText || tab.ai.answerLines.join('\n'));
    } catch (error) {
      label = 'コピーできませんでした';
    }
    button.textContent = label;
    setTimeout(() => { button.textContent = 'コピー'; }, 1500);
  });
  $('ai-report-copy').addEventListener('click', () => {
    if (aiReportView === null) return;
    const view = aiReportView.view.latest === true ? aiCurrentView(aiReportView.tab.ai) : aiReportView.view;
    if (!view.report_text) return;
    const say = (text, isError) => {
      $('ai-report-message').textContent = text;
      $('ai-report-message').className = isError ? 'cp-prompt-line cp-cred-message-error' : 'cp-prompt-line';
    };
    copyReportText(view.report_text, say);
  });
  $('ai-report-export').addEventListener('click', async () => {
    if (aiReportView === null || aiReportView.view.latest !== true) return;   // 書き出せるのは、Python が持っている今の報告だけ
    const tab = aiReportView.tab;
    if (tab.ai.reportText === '') return;
    let result;
    try {
      result = await api().ai_report_export(tab.gen);
    } catch (error) {
      result = { ok: false, message: '内部エラー：画面とアプリ本体の通信に失敗しました' };
    }
    $('ai-report-message').textContent = !result.ok ? result.message : result.saved ? `保存しました：${result.file}` : '';
  });

  // 利用者が打った文を吹き出しに出す文字（REQ-105）：見えない文字・見え方がだまされる文字（制御・書式・行区切り・段落区切り・対になっていないサロゲート・ASCII の空白以外の空白）を
  // \xNN・\uNNNN にする（本体の shown_own と同じ考え）。改行・タブ・全角の空白はそのまま残す。CRLF は LF にそろえる。切り詰めない
  const ownText = text => String(text).replace(/\r\n/g, '\n').replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}\p{Cs}\p{Zs}]/gu, ch => {
    if (ch === '\n' || ch === '\t' || ch === ' ' || ch === '　') return ch;
    const code = ch.codePointAt(0);
    const hex = code.toString(16);
    if (code < 0x100) return `\\x${hex.padStart(2, '0')}`;
    return code <= 0xFFFF ? `\\u${hex.padStart(4, '0')}` : `\\U${hex.padStart(8, '0')}`;
  });
  // 今の依頼の吹き出しの文：貼り付けた一覧があるとき（pasted_lines が 1 以上）は、送ったときの入力欄の文を全部そのまま出す（REQ-105。「貼り付けた一覧：N 行」に置き換えない）。
  // 本文は本体から送り返さない（画面が、送るときに覚えた sentText を使う。メモリの中だけ）。一覧が無い知らせ・sentText が無いときは、本体が送る依頼の文
  const appUserText = (event, ai) => {
    const lines = Number.isInteger(event.pasted_lines) && event.pasted_lines > 0 ? event.pasted_lines : 0;
    const ask = typeof event.ask === 'string' ? event.ask : '';
    return lines > 0 && typeof ai.sentText === 'string' && ai.sentText !== '' ? ownText(ai.sentText) : ask;
  };

  // ---- Python から届く AI の知らせ
  const receiveAi = (tab, event, ai = tab.ai) => {   // ai：切断前の作業の終わりの知らせは、その作業の状態へ書く（今の接続の状態ではなく。REQ-93）
    switch (event.type) {
      case 'ai_app_started':   // アプリの操作の依頼が始まった（REQ-96）：前の依頼を積み、今の依頼の吹き出しを出す。行った操作は ai_app_line で1行ずつ届く
        stackPreviousTurn(ai);
        Object.assign(ai, { running: true, appRunning: true, appDone: false, appLines: [], appRegistered: [], runGen: event.gen, steps: [], state: null, ask: null, handover: null, wait: null,
          outcome: null, reportText: '', taskId: event.task_id, destination: event.destination || '', profileName: event.profile || ai.profileName, targetsText: '',
          requestNotice: '', shell: null, hop: null, hopNote: '', userText: appUserText(event, ai), sentText: '', answerLines: [], statusDetail: null, callsLine: '', notes: [], notices: [],
          humanTurn: false, resuming: false, unfinishedTurn: null, previous: null, stoppedSeen: true, message: '', messageError: false });
        aiChatPinned = true;
        break;
      case 'ai_app_line':   // 行った操作・断った理由・つながらなかった理由（1行ずつ。文字として出す）
        ai.appLines.push({ text: String(event.text), level: event.level === 'warning' || event.level === 'error' ? event.level : 'info' });
        aiChatPinned = true;
        break;
      case 'ai_app_registered':   // 機器の一覧を登録した（REQ-97）：台数・作ったフォルダ・LLM の注意書き・［元に戻す］を、会話に出す
      case 'ai_app_changed':   // 機器・フォルダを編集・複製・移動・削除した（REQ-98）：行った変更・変わった所・［元に戻す］（同じ部品）
        ai.appRegistered.push(rememberUndo(registeredEntry(event)));
        aiChatPinned = true;
        break;
      case 'ai_app_settings':   // 登録コマンド・表示・接続とログの既定値を保存した（REQ-99）：表示・接続の欄の初めの値をすぐ入れ替え、変えた行と「戻せません」を会話に出す（同じ部品。［元に戻す］は出さない）
        if (event.display !== null && typeof event.display === 'object') applyDisplay(event.display);   // 開いている全部のタブにすぐ効かせる
        if (event.comfort_extra !== null && typeof event.comfort_extra === 'object') applyConnectDefaults(event.comfort_extra);   // 接続の欄の初めの値
        ai.appRegistered.push(registeredEntry(event));
        aiChatPinned = true;
        break;
      case 'ai_app_answer':   // 使い方の質問の答え（REQ-99）：文字（textContent）だけで出す。HTML にしない。もとにした節の題を添える
        ai.appRegistered.push(answerEntry(event));
        aiChatPinned = true;
        break;
      case 'ai_app_protected_confirm':   // 登録に、保護された設定の確認が要る（REQ-97）：新しい窓は作らず、今の取り込みと同じ確認の窓を開く（「変更する」を押したときだけ書かれる）
        if (event.result !== null && typeof event.result === 'object' && Array.isArray(event.result.lowerings)) {
          openProtect(event.result, (text, isError) => aiSay(tab, text, isError), result => afterEdit(result));
        } else {
          aiSay(tab, '保護された設定の確認を開けませんでした', true);
        }
        break;
      case 'ai_app_draft':   // 「つないで、ログの残り容量を調べて」：つないだタブの入力欄に調査の文を入れて止まる（送信は人が押す）
        ai.draft = String(event.text);
        break;
      case 'ai_app_finished':
        Object.assign(ai, { running: false, appRunning: false, appDone: true, runGen: 0, ask: null, wait: null });
        if (tab.appPane !== null && tab.appPane === event.gen) {
          forgetAppPane(tab);   // 欄の番号の役目は、この依頼で終わり（つないだタブは、これからは接続の通し番号で呼ぶ）
          ai.attachments = [];   // 欄の番号で預けた資料も、番号と一緒に捨てられた（REQ-97）
        }
        break;
      case 'ai_started':
        stackPreviousTurn(ai);
        Object.assign(ai, { running: true, steps: [], state: null, ask: null, handover: null, wait: null, outcome: null, reportText: '',
          taskId: event.task_id, notices: [...event.notices, ...event.warnings], destination: event.destination, profileName: event.profile,
          targetsText: event.targets_text || '', requestNotice: '', shell: null, hop: null, hopNote: '',
          conversationId: event.conversation_id || ai.conversationId, userText: event.ask || '', sentText: '', answerLines: [], statusDetail: null, callsLine: '', notes: [],
          humanTurn: false, resuming: false, unfinishedTurn: null, previous: null,
          progressOpen: true, focusStep: 0, detailOpen: true,   // REQ-77：始めると進捗を開く
          stoppedSeen: true, message: '', messageError: false, marks: ai.marks });
        aiChatPinned = true;
        break;
      case 'ai_progress':
        if (event.section === 'ai_hop') {   // 乗り込みの様子（状態の帯に並べる文。REQ-65）
          // REQ-67：登録の経路では届かなかった注記は、続く「乗り込み中」で置き換えず、戻る・失敗・見失うまで残す
          if (event.phase === 'fallback') ai.hopNote = event.lines.join(' ');
          else ai.hop = event;
          if (event.phase === 'left' || event.phase === 'failed' || event.phase === 'lost') ai.hopNote = '';
        }
        else if (event.section === 'ai_shell') ai.shell = event;   // AI 用のシェルの様子（状態の帯に並べる文。承認の段階などの本体は置き換えない。REQ-63）
        else if (event.section === 'state') {
          ai.state = event;
          if (typeof event.calls_line === 'string' && event.calls_line !== '') ai.callsLine = event.calls_line;   // 状況の行の「呼び出し N 回（今月 M／上限）」（REQ-86）
        }
        else if (event.section === 'request') ai.requestNotice = event.notice || '';   // 変更の依頼と整理したとき、「この AI は調べるだけで、変更はしません…」を最初に出す（REQ-83）
        else if (event.section === 'progress' && (event.kind === 'substituted' || event.kind === 'ai_question' || event.kind === 'rag')) {
          ai.steps.push(event);   // 決めたプロファイルへ送れないので、主のプロファイルで代わりに呼んだ知らせ（REQ-57）・AI の質問と答え（REQ-73）。「進み具合」の欄に、手の番号なしの行で出す
        } else if (event.section === 'progress') {
          ai.steps.push(event);
          ai.handover = null;
        }
        break;
      case 'ai_ask':
        ai.ask = event;
        ai.wait = null;
        ai.message = '';
        break;
      case 'ai_ask_close':
        if (ai.ask !== null && ai.ask.id === event.id) ai.ask = null;
        break;
      case 'ai_handover':
        ai.handover = event;
        break;
      case 'ai_wait':
        ai.wait = event.remaining;
        break;
      case 'ai_wait_done':
        ai.wait = null;
        break;
      case 'ai_human_turn':   // 人の番（REQ-86 決定4）：始まったら［手動で操作］を［AI に戻す］に替える。戻った・終わったら元に戻す。文は会話の欄の知らせ
        ai.humanTurn = event.phase === 'start';
        ai.resuming = false;
        if (event.text) ai.notes.push({ level: 'info', text: String(event.text) });
        break;
      case 'ai_notice':   // 会話の欄の知らせ（承認モードが途中で変わった・人が打ったコマンドを渡した・機器が変わって新しい会話にした など）
        if (event.text) ai.notes.push({ level: event.level === 'warning' ? 'warning' : 'info', text: String(event.text) });
        break;
      case 'ai_finished':
        Object.assign(ai, { running: false, ask: null, wait: null, outcome: event.outcome, reportText: event.report_text,
          answerLines: Array.isArray(event.answer_lines) ? event.answer_lines.map(String) : [],
          statusDetail: Array.isArray(event.status_detail) ? event.status_detail : null,
          conversationId: event.conversation_id || ai.conversationId, humanTurn: false, resuming: false,
          progressOpen: false,   // REQ-77：終わったら進捗を畳み、レポートを先に見せる（その後に人が開ければ、それに従う）
          stoppedSeen: aiOpen && tab === current && ai === tab.ai });
        if (!tab.connected || ai !== tab.ai) ai.message = '';   // 「調査を終わらせています」を消す
        break;
      default:
        return;
    }
    renderAi();
    renderTabs();
  };

  // ---- AI の欄から頼まれた操作（REQ-96。ADR-0046 決定1・2）：Python が確かめた操作を、画面の今の関数で行う（別の道は作らない）。
  // タブの切り替えは activate、機器一覧の絞り込みは device-filter に入れて loadDevices、接続は一括接続と同じ（1台ごとに新しいタブ。今のタブが空ならそこ）、
  // 再接続は reconnectTab、もう1つ開くは「同じ設定でもう1本」と同じ処理。接続・再接続・もう1つ開くは、頼みの印（appRequest）を付けて、結果を Python の依頼に答えてもらう。
  // ホストキーの確認・認証の入力は、今までどおりそのタブで人が行う（AI は答えない）
  const APP_SCREEN_SETTINGS_TABS = ['display', 'connect', 'credentials', 'commands', 'log', 'safety', 'ai', 'storage', 'update'];   // open_screen が開ける設定のタブ（index.html の data-settings-tab。Python の SETTINGS_TABS と同じ）
  const appDo = event => {
    const id = typeof event.id === 'string' && event.id !== '' ? event.id : null;
    switch (event.op) {
      case 'switch_tab': {
        const tab = tabByGen.get(event.gen);
        if (tab !== undefined && !tab.closed) activate(tab);
        break;
      }
      case 'filter_devices':
        $('device-filter').value = typeof event.query === 'string' ? event.query : '';
        loadDevices();
        break;
      case 'connect': {
        if (typeof event.name !== 'string' || id === null) break;
        const tab = tabForNewConnection();
        tab.appRequest = id;
        connectTab(tab, { device_name: event.name }, null);   // 機器の設定は、Python が devices.json を読み直して決める（機器一覧のダブルクリックと同じ）
        break;
      }
      case 'reconnect': {
        const tab = tabByGen.get(event.gen);
        if (tab === undefined || tab.closed || tab.request === null || tab.busy || tab.keyConfirm !== null || id === null) break;
        tab.appRequest = id;
        reconnectTab(tab, tab.request);
        break;
      }
      case 'open_again': {
        const source = tabByGen.get(event.gen);
        if (source === undefined || source.closed || source.request === null || id === null) break;
        const tab = addTab();   // 新しいタブで、同じ設定（パスワードは持たないので、要るときは小さな窓で聞く）
        tab.appRequest = id;
        connectTab(tab, source.request, null);
        break;
      }
      case 'open_screen': {   // 画面を開くだけ（REQ-99。区分 D）：値は何も変えない。開く先は決まった名前の一覧だけを受ける（知らない名前は何もしない）。ほかの窓が開いているときは重ねて開かない
        const target = typeof event.target === 'string' ? event.target : '';
        if (target === 'none' || anyDialogOpen()) break;
        if (APP_SCREEN_SETTINGS_TABS.includes(target)) {
          openSettingsOn(target);
        } else if (target === 'folder') {
          if (typeof event.folder === 'string' && event.folder !== '') openFolderSettings(event.folder);
        }
        // 'ai_stage'（承認モード）は、画面の部品を動かさない（入力の位置も動かさない）。押す場所は、会話に出す案内の文だけで伝える
        break;
      }
      default:
        break;
    }
  };

  // ---------------------------------------------------------------- Python→画面

  const receive = event => {
    if (event.type === 'open_settings') {   // ウィンドウのメニュー「設定の入出力」から（Mac。REQ-32）：設定の画面の「保存モード」のタブを開く
      if (anyDialogOpen()) return;   // ほかの画面を開いている間は、重ねて開かない
      openStorage().then(() => $(event.tab === 'import' ? 'storage-import-file' : 'storage-export-file').focus());
      return;
    }
    if (event.type === 'llm_check_done') {   // 設定の窓の「AI 接続テスト」の結果（REQ-57）
      llmCheckDone(event);
      return;
    }
    if (event.type === 'voice_state') {   // 音声入力の状態が変わった（準備中・待ち・録音中・文字にしている・直している・落ちた。REQ-59）
      applyVoiceView(event);
      if (settingsDialog.open) refreshVoiceStatus();
      return;
    }
    if (event.type === 'update_progress' || event.type === 'update_ready' || event.type === 'update_failed' || event.type === 'update_cancelled') {
      updateReceive(event);   // 設定の「更新」タブの［更新する］（REQ-90）：進み具合・確認の画面・止めた理由
      return;
    }
    if (event.type === 'storage_state') {   // 設定の覚え方（REQ-33）：状態が変わった（書き戻せなかった・書き戻した など）
      renderStorage(event.storage);
      return;
    }
    if (event.type === 'storage_closing') {   // ②を閉じようとした：最新の中身を書き出したことを知らせる
      showClosing(event);
      return;
    }
    if (event.type === 'ai_stage_changed') {   // 承認モードが変わった（REQ-86）：全部のタブの枠とタイトルの印・AI の欄の選択を直す
      stageChanged(event.stage, event.label);
      return;
    }
    if (event.type === 'ai_app_do') {   // AI の欄から頼まれたタブの切り替え・絞り込み・接続・再接続・もう1つ開く（REQ-96）：タブに属さない知らせ
      appDo(event);
      return;
    }
    if (event.type === 'ai_open_tab') {   // AI が新しいタブを開く（REQ-67）：タブに属さない知らせ
      openTabForAi(event);
      return;
    }
    if (event.type === 'prompt') {
      promptQueue.push(event);
      showNextPrompt();
      return;
    }
    if (event.type === 'prompt_close') {
      dropPrompt(event.id);
      return;
    }
    if (deadGens.has(event.gen)) {
      receiveAiTail(event);   // 切る前に動いていた AI の作業の、終わりの知らせだけ。ほかは捨てる
      return;
    }
    const tab = tabByGen.get(event.gen);
    if (tab === undefined) {
      holdEarly(event);   // 接続の結果より先に届いた知らせ。結びつかないまま残った分は捨てる
      return;
    }
    switch (event.type) {
      case 'output':
        tab.terminal.write(promptColorize(tab, event.text), () => {   // 色を付けるのは、表示用の文字だけ（REQ-82 件33）
          markDrawn(event.gen, event.chars);
          if (typeof event.end === 'number') recordLogMark(tab, event.end);   // 受け取った文字の通し番号と、端末の表示の行の対応（「端末のこの位置へ」。REQ-45）
        });
        break;
      case 'closed':
      {
        const working = aiWorking(tab);
        settleTab(tab);
        tab.status = '未接続';
        if (event.close_tab === true && !working) {   // 機器の側から切られ、閉じてよいとき（Python が決めた印。REQ-31）。端末ログは Python が閉じて残している
          closeTab(tab);
          break;
        }
        if (event.reason === 'disconnected') {
          tab.terminal.write('\r\n[切断]\r\n');
          showBand(tab, 'warning', [event.message || '接続が切断されました'], 'closed');
        }
        render();
        break;
      }
      case 'notice':
        // 機器一覧で名前を変えた機器（REQ-28）：このタブの「つなぎ直し」「同じ設定でもう1本」は、新しい名前で機器を選ぶ
        if (event.renamed_to && tab.request !== null && typeof tab.request.device_name === 'string'
            && tab.request.device_name.toLowerCase() === String(event.device).toLowerCase()) {
          tab.request = { ...tab.request, device_name: event.renamed_to };
        }
        showBand(tab, event.level === 'error' ? 'error' : 'warning', [event.message], event.code);
        break;
      case 'log_recovered':
        if (event.raw_log !== undefined) setLogNames(tab, event.raw_log, event.events_log);
        if (tab.band !== null && tab.band.code === 'log_write_failed') hideBand(tab);
        break;
      case 'log_state':   // 端末ログの状態が変わった（人が止めた・再開・切り替え・書けなくなった・書けるようになった。REQ-31）
        applyLogView(tab, event);
        break;
      case 'title':
        setTitle(tab, event.title);
        if (typeof event.lowered === 'string') {   // 安全の設定を保存した後の、下げた設定の印の作り直し（枠の印も直す。2026-12-08）
          tab.lowered = event.lowered;
          renderTabs();
          if (tab === current) setWindowTitle();
        }
        tab.aiTurn = event.ai_turn === true;   // AI の番の間だけ、端末の枠に「AI が打っています」（REQ-45）
        if (tab === current) render();
        break;
      case 'ai_borrowed':   // AI が使用中の帯（REQ-67）：AI が使っている間だけ出し、返したら消す。タブは残る
        tab.borrowed = event.active === true;
        tab.borrowedFrom = event.origin_device || '';
        render();
        break;
      case 'ai_tab_notice':   // AI が開いたタブの帯に出す文（失敗の理由・AI 用のシェルを抜けられなかったこと）
        showBand(tab, event.level === 'error' ? 'error' : 'warning', [event.text], 'ai_tab_notice');
        break;
      case 'ai_tab_closed':   // 名前が合わなかったので、AI が開いたタブを閉じる
        closeTab(tab);
        break;
      case 'privileged':
        privQueue.push({ tab, gen: event.gen, id: event.id });
        showNextPriv();
        break;
      case 'privileged_close':
        dropPriv(event.gen, event.id);
        break;
      case 'registered':   // 登録コマンドの始まり・終わり・止まり。送っている間は帯に中止の2つのボタンを出す
        tab.sending = event.running === true;   // 始まりで立て、終わり・止まりで外す
        tab.sendingText = event.message;
        if (event.running) showBand(tab, 'info', [event.message], 'registered');
        else showBand(tab, event.level === 'info' ? 'info' : 'warning', [event.message], 'registered_done');
        break;
      case 'ai_started':   // AI に頼む欄（REQ-45）
      case 'ai_progress':
      case 'ai_ask':
      case 'ai_ask_close':
      case 'ai_handover':
      case 'ai_wait':
      case 'ai_wait_done':
      case 'ai_human_turn':
      case 'ai_notice':
      case 'ai_finished':
      case 'ai_app_started':   // アプリの操作の依頼（REQ-96）：始まり・1行ずつの結果・つないだタブの入力欄へ入れる調査の文・終わり
      case 'ai_app_line':
      case 'ai_app_registered':   // 機器の一覧の一括登録（REQ-97）：登録したことの知らせ・保護された設定の確認
      case 'ai_app_changed':   // 機器一覧の編集・複製・移動・削除・フォルダの操作（REQ-98）：変更したことの知らせ
      case 'ai_app_settings':   // 登録コマンド・表示・接続とログの既定値を保存した知らせ（REQ-99）
      case 'ai_app_answer':   // 使い方の質問の答え（REQ-99）
      case 'ai_app_protected_confirm':
      case 'ai_app_draft':
      case 'ai_app_finished':
        receiveAi(tab, event);
        // AI が機器一覧を変えたら（登録・編集・戻す）、機器一覧を描き直す（2026-12-08：窓が前に来るまで、作ったフォルダ・登録した機器が出なかった）
        if (event.type === 'ai_app_registered' || event.type === 'ai_app_changed' || event.type === 'ai_app_finished') loadDevices();
        break;
      case 'voice_level':   // 音声入力（REQ-59）：音量・文字・直した文字・失敗・知らせ
      case 'voice_text':
      case 'voice_corrected':
      case 'voice_failed':
      case 'voice_notice':
        receiveVoice(tab, event);
        break;
    }
  };

  // 修飾キーの書き分け（REQ-70）：Mac は ⌘、Windows などは Ctrl。HTML には Ctrl と書いておき（cp-mod-key）、Mac のときだけ ⌘ に書き換える。
  // 「Mac の Cmd+C・Cmd+V は…」の文（cp-mac-only）は Mac のときだけ出す
  const applyPlatform = platform => {
    const mac = platform === 'mac';
    for (const element of document.querySelectorAll('.cp-mod-key')) element.textContent = mac ? '⌘' : 'Ctrl';
    for (const element of document.querySelectorAll('.cp-mac-only')) element.hidden = !mac;
  };

  // ---- 起動の絵（REQ-76）：キャラクターがオンのときだけ、最初の起動の情報を受けたあとに1回、短く重ねる。
  // 押すと消える。キーを押しても消えるが、そのキーは止めない（下の画面へそのまま通す）。1.2 秒で消える。絵は飾り
  const SPLASH_MS = 1200;
  const showSplash = () => {
    const splash = $('cp-splash');
    let timer = null;
    const hide = () => {
      if (timer !== null) clearTimeout(timer);
      timer = null;
      splash.hidden = true;
      document.removeEventListener('keydown', hide, true);
      splash.removeEventListener('click', hide);
    };
    splash.hidden = false;
    splash.addEventListener('click', hide);
    document.addEventListener('keydown', hide, true);   // 捕まえるが、止めない（stopPropagation・preventDefault を呼ばない）
    timer = setTimeout(hide, SPLASH_MS);
  };

  // ---- 設定の窓の「更新」タブと、起動時の新しい版の帯（REQ-89・REQ-90）。新しい版が公開されているかを確認し、配布版では［更新する］で
  // 取ってくる・署名を確認する・入れ替える。結果の文・変更の内容・進み具合・確認の画面の文は textContent で入れる（HTML としては読まない）。
  // チェックは、まとめた［保存］に乗る（comfort_save）。［更新する］は、確認の結果が「新しい版がある」で、配布版（source でない）のときだけ出す
  let updateChecking = false;
  let updateIsSource = true;   // ソースから動かしているか（settings_view の update.source）。配布版でないときは［更新する］を出さない
  let updateWorking = false;   // 取ってくる・確認する・入れ替えるの最中（［更新を確認］と［更新する］を押せなくする）
  const updateSay = (text, isError = false) => sayTo('update-result', text, isError);
  const updateSetWorking = working => {
    updateWorking = working;
    $('update-check').disabled = working || updateChecking;
    $('update-start').disabled = working;
    $('update-cancel').hidden = !working;
  };
  const updateFill = view => {
    $('update-current').textContent = typeof view.version === 'string' ? view.version : '';
    updateIsSource = view.source !== false;
    $('update-source-note').hidden = view.source !== true;
    $('update-auto').checked = view.auto_update_check === true;
  };
  const updateSnapshot = () => ({ auto_update_check: $('update-auto').checked });
  registerSaver({
    key: 'update', tab: 'update', snapshot: updateSnapshot,
    save: async values => {
      const result = await callApi(() => api().comfort_save({ auto_update_check: values.auto_update_check === true }), '更新の設定を保存できませんでした');
      if (!result.ok) {
        updateSay(result.message, true);
        return { ok: false, message: result.message };
      }
      return { ok: true };
    }
  });
  $('update-check').addEventListener('click', async () => {
    if (updateChecking) return;
    updateChecking = true;
    $('update-check').disabled = true;
    $('update-notes').hidden = true;
    $('update-notes').textContent = '';
    $('update-start').hidden = true;
    $('update-open-releases').hidden = true;
    updateSay('確認しています…');
    try {
      const result = await callApi(() => api().update_check(), '確認できませんでした');
      if (!result.ok) {
        updateSay(result.message || '確認できませんでした', true);
      } else if (result.state === 'newer' && typeof result.latest === 'string') {
        const date = typeof result.published === 'string' && result.published !== '' ? `（${result.published} 公開）` : '';
        updateSay(`新しい版 ${result.latest} があります${date}`);
        if (typeof result.notes === 'string' && result.notes !== '') {
          $('update-notes').textContent = result.notes;
          $('update-notes').hidden = false;
        }
        $('update-open-releases').hidden = false;
        $('update-start').hidden = updateIsSource;   // 配布版だけ。ソースからのときは出さない
      } else if (result.state === 'latest') {
        updateSay('最新の版です');
      } else {
        updateSay(typeof result.reason === 'string' && result.reason !== '' ? result.reason : '確認できませんでした', true);
      }
    } finally {
      updateChecking = false;
      $('update-check').disabled = updateWorking;
    }
  });
  // ［更新する］（REQ-90）：押すと Python が取ってくる・署名と SHA-256 を確認する・展開する。進み具合は Python からの知らせ（update_progress）で出し、
  // 終わると確認の画面（update_ready）。止まったときは理由（update_failed）を出して何も入れ替えない
  const updateConfirmDialog = $('update-confirm-dialog');
  $('update-start').addEventListener('click', async () => {
    if (updateWorking || updateIsSource) return;
    updateSetWorking(true);
    updateSay('更新の準備をしています…');
    const result = await callApi(() => api().update_start(), '更新を始められませんでした');
    if (!result.ok) {
      updateSay(result.message || '更新を始められませんでした', true);
      updateSetWorking(false);
    }
  });
  $('update-cancel').addEventListener('click', async () => {
    $('update-cancel').disabled = true;
    await callApi(() => api().update_cancel(), 'やめられませんでした');
    $('update-cancel').disabled = false;
  });
  const updateReceive = event => {
    if (event.type === 'update_progress') {
      if (typeof event.text === 'string') updateSay(event.text);
      return;
    }
    if (event.type === 'update_ready') {
      $('update-confirm-text').textContent = typeof event.text === 'string' ? event.text : '';
      const list = $('update-confirm-lines');
      list.textContent = '';
      for (const line of Array.isArray(event.lines) ? event.lines : []) {
        const item = document.createElement('li');
        item.textContent = String(line);
        list.append(item);
      }
      $('update-confirm-yes').textContent = typeof event.yes === 'string' && event.yes !== '' ? event.yes : '入れ替える';
      $('update-confirm-no').textContent = typeof event.no === 'string' && event.no !== '' ? event.no : 'やめる';
      updateSay('入れ替えの準備ができました');
      $('update-confirm-yes').disabled = false;
      if (!updateConfirmDialog.open) updateConfirmDialog.showModal();
      $('update-confirm-no').focus();
      return;
    }
    if (event.type === 'update_failed') {
      updateSay(typeof event.message === 'string' && event.message !== '' ? event.message : '更新を始められませんでした', true);
      updateSetWorking(false);
      return;
    }
    if (event.type === 'update_cancelled') {
      updateSay('更新をやめました');
      updateSetWorking(false);
    }
  };
  const updateAnswer = async yes => {
    $('update-confirm-yes').disabled = true;
    if (updateConfirmDialog.open) updateConfirmDialog.close();
    const result = await callApi(() => api().update_answer(yes), '更新を始められませんでした');
    if (!result.ok) {
      updateSay(result.message || '更新を始められませんでした', true);
      updateSetWorking(false);
    } else if (yes) {
      updateSay('CommandPilot を閉じて入れ替えます…');   // この後、今の版は閉じ、新しい版が開く
    } else {
      updateSay('更新をやめました');
      updateSetWorking(false);
    }
  };
  $('update-confirm-yes').addEventListener('click', () => updateAnswer(true));
  $('update-confirm-no').addEventListener('click', () => updateAnswer(false));
  updateConfirmDialog.addEventListener('cancel', event => {   // Esc は［やめる］と同じ（入れ替えない）
    event.preventDefault();
    updateAnswer(false);
  });
  $('update-open-releases').addEventListener('click', async () => {
    const result = await callApi(() => api().update_open_releases(), 'ページを開けませんでした');
    if (!result.ok) updateSay(result.message || 'ページを開けませんでした', true);
  });
  // 起動時の確認（設定がオンのときだけ Python が確認する。画面ができてから聞きに行く）。新しい版があるときだけ帯を出す。確認できなかったときは何も出さない
  let updateNoticeShown = false;   // 起動時の結果（更新しました・更新できなかった）を帯に出した。出したときは、新しい版の知らせで上書きしない（REQ-90）
  const runStartupUpdateCheck = async () => {
    let result;
    try {
      result = await api().update_startup_check();
    } catch (error) {
      return;
    }
    if (!result || result.ok !== true || result.state !== 'newer' || typeof result.latest !== 'string' || result.latest === '') return;
    if (updateNoticeShown) return;   // 更新の結果の知らせを残す（新しい版は［更新を確認］で分かる）
    $('update-banner-text').textContent = `新しい版 ${result.latest} があります`;
    $('update-banner-open').hidden = false;
    $('update-banner').hidden = false;
  };
  // 入れ替えた後の初めての起動（REQ-90）：「X.Y.Z に更新しました」・「更新できなかったので…」を1回だけ、同じ帯に出す（［更新…］は出さない）。
  // 画面が読み終わってから Python に聞く（Python からの知らせは、画面ができる前だと消えるため）
  const runUpdateLaunchNotice = async () => {
    let result;
    try {
      result = await api().update_launch_notice();
    } catch (error) {
      return;
    }
    if (!result || result.ok !== true || !result.notice || typeof result.notice.text !== 'string' || result.notice.text === '') return;
    updateNoticeShown = true;
    $('update-banner-text').textContent = result.notice.text;
    $('update-banner-open').hidden = true;
    $('update-banner').hidden = false;
  };
  $('update-banner-open').addEventListener('click', () => openSettingsOn('update'));
  $('update-banner-close').addEventListener('click', () => { $('update-banner').hidden = true; });   // その起動の間は隠す（確認は起動に1回だけ）

  window.commandpilot = { receive(event) { receive(event); } };

  window.addEventListener('pywebviewready', async () => {
    if (current !== null) fit(current);
    $('host').focus();
    try {
      const info = await api().app_info();
      applyDisplay(info.display);   // 表示とキー（REQ-27）。新しいタブも、この値で作る
      if (display.character === true) showSplash();   // キャラクター（REQ-76）：オンのときだけ、起動の絵を1回
      applyPlatform(info.platform);   // ⌘ と Ctrl の書き分け（REQ-70）
      // REQ-30：接続の欄の「詳細設定」の初めの値と、覚えておいた機器一覧の幅（0 は既定）
      applyConnectDefaults(info.comfort_extra);
      applyPaneWidth(info.comfort_extra.devices_pane_width, { min: info.comfort_extra.pane_width_min, max: info.comfort_extra.pane_width_max });
      renderStorage(info.storage);   // 設定の覚え方（REQ-33）：②の起動の窓・書き戻していない帯
      if (!info.can_connect) {
        canConnect = false;
        if (current !== null) {
          showBand(current, 'error', [`設定ファイルを読み込めないため、接続できません：${info.config_error}`], 'config_error');
        }
        render();
      }
      // 設定ファイルが手で書き換えられていた（REQ-25）：画面で確かめるまで、下げた値は効いていない
      const notes = [];
      if (info.manual_edit_count > 0) {
        notes.push('設定ファイルが手動で編集されています。画面で確認するまで、下げた値は適用されていません（最後に画面で保存した値で動作しています）');
      }
      if (info.audit_problem) notes.push(info.audit_problem);
      if (info.detection_error) notes.push(info.detection_error);
      if (notes.length > 0 && info.can_connect && current !== null) showBand(current, 'warning', notes, 'manual_edit', { settings: true });
      $('settings-open').textContent = info.manual_edit_count > 0 ? `設定（確認待ち ${info.manual_edit_count}）` : '設定';
    } catch (error) {
      if (current !== null) showBand(current, 'error', ['起動情報を読み込めませんでした'], 'app_info_failed');
    }
    loadDevices();
    setWindowTitle();
    refreshRecovery();   // 再起動の後：終わっていない AI の作業の記録があれば、知らせの帯を出す（続きからは動かさない。REQ-45）
    // REQ-90：入れ替えた後の初めての起動なら、結果を先に1回出す。起動時の確認（REQ-89）は、その後に行い、結果を出したときは帯を上書きしない
    runUpdateLaunchNotice().then(runStartupUpdateCheck);   // 待たない。どちらも失敗は握りつぶす
  });

  addTab();
})();
