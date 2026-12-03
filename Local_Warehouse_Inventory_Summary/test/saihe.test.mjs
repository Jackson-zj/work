import test from 'node:test';
import assert from 'node:assert/strict';
import { getSaiheToken, fetchInventory } from '../src/saihe.mjs';

const credentials = { customerId: 'test', clientId: 'private-id', clientSecret: 'REPLACE_ME' };
const json = (data, status = 200) => new Response(JSON.stringify(data), { status });
const networkError = (code) => new TypeError('fetch failed', { cause: Object.assign(new Error(code), { code }) });
function harness(fetchFn, extra = {}) {
  const waits = [], logs = [];
  return { waits, logs, requestOptions: { fetchFn, sleep: async ms => waits.push(ms), logger: message => logs.push(message), ...extra } };
}

test('retries transient network errors with backoff and returns recovered token', async () => {
  let calls = 0;
  const h = harness(async () => {
    if (++calls < 4) throw networkError(['ECONNRESET', 'EAI_AGAIN', 'ETIMEDOUT'][calls - 1]);
    return json({ status: 'success', token: 'private-token' });
  });
  assert.equal(await getSaiheToken({ ...credentials, requestOptions: h.requestOptions }), 'private-token');
  assert.deepEqual(h.waits, [2000, 4000, 8000]);
  assert.equal(calls, 4);
  assert.match(h.logs.join('\n'), /GetToken.*ECONNRESET/);
  assert.doesNotMatch(h.logs.join('\n'), /private-/);
});

test('stops after four attempts and includes safe endpoint context', async () => {
  let calls = 0;
  const h = harness(async () => { calls++; throw networkError('ECONNRESET'); });
  await assert.rejects(getSaiheToken({ ...credentials, requestOptions: h.requestOptions }), /GetToken.*4.*ECONNRESET/);
  assert.equal(calls, 4);
});

test('retries only the failed inventory page without duplicating rows', async () => {
  const pages = [];
  const h = harness(async (_url, options) => {
    const page = JSON.parse(options.body).input.currentPage;
    pages.push(page);
    if (pages.length === 2) throw networkError('ECONNRESET');
    return json({ status: 'success', data: { ProductInventoryList: [{ page }], TotalPages: 2, TotalCount: 2 } });
  });
  assert.deepEqual(await fetchInventory({ customerId: 'test', warehouseIds: [1], token: 'private-token', requestOptions: h.requestOptions }), [{ page: 1 }, { page: 2 }]);
  assert.deepEqual(pages, [1, 2, 2]);
  assert.match(h.logs[0], /第 2 页/);
});

for (const status of [429, 502, 503, 504]) {
  test(`retries HTTP ${status} even with a non-JSON response`, async () => {
    let calls = 0;
    const h = harness(async () => ++calls === 1 ? new Response('unavailable', { status }) : json({ status: 'success', token: 'ok' }));
    assert.equal(await getSaiheToken({ ...credentials, requestOptions: h.requestOptions }), 'ok');
    assert.equal(calls, 2);
  });
}

test('does not retry HTTP authentication errors or business failures', async () => {
  for (const response of [json({ message: 'denied' }, 401), json({ status: 'failed', message: 'denied' })]) {
    let calls = 0;
    const h = harness(async () => { calls++; return response; });
    await assert.rejects(getSaiheToken({ ...credentials, requestOptions: h.requestOptions }));
    assert.equal(calls, 1);
    assert.deepEqual(h.waits, []);
  }
});

test('times out stalled response bodies and retries', async () => {
  let calls = 0;
  const h = harness(async (_url, { signal }) => {
    calls++;
    return { ok: true, status: 200, text: () => new Promise((_resolve, reject) => signal.addEventListener('abort', () => reject(signal.reason), { once: true })) };
  }, { timeoutMs: 5 });
  await assert.rejects(getSaiheToken({ ...credentials, requestOptions: h.requestOptions }), /TIMEOUT/);
  assert.equal(calls, 4);
});
