import { createServer } from 'node:http';
import { readFileSync, writeFileSync } from 'node:fs';
import { randomBytes } from 'node:crypto';
import { createInventoryLookup, createLookup } from './saihe.mjs';

export function createLocalServer(lookup, localKey, inventoryLookup) {
  return createServer(async (req, res) => {
    function reply(status, body) {
      res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
      res.end(JSON.stringify(body));
    }
    if (!/^127\.0\.0\.1:\d+$/.test(req.headers.host ?? '') || req.method !== 'GET') {
      return reply(404, { error: '无此接口' });
    }
    const url = new URL('http://' + req.headers.host + req.url);
    const inventoryRequest = url.pathname === '/inventory' && inventoryLookup;
    if (url.pathname !== '/warehouse' && !inventoryRequest) return reply(404, { error: '无此接口' });
    if (req.headers['x-local-key'] !== localKey) return reply(403, { error: '本地脚本授权无效' });
    const code = url.searchParams.get('code') || '';
    const singleNo = url.searchParams.get('singleNo') || '';
    const identifier = /^[\p{L}\p{N}_./-]{1,100}$/u;
    try {
      if (inventoryRequest) {
        const sku = url.searchParams.get('clientSKU')?.trim() ?? '';
        if (!sku || sku.length > 200 || /[\p{Cc},]/u.test(sku)) {
          return reply(400, { error: '自定义 SKU 格式不正确' });
        }
        return reply(200, { inventory: await inventoryLookup(sku) });
      }
      if (!identifier.test(code) || (singleNo && !identifier.test(singleNo))) {
        return reply(400, { error: '单号格式不正确' });
      }
      reply(200, { warehouses: await lookup(code, singleNo) });
    } catch (error) {
      const denied = error.status === 401 || error.status === 403;
      reply(denied ? 403 : 502, { error: denied ? '赛盒认证或查询权限有误' : '赛盒查询失败' });
    }
  });
}

export function createUserscript(config, page, source) {
  const browserConfig = {
    pageUrl: page.href, purchaseSelector: config.purchaseSelector,
    singleNoSelector: config.singleNoSelector,
    endpoint: 'http://127.0.0.1:' + config.port + '/warehouse',
    localKey: config.localKey,
  };
  return [
    '// ==UserScript==',
    '// @name 赛盒质检仓库提示',
    '// @version 1.0.0',
    '// @match ' + page.origin + page.pathname + '*',
    '// @grant GM_xmlhttpRequest',
    '// @connect 127.0.0.1',
    '// @run-at document-idle',
    '// ==/UserScript==',
    '(() => {',
    '"use strict";',
    'const config = ' + JSON.stringify(browserConfig) + ';',
    source,
    '})();',
  ].join('\n');
}

if (import.meta.main) {
  const settingsUrl = new URL('./config.json', import.meta.url);
  const config = JSON.parse(readFileSync(settingsUrl, 'utf8').replace(/^\uFEFF/, ''));
  const page = new URL(config.pageUrl);
  if (!['https:', 'http:'].includes(page.protocol) || page.username || page.password || page.hostname.endsWith('.example.com')) {
    throw new Error('请配置实际的质检管理页面 URL');
  }
  for (const key of ['purchaseSelector', 'clientId', 'clientSecret', 'tokenPath', 'authHeader']) {
    if (typeof config[key] !== 'string' || !config[key].trim()) throw new Error('请配置 ' + key);
  }
  if (typeof config.authPrefix !== 'string') throw new Error('请配置 authPrefix');
  if (!Number.isSafeInteger(config.customerId) || config.customerId < 1) throw new Error('customerId 无效');
  if (!Number.isInteger(config.port) || config.port < 1024 || config.port > 65535) throw new Error('port 无效');
  for (const key of ['startTime', 'endTime']) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(config[key])) throw new Error('请配置 ' + key + ' 为 YYYY-MM-DD');
  }
  if (config.startTime > config.endTime) throw new Error('查询开始日期晚于结束日期');
  if (!config.localKey) {
    config.localKey = randomBytes(32).toString('hex');
    writeFileSync(settingsUrl, JSON.stringify(config, null, 2) + '\n');
  }
  const source = readFileSync(new URL('./hover.js', import.meta.url), 'utf8');
  createLocalServer(createLookup(config), config.localKey, createInventoryLookup(config)).listen(config.port, '127.0.0.1', () => {
    writeFileSync(new URL('./saihe-warehouse.user.js', import.meta.url), createUserscript(config, page, source));
    console.log('本地查询服务已启动，已生成 saihe-warehouse.user.js');
  });
}
