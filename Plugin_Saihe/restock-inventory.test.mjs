import assert from 'node:assert/strict';
import test from 'node:test';
import * as saihe from './saihe.mjs';
import { createLocalServer } from './server.mjs';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';

test('扩展后台遇到临时查询失败时重试一次', async () => {
  let listener;
  let calls = 0;
  const source = readFileSync(new URL('./saihe-restock-inventory-firefox/background.js', import.meta.url), 'utf8');
  runInNewContext(source, {
    URL, AbortSignal, setTimeout,
    browser: {
      storage: { local: { get: async () => ({ port: 8765, localKey: 'test' }) } },
      runtime: { onMessage: { addListener(callback) { listener = callback; } } },
    },
    async fetch() {
      if (++calls === 1) return { ok: false, status: 502 };
      return { ok: true, json: async () => ({ inventory: [{ name: '复聚仓', good: 15, processing: 75 }] }) };
    },
  });
  const result = await listener({ type: 'restock-inventory', sku: 'TY004272H-11' }, {
    url: 'https://gg20.irobotbox.com/IrobotBox/Restock/Local/LocalOrderProduct.aspx?OrderCode=123',
  });
  assert.equal(calls, 2);
  assert.equal(result.inventory[0].good, 15);
});

test('库存查询使用自定义 SKU 和六个仓库，保留零库存', async () => {
  const lookup = saihe.createInventoryLookup({
    customerId: 1536, tokenPath: 'data.token', authHeader: 'Authorization', authPrefix: 'Bearer ',
  }, async (path, body, headers) => {
    if (path.endsWith('/GetToken')) return { data: { token: 'test' } };
    assert.equal(path, '/api/Product/ProductInfo/GetBatchProductInventory');
    assert.equal(headers.Authorization, 'Bearer test');
    assert.equal(body.input.clientSKU, 'TY003397H-2');
    assert.equal(body.input.sku, '');
    assert.equal(body.input.warehouseID, '275,3708,3780,3781,3782,3783');
    return { data: { ProductInventoryList: [
      { WareHouseName: '中国仓', GoodNum: 29, ProcessingNum: 0 },
      { WareHouseName: '广州复聚电商仓库', GoodNum: '0', ProcessingNum: '0' },
    ] } };
  });
  assert.deepEqual(await lookup('TY003397H-2'), [
    { name: '中国仓', good: 29, processing: 0 },
    { name: '复聚仓', good: 0, processing: 0 },
  ]);
});

test('两页均启用，库存行使用括号中的自定义 SKU 并追加仓库明细', async () => {
  const read = name => readFileSync(new URL('./saihe-restock-inventory-firefox/' + name, import.meta.url), 'utf8');
  const [script] = JSON.parse(read('manifest.json')).content_scripts;
  assert.equal(script.all_frames, true);
  for (const path of ['LocalOrderProduct', 'LocalOrderInfoEdit']) {
    assert.ok(script.matches.includes('https://gg20.irobotbox.com/IrobotBox/Restock/Local/' + path + '.aspx*'));
  }
  const messages = [];
  const cells = Array.from({ length: 2 }, () => ({
    isConnected: true,
    closest: () => ({ cells: [{ textContent: 'Doll Mannequin\n1480892 (TY003397H-2)' }] }),
    querySelector: () => ({ getAttribute: () => '1480892' }),
    append(node) { this.details = node; },
  }));
  runInNewContext(read('content.js'), {
    document: {
      documentElement: {},
      querySelectorAll: selector => selector === 'td.stock-info' ? cells : [],
      createElement: () => ({
        style: {}, lines: [], replaceChildren(...lines) { this.lines = lines; },
      }),
    },
    MutationObserver: class { observe() {} },
    browser: { runtime: { async sendMessage(message) {
      messages.push(message.sku);
      return { inventory: [{ name: '中国仓', good: 29, processing: 0 }] };
    } } },
    location: { pathname: '/IrobotBox/Restock/Local/LocalOrderInfoEdit.aspx' },
  });
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(messages, ['TY003397H-2']);
  assert.equal(cells[0].details.lines[0].textContent, '中国仓 29/0');
  assert.equal(cells[1].details.lines[0].textContent, '中国仓 29/0');
});

test('本地库存接口验证授权并传递自定义 SKU', async () => {
  const server = createLocalServer(undefined, 'key', async sku => {
    assert.equal(sku, 'TY003397H-2');
    return [];
  });
  function request(key) {
    return new Promise(resolve => {
      let status;
      server.emit('request', {
        method: 'GET', url: '/inventory?clientSKU=TY003397H-2',
        headers: { host: '127.0.0.1:8765', 'x-local-key': key },
      }, {
        writeHead(code) { status = code; },
        end(body) { resolve([status, JSON.parse(body)]); },
      });
    });
  }
  assert.equal((await request())[0], 403);
  assert.deepEqual(await request('key'), [200, { inventory: [] }]);
});

test('详情页根据表头找到普通库存单元格，并使用同行的自定义 SKU', async () => {
  const messages = [];
  const stock = {
    isConnected: true,
    tagName: 'TD',
    textContent: '28/0',
    querySelector: () => null,
    append(node) { this.details = node; node.parentNode = this; },
  };
  const table = {
    rows: [
      { cells: [{ textContent: '产品名称/sku(自定义SKU)' }, { textContent: '可用库存\n采购在途库存' }] },
      { cells: [{ textContent: '商品(黑色)\n1480892 (TY003397H-2)' }, stock] },
      { cells: [{ textContent: '合计' }, { textContent: '28/0' }] },
    ],
  };
  runInNewContext(readFileSync(new URL('./saihe-restock-inventory-firefox/content.js', import.meta.url), 'utf8'), {
    document: {
      documentElement: {},
      querySelectorAll: selector => selector === 'table' ? [table] : [],
      createElement: () => ({ style: {}, replaceChildren(...lines) { this.lines = lines; } }),
    },
    MutationObserver: class { observe() {} },
    browser: { runtime: { async sendMessage(message) {
      messages.push(message.sku);
      return { inventory: [{ name: '中国仓', good: 28, processing: 0 }] };
    } } },
    location: { pathname: '/IrobotBox/Restock/Local/LocalOrderProduct.aspx' },
  });
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(messages, ['TY003397H-2']);
  assert.equal(stock.textContent, '28/0');
  assert.equal(stock.details.lines[0].textContent, '中国仓 28/0');
});
