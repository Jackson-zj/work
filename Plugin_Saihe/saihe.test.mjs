import assert from 'node:assert/strict';
import test from 'node:test';
import { createLookup } from './saihe.mjs';
import { createLocalServer, createUserscript } from './server.mjs';
import { readFileSync } from 'node:fs';
import { Script } from 'node:vm';

test('并发查询共用 Token，遇到过期 Token 后重试并合并分页仓库', async () => {
  let authorizations = 0;
  const queries = [];
  const post = async (path, body, headers) => {
    if (path.endsWith('/GetToken')) {
      assert.deepEqual(body, { customerId: 1, clientId: 'id', clientSecret: 'secret' });
      return { data: { token: 'token' + ++authorizations } };
    }
    queries.push(body.input);
    if (headers.Authorization === 'Bearer token1') {
      throw Object.assign(new Error('expired'), { status: 401 });
    }
    assert.equal(headers.Authorization, 'Bearer token2');
    return { data: {
      nextToken: body.input.nextToken ? 0 : 10,
      CheckListDetailList: [
        { P_Code: body.input.p_Code, Single_NO: '7', WareHouseName: '中国仓' },
        { P_Code: body.input.p_Code, Single_NO: '8', WareHouseName: '海外仓' },
        { P_Code: '其他单', Single_NO: '7', WareHouseName: '其他仓' },
      ],
    } };
  };
  const lookup = createLookup({
    customerId: 1, clientId: 'id', clientSecret: 'secret',
    startTime: '2026-06-01', endTime: '2026-11-24',
    tokenPath: 'data.token', authHeader: 'Authorization', authPrefix: 'Bearer ',
  }, post);
  const results = await Promise.all([lookup('001', '7'), lookup('002')]);
  assert.deepEqual(results, [['中国仓'], ['中国仓', '海外仓']]);
  assert.equal(authorizations, 2);
  assert.ok(queries.some(input => input.nextToken === 10 && input.single_NO === '7'));
});

test('本地接口需要授权并保留单号前导零，生成脚本只包含客户端配置', async () => {
  const server = createLocalServer(async (code, singleNo) => {
    assert.equal(code, '001');
    assert.equal(singleNo, '7');
    return ['中国仓'];
  }, 'local-only');
  function request(localKey) {
    return new Promise(resolve => {
      let status;
      server.emit('request', {
        method: 'GET', url: '/warehouse?code=001&singleNo=7',
        headers: { host: '127.0.0.1:8765', 'x-local-key': localKey },
      }, {
        writeHead(code) { status = code; },
        end(body) { resolve({ status, body: JSON.parse(body) }); },
      });
    });
  }
  assert.equal((await request()).status, 403);
  assert.deepEqual(await request('local-only'), {
    status: 200, body: { warehouses: ['中国仓'] },
  });
  const source = readFileSync(new URL('./hover.js', import.meta.url), 'utf8');
  const script = createUserscript({
    purchaseSelector: 'td a', singleNoSelector: '', port: 8765, localKey: 'local-only',
    clientSecret: 'upstream-test-secret',
  }, new URL('https://tenant.example.org/quality'), source);
  assert.match(script, /@match https:\/\/tenant\.example\.org\/quality\*/);
  assert.ok(!script.includes('upstream-test-secret'));
  assert.doesNotThrow(() => new Script(script));
});
