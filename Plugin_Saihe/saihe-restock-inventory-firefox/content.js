(() => {
  if (!/^\/IrobotBox\/Restock\/Local\/LocalOrder(?:Product|InfoEdit)\.aspx$/.test(location.pathname)) return;

  const rows = new WeakMap();
  const requests = new Map();
  const detailProducts = new WeakMap();
  const selector = 'td.stock-info';
  let framePending = false;

  function readSku(cell) {
    const stockSku = cell.querySelector('.localWareHouseGoodNum[stocksku]')?.getAttribute('stocksku')?.trim();
    if (!stockSku) {
      const product = detailProducts.get(cell);
      const text = product?.innerText ?? product?.textContent ?? '';
      const matches = text.matchAll(/(?:^|[^\d])\d+\s*[(（]([^()（）\r\n]+)[)）]/g);
      return Array.from(matches).at(-1)?.[1].trim();
    }
    const productPattern = new RegExp('(?:^|[^\\p{L}\\p{N}_])' +
      stockSku.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\s*[(（]([^()（）]+)[)）]', 'u');
    for (const column of cell.closest('tr')?.cells ?? []) {
      if (column === cell) continue;
      const match = productPattern.exec(column.textContent);
      if (match) return match[1].trim();
    }
  }

  function lookup(sku) {
    if (!requests.has(sku)) {
      requests.set(sku, browser.runtime.sendMessage({ type: 'restock-inventory', sku })
        .finally(() => requests.delete(sku)));
    }
    return requests.get(sku);
  }

  async function update(cell) {
    const sku = readSku(cell);
    const previous = rows.get(cell);
    if (previous?.sku === sku && previous.label.parentNode === cell) return;
    previous?.label.remove();
    rows.delete(cell);
    if (!sku) return;

    const label = document.createElement('div');
    label.style.marginTop = '4px';
    label.style.fontSize = '12px';
    label.style.lineHeight = '1.5';
    label.textContent = '查询多仓库存…';
    const entry = { sku, label };
    rows.set(cell, entry);
    cell.append(label);

    let result;
    try {
      result = await lookup(sku);
    } catch {
      result = { error: '多仓库存查询失败' };
    }
    if (!cell.isConnected || rows.get(cell) !== entry || readSku(cell) !== sku) return;
    if (result?.error) {
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.textContent = '重试';
      retry.style.marginInlineStart = '4px';
      retry.addEventListener('click', event => {
        event.stopPropagation();
        if (rows.get(cell) !== entry) return;
        rows.delete(cell);
        label.remove();
        void update(cell);
      });
      label.replaceChildren(result.error, retry);
      return;
    }
    if (!result?.inventory?.length) {
      label.textContent = '无多仓库存记录';
      return;
    }
    const lines = result.inventory.map(({ name, good, processing }) => {
      const line = document.createElement('div');
      line.textContent = `${name} ${good}/${processing}`;
      return line;
    });
    label.replaceChildren(...lines);
  }

  function scan() {
    framePending = false;
    const cells = new Set(document.querySelectorAll(selector));
    for (const table of document.querySelectorAll('table')) {
      const tableRows = Array.from(table.rows);
      for (const [index, row] of tableRows.entries()) {
        const headings = Array.from(row.cells, cell => cell.textContent.replace(/\s+/g, ''));
        const productIndex = headings.findIndex(text => /自定义sku|产品名称[\/／]?sku/i.test(text));
        const inventoryIndex = headings.findIndex(text => /^可用库存(?:[\/／]?(?:采购在途|采购中)(?:库存)?)?$/.test(text));
        if (productIndex < 0 || inventoryIndex < 0 || productIndex === inventoryIndex) continue;
        for (const productRow of tableRows.slice(index + 1)) {
          const cell = productRow.cells[inventoryIndex];
          const product = productRow.cells[productIndex];
          if (cell?.tagName !== 'TD' || !product) continue;
          detailProducts.set(cell, product);
          cells.add(cell);
        }
        break;
      }
    }
    for (const cell of cells) void update(cell);
  }

  new MutationObserver(() => {
    if (framePending) return;
    framePending = true;
    requestAnimationFrame(scan);
  }).observe(document.documentElement, {
    childList: true, subtree: true, characterData: true,
    attributes: true, attributeFilter: ['stocksku'],
  });
  scan();
})();
