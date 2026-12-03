import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

test('labels purchase cells as each lookup finishes and reuses results after the table changes', async () => {
  const source = readFileSync(new URL('./saihe-warehouse-inline-extension/content.js', import.meta.url), 'utf8');
  const makeCell = (text, tagName = 'TD') => ({
    tagName, colSpan: 1, isConnected: true, childNodes: [{ textContent: text }],
    get textContent() { return this.childNodes.map(node => node.textContent).join(''); },
    append(node) { node.parentNode = this; this.childNodes.push(node); },
  });
  const header = { cells: [makeCell('采购单号', 'TH'), makeCell('SKU', 'TH')] };
  const row = (code, sku) => ({ cells: [makeCell(code), makeCell(sku)] });
  const first = row('001', '555');
  const repeated = row('001', '666');
  const slow = row('003', '999');
  const table = { rows: [header, first, repeated, slow] };
  const requests = [];
  let releaseSlow;
  const slowResponse = new Promise(resolve => { releaseSlow = resolve; });
  const storage = new Map();
  let onMessage;
  runInNewContext(readFileSync(new URL('./saihe-warehouse-inline-extension/background.js', import.meta.url), 'utf8'), {
    chrome: {
      storage: { session: {
        async get(key) { return { [key]: storage.get(key) }; },
        async set(entries) {
          for (const [key, value] of Object.entries(entries)) storage.set(key, value);
        },
      } },
      runtime: { onMessage: { addListener(listener) { onMessage = listener; } } },
      tabs: { onRemoved: { addListener() {} } },
    },
  });
  let notify;
  const start = () => runInNewContext(source, {
    URL, URLSearchParams, AbortSignal,
    setTimeout(callback, delay) { return setTimeout(callback, delay === 350 ? 0 : delay); },
    chrome: { runtime: {
      sendMessage(message) {
        return new Promise(resolve => onMessage(message, { tab: { id: 17 } }, resolve));
      },
    } },
    location: new URL('https://gg20.irobotbox.com/IrobotBox/Procurement/ProcurementCheckList.aspx'),
    document: {
      body: {},
      querySelectorAll: () => [table],
      createElement: () => ({ style: {} }),
    },
    MutationObserver: class {
      constructor(callback) { notify = callback; }
      observe() {}
    },
    async fetch(url, options) {
      assert.equal(options.credentials, 'same-origin');
      const code = url.searchParams.get('p_code');
      const firstAttempt = !requests.includes(code);
      requests.push(code);
      if (code === '003') await slowResponse;
      if (code === '002' && firstAttempt) return { ok: false, status: 503 };
      return { ok: true, text: async () => '中国仓' };
    },
    DOMParser: class {
      parseFromString(html) {
        return { querySelector: () => ({ textContent: html }) };
      }
    },
  });
  start();
  const settle = () => new Promise(resolve => setTimeout(resolve, 20));
  await settle();
  assert.deepEqual(requests, ['001', '003']);
  assert.equal(first.cells[0].childNodes[1].textContent, '中国仓');
  assert.equal(slow.cells[0].childNodes.length, 1);
  releaseSlow();
  await settle();
  assert.equal(repeated.cells[0].childNodes[1].textContent, '中国仓');
  assert.equal(slow.cells[0].childNodes[1].textContent, '中国仓');
  assert.equal(first.cells[1].childNodes.length, 1);

  const next = row('002', '777');
  const cached = row('001', '888');
  table.rows.push(next, cached);
  notify();
  await settle();
  assert.deepEqual(requests, ['001', '003', '002', '002']);
  assert.equal(first.cells[0].childNodes.length, 2);
  assert.equal(next.cells[0].childNodes[1].textContent, '中国仓');
  assert.equal(cached.cells[0].childNodes[1].textContent, '中国仓');

  const revisited = row('002', '777');
  table.rows = [header, revisited];
  start();
  await settle();
  assert.deepEqual(requests, ['001', '003', '002', '002']);
  assert.equal(revisited.cells[0].childNodes[1].textContent, '中国仓');

  // Two frames start with empty page caches and write different orders.
  table.rows = [header, row('004', '444')];
  start();
  table.rows = [header, row('005', '555')];
  start();
  await settle();
  const back = row('004', '444');
  const forward = row('005', '555');
  table.rows = [header, back, forward];
  start();
  await settle();
  assert.deepEqual(requests, ['001', '003', '002', '002', '004', '005']);
  assert.equal(back.cells[0].childNodes[1].textContent, '中国仓');
  assert.equal(forward.cells[0].childNodes[1].textContent, '中国仓');
  assert.ok(storage.has('warehouse:17:004'));
  assert.ok(storage.has('warehouse:17:005'));
});
