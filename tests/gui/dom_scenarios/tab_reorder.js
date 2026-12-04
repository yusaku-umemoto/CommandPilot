'use strict';
// タブを横にドラッグして並べ替える（REQ-31）。並べ替えても、各タブの接続の番号・打った文字の届き先・タブの中身は変わらない。Python は呼ばない。

const { installApi, called, tabLabels, connectFromForm } = require('./common');

const dataTransfer = () => ({ effectAllowed: '', dropEffect: '', types: [], setData(type) { this.types.push(type); } });
const itemsOf = h => h.all('#tabs .cp-tab-item');
const titles = h => tabLabels(h).map(el => el.textContent);

module.exports = async h => {
  const a = h.assert;
  let n = 0;
  const calls = installApi(h, {
    connect: async params => {
      n += 1;
      return { ok: true, generation: n, label: `${params.host}:${params.port}`, raw_log: `l${n}.log`, events_log: `l${n}.events.jsonl`, lowered: '', title: `T${n}` };
    },
  });
  await h.ready();

  // 3つのタブを開き、それぞれ接続する（T1・T2・T3。番号は 1・2・3）
  await connectFromForm(h);
  for (let i = 0; i < 2; i += 1) {
    h.fire('new-tab', 'click');
    await connectFromForm(h);
  }
  h.same(titles(h), ['T1', 'T2', 'T3']);
  a.equal(itemsOf(h).every(el => el.draggable === true), true);  // どのタブもドラッグできる
  const terminals = h.Terminal.all;  // 作った順：T1・T2・T3 の端末

  const drag = (from, to, clientX) => {
    const items = itemsOf(h);
    const source = items[from];
    const target = items[to];
    const transfer = dataTransfer();
    source.dispatch('dragstart', { dataTransfer: transfer });
    const over = target.dispatch('dragover', { dataTransfer: dataTransfer(), clientX });
    const marked = target.classList.contains('cp-tab-item--drop-before') || target.classList.contains('cp-tab-item--drop-after');
    const dropped = target.dispatch('drop', { dataTransfer: dataTransfer(), clientX });
    source.dispatch('dragend', {});
    return { transfer, over, dropped, marked };
  };

  // T1 を T3 の右半分へ落とす → T2・T3・T1
  const first = drag(0, 2, 200);
  a.deepEqual(first.transfer.types, ['application/x-commandpilot-tab']);  // text/plain は使わない（端末の入力欄に文字として落ちない）
  a.equal(first.over.defaultPrevented2, true);
  a.equal(first.marked, true);  // 落とす位置の印が出ていた
  h.same(titles(h), ['T2', 'T3', 'T1']);
  a.equal(itemsOf(h).some(el => el.classList.contains('cp-tab-item--drop-after') || el.classList.contains('cp-tab-item--drop-before')), false);  // 印は消える

  // T1（今は最後）を T2（今は先頭）の左半分へ落とす → T1・T2・T3
  drag(2, 0, 10);
  h.same(titles(h), ['T1', 'T2', 'T3']);

  // 並べ替えても、接続・端末ログ・タブの中身は変わらない：切断も、つなぎ直しも、Python への呼び出しも起きない
  a.equal(called(calls, 'disconnect').length, 0);
  a.equal(called(calls, 'connect').length, 3);
  a.equal(terminals.every(t => t.disposed !== true), true);  // 端末（中身）は作り直されない

  // もう一度並べ替えて、打った文字が正しい接続へ届くことを見る（T3・T1・T2 の順にする）
  drag(2, 0, 10);
  h.same(titles(h), ['T3', 'T1', 'T2']);
  const typeInto = async (title, text) => {
    tabLabels(h).find(el => el.textContent === title).click();
    const terminal = terminals[Number(title.slice(1)) - 1];
    terminal.dataHandler(text);
    await h.settle(8);
  };
  await typeInto('T1', 'a');
  await typeInto('T2', 'b');
  await typeInto('T3', 'c');
  h.same(called(calls, 'send_input').map(call => [call[1], call[2]]), [[1, 'a'], [2, 'b'], [3, 'c']]);  // 並びが変わっても、届き先は同じ接続の番号
  a.equal(called(calls, 'disconnect').length, 0);

  // 自分自身の上へは落とせない（何も起きない）・何もないタブの外へ落とすと、いちばん後ろへ
  const items = itemsOf(h);
  items[0].dispatch('dragstart', { dataTransfer: dataTransfer() });
  const self = items[0].dispatch('dragover', { dataTransfer: dataTransfer(), clientX: 50 });
  a.equal(self.defaultPrevented2, false);
  const tail = h.el('tabs').dispatch('dragover', { dataTransfer: dataTransfer() });
  a.equal(tail.defaultPrevented2, true);
  h.el('tabs').dispatch('drop', { dataTransfer: dataTransfer() });
  items[0].dispatch('dragend', {});
  h.same(titles(h), ['T1', 'T2', 'T3']);  // T3 が先頭だった：落とすと、先頭だった T3 が最後へ

  return { titles: titles(h) };
};
