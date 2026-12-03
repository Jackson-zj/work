import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

const source = readFileSync(new URL('./extension/content.js', import.meta.url), 'utf8');

test('只查询采购单号列，兼容纯文本与链接，并保留单号前导零', async () => {
  const handlers = new Map();
  const requests = [];
  const messages = [];
  let fireTimer;
  class Element {
    constructor(textContent, cellIndex) {
      Object.assign(this, { textContent, cellIndex, colSpan: 1, isConnected: true, style: {} });
    }
    closest(selector) {
      return selector === 'td' ? this.cell ?? this : this.table;
    }
    contains(node) { return node === this || node?.cell === this; }
    getBoundingClientRect() { return { left: 0, right: 100, top: 0, bottom: 20, width: 100, height: 20 }; }
    setAttribute() {}
    remove() {}
  }
  const rows = [
    ['', '操作', '采购单号', 'SKU'],
    ['', '', '001', '123'],
    ['', '', '002', '456'],
  ].map(values => ({ cells: values.map((value, index) => new Element(value, index)) }));
  const table = { rows };
  for (const row of rows) {
    for (const cell of row.cells) Object.assign(cell, { table, parentElement: row });
  }
  runInNewContext(source, {
    Element, URL, URLSearchParams, AbortSignal, innerWidth: 900, innerHeight: 600,
    location: new URL('https://gg20.irobotbox.com/IrobotBox/Procurement/ProcurementCheckList.aspx'),
    window: { addEventListener() {} },
    document: {
      addEventListener(name, handler) { handlers.set(name, handler); },
      createElement() {
        const tip = new Element('');
        Object.defineProperty(tip, 'textContent', { set: text => messages.push(text) });
        return tip;
      },
      body: { append() {} },
    },
    setTimeout(callback, delay) { assert.equal(delay, 300); fireTimer = callback; },
    clearTimeout() { fireTimer = undefined; },
    async fetch(url, options) {
      assert.equal(options.credentials, 'same-origin');
      assert.equal(url.pathname, '/IrobotBox/ProcurementV2/Procurement/ProcurementView.aspx');
      assert.equal(url.searchParams.get('SearchSingle'), '');
      requests.push(url.searchParams.get('p_code'));
      return { ok: true, text: async () => '<div id="p_WareHouseName">中国仓</div>' };
    },
    DOMParser: class {
      parseFromString(html, type) {
        assert.match(html, /p_WareHouseName/);
        assert.equal(type, 'text/html');
        return { querySelector(selector) {
          assert.equal(selector, '#p_WareHouseName');
          return { textContent: '中国仓' };
        } };
      }
    },
  });
  const hover = target => handlers.get('pointerover')({ pointerType: 'mouse', target });
  hover(rows[1].cells[3]);
  assert.equal(fireTimer, undefined);
  hover(rows[1].cells[2]);
  fireTimer();
  const link = new Element('002');
  link.cell = rows[2].cells[2];
  hover(link);
  fireTimer();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(requests, ['001', '002']);
  assert.deepEqual(messages, ['查询中…', '查询中…', '仓库 · 中国仓']);
});
