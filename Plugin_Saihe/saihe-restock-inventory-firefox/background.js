const orderPage = /^https:\/\/gg20\.irobotbox\.com\/IrobotBox\/Restock\/Local\/LocalOrder(?:Product|InfoEdit)\.aspx(?:[?#]|$)/;
const pending = new Map();
const queue = [];
let active = 0;

async function query(sku) {
  const { port = 8765, localKey } = await browser.storage.local.get(['port', 'localKey']);
  if (!localKey) return { error: '请在扩展设置中填写本地授权密钥' };
  const url = new URL(`http://127.0.0.1:${port}/inventory`);
  url.searchParams.set('clientSKU', sku);
  const send = () => fetch(url, {
    headers: { 'X-Local-Key': localKey },
    redirect: 'error',
    signal: AbortSignal.timeout(20000),
  });
  let response = await send().catch(() => null);
  if (!response || [429, 502, 503, 504].includes(response.status)) {
    await new Promise(resolve => setTimeout(resolve, 350));
    response = await send();
  }
  if (!response.ok) {
    if (response.status === 403) return { error: '库存查询授权失败' };
    if (response.status === 404) return { error: '请重启新版库存查询服务' };
    return { error: '多仓库存查询失败' };
  }
  const data = await response.json();
  return Array.isArray(data.inventory) ? data : { error: '多仓库存响应异常' };
}

function drain() {
  while (active < 4 && queue.length) {
    active += 1;
    const { sku, resolve } = queue.shift();
    query(sku)
      .catch(() => ({ error: '无法读取本地库存服务' }))
      .then(result => {
        pending.delete(sku);
        active -= 1;
        resolve(result);
        drain();
      });
  }
}

browser.runtime.onMessage.addListener((message, sender) => {
  if (message?.type !== 'restock-inventory' || !orderPage.test(sender.url ?? '')) return;
  const sku = message.sku;
  if (typeof sku !== 'string' || !sku.trim() || sku.length > 200 || /[\p{Cc},]/u.test(sku)) return;
  if (!pending.has(sku)) {
    const request = new Promise(resolve => queue.push({ sku, resolve }));
    pending.set(sku, request);
    drain();
  }
  return pending.get(sku);
});
