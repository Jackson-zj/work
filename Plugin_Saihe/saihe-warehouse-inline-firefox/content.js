(() => {
  'use strict';

  if (location.pathname !== '/IrobotBox/Procurement/ProcurementCheckList.aspx') return;

  const cells = new WeakMap();
  const cacheLifetime = 300000;
  const cache = new Map();
  const pending = new Map();
  const queue = [];
  let running = 0;
  let scanScheduled = false;

  async function accessCache(code, entry) {
    try {
      return await chrome.runtime.sendMessage({ type: 'warehouse-cache', code, entry });
    } catch {
      return undefined;
    }
  }

  function rememberWarehouse(code, warehouse) {
    if (cache.size >= 500) cache.delete(cache.keys().next().value);
    const entry = { warehouse, expires: Date.now() + cacheLifetime };
    cache.set(code, entry);
    void accessCache(code, entry);
  }

  async function requestWarehouse(code) {
    const url = new URL('/IrobotBox/ProcurementV2/Procurement/ProcurementView.aspx', location.origin);
    url.search = new URLSearchParams({ p_code: code, SearchSingle: '' });
    const response = await fetch(url, {
      credentials: 'same-origin',
      mode: 'same-origin',
      cache: 'no-store',
      signal: AbortSignal.timeout(10000),
    });
    if (response.status === 429 || response.status >= 500) throw new Error('Temporary server error');
    if (!response.ok || (response.redirected && new URL(response.url).pathname !== url.pathname)) return null;
    const page = new DOMParser().parseFromString(await response.text(), 'text/html');
    return page.querySelector('#p_WareHouseName')?.textContent.trim();
  }

  async function lookupWarehouse(code) {
    const first = await requestWarehouse(code).catch(() => undefined);
    if (first || first === null) return first;
    await new Promise(resolve => setTimeout(resolve, 350));
    return requestWarehouse(code).catch(() => undefined);
  }

  function drainQueue() {
    while (running < 4 && queue.length) {
      const { code, resolve } = queue.shift();
      running++;
      accessCache(code).then(async saved => {
        if (saved?.expires > Date.now()) return saved.warehouse;
        const warehouse = await lookupWarehouse(code);
        if (warehouse) rememberWarehouse(code, warehouse);
        return warehouse;
      }).then(warehouse => {
        pending.delete(code);
        running--;
        resolve(warehouse);
        drainQueue();
      });
    }
  }

  function getWarehouse(code) {
    const saved = cache.get(code);
    if (saved?.expires > Date.now()) return Promise.resolve(saved.warehouse);
    if (!pending.has(code)) {
      const lookup = new Promise(resolve => queue.push({ code, resolve }));
      pending.set(code, lookup);
      drainQueue();
    }
    return pending.get(code);
  }

  function readCode(cell, label) {
    return Array.from(cell.childNodes)
      .filter(node => node !== label && node.nodeType !== 8)
      .map(node => node.textContent)
      .join('').trim();
  }

  async function labelCell(cell) {
    const previous = cells.get(cell);
    const code = readCode(cell, previous?.label);
    if (previous?.code === code && (!previous.label || previous.label.parentNode === cell)) return;
    previous?.label?.remove();
    if (!/^\d+$/.test(code)) {
      cells.delete(cell);
      return;
    }

    const entry = { code };
    cells.set(cell, entry);
    const warehouse = await getWarehouse(code);
    if (!warehouse || !cell.isConnected || cells.get(cell) !== entry || readCode(cell) !== code) return;
    const label = document.createElement('div');
    label.textContent = warehouse;
    Object.assign(label.style, {
      color: '#555',
      fontSize: '11px',
      lineHeight: '1.3',
      textAlign: 'center',
      overflowWrap: 'anywhere',
    });
    entry.label = label;
    cell.append(label);
  }

  function scan() {
    scanScheduled = false;
    for (const table of document.querySelectorAll('table')) {
      let column = -1;
      let width = 0;
      for (const row of table.rows) {
        const rowCells = Array.from(row.cells);
        if (rowCells.some(cell => cell.colSpan !== 1 || cell.rowSpan > 1)) continue;
        const header = rowCells.findIndex(cell => cell.textContent.trim() === '采购单号');
        if (header >= 0) {
          column = header;
          width = rowCells.length;
          continue;
        }
        if (column >= 0 && rowCells.length === width && rowCells[column].tagName === 'TD') {
          labelCell(rowCells[column]);
        }
      }
    }
  }

  new MutationObserver(() => {
    if (scanScheduled) return;
    scanScheduled = true;
    setTimeout(scan, 0);
  }).observe(document.body, { childList: true, subtree: true, characterData: true });
  scan();
})();
