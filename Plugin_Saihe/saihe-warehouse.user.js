// ==UserScript==
// @name 赛盒质检仓库提示
// @version 1.0.0
// @match https://gg20.irobotbox.com/IrobotBox/Procurement/ProcurementCheckList.aspx*
// @grant GM_xmlhttpRequest
// @connect 127.0.0.1
// @run-at document-idle
// ==/UserScript==
(() => {
"use strict";
const config = {"pageUrl":"https://gg20.irobotbox.com/IrobotBox/Procurement/ProcurementCheckList.aspx","purchaseSelector":"a[onclick^=\"EditOne(\"]","singleNoSelector":"","endpoint":"http://127.0.0.1:8765/warehouse","localKey":"b35b23a8cd836d11841d460917c78c9c9981f2b669835139a9158839db608aac"};
const targetPage = new URL(config.pageUrl);
const cache = new Map();
const pending = new Map();
let active;
let timer;
let tooltip;

function isTargetPage() {
  return location.origin === targetPage.origin &&
    location.pathname === targetPage.pathname &&
    (!targetPage.hash || location.hash === targetPage.hash) &&
    [...targetPage.searchParams].every(([key, value]) => new URLSearchParams(location.search).get(key) === value);
}

function hide() {
  clearTimeout(timer);
  active = undefined;
  tooltip?.remove();
  tooltip = undefined;
}

function show(selection, message) {
  if (selection !== active || !selection.element.isConnected || !isTargetPage() ||
      selection.element.textContent.trim() !== selection.code) return;
  if (!tooltip) {
    tooltip = document.createElement('span');
    tooltip.setAttribute('role', 'status');
    Object.assign(tooltip.style, {
      position: 'fixed', zIndex: '2147483647', pointerEvents: 'none',
      background: '#1f2937', color: '#fff', font: '13px/1.4 sans-serif',
      padding: '5px 8px', borderRadius: '4px', maxWidth: 'min(320px, calc(100vw - 8px))',
      overflowWrap: 'anywhere',
    });
    document.body.append(tooltip);
  }
  tooltip.textContent = message;
  const anchor = selection.element.getBoundingClientRect();
  const { width, height } = tooltip.getBoundingClientRect();
  const beside = anchor.right + 8;
  const fitsBeside = beside + width <= innerWidth - 4;
  tooltip.style.left = Math.max(4, fitsBeside ? beside : Math.min(anchor.left, innerWidth - width - 4)) + 'px';
  tooltip.style.top = Math.max(4, Math.min(fitsBeside ? anchor.top : anchor.bottom + 4, innerHeight - height - 4)) + 'px';
}

function requestWarehouses({ code, singleNo }) {
  const url = new URL(config.endpoint);
  url.search = new URLSearchParams({ code, singleNo });
  return new Promise((resolve, reject) => {
    const unavailable = () => reject(new Error('本地查询服务不可用'));
    GM_xmlhttpRequest({
      method: 'GET', url: url.href, anonymous: true,
      headers: { 'X-Local-Key': config.localKey }, timeout: 15000,
      onload(response) {
        try {
          const data = JSON.parse(response.responseText);
          if (response.status === 403) throw new Error('认证或查询权限有误');
          if (response.status !== 200 || !Array.isArray(data.warehouses)) throw new Error('仓库查询失败');
          resolve(data.warehouses);
        } catch (error) {
          reject(error instanceof SyntaxError ? new Error('本地服务响应异常') : error);
        }
      },
      onerror: unavailable,
      ontimeout: () => reject(new Error('仓库查询超时')),
    });
  });
}

function label(warehouses) {
  return warehouses.length ? '仓库 · ' + warehouses.join('、') : '未查到仓库';
}

async function lookup(selection) {
  const key = JSON.stringify([selection.code, selection.singleNo]);
  const saved = cache.get(key);
  if (saved?.expires > Date.now()) return show(selection, label(saved.warehouses));
  show(selection, '查询中…');
  if (!pending.has(key)) {
    pending.set(key, requestWarehouses(selection).then(warehouses => {
      if (cache.size >= 500) cache.delete(cache.keys().next().value);
      cache.set(key, { warehouses, expires: Date.now() + 300000 });
      return warehouses;
    }).finally(() => pending.delete(key)));
  }
  try {
    show(selection, label(await pending.get(key)));
  } catch (error) {
    show(selection, error.message);
  }
}

document.addEventListener('pointerover', event => {
  if (event.pointerType !== 'mouse' || !(event.target instanceof Element) || !isTargetPage()) return;
  const element = event.target.closest(config.purchaseSelector);
  if (!element || active?.element === element) return;
  hide();
  const code = element.textContent.trim();
  if (!code) return;
  const singleNo = config.singleNoSelector
    ? element.closest('tr')?.querySelector(config.singleNoSelector)?.textContent.trim() ?? ''
    : '';
  const selection = { element, code, singleNo };
  active = selection;
  timer = setTimeout(() => {
    if (active === selection && element.isConnected && element.textContent.trim() === code && isTargetPage()) {
      lookup(selection);
    }
  }, 300);
});

document.addEventListener('pointerout', event => {
  if (active?.element.contains(event.target) &&
      (!(event.relatedTarget instanceof Node) || !active.element.contains(event.relatedTarget))) hide();
});
window.addEventListener('blur', hide);
window.addEventListener('scroll', hide, true);
window.addEventListener('resize', hide);
window.addEventListener('hashchange', hide);
window.addEventListener('popstate', hide);

})();